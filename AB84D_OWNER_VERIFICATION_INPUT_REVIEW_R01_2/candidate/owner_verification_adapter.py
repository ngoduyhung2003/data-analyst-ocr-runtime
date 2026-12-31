"""AB84D Real Owner Verification Adapter R01 (VERIFICATION-ONLY, NON-EXECUTABLE).

Domain-separated consent type OWNER_FOREGROUND_VERIFICATION_ONLY.

Binds ONE foreground Owner confirmation to: proposal repository/issue/task/payload/canonical digest/expiry,
actual isolated Controller session_id / plan_sha256 / candidate_sha256 / authority_db_uuid (read from the
authoritative Registry and AuthorityStore, never from caller-supplied identity fields).

The receipt is NOT an OperationalAuthorityBundle, NOT a LIVE_BOUNDED permit, and carries no field that
R04 accepts as authority. executable / live_authorized / dispatch_authorized are always False.
It is not cryptographic host attestation, and the local SQLite store is cooperative (same-user OS code
or raw DB tampering is out of scope, identical to the R04 AuthorityStore limitation).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Callable

CONSENT_TYPE = 'OWNER_FOREGROUND_VERIFICATION_ONLY'
DOMAIN = 'AB84D/OWNER_FOREGROUND_VERIFICATION_ONLY/v1'
SCHEMA_VERSION = '1.0'
MODE_PRODUCTION = 'PRODUCTION_VERIFICATION'
MODE_SYNTHETIC = 'SYNTHETIC_TEST'
SRC_REAL = 'WINDOWS_FOREGROUND_CONSOLE'
SRC_SYNTH = 'SYNTHETIC_TEST_FOREGROUND'
PROPOSAL_REPO_ID = 1507366094
OPERATIONAL_REPO_ID = 1476547815
ORCH07_TASK_ID = 'RES-AB-DOT-ORCH07'
ORCH07_ISSUE_ID = 7189786023
MAX_CHALLENGE_TTL = 300
RECEIPT_TTL = 600
HEX64 = re.compile(r'^[0-9a-f]{64}$')
STATES = ('ISSUED', 'CONSUMING', 'CONSUMED', 'REJECTED', 'EXPIRED', 'UNCERTAIN')
SCOPE = {
    'executable': False, 'live_authorized': False, 'dispatch_authorized': False,
    'operational_authority': False, 'controller_execution': False, 'worker_execution': False,
}
BINDING_FIELDS = (
    'proposal_repository_id', 'issue_id', 'issue_number', 'task_id', 'payload_sha256', 'canonical_digest',
    'proposal_expires_at', 'session_id', 'plan_sha256', 'candidate_sha256', 'authority_db_uuid',
)

DDL = {
    'verify_meta': (
        "CREATE TABLE verify_meta (id INTEGER PRIMARY KEY CHECK(id = 1), schema_version TEXT NOT NULL, "
        "consent_type TEXT NOT NULL, domain TEXT NOT NULL, store_mode TEXT NOT NULL "
        "CHECK(store_mode IN ('PRODUCTION_VERIFICATION','SYNTHETIC_TEST')))"
    ),
    'challenges': (
        "CREATE TABLE challenges (challenge_id TEXT PRIMARY KEY, task_id TEXT NOT NULL UNIQUE, "
        "binding_sha256 TEXT NOT NULL, binding_json TEXT NOT NULL, phrase_sha256 TEXT NOT NULL, "
        "issued_at TEXT NOT NULL, challenge_expires_at TEXT NOT NULL, "
        "state TEXT NOT NULL CHECK(state IN ('ISSUED','CONSUMING','CONSUMED','REJECTED','EXPIRED','UNCERTAIN')), "
        "consent_id TEXT UNIQUE, receipt_json TEXT, receipt_sha256 TEXT, reason TEXT, updated_at TEXT NOT NULL)"
    ),
    'journal': (
        "CREATE TABLE journal (seq INTEGER PRIMARY KEY AUTOINCREMENT, challenge_id TEXT NOT NULL, "
        "event TEXT NOT NULL, at TEXT NOT NULL, detail TEXT)"
    ),
}

GLOBAL_SCHEMA_VERSION = '1.0'
GLOBAL_DOMAIN = 'AB84D/OWNER_FOREGROUND_VERIFICATION_GLOBAL_ATTEMPT/v1'
GLOBAL_STATES = ('RESERVED', 'ISSUED', 'CONSUMED', 'REJECTED', 'EXPIRED', 'UNCERTAIN')
GLOBAL_DDL = {
    'global_meta': (
        "CREATE TABLE global_meta (id INTEGER PRIMARY KEY CHECK(id = 1), schema_version TEXT NOT NULL, "
        "domain TEXT NOT NULL, store_mode TEXT NOT NULL "
        "CHECK(store_mode IN ('PRODUCTION_VERIFICATION','SYNTHETIC_TEST')))"
    ),
    'global_attempts': (
        "CREATE TABLE global_attempts (task_id TEXT PRIMARY KEY, run_dir TEXT NOT NULL, "
        "verify_db_path TEXT NOT NULL, challenge_id TEXT, "
        "state TEXT NOT NULL CHECK(state IN ('RESERVED','ISSUED','CONSUMED','REJECTED','EXPIRED','UNCERTAIN')), "
        "reserved_at TEXT NOT NULL, updated_at TEXT NOT NULL, reason TEXT)"
    ),
    'global_journal': (
        "CREATE TABLE global_journal (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, "
        "event TEXT NOT NULL, at TEXT NOT NULL, detail TEXT)"
    ),
}


class VerificationError(ValueError):
    """Fail-closed validation / consent error."""


class VerificationDatabaseError(RuntimeError):
    """Fail-closed store / schema / transaction error."""


def _canon(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')


def sha256_hex(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def binding_digest(binding: dict) -> str:
    return sha256_hex(DOMAIN.encode() + b'|BINDING|' + _canon({k: binding[k] for k in BINDING_FIELDS}))


def receipt_digest(body: dict) -> str:
    return sha256_hex(DOMAIN.encode() + b'|RECEIPT|' + _canon(body))


def _parse(ts: str) -> dt.datetime:
    if not isinstance(ts, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', ts):
        raise VerificationError('TIMESTAMP_INVALID')
    return dt.datetime.strptime(ts, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)


def _fmt(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class SystemUtcClock:
    def now_utc(self) -> str:
        return _fmt(dt.datetime.now(dt.timezone.utc))


def validate_binding(b: Any) -> dict:
    if not isinstance(b, dict) or set(b.keys()) != set(BINDING_FIELDS):
        raise VerificationError('BINDING_FIELDS_INVALID')
    if b['proposal_repository_id'] != PROPOSAL_REPO_ID or type(b['proposal_repository_id']) is not int:
        raise VerificationError('BINDING_REPOSITORY_INVALID')
    for k in ('issue_id', 'issue_number'):
        if type(b[k]) is not int or b[k] <= 0:
            raise VerificationError('BINDING_ISSUE_INVALID')
    if b['task_id'] == ORCH07_TASK_ID or b['issue_id'] == ORCH07_ISSUE_ID:
        raise VerificationError('BINDING_HISTORICAL_IDENTITY_FORBIDDEN')
    if not isinstance(b['task_id'], str) or not re.fullmatch(r'[A-Za-z0-9_.-]{6,96}', b['task_id']):
        raise VerificationError('BINDING_TASK_INVALID')
    for k in ('payload_sha256', 'canonical_digest', 'plan_sha256', 'candidate_sha256'):
        if not isinstance(b[k], str) or not HEX64.fullmatch(b[k]):
            raise VerificationError(f'BINDING_DIGEST_INVALID:{k}')
    for k in ('session_id', 'authority_db_uuid'):
        try:
            uuid.UUID(b[k])
        except Exception:
            raise VerificationError(f'BINDING_UUID_INVALID:{k}') from None
    _parse(b['proposal_expires_at'])
    return {k: b[k] for k in BINDING_FIELDS}


class AuthoritativeBindingSource:
    """Builds the binding ONLY from the durable Proposal Registry (validated read path) and a read-only
    SQLite readback of the R04 AuthorityStore. No caller-supplied identity fields."""

    def __init__(self, registry_db: Path | str, authority_db: Path | str, task_id: str):
        self.registry_db = Path(registry_db)
        self.authority_db = Path(authority_db)
        self.task_id = task_id

    def _authority(self) -> dict:
        p = self.authority_db
        if not p.is_file():
            raise VerificationError('AUTHORITY_DB_MISSING')
        try:
            c = sqlite3.connect(f'file:{p.as_posix()}?mode=ro', uri=True, timeout=5.0)
            try:
                row = c.execute('SELECT record FROM meta WHERE id = 1').fetchone()
            finally:
                c.close()
            raw = row[0].decode('utf-8') if isinstance(row[0], (bytes, bytearray)) else str(row[0])
            rec = json.loads(raw)
        except Exception:
            raise VerificationError('AUTHORITY_READBACK_FAILED') from None
        if not isinstance(rec, dict):
            raise VerificationError('AUTHORITY_READBACK_INVALID')
        return rec

    def build(self, now_utc: str) -> dict:
        from proposal_registry import ProposalRegistry
        try:
            prop = ProposalRegistry(self.registry_db).get_by_task_id(self.task_id)
        except Exception as exc:
            raise VerificationError(f'REGISTRY_READBACK_FAILED:{type(exc).__name__}') from None
        if prop is None:
            raise VerificationError('PROPOSAL_NOT_FOUND')
        if prop.get('status') != 'UNAPPROVED_PROPOSAL':
            raise VerificationError('PROPOSAL_STATUS_INVALID')
        if _parse(prop['expires_at']) <= _parse(now_utc):
            raise VerificationError('PROPOSAL_EXPIRED')
        auth = self._authority()
        if auth.get('status') != 'READY_NO_DISPATCH' or auth.get('permit') is not None \
                or auth.get('active_reservation') is not None:
            raise VerificationError('CONTROLLER_SESSION_STATE_INVALID')
        return validate_binding({
            'proposal_repository_id': prop['repository_id'], 'issue_id': prop['issue_id'],
            'issue_number': prop['issue_number'], 'task_id': prop['task_id'],
            'payload_sha256': prop['payload_sha256'], 'canonical_digest': prop['canonical_digest'],
            'proposal_expires_at': prop['expires_at'], 'session_id': auth.get('session_id'),
            'plan_sha256': auth.get('plan_sha256'), 'candidate_sha256': auth.get('candidate_sha256'),
            'authority_db_uuid': auth.get('db_uuid'),
        })


def foreground_precheck(expected_owner_account: str) -> dict:
    """Reuses R04 verify_windows_foreground_owner_console (read-only identity check, issues no permit)."""
    from owner_permit_issuer import verify_windows_foreground_owner_console
    return verify_windows_foreground_owner_console(expected_owner_account=expected_owner_account)


class GlobalAttemptRegistry:
    """Host-local durable global single-use TASK_ID reservation store (FINDING 01).

    Prevents the same TASK_ID from consuming another attempt across different run directories,
    concurrent processes, or process restarts. Does NOT claim multi-machine protection.
    Provides no reset or delete API; crash after reservation fails closed until controlled
    reconcile_uncertain() marks the task UNCERTAIN permanently.
    """

    def __init__(self, db_path: Path | str, *, mode: str = MODE_PRODUCTION,
                 clock: Any = None, _fault: str | None = None):
        if mode not in (MODE_PRODUCTION, MODE_SYNTHETIC):
            raise VerificationError('MODE_INVALID')
        self.mode = mode
        self.path = Path(db_path).resolve()
        if mode == MODE_PRODUCTION:
            if clock is not None or _fault is not None:
                raise VerificationError('PRODUCTION_INJECTION_FORBIDDEN')
            self.clock = SystemUtcClock()
        else:
            if clock is None:
                raise VerificationError('SYNTHETIC_CLOCK_REQUIRED')
            self.clock = clock
        self._fault = _fault
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        c.execute('PRAGMA synchronous=FULL')
        return c

    @staticmethod
    def _norm(sql: str | None) -> str:
        return re.sub(r'\s+', ' ', sql or '').strip()

    def _verify_schema(self, c: sqlite3.Connection) -> None:
        names = {r[0]: r[1] for r in c.execute("SELECT name, sql FROM sqlite_master WHERE type='table' "
                                                "AND name NOT LIKE 'sqlite_%'")}
        if set(names) != set(GLOBAL_DDL):
            raise VerificationDatabaseError('GLOBAL_SCHEMA_TABLE_SET_MISMATCH')
        for name, ddl in GLOBAL_DDL.items():
            if self._norm(names[name]) != self._norm(ddl):
                raise VerificationDatabaseError(f'GLOBAL_SCHEMA_DDL_MISMATCH:{name}')
        extra = c.execute("SELECT name FROM sqlite_master WHERE type IN ('trigger','view')").fetchall()
        if extra:
            raise VerificationDatabaseError('GLOBAL_SCHEMA_EXTRA_OBJECTS')
        m = c.execute('SELECT id, schema_version, domain, store_mode FROM global_meta').fetchall()
        if m != [(1, GLOBAL_SCHEMA_VERSION, GLOBAL_DOMAIN, self.mode)]:
            raise VerificationDatabaseError('GLOBAL_META_MISMATCH')

    def _init_db(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            c = self._connect()
            try:
                c.execute('BEGIN IMMEDIATE')
                n = c.execute("SELECT count(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()[0]
                if n == 0:
                    for ddl in GLOBAL_DDL.values():
                        c.execute(ddl)
                    c.execute('INSERT INTO global_meta VALUES (1, ?, ?, ?)',
                              (GLOBAL_SCHEMA_VERSION, GLOBAL_DOMAIN, self.mode))
                self._verify_schema(c)
                c.execute('COMMIT')
            except BaseException:
                if c.in_transaction:
                    c.execute('ROLLBACK')
                raise
            finally:
                c.close()
        except VerificationDatabaseError:
            raise
        except sqlite3.Error as exc:
            raise VerificationDatabaseError(f'GLOBAL_DB_INIT_FAILED:{type(exc).__name__}') from None

    def _tx(self):
        reg = self

        class _Tx:
            def __enter__(s):
                s.c = None
                try:
                    s.c = reg._connect()
                    s.c.execute('BEGIN IMMEDIATE')
                    reg._verify_schema(s.c)
                except sqlite3.Error as exc:
                    if s.c is not None:
                        try:
                            if s.c.in_transaction:
                                s.c.execute('ROLLBACK')
                        finally:
                            s.c.close()
                    raise VerificationDatabaseError(f'GLOBAL_DB_TX_FAILED:{type(exc).__name__}') from None
                except BaseException:
                    if s.c is not None:
                        try:
                            if s.c.in_transaction:
                                s.c.execute('ROLLBACK')
                        finally:
                            s.c.close()
                    raise
                return s.c

            def __exit__(s, et, ev, tb):
                try:
                    if et is None:
                        s.c.execute('COMMIT')
                    elif s.c.in_transaction:
                        s.c.execute('ROLLBACK')
                finally:
                    s.c.close()
                return False
        return _Tx()

    @staticmethod
    def _journal(c, task_id: str, event: str, at: str, detail: str | None = None) -> None:
        c.execute('INSERT INTO global_journal (task_id, event, at, detail) VALUES (?,?,?,?)',
                  (task_id, event, at, detail))

    def reserve_task(self, task_id: str, run_dir: Path | str, verify_db_path: Path | str) -> dict[str, Any]:
        if not isinstance(task_id, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{6,96}', task_id):
            raise VerificationError('BINDING_TASK_INVALID')
        if task_id == ORCH07_TASK_ID:
            raise VerificationError('BINDING_HISTORICAL_IDENTITY_FORBIDDEN')
        now = self.clock.now_utc()
        rdir = str(Path(run_dir).resolve())
        vdb = str(Path(verify_db_path).resolve())
        try:
            with self._tx() as c:
                c.execute(
                    'INSERT INTO global_attempts (task_id, run_dir, verify_db_path, challenge_id, state, '
                    'reserved_at, updated_at, reason) VALUES (?,?,?,NULL,?,?,?,NULL)',
                    (task_id, rdir, vdb, 'RESERVED', now, now),
                )
                self._journal(c, task_id, 'GLOBAL_RESERVED', now, rdir)
        except sqlite3.IntegrityError:
            raise VerificationError('GLOBAL_ATTEMPT_ALREADY_RESERVED_OR_CONSUMED') from None
        if self._fault == 'CRASH_AFTER_GLOBAL_RESERVE':
            raise RuntimeError('INJECTED_CRASH_AFTER_GLOBAL_RESERVE')
        return {'task_id': task_id, 'run_dir': rdir, 'verify_db_path': vdb, 'state': 'RESERVED', 'reserved_at': now}

    def bind_challenge(self, task_id: str, challenge_id: str) -> None:
        now = self.clock.now_utc()
        with self._tx() as c:
            cur = c.execute(
                "UPDATE global_attempts SET challenge_id=?, state='ISSUED', updated_at=? "
                "WHERE task_id=? AND state='RESERVED'",
                (challenge_id, now, task_id),
            )
            if cur.rowcount != 1:
                raise VerificationDatabaseError('GLOBAL_BIND_ROWCOUNT_MISMATCH')
            self._journal(c, task_id, 'GLOBAL_CHALLENGE_ISSUED', now, challenge_id)

    def finalize_state(self, task_id: str, state: str, reason: str | None = None) -> None:
        if state not in ('CONSUMED', 'REJECTED', 'EXPIRED', 'UNCERTAIN'):
            raise VerificationError('GLOBAL_STATE_INVALID')
        now = self.clock.now_utc()
        with self._tx() as c:
            cur = c.execute(
                "UPDATE global_attempts SET state=?, reason=?, updated_at=? "
                "WHERE task_id=? AND state IN ('RESERVED','ISSUED')",
                (state, reason, now, task_id),
            )
            if cur.rowcount != 1:
                raise VerificationDatabaseError('GLOBAL_FINALIZE_ROWCOUNT_MISMATCH')
            self._journal(c, task_id, f'GLOBAL_{state}', now, reason)

    def reconcile_uncertain(self, task_id: str, reason: str = 'CRASH_AFTER_GLOBAL_RESERVATION') -> str:
        now = self.clock.now_utc()
        with self._tx() as c:
            cur = c.execute(
                "UPDATE global_attempts SET state='UNCERTAIN', reason=?, updated_at=? "
                "WHERE task_id=? AND state IN ('RESERVED','ISSUED')",
                (reason, now, task_id),
            )
            if cur.rowcount != 1:
                raise VerificationError('GLOBAL_RECONCILE_NOT_APPLICABLE')
            self._journal(c, task_id, 'GLOBAL_RECOVERED_UNCERTAIN', now, reason)
        return 'UNCERTAIN'

    def readback(self, task_id: str) -> dict[str, Any] | None:
        c = sqlite3.connect(f'file:{self.path.as_posix()}?mode=ro', uri=True, timeout=10.0)
        try:
            self._verify_schema(c)
            r = c.execute(
                'SELECT task_id, run_dir, verify_db_path, challenge_id, state, reserved_at, updated_at, reason '
                'FROM global_attempts WHERE task_id=?', (task_id,),
            ).fetchone()
        finally:
            c.close()
        if r is None:
            return None
        return dict(zip(('task_id', 'run_dir', 'verify_db_path', 'challenge_id', 'state',
                         'reserved_at', 'updated_at', 'reason'), r))


class VerificationStore:
    """Dedicated isolated verification store. NEVER the operational IndependentAnchor / AuthorityStore."""

    def __init__(self, db_path: Path | str, *, mode: str = MODE_PRODUCTION, expected_owner_account: str | None = None,
                 clock: Any = None, foreground_checker: Callable[[], dict] | None = None,
                 global_registry: GlobalAttemptRegistry | None = None,
                 _fault: str | None = None):
        if mode not in (MODE_PRODUCTION, MODE_SYNTHETIC):
            raise VerificationError('MODE_INVALID')
        self.mode = mode
        self.path = Path(db_path)
        if global_registry is not None:
            if not isinstance(global_registry, GlobalAttemptRegistry) or global_registry.mode != mode:
                raise VerificationError('GLOBAL_REGISTRY_MODE_MISMATCH')
        self.global_registry = global_registry
        if mode == MODE_PRODUCTION:
            if clock is not None or foreground_checker is not None or _fault is not None:
                raise VerificationError('PRODUCTION_INJECTION_FORBIDDEN')
            if not isinstance(expected_owner_account, str) or not expected_owner_account.strip():
                raise VerificationError('PINNED_OWNER_ACCOUNT_REQUIRED')
            self.clock = SystemUtcClock()
            acct = expected_owner_account
            self._foreground = lambda: foreground_precheck(acct)
            self.source = SRC_REAL
        else:
            if foreground_checker is None or clock is None:
                raise VerificationError('SYNTHETIC_CLOCK_AND_CHECKER_REQUIRED')
            self.clock = clock
            self._foreground = foreground_checker
            self.source = SRC_SYNTH
        self._fault = _fault
        self._init_db()

    # ---- store plumbing -------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        c = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        c.execute('PRAGMA synchronous=FULL')
        return c

    @staticmethod
    def _norm(sql: str | None) -> str:
        return re.sub(r'\s+', ' ', sql or '').strip()

    def _verify_schema(self, c: sqlite3.Connection) -> None:
        names = {r[0]: r[1] for r in c.execute("SELECT name, sql FROM sqlite_master WHERE type='table' "
                                                "AND name NOT LIKE 'sqlite_%'")}
        if set(names) != set(DDL):
            raise VerificationDatabaseError('SCHEMA_TABLE_SET_MISMATCH')
        for name, ddl in DDL.items():
            if self._norm(names[name]) != self._norm(ddl):
                raise VerificationDatabaseError(f'SCHEMA_DDL_MISMATCH:{name}')
        extra = c.execute("SELECT name FROM sqlite_master WHERE type IN ('trigger','view')").fetchall()
        if extra:
            raise VerificationDatabaseError('SCHEMA_EXTRA_OBJECTS')
        m = c.execute('SELECT id, schema_version, consent_type, domain, store_mode FROM verify_meta').fetchall()
        if m != [(1, SCHEMA_VERSION, CONSENT_TYPE, DOMAIN, self.mode)]:
            raise VerificationDatabaseError('META_MISMATCH')

    def _init_db(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            c = self._connect()
            try:
                c.execute('BEGIN IMMEDIATE')
                n = c.execute("SELECT count(*) FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'").fetchone()[0]
                if n == 0:
                    for ddl in DDL.values():
                        c.execute(ddl)
                    c.execute('INSERT INTO verify_meta VALUES (1, ?, ?, ?, ?)',
                              (SCHEMA_VERSION, CONSENT_TYPE, DOMAIN, self.mode))
                self._verify_schema(c)
                c.execute('COMMIT')
            except BaseException:
                if c.in_transaction:
                    c.execute('ROLLBACK')
                raise
            finally:
                c.close()
        except VerificationDatabaseError:
            raise
        except sqlite3.Error as exc:
            raise VerificationDatabaseError(f'DB_INIT_FAILED:{type(exc).__name__}') from None

    def _tx(self):
        store = self

        class _Tx:
            def __enter__(s):
                try:
                    s.c = store._connect()
                    s.c.execute('BEGIN IMMEDIATE')
                    store._verify_schema(s.c)
                except sqlite3.Error as exc:
                    raise VerificationDatabaseError(f'DB_TX_FAILED:{type(exc).__name__}') from None
                return s.c

            def __exit__(s, et, ev, tb):
                try:
                    if et is None:
                        s.c.execute('COMMIT')
                    elif s.c.in_transaction:
                        s.c.execute('ROLLBACK')
                finally:
                    s.c.close()
                return False
        return _Tx()

    @staticmethod
    def _journal(c, cid, event, at, detail=None):
        c.execute('INSERT INTO journal (challenge_id, event, at, detail) VALUES (?,?,?,?)', (cid, event, at, detail))

    # ---- challenge -------------------------------------------------------
    def issue_challenge(self, binding_source: Any, ttl_seconds: int = 120) -> dict:
        """Durably records ONE challenge for the task. When global_registry is attached, reserves
        task_id atomically across all run directories BEFORE issuing the local challenge."""
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= MAX_CHALLENGE_TTL:
            raise VerificationError('CHALLENGE_TTL_INVALID')
        now = self.clock.now_utc()
        binding = binding_source.build(now)
        bsha = binding_digest(binding)
        cid = secrets.token_hex(16)
        phrase = f"I CONFIRM VERIFICATION ONLY {binding['task_id']} CHALLENGE {cid[:12].upper()} NO EXECUTION"
        exp = _fmt(_parse(now) + dt.timedelta(seconds=ttl_seconds))
        if self.global_registry is not None:
            self.global_registry.reserve_task(binding['task_id'], self.path.parent, self.path)
        try:
            with self._tx() as c:
                c.execute('INSERT INTO challenges (challenge_id, task_id, binding_sha256, binding_json, phrase_sha256,'
                          ' issued_at, challenge_expires_at, state, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
                          (cid, binding['task_id'], bsha, _canon(binding).decode(), sha256_hex(phrase.encode()),
                           now, exp, 'ISSUED', now))
                self._journal(c, cid, 'CHALLENGE_ISSUED', now)
        except sqlite3.IntegrityError:
            raise VerificationError('ATTEMPT_ALREADY_CONSUMED_FOR_TASK') from None
        if self.global_registry is not None:
            self.global_registry.bind_challenge(binding['task_id'], cid)
        return {'challenge_id': cid, 'phrase': phrase, 'issued_at': now, 'challenge_expires_at': exp,
                'binding': binding, 'binding_sha256': bsha, 'consent_type': CONSENT_TYPE, 'scope': dict(SCOPE)}

    # ---- consume ---------------------------------------------------------
    def _finalize_fail(self, cid: str, state: str, reason: str, event: str) -> None:
        now = self.clock.now_utc()
        task_id = None
        with self._tx() as c:
            row = c.execute('SELECT task_id FROM challenges WHERE challenge_id=?', (cid,)).fetchone()
            task_id = row[0] if row else None
            cur = c.execute("UPDATE challenges SET state=?, reason=?, updated_at=? WHERE challenge_id=? "
                            "AND state IN ('ISSUED','CONSUMING')", (state, reason, now, cid))
            if cur.rowcount != 1:
                raise VerificationDatabaseError('FINALIZE_FAIL_ROWCOUNT_MISMATCH')
            self._journal(c, cid, event, now, reason)
        if self.global_registry is not None and task_id is not None:
            self.global_registry.finalize_state(task_id, state, reason)

    def consume(self, challenge_id: str, response_text: str, binding_source: Any,
                input_diagnostics: dict | None = None) -> dict:
        now = self.clock.now_utc()
        reason = None
        newstate = None
        task_id = None
        with self._tx() as c:
            row = c.execute('SELECT state, binding_sha256, phrase_sha256, issued_at, challenge_expires_at, task_id '
                            'FROM challenges WHERE challenge_id=?', (challenge_id,)).fetchone()
            if row is None:
                raise VerificationError('CHALLENGE_NOT_FOUND')
            state, bsha, psha, issued, cexp, task_id = row
            if state != 'ISSUED':
                raise VerificationError(f'CONSENT_REPLAY_OR_NOT_ISSUED:{state}')
            if _parse(now) < _parse(issued):
                reason, newstate = 'CLOCK_ROLLBACK', 'REJECTED'
            elif _parse(now) > _parse(cexp):
                reason, newstate = 'CHALLENGE_EXPIRED', 'EXPIRED'
            else:
                try:
                    fresh = binding_source.build(now)
                    if not hmac.compare_digest(binding_digest(fresh), bsha):
                        reason, newstate = 'BINDING_MISMATCH', 'REJECTED'
                except Exception as exc:
                    reason, newstate = f'BINDING_SOURCE_FAILED:{type(exc).__name__}', 'REJECTED'
                if reason is None:
                    if not isinstance(response_text, str) or not hmac.compare_digest(
                            sha256_hex(response_text.encode('utf-8', 'replace')), psha):
                        reason, newstate = 'CONSENT_RESPONSE_MISMATCH', 'REJECTED'
            if reason is not None:
                c.execute('UPDATE challenges SET state=?, reason=?, updated_at=? WHERE challenge_id=?',
                          (newstate, reason, now, challenge_id))
                journal_detail = reason
                if reason == 'CONSENT_RESPONSE_MISMATCH' and input_diagnostics is not None:
                    allowed = {
                        'expected_len', 'received_len',
                        'has_leading_or_trailing_whitespace', 'is_ascii',
                        'trimmed_match_would_succeed',
                    }
                    safe_diagnostics = {
                        key: input_diagnostics[key]
                        for key in allowed
                        if key in input_diagnostics and isinstance(input_diagnostics[key], (int, bool))
                    }
                    journal_detail = json.dumps(
                        {'error': reason, 'input_diagnostics': safe_diagnostics},
                        sort_keys=True, separators=(',', ':'),
                    )
                self._journal(c, challenge_id, f'CONSUME_{newstate}', now, journal_detail)
            else:
                consent_id = 'CNS-' + secrets.token_hex(12)
                cur = c.execute("UPDATE challenges SET state='CONSUMING', consent_id=?, updated_at=? "
                                "WHERE challenge_id=? AND state='ISSUED'", (consent_id, now, challenge_id))
                if cur.rowcount != 1:
                    raise VerificationDatabaseError('RESERVE_ROWCOUNT_MISMATCH')
                self._journal(c, challenge_id, 'CONSUME_RESERVED', now, consent_id)
        if reason is not None:
            if self.global_registry is not None and task_id is not None:
                self.global_registry.finalize_state(task_id, newstate, reason)
            raise VerificationError(reason)
        # ---- durable reservation committed; any crash from here is UNCERTAIN, never retried ----
        if self._fault == 'CRASH_AFTER_RESERVE':
            raise RuntimeError('INJECTED_CRASH_AFTER_RESERVE')
        try:
            console = self._foreground()
            if not (isinstance(console, dict) and console.get('foreground_verified') is True
                    and console.get('interactive') is True and console.get('same_account') is True
                    and isinstance(console.get('owner_account_id'), str) and console['owner_account_id'].strip()
                    and type(console.get('session_id')) is int):
                raise VerificationError('FOREGROUND_EVIDENCE_INVALID')
        except Exception as exc:
            self._finalize_fail(challenge_id, 'REJECTED', f'FOREGROUND_FAILED:{str(exc)[:60]}', 'CONSUME_REJECTED')
            raise VerificationError(f'FOREGROUND_FAILED:{str(exc)[:60]}') from None
        verified_at = self.clock.now_utc()
        try:
            fresh = binding_source.build(verified_at)
            with self._tx() as c:
                row = c.execute('SELECT state, binding_sha256, binding_json, consent_id, challenge_expires_at '
                                'FROM challenges WHERE challenge_id=?', (challenge_id,)).fetchone()
            if row is None or row[0] != 'CONSUMING':
                raise VerificationError('STATE_NOT_CONSUMING')
            if _parse(verified_at) > _parse(row[4]):
                raise VerificationError('CHALLENGE_EXPIRED_DURING_CONSENT')
            if not hmac.compare_digest(binding_digest(fresh), row[1]):
                raise VerificationError('BINDING_MISMATCH_AT_FINALIZE')
        except Exception as exc:
            self._finalize_fail(challenge_id, 'REJECTED', f'FINALIZE_REJECTED:{str(exc)[:60]}', 'CONSUME_REJECTED')
            raise VerificationError(f'FINALIZE_REJECTED:{str(exc)[:60]}') from None
        binding = json.loads(row[2])
        r_exp = min(_parse(verified_at) + dt.timedelta(seconds=RECEIPT_TTL), _parse(binding['proposal_expires_at']))
        if r_exp <= _parse(verified_at):
            self._finalize_fail(challenge_id, 'REJECTED', 'PROPOSAL_EXPIRED_AT_FINALIZE', 'CONSUME_REJECTED')
            raise VerificationError('PROPOSAL_EXPIRED_AT_FINALIZE')
        body = {
            'receipt_schema_version': SCHEMA_VERSION, 'consent_type': CONSENT_TYPE, 'domain': DOMAIN,
            'consent_id': row[3], 'challenge_id': challenge_id, 'binding': binding,
            'binding_sha256': row[1], 'verification_source': self.source,
            'owner_account_sha256': sha256_hex(DOMAIN.encode() + b'|ACCOUNT|' + console['owner_account_id'].casefold().encode()),
            'console_session_id': console['session_id'], 'verified_at': verified_at,
            'receipt_expires_at': _fmt(r_exp), 'scope': dict(SCOPE),
            'cryptographic_host_attestation': False, 'accepted_by_r04_as_authority': False,
        }
        rsha = receipt_digest(body)
        rjson = _canon({**body, 'receipt_sha256': rsha}).decode()
        with self._tx() as c:
            cur = c.execute("UPDATE challenges SET state='CONSUMED', receipt_json=?, receipt_sha256=?, updated_at=? "
                            "WHERE challenge_id=? AND state='CONSUMING' AND consent_id=?",
                            (rjson, rsha, verified_at, challenge_id, row[3]))
            if cur.rowcount != 1:
                raise VerificationDatabaseError('CONSUMED_ROWCOUNT_MISMATCH')
            self._journal(c, challenge_id, 'CONSUMED', verified_at, row[3])
        if self.global_registry is not None:
            self.global_registry.finalize_state(binding['task_id'], 'CONSUMED', row[3])
        return json.loads(rjson)

    def reconcile_uncertain(self, challenge_id: str) -> str:
        """Controlled recovery boundary: CONSUMING (crash after durable reservation) -> UNCERTAIN. Never retries,
        never produces a receipt."""
        now = self.clock.now_utc()
        task_id = None
        with self._tx() as c:
            row = c.execute('SELECT task_id FROM challenges WHERE challenge_id=?', (challenge_id,)).fetchone()
            task_id = row[0] if row else None
            cur = c.execute("UPDATE challenges SET state='UNCERTAIN', reason='CRASH_AFTER_RESERVATION', updated_at=? "
                            "WHERE challenge_id=? AND state='CONSUMING'", (now, challenge_id))
            if cur.rowcount != 1:
                raise VerificationError('RECONCILE_NOT_APPLICABLE')
            self._journal(c, challenge_id, 'RECOVERED_UNCERTAIN', now)
        if self.global_registry is not None and task_id is not None:
            self.global_registry.reconcile_uncertain(task_id, 'CRASH_AFTER_RESERVATION')
        return 'UNCERTAIN'

    def readback(self, challenge_id: str) -> dict | None:
        c = sqlite3.connect(f'file:{self.path.as_posix()}?mode=ro', uri=True, timeout=10.0)
        try:
            self._verify_schema(c)
            r = c.execute('SELECT state, consent_id, receipt_json, receipt_sha256, reason, binding_sha256 '
                          'FROM challenges WHERE challenge_id=?', (challenge_id,)).fetchone()
        finally:
            c.close()
        if r is None:
            return None
        return dict(zip(('state', 'consent_id', 'receipt_json', 'receipt_sha256', 'reason', 'binding_sha256'), r))

    def journal_events(self) -> list[tuple]:
        c = sqlite3.connect(f'file:{self.path.as_posix()}?mode=ro', uri=True, timeout=10.0)
        try:
            return c.execute('SELECT seq, challenge_id, event, at, detail FROM journal ORDER BY seq').fetchall()
        finally:
            c.close()


def independent_readback(db_path: Path | str, challenge_id: str, binding_source: Any, *, mode: str = MODE_PRODUCTION,
                         clock: Any = None, require_real_foreground: bool = True) -> dict:
    """Read-only verification of a stored receipt against freshly re-read authoritative artifacts."""
    clock = clock or SystemUtcClock()
    st = VerificationStore.__new__(VerificationStore)
    st.path, st.mode = Path(db_path), mode
    row = st.readback(challenge_id)
    if row is None or row['state'] != 'CONSUMED' or not row['receipt_json']:
        raise VerificationError('RECEIPT_NOT_CONSUMED')
    rec = json.loads(row['receipt_json'])
    claimed = rec.pop('receipt_sha256', None)
    if claimed != row['receipt_sha256'] or receipt_digest(rec) != claimed:
        raise VerificationError('RECEIPT_DIGEST_MISMATCH')
    if rec['consent_type'] != CONSENT_TYPE or rec['domain'] != DOMAIN or rec['scope'] != SCOPE:
        raise VerificationError('RECEIPT_SCOPE_INVALID')
    if require_real_foreground and rec['verification_source'] != SRC_REAL:
        raise VerificationError('RECEIPT_NOT_REAL_FOREGROUND')
    now = clock.now_utc()
    if _parse(now) > _parse(rec['receipt_expires_at']):
        raise VerificationError('RECEIPT_EXPIRED')
    fresh = binding_source.build(now)
    if binding_digest(fresh) != rec['binding_sha256'] or fresh != validate_binding(rec['binding']):
        raise VerificationError('RECEIPT_BINDING_MISMATCH')
    return {'readback_ok': True, 'state': row['state'], 'consent_id': rec['consent_id'],
            'receipt_sha256': claimed, 'binding_sha256': rec['binding_sha256'], 'scope': rec['scope'],
            'verification_source': rec['verification_source']}
