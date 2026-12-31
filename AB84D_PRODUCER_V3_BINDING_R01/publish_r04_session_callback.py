"""AB84D Post-Controller Callback Publisher R01 (`publish_r04_session_callback.py`).

Connects:
  Already-completed R04 fixture (`authority.db` mode=ro + 4 archive files on disk)
  -> Authoritative Provenance Store V3 R01.1 (`PROVENANCE_ANCHOR.json` + `provenance.db` mode=ro)
  -> SupervisorCallbackAdapter R02.2.1 (submit, readback, idempotent ACK, atomic HWM)
  -> Exclusive two-file callback publication (`<task_id>.callback.json` + `<task_id>.sha256`, LF 0x0A)
  -> Independent SHA-256 sidecar readback & envelope verification.

Strict safety guarantees:
- Read-only against Runtime R04 `authority.db` and Provenance Store V3 `provenance.db`.
- Zero Worker execution, zero Controller dispatch, zero AgentAPI, zero GitHub, zero email.
- Offline-only guard by default: rejects any OneDrive outbox path unless explicitly unlocked in a
  future Owner-authorized live transport task (never enabled here).
- Exclusive file creation (`xb` + fsync); rejects duplicates and fails closed on partial/uncertain publication.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
from pathlib import Path
from typing import Any

from admission_gate import TrustedClock
from provenance_anchor import (
    CANONICAL_PROVENANCE_DB_PATH,
    HEX64_RE,
    ProvenanceAnchorError,
    verify_anchor_file,
    verify_canonical_path,
)
from provenance_store_v3 import ProvenanceDatabaseError, _verify_schema_and_meta
from supervisor_callback_adapter import (
    CallbackDatabaseError,
    CallbackError,
    SupervisorCallbackAdapter,
    compute_result_sha256,
    read_r04_live_authority_evidence,
    verify_canonical_provenance_and_permit,
)

ENVELOPE_SCHEMA_VERSION = 'AB84D_R04_CALLBACK_ENVELOPE_V2'
SAFE_TASK_ID_FILENAME_RE = re.compile(r'^[A-Za-z0-9_-]{4,96}$')
SIDECAR_LINE_RE = re.compile(r'^([0-9a-f]{64})  ([A-Za-z0-9_-]{4,96}\.callback\.json)\n$')


class PublisherError(ValueError):
    """Fail-closed error for post-Controller callback publication, provenance resolution, or verification."""


def _assert_safe_outbox_dir(outbox_dir: Path | str, *, offline_only: bool = True) -> Path:
    """Validate outbox directory canonical path (no symlinks/junctions/traversal) and block
    OneDrive paths while `offline_only=True`.
    """
    raw = str(outbox_dir)
    if offline_only and 'onedrive' in raw.lower():
        raise PublisherError('ONEDRIVE_OUTBOX_FORBIDDEN_IN_OFFLINE_MODE')
    try:
        p = verify_canonical_path(outbox_dir, must_exist=False, is_dir=True)
    except ProvenanceAnchorError as exc:
        raise PublisherError(f'OUTBOX_PATH_INVALID:{exc}') from None
    if p.exists() and not p.is_dir():
        raise PublisherError('OUTBOX_PATH_NOT_DIRECTORY')
    return p


def resolve_task_id_from_provenance(
    *,
    anchor_path: Path | str,
    expected_anchor_sha256: str,
    expected_canonical_db_path: Path | str,
    session_id: str,
) -> str:
    """Independently resolve the authoritative `task_id` for `session_id` from Provenance Store V3
    in strict read-only mode (`mode=ro`, `PRAGMA query_only=ON`, single `BEGIN DEFERRED` snapshot).
    Never trusts caller-supplied task_id mappings or filename/timestamp heuristics.
    """
    try:
        anchor = verify_anchor_file(
            anchor_path,
            expected_anchor_sha256=expected_anchor_sha256,
            expected_canonical_db_path=expected_canonical_db_path,
        )
    except ProvenanceAnchorError as exc:
        raise PublisherError(f'PROVENANCE_ANCHOR_INVALID:{exc}') from None

    dbp = Path(anchor['resolved_db_path'])
    uri = f'file:{dbp.as_posix()}?mode=ro'
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    except sqlite3.Error as exc:
        raise PublisherError(f'PROVENANCE_DB_OPEN_FAILED:{type(exc).__name__}') from None

    try:
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only = ON;')
        conn.execute('BEGIN DEFERRED;')
        jm = conn.execute('PRAGMA journal_mode;').fetchone()[0]
        if str(jm).lower() != 'wal':
            raise PublisherError(f'PROVENANCE_WAL_REQUIRED:{jm}')
        _verify_schema_and_meta(conn, str(anchor['provenance_db_uuid']), str(dbp))
        rows = conn.execute(
            'SELECT task_id FROM handoff_sessions WHERE session_id = ?;',
            (session_id,),
        ).fetchall()
        conn.execute('COMMIT;')
    except PublisherError:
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
        raise PublisherError(f'PROVENANCE_LOOKUP_FAILED:{exc}') from None
    finally:
        conn.close()

    if len(rows) == 0:
        raise PublisherError('PROVENANCE_SESSION_NOT_FOUND')
    if len(rows) > 1:
        raise PublisherError('PROVENANCE_SESSION_AMBIGUOUS')
    task_id = str(rows[0]['task_id'])
    if not SAFE_TASK_ID_FILENAME_RE.fullmatch(task_id):
        raise PublisherError('TASK_ID_UNSAFE_FOR_FILENAME')
    return task_id


def _build_canonical_result_payload(task_id: str, ev: dict[str, Any], prov: dict[str, Any]) -> dict[str, Any]:
    """Construct canonical result payload strictly from verified R04 + provenance evidence."""
    return {
        'task_id': task_id,
        'session_id': ev['session_id'],
        'terminal_state': ev['terminal_state'],
        'permit_id': ev['permit_id'],
        'plan_sha256': ev['plan_sha256'],
        'candidate_sha256': ev['candidate_sha256'],
        'authority_db_uuid': ev['db_uuid'],
        'provenance_db_uuid': prov['provenance_db_uuid'],
        'handoff_seq': prov['handoff_seq'],
        'archives': dict(ev['archives']),
        'archive_bundle_sha256': ev['archive_bundle_sha256'],
        'live_authorized': ev['live_authorized'],
        'dispatch_authorized': ev['dispatch_authorized'],
    }


def _publish_callback_pair(
    outbox_dir: Path,
    task_id: str,
    env_bytes: bytes,
    *,
    _fault: str | None = None,
) -> tuple[Path, Path, str]:
    """Write `<task_id>.callback.json` and `<task_id>.sha256` exclusively (`xb` + fsync).

    - Rejects duplicate publication if either file already exists (distinguishing partial pair blocker
      vs already-published duplicate).
    - Rolls back file 1 on normal exception creating file 2 (`CRASH_AFTER_FIRST_FILE` / `FileExistsError`).
    - `_fault == 'POWER_LOSS_AFTER_FIRST_FILE'` intentionally leaves file 1 on disk to test
      fail-closed detection of partial publication after abrupt power loss.
    """
    if not SAFE_TASK_ID_FILENAME_RE.fullmatch(task_id):
        raise PublisherError('TASK_ID_UNSAFE_FOR_FILENAME')

    outbox_dir.mkdir(parents=True, exist_ok=True)
    out_file = outbox_dir / f'{task_id}.callback.json'
    sha_file = outbox_dir / f'{task_id}.sha256'

    out_exists = out_file.exists() or out_file.is_symlink()
    sha_exists = sha_file.exists() or sha_file.is_symlink()
    if out_exists and sha_exists:
        raise PublisherError('DUPLICATE_PUBLICATION_FORBIDDEN')
    if out_exists or sha_exists:
        raise PublisherError('PARTIAL_PUBLICATION_BLOCKER')

    if _fault == 'CRASH_BEFORE_PUBLICATION':
        raise RuntimeError('INJECTED_CRASH_BEFORE_PUBLICATION')

    env_sha = hashlib.sha256(env_bytes).hexdigest()
    sha_bytes = f'{env_sha}  {out_file.name}\n'.encode('ascii')

    created: list[tuple[Path, bytes]] = []
    try:
        with out_file.open('xb') as fh:
            created.append((out_file, env_bytes))
            fh.write(env_bytes)
            fh.flush()
            os.fsync(fh.fileno())

        if _fault == 'POWER_LOSS_AFTER_FIRST_FILE':
            # Simulate abrupt power loss before rollback can execute
            created.clear()
            raise RuntimeError('INJECTED_POWER_LOSS_AFTER_FIRST_FILE')

        if _fault == 'CRASH_AFTER_FIRST_FILE':
            raise RuntimeError('INJECTED_CRASH_AFTER_FIRST_FILE')

        with sha_file.open('xb') as fh:
            created.append((sha_file, sha_bytes))
            fh.write(sha_bytes)
            fh.flush()
            os.fsync(fh.fileno())
    except FileExistsError:
        for path, expected in reversed(created):
            try:
                if path.is_file() and path.read_bytes() == expected:
                    path.unlink()
            except OSError:
                pass
        raise PublisherError('DUPLICATE_PUBLICATION_FORBIDDEN') from None
    except BaseException:
        for path, expected in reversed(created):
            try:
                if path.is_file() and path.read_bytes() == expected:
                    path.unlink()
            except OSError:
                pass
        raise

    return out_file, sha_file, env_sha


def verify_published_callback_pair(outbox_dir: Path | str, task_id: str) -> dict[str, Any]:
    """Independently verify `<task_id>.callback.json` and `<task_id>.sha256` from disk:
    - Rejects symlinks, reparse points, traversal, missing files, CRLF endings, or malformed sidecar.
    - Parses `<64-hex>  <filename>\n` strictly and verifies byte-level SHA-256 of envelope file.
    - Parses envelope JSON and verifies internal `task_id` and `result_sha256` against `result_payload`.
    """
    if not SAFE_TASK_ID_FILENAME_RE.fullmatch(task_id):
        raise PublisherError('TASK_ID_UNSAFE_FOR_FILENAME')
    try:
        odir = verify_canonical_path(outbox_dir, must_exist=True, is_dir=True)
        out_file = verify_canonical_path(odir / f'{task_id}.callback.json', must_exist=True, is_dir=False)
        sha_file = verify_canonical_path(odir / f'{task_id}.sha256', must_exist=True, is_dir=False)
    except ProvenanceAnchorError as exc:
        raise PublisherError(f'PUBLISHED_FILE_INVALID:{exc}') from None

    sha_raw = sha_file.read_bytes()
    if not sha_raw.endswith(b'\n') or b'\r' in sha_raw:
        raise PublisherError('SIDECAR_NEWLINE_INVALID')
    try:
        sha_text = sha_raw.decode('ascii')
    except UnicodeDecodeError:
        raise PublisherError('SIDECAR_NOT_ASCII') from None
    m = SIDECAR_LINE_RE.fullmatch(sha_text)
    if not m:
        raise PublisherError('SIDECAR_FORMAT_INVALID')
    declared_sha, declared_name = m.group(1), m.group(2)
    if declared_name != out_file.name:
        raise PublisherError('SIDECAR_FILENAME_MISMATCH')

    env_raw = out_file.read_bytes()
    if not env_raw.endswith(b'\n'):
        raise PublisherError('ENVELOPE_NEWLINE_INVALID')
    actual_sha = hashlib.sha256(env_raw).hexdigest()
    if not hmac.compare_digest(actual_sha, declared_sha):
        raise PublisherError('CALLBACK_SHA256_MISMATCH')

    try:
        env = json.loads(env_raw.decode('utf-8'))
    except Exception:
        raise PublisherError('CALLBACK_ENVELOPE_INVALID_JSON') from None
    if not isinstance(env, dict):
        raise PublisherError('CALLBACK_ENVELOPE_NOT_DICT')
    if env.get('schema') != ENVELOPE_SCHEMA_VERSION:
        raise PublisherError('CALLBACK_ENVELOPE_SCHEMA_INVALID')
    if env.get('task_id') != task_id:
        raise PublisherError('CALLBACK_ENVELOPE_TASK_MISMATCH')
    recomputed_res_sha = compute_result_sha256(env.get('result_payload'))
    if not hmac.compare_digest(recomputed_res_sha, str(env.get('result_sha256') or '')):
        raise PublisherError('CALLBACK_ENVELOPE_RESULT_SHA256_TAMPERED')

    return {
        'verified': True,
        'task_id': task_id,
        'envelope_path': str(out_file),
        'sha256_path': str(sha_file),
        'envelope_sha256': actual_sha,
        'sidecar_sha256': hashlib.sha256(sha_raw).hexdigest(),
        'envelope_bytes': len(env_raw),
        'sidecar_bytes': len(sha_raw),
        'sidecar_ends_with_lf': sha_raw.endswith(b'\n'),
        'envelope': env,
    }


def publish_r04_session_callback(
    *,
    authority_db_path: Path | str,
    anchor_path: Path | str,
    expected_anchor_sha256: str,
    callback_db_path: Path | str,
    outbox_dir: Path | str,
    expected_canonical_db_path: Path | str | None = None,
    expected_task_id: str | None = None,
    trusted_clock: TrustedClock | None = None,
    offline_only: bool = True,
    _fault: str | None = None,
) -> dict[str, Any]:
    """End-to-end post-Controller callback publication for one already-completed R04 fixture.

    Steps:
      1. Validate outbox path (canonical, no OneDrive when `offline_only=True`).
      2. Read & verify R04 `authority.db` (mode=ro) + all 4 archive files on disk.
      3. Resolve `task_id` from authoritative Provenance Store V3 (mode=ro) by `session_id`.
      4. Verify full canonical provenance + 3-way Permit ID consistency (R04 == Admission == Handoff).
      5. Submit callback through `SupervisorCallbackAdapter R02.2.1` (or recover already-persisted
         callback without re-submitting or re-executing Worker).
      6. Verify SQLite readback (`readback_and_verify`) + idempotent `acknowledge()` + HWM readback.
      7. Write `<task_id>.callback.json` + `<task_id>.sha256` exclusively (`xb` + fsync, LF 0x0A).
      8. Independently verify the published pair via `verify_published_callback_pair()`.
    """
    odir = _assert_safe_outbox_dir(outbox_dir, offline_only=offline_only)
    canon_db = expected_canonical_db_path if expected_canonical_db_path is not None else CANONICAL_PROVENANCE_DB_PATH

    # 1. Independently verify completed R04 authority.db (mode=ro) + 4 actual archive files
    try:
        ev = read_r04_live_authority_evidence(authority_db_path)
    except CallbackError as exc:
        raise PublisherError(f'R04_AUTHORITY_VERIFICATION_FAILED:{exc}') from None

    # 2. Obtain authoritative TASK_ID from Provenance Store V3 by session_id
    task_id = resolve_task_id_from_provenance(
        anchor_path=anchor_path,
        expected_anchor_sha256=expected_anchor_sha256,
        expected_canonical_db_path=canon_db,
        session_id=ev['session_id'],
    )
    if expected_task_id is not None and expected_task_id != task_id:
        raise PublisherError('EXPECTED_TASK_ID_MISMATCH')

    # 3. Full canonical provenance + 3-way Permit ID + tip verification
    try:
        prov = verify_canonical_provenance_and_permit(
            anchor_path=anchor_path,
            expected_anchor_sha256=expected_anchor_sha256,
            expected_canonical_db_path=canon_db,
            task_id=task_id,
            r04_evidence=ev,
        )
    except CallbackError as exc:
        raise PublisherError(f'PROVENANCE_VERIFICATION_FAILED:{exc}') from None

    # 4. Initialize Adapter R02.2.1 (strictly pinned to canonical Anchor & DB)
    try:
        adapter = SupervisorCallbackAdapter.for_r04_live(
            callback_db_path,
            anchor_path=anchor_path,
            expected_anchor_sha256=expected_anchor_sha256,
            expected_canonical_db_path=canon_db,
            trusted_clock=trusted_clock,
        )
    except (CallbackError, CallbackDatabaseError) as exc:
        raise PublisherError(f'ADAPTER_INIT_FAILED:{exc}') from None

    result_payload = _build_canonical_result_payload(task_id, ev, prov)
    result_sha = compute_result_sha256(result_payload)

    # 5. Submit callback if not yet persisted (idempotent recovery if already persisted after crash)
    already_persisted = False
    try:
        rb_pre = adapter.readback_and_verify(task_id)
        already_persisted = True
        if not hmac.compare_digest(rb_pre['result_sha256'], result_sha):
            raise PublisherError('PERSISTED_CALLBACK_RESULT_MISMATCH')
    except CallbackError as exc:
        if str(exc) != 'CALLBACK_MISSING':
            raise PublisherError(f'CALLBACK_READBACK_FAILED:{exc}') from None

    if not already_persisted:
        try:
            adapter.submit_r04_live_callback(
                task_id=task_id,
                expected_session_id=ev['session_id'],
                expected_plan_sha256=ev['plan_sha256'],
                expected_candidate_sha256=ev['candidate_sha256'],
                authority_db_path=authority_db_path,
                result_payload=result_payload,
                expected_result_sha256=result_sha,
            )
        except (CallbackError, CallbackDatabaseError) as exc:
            raise PublisherError(f'CALLBACK_SUBMIT_FAILED:{exc}') from None

    # 6. Verify readback + atomic ACK + idempotent ACK replay + HWM readback
    try:
        rb = adapter.readback_and_verify(task_id)
        ack = adapter.acknowledge(task_id)
        ack_replay = adapter.acknowledge(task_id)
        if ack_replay['ack_id'] != ack['ack_id'] or not ack_replay['idempotent_replay']:
            raise PublisherError('ACK_IDEMPOTENCY_VIOLATION')
        hwm = adapter.get_high_water_mark()
    except (CallbackError, CallbackDatabaseError) as exc:
        raise PublisherError(f'CALLBACK_ACK_FAILED:{exc}') from None

    # 7. Construct deterministic callback envelope & publish two-file pair exclusively
    envelope = {
        'schema': ENVELOPE_SCHEMA_VERSION,
        'task_id': task_id,
        'session_id': rb['session_id'],
        'execution_mode': rb['execution_mode'],
        'terminal_state': rb['terminal_state'],
        'authorization_origin': rb['authorization_origin'],
        'permit_id': rb['permit_id'],
        'plan_sha256': rb['plan_sha256'],
        'candidate_sha256': rb['candidate_sha256'],
        'provenance_db_uuid': rb['provenance_db_uuid'],
        'provenance_anchor_sha256': rb['provenance_anchor_sha256'],
        'handoff_seq': rb['handoff_seq'],
        'callback_id': rb['callback_id'],
        'ack_id': ack['ack_id'],
        'acknowledged_at': ack['acknowledged_at'],
        'result_sha256': rb['result_sha256'],
        'archive_bundle_sha256': rb['archive_bundle_sha256'],
        'live_authorized': rb['live_authorized'],
        'dispatch_authorized': rb['dispatch_authorized'],
        'result_payload': rb['result_payload'],
    }
    env_bytes = (json.dumps(envelope, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False) + '\n').encode('utf-8')

    _publish_callback_pair(odir, task_id, env_bytes, _fault=_fault)

    # 8. Independent SHA-256 sidecar & envelope verification from disk
    verified_pair = verify_published_callback_pair(odir, task_id)

    return {
        'status': 'PUBLISHED_VERIFIED',
        'task_id': task_id,
        'session_id': rb['session_id'],
        'permit_id': rb['permit_id'],
        'callback_id': rb['callback_id'],
        'ack_id': ack['ack_id'],
        'acknowledged_at': ack['acknowledged_at'],
        'idempotent_ack_replay_verified': True,
        'already_persisted_recovered': already_persisted,
        'worker_executions': 0,
        'high_water_mark': hwm,
        'envelope_path': verified_pair['envelope_path'],
        'sha256_path': verified_pair['sha256_path'],
        'envelope_sha256': verified_pair['envelope_sha256'],
        'sidecar_sha256': verified_pair['sidecar_sha256'],
        'sidecar_ends_with_lf': verified_pair['sidecar_ends_with_lf'],
    }
