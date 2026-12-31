"""AB84D Callback Live Ingress Receiver R01 (`callback_ingress_receiver.py`).

Minimal deterministic, fail-closed ingress receiver connecting a callback transport outbox/inbox
to Master Supervisor verification via unmodified `SupervisorCallbackAdapter R02.2.1`:

  Published Callback Pair (`<task_id>.callback.json` + `<task_id>.sha256`)
  -> Stable file-size check
  -> Strict sidecar parsing & independent byte-level SHA-256 verification
  -> Envelope schema, TASK_ID, callback_id, and internal result_sha256 validation
  -> Durable SQLite `ingress.db` atomic reservation & duplicate/conflict rejection
  -> `SupervisorCallbackAdapter R02.2.1` (`submit_r04_live_callback`, `readback_and_verify`,
     idempotent `acknowledge`, HWM readback)
  -> Durable `INGESTED_ACKED` receipt & journal persistence.

Strict safety guarantees:
- Reuses unmodified `SupervisorCallbackAdapter R02.2.1` and `Provenance Store V3 R01.1`.
- Zero Worker execution (`worker_executions = 0`), zero Controller dispatch, zero AgentAPI,
  zero GitHub, zero email, zero OneDrive writes.
- Offline-only guard by default: rejects any OneDrive inbox path when `offline_only=True`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable

from admission_gate import SystemUtcClock, TrustedClock, _canonical_ddl_sha256
from provenance_anchor import (
    CANONICAL_PROVENANCE_DB_PATH,
    HEX64_RE,
    ProvenanceAnchorError,
    verify_canonical_path,
)
from publish_r04_session_callback import (
    ENVELOPE_SCHEMA_VERSION,
    SAFE_TASK_ID_FILENAME_RE,
    SIDECAR_LINE_RE,
)
from supervisor_callback_adapter import (
    CallbackDatabaseError,
    CallbackError,
    SupervisorCallbackAdapter,
    compute_result_sha256,
)

INGRESS_SCHEMA_VERSION = '1.0'
INGRESS_DOMAIN = 'AB84D/CALLBACK_INGRESS_RECEIVER/v1.0'

INGRESS_META_DDL = """
CREATE TABLE ingress_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schema_version TEXT NOT NULL,
    domain TEXT NOT NULL
)
""".strip()

INGRESS_RECEIPTS_DDL = """
CREATE TABLE ingress_receipts (
    receipt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL UNIQUE,
    callback_id TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL,
    envelope_filename TEXT NOT NULL,
    envelope_sha256 TEXT NOT NULL UNIQUE,
    sidecar_sha256 TEXT NOT NULL,
    result_sha256 TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('INGESTION_RESERVED', 'INGESTED_ACKED', 'INGESTION_REJECTED')),
    ack_id TEXT UNIQUE,
    acknowledged_at TEXT,
    hwm_max_seq INTEGER,
    worker_executions INTEGER NOT NULL CHECK (worker_executions = 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    reason TEXT
)
""".strip()

INGRESS_JOURNAL_DDL = """
CREATE TABLE ingress_journal (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    callback_id TEXT,
    event TEXT NOT NULL,
    at TEXT NOT NULL,
    detail TEXT
)
""".strip()

EXPECTED_INGRESS_DDLS = {
    'ingress_meta': _canonical_ddl_sha256(INGRESS_META_DDL),
    'ingress_receipts': _canonical_ddl_sha256(INGRESS_RECEIPTS_DDL),
    'ingress_journal': _canonical_ddl_sha256(INGRESS_JOURNAL_DDL),
}


class IngressError(ValueError):
    """Fail-closed callback ingress validation, transport, duplicate, or binding error."""


class IngressDatabaseError(RuntimeError):
    """Fail-closed SQLite schema or transaction error in `ingress.db`."""


def _assert_safe_inbox_dir(inbox_dir: Path | str, *, offline_only: bool = True) -> Path:
    raw = str(inbox_dir)
    if offline_only and 'onedrive' in raw.lower():
        raise IngressError('ONEDRIVE_INBOX_FORBIDDEN_IN_OFFLINE_MODE')
    try:
        p = verify_canonical_path(inbox_dir, must_exist=True, is_dir=True)
    except ProvenanceAnchorError as exc:
        raise IngressError(f'INBOX_PATH_INVALID:{exc}') from None
    return p


def _wait_for_stable_size(
    path: Path,
    *,
    checks: int = 3,
    interval_sec: float = 0.02,
    size_probe: Callable[[Path, int], int] | None = None,
) -> int:
    """Wait until file size is non-zero and stable across `checks` consecutive probes.
    Fails closed with `INCOMPLETE_OR_UNSTABLE_UPLOAD` if empty or still changing.
    """
    if checks < 2:
        checks = 2
    sizes: list[int] = []
    for attempt in range(checks):
        if size_probe is not None:
            sz = int(size_probe(path, attempt))
        else:
            sz = path.stat().st_size
        sizes.append(sz)
        if attempt + 1 < checks and interval_sec > 0:
            time.sleep(interval_sec)
    if sizes[-1] <= 0 or len(set(sizes)) != 1:
        raise IngressError('INCOMPLETE_OR_UNSTABLE_UPLOAD')
    return sizes[-1]


class CallbackIngressReceiver:
    """Deterministic, fail-closed callback ingress receiver backed by `ingress.db`
    and unmodified `SupervisorCallbackAdapter R02.2.1`.
    """

    def __init__(
        self,
        *,
        ingress_db_path: Path | str,
        callback_db_path: Path | str,
        anchor_path: Path | str,
        expected_anchor_sha256: str,
        expected_canonical_db_path: Path | str | None = None,
        trusted_clock: TrustedClock | None = None,
        offline_only: bool = True,
    ):
        self.ingress_db_path = Path(ingress_db_path)
        self.callback_db_path = Path(callback_db_path)
        self.anchor_path = Path(anchor_path)
        self.expected_anchor_sha256 = expected_anchor_sha256
        self.expected_canonical_db_path = (
            Path(expected_canonical_db_path)
            if expected_canonical_db_path is not None
            else CANONICAL_PROVENANCE_DB_PATH
        )
        self._clock: TrustedClock = trusted_clock if trusted_clock is not None else SystemUtcClock()
        self.offline_only = offline_only
        self._adapter = SupervisorCallbackAdapter.for_r04_live(
            self.callback_db_path,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.expected_anchor_sha256,
            expected_canonical_db_path=self.expected_canonical_db_path,
            trusted_clock=self._clock,
        )
        self._init_ingress_schema()

    def _connect(self) -> sqlite3.Connection:
        self.ingress_db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.ingress_db_path), timeout=10.0, isolation_level=None)
        conn.execute('PRAGMA foreign_keys = ON;')
        conn.execute('PRAGMA synchronous = FULL;')
        return conn

    def _verify_ingress_schema(self, conn: sqlite3.Connection) -> None:
        meta_tbl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='ingress_meta';"
        ).fetchone()
        if meta_tbl is None or not meta_tbl[0]:
            raise IngressDatabaseError('INGRESS_TABLE_MISSING:ingress_meta')
        meta = [tuple(r) for r in conn.execute('SELECT id, schema_version, domain FROM ingress_meta;').fetchall()]
        if meta != [(1, INGRESS_SCHEMA_VERSION, INGRESS_DOMAIN)]:
            raise IngressDatabaseError('INGRESS_META_MISMATCH')
        for tbl, exp_sha in EXPECTED_INGRESS_DDLS.items():
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?;", (tbl,)
            ).fetchone()
            if row is None or not row[0]:
                raise IngressDatabaseError(f'INGRESS_TABLE_MISSING:{tbl}')
            if _canonical_ddl_sha256(str(row[0])) != exp_sha:
                raise IngressDatabaseError(f'INGRESS_SCHEMA_MISMATCH:{tbl}')

    def _init_ingress_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            exists = conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='ingress_meta';"
            ).fetchone()[0]
            if exists == 0:
                conn.execute(INGRESS_META_DDL + ';')
                conn.execute(INGRESS_RECEIPTS_DDL + ';')
                conn.execute(INGRESS_JOURNAL_DDL + ';')
                conn.execute(
                    'INSERT INTO ingress_meta (id, schema_version, domain) VALUES (1, ?, ?);',
                    (INGRESS_SCHEMA_VERSION, INGRESS_DOMAIN),
                )
            self._verify_ingress_schema(conn)
            conn.execute('COMMIT;')
        except IngressDatabaseError:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise IngressDatabaseError(f'INGRESS_INIT_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

    @staticmethod
    def _log(conn: sqlite3.Connection, task_id: str, callback_id: str | None, event: str, at: str, detail: str | None = None) -> None:
        conn.execute(
            'INSERT INTO ingress_journal (task_id, callback_id, event, at, detail) VALUES (?, ?, ?, ?, ?);',
            (task_id, callback_id, event, at, detail),
        )

    def detect_callback_files(self, inbox_dir: Path | str) -> list[Path]:
        """Deterministically list candidate `*.callback.json` files in sorted filename order."""
        idir = _assert_safe_inbox_dir(inbox_dir, offline_only=self.offline_only)
        return sorted(p for p in idir.iterdir() if p.is_file() and not p.is_symlink() and p.name.endswith('.callback.json'))

    def _validate_envelope_and_sidecar(
        self,
        inbox_dir: Path,
        callback_file: Path,
        *,
        stability_checks: int = 3,
        stability_interval_sec: float = 0.02,
        size_probe: Callable[[Path, int], int] | None = None,
    ) -> dict[str, Any]:
        """Validate stability, sidecar presence & format, independent byte SHA-256,
        JSON structure, filename/task_id agreement, and internal result_sha256.
        """
        try:
            env_path = verify_canonical_path(callback_file, must_exist=True, is_dir=False)
        except ProvenanceAnchorError as exc:
            raise IngressError(f'CALLBACK_FILE_PATH_INVALID:{exc}') from None
        if env_path.parent != inbox_dir or not env_path.name.endswith('.callback.json'):
            raise IngressError('CALLBACK_FILENAME_INVALID')

        file_task_id = env_path.name[: -len('.callback.json')]
        if not SAFE_TASK_ID_FILENAME_RE.fullmatch(file_task_id):
            raise IngressError('CALLBACK_FILENAME_TASK_ID_INVALID')

        # Wait for stable non-zero file size before reading
        _wait_for_stable_size(
            env_path,
            checks=stability_checks,
            interval_sec=stability_interval_sec,
            size_probe=size_probe,
        )

        # Require matching .sha256 sidecar
        sidecar_candidate = inbox_dir / f'{file_task_id}.sha256'
        if not sidecar_candidate.exists() or sidecar_candidate.is_symlink():
            raise IngressError('MISSING_SHA256_SIDECAR')
        try:
            sha_path = verify_canonical_path(sidecar_candidate, must_exist=True, is_dir=False)
        except ProvenanceAnchorError as exc:
            raise IngressError(f'SIDECAR_PATH_INVALID:{exc}') from None
        _wait_for_stable_size(sha_path, checks=2, interval_sec=0.0)

        sha_raw = sha_path.read_bytes()
        if not sha_raw.endswith(b'\n') or b'\r' in sha_raw:
            raise IngressError('SIDECAR_NEWLINE_INVALID')
        try:
            sha_text = sha_raw.decode('ascii')
        except UnicodeDecodeError:
            raise IngressError('SIDECAR_NOT_ASCII') from None
        m = SIDECAR_LINE_RE.fullmatch(sha_text)
        if not m:
            raise IngressError('SIDECAR_FORMAT_INVALID')
        declared_sha, declared_name = m.group(1), m.group(2)
        if declared_name != env_path.name:
            raise IngressError('SIDECAR_FILENAME_MISMATCH')

        env_raw = env_path.read_bytes()
        actual_env_sha = hashlib.sha256(env_raw).hexdigest()
        if not hmac.compare_digest(actual_env_sha, declared_sha):
            raise IngressError('SIDECAR_SHA256_MISMATCH')

        try:
            env = json.loads(env_raw.decode('utf-8'))
        except Exception:
            raise IngressError('CORRUPTED_CALLBACK_JSON') from None
        if not isinstance(env, dict):
            raise IngressError('MALFORMED_ENVELOPE_NOT_DICT')
        if env.get('schema') != ENVELOPE_SCHEMA_VERSION:
            raise IngressError('MALFORMED_ENVELOPE_SCHEMA')
        if env.get('task_id') != file_task_id:
            raise IngressError('CONFLICTING_TASK_ID_VS_FILENAME')

        for req_k in ('callback_id', 'session_id', 'plan_sha256', 'candidate_sha256', 'result_sha256', 'result_payload'):
            if req_k not in env or env[req_k] is None:
                raise IngressError(f'MALFORMED_ENVELOPE_MISSING:{req_k}')
        if not isinstance(env['result_sha256'], str) or not HEX64_RE.fullmatch(env['result_sha256']):
            raise IngressError('MALFORMED_ENVELOPE_RESULT_SHA256')
        recomputed_res_sha = compute_result_sha256(env['result_payload'])
        if not hmac.compare_digest(recomputed_res_sha, env['result_sha256']):
            raise IngressError('ENVELOPE_RESULT_SHA256_MISMATCH')

        return {
            'task_id': file_task_id,
            'callback_id': str(env['callback_id']),
            'session_id': str(env['session_id']),
            'plan_sha256': str(env['plan_sha256']),
            'candidate_sha256': str(env['candidate_sha256']),
            'result_sha256': str(env['result_sha256']),
            'result_payload': env['result_payload'],
            'envelope_filename': env_path.name,
            'envelope_sha256': actual_env_sha,
            'sidecar_sha256': hashlib.sha256(sha_raw).hexdigest(),
        }

    def ingest_callback_file(
        self,
        *,
        inbox_dir: Path | str,
        callback_file: Path | str,
        authority_db_path: Path | str,
        stability_checks: int = 3,
        stability_interval_sec: float = 0.02,
        size_probe: Callable[[Path, int], int] | None = None,
        allow_recovery: bool = True,
        _fault: str | None = None,
    ) -> dict[str, Any]:
        """Ingest one verified callback file from `inbox_dir`, submit through Adapter R02.2.1,
        verify readback + idempotent ACK, and persist durable ingestion receipt.
        """
        idir = _assert_safe_inbox_dir(inbox_dir, offline_only=self.offline_only)
        cpath = Path(callback_file)
        if not cpath.is_absolute():
            cpath = idir / cpath

        parsed = self._validate_envelope_and_sidecar(
            idir,
            cpath,
            stability_checks=stability_checks,
            stability_interval_sec=stability_interval_sec,
            size_probe=size_probe,
        )
        task_id = parsed['task_id']
        callback_id = parsed['callback_id']
        now = self._clock.now_utc()

        # Phase 1: Atomic reservation in ingress.db (rejects duplicates & conflicts)
        recovered_from_reserved = False
        conn = self._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_ingress_schema(conn)

            by_task = conn.execute('SELECT * FROM ingress_receipts WHERE task_id = ?;', (task_id,)).fetchone()
            by_cbk = conn.execute('SELECT * FROM ingress_receipts WHERE callback_id = ?;', (callback_id,)).fetchone()

            if by_cbk is not None and by_cbk['task_id'] != task_id:
                raise IngressError('CONFLICTING_CALLBACK_ID')

            if by_task is not None:
                row = dict(by_task)
                if row['callback_id'] != callback_id:
                    raise IngressError('CONFLICTING_CALLBACK_ID')
                if not hmac.compare_digest(row['envelope_sha256'], parsed['envelope_sha256']):
                    raise IngressError('CONFLICTING_TASK_ID_ENVELOPE')
                if row['state'] == 'INGESTED_ACKED':
                    raise IngressError('DUPLICATE_CALLBACK_REJECTED')
                if row['state'] == 'INGESTION_RESERVED':
                    if not allow_recovery:
                        raise IngressError('INGESTION_ALREADY_IN_PROGRESS')
                    recovered_from_reserved = True
                    self._log(conn, task_id, callback_id, 'INGESTION_RECOVERY_RESUMED', now, parsed['envelope_sha256'])
                else:
                    raise IngressError(f"INGESTION_TERMINAL_STATE:{row['state']}")
            else:
                conn.execute(
                    """INSERT INTO ingress_receipts (
                        task_id, callback_id, session_id, envelope_filename, envelope_sha256,
                        sidecar_sha256, result_sha256, state, ack_id, acknowledged_at, hwm_max_seq,
                        worker_executions, created_at, updated_at, reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'INGESTION_RESERVED', NULL, NULL, NULL, 0, ?, ?, NULL);""",
                    (
                        task_id, callback_id, parsed['session_id'], parsed['envelope_filename'],
                        parsed['envelope_sha256'], parsed['sidecar_sha256'], parsed['result_sha256'],
                        now, now,
                    ),
                )
                self._log(conn, task_id, callback_id, 'INGESTION_RESERVED', now, parsed['envelope_sha256'])
            conn.execute('COMMIT;')
        except (IngressError, IngressDatabaseError):
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise
        except sqlite3.IntegrityError:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise IngressError('DUPLICATE_OR_CONFLICTING_INGESTION') from None
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute('ROLLBACK;')
            raise IngressDatabaseError(f'INGRESS_RESERVE_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

        if _fault == 'CRASH_AFTER_RESERVE':
            raise RuntimeError('INJECTED_CRASH_AFTER_RESERVE')

        # Phase 2: Submit through unmodified Callback Adapter R02.2.1 (or recover if already persisted)
        adapter_persisted = False
        try:
            rb_pre = self._adapter.readback_and_verify(task_id)
            adapter_persisted = True
            if rb_pre['callback_id'] != callback_id:
                raise IngressError('ADAPTER_CONFLICTING_CALLBACK_ID')
            if not hmac.compare_digest(rb_pre['result_sha256'], parsed['result_sha256']):
                raise IngressError('ADAPTER_RESULT_SHA256_MISMATCH')
        except CallbackError as exc:
            if str(exc) != 'CALLBACK_MISSING':
                raise IngressError(f'ADAPTER_READBACK_FAILED:{exc}') from None

        if not adapter_persisted:
            try:
                self._adapter.submit_r04_live_callback(
                    task_id=task_id,
                    expected_session_id=parsed['session_id'],
                    expected_plan_sha256=parsed['plan_sha256'],
                    expected_candidate_sha256=parsed['candidate_sha256'],
                    authority_db_path=authority_db_path,
                    result_payload=parsed['result_payload'],
                    expected_result_sha256=parsed['result_sha256'],
                    callback_id=callback_id,
                )
            except (CallbackError, CallbackDatabaseError) as exc:
                raise IngressError(f'ADAPTER_SUBMIT_FAILED:{exc}') from None

        # Phase 3: Readback + atomic ACK + idempotent ACK replay + HWM readback
        try:
            rb = self._adapter.readback_and_verify(task_id)
            ack = self._adapter.acknowledge(task_id)
            ack_replay = self._adapter.acknowledge(task_id)
            if ack_replay['ack_id'] != ack['ack_id'] or not ack_replay['idempotent_replay']:
                raise IngressError('ACK_IDEMPOTENCY_VIOLATION')
            hwm = self._adapter.get_high_water_mark()
        except (CallbackError, CallbackDatabaseError) as exc:
            raise IngressError(f'ADAPTER_ACK_FAILED:{exc}') from None

        if _fault == 'CRASH_AFTER_ADAPTER_ACK':
            raise RuntimeError('INJECTED_CRASH_AFTER_ADAPTER_ACK')

        # Phase 4: Finalize durable INGESTED_ACKED receipt in ingress.db
        fin_at = self._clock.now_utc()
        conn2 = self._connect()
        try:
            conn2.execute('BEGIN IMMEDIATE;')
            self._verify_ingress_schema(conn2)
            cur = conn2.execute(
                "UPDATE ingress_receipts SET state='INGESTED_ACKED', ack_id=?, acknowledged_at=?, "
                "hwm_max_seq=?, updated_at=? WHERE task_id=? AND callback_id=? AND state='INGESTION_RESERVED';",
                (
                    ack['ack_id'],
                    ack['acknowledged_at'],
                    hwm['max_handoff_seq'] if hwm else None,
                    fin_at,
                    task_id,
                    callback_id,
                ),
            )
            if cur.rowcount != 1:
                raise IngressError('INGESTION_FINALIZE_CONFLICT')
            self._log(conn2, task_id, callback_id, 'INGESTION_ACKED', fin_at, ack['ack_id'])
            conn2.execute('COMMIT;')
        except (IngressError, IngressDatabaseError):
            if conn2.in_transaction:
                conn2.execute('ROLLBACK;')
            raise
        except sqlite3.Error as exc:
            if conn2.in_transaction:
                conn2.execute('ROLLBACK;')
            raise IngressDatabaseError(f'INGRESS_FINALIZE_FAILED:{type(exc).__name__}') from None
        finally:
            conn2.close()

        return {
            'status': 'INGESTED_ACKED',
            'task_id': task_id,
            'callback_id': callback_id,
            'session_id': rb['session_id'],
            'ack_id': ack['ack_id'],
            'acknowledged_at': ack['acknowledged_at'],
            'idempotent_ack_replay_verified': True,
            'recovered_from_reserved': recovered_from_reserved,
            'worker_executions': 0,
            'envelope_sha256': parsed['envelope_sha256'],
            'sidecar_sha256': parsed['sidecar_sha256'],
            'high_water_mark': hwm,
        }

    def read_receipt_readonly(self, task_id: str) -> dict[str, Any] | None:
        uri = f'file:{self.ingress_db_path.as_posix()}?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only = ON;')
            self._verify_ingress_schema(conn)
            row = conn.execute('SELECT * FROM ingress_receipts WHERE task_id = ?;', (task_id,)).fetchone()
            return dict(row) if row is not None else None
        finally:
            conn.close()

    def read_journal_readonly(self, task_id: str | None = None) -> list[dict[str, Any]]:
        uri = f'file:{self.ingress_db_path.as_posix()}?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only = ON;')
            self._verify_ingress_schema(conn)
            if task_id is None:
                rows = conn.execute('SELECT * FROM ingress_journal ORDER BY seq;').fetchall()
            else:
                rows = conn.execute(
                    'SELECT * FROM ingress_journal WHERE task_id = ? ORDER BY seq;', (task_id,)
                ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
