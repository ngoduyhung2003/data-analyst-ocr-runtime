"""AB84D Unified Fail-Closed LIVE Candidate — R02 (READY-only, NOT a LIVE deployment).

Closes Independent Re-audit R01 findings P01-P03 while preserving all R01/V1 fixes:
- P01 (residual R03/F02/F08): AuthorityStore.transition_step enforces typed,
  identity-bound, durable evidence & filesystem/receipt validation inside every
  mutation gate (not just key names or legal edge names). Direct legal-edge
  chains with fake evidence or missing journal/slot/archive fail closed.
- P02 (residual R05/F06): Active POST reservations bind exact kind, step, task,
  nonce, target issue and body digest, with durable once-only consumption
  (`consume_post_reservation`) BEFORE ScriptedWire.exchange and mandatory
  receipt validation (`record_post_receipt`). Repeated POST on the same
  reservation fails BEFORE exchange even while still ISSUE_RESERVED.
- P03 (F01/F09 readiness scope): Clearly separates transient diagnostic
  (`--mode=ready-diagnostic`, `READY_DIAGNOSTIC_ONLY`, `lease_held=False`) from
  bounded sustained READY-only handshake (`--mode=ready-handshake`, holds real
  role lease throughout READY interval with zero network/dispatch and controlled
  exit). Platform Sidecar integration remains disabled/pending.
"""
import argparse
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
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request

from plan_protocol import (
    REPO, Invalid, need, fields, match, timestamp, canonical, digest, load,
)
from live_plan_proposal import validate_proposal, SOURCE_HASHES, LIMITS
from live_boundary_contract import AttemptJournal, ScriptedWire, route, CAPS
from admitted_loopback_wire import AdmittedLoopbackWire
from operational_https_transport import OperationalHTTPSWire
from operational_authority import OperationalAuthorityBundle, verify_operational_authority_bundle
from operational_dispatch import OperationalDispatchAdapter
from live_read_preflight import BASE, LOGIN, MAX_BYTES, strict_json
from github_publisher import Publisher
from owner_review import check_inventory
from operational_inventory_baseline import (
    OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE,
    check_operational_inventory,
)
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
REHEARSAL_BOUNDED_MODE = 'REHEARSAL_BOUNDED_ONLY'


def _is_live_session_state(state_obj) -> bool:
    permit = (state_obj or {}).get('permit') or {}
    return permit.get('mode') == LIVE_BOUNDED_MODE or permit.get('live_authorized') is True
CANDIDATE_MANIFEST_MODE = 'UNIFIED_LIVE_CANDIDATE_READY'
REPO_ID = 1476547815

# Measured mock GET path per step (unchanged: 24 GET total for A + B):
STEP_WORST_CASE_GET = 12
CREATE_READBACK_GET = 2
RESULT_READBACK_GET = 6

