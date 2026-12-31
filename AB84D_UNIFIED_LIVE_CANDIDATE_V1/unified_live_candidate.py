"""AB84D Unified Fail-Closed LIVE Candidate (READY-only, NOT a LIVE deployment).

Consolidates F01-F08 on top of the reviewed D3.6c3b baseline without weakening
legacy safeguards or modifying Agent Bridge 1.0 wire schemas:
- F01: Immutable non-secret SessionManifest, strict existing-DB open (no silent
  new DB), Controller/Watcher role separation, READY_NO_DISPATCH startup, real
  adapters disabled pending independent verification.
- F02/F08: Durable monotonic session & step states, pre-effect reservations,
  separate unresolved HTTP/dispatch & SLOT_CLEARING, HALT_RECONCILE_REQUIRED on
  incomplete/uncertain restart, RESULT_CONFIRMED before deletion, RELEASED only
  after empty-slot + archive hash recheck.
- F03: LIVE_BOUNDED consent separated from rehearsal/read-only review, Windows
  foreground interactive console verification, fresh expiring challenge,
  independent anchor against cross-DB replay & clock rollback. No real permit
  issuance in this candidate.
- F04/F05: Reuse original byte-0 length-1 msvcrt locks without replacing lock
  files; LiveRoleLease bound to held handle/PID/role/session/DB; no nested
  re-acquisition under Controller lease; one-sided Dual Lease -> Role Lease
  handoff; explicit SQLite connection closure & transaction durability.
- F06/F07: Single UnifiedMeteredTransport for all HTTP (including legacy
  reconcile/release), measured per-step GET budget & readback reserve,
  pinned repo identity, strict endpoint allowlist, pagination fail-closed,
  redaction of sensitive tokens in logs/errors.
"""
import copy
import datetime as dt
import hashlib
import http.client
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import uuid
from contextlib import contextmanager, ExitStack
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request

from plan_protocol import (
    REPO, Invalid, need, fields, match, timestamp, canonical, digest, load,
)
from live_plan_proposal import validate_proposal, SOURCE_HASHES, LIMITS
from live_boundary_contract import AttemptJournal, ScriptedWire, route, CAPS
from live_read_preflight import BASE, LOGIN, MAX_BYTES, strict_json
from github_publisher import Publisher
from owner_review import check_inventory
from https_rehearsal import utc_text
from live_publisher_candidate import wire_task
from metered_legacy_slot import slot, rec, release, dumps, ResultPublisher, Redactor
from cutover_lock_gate import LOCKS
import AB21_WATCH_ONCE_V3 as verifier
import AB74_LIFECYCLE_PROBE_V3_2 as life

# ---------------------------------------------------------------------------
# Constants, Ceilings (Provisional — NOT permission or measured LIVE quota)
# ---------------------------------------------------------------------------
LIVE_BOUNDED_MODE = 'LIVE_BOUNDED'
CANDIDATE_MANIFEST_MODE = 'UNIFIED_LIVE_CANDIDATE_READY'
REPO_ID = 1476547815

# Measured mock GET path per step (see UNIFIED_LIVE_ARCHITECTURE_AND_ERROR_REGISTRY.md):
#   begin_step:  repo(1) + inventory(1) + [POST create] + issue(1) + comments(1) = 4 GET
#   finish_step: inventory(1) + comments(1) + [POST result]
#                + reconcile(release=False): inventory(1) + comments(1) = 2 GET
#                + release.release(): receipt(inventory+comments=2) + reconcile(release=True)(inventory+comments=2) = 4 GET
#   Total per step = 12 GET; two steps (A+B) = 24 GET <= 32 GET ceiling.
STEP_WORST_CASE_GET = 12
CREATE_READBACK_GET = 2
RESULT_READBACK_GET = 6

PROPOSED_CEILINGS = {
    'max_echo': 2,
    'max_dispatch': 2,
    'max_get': CAPS['GET'],              # 32
    'max_issue_post': CAPS['ISSUE_POST'],  # 2
    'max_comment_post': CAPS['COMMENT_POST'],  # 2
    'max_uncertain_retry': 0,
    'max_duration_seconds': 7200,        # 2h
}

SESSION_STATES = (
    'READY_NO_DISPATCH',
    'ACTIVE',
    'COMPLETE',
    'HALT_RECONCILE_REQUIRED',
    'REVOKED',
    'ABANDONED',
)
TERMINAL_SESSION_STATES = ('COMPLETE', 'HALT_RECONCILE_REQUIRED', 'REVOKED', 'ABANDONED')

STEP_PHASES = (
    'NEW',
    'ISSUE_RESERVED',
    'ISSUE_UNCERTAIN',
    'ISSUE_CONFIRMED',
    'DISPATCH_ARMED',
    'DISPATCH_RESERVED',
    'DISPATCH_UNCERTAIN',
    'DISPATCH_CONFIRMED',
    'STOP_VERIFIED',
    'RESULT_POST_RESERVED',
    'RESULT_POST_UNCERTAIN',
    'RESULT_CONFIRMED',
    'SLOT_CLEARING',
    'RELEASED',
)
INCOMPLETE_STEP_PHASES = frozenset({
    'ISSUE_RESERVED',
    'ISSUE_UNCERTAIN',
    'DISPATCH_RESERVED',
    'DISPATCH_UNCERTAIN',
    'RESULT_POST_RESERVED',
    'RESULT_POST_UNCERTAIN',
    'SLOT_CLEARING',
})

ACTIVE_SLOT_FILES = (*rec.FILES, *release.LIFE_FILES)

SECRET_PATTERNS = (
    re.compile(r'github_pat_[A-Za-z0-9_]{10,}'),
    re.compile(r'ghp_[A-Za-z0-9]{10,}'),
    re.compile(r'Bearer\s+[A-Za-z0-9._\-]{10,}', re.IGNORECASE),
    re.compile(r'ANTIGRAVITY_CSRF_TOKEN\s*=\s*\S+', re.IGNORECASE),
)


def redact_text(text, secrets_list=()):
    """Redact tokens/secrets from diagnostic or log strings."""
    out = str(text)
    for s in secrets_list:
        if isinstance(s, str) and len(s) >= 6:
            out = out.replace(s, '[REDACTED]')
    for pat in SECRET_PATTERNS:
        out = pat.sub('[REDACTED]', out)
    return out


def _assert_no_secrets(obj):
    raw = canonical(obj).decode('ascii')
    for pat in SECRET_PATTERNS:
        need(pat.search(raw) is None, 'MANIFEST_CONTAINS_SECRET')


def _canonical_abs_path(p, *, must_exist=True, is_dir=False):
    path = Path(p)
    need(path.is_absolute(), 'PATH_NOT_ABSOLUTE')
    need(not path.is_symlink(), 'PATH_SYMLINK_FORBIDDEN')
    resolved = path.resolve()
    need(str(resolved) == str(path.absolute()), 'PATH_ALIAS_FORBIDDEN')
    if must_exist:
        if is_dir:
            need(resolved.is_dir(), 'WORKSPACE_MISSING')
        else:
            need(resolved.is_file(), 'FILE_MISSING')
    return resolved


