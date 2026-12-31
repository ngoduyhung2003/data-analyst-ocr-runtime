"""AB84D Authoritative Provenance Store V3 (Schema v3.0).

Single authoritative SQLite store (`provenance.db`) for Proposal -> Admission -> Handoff:
- Separate from Runtime R04 `authority.db` (immutable) and Supervisor `callback.db`.
- WAL initialized exclusively by authorized writer (`ProvenanceStoreV3.initialize()`).
- Supervisor verification uses `read_provenance_readonly()` with SQLite `mode=ro`,
  `PRAGMA query_only=ON`, single `BEGIN DEFERRED` snapshot, and zero write PRAGMAs.
- Separate `BEGIN IMMEDIATE` transactions per lifecycle step (no false distributed-transaction claims).
- Enforces Permit ID 3-way consistency, monotonic `handoff_seq`, execution_mode separation,
  and zero Worker re-execution on recovery.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Protocol

from provenance_anchor import (
    HEX64_RE,
    PROPOSAL_REPO_ID,
    PROVENANCE_DOMAIN,
    PROVENANCE_SCHEMA_VERSION,
    ProvenanceAnchorError,
    build_anchor_payload,
    verify_anchor_file,
    verify_canonical_path,
    write_anchor_exclusive,
)

MODE_SANDBOX_MOCKED = 'SANDBOX_MOCKED'
MODE_R04_LIVE_BOUNDED = 'R04_LIVE_BOUNDED'
VALID_EXECUTION_MODES = (MODE_SANDBOX_MOCKED, MODE_R04_LIVE_BOUNDED)

TASK_ID_RE = re.compile(r'^[A-Za-z0-9_.-]{4,96}$')
PERMIT_ID_RE = re.compile(r'^PRM-[A-Z0-9]{12,32}$')

PROVENANCE_META_DDL = """
CREATE TABLE provenance_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schema_version TEXT NOT NULL,
    domain TEXT NOT NULL,
    provenance_db_uuid TEXT NOT NULL,
    canonical_db_path TEXT NOT NULL,
    repository_id INTEGER NOT NULL CHECK (repository_id = 1507366094),
    initialized_at TEXT NOT NULL
)
""".strip()

PROPOSALS_DDL = """
CREATE TABLE proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL UNIQUE,
    repository_id INTEGER NOT NULL CHECK (repository_id = 1507366094),
    issue_id INTEGER NOT NULL,
    issue_number INTEGER NOT NULL,
    payload_sha256 TEXT NOT NULL,
    canonical_digest TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('RESERVED', 'ADMITTED', 'HALTED')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (repository_id, issue_id)
)
""".strip()

ADMISSIONS_DDL = """
CREATE TABLE admissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id INTEGER NOT NULL UNIQUE REFERENCES proposals(id),
    task_id TEXT NOT NULL UNIQUE,
    permit_id TEXT NOT NULL UNIQUE,
    authorization_origin TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    canonical_digest TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('ADMITTED', 'HANDOFF_RESERVED', 'HALTED', 'UNCERTAIN')),
    admitted_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
""".strip()

HANDOFF_SESSIONS_DDL = """
CREATE TABLE handoff_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_id INTEGER NOT NULL UNIQUE REFERENCES admissions(id),
    task_id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL UNIQUE,
    permit_id TEXT NOT NULL UNIQUE,
    execution_mode TEXT NOT NULL CHECK (execution_mode IN ('SANDBOX_MOCKED', 'R04_LIVE_BOUNDED')),
    plan_sha256 TEXT NOT NULL,
    candidate_sha256 TEXT NOT NULL,
    authority_db_uuid TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('HANDOFF_RESERVED', 'EXECUTING', 'COMPLETE', 'HALTED', 'UNCERTAIN')),
    reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
