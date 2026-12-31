"""AB84D Supervisor Result Callback Adapter R02.1 (Schema v2.1 — CB-R02-01 & CB-R02-02 Remediated).

Closes:
- CB-R02-01: Independent byte-level SHA-256 verification of all 4 actual R04 archive files on disk
  (`issue-<A>.json`, `lifecycle-<A>.json`, `issue-<B>.json`, `lifecycle-<B>.json`) resolved
  strictly from authoritative `authority.db` (`workspace_path` + `steps[*].issue`), rejecting
  missing, tampered, substituted, symlinked, or path-traversal archive files.
- CB-R02-02: Independent authoritative TASK_ID -> Proposal -> Admission -> R04 session_id
  provenance verification via read-only SQLite readback of the durable Proposal/Admission/Handoff
  store (`provenance_db_path`). Fails closed with `TASK_SESSION_PROVENANCE_UNAVAILABLE` when no
  authoritative provenance source exists; rejects caller-injected task_id/session_id pairs,
  duplicate mappings, and conflicting mappings.

Preserves two-mode separation (SANDBOX_MOCKED vs R04_LIVE_BOUNDED), CB-01 atomic ACK,
CB-02 full binding checks, and zero silent migration from v1.0/v2.0.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
from pathlib import Path
from typing import Any

from admission_gate import MOCK_AUTH_ORIGIN, SystemUtcClock, TrustedClock, _canonical_ddl_sha256
from proposal_handoff_adapter import (
    HEX64_RE,
    REQUIRED_ARCHIVE_KEYS,
    HandoffDatabaseError,
    ProposalHandoffAdapter,
)

CALLBACK_SCHEMA_VERSION = '2.1'
CALLBACK_DOMAIN = 'AB84D/SUPERVISOR_RESULT_CALLBACK/v2.1'

MODE_SANDBOX_MOCKED = 'SANDBOX_MOCKED'
MODE_R04_LIVE_BOUNDED = 'R04_LIVE_BOUNDED'
VALID_EXECUTION_MODES = (MODE_SANDBOX_MOCKED, MODE_R04_LIVE_BOUNDED)
R04_LIVE_AUTH_ORIGIN = 'R04_AUTHORITY_DB_LIVE_BOUNDED'

CALLBACK_META_DDL = """
CREATE TABLE callback_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schema_version TEXT NOT NULL,
    domain TEXT NOT NULL
)
""".strip()

SUPERVISOR_CALLBACKS_DDL = """
CREATE TABLE supervisor_callbacks (
    callback_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL UNIQUE,
    execution_mode TEXT NOT NULL CHECK (execution_mode IN ('SANDBOX_MOCKED', 'R04_LIVE_BOUNDED')),
    terminal_state TEXT NOT NULL CHECK (
        (execution_mode = 'SANDBOX_MOCKED' AND terminal_state = 'COMPLETE_MOCKED') OR
        (execution_mode = 'R04_LIVE_BOUNDED' AND terminal_state = 'COMPLETE')
    ),
    authorization_origin TEXT NOT NULL,
    permit_id TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    candidate_sha256 TEXT CHECK (
        execution_mode != 'R04_LIVE_BOUNDED' OR
        (candidate_sha256 IS NOT NULL AND length(candidate_sha256) = 64)
    ),
    authority_db_path TEXT,
    provenance_db_path TEXT CHECK (
        execution_mode != 'R04_LIVE_BOUNDED' OR
        (provenance_db_path IS NOT NULL AND length(provenance_db_path) > 0)
    ),
    result_sha256 TEXT NOT NULL,
    result_json TEXT NOT NULL,
    archive_bundle_sha256 TEXT NOT NULL,
    state TEXT NOT NULL CHECK (
        state IN ('CALLBACK_RECEIVED', 'CALLBACK_VERIFIED', 'ACKNOWLEDGED', 'UNCERTAIN_CALLBACK')
    ),
    ack_id TEXT UNIQUE,
    acknowledged_at TEXT,
    live_authorized INTEGER NOT NULL CHECK (
        (execution_mode = 'SANDBOX_MOCKED' AND live_authorized = 0) OR
        (execution_mode = 'R04_LIVE_BOUNDED' AND live_authorized IN (0, 1))
    ),
    dispatch_authorized INTEGER NOT NULL CHECK (
        (execution_mode = 'SANDBOX_MOCKED' AND dispatch_authorized = 0) OR
        (execution_mode = 'R04_LIVE_BOUNDED' AND dispatch_authorized IN (0, 1))
    ),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    reason TEXT
)
""".strip()

CALLBACK_JOURNAL_DDL = """
CREATE TABLE callback_journal (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    callback_id TEXT,
    event TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT
)
""".strip()

EXPECTED_CALLBACK_DDLS = {
    'callback_meta': _canonical_ddl_sha256(CALLBACK_META_DDL),
    'supervisor_callbacks': _canonical_ddl_sha256(SUPERVISOR_CALLBACKS_DDL),
    'callback_journal': _canonical_ddl_sha256(CALLBACK_JOURNAL_DDL),
}


class CallbackError(ValueError):
    """Fail-closed Supervisor callback validation, provenance, archive, or binding error."""


class CallbackDatabaseError(RuntimeError):
    """Fail-closed SQLite schema, migration, or transaction error in callback tables."""


def canonical_result_bytes(payload: Any) -> bytes:
    if not isinstance(payload, dict):
        raise CallbackError('RESULT_PAYLOAD_MUST_BE_DICT')
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')


def compute_result_sha256(payload: Any) -> str:
    return hashlib.sha256(canonical_result_bytes(payload)).hexdigest()


def compute_archive_bundle_sha256(source: dict[str, Any]) -> str:
    bundle = {}
    for k in REQUIRED_ARCHIVE_KEYS:
        v = source.get(k)
        if not isinstance(v, str) or not HEX64_RE.fullmatch(v):
            raise CallbackError(f'ARCHIVE_HASH_INVALID:{k}')
        bundle[k] = v
    raw = json.dumps(bundle, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _verify_four_archive_files_on_disk(workspace_path: str, steps: list[dict[str, Any]]) -> dict[str, str]:
    """CB-R02-01: Resolve all 4 R04 archive files strictly from authoritative workspace_path
    and steps[*].issue, read actual file bytes, independently compute SHA-256, and compare
    against authoritative authority.db hashes. Rejects missing, altered, substituted, symlink,
    or path-traversal archive files.
    """
    if not isinstance(workspace_path, str) or not workspace_path.strip():
        raise CallbackError('R04_WORKSPACE_PATH_MISSING')
    ws = Path(workspace_path)
    if not ws.is_dir() or ws.is_symlink():
        raise CallbackError('R04_WORKSPACE_DIR_MISSING')
    archive_dir = ws / 'state' / 'AB7_slot_archive'
    if not archive_dir.is_dir() or archive_dir.is_symlink():
        raise CallbackError('R04_ARCHIVE_DIR_MISSING')
    resolved_archive_dir = archive_dir.resolve()

    issue_a = steps[0].get('issue')
    issue_b = steps[1].get('issue')
    for label, num in (('A', issue_a), ('B', issue_b)):
        if type(num) is not int or num <= 0:
            raise CallbackError(f'R04_STEP_ISSUE_NUMBER_INVALID:{label}')
    if issue_a == issue_b:
        raise CallbackError('R04_STEP_ISSUE_NUMBERS_COLLIDE')

    specs = (
        ('archive_a_sha256', f'issue-{issue_a}.json', steps[0].get('archive_sha256')),
        ('lifecycle_a_sha256', f'lifecycle-{issue_a}.json', steps[0].get('lifecycle_archive_sha256')),
        ('archive_b_sha256', f'issue-{issue_b}.json', steps[1].get('archive_sha256')),
        ('lifecycle_b_sha256', f'lifecycle-{issue_b}.json', steps[1].get('lifecycle_archive_sha256')),
    )
    verified: dict[str, str] = {}
    seen_paths: set[Path] = set()
    seen_digests: set[str] = set()

    for key, fname, expected_sha in specs:
        if not isinstance(expected_sha, str) or not HEX64_RE.fullmatch(expected_sha):
            raise CallbackError(f'R04_ARCHIVE_METADATA_HASH_INVALID:{key}')
        if '/' in fname or '\\' in fname or '..' in fname:
            raise CallbackError(f'R04_ARCHIVE_PATH_TRAVERSAL:{key}')
        candidate = archive_dir / fname
        if candidate.is_symlink():
            raise CallbackError(f'R04_ARCHIVE_SYMLINK_FORBIDDEN:{key}')
        if not candidate.is_file():
            raise CallbackError(f'R04_ARCHIVE_FILE_MISSING:{key}')
        resolved = candidate.resolve()
        if resolved.parent != resolved_archive_dir or resolved.name != fname:
            raise CallbackError(f'R04_ARCHIVE_PATH_AMBIGUOUS:{key}')
        if resolved in seen_paths:
            raise CallbackError(f'R04_ARCHIVE_PATH_DUPLICATE:{key}')
        seen_paths.add(resolved)

        actual_bytes = resolved.read_bytes()
        if not actual_bytes:
            raise CallbackError(f'R04_ARCHIVE_FILE_EMPTY:{key}')
        actual_sha = hashlib.sha256(actual_bytes).hexdigest()
        if not hmac.compare_digest(actual_sha, expected_sha):
            raise CallbackError(f'R04_ARCHIVE_CONTENT_HASH_MISMATCH:{key}')
        if actual_sha in seen_digests:
            raise CallbackError(f'R04_ARCHIVE_SUBSTITUTION_DETECTED:{key}')
        seen_digests.add(actual_sha)
        verified[key] = actual_sha

    return verified


def verify_task_session_provenance(
    *,
    provenance_db_path: Path | str | None,
    task_id: str,
    session_id: str,
    plan_sha256: str,
) -> dict[str, Any]:
    """CB-R02-02: Independently verify authoritative TASK_ID -> Proposal -> Admission -> Session
    provenance from a durable SQLite store in read-only mode. Fails closed with
    TASK_SESSION_PROVENANCE_UNAVAILABLE if no valid provenance store or binding exists.
    Never accepts unauthenticated caller-supplied mappings or infers identity from timestamps/names.
    """
    if provenance_db_path is None or not str(provenance_db_path).strip():
        raise CallbackError('TASK_SESSION_PROVENANCE_UNAVAILABLE')
    p = Path(provenance_db_path)
    if not p.is_file() or p.is_symlink():
        raise CallbackError('TASK_SESSION_PROVENANCE_UNAVAILABLE')

    uri = f'file:{p.as_posix()}?mode=ro'
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
            }
            required_tables = {'proposals', 'admissions', 'handoff_sessions'}
            if not required_tables.issubset(tables):
                raise CallbackError('TASK_SESSION_PROVENANCE_UNAVAILABLE')

            prop_rows = conn.execute(
                'SELECT task_id, repository_id, issue_id, payload_sha256, canonical_digest, status '
                'FROM proposals WHERE task_id = ?;',
                (task_id,),
            ).fetchall()
            adm_rows = conn.execute(
                'SELECT task_id, permit_id, status FROM admissions WHERE task_id = ?;',
                (task_id,),
            ).fetchall()
            by_task = conn.execute(
                'SELECT task_id, session_id, plan_sha256, permit_id FROM handoff_sessions WHERE task_id = ?;',
                (task_id,),
            ).fetchall()
            by_session = conn.execute(
                'SELECT task_id, session_id, plan_sha256, permit_id FROM handoff_sessions WHERE session_id = ?;',
                (session_id,),
            ).fetchall()
        finally:
            conn.close()
    except CallbackError:
        raise
    except sqlite3.Error as exc:
        raise CallbackError(f'TASK_SESSION_PROVENANCE_READ_FAILED:{type(exc).__name__}') from None

    if len(prop_rows) != 1 or len(adm_rows) != 1:
        raise CallbackError('TASK_SESSION_PROVENANCE_UNAVAILABLE')
    if len(by_task) > 1 or len(by_session) > 1:
        raise CallbackError('TASK_SESSION_PROVENANCE_CONFLICT')
    if len(by_task) == 0 and len(by_session) == 0:
        raise CallbackError('TASK_SESSION_PROVENANCE_UNAVAILABLE')
    if len(by_task) == 1 and len(by_session) == 0:
        raise CallbackError('TASK_SESSION_PROVENANCE_SESSION_MISMATCH')
    if len(by_task) == 0 and len(by_session) == 1:
        raise CallbackError('TASK_SESSION_PROVENANCE_TASK_MISMATCH')

    h_task = dict(by_task[0])
    h_sess = dict(by_session[0])
    if h_task['task_id'] != h_sess['task_id'] or h_task['session_id'] != h_sess['session_id']:
        raise CallbackError('TASK_SESSION_PROVENANCE_CONFLICT')
    if h_task['session_id'] != session_id:
        raise CallbackError('TASK_SESSION_PROVENANCE_SESSION_MISMATCH')
    if h_task['plan_sha256'] != plan_sha256:
        raise CallbackError('TASK_SESSION_PROVENANCE_PLAN_MISMATCH')

    return {
        'provenance_verified': True,
        'task_id': task_id,
        'session_id': session_id,
        'plan_sha256': plan_sha256,
        'proposal_repository_id': prop_rows[0]['repository_id'],
        'proposal_issue_id': prop_rows[0]['issue_id'],
        'admission_permit_id': adm_rows[0]['permit_id'],
    }


def read_r04_live_authority_evidence(authority_db_path: Path | str) -> dict[str, Any]:
    """Independently read and validate an already-completed R04 AuthorityStore (`authority.db`)
    using SQLite mode=ro AND verify all 4 actual archive files on disk (CB-R02-01).
    """
    p = Path(authority_db_path)
    if not p.is_file() or p.is_symlink():
        raise CallbackError('R04_AUTHORITY_DB_MISSING')
    uri = f'file:{p.as_posix()}?mode=ro'
    try:
        c = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            row = c.execute('SELECT record FROM meta WHERE id = 1;').fetchone()
        finally:
            c.close()
    except sqlite3.Error as exc:
        raise CallbackError(f'R04_AUTHORITY_DB_READ_FAILED:{type(exc).__name__}') from None
    if row is None or not row[0]:
        raise CallbackError('R04_AUTHORITY_RECORD_MISSING')
    raw = row[0].decode('utf-8') if isinstance(row[0], (bytes, bytearray)) else str(row[0])
    try:
        rec = json.loads(raw)
    except ValueError:
        raise CallbackError('R04_AUTHORITY_RECORD_INVALID_JSON') from None
    if not isinstance(rec, dict):
        raise CallbackError('R04_AUTHORITY_RECORD_NOT_DICT')

    if rec.get('status') != 'COMPLETE':
        raise CallbackError(f"R04_TERMINAL_STATE_NOT_COMPLETE:{rec.get('status')}")
    if rec.get('active_reservation') is not None:
        raise CallbackError('R04_ACTIVE_RESERVATION_UNRESOLVED')
    session_id = rec.get('session_id')
    db_uuid = rec.get('db_uuid')
    plan_sha = rec.get('plan_sha256')
    cand_sha = rec.get('candidate_sha256')
    if not isinstance(session_id, str) or not session_id:
        raise CallbackError('R04_SESSION_ID_MISSING')
    if not isinstance(db_uuid, str) or not db_uuid:
        raise CallbackError('R04_DB_UUID_MISSING')
    if not isinstance(plan_sha, str) or not HEX64_RE.fullmatch(plan_sha):
        raise CallbackError('R04_PLAN_SHA256_INVALID')
    if not isinstance(cand_sha, str) or not HEX64_RE.fullmatch(cand_sha):
        raise CallbackError('R04_CANDIDATE_SHA256_MISSING_OR_INVALID')

    permit = rec.get('permit')
    if not isinstance(permit, dict):
        raise CallbackError('R04_PERMIT_METADATA_MISSING')
    if permit.get('mode') != 'LIVE_BOUNDED':
        raise CallbackError(f"R04_PERMIT_MODE_MISMATCH:{permit.get('mode')}")
    live_auth = permit.get('live_authorized')
    if type(live_auth) is not bool or live_auth is not True:
        raise CallbackError('R04_PERMIT_LIVE_AUTHORIZED_INVALID')
    permit_id = permit.get('permit_id')
    if not isinstance(permit_id, str) or not permit_id.strip():
        raise CallbackError('R04_PERMIT_ID_MISSING')
    if permit.get('session_id') != session_id:
        raise CallbackError('R04_PERMIT_SESSION_MISMATCH')
    if permit.get('authority_db_uuid') != db_uuid:
        raise CallbackError('R04_PERMIT_DB_UUID_MISMATCH')
    if permit.get('plan_sha256') != plan_sha:
        raise CallbackError('R04_PERMIT_PLAN_MISMATCH')
    if permit.get('candidate_sha256') != cand_sha:
        raise CallbackError('R04_PERMIT_CANDIDATE_MISMATCH')
    consent_proof = permit.get('consent_proof_sha256')
    if not isinstance(consent_proof, str) or not HEX64_RE.fullmatch(consent_proof):
        raise CallbackError('R04_PERMIT_CONSENT_PROOF_INVALID')

    steps = rec.get('steps') or []
    if len(steps) != 2 or [s.get('step') for s in steps] != ['A', 'B']:
        raise CallbackError('R04_STEPS_STRUCTURE_INVALID')
    if [s.get('phase') for s in steps] != ['RELEASED', 'RELEASED']:
        raise CallbackError('R04_STEPS_NOT_RELEASED')
    hist = rec.get('history') or []
    a_rel = next((i for i, h in enumerate(hist) if h.get('step') == 'A' and h.get('to') == 'RELEASED'), None)
    b_first = next((i for i, h in enumerate(hist) if h.get('step') == 'B'), None)
    if a_rel is None or b_first is None or not (a_rel < b_first):
        raise CallbackError('R04_CAUSAL_ORDER_INVALID')

    # CB-R02-01: Verify all 4 ACTUAL archive files on disk byte-for-byte
    archives = _verify_four_archive_files_on_disk(rec.get('workspace_path'), steps)
    archive_bundle_sha = compute_archive_bundle_sha256(archives)

    dispatch_auth = bool(
        live_auth is True
        and all(isinstance(s.get('dispatch_confirmed_at'), str) and bool(s['dispatch_confirmed_at']) for s in steps)
    )
    if not dispatch_auth:
        raise CallbackError('R04_DISPATCH_EVIDENCE_INCOMPLETE')

    return {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'terminal_state': 'COMPLETE',
        'permit_id': permit_id,
        'consent_proof_sha256': consent_proof,
        'authorization_origin': R04_LIVE_AUTH_ORIGIN,
        'live_authorized': True,
        'dispatch_authorized': True,
        'archives': archives,
        'archive_bundle_sha256': archive_bundle_sha,
    }


def _verify_sandbox_bindings(task_id: str, cdict: dict[str, Any], hdict: dict[str, Any]) -> None:
    """SANDBOX_MOCKED independent 9-point binding verification."""
    if cdict.get('execution_mode') != MODE_SANDBOX_MOCKED:
        raise CallbackError('CALLBACK_EXECUTION_MODE_MISMATCH')
    if cdict.get('terminal_state') != 'COMPLETE_MOCKED':
        raise CallbackError('CALLBACK_TERMINAL_STATE_MISMATCH')
    if cdict.get('authorization_origin') != MOCK_AUTH_ORIGIN:
        raise CallbackError('CALLBACK_AUTHORIZATION_ORIGIN_INVALID')
    if cdict.get('task_id') != task_id or hdict.get('task_id') != task_id:
        raise CallbackError('CALLBACK_TASK_MISMATCH')
    if hdict.get('status') != 'COMPLETE_MOCKED':
        raise CallbackError(f"CALLBACK_HANDOFF_STATE_INVALID:{hdict.get('status')}")
    if cdict.get('session_id') != hdict.get('session_id'):
        raise CallbackError('CALLBACK_SESSION_MISMATCH')
    if cdict.get('plan_sha256') != hdict.get('plan_sha256'):
        raise CallbackError('CALLBACK_PLAN_MISMATCH')
    if cdict.get('live_authorized') != 0 or hdict.get('live_authorized') != 0:
        raise CallbackError('CALLBACK_LIVE_AUTHORIZED_VIOLATION')
    if cdict.get('dispatch_authorized') != 0 or hdict.get('dispatch_authorized') != 0:
        raise CallbackError('CALLBACK_DISPATCH_AUTHORIZED_VIOLATION')
    recomputed_sha = hashlib.sha256(str(cdict['result_json']).encode('utf-8')).hexdigest()
    if not hmac.compare_digest(recomputed_sha, str(cdict['result_sha256'])):
        raise CallbackError('CALLBACK_STORED_DIGEST_TAMPERED')
    expected_bundle_sha = compute_archive_bundle_sha256(hdict)
    if not hmac.compare_digest(expected_bundle_sha, str(cdict['archive_bundle_sha256'])):
        raise CallbackError('CALLBACK_ARCHIVE_BUNDLE_MISMATCH')


def _verify_callback_bindings(task_id: str, cdict: dict[str, Any], hdict: dict[str, Any]) -> None:
    """Backward-compatible wrapper for R01.1 SANDBOX_MOCKED unit tests."""
    norm = {
        'execution_mode': MODE_SANDBOX_MOCKED,
        'terminal_state': 'COMPLETE_MOCKED',
        'authorization_origin': MOCK_AUTH_ORIGIN,
        **cdict,
    }
    _verify_sandbox_bindings(task_id, norm, hdict)


def _verify_r04_live_bindings(task_id: str, cdict: dict[str, Any]) -> None:
    """R04_LIVE_BOUNDED independent verification: re-verifies authority.db (mode=ro),
    all 4 actual archive files on disk (CB-R02-01), and TASK_ID provenance (CB-R02-02).
    """
    if cdict.get('execution_mode') != MODE_R04_LIVE_BOUNDED:
        raise CallbackError('CALLBACK_EXECUTION_MODE_MISMATCH')
    if cdict.get('terminal_state') != 'COMPLETE':
        raise CallbackError('CALLBACK_TERMINAL_STATE_MISMATCH')
    if cdict.get('authorization_origin') != R04_LIVE_AUTH_ORIGIN:
        raise CallbackError('CALLBACK_AUTHORIZATION_ORIGIN_INVALID')
    if cdict.get('task_id') != task_id:
        raise CallbackError('CALLBACK_TASK_MISMATCH')
    auth_path = cdict.get('authority_db_path')
    if not isinstance(auth_path, str) or not auth_path:
        raise CallbackError('R04_AUTHORITY_DB_PATH_MISSING')
    ev = read_r04_live_authority_evidence(auth_path)
    verify_task_session_provenance(
        provenance_db_path=cdict.get('provenance_db_path'),
        task_id=task_id,
        session_id=ev['session_id'],
        plan_sha256=ev['plan_sha256'],
    )
    if cdict.get('session_id') != ev['session_id']:
        raise CallbackError('CALLBACK_SESSION_MISMATCH')
    if cdict.get('plan_sha256') != ev['plan_sha256']:
        raise CallbackError('CALLBACK_PLAN_MISMATCH')
    if cdict.get('candidate_sha256') != ev['candidate_sha256']:
        raise CallbackError('CALLBACK_CANDIDATE_MISMATCH')
    if cdict.get('permit_id') != ev['permit_id']:
        raise CallbackError('CALLBACK_PERMIT_MISMATCH')
    if bool(cdict.get('live_authorized')) is not ev['live_authorized']:
        raise CallbackError('CALLBACK_LIVE_AUTHORIZED_TAMPERED')
    if bool(cdict.get('dispatch_authorized')) is not ev['dispatch_authorized']:
        raise CallbackError('CALLBACK_DISPATCH_AUTHORIZED_TAMPERED')
    recomputed_sha = hashlib.sha256(str(cdict['result_json']).encode('utf-8')).hexdigest()
    if not hmac.compare_digest(recomputed_sha, str(cdict['result_sha256'])):
        raise CallbackError('CALLBACK_STORED_DIGEST_TAMPERED')
    if not hmac.compare_digest(ev['archive_bundle_sha256'], str(cdict['archive_bundle_sha256'])):
        raise CallbackError('CALLBACK_ARCHIVE_BUNDLE_MISMATCH')


class SupervisorCallbackAdapter:
    """R02.1 (Schema v2.1) Supervisor Callback Adapter supporting SANDBOX_MOCKED and R04_LIVE_BOUNDED."""

    def __init__(
        self,
        handoff: ProposalHandoffAdapter | None = None,
        *,
        db_path: Path | str | None = None,
        execution_mode: str = MODE_SANDBOX_MOCKED,
        trusted_clock: TrustedClock | None = None,
    ):
        if execution_mode not in VALID_EXECUTION_MODES:
            raise CallbackError('CALLBACK_EXECUTION_MODE_INVALID')
        self.execution_mode = execution_mode
        if execution_mode == MODE_SANDBOX_MOCKED:
            if not isinstance(handoff, ProposalHandoffAdapter):
                raise CallbackError('VALID_HANDOFF_ADAPTER_REQUIRED')
            self.handoff: ProposalHandoffAdapter | None = handoff
            self.db_path = Path(handoff.gate.registry.db_path)
            self._clock: TrustedClock = trusted_clock if trusted_clock is not None else handoff._clock
        else:
            if handoff is not None:
                raise CallbackError('R04_LIVE_MODE_FORBIDS_SANDBOX_HANDOFF')
            if db_path is None:
                raise CallbackError('R04_LIVE_CALLBACK_DB_PATH_REQUIRED')
            self.handoff = None
            self.db_path = Path(db_path)
            self._clock = trusted_clock if trusted_clock is not None else SystemUtcClock()
        self._init_callback_schema()

    @classmethod
    def for_r04_live(cls, db_path: Path | str, *, trusted_clock: TrustedClock | None = None) -> 'SupervisorCallbackAdapter':
        return cls(handoff=None, db_path=db_path, execution_mode=MODE_R04_LIVE_BOUNDED, trusted_clock=trusted_clock)

    def _connect(self) -> sqlite3.Connection:
        if self.handoff is not None:
            return self.handoff.gate.registry._connect()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.execute('PRAGMA foreign_keys = ON;')
        conn.execute('PRAGMA synchronous = FULL;')
        return conn

    def _verify_callback_schema(self, conn: sqlite3.Connection) -> None:
        if self.handoff is not None:
            self.handoff._verify_handoff_schema(conn)
        meta_tbl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='callback_meta';"
        ).fetchone()
        if meta_tbl is None or not meta_tbl[0]:
            raise CallbackDatabaseError('CALLBACK_TABLE_MISSING:callback_meta')
        meta = [tuple(r) for r in conn.execute('SELECT id, schema_version, domain FROM callback_meta;').fetchall()]
        if meta and meta[0][1] in ('1.0', '2.0'):
            raise CallbackDatabaseError('CALLBACK_SILENT_MIGRATION_FORBIDDEN')
        if meta != [(1, CALLBACK_SCHEMA_VERSION, CALLBACK_DOMAIN)]:
            raise CallbackDatabaseError('CALLBACK_META_MISMATCH')
        for tbl, exp_sha in EXPECTED_CALLBACK_DDLS.items():
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?;", (tbl,)
            ).fetchone()
            if row is None or not row[0]:
                raise CallbackDatabaseError(f'CALLBACK_TABLE_MISSING:{tbl}')
            if _canonical_ddl_sha256(str(row[0])) != exp_sha:
                raise CallbackDatabaseError(f'CALLBACK_SCHEMA_MISMATCH:{tbl}')

    def _init_callback_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            if self.handoff is not None:
                self.handoff._verify_handoff_schema(conn)
            exists = conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='callback_meta';"
            ).fetchone()[0]
            if exists == 0:
                conn.execute(CALLBACK_META_DDL + ';')
                conn.execute(SUPERVISOR_CALLBACKS_DDL + ';')
                conn.execute(CALLBACK_JOURNAL_DDL + ';')
                conn.execute(
                    'INSERT INTO callback_meta (id, schema_version, domain) VALUES (1, ?, ?);',
                    (CALLBACK_SCHEMA_VERSION, CALLBACK_DOMAIN),
                )
            self._verify_callback_schema(conn)
            conn.execute('COMMIT;')
        except (CallbackDatabaseError, HandoffDatabaseError):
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
            raise CallbackDatabaseError(f'CALLBACK_INIT_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

    @staticmethod
    def _log(conn: sqlite3.Connection, task_id: str, callback_id: str | None, event: str, at: str, detail: str | None = None) -> None:
        conn.execute(
            'INSERT INTO callback_journal (task_id, callback_id, event, at, detail) VALUES (?, ?, ?, ?, ?);',
            (task_id, callback_id, event, at, detail),
        )

    def submit_callback(
        self,
        *,
        task_id: str,
        session_id: str,
        result_payload: dict[str, Any],
        expected_result_sha256: str,
        callback_id: str | None = None,
        candidate_sha256: str | None = None,
    ) -> dict[str, Any]:
        """SANDBOX_MOCKED callback submission (preserves R01.1 call signature & invariants)."""
        if self.execution_mode != MODE_SANDBOX_MOCKED or self.handoff is None:
            raise CallbackError('USE_SUBMIT_R04_LIVE_CALLBACK_FOR_LIVE_MODE')
        if not isinstance(expected_result_sha256, str) or not HEX64_RE.fullmatch(expected_result_sha256):
            raise CallbackError('EXPECTED_RESULT_SHA256_INVALID')
        raw_bytes = canonical_result_bytes(result_payload)
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not hmac.compare_digest(actual_sha, expected_result_sha256):
            raise CallbackError('CALLBACK_RESULT_DIGEST_MISMATCH')

        cid = callback_id if callback_id is not None else 'CBK-' + secrets.token_hex(12)
        if not isinstance(cid, str) or not re.fullmatch(r'CBK-[A-Za-z0-9_-]{8,48}', cid):
            raise CallbackError('CALLBACK_ID_INVALID')
        if candidate_sha256 is not None and (not isinstance(candidate_sha256, str) or not HEX64_RE.fullmatch(candidate_sha256)):
            raise CallbackError('CALLBACK_CANDIDATE_SHA256_INVALID')

        now = self._clock.now_utc()
        conn = self._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_callback_schema(conn)

            hrow = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
            if hrow is None:
                raise CallbackError('OUT_OF_ORDER_CALLBACK_NO_HANDOFF')
            hdict = dict(hrow)
            if hdict['status'] != 'COMPLETE_MOCKED':
                raise CallbackError(f"OUT_OF_ORDER_CALLBACK_HANDOFF_STATE:{hdict['status']}")
            if hdict['session_id'] != session_id:
                raise CallbackError('CALLBACK_SESSION_MISMATCH')
            if hdict['live_authorized'] != 0 or hdict['dispatch_authorized'] != 0:
                raise CallbackError('CALLBACK_AUTHORIZATION_FLAG_VIOLATION')
            if hdict.get('authorization_origin') != MOCK_AUTH_ORIGIN:
                raise CallbackError('CALLBACK_AUTHORIZATION_ORIGIN_INVALID')

            archive_bundle_sha = compute_archive_bundle_sha256(hdict)

            existing = conn.execute(
                'SELECT callback_id, execution_mode FROM supervisor_callbacks WHERE task_id = ? OR session_id = ? OR callback_id = ?;',
                (task_id, session_id, cid),
            ).fetchone()
            if existing is not None:
                if existing['execution_mode'] != MODE_SANDBOX_MOCKED:
                    raise CallbackError('CROSS_MODE_REPLAY_REJECTED')
                raise CallbackError('DUPLICATE_CALLBACK_REJECTED')

            conn.execute(
                """INSERT INTO supervisor_callbacks (
                    callback_id, task_id, session_id, execution_mode, terminal_state, authorization_origin,
                    permit_id, plan_sha256, candidate_sha256, authority_db_path, provenance_db_path,
                    result_sha256, result_json, archive_bundle_sha256, state, ack_id, acknowledged_at,
                    live_authorized, dispatch_authorized, created_at, updated_at, reason
                ) VALUES (?, ?, ?, ?, 'COMPLETE_MOCKED', ?, ?, ?, ?, NULL, NULL, ?, ?, ?, 'CALLBACK_RECEIVED', NULL, NULL, 0, 0, ?, ?, NULL);""",
                (
                    cid, task_id, session_id, MODE_SANDBOX_MOCKED, MOCK_AUTH_ORIGIN,
                    hdict['permit_id'], hdict['plan_sha256'], candidate_sha256,
                    actual_sha, raw_bytes.decode('utf-8'), archive_bundle_sha, now, now,
                ),
            )
            self._log(conn, task_id, cid, 'CALLBACK_PERSISTED', now, actual_sha)
            conn.execute('COMMIT;')
        except (CallbackError, CallbackDatabaseError, HandoffDatabaseError):
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except sqlite3.IntegrityError:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise CallbackError('DUPLICATE_CALLBACK_REJECTED') from None
        except sqlite3.Error as exc:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise CallbackDatabaseError(f'CALLBACK_SUBMIT_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

        return {
            'callback_id': cid,
            'task_id': task_id,
            'session_id': session_id,
            'execution_mode': MODE_SANDBOX_MOCKED,
            'terminal_state': 'COMPLETE_MOCKED',
            'authorization_origin': MOCK_AUTH_ORIGIN,
            'plan_sha256': hdict['plan_sha256'],
            'result_sha256': actual_sha,
            'archive_bundle_sha256': archive_bundle_sha,
            'state': 'CALLBACK_RECEIVED',
            'live_authorized': False,
            'dispatch_authorized': False,
            'created_at': now,
        }

    def submit_r04_live_callback(
        self,
        *,
        task_id: str,
        expected_session_id: str,
        expected_plan_sha256: str,
        expected_candidate_sha256: str,
        authority_db_path: Path | str,
        provenance_db_path: Path | str | None,
        result_payload: dict[str, Any],
        expected_result_sha256: str,
        callback_id: str | None = None,
    ) -> dict[str, Any]:
        """R04_LIVE_BOUNDED callback submission: independently verifies authority.db (mode=ro),
        all 4 actual archive files on disk (CB-R02-01), and authoritative TASK_ID -> Proposal ->
        Admission -> R04 session_id provenance (CB-R02-02).
        """
        if self.execution_mode != MODE_R04_LIVE_BOUNDED:
            raise CallbackError('R04_LIVE_MODE_REQUIRED')
        if not isinstance(task_id, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{4,96}', task_id):
            raise CallbackError('CALLBACK_TASK_ID_INVALID')
        if not isinstance(expected_result_sha256, str) or not HEX64_RE.fullmatch(expected_result_sha256):
            raise CallbackError('EXPECTED_RESULT_SHA256_INVALID')
        if not isinstance(expected_candidate_sha256, str) or not HEX64_RE.fullmatch(expected_candidate_sha256):
            raise CallbackError('R04_CANDIDATE_SHA256_MISSING_OR_INVALID')

        raw_bytes = canonical_result_bytes(result_payload)
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not hmac.compare_digest(actual_sha, expected_result_sha256):
            raise CallbackError('CALLBACK_RESULT_DIGEST_MISMATCH')

        cid = callback_id if callback_id is not None else 'CBK-' + secrets.token_hex(12)
        if not isinstance(cid, str) or not re.fullmatch(r'CBK-[A-Za-z0-9_-]{8,48}', cid):
            raise CallbackError('CALLBACK_ID_INVALID')

        # CB-R02-01: Read authority.db (mode=ro) AND verify all 4 actual archive files on disk
        auth_resolved = str(Path(authority_db_path).resolve())
        ev = read_r04_live_authority_evidence(auth_resolved)

        if ev['session_id'] != expected_session_id:
            raise CallbackError('CALLBACK_SESSION_MISMATCH')
        if ev['plan_sha256'] != expected_plan_sha256:
            raise CallbackError('CALLBACK_PLAN_MISMATCH')
        if ev['candidate_sha256'] != expected_candidate_sha256:
            raise CallbackError('CALLBACK_CANDIDATE_MISMATCH')

        # CB-R02-02: Verify authoritative TASK_ID -> Proposal -> Admission -> Session provenance
        if provenance_db_path is None or not str(provenance_db_path).strip():
            raise CallbackError('TASK_SESSION_PROVENANCE_UNAVAILABLE')
        prov_resolved = str(Path(provenance_db_path).resolve())
        verify_task_session_provenance(
            provenance_db_path=prov_resolved,
            task_id=task_id,
            session_id=ev['session_id'],
            plan_sha256=ev['plan_sha256'],
        )

        now = self._clock.now_utc()
        conn = self._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_callback_schema(conn)

            existing = conn.execute(
                'SELECT callback_id, execution_mode FROM supervisor_callbacks WHERE task_id = ? OR session_id = ? OR callback_id = ?;',
                (task_id, ev['session_id'], cid),
            ).fetchone()
            if existing is not None:
                if existing['execution_mode'] != MODE_R04_LIVE_BOUNDED:
                    raise CallbackError('CROSS_MODE_REPLAY_REJECTED')
                raise CallbackError('DUPLICATE_CALLBACK_REJECTED')

            conn.execute(
                """INSERT INTO supervisor_callbacks (
                    callback_id, task_id, session_id, execution_mode, terminal_state, authorization_origin,
                    permit_id, plan_sha256, candidate_sha256, authority_db_path, provenance_db_path,
                    result_sha256, result_json, archive_bundle_sha256, state, ack_id, acknowledged_at,
                    live_authorized, dispatch_authorized, created_at, updated_at, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CALLBACK_RECEIVED', NULL, NULL, ?, ?, ?, ?, NULL);""",
                (
                    cid, task_id, ev['session_id'], MODE_R04_LIVE_BOUNDED, ev['terminal_state'],
                    ev['authorization_origin'], ev['permit_id'], ev['plan_sha256'], ev['candidate_sha256'],
                    auth_resolved, prov_resolved, actual_sha, raw_bytes.decode('utf-8'),
                    ev['archive_bundle_sha256'], 1 if ev['live_authorized'] else 0,
                    1 if ev['dispatch_authorized'] else 0, now, now,
                ),
            )
            self._log(conn, task_id, cid, 'CALLBACK_PERSISTED', now, actual_sha)
            conn.execute('COMMIT;')
        except (CallbackError, CallbackDatabaseError):
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except sqlite3.IntegrityError:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise CallbackError('DUPLICATE_CALLBACK_REJECTED') from None
        except sqlite3.Error as exc:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise CallbackDatabaseError(f'CALLBACK_SUBMIT_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

        return {
            'callback_id': cid,
            'task_id': task_id,
            'session_id': ev['session_id'],
            'execution_mode': MODE_R04_LIVE_BOUNDED,
            'terminal_state': ev['terminal_state'],
            'authorization_origin': ev['authorization_origin'],
            'permit_id': ev['permit_id'],
            'plan_sha256': ev['plan_sha256'],
            'candidate_sha256': ev['candidate_sha256'],
            'result_sha256': actual_sha,
            'archive_bundle_sha256': ev['archive_bundle_sha256'],
            'state': 'CALLBACK_RECEIVED',
            'live_authorized': ev['live_authorized'],
            'dispatch_authorized': ev['dispatch_authorized'],
            'created_at': now,
        }

    def readback_and_verify(self, task_id: str) -> dict[str, Any]:
        """Independent SQLite mode=ro readback + mode-specific full binding verification."""
        uri = f'file:{self.db_path.as_posix()}?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            self._verify_callback_schema(conn)
            crow = conn.execute('SELECT * FROM supervisor_callbacks WHERE task_id = ?;', (task_id,)).fetchone()
            if crow is None:
                raise CallbackError('CALLBACK_MISSING')
            cdict = dict(crow)
            hdict = None
            if cdict['execution_mode'] == MODE_SANDBOX_MOCKED:
                hrow = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
                if hrow is None:
                    raise CallbackError('CALLBACK_HANDOFF_MISSING')
                hdict = dict(hrow)
        finally:
            conn.close()

        if cdict['execution_mode'] != self.execution_mode:
            raise CallbackError('CALLBACK_EXECUTION_MODE_MISMATCH')
        if cdict['state'] == 'UNCERTAIN_CALLBACK':
            raise CallbackError('CALLBACK_UNCERTAIN_FAIL_CLOSED')

        if self.execution_mode == MODE_SANDBOX_MOCKED:
            assert hdict is not None
            _verify_sandbox_bindings(task_id, cdict, hdict)
        else:
            _verify_r04_live_bindings(task_id, cdict)

        return {
            'verified': True,
            'callback_id': cdict['callback_id'],
            'task_id': cdict['task_id'],
            'session_id': cdict['session_id'],
            'execution_mode': cdict['execution_mode'],
            'terminal_state': cdict['terminal_state'],
            'authorization_origin': cdict['authorization_origin'],
            'permit_id': cdict['permit_id'],
            'plan_sha256': cdict['plan_sha256'],
            'candidate_sha256': cdict['candidate_sha256'],
            'result_sha256': cdict['result_sha256'],
            'archive_bundle_sha256': cdict['archive_bundle_sha256'],
            'result_payload': json.loads(cdict['result_json']),
            'state': cdict['state'],
            'ack_id': cdict['ack_id'],
            'acknowledged_at': cdict['acknowledged_at'],
            'live_authorized': bool(cdict['live_authorized']),
            'dispatch_authorized': bool(cdict['dispatch_authorized']),
        }

    def acknowledge(self, task_id: str, *, _fault: str | None = None) -> dict[str, Any]:
        """Atomic, concurrency-safe acknowledgment (CB-01) with full independent mode-specific
        binding verification (CB-02, CB-R02-01, CB-R02-02).
        """
        now = self._clock.now_utc()
        conn = self._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_callback_schema(conn)

            crow = conn.execute('SELECT * FROM supervisor_callbacks WHERE task_id = ?;', (task_id,)).fetchone()
            if crow is None:
                raise CallbackError('CALLBACK_MISSING')
            cdict = dict(crow)
            if cdict['execution_mode'] != self.execution_mode:
                raise CallbackError('CALLBACK_EXECUTION_MODE_MISMATCH')
            if cdict['state'] == 'UNCERTAIN_CALLBACK':
                raise CallbackError('CALLBACK_UNCERTAIN_FAIL_CLOSED')

            if self.execution_mode == MODE_SANDBOX_MOCKED:
                hrow = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
                if hrow is None:
                    raise CallbackError('CALLBACK_HANDOFF_MISSING')
                _verify_sandbox_bindings(task_id, cdict, dict(hrow))
            else:
                _verify_r04_live_bindings(task_id, cdict)

            if cdict['state'] == 'ACKNOWLEDGED':
                if not cdict.get('ack_id') or not cdict.get('acknowledged_at'):
                    raise CallbackDatabaseError('CALLBACK_ACK_METADATA_MISSING')
                self._log(conn, task_id, cdict['callback_id'], 'ACK_IDEMPOTENT_REPLAY', now, cdict['ack_id'])
                conn.execute('COMMIT;')
                return {
                    'task_id': task_id,
                    'callback_id': cdict['callback_id'],
                    'execution_mode': cdict['execution_mode'],
                    'terminal_state': cdict['terminal_state'],
                    'ack_id': cdict['ack_id'],
                    'acknowledged_at': cdict['acknowledged_at'],
                    'state': 'ACKNOWLEDGED',
                    'idempotent_replay': True,
                    'result_sha256': cdict['result_sha256'],
                    'archive_bundle_sha256': cdict['archive_bundle_sha256'],
                    'live_authorized': bool(cdict['live_authorized']),
                    'dispatch_authorized': bool(cdict['dispatch_authorized']),
                }

            if cdict['state'] == 'CALLBACK_RECEIVED':
                cur = conn.execute(
                    "UPDATE supervisor_callbacks SET state='CALLBACK_VERIFIED', updated_at=? "
                    "WHERE task_id=? AND state='CALLBACK_RECEIVED' AND ack_id IS NULL;",
                    (now, task_id),
                )
                if cur.rowcount != 1:
                    raise CallbackDatabaseError('CALLBACK_VERIFY_ROWCOUNT_MISMATCH')
                self._log(conn, task_id, cdict['callback_id'], 'CALLBACK_VERIFIED', now, cdict['result_sha256'])

            if _fault == 'CRASH_BEFORE_ACK':
                conn.execute('COMMIT;')
                raise RuntimeError('INJECTED_CRASH_BEFORE_ACK')

            ack_id = 'ACK-' + secrets.token_hex(12)
            ack_at = self._clock.now_utc()
            cur2 = conn.execute(
                "UPDATE supervisor_callbacks SET state='ACKNOWLEDGED', ack_id=?, acknowledged_at=?, updated_at=? "
                "WHERE task_id=? AND state='CALLBACK_VERIFIED' AND ack_id IS NULL;",
                (ack_id, ack_at, ack_at, task_id),
            )
            if cur2.rowcount != 1:
                raise CallbackDatabaseError('CALLBACK_ACK_ROWCOUNT_MISMATCH')
            self._log(conn, task_id, cdict['callback_id'], 'CALLBACK_ACKNOWLEDGED', ack_at, ack_id)
            conn.execute('COMMIT;')
        except (CallbackError, CallbackDatabaseError, HandoffDatabaseError):
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except RuntimeError:
            raise
        except sqlite3.Error as exc:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise CallbackDatabaseError(f'CALLBACK_ACK_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

        return {
            'task_id': task_id,
            'callback_id': cdict['callback_id'],
            'execution_mode': cdict['execution_mode'],
            'terminal_state': cdict['terminal_state'],
            'ack_id': ack_id,
            'acknowledged_at': ack_at,
            'state': 'ACKNOWLEDGED',
            'idempotent_replay': False,
            'result_sha256': cdict['result_sha256'],
            'archive_bundle_sha256': cdict['archive_bundle_sha256'],
            'live_authorized': bool(cdict['live_authorized']),
            'dispatch_authorized': bool(cdict['dispatch_authorized']),
        }

    def mark_uncertain(self, task_id: str, reason: str) -> str:
        """Fail-closed transition for uncertain callback state; never retries Worker."""
        now = self._clock.now_utc()
        conn = self._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_callback_schema(conn)
            cur = conn.execute(
                "UPDATE supervisor_callbacks SET state='UNCERTAIN_CALLBACK', reason=?, updated_at=? "
                "WHERE task_id=? AND state IN ('CALLBACK_RECEIVED','CALLBACK_VERIFIED');",
                (reason, now, task_id),
            )
            if cur.rowcount != 1:
                raise CallbackError('CALLBACK_UNCERTAIN_NOT_APPLICABLE')
            self._log(conn, task_id, None, 'CALLBACK_MARKED_UNCERTAIN', now, reason)
            conn.execute('COMMIT;')
        finally:
            conn.close()
        return 'UNCERTAIN_CALLBACK'

    def journal_events(self, task_id: str | None = None) -> list[dict[str, Any]]:
        uri = f'file:{self.db_path.as_posix()}?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            self._verify_callback_schema(conn)
            if task_id is None:
                rows = conn.execute('SELECT * FROM callback_journal ORDER BY seq;').fetchall()
            else:
                rows = conn.execute(
                    'SELECT * FROM callback_journal WHERE task_id = ? ORDER BY seq;', (task_id,)
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