# ---------------------------------------------------------------------------
# F01: Immutable Non-Secret Session Manifest
# ---------------------------------------------------------------------------
def build_session_manifest(
    *,
    session_id,
    workspace_path,
    authority_db_path,
    authority_db_uuid,
    plan,
    candidate_sha256,
    controller_role_id,
    watcher_role_id,
    real_adapter_enabled=False,
):
    """Build an immutable non-secret session manifest binding both roles."""
    need(real_adapter_enabled is False, 'REAL_ADAPTER_DISABLED')
    ws = _canonical_abs_path(workspace_path, must_exist=True, is_dir=True)
    dbp = _canonical_abs_path(authority_db_path, must_exist=False, is_dir=False)
    need(match(candidate_sha256, r'[a-f0-9]{64}'), 'CANDIDATE_HASH')
    for name, val in (
        ('session_id', session_id),
        ('authority_db_uuid', authority_db_uuid),
        ('controller_role_id', controller_role_id),
        ('watcher_role_id', watcher_role_id),
    ):
        need(isinstance(val, str) and str(uuid.UUID(val)) == val, 'INVALID_UUID_' + name.upper())
    need(controller_role_id != watcher_role_id, 'ROLE_IDS_MUST_DIFFER')
    manifest = {
        'version': 1,
        'mode': CANDIDATE_MANIFEST_MODE,
        'session_id': session_id,
        'workspace_path': str(ws),
        'authority_db_path': str(dbp),
        'authority_db_uuid': authority_db_uuid,
        'plan_sha256': digest(plan),
        'candidate_sha256': candidate_sha256,
        'repository': REPO,
        'repository_id': REPO_ID,
        'controller_role_id': controller_role_id,
        'watcher_role_id': watcher_role_id,
        'real_adapter_enabled': False,
    }
    _assert_no_secrets(manifest)
    return manifest


def validate_session_manifest(manifest, *, plan=None, candidate_sha256=None):
    fields(
        manifest,
        'version mode session_id workspace_path authority_db_path authority_db_uuid '
        'plan_sha256 candidate_sha256 repository repository_id '
        'controller_role_id watcher_role_id real_adapter_enabled',
    )
    need(manifest['version'] == 1 and manifest['mode'] == CANDIDATE_MANIFEST_MODE, 'MANIFEST_MODE')
    need(manifest['real_adapter_enabled'] is False, 'REAL_ADAPTER_DISABLED')
    need(manifest['repository'] == REPO and manifest['repository_id'] == REPO_ID, 'MANIFEST_REPO')
    _assert_no_secrets(manifest)
    ws = _canonical_abs_path(manifest['workspace_path'], must_exist=True, is_dir=True)
    dbp = _canonical_abs_path(manifest['authority_db_path'], must_exist=True, is_dir=False)
    for k in ('session_id', 'authority_db_uuid', 'controller_role_id', 'watcher_role_id'):
        need(isinstance(manifest[k], str) and str(uuid.UUID(manifest[k])) == manifest[k], 'MANIFEST_UUID')
    need(manifest['controller_role_id'] != manifest['watcher_role_id'], 'ROLE_IDS_MUST_DIFFER')
    need(match(manifest['plan_sha256'], r'[a-f0-9]{64}'), 'MANIFEST_PLAN_HASH')
    need(match(manifest['candidate_sha256'], r'[a-f0-9]{64}'), 'MANIFEST_CANDIDATE_HASH')
    if plan is not None:
        need(manifest['plan_sha256'] == digest(plan), 'MANIFEST_PLAN_MISMATCH')
    if candidate_sha256 is not None:
        need(manifest['candidate_sha256'] == candidate_sha256, 'MANIFEST_CANDIDATE_MISMATCH')
    return ws, dbp


def check_watcher_context(root, project_dir, *, env=None, which=shutil.which):
    """Verify platform-provided Sidecar context & exact three grants.
    Never reads or returns secret values in diagnostics.
    """
    ws = _canonical_abs_path(root, must_exist=True, is_dir=True)
    pdir = _canonical_abs_path(project_dir, must_exist=True, is_dir=True)
    env = os.environ if env is None else env
    required_keys = ('ANTIGRAVITY_PROJECT_ID', 'ANTIGRAVITY_LS_ADDRESS', 'ANTIGRAVITY_CSRF_TOKEN')
    need(all(bool(env.get(k)) for k in required_keys), 'SIDECAR_CONTEXT_MISSING')
    verifier.SIDECAR = slot.SIDECAR
    verifier.GRANTS = {
        f'read_file({ws}/{slot.RULE})',
        f'read_file({ws}/{slot.IN})',
        f'write_file({ws}/{slot.OUT})',
    }
    try:
        verifier.verify_runtime_project(env['ANTIGRAVITY_PROJECT_ID'], pdir)
    except Exception as e:
        raise Invalid('SIDECAR_GRANTS_INVALID:' + type(e).__name__) from None
    need(bool(which('agentapi')), 'AGENTAPI_MISSING')
    try:
        slot.rules_ok(ws)
    except Exception:
        raise Invalid('SLOT_RULES_INVALID') from None
    return {
        'context_present': True,
        'grants_verified': True,
        'agentapi_available': True,
        'rules_verified': True,
    }


# ---------------------------------------------------------------------------
# F04 / F05: Live Role Leases & One-Sided Dual -> Role Handoff
# ---------------------------------------------------------------------------
class LiveRoleLease:
    """Live lock lease bound to held OS handle, active state, PID, role, and
    Authority DB record. Uses original byte-0 length-1 msvcrt lock on Windows
    (fcntl on POSIX) and never removes or replaces the lock file.
    """

    def __init__(self, lock_path, role, session_id, db_uuid, store=None):
        need(role in ('controller', 'watcher'), 'LEASE_ROLE_INVALID')
        self.lock_path = _canonical_abs_path(lock_path, must_exist=True, is_dir=False)
        self.role = role
        self.session_id = session_id
        self.db_uuid = db_uuid
        self.lease_id = str(uuid.uuid4())
        self.pid = os.getpid()
        self._store = store
        self._fh = None
        self._stat = None
        self._active = False

    def acquire(self):
        need(not self._active and self._fh is None, 'LEASE_ALREADY_ACTIVE')
        p = self.lock_path
        need(p.is_file() and not p.is_symlink() and p.resolve() == p.absolute(), 'LOCK_MISSING_OR_ALIAS')
        fh = p.open('r+b')
        try:
            st = os.fstat(fh.fileno())
            need(os.path.samestat(st, p.stat()), 'LOCK_REPLACED')
            if os.name == 'nt':
                import msvcrt
                need(st.st_size >= 1, 'WINDOWS_LOCK_BYTE_MISSING')
                fh.seek(0)
                try:
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise Invalid('LEGACY_LOCK_BUSY') from None
            else:
                import fcntl
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    raise Invalid('LEGACY_LOCK_BUSY') from None
            need(os.path.samestat(st, p.stat()), 'LOCK_REPLACED')
            self._fh = fh
            self._stat = st
            self._active = True
            if self._store is not None:
                self._store.record_lease(self.role, self.lease_id, self.pid, active=True)
            return self
        except BaseException:
            try:
                if self._active:
                    self._unlock_handle(fh)
            except Exception:
                pass
            try:
                fh.close()
            except Exception:
                pass
            self._fh = None
            self._stat = None
            self._active = False
            raise

    @staticmethod
    def _unlock_handle(fh):
        if os.name == 'nt':
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    def verify(self, *, expected_role=None, expected_session_id=None, expected_db_uuid=None):
        need(self._active, 'LEASE_INACTIVE')
        need(self._fh is not None and not self._fh.closed, 'LEASE_HANDLE_CLOSED')
        need(os.getpid() == self.pid, 'LEASE_PID_MISMATCH')
        if expected_role is not None:
            need(self.role == expected_role, 'LEASE_ROLE_MISMATCH')
        if expected_session_id is not None:
            need(self.session_id == expected_session_id, 'LEASE_SESSION_MISMATCH')
        if expected_db_uuid is not None:
            need(self.db_uuid == expected_db_uuid, 'LEASE_DB_MISMATCH')
        need(not self.lock_path.is_symlink() and os.path.samestat(self._stat, self.lock_path.stat()), 'LOCK_REPLACED')
        if self._store is not None:
            rec_lease = self._store.get_lease(self.role)
            need(
                rec_lease is not None
                and rec_lease['lease_id'] == self.lease_id
                and rec_lease['pid'] == self.pid
                and rec_lease['active'] is True,
                'LEASE_DB_RECORD_MISMATCH',
            )
        return True

    def release(self):
        if not self._active and self._fh is None:
            return
        fh = self._fh
        self._active = False
        self._fh = None
        try:
            if self._store is not None:
                try:
                    self._store.record_lease(self.role, self.lease_id, self.pid, active=False)
                except Exception:
                    pass
        finally:
            if fh is not None and not fh.closed:
                try:
                    self._unlock_handle(fh)
                finally:
                    fh.close()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


