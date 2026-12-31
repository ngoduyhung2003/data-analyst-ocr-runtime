"""AB84D Supervisor Result Callback Adapter R02.2 (Schema v2.2 — Canonical Provenance & 3-Way Permit Consistency).

Integrates:
- Provenance Store V3 R01.1 (`provenance_anchor.py`, `provenance_store_v3.py`, `read_provenance_readonly`).
- Canonical Provenance Anchor (`PROVENANCE_ANCHOR.json` + externally pinned SHA-256 + non-symlink/junction path).
- Four-archive byte-level verification contract (`CB-R02-01` / `V3-01`).
- Runtime R04 `authority.db` strict read-only verification (`mode=ro`, `PRAGMA query_only=ON`).
- Atomic idempotent ACK (`CB-01`) and full independent binding verification (`CB-02`).
- Persistent `provenance_high_water_mark` in `callback.db` updated atomically with ACK.

Closes:
- CB-R02.02A: Three-way Permit ID consistency (`r04_permit_id == admission_permit_id == handoff_permit_id`).
- CB-R02.02B: Provenance database source authenticity (pinned canonical DB path, pinned Anchor SHA-256,
  `provenance_db_uuid`, schema v3.0, `repository_id=1507366094`, strict `mode=ro` + `PRAGMA query_only=ON`
  + single `BEGIN DEFERRED` snapshot; never calls `recover_initialization()` from Supervisor path).

Preserves strict two-mode separation (`SANDBOX_MOCKED` vs `R04_LIVE_BOUNDED`) and forbids silent
migration from v1.0, v2.0, or v2.1.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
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
from provenance_anchor import (
    CANONICAL_PROVENANCE_DB_PATH,
    PROPOSAL_REPO_ID,
    ProvenanceAnchorError,
    verify_canonical_path,
)
from provenance_store_v3 import (
    ProvenanceDatabaseError,
    ProvenanceError,
    _verify_schema_and_meta,
    read_provenance_readonly,
)

CALLBACK_SCHEMA_VERSION = '2.2'
CALLBACK_DOMAIN = 'AB84D/SUPERVISOR_RESULT_CALLBACK/v2.2'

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
    provenance_anchor_path TEXT CHECK (
        execution_mode != 'R04_LIVE_BOUNDED' OR
        (provenance_anchor_path IS NOT NULL AND length(provenance_anchor_path) > 0)
    ),
    provenance_anchor_sha256 TEXT CHECK (
        execution_mode != 'R04_LIVE_BOUNDED' OR
        (provenance_anchor_sha256 IS NOT NULL AND length(provenance_anchor_sha256) = 64)
    ),
    provenance_db_uuid TEXT CHECK (
        execution_mode != 'R04_LIVE_BOUNDED' OR
        (provenance_db_uuid IS NOT NULL AND length(provenance_db_uuid) > 0)
    ),
    handoff_seq INTEGER CHECK (
        execution_mode != 'R04_LIVE_BOUNDED' OR
        (handoff_seq IS NOT NULL AND handoff_seq > 0)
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

PROVENANCE_HWM_DDL = """
CREATE TABLE provenance_high_water_mark (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    provenance_db_uuid TEXT NOT NULL,
    anchor_sha256 TEXT NOT NULL,
    max_handoff_seq INTEGER NOT NULL CHECK (max_handoff_seq > 0),
    last_handoff_digest TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
""".strip()

EXPECTED_CALLBACK_DDLS = {
    'callback_meta': _canonical_ddl_sha256(CALLBACK_META_DDL),
    'supervisor_callbacks': _canonical_ddl_sha256(SUPERVISOR_CALLBACKS_DDL),
    'callback_journal': _canonical_ddl_sha256(CALLBACK_JOURNAL_DDL),
    'provenance_high_water_mark': _canonical_ddl_sha256(PROVENANCE_HWM_DDL),
}


class CallbackError(ValueError):
    """Fail-closed Supervisor callback validation, provenance, permit, HWM, archive, or binding error."""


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


def compute_handoff_digest(handoff: dict[str, Any]) -> str:
    """Deterministic digest of a specific authoritative handoff row (immutable identity fields only)."""
    obj = {
        'handoff_seq': int(handoff['id']),
        'task_id': str(handoff['task_id']),
        'session_id': str(handoff['session_id']),
        'permit_id': str(handoff['permit_id']),
        'plan_sha256': str(handoff['plan_sha256']),
        'candidate_sha256': str(handoff['candidate_sha256']),
        'authority_db_uuid': str(handoff['authority_db_uuid']),
    }
    raw = json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _read_provenance_tip_readonly(db_path: str, expected_uuid: str) -> tuple[int, str]:
    """Read the authoritative tip row (`ORDER BY id DESC LIMIT 1`) of `handoff_sessions`
    in a single strict read-only `BEGIN DEFERRED` snapshot so `(tip_handoff_seq, tip_handoff_digest)`
    ALWAYS identify the exact same authoritative handoff record (CB-R02.2-HWM-01).
    """
    p = Path(db_path)
    uri = f'file:{p.as_posix()}?mode=ro'
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    except sqlite3.Error as exc:
        raise CallbackError(f'PROVENANCE_TIP_READ_FAILED:{type(exc).__name__}') from None
    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only = ON;')
        conn.execute('BEGIN DEFERRED;')
        jm = conn.execute('PRAGMA journal_mode;').fetchone()[0]
        if str(jm).lower() != 'wal':
            raise CallbackError(f'PROVENANCE_TIP_WAL_REQUIRED:{jm}')
        _verify_schema_and_meta(conn, expected_uuid, db_path)
        tip_row = conn.execute(
            'SELECT id, task_id, session_id, permit_id, plan_sha256, candidate_sha256, authority_db_uuid '
            'FROM handoff_sessions ORDER BY id DESC LIMIT 1;'
        ).fetchone()
        conn.execute('COMMIT;')
    except CallbackError:
        if conn.in_transaction:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
        raise
    except (ProvenanceDatabaseError, sqlite3.Error) as exc:
        if conn.in_transaction:
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
        raise CallbackError(f'PROVENANCE_TIP_VERIFY_FAILED:{exc}') from None
    finally:
        conn.close()

    if tip_row is None:
        raise CallbackError('PROVENANCE_TIP_MISSING')
    tip_dict = dict(tip_row)
    return int(tip_dict['id']), compute_handoff_digest(tip_dict)


def _verify_four_archive_files_on_disk(workspace_path: str, steps: list[dict[str, Any]]) -> dict[str, str]:
    """CB-R02-01 / V3-01: Resolve all 4 R04 archive files strictly from authoritative workspace_path
    and steps[*].issue using canonical path checks (rejecting symlinks, NTFS reparse points/junctions,
    path aliases, and traversal), read actual file bytes, independently compute SHA-256, and compare
    against authoritative authority.db hashes.
    """
    if not isinstance(workspace_path, str) or not workspace_path.strip():
        raise CallbackError('R04_WORKSPACE_PATH_MISSING')
    try:
        ws = verify_canonical_path(workspace_path, must_exist=True, is_dir=True)
        archive_dir = verify_canonical_path(ws / 'state' / 'AB7_slot_archive', must_exist=True, is_dir=True)
    except ProvenanceAnchorError as exc:
        raise CallbackError(f'R04_ARCHIVE_PATH_INVALID:{exc}') from None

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
        try:
            resolved = verify_canonical_path(candidate, must_exist=True, is_dir=False)
        except ProvenanceAnchorError as exc:
            raise CallbackError(f'R04_ARCHIVE_PATH_INVALID:{key}:{exc}') from None
        if resolved.parent != archive_dir or resolved.name != fname:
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


def verify_canonical_provenance_and_permit(
    *,
    anchor_path: Path | str,
    expected_anchor_sha256: str,
    expected_canonical_db_path: Path | str,
    task_id: str,
    r04_evidence: dict[str, Any],
) -> dict[str, Any]:
    """CB-R02.02A + CB-R02.02B:
    1. Reads Provenance Store V3 strictly in read-only mode (`read_provenance_readonly`: mode=ro,
       PRAGMA query_only=ON, single BEGIN DEFERRED snapshot, pinned Anchor SHA-256, canonical path,
       provenance_db_uuid, schema v3.0, repository_id=1507366094). Never calls recover_initialization().
    2. Enforces 3-way Permit ID consistency:
       r04_evidence['permit_id'] == admission['permit_id'] == handoff['permit_id'].
    3. Enforces exact session_id, plan_sha256, candidate_sha256, authority_db_uuid,
       execution_mode == R04_LIVE_BOUNDED, and handoff state == COMPLETE.
    """
    try:
        prov = read_provenance_readonly(
            anchor_path,
            expected_anchor_sha256=expected_anchor_sha256,
            task_id=task_id,
            expected_canonical_db_path=expected_canonical_db_path,
        )
    except (ProvenanceAnchorError, ProvenanceDatabaseError, ProvenanceError) as exc:
        raise CallbackError(f'PROVENANCE_VERIFICATION_FAILED:{exc}') from None

    prop = prov['proposal']
    adm = prov['admission']
    h = prov['handoff']

    if prop.get('repository_id') != PROPOSAL_REPO_ID:
        raise CallbackError('PROVENANCE_REPOSITORY_ID_MISMATCH')
    if h.get('execution_mode') != MODE_R04_LIVE_BOUNDED:
        raise CallbackError('PROVENANCE_EXECUTION_MODE_MISMATCH')
    if h.get('state') != 'COMPLETE':
        raise CallbackError(f"PROVENANCE_HANDOFF_NOT_COMPLETE:{h.get('state')}")

    # CB-R02.02A: Three-way Permit ID consistency (R04 authority.db == Admission == Handoff)
    r04_pid = r04_evidence.get('permit_id')
    adm_pid = adm.get('permit_id')
    h_pid = h.get('permit_id')
    for label, pid in (('R04', r04_pid), ('ADMISSION', adm_pid), ('HANDOFF', h_pid)):
        if not isinstance(pid, str) or not pid.strip():
            raise CallbackError(f'PERMIT_ID_MISSING:{label}')
    if not hmac.compare_digest(r04_pid, adm_pid):
        raise CallbackError('PERMIT_ID_THREE_WAY_MISMATCH:R04_VS_ADMISSION')
    if not hmac.compare_digest(r04_pid, h_pid):
        raise CallbackError('PERMIT_ID_THREE_WAY_MISMATCH:R04_VS_HANDOFF')
    if not hmac.compare_digest(adm_pid, h_pid):
        raise CallbackError('PERMIT_ID_THREE_WAY_MISMATCH:ADMISSION_VS_HANDOFF')

    # Full authoritative session/plan/candidate/authority_db_uuid binding
    if h.get('session_id') != r04_evidence.get('session_id'):
        raise CallbackError('PROVENANCE_SESSION_ID_MISMATCH')
    if h.get('plan_sha256') != r04_evidence.get('plan_sha256'):
        raise CallbackError('PROVENANCE_PLAN_SHA256_MISMATCH')
    if h.get('candidate_sha256') != r04_evidence.get('candidate_sha256'):
        raise CallbackError('PROVENANCE_CANDIDATE_SHA256_MISMATCH')
    if h.get('authority_db_uuid') != r04_evidence.get('db_uuid'):
        raise CallbackError('PROVENANCE_AUTHORITY_DB_UUID_MISMATCH')

    handoff_seq = int(h['id'])
    reported_max_seq = int(prov['max_handoff_seq'])
    tip_seq, tip_digest = _read_provenance_tip_readonly(
        str(prov['canonical_db_path']), str(prov['provenance_db_uuid'])
    )
    if handoff_seq <= 0 or tip_seq < handoff_seq or tip_seq < reported_max_seq:
        raise CallbackError('PROVENANCE_HANDOFF_SEQ_INVALID')

    return {
        'provenance_verified': True,
        'provenance_db_uuid': str(prov['provenance_db_uuid']),
        'anchor_sha256': str(prov['anchor_sha256']),
        'canonical_db_path': str(prov['canonical_db_path']),
        'handoff_seq': handoff_seq,
        'max_handoff_seq': tip_seq,
        'handoff_digest': compute_handoff_digest(h),
        'tip_handoff_digest': tip_digest,
        'permit_id': r04_pid,
        'proposal_repository_id': prop['repository_id'],
        'proposal_issue_id': prop['issue_id'],
    }


def read_r04_live_authority_evidence(authority_db_path: Path | str) -> dict[str, Any]:
    """Independently read and validate an already-completed R04 AuthorityStore (`authority.db`)
    using SQLite mode=ro + PRAGMA query_only=ON AND verify all 4 actual archive files on disk.
    """
    try:
        p = verify_canonical_path(authority_db_path, must_exist=True, is_dir=False)
    except ProvenanceAnchorError as exc:
        raise CallbackError(f'R04_AUTHORITY_DB_PATH_INVALID:{exc}') from None
    uri = f'file:{p.as_posix()}?mode=ro'
    try:
        c = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            c.execute('PRAGMA query_only = ON;')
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


def _check_high_water_mark(
    conn: sqlite3.Connection,
    prov: dict[str, Any],
) -> dict[str, Any] | None:
    """Validate provenance tip `(max_handoff_seq, tip_handoff_digest)` against persisted
    `provenance_high_water_mark` (CB-R02.2-HWM-01).

    Contract:
    - Stored `(max_handoff_seq, last_handoff_digest)` ALWAYS identifies the exact same authoritative
      handoff record at `id == max_handoff_seq`.
    - Rejects conflicting `provenance_db_uuid`, conflicting `anchor_sha256`, sequence rollback
      (`prov.max_handoff_seq < hwm.max_handoff_seq`), and same-sequence digest substitution
      (`prov.max_handoff_seq == hwm.max_handoff_seq` with `prov.tip_handoff_digest != hwm.last_handoff_digest`).
    - Out-of-order callback delivery (e.g., seq 5 then seq 8, or seq 8 then seq 5) succeeds because
      both callbacks observe the same tip `(8, digest(row_8))`.
    """
    row = conn.execute(
        'SELECT provenance_db_uuid, anchor_sha256, max_handoff_seq, last_handoff_digest, updated_at '
        'FROM provenance_high_water_mark WHERE id = 1;'
    ).fetchone()
    if row is None:
        return None
    hwm = {
        'provenance_db_uuid': str(row[0]),
        'anchor_sha256': str(row[1]),
        'max_handoff_seq': int(row[2]),
        'last_handoff_digest': str(row[3]),
        'updated_at': str(row[4]),
    }
    if hwm['provenance_db_uuid'] != prov['provenance_db_uuid']:
        raise CallbackError('PROVENANCE_HWM_UUID_MISMATCH')
    if not hmac.compare_digest(hwm['anchor_sha256'], prov['anchor_sha256']):
        raise CallbackError('PROVENANCE_HWM_ANCHOR_MISMATCH')
    if prov['max_handoff_seq'] < hwm['max_handoff_seq']:
        raise CallbackError('PROVENANCE_ROLLBACK_DETECTED')
    if (
        prov['max_handoff_seq'] == hwm['max_handoff_seq']
        and not hmac.compare_digest(prov['tip_handoff_digest'], hwm['last_handoff_digest'])
    ):
        raise CallbackError('PROVENANCE_ROLLBACK_DIGEST_CONFLICT')
    return hwm


def _advance_high_water_mark(
    conn: sqlite3.Connection,
    prov: dict[str, Any],
    now: str,
) -> dict[str, Any]:
    """Atomically insert or advance `provenance_high_water_mark` inside an active BEGIN IMMEDIATE tx.
    Always stores `(prov['max_handoff_seq'], prov['tip_handoff_digest'])` as a matched pair from
    the same authoritative tip handoff record (CB-R02.2-HWM-01).
    """
    existing = _check_high_water_mark(conn, prov)
    if existing is None:
        conn.execute(
            'INSERT INTO provenance_high_water_mark '
            '(id, provenance_db_uuid, anchor_sha256, max_handoff_seq, last_handoff_digest, updated_at) '
            'VALUES (1, ?, ?, ?, ?, ?);',
            (
                prov['provenance_db_uuid'],
                prov['anchor_sha256'],
                prov['max_handoff_seq'],
                prov['tip_handoff_digest'],
                now,
            ),
        )
        return {
            'provenance_db_uuid': prov['provenance_db_uuid'],
            'anchor_sha256': prov['anchor_sha256'],
            'max_handoff_seq': prov['max_handoff_seq'],
            'last_handoff_digest': prov['tip_handoff_digest'],
            'updated_at': now,
        }

    if prov['max_handoff_seq'] == existing['max_handoff_seq']:
        # Same tip sequence & verified identical tip digest; preserve existing HWM row unchanged.
        return existing

    # Strictly advancing to a newer tip sequence: update both sequence and its matched tip digest.
    conn.execute(
        'UPDATE provenance_high_water_mark '
        'SET max_handoff_seq = ?, last_handoff_digest = ?, updated_at = ? '
        'WHERE id = 1 AND provenance_db_uuid = ? AND anchor_sha256 = ? AND max_handoff_seq < ?;',
        (
            prov['max_handoff_seq'],
            prov['tip_handoff_digest'],
            now,
            prov['provenance_db_uuid'],
            prov['anchor_sha256'],
            prov['max_handoff_seq'],
        ),
    )
    return {
        'provenance_db_uuid': prov['provenance_db_uuid'],
        'anchor_sha256': prov['anchor_sha256'],
        'max_handoff_seq': prov['max_handoff_seq'],
        'last_handoff_digest': prov['tip_handoff_digest'],
        'updated_at': now,
    }


def _verify_r04_live_bindings(
    task_id: str,
    cdict: dict[str, Any],
    *,
    pinned_anchor_path: Path,
    pinned_anchor_sha256: str,
    pinned_canonical_db_path: Path,
) -> dict[str, Any]:
    """R04_LIVE_BOUNDED independent verification: re-verifies authority.db (mode=ro),
    all 4 actual archive files on disk (CB-R02-01 / V3-01), canonical Provenance Store V3
    via pinned Anchor (CB-R02.02B), and 3-way Permit ID consistency (CB-R02.02A).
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
    prov = verify_canonical_provenance_and_permit(
        anchor_path=pinned_anchor_path,
        expected_anchor_sha256=pinned_anchor_sha256,
        expected_canonical_db_path=pinned_canonical_db_path,
        task_id=task_id,
        r04_evidence=ev,
    )

    # Reject any mismatch between persisted callback provenance columns and live verified canonical provenance
    if os.path.normcase(str(cdict.get('provenance_db_path') or '')) != os.path.normcase(prov['canonical_db_path']):
        raise CallbackError('CALLBACK_PROVENANCE_DB_PATH_MISMATCH')
    if os.path.normcase(str(cdict.get('provenance_anchor_path') or '')) != os.path.normcase(str(pinned_anchor_path)):
        raise CallbackError('CALLBACK_PROVENANCE_ANCHOR_PATH_MISMATCH')
    if not hmac.compare_digest(str(cdict.get('provenance_anchor_sha256') or ''), prov['anchor_sha256']):
        raise CallbackError('CALLBACK_PROVENANCE_ANCHOR_SHA256_MISMATCH')
    if str(cdict.get('provenance_db_uuid') or '') != prov['provenance_db_uuid']:
        raise CallbackError('CALLBACK_PROVENANCE_DB_UUID_MISMATCH')
    if cdict.get('handoff_seq') != prov['handoff_seq']:
        raise CallbackError('CALLBACK_HANDOFF_SEQ_MISMATCH')

    if cdict.get('session_id') != ev['session_id']:
        raise CallbackError('CALLBACK_SESSION_MISMATCH')
    if cdict.get('plan_sha256') != ev['plan_sha256']:
        raise CallbackError('CALLBACK_PLAN_MISMATCH')
    if cdict.get('candidate_sha256') != ev['candidate_sha256']:
        raise CallbackError('CALLBACK_CANDIDATE_MISMATCH')
    if not hmac.compare_digest(str(cdict.get('permit_id') or ''), ev['permit_id']):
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
    return prov


class SupervisorCallbackAdapter:
    """R02.2 (Schema v2.2) Supervisor Callback Adapter supporting SANDBOX_MOCKED and R04_LIVE_BOUNDED."""

    def __init__(
        self,
        handoff: ProposalHandoffAdapter | None = None,
        *,
        db_path: Path | str | None = None,
        execution_mode: str = MODE_SANDBOX_MOCKED,
        anchor_path: Path | str | None = None,
        expected_anchor_sha256: str | None = None,
        expected_canonical_db_path: Path | str | None = None,
        trusted_clock: TrustedClock | None = None,
    ):
        if execution_mode not in VALID_EXECUTION_MODES:
            raise CallbackError('CALLBACK_EXECUTION_MODE_INVALID')
        self.execution_mode = execution_mode
        self._anchor_path: Path | None = None
        self._expected_anchor_sha256: str | None = None
        self._expected_canonical_db_path: Path | None = None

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
            if anchor_path is None or not str(anchor_path).strip():
                raise CallbackError('PROVENANCE_ANCHOR_PATH_REQUIRED')
            if not isinstance(expected_anchor_sha256, str) or not HEX64_RE.fullmatch(expected_anchor_sha256):
                raise CallbackError('PROVENANCE_ANCHOR_SHA256_REQUIRED')
            try:
                self._anchor_path = verify_canonical_path(anchor_path, must_exist=True, is_dir=False)
                canon_db = expected_canonical_db_path if expected_canonical_db_path is not None else CANONICAL_PROVENANCE_DB_PATH
                self._expected_canonical_db_path = verify_canonical_path(canon_db, must_exist=True, is_dir=False)
            except ProvenanceAnchorError as exc:
                raise CallbackError(f'PROVENANCE_CANONICAL_CONFIG_INVALID:{exc}') from None
            self._expected_anchor_sha256 = expected_anchor_sha256
            self.handoff = None
            self.db_path = Path(db_path)
            self._clock = trusted_clock if trusted_clock is not None else SystemUtcClock()
        self._init_callback_schema()

    @classmethod
    def for_r04_live(
        cls,
        db_path: Path | str,
        *,
        anchor_path: Path | str,
        expected_anchor_sha256: str,
        expected_canonical_db_path: Path | str | None = None,
        trusted_clock: TrustedClock | None = None,
    ) -> 'SupervisorCallbackAdapter':
        return cls(
            handoff=None,
            db_path=db_path,
            execution_mode=MODE_R04_LIVE_BOUNDED,
            anchor_path=anchor_path,
            expected_anchor_sha256=expected_anchor_sha256,
            expected_canonical_db_path=expected_canonical_db_path,
            trusted_clock=trusted_clock,
        )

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
        if meta and meta[0][1] in ('1.0', '2.0', '2.1'):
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
                conn.execute(PROVENANCE_HWM_DDL + ';')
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
                    provenance_anchor_path, provenance_anchor_sha256, provenance_db_uuid, handoff_seq,
                    result_sha256, result_json, archive_bundle_sha256, state, ack_id, acknowledged_at,
                    live_authorized, dispatch_authorized, created_at, updated_at, reason
                ) VALUES (?, ?, ?, ?, 'COMPLETE_MOCKED', ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL, NULL, ?, ?, ?, 'CALLBACK_RECEIVED', NULL, NULL, 0, 0, ?, ?, NULL);""",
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
        result_payload: dict[str, Any],
        expected_result_sha256: str,
        callback_id: str | None = None,
        _fault: str | None = None,
    ) -> dict[str, Any]:
        """R04_LIVE_BOUNDED callback submission:
        1. Independently reads R04 authority.db (mode=ro, PRAGMA query_only=ON) and verifies
           all 4 actual archive files on disk (CB-R02-01 / V3-01).
        2. Independently verifies canonical Provenance Store V3 via pinned Anchor (CB-R02.02B)
           and 3-way Permit ID consistency (CB-R02.02A).
        3. Validates monotonic `provenance_high_water_mark` before persisting callback.
        """
        if self.execution_mode != MODE_R04_LIVE_BOUNDED:
            raise CallbackError('R04_LIVE_MODE_REQUIRED')
        assert self._anchor_path is not None
        assert self._expected_anchor_sha256 is not None
        assert self._expected_canonical_db_path is not None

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

        auth_resolved = str(Path(authority_db_path).resolve())
        ev = read_r04_live_authority_evidence(auth_resolved)
        if ev['session_id'] != expected_session_id:
            raise CallbackError('CALLBACK_SESSION_MISMATCH')
        if ev['plan_sha256'] != expected_plan_sha256:
            raise CallbackError('CALLBACK_PLAN_MISMATCH')
        if ev['candidate_sha256'] != expected_candidate_sha256:
            raise CallbackError('CALLBACK_CANDIDATE_MISMATCH')

        prov = verify_canonical_provenance_and_permit(
            anchor_path=self._anchor_path,
            expected_anchor_sha256=self._expected_anchor_sha256,
            expected_canonical_db_path=self._expected_canonical_db_path,
            task_id=task_id,
            r04_evidence=ev,
        )

        if _fault == 'CRASH_BEFORE_PERSIST':
            raise RuntimeError('INJECTED_CRASH_BEFORE_PERSIST')

        now = self._clock.now_utc()
        conn = self._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_callback_schema(conn)
            _check_high_water_mark(conn, prov)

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
                    provenance_anchor_path, provenance_anchor_sha256, provenance_db_uuid, handoff_seq,
                    result_sha256, result_json, archive_bundle_sha256, state, ack_id, acknowledged_at,
                    live_authorized, dispatch_authorized, created_at, updated_at, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CALLBACK_RECEIVED', NULL, NULL, ?, ?, ?, ?, NULL);""",
                (
                    cid, task_id, ev['session_id'], MODE_R04_LIVE_BOUNDED, ev['terminal_state'],
                    ev['authorization_origin'], ev['permit_id'], ev['plan_sha256'], ev['candidate_sha256'],
                    auth_resolved, prov['canonical_db_path'], str(self._anchor_path), prov['anchor_sha256'],
                    prov['provenance_db_uuid'], prov['handoff_seq'], actual_sha, raw_bytes.decode('utf-8'),
                    ev['archive_bundle_sha256'], 1 if ev['live_authorized'] else 0,
                    1 if ev['dispatch_authorized'] else 0, now, now,
                ),
            )
            self._log(conn, task_id, cid, 'CALLBACK_PERSISTED', now, actual_sha)
            if _fault == 'CRASH_DURING_PERSIST':
                raise RuntimeError('INJECTED_CRASH_DURING_PERSIST')
            conn.execute('COMMIT;')
        except (CallbackError, CallbackDatabaseError):
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except RuntimeError:
            try:
                if conn.in_transaction:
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

        if _fault == 'CRASH_AFTER_PERSIST':
            raise RuntimeError('INJECTED_CRASH_AFTER_PERSIST')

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
            'provenance_db_uuid': prov['provenance_db_uuid'],
            'provenance_anchor_sha256': prov['anchor_sha256'],
            'handoff_seq': prov['handoff_seq'],
            'result_sha256': actual_sha,
            'archive_bundle_sha256': ev['archive_bundle_sha256'],
            'state': 'CALLBACK_RECEIVED',
            'live_authorized': ev['live_authorized'],
            'dispatch_authorized': ev['dispatch_authorized'],
            'created_at': now,
        }

    def readback_and_verify(self, task_id: str) -> dict[str, Any]:
        """Independent SQLite mode=ro readback + mode-specific full binding + HWM verification."""
        uri = f'file:{self.db_path.as_posix()}?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only = ON;')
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

            if cdict['execution_mode'] != self.execution_mode:
                raise CallbackError('CALLBACK_EXECUTION_MODE_MISMATCH')
            if cdict['state'] == 'UNCERTAIN_CALLBACK':
                raise CallbackError('CALLBACK_UNCERTAIN_FAIL_CLOSED')

            if self.execution_mode == MODE_SANDBOX_MOCKED:
                assert hdict is not None
                _verify_sandbox_bindings(task_id, cdict, hdict)
            else:
                assert self._anchor_path is not None
                assert self._expected_anchor_sha256 is not None
                assert self._expected_canonical_db_path is not None
                prov = _verify_r04_live_bindings(
                    task_id,
                    cdict,
                    pinned_anchor_path=self._anchor_path,
                    pinned_anchor_sha256=self._expected_anchor_sha256,
                    pinned_canonical_db_path=self._expected_canonical_db_path,
                )
                _check_high_water_mark(conn, prov)
        finally:
            conn.close()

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
            'provenance_db_uuid': cdict['provenance_db_uuid'],
            'provenance_anchor_sha256': cdict['provenance_anchor_sha256'],
            'handoff_seq': cdict['handoff_seq'],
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
        binding verification (CB-02, CB-R02-01, CB-R02.02A, CB-R02.02B) and atomic HWM advancement.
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

            prov: dict[str, Any] | None = None
            if self.execution_mode == MODE_SANDBOX_MOCKED:
                hrow = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
                if hrow is None:
                    raise CallbackError('CALLBACK_HANDOFF_MISSING')
                _verify_sandbox_bindings(task_id, cdict, dict(hrow))
            else:
                assert self._anchor_path is not None
                assert self._expected_anchor_sha256 is not None
                assert self._expected_canonical_db_path is not None
                prov = _verify_r04_live_bindings(
                    task_id,
                    cdict,
                    pinned_anchor_path=self._anchor_path,
                    pinned_anchor_sha256=self._expected_anchor_sha256,
                    pinned_canonical_db_path=self._expected_canonical_db_path,
                )
                _check_high_water_mark(conn, prov)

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

            if prov is not None:
                hwm = _advance_high_water_mark(conn, prov, ack_at)
                self._log(
                    conn,
                    task_id,
                    cdict['callback_id'],
                    'PROVENANCE_HWM_ADVANCED',
                    ack_at,
                    f"max_handoff_seq={hwm['max_handoff_seq']}",
                )

            if _fault == 'CRASH_AFTER_HWM_UPDATE':
                raise RuntimeError('INJECTED_CRASH_AFTER_HWM_UPDATE')

            conn.execute('COMMIT;')
        except (CallbackError, CallbackDatabaseError, HandoffDatabaseError):
            try:
                conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except RuntimeError:
            try:
                if conn.in_transaction:
                    conn.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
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

    def get_high_water_mark(self) -> dict[str, Any] | None:
        """Read-only inspection of persisted `provenance_high_water_mark`."""
        uri = f'file:{self.db_path.as_posix()}?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only = ON;')
            self._verify_callback_schema(conn)
            row = conn.execute(
                'SELECT provenance_db_uuid, anchor_sha256, max_handoff_seq, last_handoff_digest, updated_at '
                'FROM provenance_high_water_mark WHERE id = 1;'
            ).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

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
            conn.execute('PRAGMA query_only = ON;')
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
