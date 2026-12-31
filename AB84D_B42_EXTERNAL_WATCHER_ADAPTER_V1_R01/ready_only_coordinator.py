"""AB84D B4.2a-R01 — READY-only Coordinator (HALT-Preserving, Zero-Dispatch, Offline Candidate).

Corrective revision R01 addressing independent audit findings B42B-E01..E05
and hardening items while preserving 100% of the R03 core unmodified:
- E01: Legacy permit.json is mandatory; validates exact schema, expiry, and
  SHA-256 identity across pre-lease, Dual Lease, mid-session, and post-shutdown.
- E02: Controlled shutdown re-verifies live Watcher PID, active DB lease, and
  OS lock BUSY state AFTER mid-session gate, enforces hold-window margin before
  issuing a session-bound STOP receipt, and verifies ordered Watcher stdout
  events + exit before natural hold expiry.
- E03: Single monotonic session deadline propagated to all blocking operations
  (PowerShell quiescence, SQLite checks, startup, READY wait, shutdown, post-
  evidence). Separate bounded emergency cleanup budget; never reports success
  after deadline; verifies child exit after kill or persists
  BLOCKED_UNCERTAIN_NO_RETRY.
- E04: Terminal state ordering — closes AuthorityStore as ABANDONED ONLY AFTER
  post-shutdown evidence, lock/permit integrity, and deadline checks succeed;
  any post-admission failure persists HALT_RECONCILE_REQUIRED with reason.
- E05: Single-use session admission — stale READY/STOP checks and pre-lease
  crash detection (`session.admitted` marker) are inside fail-closed admission
  handling; never mutates unrelated/wrong-identity DBs; no automatic retry.
- Hardening: package/manifest verification at admission, lock inode/dev/size
  binding across handoff, lock contention vs I/O/permission error separation,
  child process boundary verification, operational entrypoint isolated from
  fixture hooks, explicit PENDING_PLATFORM_HANDSHAKE status.

NEVER activates R03 LIVE, NEVER issues permits (not even rehearsal), NEVER
modifies HALT/Scheduler/sidecar.json, NEVER retries old tasks, NEVER calls
GitHub API or real agentapi.
"""
import errno
import hashlib
import inspect
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

from cutover_lock_gate import LOCKS
from https_rehearsal import utc_text
from owner_review import make_plan, package_hash
from plan_protocol import Invalid, canonical, need, timestamp
from unified_live_candidate import (
    ACTIVE_SLOT_FILES,
    AuthorityStore,
    DualToRoleHandoff,
    TERMINAL_SESSION_STATES,
    build_session_manifest,
    canonical_role_lock_path,
    redact_text,
    validate_session_manifest,
)

# ---------------------------------------------------------------------------
# Immutable B4.1c / B4.2a-R01 Constants
# ---------------------------------------------------------------------------
PKG_DIR = Path(__file__).resolve().parent
REAL_LEGACY_WORKSPACE = Path(r'D:\AI-SYSTEM\AI_AGENT_BRIDGE_AB1_1A').absolute()

EXPECTED_HALT_SHA256 = 'afe095b923a9fae93a734cde9bf4d602a0f34c30eabc69a7ef45ec6fb7ecddc0'
EXPECTED_HALT_REASON = 'REVIEW_REQUIRED_NO_RETRY'
EXPECTED_LEGACY_PERMIT_EXPIRY = '2026-11-30T11:49:08Z'
# Independent baseline SHA-256 for legacy permit.json is NOT yet established;
# requires read-only acquisition & Supervisor approval before operational gate.
APPROVED_LEGACY_PERMIT_BASELINE_SHA256 = None

EXPECTED_LEGACY_FILE_HASHES = {
    'AB84_LOOP_SERVICE.py': '8055025fd22e45367b9a5b9d188c4c8609399ffddfa10993811cd598c5413d26',
    'AI_AGENT_BRIDGE_AB1_1A/state/AB84_loop_service/halt.json': EXPECTED_HALT_SHA256,
    'AI_AGENT_BRIDGE_AB1_1A/state/AB7_slot_archive/issue-16.json': 'c90b0958893a9223a58897d38291886268c120a0d81181bde1f449187e5b43f2',
    'AI_AGENT_BRIDGE_AB1_1A/state/AB7_slot_archive/lifecycle-16.json': '11c3b8482ff4e9768fa240babbf87847d0d8587fe380485cfdd30bea5a9c1d48',
    'AI_AGENT_BRIDGE_AB1_1A/state/B41A_backup_20261201_2120/AI_AGENT_BRIDGE_RUNTIME_SERVICE.xml': 'a562de235502f1416d21f20b76eedc0a9cf7135f8483c7624852a910628f0b68',
    'AI_AGENT_BRIDGE_AB1_1A/state/B41A_backup_20261201_2120/manifest.json': '3b60209959064d1e96eb28c747eec65b7833e8712f87f7578d3df7b3d7a71c98',
}

LEGACY_WATCHER_OLD_PID = 24276
MAX_READY_HOLD_SECONDS = 15.0
MIN_READY_HOLD_SECONDS = 0.05
MAX_SESSION_TIMEOUT_SECONDS = 30.0
EMERGENCY_CLEANUP_BUDGET_SECONDS = 5.0
POLL_INTERVAL_SECONDS = 0.05

_PS_QUIESCENCE_CHECK = r"""
$ErrorActionPreference = 'Stop'
$tasks = @(Get-ScheduledTask -TaskName 'AI_AGENT_BRIDGE_RUNTIME_SERVICE' -ErrorAction Stop)
$sched = ($tasks.Count -eq 1 -and $tasks[0].TaskPath -eq '\' -and $tasks[0].Settings.Enabled -eq $false -and [string]$tasks[0].State -eq 'Disabled')
$p = @(Get-CimInstance Win32_Process -ErrorAction Stop | Where-Object { $_.Name -match '^python.*\.exe$' -and ($_.CommandLine -match 'AB84_LOOP_SERVICE\.py' -or -not $_.CommandLine) })
$old = Get-CimInstance Win32_Process -Filter 'ProcessId = 24276' -ErrorAction Stop
[ordered]@{
    scheduler_disabled = [bool]$sched
    legacy_pids = [int]$p.Count
    old_watcher_pid_absent = ($null -eq $old)
} | ConvertTo-Json -Compress
"""


# ---------------------------------------------------------------------------
# Low-level Helpers: Canonical Path, Deadline, Lock Probing & Package Hash
# ---------------------------------------------------------------------------
def _canonical_path(path, *, is_dir=False):
    p = Path(path)
    need(p.is_absolute(), 'PATH_NOT_ABSOLUTE')
    need(not p.is_symlink(), 'PATH_SYMLINK_FORBIDDEN')
    resolved = p.resolve()
    need(str(resolved) == str(p.absolute()), 'PATH_ALIAS_FORBIDDEN')
    if is_dir:
        need(resolved.is_dir(), 'DIR_MISSING')
    else:
        need(resolved.is_file(), 'FILE_MISSING')
    return resolved


def _sha256_file(path):
    p = _canonical_path(path, is_dir=False)
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _read_json_utf8_sig(path):
    p = _canonical_path(path, is_dir=False)
    try:
        return json.loads(p.read_text(encoding='utf-8-sig'))
    except Exception:
        raise Invalid('JSON_PARSE_ERROR:' + p.name) from None


