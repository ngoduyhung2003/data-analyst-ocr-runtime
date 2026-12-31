"""Proposal Admission Gate R03 (Isolated, Offline, Stdlib + SQLite).

Closes REG-07 (Incomplete Admission Schema Verification):
- Enforces exact column definitions (name, type, notnull, pk) via PRAGMA table_info.
- Enforces exact UNIQUE constraints, FOREIGN KEYs, and canonical DDL SHA-256 fingerprints
  (comment-stripped, whitespace-normalized) for admission_meta, admissions, and admission_journal.
- Rejects missing/extra columns, modified CHECK constraints, and spoofed DDL comments/tokens.
- Preserves R02 two-phase durable journal, zero-retry recovery, and non-executable outputs.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from proposal_registry import (
    ORCH07_ISSUE_ID,
    ORCH07_ISSUE_NUMBER,
    ORCH07_TASK_ID,
    PROPOSAL_REPO_ID,
    SCHEMA_VERSION,
    ProposalDatabaseError,
    ProposalError,
    ProposalRegistry,
    parse_utc,
)

ADMISSION_SCHEMA_VERSION = '2.0'
PERMIT_ID_RE = re.compile(r'^PRM-[A-Z0-9]{12,32}$')
HEX64_RE = re.compile(r'^[0-9a-f]{64}$')
MOCK_AUTH_ORIGIN = 'OFFLINE_SYNTHETIC_MOCK_NOT_REAL_OWNER'

ADMISSION_META_DDL = """
CREATE TABLE admission_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    admission_schema_version TEXT NOT NULL,
    repository_id INTEGER NOT NULL
)
""".strip()

ADMISSIONS_DDL = """
CREATE TABLE admissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admission_schema_version TEXT NOT NULL,
    repository_id INTEGER NOT NULL,
    issue_id INTEGER NOT NULL,
    issue_number INTEGER NOT NULL,
    task_id TEXT NOT NULL UNIQUE,
    payload_sha256 TEXT NOT NULL,
    canonical_digest TEXT NOT NULL,
    permit_id TEXT NOT NULL UNIQUE,
    authorization_origin TEXT NOT NULL,
    binding_digest TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('ADMITTED_NON_EXECUTABLE_CANDIDATE', 'ADMISSION_UNCERTAIN_HALTED')
    ),
    live_authorized INTEGER NOT NULL CHECK (live_authorized = 0),
    dispatch_authorized INTEGER NOT NULL CHECK (dispatch_authorized = 0),
    admitted_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES proposals(task_id)
)
""".strip()

ADMISSION_JOURNAL_DDL = """
CREATE TABLE admission_journal (
    task_id TEXT PRIMARY KEY,
    permit_id TEXT NOT NULL UNIQUE,
    authorization_origin TEXT NOT NULL,
    binding_digest TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('PENDING_ADMISSION', 'COMMITTED', 'UNCERTAIN_HALTED')),
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES proposals(task_id)
)
""".strip()


def _canonical_ddl_sha256(sql: str) -> str:
    # Strip SQL comments, normalize IF NOT EXISTS, and collapse whitespace
    no_block = re.sub(r'/\*.*?\*/', ' ', sql, flags=re.S)
    no_line = re.sub(r'--[^\r\n]*', ' ', no_block)
    norm = re.sub(r'\s+', ' ', no_line).strip()
    norm = re.sub(r'^CREATE TABLE IF NOT EXISTS ', 'CREATE TABLE ', norm, flags=re.I)
    return hashlib.sha256(norm.encode('utf-8')).hexdigest()


EXPECTED_DDL_SHA256 = {
    'admission_meta': _canonical_ddl_sha256(ADMISSION_META_DDL),
    'admissions': _canonical_ddl_sha256(ADMISSIONS_DDL),
    'admission_journal': _canonical_ddl_sha256(ADMISSION_JOURNAL_DDL),
}

EXPECTED_COLUMNS = {
    'admission_meta': [
        ('id', 'INTEGER', 0, 1),
        ('admission_schema_version', 'TEXT', 1, 0),
        ('repository_id', 'INTEGER', 1, 0),
    ],
    'admissions': [
        ('id', 'INTEGER', 0, 1),
        ('admission_schema_version', 'TEXT', 1, 0),
        ('repository_id', 'INTEGER', 1, 0),
        ('issue_id', 'INTEGER', 1, 0),
        ('issue_number', 'INTEGER', 1, 0),
        ('task_id', 'TEXT', 1, 0),
        ('payload_sha256', 'TEXT', 1, 0),
        ('canonical_digest', 'TEXT', 1, 0),
        ('permit_id', 'TEXT', 1, 0),
        ('authorization_origin', 'TEXT', 1, 0),
        ('binding_digest', 'TEXT', 1, 0),
        ('status', 'TEXT', 1, 0),
        ('live_authorized', 'INTEGER', 1, 0),
        ('dispatch_authorized', 'INTEGER', 1, 0),
        ('admitted_at', 'TEXT', 1, 0),
    ],
    'admission_journal': [
        ('task_id', 'TEXT', 0, 1),
        ('permit_id', 'TEXT', 1, 0),
        ('authorization_origin', 'TEXT', 1, 0),
        ('binding_digest', 'TEXT', 1, 0),
        ('state', 'TEXT', 1, 0),
        ('recorded_at', 'TEXT', 1, 0),
    ],
}


class AdmissionError(ValueError):
    """Fail-closed admission validation, authorization, replay, or recovery error."""


class AdmissionDatabaseError(RuntimeError):
    """Fail-closed SQLite / schema / transaction / crash-uncertainty error."""


class TrustedClock(Protocol):
    def now_utc(self) -> str: ...


class SystemUtcClock:
    def now_utc(self) -> str:
        return dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


@dataclass(frozen=True)
class SyntheticPermitReceipt:
    permit_id: str
    repository_id: int
    issue_id: int
    task_id: str
    payload_sha256: str
    canonical_digest: str
    expires_at: str
    signature_hex: str
    live_authorized: bool = False
    dispatch_authorized: bool = False


@dataclass(frozen=True)
class VerifiedAuthorization:
    permit_id: str
    authorization_origin: str
    verified_at: str
    binding_digest: str


class OwnerAuthorityVerifier(Protocol):
    def verify(
        self,
        permit_evidence: Any,
        *,
        expected_repository_id: int,
        expected_issue_id: int,
        expected_task_id: str,
        expected_payload_sha256: str,
        expected_canonical_digest: str,
        now_utc: str,
    ) -> VerifiedAuthorization: ...


class SyntheticMockOwnerVerifier:
    """Offline HMAC-SHA256 mock verifier for synthetic tests ONLY."""

    def __init__(self, secret_key: bytes):
        if not isinstance(secret_key, (bytes, bytearray)) or len(secret_key) < 16:
            raise AdmissionError('INVALID_MOCK_SECRET')
        self._key = bytes(secret_key)

    def _sign_fields(
        self,
        *,
        permit_id: str,
        repository_id: int,
        issue_id: int,
        task_id: str,
        payload_sha256: str,
        canonical_digest: str,
        expires_at: str,
    ) -> str:
        msg = json.dumps(
            {
                'permit_id': permit_id,
                'repository_id': repository_id,
                'issue_id': issue_id,
                'task_id': task_id,
                'payload_sha256': payload_sha256,
                'canonical_digest': canonical_digest,
                'expires_at': expires_at,
                'origin': MOCK_AUTH_ORIGIN,
            },
            sort_keys=True,
            separators=(',', ':'),
        ).encode('utf-8')
        return hmac.new(self._key, msg, hashlib.sha256).hexdigest()

    def issue_synthetic_receipt(
        self,
        *,
        permit_id: str,
        repository_id: int,
        issue_id: int,
        task_id: str,
        payload_sha256: str,
        canonical_digest: str,
        expires_at: str,
        live_authorized: bool = False,
        dispatch_authorized: bool = False,
    ) -> SyntheticPermitReceipt:
        sig = self._sign_fields(
            permit_id=permit_id,
            repository_id=repository_id,
            issue_id=issue_id,
            task_id=task_id,
            payload_sha256=payload_sha256,
            canonical_digest=canonical_digest,
            expires_at=expires_at,
        )
        return SyntheticPermitReceipt(
            permit_id=permit_id,
            repository_id=repository_id,
            issue_id=issue_id,
            task_id=task_id,
            payload_sha256=payload_sha256,
            canonical_digest=canonical_digest,
            expires_at=expires_at,
            signature_hex=sig,
            live_authorized=live_authorized,
            dispatch_authorized=dispatch_authorized,
        )

    def verify(
        self,
        permit_evidence: Any,
        *,
        expected_repository_id: int,
        expected_issue_id: int,
        expected_task_id: str,
        expected_payload_sha256: str,
        expected_canonical_digest: str,
        now_utc: str,
    ) -> VerifiedAuthorization:
        if not isinstance(permit_evidence, SyntheticPermitReceipt):
            raise AdmissionError('UNVERIFIED_PERMIT_AUTHORITY')
        if not isinstance(permit_evidence.permit_id, str) or not PERMIT_ID_RE.fullmatch(permit_evidence.permit_id):
            raise AdmissionError('INVALID_PERMIT_ID')
        if permit_evidence.live_authorized is not False or permit_evidence.dispatch_authorized is not False:
            raise AdmissionError('UNAUTHORIZED_EXECUTION_FLAG_IN_PERMIT')
        if permit_evidence.repository_id != expected_repository_id or permit_evidence.issue_id != expected_issue_id:
            raise AdmissionError('PERMIT_IDENTITY_BINDING_MISMATCH')
        if permit_evidence.task_id != expected_task_id:
            raise AdmissionError('PERMIT_TASK_BINDING_MISMATCH')
        if (
            permit_evidence.payload_sha256 != expected_payload_sha256
            or permit_evidence.canonical_digest != expected_canonical_digest
        ):
            raise AdmissionError('PERMIT_DIGEST_BINDING_MISMATCH')

        if parse_utc(permit_evidence.expires_at) <= parse_utc(now_utc):
            raise AdmissionError('PERMIT_EXPIRED')

        expected_sig = self._sign_fields(
            permit_id=permit_evidence.permit_id,
            repository_id=permit_evidence.repository_id,
            issue_id=permit_evidence.issue_id,
            task_id=permit_evidence.task_id,
            payload_sha256=permit_evidence.payload_sha256,
            canonical_digest=permit_evidence.canonical_digest,
            expires_at=permit_evidence.expires_at,
        )
        if not isinstance(permit_evidence.signature_hex, str) or not hmac.compare_digest(
            permit_evidence.signature_hex, expected_sig
        ):
            raise AdmissionError('PERMIT_SIGNATURE_INVALID')

        return VerifiedAuthorization(
            permit_id=permit_evidence.permit_id,
            authorization_origin=MOCK_AUTH_ORIGIN,
            verified_at=now_utc,
            binding_digest=expected_sig,
        )


class ProposalAdmissionGate:
    """Atomic, single-use admission gate with canonical DDL + PRAGMA schema verification (REG-07)
    and controlled durable uncertain-state recovery (REG-06).
    """

    def __init__(
        self,
        db_path: Path | str,
        *,
        authority_verifier: OwnerAuthorityVerifier,
        trusted_clock: TrustedClock | None = None,
    ):
        if authority_verifier is None or not callable(getattr(authority_verifier, 'verify', None)):
            raise AdmissionError('AUTHORITY_VERIFIER_REQUIRED')
        self.db_path = Path(db_path)
        self.registry = ProposalRegistry(self.db_path)
        self._verifier = authority_verifier
        self._clock: TrustedClock = trusted_clock if trusted_clock is not None else SystemUtcClock()
        self._init_admission_schema()

    def _verify_table_contract(self, conn: sqlite3.Connection, table_name: str) -> None:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?;",
            (table_name,),
        ).fetchone()
        if row is None or not row[0]:
            raise AdmissionDatabaseError(f'{table_name.upper()}_TABLE_MISSING')

        actual_cols = [(r[1], r[2], r[3], r[5]) for r in conn.execute(f'PRAGMA table_info("{table_name}");').fetchall()]
        if actual_cols != EXPECTED_COLUMNS[table_name]:
            raise AdmissionDatabaseError(f'{table_name.upper()}_COLUMNS_MISMATCH')

        if _canonical_ddl_sha256(str(row[0])) != EXPECTED_DDL_SHA256[table_name]:
            raise AdmissionDatabaseError(f'{table_name.upper()}_SCHEMA_FINGERPRINT_MISMATCH')

    def _verify_admission_schema(self, conn: sqlite3.Connection) -> None:
        """REG-07: Exact PRAGMA + canonical DDL fingerprint validation for
        admission_meta, admissions, and admission_journal.
        """
        self.registry._verify_registry_meta(conn)

        for tbl in ('admission_meta', 'admissions', 'admission_journal'):
            self._verify_table_contract(conn, tbl)

        meta_rows = conn.execute(
            'SELECT id, admission_schema_version, repository_id FROM admission_meta;'
        ).fetchall()
        if len(meta_rows) != 1 or tuple(meta_rows[0]) != (1, ADMISSION_SCHEMA_VERSION, PROPOSAL_REPO_ID):
            raise AdmissionDatabaseError('ADMISSION_META_MISMATCH')

        # Verify UNIQUE indexes on admissions & admission_journal
        adm_uniques = {
            tuple(r[2] for r in conn.execute(f'PRAGMA index_info("{idx[1]}");').fetchall())
            for idx in conn.execute('PRAGMA index_list(admissions);').fetchall()
            if idx[2] == 1
        }
        if ('task_id',) not in adm_uniques or ('permit_id',) not in adm_uniques:
            raise AdmissionDatabaseError('ADMISSIONS_UNIQUE_CONSTRAINT_MISSING')

        j_uniques = {
            tuple(r[2] for r in conn.execute(f'PRAGMA index_info("{idx[1]}");').fetchall())
            for idx in conn.execute('PRAGMA index_list(admission_journal);').fetchall()
            if idx[2] == 1
        }
        if ('permit_id',) not in j_uniques:
            raise AdmissionDatabaseError('ADMISSION_JOURNAL_UNIQUE_CONSTRAINT_MISSING')

        # Verify FOREIGN KEYs on admissions & admission_journal
        adm_fks = [(r[2], r[3], r[4]) for r in conn.execute('PRAGMA foreign_key_list(admissions);').fetchall()]
        if ('proposals', 'task_id', 'task_id') not in adm_fks:
            raise AdmissionDatabaseError('ADMISSIONS_FOREIGN_KEY_MISSING')

        j_fks = [(r[2], r[3], r[4]) for r in conn.execute('PRAGMA foreign_key_list(admission_journal);').fetchall()]
        if ('proposals', 'task_id', 'task_id') not in j_fks:
            raise AdmissionDatabaseError('ADMISSION_JOURNAL_FOREIGN_KEY_MISSING')

    def _init_admission_schema(self) -> None:
        conn = self.registry._connect()
        try:
            conn.execute('BEGIN IMMEDIATE;')
            self.registry._verify_registry_meta(conn)
            conn.execute(ADMISSION_META_DDL.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ', 1) + ';')
            conn.execute(ADMISSIONS_DDL.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ', 1) + ';')
            conn.execute(ADMISSION_JOURNAL_DDL.replace('CREATE TABLE ', 'CREATE TABLE IF NOT EXISTS ', 1) + ';')
            conn.execute(
                'INSERT OR IGNORE INTO admission_meta (id, admission_schema_version, repository_id) VALUES (1, ?, ?);',
                (ADMISSION_SCHEMA_VERSION, PROPOSAL_REPO_ID),
            )
            self._verify_admission_schema(conn)
            conn.execute('COMMIT;')
        except (AdmissionDatabaseError, ProposalDatabaseError):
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
            raise AdmissionDatabaseError(f'ADMISSION_INIT_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

    def admit(
        self,
        *,
        task_id: str,
        permit_evidence: Any,
        expected_payload_sha256: str | None = None,
        expected_canonical_digest: str | None = None,
        _fault_after_journal_hook: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(task_id, str) or not task_id.strip():
            raise AdmissionError('INVALID_TASK_ID')
        if permit_evidence is None or isinstance(permit_evidence, (str, bool)):
            raise AdmissionError('UNVERIFIED_PERMIT_AUTHORITY')

        now_utc = self._clock.now_utc()
        now_dt = parse_utc(now_utc)

        conn = self.registry._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_admission_schema(conn)

            row = conn.execute('SELECT * FROM proposals WHERE task_id = ?;', (task_id,)).fetchone()
            if row is None:
                raise AdmissionError('PROPOSAL_NOT_FOUND')
            if row['status'] == 'HISTORICAL_TRANSPORT_EVIDENCE_ONLY':
                raise AdmissionError('HISTORICAL_EVIDENCE_NOT_ADMITTABLE')
            if row['status'] != 'UNAPPROVED_PROPOSAL':
                raise AdmissionError('INVALID_PROPOSAL_STATUS')

            if (
                row['schema_version'] != SCHEMA_VERSION
                or row['repository_id'] != PROPOSAL_REPO_ID
                or row['operation'] != 'echo_ping'
                or row['issue_id'] <= 0
                or row['issue_number'] <= 0
            ):
                raise AdmissionError('PROPOSAL_INTEGRITY_INVALID')
            if (
                row['issue_id'] == ORCH07_ISSUE_ID
                or row['issue_number'] == ORCH07_ISSUE_NUMBER
                or row['task_id'] == ORCH07_TASK_ID
            ):
                raise AdmissionError('HISTORICAL_EVIDENCE_NOT_ADMITTABLE')
            if not (HEX64_RE.fullmatch(row['payload_sha256']) and HEX64_RE.fullmatch(row['canonical_digest'])):
                raise AdmissionError('PROPOSAL_DIGEST_FORMAT_INVALID')
            if expected_payload_sha256 is not None and row['payload_sha256'] != expected_payload_sha256:
                raise AdmissionError('PAYLOAD_DIGEST_MISMATCH')
            if expected_canonical_digest is not None and row['canonical_digest'] != expected_canonical_digest:
                raise AdmissionError('CANONICAL_DIGEST_MISMATCH')

            if parse_utc(row['expires_at']) <= now_dt:
                raise AdmissionError('PROPOSAL_EXPIRED')

            j_row = conn.execute('SELECT state FROM admission_journal WHERE task_id = ?;', (task_id,)).fetchone()
            if j_row is not None:
                if j_row['state'] in ('PENDING_ADMISSION', 'UNCERTAIN_HALTED'):
                    raise AdmissionError('ADMISSION_UNCERTAIN_NO_RETRY')
                raise AdmissionError('DUPLICATE_ADMISSION_REJECTED')

            existing = conn.execute('SELECT status FROM admissions WHERE task_id = ?;', (task_id,)).fetchone()
            if existing is not None:
                if existing['status'] == 'ADMISSION_UNCERTAIN_HALTED':
                    raise AdmissionError('ADMISSION_UNCERTAIN_NO_RETRY')
                raise AdmissionError('DUPLICATE_ADMISSION_REJECTED')

            verified = self._verifier.verify(
                permit_evidence,
                expected_repository_id=row['repository_id'],
                expected_issue_id=row['issue_id'],
                expected_task_id=row['task_id'],
                expected_payload_sha256=row['payload_sha256'],
                expected_canonical_digest=row['canonical_digest'],
                now_utc=now_utc,
            )
            if not isinstance(verified, VerifiedAuthorization) or not PERMIT_ID_RE.fullmatch(verified.permit_id):
                raise AdmissionError('UNVERIFIED_PERMIT_AUTHORITY')

            dup_permit = conn.execute(
                'SELECT task_id FROM admission_journal WHERE permit_id = ? UNION SELECT task_id FROM admissions WHERE permit_id = ?;',
                (verified.permit_id, verified.permit_id),
            ).fetchone()
            if dup_permit is not None:
                raise AdmissionError('PERMIT_REPLAY_REJECTED')

            conn.execute(
                """
                INSERT INTO admission_journal (
                    task_id, permit_id, authorization_origin, binding_digest, state, recorded_at
                ) VALUES (?, ?, ?, ?, 'PENDING_ADMISSION', ?);
                """,
                (row['task_id'], verified.permit_id, verified.authorization_origin, verified.binding_digest, now_utc),
            )
            prop_snapshot = dict(row)
            conn.execute('COMMIT;')
        except (AdmissionError, AdmissionDatabaseError, ProposalError, ProposalDatabaseError):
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
            raise AdmissionDatabaseError(f'ADMISSION_TX_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

        if _fault_after_journal_hook is not None:
            _fault_after_journal_hook()

        conn2 = self.registry._connect()
        try:
            conn2.execute('BEGIN IMMEDIATE;')
            self._verify_admission_schema(conn2)
            conn2.execute(
                """
                INSERT INTO admissions (
                    admission_schema_version, repository_id, issue_id, issue_number,
                    task_id, payload_sha256, canonical_digest, permit_id,
                    authorization_origin, binding_digest, status,
                    live_authorized, dispatch_authorized, admitted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ADMITTED_NON_EXECUTABLE_CANDIDATE', 0, 0, ?);
                """,
                (
                    ADMISSION_SCHEMA_VERSION, prop_snapshot['repository_id'], prop_snapshot['issue_id'],
                    prop_snapshot['issue_number'], prop_snapshot['task_id'], prop_snapshot['payload_sha256'],
                    prop_snapshot['canonical_digest'], verified.permit_id, verified.authorization_origin,
                    verified.binding_digest, now_utc,
                ),
            )
            conn2.execute(
                "UPDATE admission_journal SET state = 'COMMITTED' WHERE task_id = ? AND state = 'PENDING_ADMISSION';",
                (prop_snapshot['task_id'],),
            )
            conn2.execute('COMMIT;')
        except (AdmissionDatabaseError, ProposalDatabaseError):
            try:
                conn2.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise
        except sqlite3.Error as exc:
            try:
                conn2.execute('ROLLBACK;')
            except sqlite3.Error:
                pass
            raise AdmissionDatabaseError(f'ADMISSION_COMMIT_UNCERTAIN:{type(exc).__name__}') from None
        finally:
            conn2.close()

        return {
            'admission_schema_version': ADMISSION_SCHEMA_VERSION,
            'repository_id': prop_snapshot['repository_id'],
            'issue_id': prop_snapshot['issue_id'],
            'issue_number': prop_snapshot['issue_number'],
            'task_id': prop_snapshot['task_id'],
            'payload_sha256': prop_snapshot['payload_sha256'],
            'canonical_digest': prop_snapshot['canonical_digest'],
            'permit_id': verified.permit_id,
            'authorization_origin': verified.authorization_origin,
            'binding_digest': verified.binding_digest,
            'admitted_at': now_utc,
            'status': 'ADMITTED_NON_EXECUTABLE_CANDIDATE',
            'live_authorized': False,
            'dispatch_authorized': False,
            'executable': False,
        }

    def recover_uncertain_admission(self, task_id: str) -> dict[str, Any]:
        if not isinstance(task_id, str) or not task_id.strip():
            raise AdmissionError('INVALID_TASK_ID')
        now_utc = self._clock.now_utc()
        conn = self.registry._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN IMMEDIATE;')
            self._verify_admission_schema(conn)

            j_row = conn.execute('SELECT * FROM admission_journal WHERE task_id = ?;', (task_id,)).fetchone()
            if j_row is None:
                raise AdmissionError('NO_UNCERTAIN_EVIDENCE_FOR_RECOVERY')
            if j_row['state'] == 'UNCERTAIN_HALTED':
                raise AdmissionError('ALREADY_RECOVERED_UNCERTAIN_HALTED')
            if j_row['state'] != 'PENDING_ADMISSION':
                raise AdmissionError('NOT_PENDING_UNCERTAIN_STATE')

            existing = conn.execute('SELECT status FROM admissions WHERE task_id = ?;', (task_id,)).fetchone()
            if existing is not None:
                raise AdmissionError('ADMISSION_ALREADY_PRESENT')

            prop = conn.execute('SELECT * FROM proposals WHERE task_id = ?;', (task_id,)).fetchone()
            if prop is None:
                raise AdmissionDatabaseError('PROPOSAL_MISSING_FOR_JOURNAL')

            conn.execute(
                """
                INSERT INTO admissions (
                    admission_schema_version, repository_id, issue_id, issue_number,
                    task_id, payload_sha256, canonical_digest, permit_id,
                    authorization_origin, binding_digest, status,
                    live_authorized, dispatch_authorized, admitted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'ADMISSION_UNCERTAIN_HALTED', 0, 0, ?);
                """,
                (
                    ADMISSION_SCHEMA_VERSION, prop['repository_id'], prop['issue_id'], prop['issue_number'],
                    prop['task_id'], prop['payload_sha256'], prop['canonical_digest'], j_row['permit_id'],
                    j_row['authorization_origin'], j_row['binding_digest'], now_utc,
                ),
            )
            conn.execute(
                "UPDATE admission_journal SET state = 'UNCERTAIN_HALTED' WHERE task_id = ? AND state = 'PENDING_ADMISSION';",
                (task_id,),
            )
            conn.execute('COMMIT;')
        except (AdmissionError, AdmissionDatabaseError, ProposalDatabaseError):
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
            raise AdmissionDatabaseError(f'RECOVERY_TX_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()

        return {
            'task_id': task_id,
            'permit_id': j_row['permit_id'],
            'status': 'ADMISSION_UNCERTAIN_HALTED',
            'recovered_at': now_utc,
            'live_authorized': False,
            'dispatch_authorized': False,
            'executable': False,
        }

    def get_admission(self, task_id: str) -> dict[str, Any] | None:
        conn = self.registry._connect()
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('BEGIN;')
            self._verify_admission_schema(conn)
            row = conn.execute('SELECT * FROM admissions WHERE task_id = ?;', (task_id,)).fetchone()
            conn.execute('COMMIT;')
            return dict(row) if row is not None else None
        except (AdmissionDatabaseError, ProposalDatabaseError):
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
            raise AdmissionDatabaseError(f'ADMISSION_READ_FAILED:{type(exc).__name__}') from None
        finally:
            conn.close()