""".strip()

PROVENANCE_JOURNAL_DDL = """
CREATE TABLE provenance_journal (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    event TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT
)
""".strip()


def _canon_ddl_sha256(sql: str) -> str:
    norm = re.sub(r'\s+', ' ', sql or '').strip()
    return hashlib.sha256(norm.encode('utf-8')).hexdigest()


EXPECTED_V3_DDLS = {
    'provenance_meta': _canon_ddl_sha256(PROVENANCE_META_DDL),
    'proposals': _canon_ddl_sha256(PROPOSALS_DDL),
    'admissions': _canon_ddl_sha256(ADMISSIONS_DDL),
    'handoff_sessions': _canon_ddl_sha256(HANDOFF_SESSIONS_DDL),
    'provenance_journal': _canon_ddl_sha256(PROVENANCE_JOURNAL_DDL),
}


class ProvenanceError(ValueError):
    """Fail-closed validation, state transition, or binding error."""


class ProvenanceDatabaseError(RuntimeError):
    """Fail-closed SQLite, WAL, schema, or anchor verification error."""


class TrustedClock(Protocol):
    def now_utc(self) -> str: ...


class SystemUtcClock:
    def now_utc(self) -> str:
        return dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _verify_schema_and_meta(conn: sqlite3.Connection, expected_uuid: str, expected_db_path: str) -> None:
    tables = {
        r[0]: r[1]
        for r in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
        ).fetchall()
    }
    if set(tables.keys()) != set(EXPECTED_V3_DDLS.keys()):
        raise ProvenanceDatabaseError('PROVENANCE_SCHEMA_TABLE_SET_MISMATCH')
    for tbl, exp_sha in EXPECTED_V3_DDLS.items():
        if _canon_ddl_sha256(str(tables[tbl])) != exp_sha:
            raise ProvenanceDatabaseError(f'PROVENANCE_SCHEMA_DDL_MISMATCH:{tbl}')
    extras = conn.execute("SELECT name FROM sqlite_master WHERE type IN ('trigger','view');").fetchall()
    if extras:
        raise ProvenanceDatabaseError('PROVENANCE_SCHEMA_EXTRA_OBJECTS')
    rows = [
        tuple(r)
        for r in conn.execute(
            'SELECT id, schema_version, domain, provenance_db_uuid, canonical_db_path, repository_id '
            'FROM provenance_meta;'
        ).fetchall()
    ]
    if len(rows) != 1:
        raise ProvenanceDatabaseError('PROVENANCE_META_ROW_INVALID')
    rid, ver, dom, db_uuid, cpath, repo_id = rows[0]
    if (rid, ver, dom, repo_id) != (1, PROVENANCE_SCHEMA_VERSION, PROVENANCE_DOMAIN, PROPOSAL_REPO_ID):
        raise ProvenanceDatabaseError('PROVENANCE_META_MISMATCH')
    if db_uuid != expected_uuid:
        raise ProvenanceDatabaseError('PROVENANCE_DB_UUID_MISMATCH')
    if os.path.normcase(cpath) != os.path.normcase(expected_db_path):
        raise ProvenanceDatabaseError('PROVENANCE_CANONICAL_PATH_META_MISMATCH')


def _verify_r04_four_archives_on_disk(workspace_path: Any, steps: list[dict[str, Any]], history: list[dict[str, Any]]) -> dict[str, str]:
    """V3-01: Independently resolve and verify all 4 actual R04 archive files on disk
    (`issue-<A>.json`, `lifecycle-<A>.json`, `issue-<B>.json`, `lifecycle-<B>.json`)
    using canonical path checks (no symlinks, junctions, or traversal) and byte-level SHA-256.
    """
    if not isinstance(workspace_path, str) or not workspace_path.strip():
        raise ProvenanceError('R04_WORKSPACE_PATH_MISSING')
    try:
        ws = verify_canonical_path(workspace_path, must_exist=True, is_dir=True)
        archive_dir = verify_canonical_path(ws / 'state' / 'AB7_slot_archive', must_exist=True, is_dir=True)
    except ProvenanceAnchorError as exc:
        raise ProvenanceError(f'R04_ARCHIVE_PATH_INVALID:{exc}') from None

    if len(steps) != 2 or [s.get('step') for s in steps] != ['A', 'B']:
        raise ProvenanceError('R04_STEPS_STRUCTURE_INVALID')
    if [s.get('phase') for s in steps] != ['RELEASED', 'RELEASED']:
        raise ProvenanceError('R04_STEPS_NOT_RELEASED')

    a_rel = next((i for i, h in enumerate(history) if h.get('step') == 'A' and h.get('to') == 'RELEASED'), None)
    b_first = next((i for i, h in enumerate(history) if h.get('step') == 'B'), None)
    if a_rel is None or b_first is None or not (a_rel < b_first):
        raise ProvenanceError('R04_CAUSAL_ORDER_INVALID')

    issue_a = steps[0].get('issue')
    issue_b = steps[1].get('issue')
    for label, num in (('A', issue_a), ('B', issue_b)):
        if type(num) is not int or num <= 0:
            raise ProvenanceError(f'R04_STEP_ISSUE_NUMBER_INVALID:{label}')
    if issue_a == issue_b:
        raise ProvenanceError('R04_STEP_ISSUE_NUMBERS_COLLIDE')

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
            raise ProvenanceError(f'R04_ARCHIVE_METADATA_HASH_INVALID:{key}')
        if '/' in fname or '\\' in fname or '..' in fname:
            raise ProvenanceError(f'R04_ARCHIVE_PATH_TRAVERSAL:{key}')
        try:
            resolved = verify_canonical_path(archive_dir / fname, must_exist=True, is_dir=False)
        except ProvenanceAnchorError as exc:
            raise ProvenanceError(f'R04_ARCHIVE_FILE_INVALID:{key}:{exc}') from None
        if resolved.parent != archive_dir or resolved.name != fname:
            raise ProvenanceError(f'R04_ARCHIVE_PATH_AMBIGUOUS:{key}')
        if resolved in seen_paths:
            raise ProvenanceError(f'R04_ARCHIVE_PATH_DUPLICATE:{key}')
        seen_paths.add(resolved)

        actual_bytes = resolved.read_bytes()
        if not actual_bytes:
            raise ProvenanceError(f'R04_ARCHIVE_FILE_EMPTY:{key}')
        actual_sha = hashlib.sha256(actual_bytes).hexdigest()
        if not hmac.compare_digest(actual_sha, expected_sha):
            raise ProvenanceError(f'R04_ARCHIVE_CONTENT_HASH_MISMATCH:{key}')
        if actual_sha in seen_digests:
            raise ProvenanceError(f'R04_ARCHIVE_SUBSTITUTION_DETECTED:{key}')
        seen_digests.add(actual_sha)
        verified[key] = actual_sha
    return verified


class ProvenanceStoreV3:
    """Authorized writer for Provenance Store V3 (`provenance.db`)."""

    def __init__(
        self,
        anchor_path: Path | str,
        *,
        expected_anchor_sha256: str,
        trusted_clock: TrustedClock | None = None,
    ):
        self.anchor = verify_anchor_file(anchor_path, expected_anchor_sha256=expected_anchor_sha256)
        self.db_path = Path(self.anchor['resolved_db_path'])
        self.db_uuid = str(self.anchor['provenance_db_uuid'])
        self._clock: TrustedClock = trusted_clock if trusted_clock is not None else SystemUtcClock()
        # Verify schema + WAL on attach
        conn = self._connect_rw()
        try:
            conn.execute('BEGIN DEFERRED;')
            jm = conn.execute('PRAGMA journal_mode;').fetchone()[0]
            if str(jm).lower() != 'wal':
                raise ProvenanceDatabaseError(f'PROVENANCE_WAL_REQUIRED:{jm}')
            _verify_schema_and_meta(conn, self.db_uuid, str(self.db_path))
            conn.execute('COMMIT;')
        finally:
            conn.close()

    @classmethod
    def initialize(
        cls,
        db_path: Path | str,
        anchor_path: Path | str,
        *,
        trusted_clock: TrustedClock | None = None,
        _fault: str | None = None,
    ) -> dict[str, Any]:
        """One-shot exclusive initialization of provenance.db (WAL) + PROVENANCE_ANCHOR.json.

        Two separate filesystem files cannot be made crash-atomic across abrupt power loss.
        Never overwrites existing files, never auto-deletes ambiguous evidence after partial
        creation; use `recover_initialization()` for deterministic fail-closed recovery.
        """
        clock = trusted_clock if trusted_clock is not None else SystemUtcClock()
        dbp = verify_canonical_path(db_path, must_exist=False, is_dir=False)
        ap = verify_canonical_path(anchor_path, must_exist=False, is_dir=False)
        verify_canonical_path(dbp.parent, must_exist=True, is_dir=True)
        verify_canonical_path(ap.parent, must_exist=True, is_dir=True)
        if dbp.exists():
            raise ProvenanceDatabaseError('PROVENANCE_DB_ALREADY_EXISTS')
        if ap.exists():
            raise ProvenanceAnchorError('PROVENANCE_ANCHOR_ALREADY_EXISTS')

        if _fault == 'CRASH_BEFORE_DB_CREATE':
            raise RuntimeError('INJECTED_CRASH_BEFORE_DB_CREATE')

        now = clock.now_utc()
        db_uuid = str(uuid.uuid4())
        # Exclusive file creation ('xb')
        with dbp.open('xb'):
            pass

        if _fault == 'CRASH_AFTER_DB_CREATE':
            raise RuntimeError('INJECTED_CRASH_AFTER_DB_CREATE')

        conn = sqlite3.connect(str(dbp), timeout=10.0, isolation_level=None)
        try:
            jm = conn.execute('PRAGMA journal_mode = WAL;').fetchone()[0]
            if str(jm).lower() != 'wal':
                raise ProvenanceDatabaseError(f'PROVENANCE_WAL_INIT_FAILED:{jm}')
            conn.execute('PRAGMA synchronous = FULL;')
            conn.execute('PRAGMA foreign_keys = ON;')
            conn.execute('BEGIN IMMEDIATE;')
            conn.execute(PROVENANCE_META_DDL + ';')
            if _fault == 'CRASH_DURING_SCHEMA_CREATE':
                raise RuntimeError('INJECTED_CRASH_DURING_SCHEMA_CREATE')
            conn.execute(PROPOSALS_DDL + ';')
            conn.execute(ADMISSIONS_DDL + ';')
            conn.execute(HANDOFF_SESSIONS_DDL + ';')
            conn.execute(PROVENANCE_JOURNAL_DDL + ';')
            conn.execute(
                'INSERT INTO provenance_meta VALUES (1, ?, ?, ?, ?, ?, ?);',
                (PROVENANCE_SCHEMA_VERSION, PROVENANCE_DOMAIN, db_uuid, str(dbp), PROPOSAL_REPO_ID, now),
            )
            _verify_schema_and_meta(conn, db_uuid, str(dbp))
            conn.execute('COMMIT;')
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        finally:
            try:
                conn.close()
            except Exception:
                pass

        if _fault == 'CRASH_AFTER_DB_COMMIT':
            raise RuntimeError('INJECTED_CRASH_AFTER_DB_COMMIT')

        payload = build_anchor_payload(
            canonical_db_path=dbp,
            provenance_db_uuid=db_uuid,
            initialized_at=now,
        )
        _, anchor_sha = write_anchor_exclusive(
            ap,
            payload,
            _fault='CRASH_DURING_ANCHOR_WRITE' if _fault == 'CRASH_DURING_ANCHOR_WRITE' else None,
        )

        if _fault == 'CRASH_AFTER_ANCHOR_CREATE':
            raise RuntimeError('INJECTED_CRASH_AFTER_ANCHOR_CREATE')

        return {
            'db_path': str(dbp),
            'anchor_path': str(ap),
            'anchor_sha256': anchor_sha,
            'provenance_db_uuid': db_uuid,
            'initialized_at': now,
        }

    @classmethod
    def recover_initialization(cls, db_path: Path | str, anchor_path: Path | str) -> dict[str, Any]:
        """V3-02: Deterministic, fail-closed initialization recovery.
        - Never overwrites an existing DB or Anchor.
        - Never silently adopts an unverified/partial DB.
        - Never generates a replacement UUID for an existing initialized DB.
        - Never automatically deletes ambiguous evidence.
        """
        dbp = verify_canonical_path(db_path, must_exist=False, is_dir=False)
        ap = verify_canonical_path(anchor_path, must_exist=False, is_dir=False)
        db_exists = dbp.exists()
        ap_exists = ap.exists()

        if not db_exists and not ap_exists:
            return {'status': 'NOT_INITIALIZED_SAFE_TO_INIT', 'db_path': str(dbp), 'anchor_path': str(ap)}

        if not db_exists and ap_exists:
            raise ProvenanceDatabaseError('ORPHAN_ANCHOR_MANUAL_INSPECTION_REQUIRED')

        # DB exists: inspect strictly in mode=ro first
        def _inspect_db_ro() -> tuple[str, str]:
            try:
                c = sqlite3.connect(f'file:{dbp.as_posix()}?mode=ro', uri=True, timeout=5.0, isolation_level=None)
            except sqlite3.Error:
                raise ProvenanceDatabaseError('AMBIGUOUS_PARTIAL_DB_MANUAL_INSPECTION_REQUIRED') from None
            try:
                c.execute('PRAGMA query_only = ON;')
                c.execute('BEGIN DEFERRED;')
                jm = c.execute('PRAGMA journal_mode;').fetchone()[0]
                if str(jm).lower() != 'wal':
                    raise ProvenanceDatabaseError('AMBIGUOUS_PARTIAL_DB_MANUAL_INSPECTION_REQUIRED')
                rows = c.execute(
                    'SELECT provenance_db_uuid, initialized_at FROM provenance_meta WHERE id = 1;'
                ).fetchall()
                if len(rows) != 1:
                    raise ProvenanceDatabaseError('AMBIGUOUS_PARTIAL_DB_MANUAL_INSPECTION_REQUIRED')
                db_uuid, init_at = str(rows[0][0]), str(rows[0][1])
                _verify_schema_and_meta(c, db_uuid, str(dbp))
                c.execute('COMMIT;')
                return db_uuid, init_at
            except ProvenanceDatabaseError:
                raise ProvenanceDatabaseError('AMBIGUOUS_PARTIAL_DB_MANUAL_INSPECTION_REQUIRED') from None
            except sqlite3.Error:
                raise ProvenanceDatabaseError('AMBIGUOUS_PARTIAL_DB_MANUAL_INSPECTION_REQUIRED') from None
            finally:
                c.close()

        db_uuid, init_at = _inspect_db_ro()

        if db_exists and not ap_exists:
            # Valid committed DB + missing Anchor -> deterministically create Anchor using EXISTING UUID
            payload = build_anchor_payload(
                canonical_db_path=dbp,
                provenance_db_uuid=db_uuid,
                initialized_at=init_at,
            )
            _, anchor_sha = write_anchor_exclusive(ap, payload)
            return {
                'status': 'RECOVERED_ANCHOR_FROM_VALID_DB',
                'db_path': str(dbp),
                'anchor_path': str(ap),
                'anchor_sha256': anchor_sha,
                'provenance_db_uuid': db_uuid,
                'initialized_at': init_at,
            }

        # Both exist: verify Anchor JSON & exact UUID/path match; never overwrite/delete corrupt anchor
        raw = ap.read_bytes()
        actual_sha = hashlib.sha256(raw).hexdigest()
        try:
            anchor = verify_anchor_file(ap, expected_anchor_sha256=actual_sha, expected_canonical_db_path=dbp)
        except ProvenanceAnchorError:
            raise ProvenanceDatabaseError('AMBIGUOUS_PARTIAL_ANCHOR_MANUAL_INSPECTION_REQUIRED') from None
        if anchor['provenance_db_uuid'] != db_uuid:
            raise ProvenanceDatabaseError('AMBIGUOUS_PARTIAL_ANCHOR_MANUAL_INSPECTION_REQUIRED')
        return {
            'status': 'ALREADY_INITIALIZED_VERIFIED',
            'db_path': str(dbp),
            'anchor_path': str(ap),
            'anchor_sha256': actual_sha,
            'provenance_db_uuid': db_uuid,
            'initialized_at': anchor['initialized_at'],
        }

    def _connect_rw(self) -> sqlite3.Connection:
        verify_canonical_path(self.db_path, must_exist=True, is_dir=False)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.execute('PRAGMA synchronous = FULL;')
        conn.execute('PRAGMA foreign_keys = ON;')
        return conn

    @staticmethod
    def _log(conn: sqlite3.Connection, task_id: str, event: str, at: str, detail: str | None = None) -> None:
        conn.execute(
            'INSERT INTO provenance_journal (task_id, event, at, detail) VALUES (?, ?, ?, ?);',
            (task_id, event, at, detail),
        )

    # T1: Proposal creation
    def register_proposal(
        self,
        *,
        task_id: str,
        repository_id: int,
        issue_id: int,
        issue_number: int,
        payload_sha256: str,
        canonical_digest: str,
        expires_at: str,
    ) -> dict[str, Any]:
        if not isinstance(task_id, str) or not TASK_ID_RE.fullmatch(task_id):
            raise ProvenanceError('TASK_ID_INVALID')
        if repository_id != PROPOSAL_REPO_ID:
            raise ProvenanceError('REPOSITORY_ID_INVALID')
        if not (HEX64_RE.fullmatch(payload_sha256) and HEX64_RE.fullmatch(canonical_digest)):
            raise ProvenanceError('PROPOSAL_DIGEST_INVALID')
        now = self._clock.now_utc()
        conn = self._connect_rw()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            _verify_schema_and_meta(conn, self.db_uuid, str(self.db_path))
            cur = conn.execute(
                'INSERT INTO proposals (task_id, repository_id, issue_id, issue_number, '
                'payload_sha256, canonical_digest, expires_at, state, created_at, updated_at) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'RESERVED', ?, ?);",
                (task_id, repository_id, issue_id, issue_number, payload_sha256, canonical_digest, expires_at, now, now),
            )
            prop_id = cur.lastrowid
            self._log(conn, task_id, 'PROPOSAL_RESERVED', now, f'proposal_id={prop_id}')
            conn.execute('COMMIT;')
        except sqlite3.IntegrityError:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise ProvenanceError('DUPLICATE_TASK_OR_ISSUE') from None
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        finally:
            conn.close()
        return {'proposal_id': prop_id, 'task_id': task_id, 'state': 'RESERVED', 'created_at': now}

    # T2: Admission
    def record_admission(
        self,
        *,
        proposal_id: int,
        task_id: str,
        permit_id: str,
        authorization_origin: str,
        payload_sha256: str,
        canonical_digest: str,
        _fault: str | None = None,
    ) -> dict[str, Any]:
        if not isinstance(permit_id, str) or not PERMIT_ID_RE.fullmatch(permit_id):
            raise ProvenanceError('PERMIT_ID_INVALID')
        now = self._clock.now_utc()
        conn = self._connect_rw()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            _verify_schema_and_meta(conn, self.db_uuid, str(self.db_path))
            prow = conn.execute('SELECT * FROM proposals WHERE id = ?;', (proposal_id,)).fetchone()
            if prow is None:
                raise ProvenanceError('PROPOSAL_NOT_FOUND')
            if prow['task_id'] != task_id:
                raise ProvenanceError('ADMISSION_TASK_MISMATCH')
            if prow['state'] != 'RESERVED':
                raise ProvenanceError(f"PROPOSAL_STATE_NOT_RESERVED:{prow['state']}")
            if prow['payload_sha256'] != payload_sha256 or prow['canonical_digest'] != canonical_digest:
                raise ProvenanceError('ADMISSION_DIGEST_MISMATCH')

            cur = conn.execute(
                'INSERT INTO admissions (proposal_id, task_id, permit_id, authorization_origin, '
                'payload_sha256, canonical_digest, state, admitted_at, updated_at) '
                "VALUES (?, ?, ?, ?, ?, ?, 'ADMITTED', ?, ?);",
                (proposal_id, task_id, permit_id, authorization_origin, payload_sha256, canonical_digest, now, now),
            )
            adm_id = cur.lastrowid
            upd = conn.execute(
                "UPDATE proposals SET state='ADMITTED', updated_at=? WHERE id=? AND state='RESERVED';",
                (now, proposal_id),
            )
            if upd.rowcount != 1:
                raise ProvenanceDatabaseError('PROPOSAL_UPDATE_ROWCOUNT_MISMATCH')
            self._log(conn, task_id, 'ADMISSION_RECORDED', now, permit_id)
            if _fault == 'INTERRUPT_BEFORE_COMMIT':
                raise RuntimeError('INJECTED_TX_INTERRUPT')
            conn.execute('COMMIT;')
        except sqlite3.IntegrityError:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise ProvenanceError('DUPLICATE_ADMISSION_OR_PERMIT') from None
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        finally:
            conn.close()
        return {'admission_id': adm_id, 'task_id': task_id, 'permit_id': permit_id, 'state': 'ADMITTED'}

    # T3: Handoff reservation
    def reserve_handoff(
        self,
        *,
        admission_id: int,
        task_id: str,
        session_id: str,
        permit_id: str,
        execution_mode: str,
        plan_sha256: str,
        candidate_sha256: str,
        authority_db_uuid: str,
    ) -> dict[str, Any]:
        if execution_mode not in VALID_EXECUTION_MODES:
            raise ProvenanceError('EXECUTION_MODE_INVALID')
        if not (HEX64_RE.fullmatch(plan_sha256) and HEX64_RE.fullmatch(candidate_sha256)):
            raise ProvenanceError('HANDOFF_HASH_INVALID')
        try:
            uuid.UUID(session_id)
            uuid.UUID(authority_db_uuid)
        except Exception:
            raise ProvenanceError('HANDOFF_UUID_INVALID') from None

        now = self._clock.now_utc()
        conn = self._connect_rw()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            _verify_schema_and_meta(conn, self.db_uuid, str(self.db_path))
            arow = conn.execute('SELECT * FROM admissions WHERE id = ?;', (admission_id,)).fetchone()
            if arow is None:
                raise ProvenanceError('ADMISSION_NOT_FOUND')
            if arow['task_id'] != task_id:
                raise ProvenanceError('HANDOFF_TASK_MISMATCH')
            if arow['permit_id'] != permit_id:
                raise ProvenanceError('HANDOFF_PERMIT_MISMATCH')
            if arow['state'] != 'ADMITTED':
                raise ProvenanceError(f"ADMISSION_STATE_NOT_ADMITTED:{arow['state']}")

            cur = conn.execute(
                'INSERT INTO handoff_sessions (admission_id, task_id, session_id, permit_id, execution_mode, '
                'plan_sha256, candidate_sha256, authority_db_uuid, state, reason, created_at, updated_at) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'HANDOFF_RESERVED', NULL, ?, ?);",
                (admission_id, task_id, session_id, permit_id, execution_mode, plan_sha256, candidate_sha256,
                 authority_db_uuid, now, now),
            )
            handoff_seq = cur.lastrowid
            upd = conn.execute(
                "UPDATE admissions SET state='HANDOFF_RESERVED', updated_at=? WHERE id=? AND state='ADMITTED';",
                (now, admission_id),
            )
            if upd.rowcount != 1:
                raise ProvenanceDatabaseError('ADMISSION_UPDATE_ROWCOUNT_MISMATCH')
            self._log(conn, task_id, 'HANDOFF_RESERVED', now, f'seq={handoff_seq},session={session_id}')
            conn.execute('COMMIT;')
        except sqlite3.IntegrityError:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise ProvenanceError('DUPLICATE_HANDOFF_TASK_SESSION_OR_PERMIT') from None
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        finally:
            conn.close()
        return {
            'handoff_seq': handoff_seq,
            'task_id': task_id,
            'session_id': session_id,
            'permit_id': permit_id,
            'execution_mode': execution_mode,
            'state': 'HANDOFF_RESERVED',
        }

    # T4: Transition to EXECUTING
    def mark_executing(self, task_id: str, session_id: str) -> str:
        now = self._clock.now_utc()
        conn = self._connect_rw()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            _verify_schema_and_meta(conn, self.db_uuid, str(self.db_path))
            cur = conn.execute(
                "UPDATE handoff_sessions SET state='EXECUTING', updated_at=? "
                "WHERE task_id=? AND session_id=? AND state='HANDOFF_RESERVED';",
                (now, task_id, session_id),
            )
            if cur.rowcount != 1:
                raise ProvenanceError('MARK_EXECUTING_INVALID_STATE')
            self._log(conn, task_id, 'HANDOFF_EXECUTING', now, session_id)
            conn.execute('COMMIT;')
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        finally:
            conn.close()
        return 'EXECUTING'

    # T6: Idempotent read-only reconciliation from R04 authority.db (zero Worker re-execution)
    def reconcile_from_r04_authority(self, task_id: str, authority_db_path: Path | str) -> dict[str, Any]:
        ap = verify_canonical_path(authority_db_path, must_exist=True, is_dir=False)
        rconn = sqlite3.connect(f'file:{ap.as_posix()}?mode=ro', uri=True, timeout=5.0)
        try:
            rconn.execute('PRAGMA query_only = ON;')
            row = rconn.execute('SELECT record FROM meta WHERE id = 1;').fetchone()
        finally:
            rconn.close()
        if row is None or not row[0]:
            raise ProvenanceError('R04_AUTHORITY_RECORD_MISSING')
        raw = row[0].decode('utf-8') if isinstance(row[0], (bytes, bytearray)) else str(row[0])
        auth = json.loads(raw)

        now = self._clock.now_utc()
        conn = self._connect_rw()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            _verify_schema_and_meta(conn, self.db_uuid, str(self.db_path))
            hrow = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
            if hrow is None:
                raise ProvenanceError('HANDOFF_NOT_FOUND')
            if hrow['state'] == 'COMPLETE':
                conn.execute('COMMIT;')
                return {'task_id': task_id, 'state': 'COMPLETE', 'idempotent_replay': True}
            if hrow['state'] in ('HALTED', 'UNCERTAIN'):
                raise ProvenanceError(f"HANDOFF_TERMINAL_STATE:{hrow['state']}")

            permit = auth.get('permit') or {}
            bindings_ok = (
                auth.get('session_id') == hrow['session_id']
                and auth.get('db_uuid') == hrow['authority_db_uuid']
                and auth.get('plan_sha256') == hrow['plan_sha256']
                and auth.get('candidate_sha256') == hrow['candidate_sha256']
                and permit.get('permit_id') == hrow['permit_id']
            )
            verified_archives = None
            if not bindings_ok:
                new_state, reason = 'UNCERTAIN', 'R04_AUTHORITY_BINDING_MISMATCH'
            elif auth.get('status') == 'COMPLETE':
                try:
                    verified_archives = _verify_r04_four_archives_on_disk(
                        auth.get('workspace_path'),
                        auth.get('steps') or [],
                        auth.get('history') or [],
                    )
                    new_state, reason = 'COMPLETE', None
                except ProvenanceError as exc:
                    new_state, reason = 'UNCERTAIN', f'R04_ARCHIVE_VERIFICATION_FAILED:{exc}'
            else:
                new_state, reason = 'HALTED', f"R04_NON_COMPLETE_STATUS:{auth.get('status')}"

            cur = conn.execute(
                'UPDATE handoff_sessions SET state=?, reason=?, updated_at=? WHERE task_id=? AND state IN (?, ?);',
                (new_state, reason, now, task_id, 'HANDOFF_RESERVED', 'EXECUTING'),
            )
            if cur.rowcount != 1:
                raise ProvenanceDatabaseError('RECONCILE_ROWCOUNT_MISMATCH')
            self._log(conn, task_id, f'RECONCILED_{new_state}', now, reason)
            conn.execute('COMMIT;')
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        finally:
            conn.close()
        return {
            'task_id': task_id,
            'state': new_state,
            'reason': reason,
            'archives': verified_archives,
            'idempotent_replay': False,
        }

    def mark_terminal(self, task_id: str, state: str, reason: str) -> str:
        if state not in ('HALTED', 'UNCERTAIN'):
            raise ProvenanceError('TERMINAL_STATE_INVALID')
        now = self._clock.now_utc()
        conn = self._connect_rw()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            _verify_schema_and_meta(conn, self.db_uuid, str(self.db_path))
            cur = conn.execute(
                "UPDATE handoff_sessions SET state=?, reason=?, updated_at=? "
                "WHERE task_id=? AND state IN ('HANDOFF_RESERVED', 'EXECUTING');",
                (state, reason, now, task_id),
            )
            if cur.rowcount != 1:
                raise ProvenanceError('MARK_TERMINAL_NOT_APPLICABLE')
            self._log(conn, task_id, f'HANDOFF_{state}', now, reason)
            conn.execute('COMMIT;')
        except BaseException:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        finally:
            conn.close()
        return state


def read_provenance_readonly(
    anchor_path: Path | str,
    *,
    expected_anchor_sha256: str,
    task_id: str,
    expected_canonical_db_path: Path | str | None = None,
) -> dict[str, Any]:
    """Strict Supervisor read-only verification (Finding 01):
    - Verifies PROVENANCE_ANCHOR.json SHA-256 and non-symlink/non-reparse canonical path.
    - Opens SQLite strictly via mode=ro + PRAGMA query_only=ON + single BEGIN DEFERRED snapshot.
    - Executes ZERO write PRAGMAs; fails closed if WAL recovery is required.
    - Enforces Permit ID equality across admissions and handoff_sessions.
    """
    anchor = verify_anchor_file(
        anchor_path,
        expected_anchor_sha256=expected_anchor_sha256,
        expected_canonical_db_path=expected_canonical_db_path,
    )
    dbp = Path(anchor['resolved_db_path'])
    uri = f'file:{dbp.as_posix()}?mode=ro'
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    except sqlite3.Error as exc:
        raise ProvenanceDatabaseError(f'PROVENANCE_DB_WAL_RECOVERY_REQUIRED:{type(exc).__name__}') from None

    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only = ON;')
        conn.execute('BEGIN DEFERRED;')
        jm = conn.execute('PRAGMA journal_mode;').fetchone()[0]
        if str(jm).lower() != 'wal':
            raise ProvenanceDatabaseError(f'PROVENANCE_WAL_REQUIRED:{jm}')
        _verify_schema_and_meta(conn, str(anchor['provenance_db_uuid']), str(dbp))

        prow = conn.execute('SELECT * FROM proposals WHERE task_id = ?;', (task_id,)).fetchone()
        arow = conn.execute('SELECT * FROM admissions WHERE task_id = ?;', (task_id,)).fetchone()
        hrow = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
        max_seq = conn.execute('SELECT COALESCE(MAX(id), 0) FROM handoff_sessions;').fetchone()[0]
        conn.execute('COMMIT;')
    except (ProvenanceDatabaseError, ProvenanceError, ProvenanceAnchorError):
        try:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
        except sqlite3.Error:
            pass
        raise
    except sqlite3.Error as exc:
        try:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
        except sqlite3.Error:
            pass
        raise ProvenanceDatabaseError(f'PROVENANCE_DB_WAL_RECOVERY_REQUIRED:{type(exc).__name__}') from None
    finally:
        conn.close()

    if prow is None or arow is None or hrow is None:
        raise ProvenanceError('PROVENANCE_CHAIN_INCOMPLETE')
    pdict, adict, hdict = dict(prow), dict(arow), dict(hrow)
    if adict['proposal_id'] != pdict['id'] or hdict['admission_id'] != adict['id']:
        raise ProvenanceError('PROVENANCE_FK_CHAIN_MISMATCH')
    if adict['permit_id'] != hdict['permit_id']:
        raise ProvenanceError('PROVENANCE_PERMIT_MISMATCH')

    return {
        'verified': True,
        'provenance_db_uuid': anchor['provenance_db_uuid'],
        'anchor_sha256': anchor['anchor_sha256'],
        'canonical_db_path': str(dbp),
        'max_handoff_seq': int(max_seq),
        'proposal': pdict,
        'admission': adict,
        'handoff': hdict,
    }
