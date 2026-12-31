"""AB84D Supervisor Result Callback Adapter R01.1 (CB-01 & CB-02 Remediated, Isolated, Non-Executable).

Closes CB-01 (atomic, concurrency-safe acknowledgment with exactly one durable ACK and no duplicate
terminal journal events) and CB-02 (full independent binding verification inside acknowledge() without
relying on prior readback_and_verify() calls).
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

from admission_gate import TrustedClock, _canonical_ddl_sha256
from proposal_handoff_adapter import (
    HEX64_RE,
    REQUIRED_ARCHIVE_KEYS,
    HandoffDatabaseError,
    ProposalHandoffAdapter,
)

CALLBACK_SCHEMA_VERSION = '1.0'
CALLBACK_DOMAIN = 'AB84D/SUPERVISOR_RESULT_CALLBACK/v1'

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
    plan_sha256 TEXT NOT NULL,
    result_sha256 TEXT NOT NULL,
    result_json TEXT NOT NULL,
    archive_bundle_sha256 TEXT NOT NULL,
    state TEXT NOT NULL CHECK (
        state IN ('CALLBACK_RECEIVED', 'CALLBACK_VERIFIED', 'ACKNOWLEDGED', 'UNCERTAIN_CALLBACK')
    ),
    ack_id TEXT UNIQUE,
    acknowledged_at TEXT,
    live_authorized INTEGER NOT NULL CHECK (live_authorized = 0),
    dispatch_authorized INTEGER NOT NULL CHECK (dispatch_authorized = 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    reason TEXT,
    FOREIGN KEY (task_id) REFERENCES handoff_sessions(task_id)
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
    """Fail-closed Supervisor callback validation, ordering, or binding error."""


class CallbackDatabaseError(RuntimeError):
    """Fail-closed SQLite schema or transaction error in callback tables."""


def canonical_result_bytes(payload: Any) -> bytes:
    if not isinstance(payload, dict):
        raise CallbackError('RESULT_PAYLOAD_MUST_BE_DICT')
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')


def compute_result_sha256(payload: Any) -> str:
    return hashlib.sha256(canonical_result_bytes(payload)).hexdigest()


def compute_archive_bundle_sha256(handoff_row: dict[str, Any]) -> str:
    bundle = {}
    for k in REQUIRED_ARCHIVE_KEYS:
        v = handoff_row.get(k)
        if not isinstance(v, str) or not HEX64_RE.fullmatch(v):
            raise CallbackError(f'HANDOFF_ARCHIVE_HASH_INVALID:{k}')
        bundle[k] = v
    raw = json.dumps(bundle, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _verify_callback_bindings(task_id: str, cdict: dict[str, Any], hdict: dict[str, Any]) -> None:
    """CB-02: Independently enforce all 8 callback-to-handoff bindings fail-closed."""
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


class SupervisorCallbackAdapter:
    """Minimal isolated durable callback adapter layered on ProposalHandoffAdapter."""

    def __init__(self, handoff: ProposalHandoffAdapter, *, trusted_clock: TrustedClock | None = None):
        if not isinstance(handoff, ProposalHandoffAdapter):
            raise CallbackError('VALID_HANDOFF_ADAPTER_REQUIRED')
        self.handoff = handoff
        self.db_path = Path(handoff.gate.registry.db_path)
        self._clock = trusted_clock if trusted_clock is not None else handoff._clock
        self._init_callback_schema()

    def _verify_callback_schema(self, conn: sqlite3.Connection) -> None:
        self.handoff._verify_handoff_schema(conn)
        for tbl, exp_sha in EXPECTED_CALLBACK_DDLS.items():
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?;", (tbl,)
            ).fetchone()
            if row is None or not row[0]:
                raise CallbackDatabaseError(f'CALLBACK_TABLE_MISSING:{tbl}')
            if _canonical_ddl_sha256(str(row[0])) != exp_sha:
                raise CallbackDatabaseError(f'CALLBACK_SCHEMA_MISMATCH:{tbl}')
        meta = [tuple(r) for r in conn.execute('SELECT id, schema_version, domain FROM callback_meta;').fetchall()]
        if meta != [(1, CALLBACK_SCHEMA_VERSION, CALLBACK_DOMAIN)]:
            raise CallbackDatabaseError('CALLBACK_META_MISMATCH')

    def _init_callback_schema(self) -> None:
        conn = self.handoff.gate.registry._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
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
    ) -> dict[str, Any]:
        """Persist a verified Worker result callback bound to a completed handoff_sessions row."""
        if not isinstance(expected_result_sha256, str) or not HEX64_RE.fullmatch(expected_result_sha256):
            raise CallbackError('EXPECTED_RESULT_SHA256_INVALID')
        raw_bytes = canonical_result_bytes(result_payload)
        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if not hmac.compare_digest(actual_sha, expected_result_sha256):
            raise CallbackError('CALLBACK_RESULT_DIGEST_MISMATCH')

        cid = callback_id if callback_id is not None else 'CBK-' + secrets.token_hex(12)
        if not isinstance(cid, str) or not re.fullmatch(r'CBK-[A-Za-z0-9_-]{8,48}', cid):
            raise CallbackError('CALLBACK_ID_INVALID')

        now = self._clock.now_utc()
        conn = self.handoff.gate.registry._connect()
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

            archive_bundle_sha = compute_archive_bundle_sha256(hdict)

            existing = conn.execute(
                'SELECT callback_id, state FROM supervisor_callbacks WHERE task_id = ? OR callback_id = ?;',
                (task_id, cid),
            ).fetchone()
            if existing is not None:
                raise CallbackError('DUPLICATE_CALLBACK_REJECTED')

            conn.execute(
                """INSERT INTO supervisor_callbacks (
                    callback_id, task_id, session_id, plan_sha256, result_sha256, result_json,
                    archive_bundle_sha256, state, ack_id, acknowledged_at,
                    live_authorized, dispatch_authorized, created_at, updated_at, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'CALLBACK_RECEIVED', NULL, NULL, 0, 0, ?, ?, NULL);""",
                (
                    cid, task_id, session_id, hdict['plan_sha256'], actual_sha,
                    raw_bytes.decode('utf-8'), archive_bundle_sha, now, now,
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
            'plan_sha256': hdict['plan_sha256'],
            'result_sha256': actual_sha,
            'archive_bundle_sha256': archive_bundle_sha,
            'state': 'CALLBACK_RECEIVED',
            'live_authorized': False,
            'dispatch_authorized': False,
            'created_at': now,
        }

    def readback_and_verify(self, task_id: str) -> dict[str, Any]:
        """Independent SQLite read-only Supervisor readback + full CB-02 binding verification."""
        uri = f'file:{self.db_path.as_posix()}?mode=ro'
        conn = sqlite3.connect(uri, uri=True, timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            self._verify_callback_schema(conn)
            crow = conn.execute('SELECT * FROM supervisor_callbacks WHERE task_id = ?;', (task_id,)).fetchone()
            if crow is None:
                raise CallbackError('CALLBACK_MISSING')
            cdict = dict(crow)
            hrow = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
            if hrow is None:
                raise CallbackError('CALLBACK_HANDOFF_MISSING')
            hdict = dict(hrow)
        finally:
            conn.close()

        if cdict['state'] == 'UNCERTAIN_CALLBACK':
            raise CallbackError('CALLBACK_UNCERTAIN_FAIL_CLOSED')
        _verify_callback_bindings(task_id, cdict, hdict)

        return {
            'verified': True,
            'callback_id': cdict['callback_id'],
            'task_id': cdict['task_id'],
            'session_id': cdict['session_id'],
            'plan_sha256': cdict['plan_sha256'],
            'result_sha256': cdict['result_sha256'],
            'archive_bundle_sha256': cdict['archive_bundle_sha256'],
            'result_payload': json.loads(cdict['result_json']),
            'state': cdict['state'],
            'ack_id': cdict['ack_id'],
            'acknowledged_at': cdict['acknowledged_at'],
            'live_authorized': False,
            'dispatch_authorized': False,
        }

    def acknowledge(self, task_id: str, *, _fault: str | None = None) -> dict[str, Any]:
        """CB-01 & CB-02: Atomic, concurrency-safe acknowledgment enforcing all 8 bindings inside
        BEGIN IMMEDIATE. Exactly one durable ACK and one CALLBACK_ACKNOWLEDGED journal event per
        TASK_ID; concurrent callers return the same persisted ACK idempotently.
        """
        now = self._clock.now_utc()
        conn = self.handoff.gate.registry._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_callback_schema(conn)

            crow = conn.execute('SELECT * FROM supervisor_callbacks WHERE task_id = ?;', (task_id,)).fetchone()
            if crow is None:
                raise CallbackError('CALLBACK_MISSING')
            cdict = dict(crow)
            if cdict['state'] == 'UNCERTAIN_CALLBACK':
                raise CallbackError('CALLBACK_UNCERTAIN_FAIL_CLOSED')

            hrow = conn.execute('SELECT * FROM handoff_sessions WHERE task_id = ?;', (task_id,)).fetchone()
            if hrow is None:
                raise CallbackError('CALLBACK_HANDOFF_MISSING')
            hdict = dict(hrow)

            # CB-02: Always verify all 8 bindings unconditionally inside acknowledge()
            _verify_callback_bindings(task_id, cdict, hdict)

            # CB-01: Idempotent replay if already ACKNOWLEDGED (returns exact winning ACK)
            if cdict['state'] == 'ACKNOWLEDGED':
                if not cdict.get('ack_id') or not cdict.get('acknowledged_at'):
                    raise CallbackDatabaseError('CALLBACK_ACK_METADATA_MISSING')
                self._log(conn, task_id, cdict['callback_id'], 'ACK_IDEMPOTENT_REPLAY', now, cdict['ack_id'])
                conn.execute('COMMIT;')
                return {
                    'task_id': task_id,
                    'callback_id': cdict['callback_id'],
                    'ack_id': cdict['ack_id'],
                    'acknowledged_at': cdict['acknowledged_at'],
                    'state': 'ACKNOWLEDGED',
                    'idempotent_replay': True,
                    'result_sha256': cdict['result_sha256'],
                    'archive_bundle_sha256': cdict['archive_bundle_sha256'],
                    'live_authorized': False,
                    'dispatch_authorized': False,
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

            # Complete ACK atomically within the same BEGIN IMMEDIATE transaction (zero race window)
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
            'ack_id': ack_id,
            'acknowledged_at': ack_at,
            'state': 'ACKNOWLEDGED',
            'idempotent_replay': False,
            'result_sha256': cdict['result_sha256'],
            'archive_bundle_sha256': cdict['archive_bundle_sha256'],
            'live_authorized': False,
            'dispatch_authorized': False,
        }

    def mark_uncertain(self, task_id: str, reason: str) -> str:
        """Fail-closed transition for uncertain callback state; never retries Worker."""
        now = self._clock.now_utc()
        conn = self.handoff.gate.registry._connect()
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