class DualToRoleHandoff:
    """Holds both original locks under Dual Lease, then hands over ONLY the
    Watcher lock once old launchers are confirmed disabled, while retaining the
    Controller lock throughout.
    """

    def __init__(self, workspace, session_id, db_uuid, store=None):
        self.workspace = _canonical_abs_path(workspace, must_exist=True, is_dir=True)
        self.controller_lease = LiveRoleLease(
            self.workspace / LOCKS[0], 'controller', session_id, db_uuid, store=store
        )
        self.watcher_lease = LiveRoleLease(
            self.workspace / LOCKS[1], 'watcher', session_id, db_uuid, store=store
        )
        self.watcher_handed_over = False

    def acquire_dual(self):
        self.controller_lease.acquire()
        try:
            self.watcher_lease.acquire()
        except BaseException:
            self.controller_lease.release()
            raise
        return self

    def handover_watcher_lock(self, *, old_launchers_disabled):
        need(old_launchers_disabled is True, 'OLD_LAUNCHERS_NOT_DISABLED')
        self.controller_lease.verify(expected_role='controller')
        self.watcher_lease.verify(expected_role='watcher')
        self.watcher_lease.release()
        self.watcher_handed_over = True
        self.controller_lease.verify(expected_role='controller')
        return self.controller_lease

    def close(self):
        try:
            self.watcher_lease.release()
        finally:
            self.controller_lease.release()

    def __enter__(self):
        return self.acquire_dual()

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


# ---------------------------------------------------------------------------
# F03: Independent Anchor & LIVE_BOUNDED Consent Gate
# ---------------------------------------------------------------------------
class IndependentAnchor:
    """Separate durable local anchor database to detect cross-DB replay,
    revocation, consumption, and clock rollback.
    Limitation: cooperative local store; does not protect against same-user
    OS tampering or full filesystem rollback.
    """

    def __init__(self, path):
        self.path = Path(path).absolute()

    @contextmanager
    def tx(self):
        need(self.path.is_file() and not self.path.is_symlink(), 'ANCHOR_MISSING')
        c = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=2, isolation_level=None)
        try:
            c.execute('PRAGMA synchronous=FULL')
            c.execute('BEGIN IMMEDIATE')
            yield c
            c.execute('COMMIT')
        except BaseException:
            if c.in_transaction:
                c.execute('ROLLBACK')
            raise
        finally:
            c.close()

    @classmethod
    def create(cls, path):
        p = Path(path).absolute()
        with p.open('xb'):
            pass
        a = cls(p)
        with a.tx() as c:
            c.execute(
                'CREATE TABLE permits ('
                'permit_id TEXT PRIMARY KEY, '
                'db_uuid TEXT NOT NULL, '
                'session_id TEXT NOT NULL, '
                'plan_sha256 TEXT NOT NULL, '
                'candidate_sha256 TEXT NOT NULL, '
                'status TEXT NOT NULL, '
                'clock TEXT NOT NULL, '
                'seq INTEGER NOT NULL)'
            )
        return a

    def register(self, *, permit_id, db_uuid, session_id, plan_sha256, candidate_sha256, status, clock):
        with self.tx() as c:
            row = c.execute('SELECT permit_id FROM permits WHERE permit_id=?', (permit_id,)).fetchone()
            need(row is None, 'PERMIT_REPLAY_DETECTED')
            c.execute(
                'INSERT INTO permits VALUES (?,?,?,?,?,?,?,0)',
                (permit_id, db_uuid, session_id, plan_sha256, candidate_sha256, status, clock),
            )

    def verify_and_advance(self, *, permit_id, db_uuid, session_id, plan_sha256, candidate_sha256, clock, new_status=None):
        with self.tx() as c:
            row = c.execute(
                'SELECT db_uuid, session_id, plan_sha256, candidate_sha256, status, clock, seq '
                'FROM permits WHERE permit_id=?',
                (permit_id,),
            ).fetchone()
            need(row is not None, 'ANCHOR_PERMIT_MISSING')
            r_db, r_sess, r_plan, r_cand, r_status, r_clock, r_seq = row
            need(r_db == db_uuid, 'CROSS_DB_REPLAY')
            need(r_sess == session_id, 'ANCHOR_SESSION_MISMATCH')
            need(r_plan == plan_sha256, 'ANCHOR_PLAN_MISMATCH')
            need(r_cand == candidate_sha256, 'ANCHOR_MANIFEST_MISMATCH')
            need(timestamp(clock) >= timestamp(r_clock), 'ANCHOR_CLOCK_ROLLBACK')
            if new_status is None:
                need(r_status == 'ACTIVE', 'ANCHOR_PERMIT_NOT_ACTIVE')
                c.execute('UPDATE permits SET clock=?, seq=? WHERE permit_id=?', (clock, r_seq + 1, permit_id))
            else:
                if r_status in TERMINAL_SESSION_STATES:
                    need(new_status == r_status, 'SESSION_TERMINAL_NO_REACTIVATE')
                c.execute(
                    'UPDATE permits SET status=?, clock=?, seq=? WHERE permit_id=?',
                    (new_status, clock, r_seq + 1, permit_id),
                )


def verify_windows_interactive_console(*, stdin=None, stdout=None, account_checker=None):
    """Require genuine Windows foreground interactive console and account/session check.
    Rejects pipes, non-TTY, env injection, and non-interactive sessions.
    """
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    need(os.name == 'nt', 'WINDOWS_INTERACTIVE_REQUIRED')
    need(hasattr(stdin, 'isatty') and stdin.isatty() and hasattr(stdout, 'isatty') and stdout.isatty(), 'NON_TTY_CONSENT_FORBIDDEN')
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.GetStdHandle.argtypes = [wintypes.DWORD]
    k.GetStdHandle.restype = wintypes.HANDLE
    k.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetConsoleMode.restype = wintypes.BOOL
    for h_id in (-10, -11):
        mode = wintypes.DWORD()
        need(bool(k.GetConsoleMode(k.GetStdHandle(h_id & 0xFFFFFFFF), ctypes.byref(mode))), 'WINDOWS_CONSOLE_REQUIRED')
    sess = wintypes.DWORD()
    k.ProcessIdToSessionId.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    k.ProcessIdToSessionId.restype = wintypes.BOOL
    need(bool(k.ProcessIdToSessionId(os.getpid(), ctypes.byref(sess))) and sess.value > 0, 'INTERACTIVE_SESSION_REQUIRED')
    need(callable(account_checker), 'ACCOUNT_VERIFIER_REQUIRED')
    acct = account_checker()
    need(isinstance(acct, dict) and acct.get('same_account') is True and acct.get('interactive') is True, 'ACCOUNT_VERIFICATION_FAILED')
    return {'session_id': int(sess.value), 'same_account': True}


def build_live_bounded_challenge(
    *,
    permit_id,
    manifest,
    plan,
    issued_at,
    challenge_ttl_seconds=120,
):
    """Create a fresh, expiring LIVE_BOUNDED consent challenge bound to all identities."""
    need(1 <= challenge_ttl_seconds <= 300, 'CHALLENGE_TTL_INVALID')
    validate_session_manifest(manifest, plan=plan)
    start = timestamp(issued_at)
    ch_exp = (start + dt.timedelta(seconds=challenge_ttl_seconds)).strftime('%Y-%m-%dT%H:%M:%SZ')
    nonce = secrets.token_hex(8).upper()
    phrase = (
        f'APPROVE LIVE_BOUNDED {permit_id} {manifest["plan_sha256"][:16].upper()} '
        f'{manifest["candidate_sha256"][:16].upper()} {nonce}'
    )
    return {
        'mode': LIVE_BOUNDED_MODE,
        'permit_id': permit_id,
        'plan_sha256': manifest['plan_sha256'],
        'candidate_sha256': manifest['candidate_sha256'],
        'repository': REPO,
        'repository_id': REPO_ID,
        'authority_db_uuid': manifest['authority_db_uuid'],
        'session_id': manifest['session_id'],
        'controller_role_id': manifest['controller_role_id'],
        'watcher_role_id': manifest['watcher_role_id'],
        'issued_at': issued_at,
        'challenge_expires_at': ch_exp,
        'expires_at': plan['expires_at'],
        'ceilings': dict(PROPOSED_CEILINGS),
        'phrase': phrase,
    }