def _remaining_budget(deadline, code='SESSION_TIMEOUT_EXCEEDED', *, min_required=0.0):
    if deadline is None:
        return None
    rem = deadline - time.monotonic()
    need(rem > min_required, code)
    return rem


def _is_lock_contention_oserror(exc):
    """Distinguish true OS lock contention from unrelated I/O or permission errors."""
    if os.name == 'nt':
        winerr = getattr(exc, 'winerror', None)
        # 33 = ERROR_LOCK_VIOLATION, 32 = ERROR_SHARING_VIOLATION
        if winerr in (32, 33):
            return True
        if winerr is None and getattr(exc, 'errno', None) in (errno.EACCES, errno.EAGAIN):
            return True
        return False
    return getattr(exc, 'errno', None) in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES)


def _probe_lock_state(lock_path):
    """Non-blocking probe returning 'BUSY' or 'FREE'.
    Distinguishes lock contention from I/O, missing/alias, or permission errors.
    NOTE: Cooperative OS lock check only; BUSY proves a lock is held but does
    not cryptographically identify the holding process.
    """
    p = _canonical_path(lock_path, is_dir=False)
    try:
        fh = p.open('r+b')
    except OSError as e:
        raise Invalid('LOCK_IO_OR_PERMISSION_ERROR:' + type(e).__name__) from None
    try:
        st = os.fstat(fh.fileno())
        need(os.path.samestat(st, p.stat()), 'LOCK_REPLACED')
        if os.name == 'nt':
            import msvcrt
            need(st.st_size >= 1, 'WINDOWS_LOCK_BYTE_MISSING')
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as e:
                if _is_lock_contention_oserror(e):
                    return 'BUSY'
                raise Invalid('LOCK_IO_OR_PERMISSION_ERROR:' + type(e).__name__) from None
            try:
                need(os.path.samestat(st, p.stat()), 'LOCK_REPLACED')
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            return 'FREE'
        else:
            import fcntl
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e:
                if _is_lock_contention_oserror(e):
                    return 'BUSY'
                raise Invalid('LOCK_IO_OR_PERMISSION_ERROR:' + type(e).__name__) from None
            try:
                need(os.path.samestat(st, p.stat()), 'LOCK_REPLACED')
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            return 'FREE'
    finally:
        fh.close()


def _is_lock_busy(lock_path):
    return _probe_lock_state(lock_path) == 'BUSY'


def capture_lock_integrity(workspace, *, read_bytes=True):
    """Capture immutable integrity metadata for both legacy lock files.
    When `read_bytes=False` (used while Windows mandatory byte-0 locks are
    actively held), checks canonical path, non-symlink, and stat identity
    without reading locked byte 0.
    """
    ws = _canonical_path(workspace, is_dir=True)
    snap = {}
    for rel in LOCKS:
        lp = _canonical_path(ws / rel, is_dir=False)
        st = lp.stat()
        need(st.st_size >= 1, 'LOCK_FILE_INVALID')
        entry = {
            'size': st.st_size,
            'mtime_ns': st.st_mtime_ns,
            'ino': st.st_ino,
            'dev': st.st_dev,
        }
        if read_bytes:
            # Probe lock state first so contention vs permission error is classified cleanly
            need(_probe_lock_state(lp) == 'FREE', 'LEGACY_LOCK_BUSY')
            try:
                entry['sha256'] = hashlib.sha256(lp.read_bytes()).hexdigest()
            except OSError as e:
                raise Invalid('LOCK_IO_OR_PERMISSION_ERROR:' + type(e).__name__) from None
        snap[rel] = entry
    return snap


def _verify_lock_identities(workspace, baseline_lock_snap):
    """Bind lock file identity (ino, dev, size) during active lease & handoff."""
    ws = _canonical_path(workspace, is_dir=True)
    for rel in LOCKS:
        lp = _canonical_path(ws / rel, is_dir=False)
        st = lp.stat()
        base = baseline_lock_snap[rel]
        need(
            st.st_ino == base['ino']
            and st.st_dev == base['dev']
            and st.st_size == base['size'],
            'LOCK_IDENTITY_CHANGED',
        )


def verify_package_manifest_integrity(package_dir=PKG_DIR, *, expected_sha256=None):
    """Verify runtime package manifest & all packaged files at admission."""
    root = _canonical_path(package_dir, is_dir=True)
    actual_sha = package_hash(root)
    if expected_sha256 is not None:
        need(actual_sha == expected_sha256, 'PACKAGE_MANIFEST_HASH_MISMATCH')
    return actual_sha


