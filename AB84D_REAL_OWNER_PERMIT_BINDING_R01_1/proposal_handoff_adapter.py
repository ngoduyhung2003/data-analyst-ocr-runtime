"""Proposal-to-Controller Handoff Adapter R02 (Closes BRIDGE-01).

Bridges ProposalAdmissionGate (R03) to unmodified R04 Controller/AuthorityStore logic
with independent authoritative readback from SQLite authority.db BEFORE and AFTER execution.

BRIDGE-01 closures:
- Never trusts caller-supplied result dicts for session_id, plan_sha256, status, or history.
- Independently opens authority.db in read-only URI mode before execution (zero dispatches
  on mismatch) and after execution to verify session_id, plan_sha256, COMPLETE, A->B ordering,
  active_reservation=None, and exact 4 archive SHA-256 hashes.
- Requires all 4 archive hashes (64-hex) matching AuthorityStore steps before COMPLETE_MOCKED.
- Verifies cur.rowcount == 1 on terminal handoff_sessions UPDATE (fails closed otherwise).
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable

from admission_gate import (
    MOCK_AUTH_ORIGIN,
    AdmissionDatabaseError,
    AdmissionError,
    ProposalAdmissionGate,
    TrustedClock,
    _canonical_ddl_sha256,
)
from proposal_registry import (
    ORCH07_ISSUE_ID,
    ORCH07_ISSUE_NUMBER,
    ORCH07_TASK_ID,
    PROPOSAL_REPO_ID,
    ProposalDatabaseError,
    ProposalError,
    parse_utc,
)

HANDOFF_SCHEMA_VERSION = '2.0'
HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
REQUIRED_ARCHIVE_KEYS = (
    'archive_a_sha256',
    'archive_b_sha256',
    'lifecycle_a_sha256',
    'lifecycle_b_sha256',
)

HANDOFF_SESSIONS_DDL = """
CREATE TABLE handoff_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    handoff_schema_version TEXT NOT NULL,
    task_id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL UNIQUE,
    repository_id INTEGER NOT NULL,
    issue_id INTEGER NOT NULL,
    payload_sha256 TEXT NOT NULL,
    canonical_digest TEXT NOT NULL,
    proposal_binding_sha256 TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    permit_id TEXT NOT NULL UNIQUE,
    authorization_origin TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('HANDOFF_RESERVED', 'COMPLETE_MOCKED', 'HALT_UNCERTAIN_NO_RETRY')
    ),
    live_authorized INTEGER NOT NULL CHECK (live_authorized = 0),
    dispatch_authorized INTEGER NOT NULL CHECK (dispatch_authorized = 0),
    archive_a_sha256 TEXT,
    archive_b_sha256 TEXT,
    lifecycle_a_sha256 TEXT,
    lifecycle_b_sha256 TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES admissions(task_id)
)
""".strip()

EXPECTED_HANDOFF_DDL_SHA256 = _canonical_ddl_sha256(HANDOFF_SESSIONS_DDL)


class HandoffError(ValueError):
    """Fail-closed proposal-to-Controller handoff, binding, or archive error."""


class HandoffDatabaseError(RuntimeError):
    """Fail-closed SQLite / schema / transaction error in handoff_sessions."""


def read_authoritative_controller_state(authority_db_path: Path | str) -> dict[str, Any]:
    """Independently read R04 AuthorityStore meta.record directly from SQLite in read-only mode.
    Never trusts caller-supplied result dictionaries.
    """
    p = Path(authority_db_path)
    if not p.is_file():
        raise HandoffError('AUTHORITY_DB_MISSING')
    uri = f'file:{p.as_posix()}?mode=ro'
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            row = conn.execute('SELECT record FROM meta WHERE id = 1;').fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        raise HandoffError(f'AUTHORITY_DB_READ_FAILED:{type(exc).__name__}') from None
    if row is None or not row[0]:
        raise HandoffError('AUTHORITY_DB_RECORD_MISSING')
    raw = row[0].decode('utf-8') if isinstance(row[0], (bytes, bytearray)) else str(row[0])
    try:
        rec = json.loads(raw)
    except ValueError:
        raise HandoffError('AUTHORITY_DB_RECORD_INVALID_JSON') from None
    if not isinstance(rec, dict):
        raise HandoffError('AUTHORITY_DB_RECORD_NOT_DICT')
    return rec


def compute_proposal_binding_sha256(
    *,
    repository_id: int,
    issue_id: int,
    task_id: str,
    payload_sha256: str,
    canonical_digest: str,
    expires_at: str,
    permit_id: str,
    session_id: str,
    plan_sha256: str,
) -> str:
    obj = {
        'repository_id': repository_id,
        'issue_id': issue_id,
        'task_id': task_id,
        'payload_sha256': payload_sha256,
        'canonical_digest': canonical_digest,
        'expires_at': expires_at,
        'permit_id': permit_id,
        'session_id': session_id,
        'plan_sha256': plan_sha256,
    }
    raw = json.dumps(obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


class ProposalHandoffAdapter:
    """Durable single-use handoff adapter with independent AuthorityStore readback (BRIDGE-01)."""

    def __init__(self, gate: ProposalAdmissionGate, *, trusted_clock: TrustedClock | None = None):
        if not isinstance(gate, ProposalAdmissionGate):
            raise HandoffError('VALID_ADMISSION_GATE_REQUIRED')
        self.gate = gate
        self._clock = trusted_clock if trusted_clock is not None else gate._clock
        self._init_handoff_schema()

    def _verify_handoff_schema(self, conn: sqlite3.Connection) -> None:
        self.gate._verify_admission_schema(conn)
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='handoff_sessions';"
        ).fetchone()
        if row is None or not row[0]:
            raise HandoffDatabaseError('HANDOFF_SESSIONS_TABLE_MISSING')
        if _canonical_ddl_sha256(str(row[0])) != EXPECTED_HANDOFF_DDL_SHA256:
            raise HandoffDatabaseError('HANDOFF_SESSIONS_SCHEMA_MISMATCH')

    def _init_handoff_schema(self) -> None:
        conn = self.gate.registry._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            self.gate._verify_admission_schema(conn)
            conn.execute(HANDOFF_SESSIONS_DDL.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ', 1) + ';')
            self._verify_handoff_schema(conn)
            conn.execute('COMMIT;')
        except (HandoffDatabaseError, AdmissionDatabaseError, ProposalDatabaseError):
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except sqlite3.Error as exc:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise HandoffDatabaseError(f'HANDOFF_INIT_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

    def reserve_handoff(
        self,
        *,
        task_id: str,
        session_id: str,
        plan_sha256: str,
        production_mode: bool = False,
    ) -> dict[str, Any]:
        if not isinstance(task_id, str) or not task_id.strip():
            raise HandoffError('INVALID_TASK_ID')
        if not isinstance(session_id, str) or not session_id.strip():
            raise HandoffError('INVALID_SESSION_ID')
        if not isinstance(plan_sha256, str) or not HEX64_RE.fullmatch(plan_sha256):
            raise HandoffError('INVALID_PLAN_SHA256')

        now_utc = self._clock.now_utc()
        now_dt = parse_utc(now_utc)

        conn = self.gate.registry._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_handoff_schema(conn)

            adm = conn.execute('SELECT * FROM admissions WHERE task_id = ?;', (task_id,)).fetchone()
            if adm is None:
                raise HandoffError('ADMISSION_NOT_FOUND')
            if adm['status'] != 'ADMITTED_NON_EXECUTABLE_CANDIDATE':
                raise HandoffError('ADMISSION_NOT_ELIGIBLE')
            if adm['live_authorized'] != 0 or adm['dispatch_authorized'] != 0:
                raise HandoffError('UNAUTHORIZED_ADMISSION_FLAGS')

            if production_mode and adm['authorization_origin'] == MOCK_AUTH_ORIGIN:
                raise HandoffError('SYNTHETIC_MOCK_AUTHORITY_FORBIDDEN_IN_PRODUCTION')

            prop = conn.execute('SELECT * FROM proposals WHERE task_id = ?;', (task_id,)).fetchone()
            if prop is None or prop['status'] != 'UNAPPROVED_PROPOSAL':
                raise HandoffError('PROPOSAL_STATE_INVALID')

            if (
                prop['issue_id'] == ORCH07_ISSUE_ID
                or prop['issue_number'] == ORCH07_ISSUE_NUMBER
                or prop['task_id'] == ORCH07_TASK_ID
            ):
                raise HandoffError('HISTORICAL_EVIDENCE_FORBIDDEN')

            if (
                prop['repository_id'] != PROPOSAL_REPO_ID
                or prop['repository_id'] != adm['repository_id']
                or prop['issue_id'] != adm['issue_id']
                or prop['payload_sha256'] != adm['payload_sha256']
                or prop['canonical_digest'] != adm['canonical_digest']
            ):
                raise HandoffError('PROPOSAL_MUTATED_AFTER_ADMISSION')

            if parse_utc(prop['expires_at']) <= now_dt:
                raise HandoffError('PROPOSAL_EXPIRED_BEFORE_HANDOFF')

            existing = conn.execute('SELECT status, session_id FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
            if existing is not None:
                if existing['status'] in ('HANDOFF_RESERVED', 'HALT_UNCERTAIN_NO_RETRY'):
                    raise HandoffError('HANDOFF_UNCERTAIN_NO_RETRY')
                raise HandoffError('DUPLICATE_HANDOFF_REJECTED')

            dup_sess = conn.execute('SELECT task_id FROM handoff_sessions WHERE session_id = ?;', (session_id,)).fetchone()
            if dup_sess is not None:
                raise HandoffError('DUPLICATE_SESSION_ID_REJECTED')

            binding_sha = compute_proposal_binding_sha256(
                repository_id=prop['repository_id'],
                issue_id=prop['issue_id'],
                task_id=task_id,
                payload_sha256=prop['payload_sha256'],
                canonical_digest=prop['canonical_digest'],
                expires_at=prop['expires_at'],
                permit_id=adm['permit_id'],
                session_id=session_id,
                plan_sha256=plan_sha256,
            )

            conn.execute(
                """
                INSERT INTO handoff_sessions (
                    handoff_schema_version, task_id, session_id, repository_id, issue_id,
                    payload_sha256, canonical_digest, proposal_binding_sha256, plan_sha256,
                    permit_id, authorization_origin, status,
                    live_authorized, dispatch_authorized, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'HANDOFF_RESERVED', 0, 0, ?, ?);
                """,
                (
                    HANDOFF_SCHEMA_VERSION, task_id, session_id, prop['repository_id'], prop['issue_id'],
                    prop['payload_sha256'], prop['canonical_digest'], binding_sha, plan_sha256,
                    adm['permit_id'], adm['authorization_origin'], now_utc, now_utc,
                ),
            )
            conn.execute('COMMIT;')
        except (HandoffError, HandoffDatabaseError, AdmissionError, AdmissionDatabaseError, ProposalError, ProposalDatabaseError):
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except sqlite3.Error as exc:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise HandoffDatabaseError(f'HANDOFF_RESERVE_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

        return {
            'task_id': task_id,
            'session_id': session_id,
            'plan_sha256': plan_sha256,
            'proposal_binding_sha256': binding_sha,
            'permit_id': adm['permit_id'],
            'authorization_origin': adm['authorization_origin'],
            'status': 'HANDOFF_RESERVED',
            'live_authorized': False,
            'dispatch_authorized': False,
        }

    def _update_handoff_terminal(
        self,
        *,
        task_id: str,
        session_id: str,
        status: str,
        archives: dict[str, str] | None = None,
    ) -> None:
        now_utc = self._clock.now_utc()
        conn = self.gate.registry._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_handoff_schema(conn)
            a = archives or {}
            cur = conn.execute(
                """
                UPDATE handoff_sessions
                SET status = ?, archive_a_sha256 = ?, archive_b_sha256 = ?,
                    lifecycle_a_sha256 = ?, lifecycle_b_sha256 = ?, updated_at = ?
                WHERE task_id = ? AND session_id = ? AND status = 'HANDOFF_RESERVED';
                """,
                (
                    status,
                    a.get('archive_a_sha256'),
                    a.get('archive_b_sha256'),
                    a.get('lifecycle_a_sha256'),
                    a.get('lifecycle_b_sha256'),
                    now_utc,
                    task_id,
                    session_id,
                ),
            )
            if cur.rowcount != 1:
                conn.execute('ROLLBACK;')
                raise HandoffDatabaseError('HANDOFF_TERMINAL_UPDATE_ROWCOUNT_MISMATCH')
            conn.execute('COMMIT;')
        except (HandoffDatabaseError, AdmissionDatabaseError, ProposalDatabaseError):
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except sqlite3.Error as exc:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise HandoffDatabaseError(f'HANDOFF_TERMINAL_UPDATE_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

    def execute_sandbox_handoff(
        self,
        *,
        task_id: str,
        session_id: str,
        plan_sha256: str,
        authority_db_path: Path | str,
        runner_fn: Callable[[dict[str, Any]], dict[str, Any]],
        verify_archives_fn: Callable[[dict[str, Any], dict[str, Any]], dict[str, str]],
        production_mode: bool = False,
        _fault_after_reserve_hook: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        binding = self.reserve_handoff(
            task_id=task_id,
            session_id=session_id,
            plan_sha256=plan_sha256,
            production_mode=production_mode,
        )

        if _fault_after_reserve_hook is not None:
            _fault_after_reserve_hook()

        # BRIDGE-01 Pre-Execution Revalidation: read authority.db independently BEFORE first Controller step
        try:
            pre_auth = read_authoritative_controller_state(authority_db_path)
            if pre_auth.get('session_id') != session_id or pre_auth.get('plan_sha256') != plan_sha256:
                raise HandoffError('PRE_EXECUTION_AUTHORITY_BINDING_MISMATCH')
        except BaseException as exc:
            self._update_handoff_terminal(task_id=task_id, session_id=session_id, status='HALT_UNCERTAIN_NO_RETRY')
            if isinstance(exc, HandoffError):
                raise
            raise HandoffError(f'PRE_EXECUTION_AUTHORITY_CHECK_FAILED:{type(exc).__name__}') from None

        try:
            ctrl_out = runner_fn(binding)
        except BaseException:
            self._update_handoff_terminal(task_id=task_id, session_id=session_id, status='HALT_UNCERTAIN_NO_RETRY')
            raise HandoffError('CONTROLLER_OUTCOME_UNCERTAIN_NO_RETRY') from None

        # BRIDGE-01 Post-Execution Independent Readback: read authority.db directly (NEVER trust ctrl_out identity!)
        try:
            post_auth = read_authoritative_controller_state(authority_db_path)
            if post_auth.get('session_id') != session_id or post_auth.get('plan_sha256') != plan_sha256:
                raise HandoffError('POST_EXECUTION_AUTHORITY_BINDING_MISMATCH')
            if post_auth.get('status') != 'COMPLETE':
                raise HandoffError('AUTHORITY_NOT_COMPLETE')
            steps = post_auth.get('steps') or []
            if len(steps) != 2 or [s.get('phase') for s in steps] != ['RELEASED', 'RELEASED']:
                raise HandoffError('AUTHORITY_STEPS_NOT_RELEASED')
            if post_auth.get('active_reservation') is not None:
                raise HandoffError('AUTHORITY_RESERVATION_UNRESOLVED')
            hist = post_auth.get('history') or []
            a_rel = next((i for i, h in enumerate(hist) if h.get('step') == 'A' and h.get('to') == 'RELEASED'), None)
            b_first = next((i for i, h in enumerate(hist) if h.get('step') == 'B'), None)
            if a_rel is None or b_first is None or not (a_rel < b_first):
                raise HandoffError('AUTHORITY_CAUSAL_ORDER_INVALID')
        except BaseException as exc:
            self._update_handoff_terminal(task_id=task_id, session_id=session_id, status='HALT_UNCERTAIN_NO_RETRY')
            if isinstance(exc, HandoffError):
                raise
            raise HandoffError(f'POST_EXECUTION_AUTHORITY_CHECK_FAILED:{type(exc).__name__}') from None

        # Require all 4 valid 64-hex archive hashes verified against AuthorityStore steps
        try:
            archives = verify_archives_fn(ctrl_out, post_auth)
            if not isinstance(archives, dict) or set(archives.keys()) != set(REQUIRED_ARCHIVE_KEYS):
                raise HandoffError('ARCHIVE_EVIDENCE_INCOMPLETE_OR_MALFORMED')
            for k in REQUIRED_ARCHIVE_KEYS:
                if not isinstance(archives[k], str) or not HEX64_RE.fullmatch(archives[k]):
                    raise HandoffError(f'ARCHIVE_HASH_MALFORMED:{k}')
            if (
                archives['archive_a_sha256'] != steps[0].get('archive_sha256')
                or archives['lifecycle_a_sha256'] != steps[0].get('lifecycle_archive_sha256')
                or archives['archive_b_sha256'] != steps[1].get('archive_sha256')
                or archives['lifecycle_b_sha256'] != steps[1].get('lifecycle_archive_sha256')
            ):
                raise HandoffError('ARCHIVE_HASH_AUTHORITY_MISMATCH')
        except BaseException as exc:
            self._update_handoff_terminal(task_id=task_id, session_id=session_id, status='HALT_UNCERTAIN_NO_RETRY')
            if isinstance(exc, HandoffError):
                raise
            raise HandoffError(f'RESULT_READBACK_FAILED:{type(exc).__name__}') from None

        self._update_handoff_terminal(
            task_id=task_id,
            session_id=session_id,
            status='COMPLETE_MOCKED',
            archives=archives,
        )
        return {
            **binding,
            'status': 'COMPLETE_MOCKED',
            'authoritative_session_id': post_auth['session_id'],
            'authoritative_plan_sha256': post_auth['plan_sha256'],
            'controller_status': post_auth['status'],
            'archives': archives,
            'live_authorized': False,
            'dispatch_authorized': False,
        }

    def get_handoff(self, task_id: str) -> dict[str, Any] | None:
        conn = self.gate.registry._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN;')
            self._verify_handoff_schema(conn)
            row = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
            conn.execute('COMMIT;')
            return dict(row) if row is not None else None
        finally:
            conn.close()