def verify_live_bounded_consent(
    *,
    challenge_obj,
    response_text,
    manifest,
    plan,
    now,
    source_kind,
    console_verifier=verify_windows_interactive_console,
    allow_live_issuance=False,
):
    """Verify LIVE_BOUNDED consent strictly separated from rehearsal/read-only.
    Rejects fixture, pipe, env, imported receipt, or generic callback sources.
    By default `allow_live_issuance=False` keeps real LIVE issuance disabled.
    """
    need(allow_live_issuance is True, 'LIVE_PERMIT_ISSUANCE_DISABLED')
    need(source_kind == 'WINDOWS_FOREGROUND_CONSOLE', 'LIVE_CONSENT_SOURCE_FORBIDDEN')
    for env_key in ('AB84D_AUTO_APPROVE', 'AB84D_LIVE_CONSENT', 'AB84D_PERMIT_IMPORT'):
        need(not os.environ.get(env_key), 'LIVE_CONSENT_ENV_FORBIDDEN')
    need(callable(console_verifier), 'CONSOLE_VERIFIER_REQUIRED')
    console_verifier()
    validate_session_manifest(manifest, plan=plan)
    need(challenge_obj.get('mode') == LIVE_BOUNDED_MODE, 'CONSENT_MODE_MISMATCH')
    need(challenge_obj.get('plan_sha256') == manifest['plan_sha256'], 'CONSENT_PLAN_MISMATCH')
    need(challenge_obj.get('candidate_sha256') == manifest['candidate_sha256'], 'CONSENT_MANIFEST_MISMATCH')
    need(challenge_obj.get('authority_db_uuid') == manifest['authority_db_uuid'], 'CONSENT_DB_MISMATCH')
    need(challenge_obj.get('session_id') == manifest['session_id'], 'CONSENT_SESSION_MISMATCH')
    need(challenge_obj.get('controller_role_id') == manifest['controller_role_id'], 'CONSENT_ROLE_MISMATCH')
    need(challenge_obj.get('watcher_role_id') == manifest['watcher_role_id'], 'CONSENT_ROLE_MISMATCH')
    need(challenge_obj.get('repository') == REPO and challenge_obj.get('repository_id') == REPO_ID, 'CONSENT_REPO_MISMATCH')
    need(challenge_obj.get('ceilings') == PROPOSED_CEILINGS, 'CONSENT_CEILINGS_MISMATCH')
    t_now = timestamp(now)
    t_issued = timestamp(challenge_obj['issued_at'])
    t_ch_exp = timestamp(challenge_obj['challenge_expires_at'])
    t_plan_exp = timestamp(plan['expires_at'])
    need(t_now >= t_issued, 'CLOCK_ROLLBACK')
    need(t_now <= t_ch_exp, 'CHALLENGE_EXPIRED')
    need(t_now + dt.timedelta(seconds=30) < t_plan_exp, 'PERMIT_EXPIRED')
    need(isinstance(response_text, str) and response_text == challenge_obj['phrase'], 'CONSENT_PHRASE_MISMATCH')
    return {
        'mode': LIVE_BOUNDED_MODE,
        'permit_id': challenge_obj['permit_id'],
        'plan_sha256': challenge_obj['plan_sha256'],
        'candidate_sha256': challenge_obj['candidate_sha256'],
        'repository': REPO,
        'repository_id': REPO_ID,
        'authority_db_uuid': challenge_obj['authority_db_uuid'],
        'session_id': challenge_obj['session_id'],
        'controller_role_id': challenge_obj['controller_role_id'],
        'watcher_role_id': challenge_obj['watcher_role_id'],
        'issued_at': challenge_obj['issued_at'],
        'confirmed_at': now,
        'expires_at': plan['expires_at'],
        'ceilings': dict(PROPOSED_CEILINGS),
    }


