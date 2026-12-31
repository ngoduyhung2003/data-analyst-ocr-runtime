"""Durable Proposal Registry R02.1 Derivative (Closes REG-04 Read Trust Boundary).

Extends Registry R02 by enforcing _verify_registry_meta() inside a consistent
transactional readback in get_by_task_id(), preventing unchecked reads after
database metadata tampering.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

SCHEMA_VERSION = '1.0'
PROPOSAL_REPO_ID = 1507366094
ORCH07_ISSUE_ID = 7189786023
ORCH07_ISSUE_NUMBER = 1
ORCH07_TASK_ID = 'RES-AB-DOT-ORCH07'
ORCH07_PAYLOAD_SHA256 = '587b130d2815201660107651098cf605c37300a6cbff58c4e6c86f12e62b88aa'

ALLOWED_HISTORICAL_FIELDS = frozenset({
    'task_id', 'operation', 'synthetic', 'live_authorized', 'dispatch_authorized',
})
ALLOWED_PROPOSAL_FIELDS = frozenset({
    'task_id', 'operation', 'synthetic', 'live_authorized', 'dispatch_authorized', 'expires_at',
})


class ProposalError(ValueError):
    """Fail-closed validation or deduplication error."""


class ProposalDatabaseError(RuntimeError):
    """Fail-closed SQLite / transaction / metadata error."""


def _no_dup_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for k, v in pairs:
        if k in obj:
            raise ProposalError(f'DUPLICATE_JSON_KEY:{k}')
        obj[k] = v
    return obj


def _reject_constant(val: str) -> Any:
    raise ProposalError(f'NON_STANDARD_JSON_CONSTANT:{val}')


def strict_json_loads(raw_bytes: bytes) -> Any:
    try:
        return json.loads(
            raw_bytes.decode('utf-8'),
            object_pairs_hook=_no_dup_pairs,
            parse_constant=_reject_constant,
        )
    except ProposalError:
        raise
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProposalError(f'INVALID_JSON:{type(exc).__name__}') from None


def canonical_digest(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def parse_utc(ts: str) -> dt.datetime:
    if not isinstance(ts, str) or not ts.endswith('Z') or len(ts) != 20:
        raise ProposalError('INVALID_UTC_TIMESTAMP')
    try:
        return dt.datetime.strptime(ts, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)
    except ValueError:
        raise ProposalError('INVALID_UTC_TIMESTAMP') from None


class ProposalRegistry:
    """SQLite-backed durable proposal registry with atomic BEGIN IMMEDIATE deduplication
    and transactional metadata-verified readback (closes REG-04).
    """

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
            conn.execute('PRAGMA journal_mode=WAL;')
            conn.execute('PRAGMA synchronous=FULL;')
            conn.execute('PRAGMA busy_timeout=5000;')
            conn.execute('PRAGMA foreign_keys=ON;')
            return conn
        except sqlite3.Error as exc:
            raise ProposalDatabaseError(f'DB_CONNECT_FAILED:{type(exc).__name__}') from None

    @staticmethod
    def _verify_registry_meta(conn: sqlite3.Connection) -> None:
        rows = conn.execute('SELECT id, schema_version, repository_id FROM registry_meta;').fetchall()
        if len(rows) != 1 or tuple(rows[0]) != (1, SCHEMA_VERSION, PROPOSAL_REPO_ID):
            raise ProposalDatabaseError('REGISTRY_META_MISMATCH')

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS registry_meta (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    schema_version TEXT NOT NULL,
                    repository_id INTEGER NOT NULL
                );
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS proposals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    schema_version TEXT NOT NULL,
                    repository_id INTEGER NOT NULL,
                    issue_id INTEGER NOT NULL,
                    issue_number INTEGER NOT NULL,
                    task_id TEXT NOT NULL UNIQUE,
                    operation TEXT NOT NULL,
                    payload_sha256 TEXT NOT NULL,
                    canonical_digest TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('UNAPPROVED_PROPOSAL', 'HISTORICAL_TRANSPORT_EVIDENCE_ONLY')),
                    expires_at TEXT,
                    registered_at TEXT NOT NULL,
                    UNIQUE(repository_id, issue_id)
                );
                """
            )
            conn.execute(
                'INSERT OR IGNORE INTO registry_meta (id, schema_version, repository_id) VALUES (1, ?, ?);',
                (SCHEMA_VERSION, PROPOSAL_REPO_ID),
            )
            self._verify_registry_meta(conn)
            conn.execute('COMMIT;')
        except ProposalDatabaseError:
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
            raise ProposalDatabaseError(f'DB_INIT_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

    def register(
        self,
        *,
        repository_id: int,
        issue_id: int,
        issue_number: int,
        body_bytes: bytes,
        expected_payload_sha256: str | None = None,
        now_utc: str,
    ) -> dict[str, Any]:
        if type(repository_id) is not int or repository_id != PROPOSAL_REPO_ID:
            raise ProposalError('INVALID_REPOSITORY_ID')
        if type(issue_id) is not int or issue_id <= 0:
            raise ProposalError('INVALID_ISSUE_ID')
        if type(issue_number) is not int or issue_number <= 0:
            raise ProposalError('INVALID_ISSUE_NUMBER')
        if not isinstance(body_bytes, (bytes, bytearray)):
            raise ProposalError('INVALID_BODY_BYTES')

        now_dt = parse_utc(now_utc)
        actual_sha = hashlib.sha256(body_bytes).hexdigest()
        if expected_payload_sha256 is not None and actual_sha != expected_payload_sha256:
            raise ProposalError('PAYLOAD_DIGEST_MISMATCH')

        payload = strict_json_loads(bytes(body_bytes))
        if not isinstance(payload, dict):
            raise ProposalError('PAYLOAD_NOT_OBJECT')

        task_id = payload.get('task_id')
        if not isinstance(task_id, str) or not task_id.strip() or len(task_id) > 128:
            raise ProposalError('INVALID_TASK_ID')
        if payload.get('operation') != 'echo_ping':
            raise ProposalError('INVALID_OPERATION')
        if payload.get('synthetic') is not True:
            raise ProposalError('SYNTHETIC_REQUIRED')
        if payload.get('live_authorized') is not False or payload.get('dispatch_authorized') is not False:
            raise ProposalError('UNAUTHORIZED_EXECUTION_FLAG')

        touches_historical = (
            issue_id == ORCH07_ISSUE_ID
            or issue_number == ORCH07_ISSUE_NUMBER
            or task_id == ORCH07_TASK_ID
        )
        exact_orch07 = (
            issue_id == ORCH07_ISSUE_ID
            and issue_number == ORCH07_ISSUE_NUMBER
            and task_id == ORCH07_TASK_ID
            and actual_sha == ORCH07_PAYLOAD_SHA256
        )
        if touches_historical and not exact_orch07:
            raise ProposalError('RESERVED_HISTORICAL_IDENTITY_CONFLICT')

        keys = set(payload.keys())
        if exact_orch07:
            if keys != ALLOWED_HISTORICAL_FIELDS:
                raise ProposalError('UNKNOWN_PAYLOAD_FIELD')
            status = 'HISTORICAL_TRANSPORT_EVIDENCE_ONLY'
            expires_at = None
        else:
            if keys != ALLOWED_PROPOSAL_FIELDS:
                unknown = keys - ALLOWED_PROPOSAL_FIELDS
                if unknown:
                    raise ProposalError('UNKNOWN_PAYLOAD_FIELD')
                raise ProposalError('MISSING_REQUIRED_FIELD')
            expires_at = payload.get('expires_at')
            exp_dt = parse_utc(expires_at)
            if exp_dt <= now_dt:
                raise ProposalError('PROPOSAL_EXPIRED')
            status = 'UNAPPROVED_PROPOSAL'

        canon = canonical_digest(payload)
        conn = self._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_registry_meta(conn)
            row = conn.execute(
                'SELECT task_id, payload_sha256, status FROM proposals WHERE task_id = ?;',
                (task_id,),
            ).fetchone()
            if row is not None:
                conn.execute('ROLLBACK;')
                if row[1] == actual_sha:
                    raise ProposalError('DUPLICATE_PROPOSAL')
                raise ProposalError('PAYLOAD_CONFLICT_TAMPERED')

            row_issue = conn.execute(
                'SELECT task_id FROM proposals WHERE repository_id = ? AND issue_id = ?;',
                (repository_id, issue_id),
            ).fetchone()
            if row_issue is not None:
                conn.execute('ROLLBACK;')
                raise ProposalError('DUPLICATE_ISSUE_ID')

            conn.execute(
                """
                INSERT INTO proposals (
                    schema_version, repository_id, issue_id, issue_number,
                    task_id, operation, payload_sha256, canonical_digest,
                    status, expires_at, registered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    SCHEMA_VERSION, repository_id, issue_id, issue_number,
                    task_id, 'echo_ping', actual_sha, canon,
                    status, expires_at, now_utc,
                ),
            )
            conn.execute('COMMIT;')
        except (ProposalError, ProposalDatabaseError):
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
            raise ProposalDatabaseError(f'DB_TX_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

        return {
            'schema_version': SCHEMA_VERSION,
            'repository_id': repository_id,
            'issue_id': issue_id,
            'issue_number': issue_number,
            'task_id': task_id,
            'payload_sha256': actual_sha,
            'canonical_digest': canon,
            'status': status,
            'executable': False,
        }

    def get_by_task_id(self, task_id: str) -> dict[str, Any] | None:
        """REG-04 closure: consistent transactional readback with mandatory
        registry_meta verification before returning any proposal record.
        """
        conn = self._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN;')
            self._verify_registry_meta(conn)
            row = conn.execute('SELECT * FROM proposals WHERE task_id = ?;', (task_id,)).fetchone()
            conn.execute('COMMIT;')
            return dict(row) if row is not None else None
        except ProposalDatabaseError:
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
            raise ProposalDatabaseError(f'DB_READ_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()