# ---------------------------------------------------------------------------
# A. Dedicated Legacy Isolation Evidence Gate (HALT-Preserving + E01 Permit)
# ---------------------------------------------------------------------------
def default_windows_quiescence_check(*, timeout=15.0):
    """Real Windows quiescence check (no mocked/fabricated quiescence data).
    Propagates caller timeout budget (E03).
    """
    need(os.name == 'nt', 'WINDOWS_QUIESCENCE_CHECK_REQUIRED')
    need(timeout is not None and timeout > 0.0, 'SESSION_TIMEOUT_EXCEEDED')
    exe = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    need(exe.is_file(), 'POWERSHELL_NOT_FOUND')
    try:
        proc = subprocess.run(
            [str(exe), '-NoProfile', '-NonInteractive', '-Command', _PS_QUIESCENCE_CHECK],
            capture_output=True,
            timeout=min(15.0, float(timeout)),
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise Invalid('SESSION_TIMEOUT_EXCEEDED') from None
    need(proc.returncode == 0, 'QUIESCENCE_PROBE_FAILED')
    try:
        data = json.loads(proc.stdout.decode('utf-8-sig'))
    except Exception:
        raise Invalid('QUIESCENCE_OUTPUT_INVALID') from None
    return data


def _invoke_quiescence_checker(checker, *, deadline=None):
    rem = _remaining_budget(deadline)
    sig = inspect.signature(checker)
    if 'timeout' in sig.parameters:
        budget = 15.0 if rem is None else min(15.0, rem)
        res = checker(timeout=budget)
    else:
        res = checker()
    _remaining_budget(deadline)
    return _validate_quiescence_result(res)


def _validate_quiescence_result(res):
    need(isinstance(res, dict), 'QUIESCENCE_RESULT_INVALID')
    need(res.get('scheduler_disabled') is True, 'SCHEDULER_NOT_DISABLED')
    need(type(res.get('legacy_pids')) is int and res['legacy_pids'] == 0, 'LEGACY_PROCESS_PRESENT')
    need(res.get('old_watcher_pid_absent') is True, 'OLD_WATCHER_PID_PRESENT')
    return {
        'scheduler_disabled': True,
        'legacy_pids': 0,
        'old_watcher_pid_absent': True,
    }


def _verify_legacy_permit(
    loop_dir,
    now_str,
    *,
    expected_permit_expiry=EXPECTED_LEGACY_PERMIT_EXPIRY,
    expected_permit_sha256=None,
    expected_permit_evidence=None,
):
    """E01 / E07: Legacy permit.json MUST exist, match strict schema, match the
    known historical expiry identity (2026-11-30T11:49:08Z), be expired, match
    an independently approved baseline SHA-256 when provided, and preserve
    identical bytes/SHA-256 across pre/dual/mid/post checks.
    """
    permit_path = loop_dir / 'permit.json'
    need(permit_path.is_file() and not permit_path.is_symlink(), 'LEGACY_PERMIT_MISSING')
    permit_sha = _sha256_file(permit_path)
    permit_obj = _read_json_utf8_sig(permit_path)
    need(
        isinstance(permit_obj, dict)
        and set(permit_obj.keys()) == {'version', 'expires_at', 'max_jobs'}
        and permit_obj['version'] == 1
        and type(permit_obj['version']) is int
        and permit_obj['max_jobs'] == 2
        and type(permit_obj['max_jobs']) is int
        and isinstance(permit_obj['expires_at'], str),
        'LEGACY_PERMIT_SHAPE_INVALID',
    )
    t_now = timestamp(now_str)
    t_exp = timestamp(permit_obj['expires_at'])
    need(t_exp <= t_now, 'LEGACY_PERMIT_ACTIVE')
    need(isinstance(expected_permit_expiry, str) and len(expected_permit_expiry) >= 19, 'EXPECTED_PERMIT_EXPIRY_INVALID')
    need(permit_obj['expires_at'] == expected_permit_expiry, 'LEGACY_PERMIT_EXPIRY_IDENTITY_MISMATCH')
    if expected_permit_sha256 is not None:
        need(
            isinstance(expected_permit_sha256, str) and re.fullmatch(r'[a-f0-9]{64}', expected_permit_sha256) is not None,
            'APPROVED_PERMIT_BASELINE_HASH_INVALID',
        )
        need(permit_sha == expected_permit_sha256, 'LEGACY_PERMIT_BASELINE_HASH_MISMATCH')
    evidence = {
        'sha256': permit_sha,
        'preflight_observed_sha256': permit_sha,
        'approved_baseline_sha256': expected_permit_sha256,
        'baseline_hash_verified': expected_permit_sha256 is not None,
        'version': permit_obj['version'],
        'max_jobs': permit_obj['max_jobs'],
        'expires_at': permit_obj['expires_at'],
        'expected_historical_expiry': expected_permit_expiry,
    }
    if expected_permit_evidence is not None:
        need(evidence == expected_permit_evidence, 'LEGACY_PERMIT_CHANGED')
    return evidence


def verify_legacy_isolation_evidence(
    legacy_root,
    *,
    now=None,
    quiescence_checker=None,
    expected_hashes=None,
    expected_halt_sha256=EXPECTED_HALT_SHA256,
    expected_permit_expiry=EXPECTED_LEGACY_PERMIT_EXPIRY,
    expected_permit_sha256=None,
    expected_permit_evidence=None,
    expected_lock_identities=None,
    allow_real_legacy_workspace=False,
    read_lock_bytes=True,
    deadline=None,
):
    """Dedicated READY-only legacy isolation gate (B4.2a-R01).

    Preserves HALT and expired legacy permit.json as immutable evidence.
    Does NOT modify owner_review.local_slot() or any LIVE admission gate.
    """
    _remaining_budget(deadline)
    root = _canonical_path(legacy_root, is_dir=True)
    ws = _canonical_path(root / 'AI_AGENT_BRIDGE_AB1_1A', is_dir=True)
    if not allow_real_legacy_workspace:
        need(ws != REAL_LEGACY_WORKSPACE, 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_OFFLINE_MODE')

    # 1. Quiescence check (real Windows probe by default; deadline-enforced)
    checker = default_windows_quiescence_check if quiescence_checker is None else quiescence_checker
    need(callable(checker), 'QUIESCENCE_CHECKER_REQUIRED')
    quiescence = _invoke_quiescence_checker(checker, deadline=deadline)

    state_dir = _canonical_path(ws / 'state', is_dir=True)
    loop_dir = _canonical_path(state_dir / 'AB84_loop_service', is_dir=True)
    arch_dir = _canonical_path(state_dir / 'AB7_slot_archive', is_dir=True)

    # 2. HALT preservation gate (mandatory, immutable)
    halt_path = loop_dir / 'halt.json'
    need(halt_path.is_file() and not halt_path.is_symlink(), 'HALT_MISSING')
    halt_sha = _sha256_file(halt_path)
    need(isinstance(expected_halt_sha256, str) and len(expected_halt_sha256) == 64, 'HALT_EXPECTED_HASH_INVALID')
    need(halt_sha == expected_halt_sha256, 'HALT_HASH_MISMATCH')
    halt_obj = _read_json_utf8_sig(halt_path)
    need(isinstance(halt_obj, dict) and halt_obj.get('reason') == EXPECTED_HALT_REASON, 'HALT_REASON_MISMATCH')

    # 3. 6/6 known SHA-256 verification (runtime, HALT, archives, B4.1a backup)
    hashes_map = EXPECTED_LEGACY_FILE_HASHES if expected_hashes is None else expected_hashes
    need(isinstance(hashes_map, dict) and len(hashes_map) >= 6, 'EXPECTED_HASHES_INVALID')
    halt_rel = 'AI_AGENT_BRIDGE_AB1_1A/state/AB84_loop_service/halt.json'
    need(hashes_map.get(halt_rel) == expected_halt_sha256, 'HALT_HASH_REGISTRY_MISMATCH')
    verified_hashes = {}
    for rel, expected_sha in hashes_map.items():
        fp = root / rel
        need(fp.is_file() and not fp.is_symlink(), 'EVIDENCE_FILE_MISSING:' + fp.name)
        actual_sha = _sha256_file(fp)
        need(actual_sha == expected_sha, 'HASH_MISMATCH:' + fp.name)
        verified_hashes[rel] = actual_sha

    # 4. 8/8 active slots ABSENT and staging ABSENT
    need(all(not os.path.lexists(ws / rel) for rel in ACTIVE_SLOT_FILES), 'ACTIVE_SLOT_PRESENT')
    need(not os.path.lexists(loop_dir / 'staging'), 'STAGING_PRESENT')

    # 5. Job #16 checkpoint & archive consistency (pending == 0)
    jobs_dir = _canonical_path(loop_dir / 'jobs', is_dir=True)
    need(sorted(p.name for p in jobs_dir.iterdir()) == ['1'], 'JOB_SEQUENCE_CHANGED')
    job1 = _canonical_path(jobs_dir / '1', is_dir=True)
    claim = _read_json_utf8_sig(job1 / 'arm.json')
    ready_obj = _read_json_utf8_sig(job1 / 'ready.json')
    released_obj = _read_json_utf8_sig(job1 / 'released.json')
    done_obj = _read_json_utf8_sig(job1 / 'done.json')
    issue_arch = _read_json_utf8_sig(arch_dir / 'issue-16.json')
    life_arch = _read_json_utf8_sig(arch_dir / 'lifecycle-16.json')

    need(isinstance(claim, dict) and claim.get('issue') == 16 and claim.get('task_id') == 'AB7-AB84-A', 'CLAIM_CHANGED')
    need(isinstance(done_obj, dict) and claim == ready_obj == released_obj == done_obj.get('claim'), 'CLAIM_MISMATCH')
    need(isinstance(issue_arch, dict) and all(issue_arch.get(k) == v for k, v in claim.items()), 'ARCHIVE_CLAIM_MISMATCH')
    need(
        isinstance(life_arch, dict)
        and issue_arch.get('comment_id') == life_arch.get('comment_id')
        and life_arch.get('issue') == 16,
        'COMMENT_MISMATCH',
    )
    stop_ev = life_arch.get('evidence', {}).get('state/AB74V32_stop.json')
    need(
        isinstance(stop_ev, dict)
        and done_obj.get('stop') == stop_ev
        and stop_ev.get('fullyIdle') is True
        and stop_ev.get('terminationReason') == 'NO_TOOL_CALL',
        'STOP_MISMATCH',
    )

    # 6. E01/E07: Legacy permit MUST exist, match schema + historical expiry, be expired, and remain unchanged
    now_str = utc_text() if now is None else now
    permit_evidence = _verify_legacy_permit(
        loop_dir,
        now_str,
        expected_permit_expiry=expected_permit_expiry,
        expected_permit_sha256=expected_permit_sha256,
        expected_permit_evidence=expected_permit_evidence,
    )

    # 7. Lock files presence, integrity, and identity binding
    lock_integrity = capture_lock_integrity(ws, read_bytes=read_lock_bytes)
    if expected_lock_identities is not None:
        _verify_lock_identities(ws, expected_lock_identities)

    _remaining_budget(deadline)
    return {
        'quiescence': quiescence,
        'halt_preserved': True,
        'halt_sha256': halt_sha,
        'halt_reason': EXPECTED_HALT_REASON,
        'hashes_verified': len(verified_hashes),
        'active_slots_absent': len(ACTIVE_SLOT_FILES),
        'pending_jobs': 0,
        'last_issue': 16,
        'permit_expired': True,
        'permit_evidence': permit_evidence,
        'lock_integrity': lock_integrity,
    }


# ---------------------------------------------------------------------------
# B. Fresh READY-Only Session & Single-Use Admission (E05)
# ---------------------------------------------------------------------------
def assert_ready_only_invariants(store):
    """Verify strict READY-only invariants: zero authorization, zero dispatch,
    zero journal binding, real adapter disabled, both steps at NEW.
    """
    need(isinstance(store, AuthorityStore), 'STORE_REQUIRED')
    need(store.manifest.get('real_adapter_enabled') is False, 'REAL_ADAPTER_MUST_BE_DISABLED')
    need(store.plan.get('mode') == 'LIVE_PROPOSAL_NOT_AUTHORIZED', 'PLAN_MODE_MUST_BE_UNAUTHOZIED_PROPOSAL')
    snap = store.snapshot()
    need(snap['status'] == 'READY_NO_DISPATCH', 'SESSION_NOT_READY_NO_DISPATCH:' + snap['status'])
    need(snap['permit'] is None, 'PERMIT_MUST_BE_NONE')
    need(snap['active_reservation'] is None, 'ACTIVE_RESERVATION_MUST_BE_NONE')
    need(snap['journal_path'] is None, 'JOURNAL_MUST_BE_UNBOUND')
    need(snap['used_journal_seqs'] == [], 'JOURNAL_SEQS_MUST_BE_EMPTY')
    need(
        len(snap['steps']) == 2
        and snap['steps'][0]['step'] == 'A'
        and snap['steps'][0]['phase'] == 'NEW'
        and snap['steps'][1]['step'] == 'B'
        and snap['steps'][1]['phase'] == 'NEW',
        'STEPS_MUST_BE_NEW',
    )
    return snap


def check_ready_session_admission(store, now, *, session_dir=None):
    """Restart/admission gate for READY-only sessions (E05).
    Rejects terminal sessions, incomplete steps, dangling active leases,
    or a pre-lease crash where `session.admitted` already exists.
    """
    snap = store.check_restart_admission_gate(now)
    leases = snap.get('leases', {})
    for role in ('controller', 'watcher'):
        rec_lease = leases.get(role)
        if isinstance(rec_lease, dict) and rec_lease.get('active') is True:
            store.halt('INTERRUPTED_READY_LEASE_AFTER_CRASH', now)
            raise Invalid('HALT_RECONCILE_REQUIRED')
    if session_dir is not None:
        admitted_marker = Path(session_dir) / 'session.admitted'
        if os.path.lexists(admitted_marker):
            store.halt('INTERRUPTED_BEFORE_LEASE_ACQUISITION', now)
            raise Invalid('HALT_RECONCILE_REQUIRED')
    return assert_ready_only_invariants(store)


def create_fresh_ready_session(
    *,
    session_dir,
    workspace,
    candidate_sha256,
    now=None,
):
    """Create a brand-new isolated READY-only session (Authority DB, manifest,
    draft plan). Never reuses an existing DB or directory.
    """
    ws = _canonical_path(workspace, is_dir=True)
    sdir = Path(session_dir).absolute()
    need(not sdir.exists(), 'SESSION_DIR_ALREADY_EXISTS')
    sdir.mkdir(parents=True, exist_ok=False)
    sdir = _canonical_path(sdir, is_dir=True)

    now_str = utc_text() if now is None else now
    plan = make_plan(now_str, candidate_sha256)
    session_id = str(uuid.uuid4())
    db_uuid = str(uuid.uuid4())
    controller_role_id = str(uuid.uuid4())
    watcher_role_id = str(uuid.uuid4())
    db_path = sdir / 'authority.db'

    manifest = build_session_manifest(
        session_id=session_id,
        workspace_path=ws,
        authority_db_path=db_path,
        authority_db_uuid=db_uuid,
        plan=plan,
        candidate_sha256=candidate_sha256,
        controller_role_id=controller_role_id,
        watcher_role_id=watcher_role_id,
        real_adapter_enabled=False,
    )

    plan_path = sdir / 'plan.json'
    manifest_path = sdir / 'manifest.json'
    with plan_path.open('xb') as f:
        f.write(canonical(plan))
    with manifest_path.open('xb') as f:
        f.write(canonical(manifest))

    store = AuthorityStore.initialize(manifest, plan, now_str)
    assert_ready_only_invariants(store)
    return {
        'session_dir': sdir,
        'plan_path': plan_path,
        'manifest_path': manifest_path,
        'authority_db_path': db_path,
        'plan': plan,
        'manifest': manifest,
        'store': store,
    }


# ---------------------------------------------------------------------------
# C & D. READY-Only Coordinator (Offline Harness + Operational Entrypoint)
# ---------------------------------------------------------------------------
class ReadyOnlyCoordinator:
    """Orchestrates HALT-preserving READY-only dual-to-role handoff and
    bounded two-process handshake with controlled shutdown.

    NOTE: Constructor hooks (`quiescence_checker`, `expected_hashes`,
    `expected_halt_sha256`, `clock`, `verify_package`) and `run()` overrides
    (`existing_session`, `watcher_env`, `watcher_launcher`, `mid_session_hook`,
    `cleanup_budget_seconds`) are for OFFLINE FIXTURE TESTING ONLY.
    For operational invocation without overrides, use
    `run_operational_ready_handshake()`.

    Zero network paths, zero publisher paths, zero AI dispatch paths,
    zero permit issuance paths. Direct subprocess != real Antigravity Sidecar
    (platform_handshake_status = PENDING_PLATFORM_HANDSHAKE).
    """

    def __init__(
        self,
        *,
        legacy_root,
        candidate_sha256,
        project_dir,
        quiescence_checker=None,
        expected_hashes=None,
        expected_halt_sha256=EXPECTED_HALT_SHA256,
        expected_permit_expiry=EXPECTED_LEGACY_PERMIT_EXPIRY,
        expected_permit_sha256=None,
        clock=utc_text,
        allow_real_legacy_workspace=False,
        verify_package=False,
        package_dir=PKG_DIR,
    ):
        self.legacy_root = _canonical_path(legacy_root, is_dir=True)
        self.workspace = _canonical_path(self.legacy_root / 'AI_AGENT_BRIDGE_AB1_1A', is_dir=True)
        if not allow_real_legacy_workspace:
            need(self.workspace != REAL_LEGACY_WORKSPACE, 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_OFFLINE_MODE')
        self.candidate_sha256 = candidate_sha256
        self.project_dir = _canonical_path(project_dir, is_dir=True)
        self.quiescence_checker = quiescence_checker
        self.expected_hashes = expected_hashes
        self.expected_halt_sha256 = expected_halt_sha256
        self.expected_permit_expiry = expected_permit_expiry
        self.expected_permit_sha256 = expected_permit_sha256
        self.clock = clock
        self.allow_real_legacy_workspace = allow_real_legacy_workspace
        self.verify_package = bool(verify_package)
        self.package_dir = Path(package_dir).resolve()

    def _verify_legacy(
        self,
        *,
        read_lock_bytes=True,
        expected_permit_evidence=None,
        expected_lock_identities=None,
        deadline=None,
    ):
        return verify_legacy_isolation_evidence(
            self.legacy_root,
            now=self.clock(),
            quiescence_checker=self.quiescence_checker,
            expected_hashes=self.expected_hashes,
            expected_halt_sha256=self.expected_halt_sha256,
            expected_permit_expiry=self.expected_permit_expiry,
            expected_permit_sha256=self.expected_permit_sha256,
            expected_permit_evidence=expected_permit_evidence,
            expected_lock_identities=expected_lock_identities,
            allow_real_legacy_workspace=self.allow_real_legacy_workspace,
            read_lock_bytes=read_lock_bytes,
            deadline=deadline,
        )

    @staticmethod
    def _default_watcher_command(
        *,
        manifest_path,
        plan_path,
        project_dir,
        hold_seconds,
        ready_file,
        stop_file,
    ):
        r03_entry = PKG_DIR / 'unified_live_candidate.py'
        need(r03_entry.is_file(), 'UNIFIED_CANDIDATE_MISSING')
        return [
            sys.executable,
            '-B',
            str(r03_entry),
            '--mode', 'ready-handshake',
            '--manifest', str(manifest_path),
            '--plan', str(plan_path),
            '--role', 'watcher',
            '--project-dir', str(project_dir),
            '--hold-seconds', f'{hold_seconds:.2f}',
            '--ready-file', str(ready_file),
            '--stop-file', str(stop_file),
        ]

    @staticmethod
    def _verify_watcher_ready_payload(payload, *, manifest, expected_pid):
        need(isinstance(payload, dict), 'READY_PAYLOAD_INVALID')
        need(payload.get('status') == 'READY_NO_DISPATCH', 'WATCHER_NOT_READY')
        need(payload.get('persistent_ready') is True, 'WATCHER_NOT_PERSISTENT_READY')
        need(payload.get('lease_held') is True, 'WATCHER_LEASE_NOT_REPORTED')
        need(payload.get('role') == 'watcher', 'WATCHER_ROLE_MISMATCH')
        need(payload.get('session_id') == manifest['session_id'], 'WATCHER_SESSION_MISMATCH')
        need(payload.get('real_adapter_enabled') is False, 'REAL_ADAPTER_MUST_BE_DISABLED')
        need(payload.get('live_authorization') == 'DISABLED', 'LIVE_AUTH_MUST_BE_DISABLED')
        need(payload.get('github_requests') == 0, 'UNEXPECTED_GITHUB_REQUESTS')
        need(payload.get('ai_dispatch') == 0, 'UNEXPECTED_AI_DISPATCH')
        need(type(payload.get('pid')) is int and payload['pid'] == expected_pid, 'WATCHER_PID_MISMATCH')
        need(payload['pid'] != os.getpid(), 'WATCHER_PID_SAME_AS_CONTROLLER')
        need(isinstance(payload.get('lease_id'), str) and len(payload['lease_id']) >= 16, 'WATCHER_LEASE_ID_INVALID')

    @staticmethod
    def _verify_watcher_stdout_events(stdout_text, *, manifest, expected_pid, expected_lease_id):
        """E02: Verify ordered Watcher stdout JSON events (READY_NO_DISPATCH -> READY_HANDSHAKE_EXITED)."""
        lines = [ln.strip() for ln in (stdout_text or '').splitlines() if ln.strip()]
        need(len(lines) >= 2, 'WATCHER_STDOUT_EVENTS_INCOMPLETE')
        try:
            ev_ready = json.loads(lines[0])
            ev_exit = json.loads(lines[-1])
        except Exception:
            raise Invalid('WATCHER_STDOUT_JSON_INVALID') from None
        need(
            isinstance(ev_ready, dict)
            and ev_ready.get('status') == 'READY_NO_DISPATCH'
            and ev_ready.get('role') == 'watcher'
            and ev_ready.get('session_id') == manifest['session_id']
            and ev_ready.get('pid') == expected_pid
            and ev_ready.get('lease_id') == expected_lease_id
            and ev_ready.get('github_requests') == 0
            and ev_ready.get('ai_dispatch') == 0
            and ev_ready.get('live_authorization') == 'DISABLED',
            'WATCHER_STDOUT_READY_MISMATCH',
        )
        need(
            isinstance(ev_exit, dict)
            and ev_exit.get('status') == 'READY_HANDSHAKE_EXITED'
            and ev_exit.get('role') == 'watcher'
            and ev_exit.get('session_id') == manifest['session_id']
            and ev_exit.get('lease_held') is False,
            'WATCHER_STDOUT_EXIT_MISMATCH',
        )
        return ['READY_NO_DISPATCH', 'READY_HANDSHAKE_EXITED'], ev_ready, ev_exit

    @staticmethod
    def _emergency_cleanup_child(proc, stop_file, *, budget_seconds):
        """E03: Separate bounded emergency cleanup budget. Always verifies child
        process exit after kill(); returns True if exited, False if uncertain.
        """
        if proc is None:
            return True
        if proc.poll() is not None:
            return True
        cleanup_deadline = time.monotonic() + float(budget_seconds)
        try:
            if stop_file is not None and not os.path.lexists(stop_file):
                stop_file.write_bytes(b'STOP_ON_ABORT\n')
        except Exception:
            pass
        rem = cleanup_deadline - time.monotonic()
        if rem > 0.05:
            try:
                proc.wait(timeout=min(1.5, rem))
                if proc.poll() is not None:
                    return True
            except Exception:
                pass
        rem = cleanup_deadline - time.monotonic()
        if proc.poll() is None and rem > 0.05:
            try:
                proc.terminate()
                proc.wait(timeout=min(1.5, rem))
                if proc.poll() is not None:
                    return True
            except Exception:
                pass
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
            rem = max(0.2, cleanup_deadline - time.monotonic())
            try:
                proc.wait(timeout=rem)
            except Exception:
                pass
        return proc.poll() is not None

    def run(
        self,
        *,
        session_dir=None,
        existing_session=None,
        hold_seconds=5.0,
        session_timeout_seconds=20.0,
        watcher_env=None,
        watcher_launcher=None,
        mid_session_hook=None,
        cleanup_budget_seconds=EMERGENCY_CLEANUP_BUDGET_SECONDS,
        agentapi_canary_log=None,
    ):
        """Execute a complete bounded READY-only handshake & controlled shutdown."""
        need(MIN_READY_HOLD_SECONDS <= hold_seconds <= MAX_READY_HOLD_SECONDS, 'HOLD_SECONDS_OUT_OF_RANGE')
        need(
            hold_seconds < session_timeout_seconds <= MAX_SESSION_TIMEOUT_SECONDS,
            'SESSION_TIMEOUT_OUT_OF_RANGE',
        )
        need(0.2 <= cleanup_budget_seconds <= EMERGENCY_CLEANUP_BUDGET_SECONDS, 'CLEANUP_BUDGET_OUT_OF_RANGE')
        need((session_dir is None) != (existing_session is None), 'SESSION_SOURCE_AMBIGUOUS')

        session_deadline = time.monotonic() + session_timeout_seconds

        # Hardening #1: Verify runtime package manifest integrity at admission when enabled
        verified_pkg_sha = None
        if self.verify_package:
            verified_pkg_sha = verify_package_manifest_integrity(
                self.package_dir, expected_sha256=self.candidate_sha256
            )
            _remaining_budget(session_deadline)

        # Pre-lease legacy isolation gate (E01 permit + HALT + 6/6 hashes + locks + quiescence)
        pre_evidence = self._verify_legacy(read_lock_bytes=True, deadline=session_deadline)
        lock_before = pre_evidence['lock_integrity']
        permit_before = pre_evidence['permit_evidence']

        # E05: Validate identity of existing_session BEFORE touching DB; never mutate unrelated DB
        if existing_session is not None:
            manifest = existing_session['manifest']
            plan = existing_session['plan']
            manifest_path = Path(existing_session['manifest_path']).absolute()
            plan_path = Path(existing_session['plan_path']).absolute()
            sdir = _canonical_path(existing_session['session_dir'], is_dir=True)
            validate_session_manifest(manifest, plan=plan, candidate_sha256=self.candidate_sha256)
            store = AuthorityStore(manifest, plan)
            check_ready_session_admission(store, self.clock(), session_dir=sdir)
        else:
            created = create_fresh_ready_session(
                session_dir=session_dir,
                workspace=self.workspace,
                candidate_sha256=self.candidate_sha256,
                now=self.clock(),
            )
            manifest = created['manifest']
            plan = created['plan']
            manifest_path = created['manifest_path']
            plan_path = created['plan_path']
            sdir = created['session_dir']
            store = created['store']

        # Session is now identity-verified & admitted -> single-use fail-closed from here on (E05)
        admitted_marker = sdir / 'session.admitted'
        ready_file = sdir / 'watcher.ready.json'
        stop_file = sdir / 'watcher.stop'

        handoff = None
        proc = None
        clean_success = False
        failure_reason = None
        cleanup_uncertain = False
        lease_release_failed = False
        halt_persist_uncertain = False
        persistence_uncertain = False
        terminal_abandoned_committed = False

        try:
            _remaining_budget(session_deadline)
            # E05: Write single-use admission marker BEFORE acquiring any lease (detects pre-lease crash)
            try:
                with admitted_marker.open('xb') as f:
                    f.write(canonical({
                        'session_id': manifest['session_id'],
                        'authority_db_uuid': manifest['authority_db_uuid'],
                        'admitted_at': self.clock(),
                    }))
            except FileExistsError:
                raise Invalid('INTERRUPTED_BEFORE_LEASE_ACQUISITION') from None

            # E05: Stale READY/STOP receipt checks are INSIDE fail-closed try block
            need(not os.path.lexists(ready_file), 'STALE_READY_FILE_FORBIDDEN')
            need(not os.path.lexists(stop_file), 'STALE_STOP_FILE_FORBIDDEN')

            handoff = DualToRoleHandoff(
                self.workspace,
                manifest['session_id'],
                manifest['authority_db_uuid'],
                store,
            )
            watch_lock_path = canonical_role_lock_path(self.workspace, 'watcher')
            recycle_lock_path = canonical_role_lock_path(self.workspace, 'controller')

            # 1. Acquire Dual Lease in legacy order (recycle -> watch)
            _remaining_budget(session_deadline)
            handoff.acquire_dual()

            # 2. Re-verify legacy evidence (including permit & lock identities) under Dual Lease
            self._verify_legacy(
                read_lock_bytes=False,
                expected_permit_evidence=permit_before,
                expected_lock_identities=lock_before,
                deadline=session_deadline,
            )
            assert_ready_only_invariants(store)

            # 3. Hand over ONLY Watch Lock; Controller retains Recycle Lock
            controller_lease = handoff.handover_watcher_lock(old_launchers_disabled=True)
            _verify_lock_identities(self.workspace, lock_before)
            ctrl_rec = store.get_lease('controller')
            watch_rec_before = store.get_lease('watcher')
            need(
                isinstance(ctrl_rec, dict)
                and ctrl_rec['active'] is True
                and ctrl_rec['pid'] == os.getpid()
                and ctrl_rec['role_id'] == manifest['controller_role_id'],
                'CONTROLLER_LEASE_RECORD_INVALID',
            )
            need(
                isinstance(watch_rec_before, dict) and watch_rec_before['active'] is False,
                'WATCHER_LOCK_NOT_RELEASED_ON_HANDOVER',
            )

            # 4. Launch Watcher process in READY-only handshake mode
            _remaining_budget(session_deadline)
            watcher_launched_at = time.monotonic()
            if watcher_launcher is not None:
                need(callable(watcher_launcher), 'WATCHER_LAUNCHER_INVALID')
                proc = watcher_launcher(
                    manifest_path=manifest_path,
                    plan_path=plan_path,
                    project_dir=self.project_dir,
                    hold_seconds=hold_seconds,
                    ready_file=ready_file,
                    stop_file=stop_file,
                )
            else:
                cmd = self._default_watcher_command(
                    manifest_path=manifest_path,
                    plan_path=plan_path,
                    project_dir=self.project_dir,
                    hold_seconds=hold_seconds,
                    ready_file=ready_file,
                    stop_file=stop_file,
                )
                env = os.environ.copy() if watcher_env is None else dict(watcher_env)
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                )

            # 5. Wait for Watcher READY signal within single monotonic session deadline
            ready_deadline = min(session_deadline, time.monotonic() + min(hold_seconds + 5.0, 15.0))
            while time.monotonic() < ready_deadline:
                if ready_file.is_file() and ready_file.stat().st_size > 0:
                    break
                if proc.poll() is not None:
                    break
                time.sleep(POLL_INTERVAL_SECONDS)

            _remaining_budget(session_deadline)
            need(ready_file.is_file() and not ready_file.is_symlink(), 'WATCHER_READY_TIMEOUT_OR_FAILED')
            need(proc.poll() is None, 'WATCHER_EXITED_BEFORE_READY_VERIFICATION')
            watcher_ready_at = time.monotonic()

            watcher_ready_payload = _read_json_utf8_sig(ready_file)
            self._verify_watcher_ready_payload(
                watcher_ready_payload,
                manifest=manifest,
                expected_pid=proc.pid,
            )

            # 6. Never trust ready-file alone: verify DB lease AND OS watch.lock BUSY
            watcher_db_lease = store.get_lease('watcher')
            need(
                isinstance(watcher_db_lease, dict)
                and watcher_db_lease['active'] is True
                and watcher_db_lease['pid'] == proc.pid
                and watcher_db_lease['role_id'] == manifest['watcher_role_id']
                and watcher_db_lease['lease_id'] == watcher_ready_payload['lease_id'],
                'WATCHER_DB_LEASE_MISMATCH',
            )
            need(_probe_lock_state(watch_lock_path) == 'BUSY', 'WATCHER_OS_LOCK_NOT_HELD')
            controller_lease.verify(expected_role='controller', expected_store=store)
            _verify_lock_identities(self.workspace, lock_before)

            # Optional mid-session hook (offline test harness only)
            if mid_session_hook is not None:
                mid_session_hook(
                    store=store,
                    controller_lease=controller_lease,
                    proc=proc,
                    ready_file=ready_file,
                    stop_file=stop_file,
                )

            # 7. Mid-session legacy evidence gate (E01 permit + HALT + lock identities + E03 deadline)
            self._verify_legacy(
                read_lock_bytes=False,
                expected_permit_evidence=permit_before,
                expected_lock_identities=lock_before,
                deadline=session_deadline,
            )
            assert_ready_only_invariants(store)

            # 8. E02: Pre-STOP live re-verification (PID alive, DB lease active, OS lock BUSY, hold margin)
            need(proc.poll() is None, 'WATCHER_EXITED_BEFORE_STOP')
            pre_stop_db_lease = store.get_lease('watcher')
            need(
                isinstance(pre_stop_db_lease, dict)
                and pre_stop_db_lease['active'] is True
                and pre_stop_db_lease['pid'] == proc.pid
                and pre_stop_db_lease['role_id'] == manifest['watcher_role_id']
                and pre_stop_db_lease['lease_id'] == watcher_ready_payload['lease_id'],
                'WATCHER_LEASE_INACTIVE_BEFORE_STOP',
            )
            need(_probe_lock_state(watch_lock_path) == 'BUSY', 'WATCHER_OS_LOCK_NOT_HELD_BEFORE_STOP')
            controller_lease.verify(expected_role='controller', expected_store=store)
            _verify_lock_identities(self.workspace, lock_before)

            # Conservative hold-expiry bound anchored at watcher launch (cannot be inflated by delayed READY observation)
            conservative_hold_expiry_mono = watcher_launched_at + hold_seconds
            stop_margin = min(0.35, hold_seconds * 0.2)
            stop_written_mono = time.monotonic()
            need(
                stop_written_mono < conservative_hold_expiry_mono - stop_margin,
                'WATCHER_HOLD_WINDOW_EXHAUSTED_BEFORE_STOP',
            )
            _remaining_budget(session_deadline)

            # Issue session-bound STOP file (note: R03 ready_entrypoint only checks existence, no child STOP ack)
            stop_receipt = {
                'action': 'STOP_READY_HANDSHAKE',
                'session_id': manifest['session_id'],
                'watcher_pid': proc.pid,
                'watcher_lease_id': watcher_ready_payload['lease_id'],
                'issued_at': self.clock(),
            }
            with stop_file.open('xb') as f:
                f.write(canonical(stop_receipt))

            # Wait for bounded Watcher exit within remaining session deadline
            rem_shutdown = _remaining_budget(session_deadline, 'WATCHER_SHUTDOWN_TIMEOUT')
            try:
                watcher_stdout, watcher_stderr = proc.communicate(timeout=rem_shutdown)
            except subprocess.TimeoutExpired:
                raise Invalid('WATCHER_SHUTDOWN_TIMEOUT') from None

            exit_mono = time.monotonic()
            _remaining_budget(session_deadline)
            need(proc.returncode == 0, 'WATCHER_EXIT_NONZERO:' + str(proc.returncode))

            # E02 / R3: Confirm exit occurred after STOP and before conservative launch-anchored hold expiry
            need(exit_mono >= stop_written_mono, 'WATCHER_EXIT_BEFORE_STOP_ORDER')
            need(exit_mono < conservative_hold_expiry_mono, 'WATCHER_NATURAL_TIMEOUT_AMBIGUOUS')
            stdout_events, ev_ready_stdout, _ = self._verify_watcher_stdout_events(
                watcher_stdout,
                manifest=manifest,
                expected_pid=proc.pid,
                expected_lease_id=watcher_ready_payload['lease_id'],
            )

            # Hardening #4: Verify child boundary canary when supplied (explicitly bounded scope)
            canary_checked = agentapi_canary_log is not None
            if canary_checked:
                need(not os.path.lexists(agentapi_canary_log), 'UNEXPECTED_AGENTAPI_INVOCATION')

            # 9. Verify Watcher lease inactive and OS watch.lock released
            watch_rec_after = store.get_lease('watcher')
            need(
                isinstance(watch_rec_after, dict) and watch_rec_after['active'] is False,
                'WATCHER_LEASE_STILL_ACTIVE',
            )
            need(_probe_lock_state(watch_lock_path) == 'FREE', 'WATCHER_OS_LOCK_STILL_HELD')

            # 10. Release Controller lease and verify inactive + recycle lock free
            handoff.close()
            ctrl_rec_after = store.get_lease('controller')
            need(
                isinstance(ctrl_rec_after, dict) and ctrl_rec_after['active'] is False,
                'CONTROLLER_LEASE_STILL_ACTIVE',
            )
            need(_probe_lock_state(recycle_lock_path) == 'FREE', 'CONTROLLER_OS_LOCK_STILL_HELD')

            # 11. E04: Post-shutdown evidence gate MUST pass BEFORE closing AuthorityStore as ABANDONED
            post_evidence = self._verify_legacy(
                read_lock_bytes=True,
                expected_permit_evidence=permit_before,
                expected_lock_identities=lock_before,
                deadline=session_deadline,
            )
            lock_after = post_evidence['lock_integrity']
            permit_after = post_evidence['permit_evidence']
            need(lock_before == lock_after, 'LOCK_FILE_INTEGRITY_CHANGED')
            need(permit_before == permit_after, 'LEGACY_PERMIT_CHANGED')

            # 12. E06: Check deadline BEFORE and AFTER AuthorityStore finalization + verify terminal readback
            _remaining_budget(session_deadline, 'FINALIZATION_DEADLINE_EXCEEDED_BEFORE_CLOSE')
            try:
                terminal_status = store.close_on_exit(self.clock(), abandoned=True)
                readback_snap = store.snapshot()
            except BaseException:
                persistence_uncertain = True
                raise
            need(
                terminal_status == 'ABANDONED'
                and terminal_status in TERMINAL_SESSION_STATES
                and readback_snap.get('status') == 'ABANDONED',
                'TERMINAL_PERSISTENCE_READBACK_MISMATCH',
            )
            terminal_abandoned_committed = True
            if time.monotonic() >= session_deadline:
                raise Invalid('FINALIZATION_LATE_AFTER_DEADLINE_COMMITTED_ABANDONED')

            clean_success = True
            return {
                'status': 'READY_HANDSHAKE_COMPLETE_CLOSED',
                'execution_mode': 'DIRECT_SUBPROCESS_OFFLINE_ONLY',
                'platform_handshake_status': 'PENDING_PLATFORM_HANDSHAKE',
                'deadline_enforcement_scope': 'COOPERATIVE_CHECKPOINTS_BOUNDED_NOT_HARD_REALTIME',
                'session_id': manifest['session_id'],
                'authority_db_uuid': manifest['authority_db_uuid'],
                'authority_terminal_status': terminal_status,
                'terminal_readback_verified': True,
                'package_manifest_verified': self.verify_package,
                'package_manifest_sha256': verified_pkg_sha,
                'watcher_pid': proc.pid,
                'watcher_lease_id': watcher_ready_payload['lease_id'],
                'watcher_db_lease_verified': True,
                'watcher_os_lock_verified': True,
                'controller_lease_released': True,
                'watcher_lease_released': True,
                'shutdown_evidence': {
                    'shutdown_classification': 'BOUNDED_EXIT_BEFORE_CONSERVATIVE_HOLD_BOUND_UNACKED_BY_CHILD',
                    'stop_receipt_consumption_verified': False,
                    'stop_ack_limitation': 'R03_CORE_READY_ENTRYPOINT_CHECKS_STOP_FILE_EXISTS_ONLY_NO_CHILD_ACK',
                    'pre_stop_pid_alive': True,
                    'pre_stop_db_lease_active': True,
                    'pre_stop_os_lock_busy': True,
                    'controlled_stop_before_hold_expiry': True,
                    'stdout_events': stdout_events,
                    'watcher_launched_to_exit_seconds': round(exit_mono - watcher_launched_at, 4),
                    'stop_to_exit_seconds': round(exit_mono - stop_written_mono, 4),
                },
                'halt_preserved': True,
                'halt_sha256': post_evidence['halt_sha256'],
                'permit_expired': True,
                'permit_sha256': permit_after['sha256'],
                'permit_evidence': permit_after,
                'lock_file_integrity': 'MATCH',
                'child_agentapi_invocations': 0 if canary_checked else None,
                'zero_effect_evidence': {
                    'coordinator_static_no_network_imports': True,
                    'child_stdout_reported_github_requests': ev_ready_stdout['github_requests'],
                    'child_stdout_reported_ai_dispatch': ev_ready_stdout['ai_dispatch'],
                    'child_stdout_reported_live_authorization': ev_ready_stdout['live_authorization'],
                    'agentapi_canary_checked': canary_checked,
                    'agentapi_canary_invocations': 0 if canary_checked else None,
                    'evidence_scope_note': 'COOPERATIVE_BOUNDARY_CHECKS_NOT_OS_NETWORK_SANDBOX',
                },
                'real_adapter_enabled': False,
                'live_authorization': ev_ready_stdout['live_authorization'],
                'github_requests': ev_ready_stdout['github_requests'],
                'ai_dispatch': ev_ready_stdout['ai_dispatch'],
                'watcher_stdout': redact_text(watcher_stdout),
                'watcher_stderr': redact_text(watcher_stderr),
            }
        except BaseException as exc:
            failure_reason = str(exc) if isinstance(exc, Invalid) else type(exc).__name__
            raise
        finally:
            if not clean_success and proc is not None:
                exited = self._emergency_cleanup_child(
                    proc, stop_file, budget_seconds=cleanup_budget_seconds
                )
                if not exited:
                    cleanup_uncertain = True
            if proc is not None:
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
            if handoff is not None:
                try:
                    handoff.close()
                except Exception:
                    lease_release_failed = True
            if not clean_success and not terminal_abandoned_committed:
                halt_code = (
                    'CLEANUP_CHILD_EXIT_UNVERIFIED_BLOCKED_UNCERTAIN_NO_RETRY'
                    if cleanup_uncertain
                    else (
                        'LEASE_RELEASE_FAILED_BLOCKED_UNCERTAIN_NO_RETRY'
                        if lease_release_failed
                        else (failure_reason or 'READY_COORDINATOR_ABORTED')
                    )
                )
                try:
                    store.halt(halt_code, self.clock())
                    rb = store.snapshot()
                    if rb.get('status') not in TERMINAL_SESSION_STATES:
                        halt_persist_uncertain = True
                except Exception:
                    halt_persist_uncertain = True
            if cleanup_uncertain or lease_release_failed or halt_persist_uncertain or persistence_uncertain:
                raise Invalid('BLOCKED_UNCERTAIN_NO_RETRY')


def run_operational_ready_handshake(
    *,
    legacy_root,
    session_dir,
    project_dir,
    expected_package_manifest_sha256,
    expected_permit_sha256,
    hold_seconds=5.0,
    session_timeout_seconds=20.0,
    allow_real_legacy_workspace=False,
):
    """Operational READY-only entrypoint isolated from ALL test hooks/overrides.

    - Requires externally reviewed & pinned `expected_package_manifest_sha256`
      (never self-derives expected hash from the mutable running package).
    - Requires independently acquired & approved `expected_permit_sha256`
      alongside historical expiry `2026-11-30T11:49:08Z`.
    - Uses real Windows quiescence check (`default_windows_quiescence_check`).
    - Uses immutable production HALT & 6/6 legacy file hashes.
    - Uses real UTC clock (`utc_text`) and fresh single-use `session_dir` only.
    - Still reports `platform_handshake_status='PENDING_PLATFORM_HANDSHAKE'`.
    """
    need(
        isinstance(expected_package_manifest_sha256, str)
        and re.fullmatch(r'[a-f0-9]{64}', expected_package_manifest_sha256) is not None,
        'APPROVED_PACKAGE_MANIFEST_HASH_REQUIRED',
    )
    need(
        isinstance(expected_permit_sha256, str)
        and re.fullmatch(r'[a-f0-9]{64}', expected_permit_sha256) is not None,
        'APPROVED_PERMIT_BASELINE_HASH_REQUIRED',
    )
    verified_sha = verify_package_manifest_integrity(
        PKG_DIR, expected_sha256=expected_package_manifest_sha256
    )
    coord = ReadyOnlyCoordinator(
        legacy_root=legacy_root,
        candidate_sha256=verified_sha,
        project_dir=project_dir,
        quiescence_checker=default_windows_quiescence_check,
        expected_hashes=EXPECTED_LEGACY_FILE_HASHES,
        expected_halt_sha256=EXPECTED_HALT_SHA256,
        expected_permit_expiry=EXPECTED_LEGACY_PERMIT_EXPIRY,
        expected_permit_sha256=expected_permit_sha256,
        clock=utc_text,
        allow_real_legacy_workspace=allow_real_legacy_workspace,
        verify_package=True,
        package_dir=PKG_DIR,
    )
    return coord.run(
        session_dir=session_dir,
        hold_seconds=hold_seconds,
        session_timeout_seconds=session_timeout_seconds,
    )