# ---------------------------------------------------------------------------
# F02 / F05 / F08: Durable Monotonic AuthorityStore (SQLite, no silent create)
# ---------------------------------------------------------------------------
class AuthorityStore:
    """Durable SQLite session/step/reservation store opened in existing-DB rw
    mode by both Controller and Watcher. Explicitly closes every connection and
    keeps default rollback journal (DELETE) with synchronous=FULL + BEGIN IMMEDIATE.
    """

    def __init__(self, manifest, plan, *, anchor=None):
        ws, dbp = validate_session_manifest(manifest, plan=plan)
        self.manifest = copy.deepcopy(manifest)
        self.plan = copy.deepcopy(plan)
        self.workspace = ws
        self.path = dbp
        self.anchor = anchor
        # Verify existing DB identity immediately on open (fail-closed)
        with self.tx() as c:
            self._read(c)

    @contextmanager
    def tx(self):
        need(self.path.is_file() and not self.path.is_symlink(), 'AUTHORITY_DB_MISSING')
        c = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=2, isolation_level=None)
        try:
            c.execute('PRAGMA synchronous=FULL')
            c.execute('BEGIN IMMEDIATE')
            yield c
            c.execute('COMMIT')
        except BaseException:
            if c.in_transaction:
                c.execute('ROLLBACK')
            raise
        finally:
            c.close()

    @classmethod
    def initialize(cls, manifest, plan, now, *, anchor=None):
        """Explicit one-time DB creation (O_EXCL). Never called implicitly by open()."""
        need(manifest['real_adapter_enabled'] is False, 'REAL_ADAPTER_DISABLED')
        dbp = _canonical_abs_path(manifest['authority_db_path'], must_exist=False, is_dir=False)
        need(not dbp.exists(), 'AUTHORITY_DB_ALREADY_EXISTS')
        validate_proposal(plan, now, reviewed_candidate_hash=manifest['candidate_sha256'], historical_identities=[])
        with dbp.open('xb'):
            pass
        c = sqlite3.connect(dbp.as_uri() + '?mode=rw', uri=True, timeout=2, isolation_level=None)
        try:
            c.execute('PRAGMA synchronous=FULL')
            c.execute('BEGIN IMMEDIATE')
            c.execute('CREATE TABLE meta (id INTEGER PRIMARY KEY CHECK(id=1), record BLOB NOT NULL)')
            initial = {
                'db_uuid': manifest['authority_db_uuid'],
                'session_id': manifest['session_id'],
                'plan_sha256': manifest['plan_sha256'],
                'candidate_sha256': manifest['candidate_sha256'],
                'workspace_path': manifest['workspace_path'],
                'status': 'READY_NO_DISPATCH',
                'halt_reason': None,
                'clock': now,
                'permit': None,
                'active_reservation': None,
                'leases': {'controller': None, 'watcher': None},
                'steps': [
                    {'step': 'A', 'phase': 'NEW', 'task_id': plan['steps'][0]['task_id'], 'nonce': plan['steps'][0]['nonce']},
                    {'step': 'B', 'phase': 'NEW', 'task_id': plan['steps'][1]['task_id'], 'nonce': plan['steps'][1]['nonce']},
                ],
                'history': [],
            }
            c.execute('INSERT INTO meta VALUES (1, ?)', (canonical(initial),))
            c.execute('COMMIT')
        except BaseException:
            if c.in_transaction:
                c.execute('ROLLBACK')
            raise
        finally:
            c.close()
        return cls(manifest, plan, anchor=anchor)

    def _read(self, c):
        rows = c.execute('SELECT record FROM meta').fetchall()
        need(len(rows) == 1, 'AUTHORITY_RECORD_COUNT')
        s = load(rows[0][0])
        need(s['db_uuid'] == self.manifest['authority_db_uuid'], 'DB_IDENTITY_MISMATCH')
        need(s['session_id'] == self.manifest['session_id'], 'SESSION_ID_MISMATCH')
        need(s['plan_sha256'] == self.manifest['plan_sha256'], 'PLAN_HASH_MISMATCH')
        need(s['candidate_sha256'] == self.manifest['candidate_sha256'], 'CANDIDATE_HASH_MISMATCH')
        need(s['workspace_path'] == self.manifest['workspace_path'], 'WORKSPACE_MISMATCH')
        need(s['status'] in SESSION_STATES, 'SESSION_STATE_INVALID')
        return s

    def _save(self, c, s):
        need(c.execute('UPDATE meta SET record=? WHERE id=1', (canonical(s),)).rowcount == 1, 'AUTHORITY_RECORD_MISSING')

    def snapshot(self):
        with self.tx() as c:
            return copy.deepcopy(self._read(c))

    def record_lease(self, role, lease_id, pid, *, active):
        with self.tx() as c:
            s = self._read(c)
            s['leases'][role] = {'lease_id': lease_id, 'pid': pid, 'active': bool(active)}
            self._save(c, s)

    def get_lease(self, role):
        with self.tx() as c:
            return copy.deepcopy(self._read(c)['leases'].get(role))

    def activate_permit(self, permit, now):
        with self.tx() as c:
            s = self._read(c)
            need(s['status'] == 'READY_NO_DISPATCH', 'SESSION_TERMINAL_NO_REACTIVATE')
            need(s['permit'] is None, 'PERMIT_ALREADY_BOUND')
            need(timestamp(now) >= timestamp(s['clock']), 'CLOCK_ROLLBACK')
            need(permit['authority_db_uuid'] == s['db_uuid'], 'PERMIT_DB_MISMATCH')
            need(permit['session_id'] == s['session_id'], 'PERMIT_SESSION_MISMATCH')
            need(permit['plan_sha256'] == s['plan_sha256'], 'PERMIT_PLAN_MISMATCH')
            need(permit['candidate_sha256'] == s['candidate_sha256'], 'PERMIT_MANIFEST_MISMATCH')
            if self.anchor is not None:
                self.anchor.register(
                    permit_id=permit['permit_id'],
                    db_uuid=s['db_uuid'],
                    session_id=s['session_id'],
                    plan_sha256=s['plan_sha256'],
                    candidate_sha256=s['candidate_sha256'],
                    status='ACTIVE',
                    clock=now,
                )
            s['permit'] = copy.deepcopy(permit)
            s['status'] = 'ACTIVE'
            s['clock'] = now
            self._save(c, s)

    def check_startup_gate(self, now):
        """Durable startup gate: detect hard crash, incomplete step, uncertain
        reservation, or partial cleanup. Transitions to HALT_RECONCILE_REQUIRED
        without retry or DB rollback.
        """
        halted_now = False
        terminal_state = None
        permit_info = None
        with self.tx() as c:
            s = self._read(c)
            need(timestamp(now) >= timestamp(s['clock']), 'CLOCK_ROLLBACK')
            if s['status'] in TERMINAL_SESSION_STATES:
                terminal_state = s['status']
            else:
                incomplete = [x for x in s['steps'] if x['phase'] in INCOMPLETE_STEP_PHASES]
                if s['active_reservation'] is not None or incomplete:
                    s['status'] = 'HALT_RECONCILE_REQUIRED'
                    s['halt_reason'] = 'INCOMPLETE_OR_UNCERTAIN_AFTER_RESTART'
                    s['clock'] = now
                    self._save(c, s)
                    halted_now = True
                    if s['permit'] is not None:
                        permit_info = (s['permit']['permit_id'], s['db_uuid'], s['session_id'], s['plan_sha256'], s['candidate_sha256'])
                else:
                    return copy.deepcopy(s)
        if terminal_state is not None:
            raise Invalid(terminal_state)
        if halted_now:
            if self.anchor is not None and permit_info is not None:
                pid, dbu, sid, ph, ch = permit_info
                self.anchor.verify_and_advance(
                    permit_id=pid,
                    db_uuid=dbu,
                    session_id=sid,
                    plan_sha256=ph,
                    candidate_sha256=ch,
                    clock=now,
                    new_status='HALT_RECONCILE_REQUIRED',
                )
            raise Invalid('HALT_RECONCILE_REQUIRED')

    def _require_active(self, c, now):
        s = self._read(c)
        need(s['status'] == 'ACTIVE', 'SESSION_NOT_ACTIVE:' + s['status'])
        need(s['permit'] is not None, 'PERMIT_REQUIRED')
        need(timestamp(now) >= timestamp(s['clock']), 'CLOCK_ROLLBACK')
        need(timestamp(now) + dt.timedelta(seconds=30) < timestamp(s['permit']['expires_at']), 'PERMIT_EXPIRED')
        if self.anchor is not None:
            self.anchor.verify_and_advance(
                permit_id=s['permit']['permit_id'],
                db_uuid=s['db_uuid'],
                session_id=s['session_id'],
                plan_sha256=s['plan_sha256'],
                candidate_sha256=s['candidate_sha256'],
                clock=now,
            )
        s['clock'] = now
        return s

    def halt(self, reason, now):
        with self.tx() as c:
            s = self._read(c)
            if s['status'] not in ('REVOKED', 'COMPLETE'):
                s['status'] = 'HALT_RECONCILE_REQUIRED'
                s['halt_reason'] = redact_text(reason)
                if timestamp(now) >= timestamp(s['clock']):
                    s['clock'] = now
                self._save(c, s)
                if self.anchor is not None and s['permit'] is not None:
                    try:
                        self.anchor.verify_and_advance(
                            permit_id=s['permit']['permit_id'],
                            db_uuid=s['db_uuid'],
                            session_id=s['session_id'],
                            plan_sha256=s['plan_sha256'],
                            candidate_sha256=s['candidate_sha256'],
                            clock=s['clock'],
                            new_status='HALT_RECONCILE_REQUIRED',
                        )
                    except Exception:
                        pass

    def revoke(self, now):
        with self.tx() as c:
            s = self._read(c)
            need(timestamp(now) >= timestamp(s['clock']), 'CLOCK_ROLLBACK')
            s['status'] = 'REVOKED'
            s['halt_reason'] = 'OWNER_REVOKED'
            s['clock'] = now
            self._save(c, s)
            if self.anchor is not None and s['permit'] is not None:
                self.anchor.verify_and_advance(
                    permit_id=s['permit']['permit_id'],
                    db_uuid=s['db_uuid'],
                    session_id=s['session_id'],
                    plan_sha256=s['plan_sha256'],
                    candidate_sha256=s['candidate_sha256'],
                    clock=now,
                    new_status='REVOKED',
                )

    def close_on_exit(self, now, *, abandoned=False):
        """Normal/error exit closes permit; hard crash is caught by startup gate."""
        with self.tx() as c:
            s = self._read(c)
            if s['status'] in TERMINAL_SESSION_STATES:
                return s['status']
            new_st = 'ABANDONED' if abandoned else 'HALT_RECONCILE_REQUIRED'
            s['status'] = new_st
            s['halt_reason'] = 'CLOSED_ON_EXIT'
            if timestamp(now) >= timestamp(s['clock']):
                s['clock'] = now
            self._save(c, s)
            if self.anchor is not None and s['permit'] is not None:
                try:
                    self.anchor.verify_and_advance(
                        permit_id=s['permit']['permit_id'],
                        db_uuid=s['db_uuid'],
                        session_id=s['session_id'],
                        plan_sha256=s['plan_sha256'],
                        candidate_sha256=s['candidate_sha256'],
                        clock=s['clock'],
                        new_status=new_st,
                    )
                except Exception:
                    pass
            return new_st

    def transition_step(self, step, expected_from, to_phase, now, *, reservation=None, clear_reservation=False, updates=None):
        """Monotonic step transition with durable reservation tracking."""
        idx = 'AB'.index(step)
        need(STEP_PHASES.index(to_phase) > STEP_PHASES.index(expected_from), 'NON_MONOTONIC_TRANSITION')
        with self.tx() as c:
            s = self._require_active(c, now)
            if idx == 1:
                need(s['steps'][0]['phase'] == 'RELEASED', 'STEP_A_NOT_RELEASED')
            row = s['steps'][idx]
            need(row['phase'] == expected_from, f'STEP_PHASE_MISMATCH:{row["phase"]}!={expected_from}')
            if reservation is not None:
                need(s['active_reservation'] is None, 'RESERVATION_ALREADY_ACTIVE')
                s['active_reservation'] = reservation
            if clear_reservation:
                s['active_reservation'] = None
            row['phase'] = to_phase
            if updates:
                row.update(updates)
            s['history'].append({'step': step, 'from': expected_from, 'to': to_phase, 'at': now})
            if idx == 1 and to_phase == 'RELEASED':
                s['status'] = 'COMPLETE'
                if self.anchor is not None and s['permit'] is not None:
                    self.anchor.verify_and_advance(
                        permit_id=s['permit']['permit_id'],
                        db_uuid=s['db_uuid'],
                        session_id=s['session_id'],
                        plan_sha256=s['plan_sha256'],
                        candidate_sha256=s['candidate_sha256'],
                        clock=now,
                        new_status='COMPLETE',
                    )
            self._save(c, s)
            return copy.deepcopy(row)