PROPOSED_CEILINGS = {
    'max_echo': 2,
    'max_dispatch': 2,
    'max_get': CAPS['GET'],                    # 32
    'max_issue_post': CAPS['ISSUE_POST'],      # 2
    'max_comment_post': CAPS['COMMENT_POST'],  # 2
    'max_uncertain_retry': 0,
    'max_duration_seconds': 7200,              # 2h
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

RESTART_INCOMPLETE_PHASES = frozenset(p for p in STEP_PHASES if p not in ('NEW', 'RELEASED'))

IN_SESSION_BLOCKING_PHASES = frozenset({
    'ISSUE_RESERVED',
    'ISSUE_UNCERTAIN',
    'DISPATCH_RESERVED',
    'DISPATCH_UNCERTAIN',
    'RESULT_POST_RESERVED',
    'RESULT_POST_UNCERTAIN',
    'SLOT_CLEARING',
})

LEGAL_TRANSITIONS = {
    ('NEW', 'ISSUE_RESERVED'): {
        'role': 'controller', 'req_res': 'ISSUE_POST', 'clear_res': False, 'req_keys': frozenset(),
    },
    ('ISSUE_RESERVED', 'ISSUE_CONFIRMED'): {
        'role': 'controller', 'req_res': None, 'clear_res': True,
        'req_keys': frozenset({'issue', 'issue_id', 'issue_created_at'}),
    },
    ('ISSUE_CONFIRMED', 'DISPATCH_ARMED'): {
        'role': 'controller', 'req_res': None, 'clear_res': False, 'req_keys': frozenset(),
    },
    ('DISPATCH_ARMED', 'DISPATCH_RESERVED'): {
        'role': 'watcher', 'req_res': 'DISPATCH', 'clear_res': False, 'req_keys': frozenset(),
    },
    ('DISPATCH_RESERVED', 'DISPATCH_CONFIRMED'): {
        'role': 'watcher', 'req_res': None, 'clear_res': True,
        'req_keys': frozenset({'dispatch_confirmed_at'}),
    },
    ('DISPATCH_CONFIRMED', 'STOP_VERIFIED'): {
        'role': 'watcher', 'req_res': None, 'clear_res': False,
        'req_keys': frozenset({'stop_evidence_sha256', 'result_sha256'}),
    },
    ('STOP_VERIFIED', 'RESULT_POST_RESERVED'): {
        'role': 'controller', 'req_res': 'RESULT_POST', 'clear_res': False, 'req_keys': frozenset(),
    },
    ('RESULT_POST_RESERVED', 'RESULT_CONFIRMED'): {
        'role': 'controller', 'req_res': None, 'clear_res': True,
        'req_keys': frozenset({'comment_id', 'comment_created_at', 'archive_sha256'}),
    },
    ('RESULT_CONFIRMED', 'SLOT_CLEARING'): {
        'role': 'controller', 'req_res': 'SLOT_CLEARING', 'clear_res': False, 'req_keys': frozenset(),
    },
    ('SLOT_CLEARING', 'RELEASED'): {
        'role': 'controller', 'req_res': None, 'clear_res': True,
        'req_keys': frozenset({'lifecycle_archive_sha256', 'released_at'}),
    },
}

PERMIT_REQUIRED_FIELDS = (
    'mode permit_id plan_sha256 candidate_sha256 repository repository_id '
    'authority_db_uuid session_id controller_role_id watcher_role_id '
    'issued_at confirmed_at expires_at ceilings consent_proof_sha256 live_authorized'
)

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


def canonical_role_lock_path(workspace, role):
    """Return the exact canonical original lock path for the given role (R04)."""
    need(role in ('controller', 'watcher'), 'LEASE_ROLE_INVALID')
    ws = _canonical_abs_path(workspace, must_exist=True, is_dir=True)
    rel = LOCKS[0 if role == 'controller' else 1]
    return _canonical_abs_path(ws / rel, must_exist=True, is_dir=False)


def _expected_issue_body(task):
    return {'title': '[TASK] ' + task['task_id'], 'body': '```agent-bridge-task\n' + dumps(task) + '\n```'}


def _issue_receipt_digest(step, issue, issue_id, issue_created_at, task_id, nonce):
    return digest({
        'kind': 'create',
        'step': step,
        'issue': issue,
        'issue_id': issue_id,
        'issue_created_at': issue_created_at,
        'task_id': task_id,
        'nonce': nonce,
    })


def _result_receipt_digest(step, issue, comment_id, comment_created_at, body_sha256):
    return digest({
        'kind': 'result',
        'step': step,
        'issue': issue,
        'comment_id': comment_id,
        'comment_created_at': comment_created_at,
        'body_sha256': body_sha256,
    })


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


def check_watcher_context(root, project_dir, *, env=None, which=shutil.which, expected_sidecar_id=None):
    ws = _canonical_abs_path(root, must_exist=True, is_dir=True)
    pdir = _canonical_abs_path(project_dir, must_exist=True, is_dir=True)
    env = os.environ if env is None else env
    required_keys = ('ANTIGRAVITY_PROJECT_ID', 'ANTIGRAVITY_LS_ADDRESS', 'ANTIGRAVITY_CSRF_TOKEN')
    need(all(bool(env.get(k)) for k in required_keys), 'SIDECAR_CONTEXT_MISSING')
    verifier.SIDECAR = expected_sidecar_id if expected_sidecar_id is not None else slot.SIDECAR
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
# R04 / F04 / F05: Canonical Live Role Leases & One-Sided Dual -> Role Handoff
# ---------------------------------------------------------------------------
class LiveRoleLease:
    def __init__(self, lock_path, role, session_id, db_uuid, store):
        need(role in ('controller', 'watcher'), 'LEASE_ROLE_INVALID')
        need(isinstance(store, AuthorityStore), 'LEASE_STORE_REQUIRED')
        expected_lock = canonical_role_lock_path(store.workspace, role)
        actual_lock = _canonical_abs_path(lock_path, must_exist=True, is_dir=False)
        need(actual_lock == expected_lock, 'LEASE_LOCK_PATH_MISMATCH')
        need(session_id == store.manifest['session_id'], 'LEASE_SESSION_MISMATCH')
        need(db_uuid == store.manifest['authority_db_uuid'], 'LEASE_DB_MISMATCH')
        self.lock_path = actual_lock
        self.role = role
        self.role_id = store.manifest['controller_role_id' if role == 'controller' else 'watcher_role_id']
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
            self._store.record_lease(self.role, self.lease_id, self.role_id, self.pid, active=True)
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

    def verify(self, *, expected_role, expected_store):
        need(isinstance(expected_store, AuthorityStore), 'LEASE_STORE_REQUIRED')
        need(self._store is expected_store, 'LEASE_STORE_MISMATCH')
        need(self._active, 'LEASE_INACTIVE')
        need(self._fh is not None and not self._fh.closed, 'LEASE_HANDLE_CLOSED')
        need(os.getpid() == self.pid, 'LEASE_PID_MISMATCH')
        need(self.role == expected_role, 'LEASE_ROLE_MISMATCH')
        need(self.session_id == expected_store.manifest['session_id'], 'LEASE_SESSION_MISMATCH')
        need(self.db_uuid == expected_store.manifest['authority_db_uuid'], 'LEASE_DB_MISMATCH')
        expected_lock = canonical_role_lock_path(expected_store.workspace, expected_role)
        need(self.lock_path == expected_lock, 'LEASE_LOCK_PATH_MISMATCH')
        need(not self.lock_path.is_symlink() and os.path.samestat(self._stat, self.lock_path.stat()), 'LOCK_REPLACED')
        rec_lease = expected_store.get_lease(self.role)
        need(
            rec_lease is not None
            and rec_lease['lease_id'] == self.lease_id
            and rec_lease['role_id'] == self.role_id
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
            try:
                self._store.record_lease(self.role, self.lease_id, self.role_id, self.pid, active=False)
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
    def __init__(self, workspace, session_id, db_uuid, store):
        need(isinstance(store, AuthorityStore), 'LEASE_STORE_REQUIRED')
        self.workspace = _canonical_abs_path(workspace, must_exist=True, is_dir=True)
        self.store = store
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
        self.controller_lease.verify(expected_role='controller', expected_store=self.store)
        self.watcher_lease.verify(expected_role='watcher', expected_store=self.store)
        self.watcher_lease.release()
        self.watcher_handed_over = True
        self.controller_lease.verify(expected_role='controller', expected_store=self.store)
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
# R02 / F03: Independent Anchor, Explicit Rehearsal vs LIVE_BOUNDED Consent
# ---------------------------------------------------------------------------
class IndependentAnchor:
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


def _build_challenge(*, mode, permit_id, manifest, plan, issued_at, challenge_ttl_seconds=120):
    need(mode in (LIVE_BOUNDED_MODE, REHEARSAL_BOUNDED_MODE), 'CONSENT_MODE_INVALID')
    need(1 <= challenge_ttl_seconds <= 300, 'CHALLENGE_TTL_INVALID')
    need(isinstance(permit_id, str) and re.fullmatch(r'PRM-[A-Z0-9]{12,32}', permit_id), 'PERMIT_ID_INVALID')
    validate_session_manifest(manifest, plan=plan)
    start = timestamp(issued_at)
    ch_exp = (start + dt.timedelta(seconds=challenge_ttl_seconds)).strftime('%Y-%m-%dT%H:%M:%SZ')
    nonce = secrets.token_hex(8).upper()
    prefix = 'APPROVE LIVE_BOUNDED' if mode == LIVE_BOUNDED_MODE else 'APPROVE REHEARSAL_BOUNDED_ONLY'
    phrase = (
        f'{prefix} {permit_id} {manifest["plan_sha256"][:16].upper()} '
        f'{manifest["candidate_sha256"][:16].upper()} {nonce}'
    )
    return {
        'mode': mode,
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


def build_live_bounded_challenge(*, permit_id, manifest, plan, issued_at, challenge_ttl_seconds=120):
    return _build_challenge(
        mode=LIVE_BOUNDED_MODE, permit_id=permit_id, manifest=manifest,
        plan=plan, issued_at=issued_at, challenge_ttl_seconds=challenge_ttl_seconds,
    )


def build_rehearsal_bounded_challenge(*, permit_id, manifest, plan, issued_at, challenge_ttl_seconds=120):
    return _build_challenge(
        mode=REHEARSAL_BOUNDED_MODE, permit_id=permit_id, manifest=manifest,
        plan=plan, issued_at=issued_at, challenge_ttl_seconds=challenge_ttl_seconds,
    )


def _validate_consent_common(challenge_obj, response_text, manifest, plan, now, expected_mode, source_kind):
    for env_key in ('AB84D_AUTO_APPROVE', 'AB84D_LIVE_CONSENT', 'AB84D_PERMIT_IMPORT'):
        need(not os.environ.get(env_key), 'LIVE_CONSENT_ENV_FORBIDDEN')
    validate_session_manifest(manifest, plan=plan)
    need(challenge_obj.get('mode') == expected_mode, 'CONSENT_MODE_MISMATCH')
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
    proof = digest({
        'mode': expected_mode,
        'permit_id': challenge_obj['permit_id'],
        'phrase_sha256': digest(challenge_obj['phrase']),
        'confirmed_at': now,
        'source_kind': source_kind,
    })
    return {
        'mode': expected_mode,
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
        'consent_proof_sha256': proof,
        'live_authorized': expected_mode == LIVE_BOUNDED_MODE,
    }


def verify_live_bounded_consent(
    *,
    challenge_obj,
    response_text,
    manifest,
    plan,
    now,
    source_kind,
    account_checker=None,
    allow_live_issuance=False,
):
    need(allow_live_issuance is True, 'LIVE_PERMIT_ISSUANCE_DISABLED')
    need(source_kind == 'WINDOWS_FOREGROUND_CONSOLE', 'LIVE_CONSENT_SOURCE_FORBIDDEN')
    verify_windows_interactive_console(account_checker=account_checker)
    return _validate_consent_common(
        challenge_obj, response_text, manifest, plan, now, LIVE_BOUNDED_MODE, source_kind
    )


def verify_rehearsal_bounded_consent(*, challenge_obj, response_text, manifest, plan, now):
    return _validate_consent_common(
        challenge_obj, response_text, manifest, plan, now, REHEARSAL_BOUNDED_MODE, 'OFFLINE_REHEARSAL_ONLY'
    )


# ---------------------------------------------------------------------------
# P01 / P02 / R01 / R02 / R03: Durable Monotonic AuthorityStore
# ---------------------------------------------------------------------------
class AuthorityStore:
    """Durable SQLite session/step/reservation store with strict inside-gate
    evidence validation (P01) and once-only POST reservation consumption (P02).
    Note: Cooperative local store; does not defend against same-user OS code
    or raw database tampering.
    """

    def __init__(self, manifest, plan, *, anchor=None):
        ws, dbp = validate_session_manifest(manifest, plan=plan)
        self.manifest = copy.deepcopy(manifest)
        self.plan = copy.deepcopy(plan)
        self.workspace = ws
        self.path = dbp
        self.anchor = anchor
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
                'controller_role_id': manifest['controller_role_id'],
                'watcher_role_id': manifest['watcher_role_id'],
                'journal_path': None,
                'used_journal_seqs': [],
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
        need(s['controller_role_id'] == self.manifest['controller_role_id'], 'ROLE_ID_MISMATCH')
        need(s['watcher_role_id'] == self.manifest['watcher_role_id'], 'ROLE_ID_MISMATCH')
        need(s['status'] in SESSION_STATES, 'SESSION_STATE_INVALID')
        return s

    def _save(self, c, s):
        need(c.execute('UPDATE meta SET record=? WHERE id=1', (canonical(s),)).rowcount == 1, 'AUTHORITY_RECORD_MISSING')

    def snapshot(self):
        with self.tx() as c:
            return copy.deepcopy(self._read(c))

    def bind_journal_path(self, journal_path):
        jp = str(_canonical_abs_path(journal_path, must_exist=True, is_dir=False))
        with self.tx() as c:
            s = self._read(c)
            if s['journal_path'] is None:
                s['journal_path'] = jp
                self._save(c, s)
            else:
                need(s['journal_path'] == jp, 'JOURNAL_REPLACED_FORBIDDEN')

    def record_lease(self, role, lease_id, role_id, pid, *, active):
        need(role in ('controller', 'watcher'), 'LEASE_ROLE_INVALID')
        with self.tx() as c:
            s = self._read(c)
            expected_rid = s['controller_role_id' if role == 'controller' else 'watcher_role_id']
            need(role_id == expected_rid, 'LEASE_ROLE_ID_MISMATCH')
            s['leases'][role] = {
                'lease_id': lease_id, 'role_id': role_id, 'pid': pid, 'active': bool(active),
            }
            self._save(c, s)

    def get_lease(self, role):
        with self.tx() as c:
            return copy.deepcopy(self._read(c)['leases'].get(role))

    def activate_permit(self, permit, now, *, allow_rehearsal=False, authority_bundle=None, allow_fixture_origin=False):
        fields(permit, PERMIT_REQUIRED_FIELDS)
        if allow_rehearsal:
            need(permit['mode'] == REHEARSAL_BOUNDED_MODE and permit['live_authorized'] is False, 'REHEARSAL_PERMIT_MODE_REQUIRED')
        else:
            need(permit['mode'] == LIVE_BOUNDED_MODE and permit['live_authorized'] is True, 'LIVE_PERMIT_MODE_REQUIRED')
            need(self.anchor is not None, 'LIVE_ANCHOR_REQUIRED')
            if authority_bundle is None:
                raise Invalid('LIVE_PERMIT_ISSUANCE_DISABLED')
            verify_operational_authority_bundle(
                authority_bundle,
                anchor=self.anchor,
                manifest=self.manifest,
                plan=self.plan,
                permit=permit,
                now=now,
                allow_fixture_origin=allow_fixture_origin,
            )
        need(isinstance(permit['permit_id'], str) and re.fullmatch(r'PRM-[A-Z0-9]{12,32}', permit['permit_id']), 'PERMIT_ID_INVALID')
        need(match(permit['consent_proof_sha256'], r'[a-f0-9]{64}'), 'CONSENT_PROOF_INVALID')
        need(permit['repository'] == REPO and permit['repository_id'] == REPO_ID, 'PERMIT_REPO_MISMATCH')
        need(permit['ceilings'] == PROPOSED_CEILINGS, 'PERMIT_CEILINGS_MISMATCH')
        t_iss, t_conf, t_now, t_exp = (
            timestamp(permit['issued_at']), timestamp(permit['confirmed_at']),
            timestamp(now), timestamp(permit['expires_at']),
        )
        need(t_iss <= t_conf <= t_now, 'PERMIT_CLOCK_ORDER')
        need(t_now + dt.timedelta(seconds=30) < t_exp and t_exp == timestamp(self.plan['expires_at']), 'PERMIT_EXPIRY_MISMATCH')
        with self.tx() as c:
            s = self._read(c)
            need(s['status'] == 'READY_NO_DISPATCH', 'SESSION_TERMINAL_NO_REACTIVATE')
            need(s['permit'] is None, 'PERMIT_ALREADY_BOUND')
            need(t_now >= timestamp(s['clock']), 'CLOCK_ROLLBACK')
            need(permit['authority_db_uuid'] == s['db_uuid'], 'PERMIT_DB_MISMATCH')
            need(permit['session_id'] == s['session_id'], 'PERMIT_SESSION_MISMATCH')
            need(permit['plan_sha256'] == s['plan_sha256'], 'PERMIT_PLAN_MISMATCH')
            need(permit['candidate_sha256'] == s['candidate_sha256'], 'PERMIT_MANIFEST_MISMATCH')
            need(permit['controller_role_id'] == s['controller_role_id'], 'PERMIT_ROLE_MISMATCH')
            need(permit['watcher_role_id'] == s['watcher_role_id'], 'PERMIT_ROLE_MISMATCH')
            if not allow_rehearsal:
                for req_role in ('controller', 'watcher'):
                    rl = s['leases'].get(req_role)
                    need(isinstance(rl, dict) and rl.get('active') is True, 'LIVE_PERMIT_ACTIVE_LEASES_REQUIRED')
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

    def check_restart_admission_gate(self, now):
        halted_now = False
        terminal_state = None
        permit_info = None
        with self.tx() as c:
            s = self._read(c)
            need(timestamp(now) >= timestamp(s['clock']), 'CLOCK_ROLLBACK')
            if s['status'] in TERMINAL_SESSION_STATES:
                terminal_state = s['status']
            else:
                incomplete = [x for x in s['steps'] if x['phase'] in RESTART_INCOMPLETE_PHASES]
                if s['active_reservation'] is not None or incomplete:
                    s['status'] = 'HALT_RECONCILE_REQUIRED'
                    s['halt_reason'] = 'INTERRUPTED_ACTIVE_STEP_AFTER_RESTART'
                    s['clock'] = now
                    self._save(c, s)
                    halted_now = True
                    if s['permit'] is not None:
                        permit_info = (
                            s['permit']['permit_id'], s['db_uuid'], s['session_id'],
                            s['plan_sha256'], s['candidate_sha256'],
                        )
                else:
                    return copy.deepcopy(s)
        if terminal_state is not None:
            raise Invalid(terminal_state)
        if halted_now:
            if self.anchor is not None and permit_info is not None:
                pid, dbu, sid, ph, ch = permit_info
                self.anchor.verify_and_advance(
                    permit_id=pid, db_uuid=dbu, session_id=sid,
                    plan_sha256=ph, candidate_sha256=ch,
                    clock=now, new_status='HALT_RECONCILE_REQUIRED',
                )
            raise Invalid('HALT_RECONCILE_REQUIRED')

    check_startup_gate = check_restart_admission_gate

    def check_in_session_gate(self, now):
        with self.tx() as c:
            s = self._read(c)
            need(timestamp(now) >= timestamp(s['clock']), 'CLOCK_ROLLBACK')
            if s['status'] in TERMINAL_SESSION_STATES:
                raise Invalid(s['status'])
            need(
                s['active_reservation'] is None
                and not any(x['phase'] in IN_SESSION_BLOCKING_PHASES for x in s['steps']),
                'HALT_RECONCILE_REQUIRED',
            )
            return copy.deepcopy(s)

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

    # ------------------------------------------------------------------
    # P02: Atomic Once-Only POST Consumption & Mandatory Receipt Recording
    # ------------------------------------------------------------------
    def verify_get_allowed(self, kind, now, *, lease):
        need(kind in ('repo', 'inventory', 'issue', 'comments'), 'GET_KIND_INVALID')
        need(isinstance(lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
        lease.verify(expected_role='controller', expected_store=self)
        with self.tx() as c:
            s = self._require_active(c, now)
            self._save(c, s)
            return True

    def consume_post_reservation(self, kind, issue, body, now, *, lease):
        """Durably consume active POST reservation ONCE before ScriptedWire.exchange (P02).
        Verifies exact kind, target issue, and canonical body digest. A second
        POST on the same reservation fails closed with RESERVATION_ALREADY_CONSUMED
        BEFORE any wire exchange occurs.
        """
        need(kind in ('create', 'result'), 'POST_KIND_INVALID')
        need(isinstance(body, dict), 'POST_BODY_TYPE')
        need(isinstance(lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
        lease.verify(expected_role='controller', expected_store=self)
        expected_res_kind = 'ISSUE_POST' if kind == 'create' else 'RESULT_POST'
        expected_phase = 'ISSUE_RESERVED' if kind == 'create' else 'RESULT_POST_RESERVED'
        body_sha = digest(body)
        with self.tx() as c:
            s = self._require_active(c, now)
            res = s['active_reservation']
            need(isinstance(res, dict) and res.get('kind') == expected_res_kind, 'TRANSPORT_OP_NOT_RESERVED')
            step = res.get('step')
            need(step in ('A', 'B'), 'RESERVATION_STEP_INVALID')
            row = s['steps']['AB'.index(step)]
            need(row['phase'] == expected_phase, 'RESERVATION_PHASE_MISMATCH')
            need(res.get('consumed') is False, 'RESERVATION_ALREADY_CONSUMED')
            need(res.get('target_issue') == issue, 'RESERVATION_TARGET_MISMATCH')
            need(res.get('body_sha256') == body_sha, 'RESERVATION_BODY_MISMATCH')
            # Durable once-only consumption BEFORE exchange (never reset on error)
            res['consumed'] = True
            res['consumed_at'] = now
            self._save(c, s)
            return copy.deepcopy(res)

    def _verify_journal_attempt(self, journal_path, seq, *, expected_bucket, expected_method, expected_url, expected_body_bytes, expected_resp_hash):
        """Query the pinned AttemptJournal directly to verify a CONFIRMED HTTP
        attempt matches exact bucket, request_hash and response_hash (Q01).
        """
        need(journal_path is not None and Path(journal_path).is_file() and not Path(journal_path).is_symlink(), 'JOURNAL_NOT_BOUND')
        need(type(seq) is int and seq > 0, 'JOURNAL_SEQ_INVALID')
        expected_req_hash = digest({
            'method': expected_method,
            'url': expected_url,
            'body': expected_body_bytes.hex() if expected_body_bytes is not None else None,
        })
        jc = sqlite3.connect(Path(journal_path).as_uri() + '?mode=ro', uri=True, timeout=2, isolation_level=None)
        try:
            row = jc.execute(
                'SELECT bucket, request_hash, state, response_hash FROM attempts WHERE seq=?',
                (seq,),
            ).fetchone()
        finally:
            jc.close()
        need(row is not None, 'JOURNAL_ATTEMPT_MISSING')
        bucket, req_hash, state, resp_hash = row
        need(bucket == expected_bucket, 'JOURNAL_BUCKET_MISMATCH')
        need(state == 'CONFIRMED', 'JOURNAL_ATTEMPT_NOT_CONFIRMED')
        need(req_hash == expected_req_hash, 'JOURNAL_REQUEST_HASH_MISMATCH')
        need(resp_hash == expected_resp_hash, 'JOURNAL_RESPONSE_HASH_MISMATCH')
        return True

    def record_post_receipt(self, kind, obj, now, *, lease, journal_seq):
        """Mandatory journal-bound post-exchange receipt validation (P02/Q01).
        Verifies a real CONFIRMED AttemptJournal entry exists for `journal_seq`
        with matching bucket, request_hash and response_hash; rejects reused seqs.
        """
        need(kind in ('create', 'result'), 'POST_KIND_INVALID')
        need(isinstance(obj, dict), 'RECEIPT_TYPE')
        need(type(journal_seq) is int and journal_seq > 0, 'JOURNAL_SEQ_REQUIRED')
        need(isinstance(lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
        lease.verify(expected_role='controller', expected_store=self)
        expected_res_kind = 'ISSUE_POST' if kind == 'create' else 'RESULT_POST'
        expected_bucket = 'ISSUE_POST' if kind == 'create' else 'COMMENT_POST'
        with self.tx() as c:
            s = self._require_active(c, now)
            res = s['active_reservation']
            need(isinstance(res, dict) and res.get('kind') == expected_res_kind and res.get('consumed') is True, 'RECEIPT_NO_CONSUMED_RESERVATION')
            need(res.get('receipt_sha256') is None, 'RECEIPT_ALREADY_RECORDED')
            used = s.setdefault('used_journal_seqs', [])
            need(journal_seq not in used, 'JOURNAL_SEQ_REUSED')
            step = res['step']
            task = wire_task(self.plan, step)
            resp_hash = digest({'status': 201, 'data': obj, 'link': ''})
            if kind == 'create':
                n, iid = Publisher._identity(obj)
                min_issue = OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE if _is_live_session_state(s) else 16
                need(n > min_issue and 'pull_request' not in obj and obj.get('state') == 'open' and obj.get('user', {}).get('login') == LOGIN, 'RECEIPT_ISSUE_POLICY')
                exp = _expected_issue_body(task)
                need(obj.get('title') == exp['title'] and obj.get('body') == exp['body'], 'RECEIPT_ISSUE_BODY_MISMATCH')
                need(timestamp(self.plan['created_at']) <= timestamp(obj['created_at']) <= timestamp(now), 'RECEIPT_ISSUE_TIME')
                if step == 'B':
                    prev = s['steps'][0]
                    need(n > prev['issue'] and iid != prev['issue_id'], 'RECEIPT_ISSUE_REPLAY')
                _, exp_url = route('create')
                self._verify_journal_attempt(
                    s['journal_path'], journal_seq,
                    expected_bucket=expected_bucket, expected_method='POST',
                    expected_url=exp_url, expected_body_bytes=canonical(exp),
                    expected_resp_hash=resp_hash,
                )
                r_sha = _issue_receipt_digest(step, n, iid, obj['created_at'], task['task_id'], task['nonce'])
                res['post_issue'] = n
                res['post_issue_id'] = iid
                res['post_created_at'] = obj['created_at']
            else:
                target_n = res['target_issue']
                cid = obj.get('id')
                need(type(cid) is int and cid > 0 and obj.get('issue_url') == BASE + '/issues/' + str(target_n), 'RECEIPT_COMMENT_TARGET')
                need(obj.get('user', {}).get('login') == LOGIN and isinstance(obj.get('body'), str), 'RECEIPT_COMMENT_AUTHOR')
                post_body = {'body': obj['body']}
                need(digest(post_body) == res['body_sha256'], 'RECEIPT_COMMENT_BODY_MISMATCH')
                need(obj.get('created_at') == obj.get('updated_at'), 'RECEIPT_COMMENT_EDITED')
                timestamp(obj['created_at'])
                _, exp_url = route('result', issue=target_n)
                self._verify_journal_attempt(
                    s['journal_path'], journal_seq,
                    expected_bucket=expected_bucket, expected_method='POST',
                    expected_url=exp_url, expected_body_bytes=canonical(post_body),
                    expected_resp_hash=resp_hash,
                )
                r_sha = _result_receipt_digest(step, target_n, cid, obj['created_at'], res['body_sha256'])
                res['post_comment_id'] = cid
                res['post_created_at'] = obj['created_at']
            res['receipt_sha256'] = r_sha
            res['post_journal_seq'] = journal_seq
            res['post_response_hash'] = resp_hash
            used.append(journal_seq)
            self._save(c, s)
            return r_sha

    def record_readback_receipt(self, kind, obj, now, *, lease, journal_seq, issue):
        """Mandatory journal-bound post-write readback validation (Q01).
        Requires a CONFIRMED GET AttemptJournal entry with seq > post_journal_seq
        whose response matches the committed POST receipt.
        """
        need(kind in ('issue', 'comments'), 'READBACK_KIND_INVALID')
        need(type(journal_seq) is int and journal_seq > 0, 'JOURNAL_SEQ_REQUIRED')
        need(isinstance(lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
        lease.verify(expected_role='controller', expected_store=self)
        with self.tx() as c:
            s = self._require_active(c, now)
            res = s['active_reservation']
            need(isinstance(res, dict) and res.get('consumed') is True and type(res.get('post_journal_seq')) is int, 'READBACK_NO_POST_RECEIPT')
            need(journal_seq > res['post_journal_seq'], 'READBACK_BEFORE_POST')
            used = s.setdefault('used_journal_seqs', [])
            need(journal_seq not in used, 'JOURNAL_SEQ_REUSED')
            resp_hash = digest({'status': 200, 'data': obj, 'link': ''})
            if res['kind'] == 'ISSUE_POST':
                need(kind == 'issue' and issue == res['post_issue'], 'READBACK_TARGET_MISMATCH')
                task = wire_task(self.plan, res['step'])
                exp = _expected_issue_body(task)
                n, iid = Publisher._identity(obj)
                need(
                    n == res['post_issue'] and iid == res['post_issue_id']
                    and obj.get('created_at') == res['post_created_at']
                    and obj.get('title') == exp['title'] and obj.get('body') == exp['body']
                    and obj.get('comments') == 0 and obj.get('state') == 'open',
                    'READBACK_ISSUE_MISMATCH',
                )
                _, exp_url = route('issue', issue=issue)
            elif res['kind'] == 'RESULT_POST':
                need(kind == 'comments' and issue == res['target_issue'], 'READBACK_TARGET_MISMATCH')
                need(isinstance(obj, list) and len(obj) == 1 and isinstance(obj[0], dict), 'READBACK_COMMENT_COUNT')
                c0 = obj[0]
                need(
                    c0.get('id') == res['post_comment_id']
                    and c0.get('created_at') == res['post_created_at']
                    and c0.get('issue_url') == BASE + '/issues/' + str(issue)
                    and digest({'body': c0.get('body', '')}) == res['body_sha256'],
                    'READBACK_COMMENT_MISMATCH',
                )
                _, exp_url = route('comments', issue=issue, page=1)
            else:
                raise Invalid('READBACK_UNEXPECTED_RESERVATION')
            self._verify_journal_attempt(
                s['journal_path'], journal_seq,
                expected_bucket='GET', expected_method='GET',
                expected_url=exp_url, expected_body_bytes=None,
                expected_resp_hash=resp_hash,
            )
            res['readback_journal_seq'] = journal_seq
            res['readback_response_hash'] = resp_hash
            used.append(journal_seq)
            self._save(c, s)
            return resp_hash

    def halt(self, reason, now):
        with self.tx() as c:
            s = self._read(c)
            if s['status'] not in ('REVOKED', 'COMPLETE'):
                if s['status'] != 'HALT_RECONCILE_REQUIRED' or not s.get('halt_reason'):
                    s['halt_reason'] = redact_text(reason)
                s['status'] = 'HALT_RECONCILE_REQUIRED'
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

    # ------------------------------------------------------------------
    # P01: Deep Evidence & Reservation Validation Inside Mutation Gate
    # ------------------------------------------------------------------
    def _validate_edge_evidence(self, s, step, edge, row, now, reservation, upd):
        task = wire_task(self.plan, step)
        ws = self.workspace

        if edge == ('NEW', 'ISSUE_RESERVED'):
            need(s['journal_path'] is not None and Path(s['journal_path']).is_file(), 'JOURNAL_NOT_BOUND')
            need(not any(slot.path(ws, k).exists() for k in ACTIVE_SLOT_FILES), 'SLOT_NOT_CLEAN')
            exp_body_sha = digest(_expected_issue_body(task))
            need(
                reservation.get('task_id') == task['task_id']
                and reservation.get('nonce') == task['nonce']
                and reservation.get('target_issue') is None
                and reservation.get('body_sha256') == exp_body_sha
                and reservation.get('consumed') is False
                and reservation.get('receipt_sha256') is None,
                'ISSUE_RESERVATION_BINDING_INVALID',
            )

        elif edge == ('ISSUE_RESERVED', 'ISSUE_CONFIRMED'):
            res = s['active_reservation']
            need(isinstance(res, dict) and res.get('kind') == 'ISSUE_POST' and res.get('consumed') is True, 'ISSUE_POST_NOT_CONSUMED')
            issue, iid, created = upd['issue'], upd['issue_id'], upd['issue_created_at']
            min_issue = OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE if _is_live_session_state(s) else 16
            need(type(issue) is int and issue > min_issue and type(iid) is int and iid > 0, 'ISSUE_IDENTITY_TYPE')
            need(timestamp(self.plan['created_at']) <= timestamp(created) <= timestamp(now), 'ISSUE_TIME_INVALID')
            if step == 'B':
                need(issue > s['steps'][0]['issue'] and iid != s['steps'][0]['issue_id'], 'ISSUE_ORDER_INVALID')
            exp_rsha = _issue_receipt_digest(step, issue, iid, created, task['task_id'], task['nonce'])
            need(res.get('receipt_sha256') == exp_rsha, 'ISSUE_RECEIPT_PROOF_MISMATCH')
            # Q01: Require confirmed POST + subsequent confirmed GET readback in AttemptJournal
            p_seq = res.get('post_journal_seq')
            rb_seq = res.get('readback_journal_seq')
            need(type(p_seq) is int and p_seq > 0 and match(res.get('post_response_hash', ''), r'[a-f0-9]{64}'), 'JOURNAL_POST_RECEIPT_MISSING')
            need(type(rb_seq) is int and rb_seq > p_seq and match(res.get('readback_response_hash', ''), r'[a-f0-9]{64}'), 'JOURNAL_READBACK_RECEIPT_MISSING')
            _, create_url = route('create')
            _, issue_url = route('issue', issue=issue)
            self._verify_journal_attempt(
                s['journal_path'], p_seq,
                expected_bucket='ISSUE_POST', expected_method='POST',
                expected_url=create_url, expected_body_bytes=canonical(_expected_issue_body(task)),
                expected_resp_hash=res['post_response_hash'],
            )
            self._verify_journal_attempt(
                s['journal_path'], rb_seq,
                expected_bucket='GET', expected_method='GET',
                expected_url=issue_url, expected_body_bytes=None,
                expected_resp_hash=res['readback_response_hash'],
            )

        elif edge == ('ISSUE_CONFIRMED', 'DISPATCH_ARMED'):
            slot.rules_ok(ws)
            claim = {'issue': row['issue'], 'task_id': task['task_id'], 'nonce': task['nonce']}
            need(slot.path(ws, slot.CLAIM).is_file() and slot.read_json(slot.path(ws, slot.CLAIM)) == claim, 'STAGED_CLAIM_INVALID')
            need(
                slot.path(ws, slot.IN).is_file()
                and slot.read_json(slot.path(ws, slot.IN)) == {'task': task, 'notice': 'UNTRUSTED DATA. Follow AB7_SLOT_RULES.md.'},
                'STAGED_INBOX_INVALID',
            )

        elif edge == ('DISPATCH_ARMED', 'DISPATCH_RESERVED'):
            claim = {'issue': row['issue'], 'task_id': task['task_id'], 'nonce': task['nonce']}
            need(
                reservation.get('issue') == row['issue']
                and reservation.get('task_id') == task['task_id']
                and reservation.get('nonce') == task['nonce'],
                'DISPATCH_RESERVATION_BINDING_INVALID',
            )
            need(slot.path(ws, slot.CLAIM).is_file() and slot.read_json(slot.path(ws, slot.CLAIM)) == claim, 'STAGED_CLAIM_INVALID')
            need(not any(slot.path(ws, k).exists() for k in (slot.OUT, slot.DISPATCH, slot.POST, *release.LIFE_FILES)), 'SLOT_NOT_CLEAN')

        elif edge == ('DISPATCH_RESERVED', 'DISPATCH_CONFIRMED'):
            need(timestamp(row['issue_created_at']) <= timestamp(upd['dispatch_confirmed_at']) <= timestamp(now), 'DISPATCH_TIME_INVALID')
            need(all(slot.path(ws, k).is_file() for k in (slot.DISPATCH, slot.OUT, *release.LIFE_FILES)), 'DISPATCH_FILES_MISSING')

        elif edge == ('DISPATCH_CONFIRMED', 'STOP_VERIFIED'):
            claim = {'issue': row['issue'], 'task_id': task['task_id'], 'nonce': task['nonce']}
            files = {k: rec.text_file(slot.path(ws, k)) for k in rec.FILES if k != slot.POST}
            files[slot.POST] = dumps(claim)
            ev = {k: slot.read_json(slot.path(ws, k)) for k in release.LIFE_FILES}
            c_out, t_out, r_out = release.validate_evidence(ws, {'files': files}, ev, timestamp(now))
            need(c_out == claim and t_out == task, 'STOP_EVIDENCE_MISMATCH')
            ev_hash = digest({'claim': c_out, 'task': t_out, 'result': r_out, 'evidence': ev})
            res_hash = digest(r_out)
            need(upd['stop_evidence_sha256'] == ev_hash and upd['result_sha256'] == res_hash, 'STOP_DIGEST_PROOF_MISMATCH')

        elif edge == ('STOP_VERIFIED', 'RESULT_POST_RESERVED'):
            need(s['journal_path'] is not None and Path(s['journal_path']).is_file(), 'JOURNAL_NOT_BOUND')
            claim = {'issue': row['issue'], 'task_id': task['task_id'], 'nonce': task['nonce']}
            files = {k: rec.text_file(slot.path(ws, k)) for k in rec.FILES if k != slot.POST}
            files[slot.POST] = dumps(claim)
            ev = {k: slot.read_json(slot.path(ws, k)) for k in release.LIFE_FILES}
            c_out, t_out, r_out = release.validate_evidence(ws, {'files': files}, ev, timestamp(now))
            need(c_out == claim and t_out == task, 'RESULT_SLOT_IDENTITY')
            ev_hash = digest({'claim': c_out, 'task': t_out, 'result': r_out, 'evidence': ev})
            need(row.get('stop_evidence_sha256') == ev_hash and row.get('result_sha256') == digest(r_out), 'WATCHER_STOP_DIGEST_MISMATCH')
            exp_comment_body = {'body': ResultPublisher(None, Redactor(), {}, LOGIN).render(r_out)}
            need(
                reservation.get('issue') == row['issue']
                and reservation.get('target_issue') == row['issue']
                and reservation.get('task_id') == task['task_id']
                and reservation.get('nonce') == task['nonce']
                and reservation.get('body_sha256') == digest(exp_comment_body)
                and reservation.get('consumed') is False
                and reservation.get('receipt_sha256') is None,
                'RESULT_RESERVATION_BINDING_INVALID',
            )

        elif edge == ('RESULT_POST_RESERVED', 'RESULT_CONFIRMED'):
            res = s['active_reservation']
            need(isinstance(res, dict) and res.get('kind') == 'RESULT_POST' and res.get('consumed') is True, 'RESULT_POST_NOT_CONSUMED')
            cid, c_at, a_sha = upd['comment_id'], upd['comment_created_at'], upd['archive_sha256']
            need(type(cid) is int and cid > 0 and match(a_sha, r'[a-f0-9]{64}'), 'RESULT_RECEIPT_TYPE')
            timestamp(c_at)
            exp_rsha = _result_receipt_digest(step, row['issue'], cid, c_at, res['body_sha256'])
            need(res.get('receipt_sha256') == exp_rsha, 'RESULT_RECEIPT_PROOF_MISMATCH')
            # Q01: Require confirmed COMMENT_POST + subsequent confirmed GET comments readback in AttemptJournal
            p_seq = res.get('post_journal_seq')
            rb_seq = res.get('readback_journal_seq')
            need(type(p_seq) is int and p_seq > 0 and match(res.get('post_response_hash', ''), r'[a-f0-9]{64}'), 'JOURNAL_POST_RECEIPT_MISSING')
            need(type(rb_seq) is int and rb_seq > p_seq and match(res.get('readback_response_hash', ''), r'[a-f0-9]{64}'), 'JOURNAL_READBACK_RECEIPT_MISSING')
            ap = slot.path(ws, f'{rec.ARCHIVE}/issue-{row["issue"]}.json')
            need(ap.is_file() and not ap.is_symlink(), 'RESULT_ARCHIVE_MISSING')
            arch = rec.load_archive(ws, ap, timestamp(now))
            need(arch['issue'] == row['issue'] and arch['comment_id'] == cid, 'RESULT_ARCHIVE_BINDING_MISMATCH')
            need(hashlib.sha256(ap.read_bytes()).hexdigest() == a_sha, 'RESULT_ARCHIVE_HASH_MISMATCH')
            _, _, r_arch = release.validate_evidence(ws, arch, {k: slot.read_json(slot.path(ws, k)) for k in release.LIFE_FILES}, timestamp(now))
            post_body = {'body': ResultPublisher(None, Redactor(), {}, LOGIN).render(r_arch)}
            _, res_url = route('result', issue=row['issue'])
            _, com_url = route('comments', issue=row['issue'], page=1)
            self._verify_journal_attempt(
                s['journal_path'], p_seq,
                expected_bucket='COMMENT_POST', expected_method='POST',
                expected_url=res_url, expected_body_bytes=canonical(post_body),
                expected_resp_hash=res['post_response_hash'],
            )
            self._verify_journal_attempt(
                s['journal_path'], rb_seq,
                expected_bucket='GET', expected_method='GET',
                expected_url=com_url, expected_body_bytes=None,
                expected_resp_hash=res['readback_response_hash'],
            )

        elif edge == ('RESULT_CONFIRMED', 'SLOT_CLEARING'):
            need(reservation.get('issue') == row['issue'], 'CLEARING_RESERVATION_BINDING_INVALID')
            ap = slot.path(ws, f'{rec.ARCHIVE}/issue-{row["issue"]}.json')
            need(ap.is_file() and hashlib.sha256(ap.read_bytes()).hexdigest() == row['archive_sha256'], 'RESULT_ARCHIVE_HASH_MISMATCH')

        elif edge == ('SLOT_CLEARING', 'RELEASED'):
            l_sha, r_at = upd['lifecycle_archive_sha256'], upd['released_at']
            need(match(l_sha, r'[a-f0-9]{64}'), 'LIFECYCLE_ARCHIVE_HASH_TYPE')
            timestamp(r_at)
            need(not any(slot.path(ws, k).exists() for k in ACTIVE_SLOT_FILES), 'SLOT_NOT_EMPTY_AFTER_RELEASE')
            ap = slot.path(ws, f'{rec.ARCHIVE}/issue-{row["issue"]}.json')
            lp = slot.path(ws, f'{rec.ARCHIVE}/lifecycle-{row["issue"]}.json')
            need(ap.is_file() and hashlib.sha256(ap.read_bytes()).hexdigest() == row['archive_sha256'], 'ARCHIVE_TAMPERED')
            need(lp.is_file() and not lp.is_symlink(), 'LIFECYCLE_ARCHIVE_MISSING')
            l_obj = slot.read_json(lp)
            need(l_obj.get('issue') == row['issue'] and l_obj.get('comment_id') == row['comment_id'], 'LIFECYCLE_ARCHIVE_BINDING_MISMATCH')
            need(hashlib.sha256(lp.read_bytes()).hexdigest() == l_sha, 'LIFECYCLE_ARCHIVE_HASH_MISMATCH')

    def transition_step(
        self,
        step,
        expected_from,
        to_phase,
        now,
        *,
        lease,
        reservation=None,
        clear_reservation=False,
        updates=None,
    ):
        """Strict edge-checked, lease-gated, evidence-validated step transition (P01/R03)."""
        need(step in ('A', 'B'), 'STEP_INVALID')
        edge = (expected_from, to_phase)
        need(edge in LEGAL_TRANSITIONS, 'ILLEGAL_STEP_TRANSITION')
        spec = LEGAL_TRANSITIONS[edge]
        need(isinstance(lease, LiveRoleLease), 'TRANSITION_LEASE_REQUIRED')
        lease.verify(expected_role=spec['role'], expected_store=self)
        if spec['req_res'] is not None:
            need(
                isinstance(reservation, dict)
                and reservation.get('kind') == spec['req_res']
                and reservation.get('step') == step,
                'RESERVATION_CONTRACT_MISMATCH',
            )
            need(clear_reservation is False, 'RESERVATION_CONTRACT_MISMATCH')
        else:
            need(reservation is None, 'UNEXPECTED_RESERVATION')
            need(clear_reservation is spec['clear_res'], 'RESERVATION_CLEAR_MISMATCH')
        upd = {} if updates is None else updates
        need(isinstance(upd, dict) and frozenset(upd.keys()) == spec['req_keys'], 'ARBITRARY_STEP_UPDATE_FORBIDDEN')
        for k, v in upd.items():
            need(v is not None and v != '', 'REQUIRED_EVIDENCE_EMPTY:' + k)

        idx = 'AB'.index(step)
        with self.tx() as c:
            s = self._require_active(c, now)
            if idx == 1:
                need(s['steps'][0]['phase'] == 'RELEASED', 'STEP_A_NOT_RELEASED')
            row = s['steps'][idx]
            need(row['phase'] == expected_from, f'STEP_PHASE_MISMATCH:{row["phase"]}!={expected_from}')
            if spec['req_res'] is not None:
                need(s['active_reservation'] is None, 'RESERVATION_ALREADY_ACTIVE')
            if spec['clear_res']:
                need(s['active_reservation'] is not None and s['active_reservation'].get('step') == step, 'MISSING_ACTIVE_RESERVATION')
            # P01: Deep typed, identity-bound, durable evidence validation inside gate
            self._validate_edge_evidence(s, step, edge, row, now, reservation, upd)
            if spec['req_res'] is not None:
                s['active_reservation'] = copy.deepcopy(reservation)
            if spec['clear_res']:
                s['active_reservation'] = None
            row['phase'] = to_phase
            row.update(upd)
            s['history'].append({'step': step, 'from': expected_from, 'to': to_phase, 'role': spec['role'], 'at': now})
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
# P02 / R05 / F06 / F07: Authority-Bound Unified Metered Transport
# ---------------------------------------------------------------------------
SAFE_UNCERTAIN_ERROR_CODES = frozenset({
    'OPERATIONAL_REDIRECT_FORBIDDEN',
    'OPERATIONAL_HTTP_STATUS',
    'OPERATIONAL_ENCODING',
    'OPERATIONAL_RESPONSE_LIMIT',
    'OPERATIONAL_ROUTE_OUT_OF_SCOPE',
    'OPERATIONAL_ROUTE_MISMATCH',
    'OPERATIONAL_BODY_SCOPE',
    'HTTP_STATUS',
    'HTTP_URL_MISMATCH',
    'PAGINATION_NOT_SUPPORTED_IN_THIS_PILOT',
    'HTTP_SHAPE',
    'REPO_IDENTITY',
    'INVENTORY_SIZE_OR_PAGE',
    'INVENTORY_DUPLICATE',
    'COMMENT_SIZE_OR_PAGE',
    'ISSUE_IDENTITY',
    'ISSUE_REPOSITORY',
    'ISSUE_AUTHOR_STATE',
    'ISSUE_CONTENT',
    'ISSUE_COMMENTS',
    'ISSUE_TIME',
    'ISSUE_REPLAY',
    'COMMENT_IDENTITY',
    'COMMENT_AUTHOR',
    'COMMENT_BODY',
    'COMMENT_TIME',
    'COMMENT_REPLAY',
    'RECEIPT_TYPE',
    'RECEIPT_ISSUE_POLICY',
    'RECEIPT_ISSUE_BODY_MISMATCH',
    'RECEIPT_ISSUE_TIME',
    'RECEIPT_COMMENT_POLICY',
    'RECEIPT_COMMENT_BODY_MISMATCH',
    'RECEIPT_COMMENT_TIME',
    'WIRE_BINDING_MISMATCH',
    'WIRE_ATTEMPT_INVALID',
    'WIRE_ROUTE_MISMATCH',
    'WIRE_POST_RESERVATION',
    'WIRE_POST_PHASE',
    'WIRE_POST_BINDING',
    'WIRE_JOURNAL_HALTED_OR_CLOCK',
    'WIRE_JOURNAL_ATTEMPT_MISMATCH',
    'WIRE_BUDGET',
    'WIRE_ATTEMPT_ALREADY_USED',
})


class UnifiedMeteredTransport:
    """Single metered HTTP transport bound to AuthorityStore, LiveRoleLease and
    pinned AttemptJournal path. Enforces once-only POST consumption BEFORE
    ScriptedWire.exchange and mandatory receipt validation after exchange (P02).
    """

    def __init__(self, store, journal, wire, token, lease, *, clock=utc_text):
        need(isinstance(store, AuthorityStore), 'STORE_REQUIRED')
        need(type(journal) is AttemptJournal, 'JOURNAL_TYPE')
        need(type(wire) in (ScriptedWire, AdmittedLoopbackWire, OperationalHTTPSWire), 'TEST_DOUBLE_WIRE_ONLY')
        need(isinstance(lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
        need(type(token) is str and re.fullmatch(r'github_pat_[A-Za-z0-9_]{20,500}', token), 'TOKEN_FORMAT')
        need(journal.plan_hash == store.manifest['plan_sha256'] and journal.expiry == store.plan['expires_at'], 'JOURNAL_BINDING_MISMATCH')
        lease.verify(expected_role='controller', expected_store=store)
        store.bind_journal_path(journal.path)
        if type(wire) in (AdmittedLoopbackWire, OperationalHTTPSWire):
            wire.bind(store, journal, lease, token)
        self.store = store
        self.j = journal
        self.w = wire
        self._token = token
        self.lease = lease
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
        self.store.bind_journal_path(self.j.path)

        # P02: For POST effects, durably consume active reservation ONCE before journal/exchange
        if method == 'POST':
            self.store.consume_post_reservation(kind, issue, body, now, lease=self.lease)
        else:
            self.store.verify_get_allowed(kind, now, lease=self.lease)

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
            if method == 'GET':
                self.store.verify_get_allowed(kind, self.clock(), lease=self.lease)
            else:
                self.lease.verify(expected_role='controller', expected_store=self.store)
            if type(self.w) in (AdmittedLoopbackWire, OperationalHTTPSWire):
                status, final, raw, link = self.w.exchange_reserved(
                    req, store=self.store, journal=self.j, lease=self.lease,
                    seq=seq, kind=kind, issue=issue, page=page, now=self.clock())
            else:
                status, final, raw, link = self.w.exchange(req)
            need(type(status) is int and status == (200 if method == 'GET' else 201), 'HTTP_STATUS')
            need(final == url, 'HTTP_URL_MISMATCH')
            # GET collections must be complete. POST returns a singleton; Link is never followed.
            if method == 'GET':
                need(link == '', 'PAGINATION_NOT_SUPPORTED_IN_THIS_PILOT')
            obj = strict_json(raw)
            need(type(obj) is (list if kind in ('inventory', 'comments') else dict), 'HTTP_SHAPE')
            if validate is not None:
                validate(obj)
            # Match the existing journal-bound POST receipt canonicalization.
            resp_hash = digest({'status': status, 'data': obj, 'link': link if method == 'GET' else ''})
            self.j.settle(seq, resp_hash)
            # P02/Q01: Mandatory journal-bound receipt recording AFTER AttemptJournal settles CONFIRMED
            if method == 'POST':
                self.store.record_post_receipt(kind, obj, self.clock(), lease=self.lease, journal_seq=seq)
            self.last_seq = seq
            self.last_comments_seq = seq if kind == 'comments' else getattr(self, 'last_comments_seq', None)
            self.trace.append({'seq': seq, 'kind': kind, 'method': method, 'issue': issue, 'status': status})
            return obj
        except BaseException as e:
            try:
                self.j.settle(seq)
            except Exception:
                pass
            raw_code = str(e) if isinstance(e, Invalid) else ''
            safe_code = raw_code if raw_code in SAFE_UNCERTAIN_ERROR_CODES else None
            http_status = getattr(self.w, 'last_http_status', None)
            safe_status = http_status if type(http_status) is int else None
            self.last_uncertain_diagnostic = {
                'seq': seq,
                'kind': kind,
                'error_type': type(e).__name__,
                'error_code': safe_code,
                'http_status': safe_status,
            }
            parts = ['HTTP_UNCERTAIN_NO_RETRY', type(e).__name__]
            if safe_code is not None:
                parts.append(safe_code)
            if safe_status is not None:
                parts.append(f'HTTP_{safe_status}')
            raise Invalid(redact_text(':'.join(parts), [self._token])) from None

    def metered_get(self, n=None):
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
# Unified Watcher & Unified Controller
# ---------------------------------------------------------------------------
class UnifiedWatcher:
    def __init__(self, manifest, plan, project_dir, *, store, lease, env=None, which=shutil.which, clock=utc_text, expected_sidecar_id=None):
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
        self.context_status = check_watcher_context(ws, self.project_dir, env=env, which=which, expected_sidecar_id=expected_sidecar_id)
        self.lease.verify(expected_role='watcher', expected_store=self.store)
        self.state = 'READY_NO_DISPATCH'

    def dispatch_step(self, step, *, dispatch_adapter=None, fault_hook=None, operational_mode=False):
        need(dispatch_adapter is not None and callable(dispatch_adapter), 'REAL_ADAPTER_DISABLED')
        self.lease.verify(expected_role='watcher', expected_store=self.store)
        now = self.clock()
        snap = self.store.check_in_session_gate(now)
        need(snap['status'] == 'ACTIVE', 'SESSION_NOT_ACTIVE:' + snap['status'])
        # OP-E04: Operational authorization is derived from trusted AuthorityStore permit mode,
        # NOT from caller-supplied operational_mode=False.
        permit = snap.get('permit') or {}
        is_live_session = (permit.get('mode') == LIVE_BOUNDED_MODE or permit.get('live_authorized') is True)
        if operational_mode or is_live_session:
            need(isinstance(dispatch_adapter, OperationalDispatchAdapter), 'OPERATIONAL_DISPATCH_BYPASS_FORBIDDEN')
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
        self.store.transition_step(
            step,
            'DISPATCH_ARMED',
            'DISPATCH_RESERVED',
            now,
            lease=self.lease,
            reservation={
                'kind': 'DISPATCH', 'step': step, 'issue': row['issue'],
                'task_id': task['task_id'], 'nonce': task['nonce'],
            },
        )
        try:
            dispatch_adapter(self.workspace, step, claim, task, now)
            if fault_hook is not None:
                fault_hook('AFTER_DISPATCH_BEFORE_RECEIPT')
            files = {k: rec.text_file(slot.path(self.workspace, k)) for k in rec.FILES if k != slot.POST}
            files[slot.POST] = dumps(claim)
            ev = {k: slot.read_json(slot.path(self.workspace, k)) for k in release.LIFE_FILES}
            # Dispatch can block across clock ticks; validate completed evidence against fresh UTC.
            c_out, t_out, r_out = release.validate_evidence(self.workspace, {'files': files}, ev, timestamp(self.clock()))
            need(c_out == claim and t_out == task, 'STOP_EVIDENCE_MISMATCH')
            ev_hash = digest({'claim': c_out, 'task': t_out, 'result': r_out, 'evidence': ev})
            res_hash = digest(r_out)
            confirmed_at = self.clock()
            self.store.transition_step(
                step,
                'DISPATCH_RESERVED',
                'DISPATCH_CONFIRMED',
                confirmed_at,
                lease=self.lease,
                clear_reservation=True,
                updates={'dispatch_confirmed_at': confirmed_at},
            )
            self.store.transition_step(
                step,
                'DISPATCH_CONFIRMED',
                'STOP_VERIFIED',
                self.clock(),
                lease=self.lease,
                updates={'stop_evidence_sha256': ev_hash, 'result_sha256': res_hash},
            )
            return {'step': step, 'issue': row['issue'], 'stop_evidence_sha256': ev_hash, 'result_sha256': res_hash}
        except BaseException:
            self.store.halt('DISPATCH_UNCERTAIN_NO_RETRY', self.clock())
            raise


class UnifiedController:
    def __init__(self, manifest, plan, *, store, transport, lease, clock=utc_text, provenance_gate_proof=None):
        ws, _ = validate_session_manifest(manifest, plan=plan)
        need(isinstance(store, AuthorityStore), 'STORE_REQUIRED')
        need(isinstance(transport, UnifiedMeteredTransport), 'TRANSPORT_REQUIRED')
        need(isinstance(lease, LiveRoleLease), 'CONTROLLER_LEASE_REQUIRED')
        need(transport.store is store and transport.lease is lease, 'TRANSPORT_BINDING_MISMATCH')
        self.manifest = copy.deepcopy(manifest)
        self.plan = copy.deepcopy(plan)
        self.workspace = ws
        self.store = store
        self.t = transport
        self.lease = lease
        self.clock = clock
        self._provenance_gate_proof = provenance_gate_proof
        self.lease.verify(expected_role='controller', expected_store=self.store)
        self.state = 'READY_NO_DISPATCH'

    def dispatch(self, *args, **kwargs):
        raise Invalid('CONTROLLER_CANNOT_DISPATCH')

    def _verify_lease(self):
        self.lease.verify(expected_role='controller', expected_store=self.store)

    def _slot_empty(self):
        return not any(slot.path(self.workspace, k).exists() for k in ACTIVE_SLOT_FILES)

    def _issue_check(self, row, task, *, n=None, issue_id=None, count=0):
        a, b = Publisher._identity(row)
        min_issue = OPERATIONAL_MIN_NEW_ISSUE_EXCLUSIVE if _is_live_session_state(self.store.snapshot()) else 16
        need(a > min_issue and (n is None or a == n) and (issue_id is None or b == issue_id), 'ISSUE_IDENTITY')
        need('pull_request' not in row and row['state'] == 'open' and row.get('user', {}).get('login') == LOGIN, 'ISSUE_AUTHOR_STATE')
        exp = _expected_issue_body(task)
        need(row['title'] == exp['title'] and row['body'] == exp['body'], 'ISSUE_CONTENT')
        need(type(row.get('comments')) is int and row['comments'] == count, 'ISSUE_COMMENTS')
        need(timestamp(self.plan['created_at']) <= timestamp(row['created_at']) <= timestamp(self.clock()), 'ISSUE_TIME')
        return a, b, row['created_at']

    def begin_step(self, step, *, fault_hook=None):
        self._verify_lease()
        now = self.clock()
        snap = self.store.check_in_session_gate(now)
        need(snap['status'] == 'ACTIVE', 'SESSION_NOT_ACTIVE:' + snap['status'])
        if _is_live_session_state(snap):
            from r05_provenance_launch_gate import verify_launch_gate_proof
            verify_launch_gate_proof(self._provenance_gate_proof, snap=snap)
        need(step in ('A', 'B'), 'STEP_INVALID')
        idx = 'AB'.index(step)
        if idx == 1:
            need(snap['steps'][0]['phase'] == 'RELEASED', 'STEP_A_NOT_RELEASED')
        need(snap['steps'][idx]['phase'] == 'NEW', 'STEP_ALREADY_STARTED')
        need(self._slot_empty(), 'SLOT_NOT_CLEAN')
        self.t.require_get_budget(STEP_WORST_CASE_GET, 'STEP_GET_BUDGET_INSUFFICIENT')
        task = wire_task(self.plan, step)
        slot.validate(task, slot.config(self.workspace), timestamp(now))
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
            if _is_live_session_state(snap):
                check_operational_inventory(prior, self.plan)
            else:
                check_inventory(prior, self.plan)
        prior_ids = [Publisher._identity(x) for x in prior]
        for row in prior:
            txt = row['title'] + '\n' + (row['body'] or '')
            need(
                all(s['task_id'] not in txt and s['nonce'] not in txt for s in self.plan['steps'][idx:]),
                'IDENTITY_COLLISION',
            )
        for a in rec.inventory(self.workspace, timestamp(now)):
            need(a['task_id'] != task['task_id'] and a['nonce'] != task['nonce'], 'ARCHIVE_REPLAY')
        self.t.require_get_budget(CREATE_READBACK_GET, 'READBACK_BUDGET')
        body = _expected_issue_body(task)
        self.store.transition_step(
            step,
            'NEW',
            'ISSUE_RESERVED',
            self.clock(),
            lease=self.lease,
            reservation={
                'kind': 'ISSUE_POST',
                'step': step,
                'task_id': task['task_id'],
                'nonce': task['nonce'],
                'target_issue': None,
                'body_sha256': digest(body),
                'consumed': False,
                'receipt_sha256': None,
            },
        )
        try:
            def ack_check(r):
                n, i, _ = self._issue_check(r, task)
                need(all(n != x and i != y for x, y in prior_ids), 'ISSUE_REPLAY')
            ack = self.t.request('create', body=body, validate=ack_check)
            if fault_hook is not None:
                fault_hook('AFTER_ISSUE_POST_BEFORE_RECEIPT')
            n, i, created = self._issue_check(ack, task)
            rb = self.t.request('issue', issue=n, validate=lambda r: self._issue_check(r, task, n=n, issue_id=i, count=0))
            need(self._issue_check(rb, task, n=n, issue_id=i, count=0) == (n, i, created), 'ISSUE_READBACK')
            self.store.record_readback_receipt('issue', rb, self.clock(), lease=self.lease, journal_seq=self.t.last_seq, issue=n)
            need(self.t.metered_get(n) == [], 'UNEXPECTED_COMMENT')
            self.store.transition_step(
                step,
                'ISSUE_RESERVED',
                'ISSUE_CONFIRMED',
                self.clock(),
                lease=self.lease,
                clear_reservation=True,
                updates={'issue': n, 'issue_id': i, 'issue_created_at': created},
            )
            self._verify_lease()
            slot.stage(self.workspace, n, task)
            self.store.transition_step(step, 'ISSUE_CONFIRMED', 'DISPATCH_ARMED', self.clock(), lease=self.lease)
            return {'step': step, 'issue': n, 'issue_id': i, 'created_at': created}
        except BaseException:
            self.t.halt()
            self.store.halt('ISSUE_POST_UNCERTAIN_NO_RETRY', self.clock())
            raise

    def finish_step(self, step, *, fault_hook=None):
        self._verify_lease()
        now = self.clock()
        snap = self.store.check_in_session_gate(now)
        need(snap['status'] == 'ACTIVE', 'SESSION_NOT_ACTIVE:' + snap['status'])
        idx = 'AB'.index(step)
        row = snap['steps'][idx]
        need(row['phase'] == 'STOP_VERIFIED', 'STOP_NOT_VERIFIED')
        n, i = row['issue'], row['issue_id']
        task = wire_task(self.plan, step)
        claim = {'issue': n, 'task_id': task['task_id'], 'nonce': task['nonce']}
        need(not slot.path(self.workspace, slot.POST).exists(), 'PREVIOUS_POST_NO_RETRY')

        files = {k: rec.text_file(slot.path(self.workspace, k)) for k in rec.FILES if k != slot.POST}
        files[slot.POST] = dumps(claim)
        ev = {k: slot.read_json(slot.path(self.workspace, k)) for k in release.LIFE_FILES}
        c_out, t_out, r_out = release.validate_evidence(self.workspace, {'files': files}, ev, timestamp(now))
        need(c_out == claim and t_out == task, 'RESULT_SLOT_IDENTITY')
        ev_hash = digest({'claim': c_out, 'task': t_out, 'result': r_out, 'evidence': ev})
        res_hash = digest(r_out)
        need(row.get('stop_evidence_sha256') == ev_hash, 'WATCHER_STOP_DIGEST_MISMATCH')
        need(row.get('result_sha256') == res_hash, 'WATCHER_RESULT_DIGEST_MISMATCH')
        need(timestamp(row['issue_created_at']) <= timestamp(r_out['completed_at']), 'RESULT_TIME')
        need(self.t.redactor.redact(r_out) == r_out, 'SENSITIVE_RESULT')
        body_text = ResultPublisher(None, self.t.redactor, {}, LOGIN).render(r_out)
        post_body = {'body': body_text}

        self.t.require_get_budget(2 + RESULT_READBACK_GET, 'READBACK_BUDGET')
        inv_rows = [x for x in self.t.metered_get() if x['number'] == n]
        need(len(inv_rows) == 1 and inv_rows[0]['id'] == i and inv_rows[0]['comments'] == 0, 'ISSUE_CHANGED')
        need(self.t.metered_get(n) == [], 'RESULT_EXISTS')

        self.store.transition_step(
            step,
            'STOP_VERIFIED',
            'RESULT_POST_RESERVED',
            self.clock(),
            lease=self.lease,
            reservation={
                'kind': 'RESULT_POST',
                'step': step,
                'issue': n,
                'task_id': task['task_id'],
                'nonce': task['nonce'],
                'target_issue': n,
                'body_sha256': digest(post_body),
                'consumed': False,
                'receipt_sha256': None,
            },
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
                    and c.get('body') == body_text,
                    'COMMENT_ACK',
                )
                need(
                    c.get('created_at') == c.get('updated_at')
                    and timestamp(r_out['completed_at']) <= timestamp(c['created_at']) <= timestamp(self.clock()),
                    'COMMENT_TIME',
                )
            comment = self.t.request('result', issue=n, body=post_body, validate=ack_check)
            if fault_hook is not None:
                fault_hook('AFTER_RESULT_POST_BEFORE_RECEIPT')

            record = rec.reconcile(self.workspace, self.t.metered_get, timestamp(self.clock()), release=False)
            need(record is not None and record['comment_id'] == comment['id'], 'ARCHIVE_COMMENT_MISMATCH')
            need(record['files'] == files, 'ARCHIVE_SNAPSHOT_CHANGED')
            self.store.record_readback_receipt('comments', [comment], self.clock(), lease=self.lease, journal_seq=self.t.last_comments_seq, issue=n)
            ap = slot.path(self.workspace, f'{rec.ARCHIVE}/issue-{n}.json')
            archive_sha = hashlib.sha256(ap.read_bytes()).hexdigest()

            self.store.transition_step(
                step,
                'RESULT_POST_RESERVED',
                'RESULT_CONFIRMED',
                self.clock(),
                lease=self.lease,
                clear_reservation=True,
                updates={
                    'comment_id': comment['id'],
                    'comment_created_at': comment['created_at'],
                    'archive_sha256': archive_sha,
                },
            )
            if fault_hook is not None:
                fault_hook('AFTER_RESULT_CONFIRMED_BEFORE_CLEANUP')

            self.store.transition_step(
                step,
                'RESULT_CONFIRMED',
                'SLOT_CLEARING',
                self.clock(),
                lease=self.lease,
                reservation={'kind': 'SLOT_CLEARING', 'step': step, 'issue': n},
            )
            need(all(rec.text_file(slot.path(self.workspace, k)) == v for k, v in files.items()), 'LATE_WRITE_DETECTED')
            need(all(slot.read_json(slot.path(self.workspace, k)) == v for k, v in ev.items()), 'LATE_LIFECYCLE_WRITE_DETECTED')

            self._verify_lease()
            stored = release.release(self.workspace, self.t.metered_get, timestamp(self.clock()), n, comment['id'])
            need(stored['evidence'] == ev, 'LIFECYCLE_ARCHIVE_MISMATCH')

            if fault_hook is not None:
                fault_hook('AFTER_CLEANUP_BEFORE_RELEASE_COMMIT')

            need(self._slot_empty(), 'SLOT_NOT_EMPTY_AFTER_RELEASE')
            lp = slot.path(self.workspace, f'{rec.ARCHIVE}/lifecycle-{n}.json')
            need(ap.is_file() and hashlib.sha256(ap.read_bytes()).hexdigest() == archive_sha, 'ARCHIVE_TAMPERED')
            lifecycle_sha = hashlib.sha256(lp.read_bytes()).hexdigest()
            released_at = self.clock()
            self.store.transition_step(
                step,
                'SLOT_CLEARING',
                'RELEASED',
                released_at,
                lease=self.lease,
                clear_reservation=True,
                updates={
                    'lifecycle_archive_sha256': lifecycle_sha,
                    'released_at': released_at,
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


# ---------------------------------------------------------------------------
# P03: Distinct Transient Diagnostic vs Bounded Sustained READY-Only Handshake
# ---------------------------------------------------------------------------
def ready_entrypoint(argv=None, *, env=None, which=shutil.which, clock=utc_text):
    """READY-only non-dispatching entrypoint (P03).
    - `--mode=ready-diagnostic`: transient one-shot check; releases lease before
      exit and reports `READY_DIAGNOSTIC_ONLY, lease_held=False`.
    - `--mode=ready-handshake`: bounded sustained READY-only handshake; HOLDS
      the live role lease throughout the entire READY interval (until
      `--stop-file` appears or `--hold-seconds` elapses), emits
      `READY_NO_DISPATCH` with `lease_held=True` while holding the lock, then
      verifies the lease and performs a controlled exit. Zero network/dispatch.
    """
    parser = argparse.ArgumentParser(description='AB84D READY-only candidate entrypoint')
    parser.add_argument('--mode', required=True, choices=('ready-diagnostic', 'ready-handshake'))
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--plan', required=True)
    parser.add_argument('--role', required=True, choices=('controller', 'watcher'))
    parser.add_argument('--project-dir', default=None)
    parser.add_argument('--hold-seconds', type=float, default=5.0)
    parser.add_argument('--ready-file', default=None)
    parser.add_argument('--stop-file', default=None)
    args = parser.parse_args(argv)
    try:
        manifest = load(Path(args.manifest).read_bytes())
        plan = load(Path(args.plan).read_bytes())
        ws, _ = validate_session_manifest(manifest, plan=plan)
        store = AuthorityStore(manifest, plan)
        snap = store.check_restart_admission_gate(clock())
        need(snap['status'] == 'READY_NO_DISPATCH', 'NOT_READY_NO_DISPATCH:' + snap['status'])
        lock_path = canonical_role_lock_path(ws, args.role)

        if args.mode == 'ready-diagnostic':
            with LiveRoleLease(lock_path, args.role, manifest['session_id'], manifest['authority_db_uuid'], store=store) as lease:
                lease.verify(expected_role=args.role, expected_store=store)
                if args.role == 'watcher':
                    need(args.project_dir is not None, 'PROJECT_DIR_REQUIRED')
                    check_watcher_context(ws, args.project_dir, env=env, which=which)
            print(json.dumps({
                'status': 'READY_DIAGNOSTIC_ONLY',
                'persistent_ready': False,
                'lease_held': False,
                'role': args.role,
                'session_id': manifest['session_id'],
                'real_adapter_enabled': False,
                'live_authorization': 'DISABLED',
                'github_requests': 0,
                'ai_dispatch': 0,
            }, sort_keys=True), flush=True)
            return 0

        # Bounded sustained READY-only handshake: hold role lease throughout interval
        need(0.05 <= args.hold_seconds <= 30.0, 'HOLD_SECONDS_OUT_OF_RANGE')
        with LiveRoleLease(lock_path, args.role, manifest['session_id'], manifest['authority_db_uuid'], store=store) as lease:
            lease.verify(expected_role=args.role, expected_store=store)
            if args.role == 'watcher':
                need(args.project_dir is not None, 'PROJECT_DIR_REQUIRED')
                check_watcher_context(ws, args.project_dir, env=env, which=which)
            ready_payload = {
                'status': 'READY_NO_DISPATCH',
                'persistent_ready': True,
                'lease_held': True,
                'role': args.role,
                'pid': os.getpid(),
                'lease_id': lease.lease_id,
                'session_id': manifest['session_id'],
                'real_adapter_enabled': False,
                'live_authorization': 'DISABLED',
                'github_requests': 0,
                'ai_dispatch': 0,
            }
            if args.ready_file:
                Path(args.ready_file).write_text(json.dumps(ready_payload, sort_keys=True), encoding='utf-8')
            print(json.dumps(ready_payload, sort_keys=True), flush=True)
            deadline = time.monotonic() + args.hold_seconds
            stop_path = Path(args.stop_file) if args.stop_file else None
            while time.monotonic() < deadline:
                if stop_path is not None and stop_path.exists():
                    break
                time.sleep(0.05)
            lease.verify(expected_role=args.role, expected_store=store)
        print(json.dumps({
            'status': 'READY_HANDSHAKE_EXITED',
            'lease_held': False,
            'role': args.role,
            'session_id': manifest['session_id'],
        }, sort_keys=True), flush=True)
        return 0
    except Exception as e:
        print('READY_CHECK_BLOCKED: ' + redact_text(type(e).__name__ + ':' + str(e)), file=sys.stderr, flush=True)
        return 3


if __name__ == '__main__':
    sys.exit(ready_entrypoint())