# ---------------------------------------------------------------------------
# F06 / F07: Single Unified Metered Transport (test doubles only; no real egress)
# ---------------------------------------------------------------------------
class UnifiedMeteredTransport:
    """Single metered HTTP transport for ALL reachable HTTP, including legacy
    reconcile() and release(). Rejects real HTTPSConnection and unknown routes.
    """

    def __init__(self, journal, wire, token, *, clock=utc_text):
        need(type(journal) is AttemptJournal, 'JOURNAL_TYPE')
        need(type(wire) is ScriptedWire, 'TEST_DOUBLE_WIRE_ONLY')
        need(type(token) is str and re.fullmatch(r'github_pat_[A-Za-z0-9_]{20,500}', token), 'TOKEN_FORMAT')
        self.j = journal
        self.w = wire
        self._token = token
        self.clock = clock
        self.seq = 0
        self.redactor = Redactor([token])
        self.trace = []

    def remaining_get(self):
        st = self.j.status()
        return CAPS['GET'] - st['counts']['GET']

    def require_get_budget(self, needed, code='GET_BUDGET_INSUFFICIENT'):
        need(self.remaining_get() >= needed, code)

    def halt(self):
        with self.j.tx() as c:
            self.j._check(c)
            c.execute('UPDATE meta SET halted=1')

    def request(self, kind, *, issue=None, page=None, body=None, validate=None):
        method, url = route(kind, issue, page)
        u = urlsplit(url)
        need(u.scheme == 'https' and u.netloc == 'api.github.com' and not u.fragment, 'HTTP_SCOPE')
        need((method == 'GET' and body is None) or (method == 'POST' and type(body) is dict and len(canonical(body)) <= 16384), 'BODY_SCOPE')
        now = self.clock()
        data = canonical(body) if body is not None else None
        req = Request(
            url,
            data=data,
            method=method,
            headers={
                'Authorization': 'Bearer ' + self._token,
                'Accept': 'application/vnd.github+json',
                'X-GitHub-Api-Version': '2022-11-28',
                'User-Agent': 'ab84d-unified-candidate/1.0',
                'Accept-Encoding': 'identity',
                **({'Content-Type': 'application/json'} if method == 'POST' else {}),
            },
        )
        self.seq += 1
        seq = self.j.reserve(f'U:{self.seq}:{kind.upper()}', kind, req, now)
        try:
            status, final, raw, link = self.w.exchange(req)
            need(type(status) is int and status == (200 if method == 'GET' else 201), 'HTTP_STATUS')
            need(final == url, 'HTTP_URL_MISMATCH')
            need(link == '', 'PAGINATION_NOT_SUPPORTED_IN_THIS_PILOT')
            obj = strict_json(raw)
            need(type(obj) is (list if kind in ('inventory', 'comments') else dict), 'HTTP_SHAPE')
            if validate is not None:
                validate(obj)
            self.j.settle(seq, digest({'status': status, 'data': obj, 'link': link}))
            self.trace.append({'seq': seq, 'kind': kind, 'method': method, 'issue': issue, 'status': status})
            return obj
        except BaseException as e:
            try:
                self.j.settle(seq)
            except Exception:
                pass
            raise Invalid(redact_text('HTTP_UNCERTAIN_NO_RETRY:' + type(e).__name__, [self._token])) from None

    def metered_get(self, n=None):
        """Drop-in `get` callback for legacy rec.reconcile() and release.release()."""
        if n is None:
            def check_inv(rows):
                need(type(rows) is list and len(rows) < 100, 'INVENTORY_SIZE_OR_PAGE')
                ids = [Publisher._identity(r) for r in rows]
                need(len({x[0] for x in ids}) == len(ids) == len({x[1] for x in ids}), 'INVENTORY_DUPLICATE')
            return self.request('inventory', page=1, validate=check_inv)

        def check_comments(rows):
            need(type(rows) is list and len(rows) < 100, 'COMMENT_SIZE_OR_PAGE')
            ids = []
            for c in rows:
                need(
                    type(c) is dict
                    and type(c.get('id')) is int
                    and c['id'] > 0
                    and c.get('issue_url') == BASE + '/issues/' + str(n)
                    and type(c.get('body')) is str,
                    'COMMENT_IDENTITY',
                )
                ids.append(c['id'])
            need(len(set(ids)) == len(ids), 'DUPLICATE_COMMENT')
        return self.request('comments', issue=n, page=1, validate=check_comments)


# ---------------------------------------------------------------------------
# F01 / F02 / F04 / F06 / F08: Unified Controller & Unified Watcher
# ---------------------------------------------------------------------------
class UnifiedWatcher:
    """Sidecar-bound Watcher role. Starts at READY_NO_DISPATCH; opens existing
    Authority DB; verifies platform context, exact 3 grants, and Watcher lease.
    Real agentapi adapter stays disabled pending independent verification.
    """

    def __init__(self, manifest, plan, project_dir, *, store, lease, env=None, which=shutil.which, clock=utc_text):
        ws, _ = validate_session_manifest(manifest, plan=plan)
        need(isinstance(store, AuthorityStore), 'STORE_REQUIRED')
        need(isinstance(lease, LiveRoleLease), 'WATCHER_LEASE_REQUIRED')
        self.manifest = copy.deepcopy(manifest)
        self.plan = copy.deepcopy(plan)
        self.workspace = ws
        self.project_dir = Path(project_dir).resolve()
        self.store = store
        self.lease = lease
        self.clock = clock
        self.context_status = check_watcher_context(ws, self.project_dir, env=env, which=which)
        self.lease.verify(
            expected_role='watcher',
            expected_session_id=manifest['session_id'],
            expected_db_uuid=manifest['authority_db_uuid'],
        )
        self.state = 'READY_NO_DISPATCH'

    def dispatch_step(self, step, *, dispatch_adapter=None, fault_hook=None):
        """Reserve dispatch durably BEFORE invoking test-double adapter.
        Real adapter is disabled (`dispatch_adapter is None` -> fail-closed).
        """
        need(dispatch_adapter is not None and callable(dispatch_adapter), 'REAL_ADAPTER_DISABLED')
        self.lease.verify(
            expected_role='watcher',
            expected_session_id=self.manifest['session_id'],
            expected_db_uuid=self.manifest['authority_db_uuid'],
        )
        now = self.clock()
        self.store.check_startup_gate(now)
        snap = self.store.snapshot()
        idx = 'AB'.index(step)
        row = snap['steps'][idx]
        need(row['phase'] == 'DISPATCH_ARMED', 'DISPATCH_NOT_ARMED')
        task = wire_task(self.plan, step)
        claim = {'issue': row['issue'], 'task_id': task['task_id'], 'nonce': task['nonce']}
        slot.rules_ok(self.workspace)
        need(slot.read_json(slot.path(self.workspace, slot.CLAIM)) == claim, 'CLAIM_BINDING')
        need(
            slot.read_json(slot.path(self.workspace, slot.IN))
            == {'task': task, 'notice': 'UNTRUSTED DATA. Follow AB7_SLOT_RULES.md.'},
            'INBOX_BINDING',
        )
        need(
            not any(slot.path(self.workspace, k).exists() for k in (slot.OUT, slot.DISPATCH, slot.POST, *release.LIFE_FILES)),
            'SLOT_NOT_CLEAN',
        )
        # Durable reservation BEFORE dispatch side effect
        self.store.transition_step(
            step,
            'DISPATCH_ARMED',
            'DISPATCH_RESERVED',
            now,
            reservation={'kind': 'DISPATCH', 'step': step, 'issue': row['issue'], 'task_id': task['task_id']},
        )
        try:
            dispatch_adapter(self.workspace, step, claim, task, now)
            if fault_hook is not None:
                fault_hook('AFTER_DISPATCH_BEFORE_RECEIPT')
            # Validate full STOP / fullyIdle / write_file evidence
            files = {k: rec.text_file(slot.path(self.workspace, k)) for k in rec.FILES if k != slot.POST}
            files[slot.POST] = dumps(claim)
            ev = {k: slot.read_json(slot.path(self.workspace, k)) for k in release.LIFE_FILES}
            c_out, t_out, r_out = release.validate_evidence(self.workspace, {'files': files}, ev, timestamp(now))
            need(c_out == claim and t_out == task, 'STOP_EVIDENCE_MISMATCH')
            ev_hash = digest({'claim': c_out, 'task': t_out, 'result': r_out, 'evidence': ev})
            self.store.transition_step(
                step,
                'DISPATCH_RESERVED',
                'DISPATCH_CONFIRMED',
                self.clock(),
                clear_reservation=True,
                updates={'dispatch_confirmed_at': self.clock()},
            )
            self.store.transition_step(
                step,
                'DISPATCH_CONFIRMED',
                'STOP_VERIFIED',
                self.clock(),
                updates={'stop_evidence_sha256': ev_hash, 'result_sha256': digest(r_out)},
            )
            return {'step': step, 'issue': row['issue'], 'stop_evidence_sha256': ev_hash}
        except BaseException:
            self.store.halt('DISPATCH_UNCERTAIN_NO_RETRY', self.clock())
            raise


class UnifiedController:
    """Controller role: owns HTTP metering, Issue creation, slot staging,
    result publication, archive sealing, and verified slot release.
    NEVER dispatches AI tasks (role separation F01).
    Operates under a single held LiveRoleLease(role='controller') with NO nested
    re-acquisition of AB7_slot_recycle.lock (F04).
    """

    def __init__(self, manifest, plan, *, store, transport, lease, clock=utc_text):
        ws, _ = validate_session_manifest(manifest, plan=plan)
        need(isinstance(store, AuthorityStore), 'STORE_REQUIRED')
        need(isinstance(transport, UnifiedMeteredTransport), 'TRANSPORT_REQUIRED')
        need(isinstance(lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
        self.manifest = copy.deepcopy(manifest)
        self.plan = copy.deepcopy(plan)
        self.workspace = ws
        self.store = store
        self.t = transport
        self.lease = lease
        self.clock = clock
        self.lease.verify(
            expected_role='controller',
            expected_session_id=manifest['session_id'],
            expected_db_uuid=manifest['authority_db_uuid'],
        )
        self.state = 'READY_NO_DISPATCH'

    def dispatch(self, *args, **kwargs):
        raise Invalid('CONTROLLER_CANNOT_DISPATCH')

    def _verify_lease(self):
        self.lease.verify(
            expected_role='controller',
            expected_session_id=self.manifest['session_id'],
            expected_db_uuid=self.manifest['authority_db_uuid'],
        )

    def _slot_empty(self):
        return not any(slot.path(self.workspace, k).exists() for k in ACTIVE_SLOT_FILES)

    def _issue_check(self, row, task, *, n=None, issue_id=None, count=0):
        a, b = Publisher._identity(row)
        need(a > 16 and (n is None or a == n) and (issue_id is None or b == issue_id), 'ISSUE_IDENTITY')
        need('pull_request' not in row and row['state'] == 'open' and row.get('user', {}).get('login') == LOGIN, 'ISSUE_AUTHOR_STATE')
        need(row['title'] == '[TASK] ' + task['task_id'] and row['body'] == '```agent-bridge-task\n' + dumps(task) + '\n```', 'ISSUE_CONTENT')
        need(type(row.get('comments')) is int and row['comments'] == count, 'ISSUE_COMMENTS')
        need(timestamp(self.plan['created_at']) <= timestamp(row['created_at']) <= timestamp(self.clock()), 'ISSUE_TIME')
        return a, b, row['created_at']

    def begin_step(self, step, *, fault_hook=None):
        """Publish exact Echo Issue and stage fixed slot under Controller lease."""
        self._verify_lease()
        now = self.clock()
        snap = self.store.check_startup_gate(now)
        need(snap['status'] == 'ACTIVE', 'SESSION_NOT_ACTIVE:' + snap['status'])
        need(step in ('A', 'B'), 'STEP_INVALID')
        idx = 'AB'.index(step)
        if idx == 1:
            need(snap['steps'][0]['phase'] == 'RELEASED', 'STEP_A_NOT_RELEASED')
        need(snap['steps'][idx]['phase'] == 'NEW', 'STEP_ALREADY_STARTED')
        need(self._slot_empty(), 'SLOT_NOT_CLEAN')
        self.t.require_get_budget(STEP_WORST_CASE_GET, 'STEP_GET_BUDGET_INSUFFICIENT')
        task = wire_task(self.plan, step)
        slot.validate(task, slot.config(self.workspace), timestamp(now))
        # Pinned repo identity GET
        self.t.request(
            'repo',
            validate=lambda r: need(
                type(r) is dict
                and r.get('id') == REPO_ID
                and r.get('full_name') == self.plan['repository']
                and r.get('private') is True,
                'REPO_IDENTITY',
            ),
        )
        prior = self.t.metered_get()
        if step == 'A':
            check_inventory(prior, self.plan)
        prior_ids = [Publisher._identity(x) for x in prior]
        idx = 'AB'.index(step)
        for row in prior:
            txt = row['title'] + '\n' + (row['body'] or '')
            need(
                all(s['task_id'] not in txt and s['nonce'] not in txt for s in self.plan['steps'][idx:]),
                'IDENTITY_COLLISION',
            )
        for a in rec.inventory(self.workspace, timestamp(now)):
            need(a['task_id'] != task['task_id'] and a['nonce'] != task['nonce'], 'ARCHIVE_REPLAY')
        self.t.require_get_budget(CREATE_READBACK_GET, 'READBACK_BUDGET')
        # Durable reservation BEFORE Issue POST
        self.store.transition_step(
            step,
            'NEW',
            'ISSUE_RESERVED',
            self.clock(),
            reservation={'kind': 'ISSUE_POST', 'step': step, 'task_id': task['task_id'], 'nonce': task['nonce']},
        )
        try:
            body = {'title': '[TASK] ' + task['task_id'], 'body': '```agent-bridge-task\n' + dumps(task) + '\n```'}
            def ack_check(r):
                n, i, _ = self._issue_check(r, task)
                need(all(n != x and i != y for x, y in prior_ids), 'ISSUE_REPLAY')
            ack = self.t.request('create', body=body, validate=ack_check)
            if fault_hook is not None:
                fault_hook('AFTER_ISSUE_POST_BEFORE_RECEIPT')
            n, i, created = self._issue_check(ack, task)
            rb = self.t.request('issue', issue=n, validate=lambda r: self._issue_check(r, task, n=n, issue_id=i, count=0))
            need(self._issue_check(rb, task, n=n, issue_id=i, count=0) == (n, i, created), 'ISSUE_READBACK')
            need(self.t.metered_get(n) == [], 'UNEXPECTED_COMMENT')
            self.store.transition_step(
                step,
                'ISSUE_RESERVED',
                'ISSUE_CONFIRMED',
                self.clock(),
                clear_reservation=True,
                updates={'issue': n, 'issue_id': i, 'issue_created_at': created},
            )
            # Stage slot under existing Controller lease (NO nested rec.lock call)
            self._verify_lease()
            slot.stage(self.workspace, n, task)
            self.store.transition_step(step, 'ISSUE_CONFIRMED', 'DISPATCH_ARMED', self.clock())
            return {'step': step, 'issue': n, 'issue_id': i, 'created_at': created}
        except BaseException:
            self.t.halt()
            self.store.halt('ISSUE_POST_UNCERTAIN_NO_RETRY', self.clock())
            raise

    def finish_step(self, step, *, fault_hook=None):
        """Publish result, confirm archive + RESULT_CONFIRMED BEFORE deletion,
        transition to SLOT_CLEARING, release slot, recheck empty inventory and
        archive hashes, then commit RELEASED.
        """
        self._verify_lease()
        now = self.clock()
        self.store.check_startup_gate(now)
        snap = self.store.snapshot()
        idx = 'AB'.index(step)
        row = snap['steps'][idx]
        need(row['phase'] == 'STOP_VERIFIED', 'STOP_NOT_VERIFIED')
        n, i = row['issue'], row['issue_id']
        task = wire_task(self.plan, step)
        claim = {'issue': n, 'task_id': task['task_id'], 'nonce': task['nonce']}
        need(not slot.path(self.workspace, slot.POST).exists(), 'PREVIOUS_POST_NO_RETRY')

        # Validate complete local slot + STOP lifecycle evidence before POST
        files = {k: rec.text_file(slot.path(self.workspace, k)) for k in rec.FILES if k != slot.POST}
        files[slot.POST] = dumps(claim)
        ev = {k: slot.read_json(slot.path(self.workspace, k)) for k in release.LIFE_FILES}
        c_out, t_out, r_out = release.validate_evidence(self.workspace, {'files': files}, ev, timestamp(now))
        need(c_out == claim and t_out == task, 'RESULT_SLOT_IDENTITY')
        need(timestamp(row['issue_created_at']) <= timestamp(r_out['completed_at']), 'RESULT_TIME')
        need(self.t.redactor.redact(r_out) == r_out, 'SENSITIVE_RESULT')
        body = ResultPublisher(None, self.t.redactor, {}, LOGIN).render(r_out)

        # Pre-POST remote check + readback budget check
        self.t.require_get_budget(2 + RESULT_READBACK_GET, 'READBACK_BUDGET')
        inv_rows = [x for x in self.t.metered_get() if x['number'] == n]
        need(len(inv_rows) == 1 and inv_rows[0]['id'] == i and inv_rows[0]['comments'] == 0, 'ISSUE_CHANGED')
        need(self.t.metered_get(n) == [], 'RESULT_EXISTS')

        # Durable reservation BEFORE result POST
        self.store.transition_step(
            step,
            'STOP_VERIFIED',
            'RESULT_POST_RESERVED',
            self.clock(),
            reservation={'kind': 'RESULT_POST', 'step': step, 'issue': n, 'task_id': task['task_id']},
        )
        try:
            self._verify_lease()
            slot.new_file(slot.path(self.workspace, slot.POST), files[slot.POST])
            def ack_check(c):
                need(
                    type(c) is dict
                    and type(c.get('id')) is int
                    and c['id'] > 0
                    and c.get('issue_url') == BASE + '/issues/' + str(n)
                    and c.get('user', {}).get('login') == LOGIN
                    and c.get('body') == body,
                    'COMMENT_ACK',
                )
                need(
                    c.get('created_at') == c.get('updated_at')
                    and timestamp(r_out['completed_at']) <= timestamp(c['created_at']) <= timestamp(self.clock()),
                    'COMMENT_TIME',
                )
            comment = self.t.request('result', issue=n, body={'body': body}, validate=ack_check)
            if fault_hook is not None:
                fault_hook('AFTER_RESULT_POST_BEFORE_RECEIPT')

            # Reconcile archive (release=False) via SAME metered transport
            record = rec.reconcile(self.workspace, self.t.metered_get, timestamp(self.clock()), release=False)
            need(record is not None and record['comment_id'] == comment['id'], 'ARCHIVE_COMMENT_MISMATCH')
            need(record['files'] == files, 'ARCHIVE_SNAPSHOT_CHANGED')
            ap = slot.path(self.workspace, f'{rec.ARCHIVE}/issue-{n}.json')
            archive_sha = hashlib.sha256(ap.read_bytes()).hexdigest()

            # Commit RESULT_CONFIRMED BEFORE any deletion
            self.store.transition_step(
                step,
                'RESULT_POST_RESERVED',
                'RESULT_CONFIRMED',
                self.clock(),
                clear_reservation=True,
                updates={
                    'comment_id': comment['id'],
                    'comment_created_at': comment['created_at'],
                    'archive_sha256': archive_sha,
                },
            )
            if fault_hook is not None:
                fault_hook('AFTER_RESULT_CONFIRMED_BEFORE_CLEANUP')

            # Transition to SLOT_CLEARING BEFORE deleting slot files
            self.store.transition_step(
                step,
                'RESULT_CONFIRMED',
                'SLOT_CLEARING',
                self.clock(),
                reservation={'kind': 'SLOT_CLEARING', 'step': step, 'issue': n},
            )
            # Detect late writes / tampering before release
            need(all(rec.text_file(slot.path(self.workspace, k)) == v for k, v in files.items()), 'LATE_WRITE_DETECTED')
            need(all(slot.read_json(slot.path(self.workspace, k)) == v for k, v in ev.items()), 'LATE_LIFECYCLE_WRITE_DETECTED')

            # Legacy release under SAME metered transport & SAME Controller lease
            self._verify_lease()
            stored = release.release(self.workspace, self.t.metered_get, timestamp(self.clock()), n, comment['id'])
            need(stored['evidence'] == ev, 'LIFECYCLE_ARCHIVE_MISMATCH')

            if fault_hook is not None:
                fault_hook('AFTER_CLEANUP_BEFORE_RELEASE_COMMIT')

            # Recheck exact inventory is empty AND archive hashes unchanged before committing RELEASED
            need(self._slot_empty(), 'SLOT_NOT_EMPTY_AFTER_RELEASE')
            lp = slot.path(self.workspace, f'{rec.ARCHIVE}/lifecycle-{n}.json')
            need(ap.is_file() and hashlib.sha256(ap.read_bytes()).hexdigest() == archive_sha, 'ARCHIVE_TAMPERED')
            lifecycle_sha = hashlib.sha256(lp.read_bytes()).hexdigest()
            self.store.transition_step(
                step,
                'SLOT_CLEARING',
                'RELEASED',
                self.clock(),
                clear_reservation=True,
                updates={
                    'lifecycle_archive_sha256': lifecycle_sha,
                    'released_at': self.clock(),
                },
            )
            return {
                'step': step,
                'issue': n,
                'comment_id': comment['id'],
                'archive_sha256': archive_sha,
                'lifecycle_archive_sha256': lifecycle_sha,
            }
        except BaseException:
            self.t.halt()
            self.store.halt('RESULT_OR_RELEASE_UNCERTAIN_NO_RETRY', self.clock())
            raise
