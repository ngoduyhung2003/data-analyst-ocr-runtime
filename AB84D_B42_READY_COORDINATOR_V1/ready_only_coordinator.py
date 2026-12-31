"""AB84D B4.2a — READY-only Coordinator (HALT-Preserving, Zero-Dispatch, Offline Candidate).

Supplementary coordinator built on top of the unmodified R03 baseline:
- Dedicated legacy isolation evidence gate preserving HALT as immutable evidence
  (exact SHA-256 and reason REVIEW_REQUIRED_NO_RETRY) without modifying
  owner_review.local_slot() or LIVE admission gates.
- Fresh isolated READY-only session (new Authority DB, manifest, draft plan)
  with permit=None, no active reservation, both steps at NEW, unbound journal,
  real_adapter_enabled=False, and zero network/publisher/dispatch paths.
- DualToRoleHandoff & LiveRoleLease orchestration: acquires both legacy locks
  in canonical order, re-verifies evidence under Dual Lease, hands over ONLY
  watch.lock while retaining recycle lock, verifies Watcher PID/role/session/DB
  lease AND actual OS lock ownership (never trusting ready-file alone).
- Controlled shutdown: stops Watcher via stop-file within bounded timeout,
  verifies Watcher exit and inactive lease record, releases Controller lease,
  closes AuthorityStore to an irreversible terminal state, and re-verifies
  HALT, archive, lock, and slot integrity before/after.

NEVER activates R03 LIVE, NEVER issues permits (not even rehearsal), NEVER
modifies HALT/Scheduler/sidecar.json, NEVER retries old tasks, NEVER calls
GitHub API or agentapi.
"""
import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from cutover_lock_gate import LOCKS
from https_rehearsal import utc_text
from owner_review import make_plan
from plan_protocol import Invalid, canonical, load, need, timestamp
from unified_live_candidate import (
    ACTIVE_SLOT_FILES,
    AuthorityStore,
    DualToRoleHandoff,
    LiveRoleLease,
    TERMINAL_SESSION_STATES,
    build_session_manifest,
    canonical_role_lock_path,
    redact_text,
    validate_session_manifest,
)

# ---------------------------------------------------------------------------
# Immutable B4.1c / B4.2a Constants
# ---------------------------------------------------------------------------
REAL_LEGACY_WORKSPACE = Path(r'D:\AI-SYSTEM\AI_AGENT_BRIDGE_AB1_1A').absolute()

EXPECTED_HALT_SHA256 = 'afe095b923a9fae93a734cde9bf4d602a0f34c30eabc69a7ef45ec6fb7ecddc0'
EXPECTED_HALT_REASON = 'REVIEW_REQUIRED_NO_RETRY'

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
# Low-level Helpers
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


def _is_lock_busy(lock_path):
    """Non-blocking probe to check whether an OS lock is currently held by another process.
    Does not create, delete, or modify lock file content.
    """
    p = _canonical_path(lock_path, is_dir=False)
    with p.open('r+b') as fh:
        st = os.fstat(fh.fileno())
        need(os.path.samestat(st, p.stat()), 'LOCK_REPLACED')
        if os.name == 'nt':
            import msvcrt
            need(st.st_size >= 1, 'WINDOWS_LOCK_BYTE_MISSING')
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            try:
                need(os.path.samestat(st, p.stat()), 'LOCK_REPLACED')
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            return False
        else:
            import fcntl
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            try:
                need(os.path.samestat(st, p.stat()), 'LOCK_REPLACED')
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            return False


def capture_lock_integrity(workspace, *, read_bytes=True):
    """Capture immutable integrity metadata for both legacy lock files.
    When `read_bytes=False` (used while Windows mandatory byte-0 locks are
    actively held), checks canonical path, non-symlink, and stat metadata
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
            try:
                entry['sha256'] = hashlib.sha256(lp.read_bytes()).hexdigest()
            except PermissionError:
                raise Invalid('LEGACY_LOCK_BUSY') from None
        snap[rel] = entry
    return snap


# ---------------------------------------------------------------------------
# A. Dedicated Legacy Isolation Evidence Gate (HALT-Preserving)
# ---------------------------------------------------------------------------
def default_windows_quiescence_check():
    """Real Windows quiescence check (no mocked/fabricated quiescence data).
    Verifies root Scheduled Task Disabled, zero legacy/unidentified Python
    processes, and old Watcher PID 24276 absent.
    """
    need(os.name == 'nt', 'WINDOWS_QUIESCENCE_CHECK_REQUIRED')
    exe = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    need(exe.is_file(), 'POWERSHELL_NOT_FOUND')
    proc = subprocess.run(
        [str(exe), '-NoProfile', '-NonInteractive', '-Command', _PS_QUIESCENCE_CHECK],
        capture_output=True,
        timeout=15,
        check=False,
    )
    need(proc.returncode == 0, 'QUIESCENCE_PROBE_FAILED')
    try:
        data = json.loads(proc.stdout.decode('utf-8-sig'))
    except Exception:
        raise Invalid('QUIESCENCE_OUTPUT_INVALID') from None
    return data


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


def verify_legacy_isolation_evidence(
    legacy_root,
    *,
    now=None,
    quiescence_checker=None,
    expected_hashes=None,
    expected_halt_sha256=EXPECTED_HALT_SHA256,
    allow_real_legacy_workspace=False,
    read_lock_bytes=True,
):
    """Dedicated READY-only legacy isolation gate (B4.2a).

    Preserves HALT as immutable evidence (exact SHA-256 and reason
    REVIEW_REQUIRED_NO_RETRY). Does NOT modify owner_review.local_slot() or
    any LIVE admission gate.
    """
    root = _canonical_path(legacy_root, is_dir=True)
    ws = _canonical_path(root / 'AI_AGENT_BRIDGE_AB1_1A', is_dir=True)
    if not allow_real_legacy_workspace:
        need(ws != REAL_LEGACY_WORKSPACE, 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_OFFLINE_MODE')

    # 1. Quiescence check (real Windows probe by default; never fabricated)
    checker = default_windows_quiescence_check if quiescence_checker is None else quiescence_checker
    need(callable(checker), 'QUIESCENCE_CHECKER_REQUIRED')
    quiescence = _validate_quiescence_result(checker())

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

    # 6. Legacy permit must be expired (if present)
    now_str = utc_text() if now is None else now
    t_now = timestamp(now_str)
    permit_path = loop_dir / 'permit.json'
    if os.path.lexists(permit_path):
        permit_obj = _read_json_utf8_sig(permit_path)
        need(isinstance(permit_obj, dict) and 'expires_at' in permit_obj, 'PERMIT_SHAPE_INVALID')
        t_exp = timestamp(permit_obj['expires_at'])
        need(t_exp <= t_now, 'LEGACY_PERMIT_ACTIVE')

    # 7. Lock files presence and integrity metadata
    lock_integrity = capture_lock_integrity(ws, read_bytes=read_lock_bytes)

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
        'lock_integrity': lock_integrity,
    }


# ---------------------------------------------------------------------------
# B. Fresh READY-Only Session & Invariants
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


def check_ready_session_admission(store, now):
    """Restart/admission gate for READY-only sessions.
    Rejects terminal sessions, incomplete steps, or dangling active leases
    left behind by a hard crash (persisting HALT_RECONCILE_REQUIRED).
    """
    snap = store.check_restart_admission_gate(now)
    leases = snap.get('leases', {})
    for role in ('controller', 'watcher'):
        rec_lease = leases.get(role)
        if isinstance(rec_lease, dict) and rec_lease.get('active') is True:
            store.halt('INTERRUPTED_READY_LEASE_AFTER_CRASH', now)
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
# C & D. READY-Only Coordinator (Lease Orchestration + Controlled Shutdown)
# ---------------------------------------------------------------------------
class ReadyOnlyCoordinator:
    """Orchestrates HALT-preserving READY-only dual-to-role handoff and
    bounded two-process handshake with controlled shutdown.

    Zero network paths, zero publisher paths, zero AI dispatch paths,
    zero permit issuance paths.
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
        clock=utc_text,
        allow_real_legacy_workspace=False,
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
        self.clock = clock
        self.allow_real_legacy_workspace = allow_real_legacy_workspace

    def _verify_legacy(self, *, read_lock_bytes=True):
        return verify_legacy_isolation_evidence(
            self.legacy_root,
            now=self.clock(),
            quiescence_checker=self.quiescence_checker,
            expected_hashes=self.expected_hashes,
            expected_halt_sha256=self.expected_halt_sha256,
            allow_real_legacy_workspace=self.allow_real_legacy_workspace,
            read_lock_bytes=read_lock_bytes,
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
        r03_entry = Path(__file__).resolve().parent / 'unified_live_candidate.py'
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
    ):
        """Execute a complete bounded READY-only handshake & controlled shutdown."""
        need(MIN_READY_HOLD_SECONDS <= hold_seconds <= MAX_READY_HOLD_SECONDS, 'HOLD_SECONDS_OUT_OF_RANGE')
        need(
            hold_seconds < session_timeout_seconds <= MAX_SESSION_TIMEOUT_SECONDS,
            'SESSION_TIMEOUT_OUT_OF_RANGE',
        )
        need((session_dir is None) != (existing_session is None), 'SESSION_SOURCE_AMBIGUOUS')

        session_deadline = time.monotonic() + session_timeout_seconds
        pre_evidence = self._verify_legacy()
        lock_before = pre_evidence['lock_integrity']

        if existing_session is not None:
            manifest = existing_session['manifest']
            plan = existing_session['plan']
            manifest_path = Path(existing_session['manifest_path']).absolute()
            plan_path = Path(existing_session['plan_path']).absolute()
            sdir = _canonical_path(existing_session['session_dir'], is_dir=True)
            validate_session_manifest(manifest, plan=plan, candidate_sha256=self.candidate_sha256)
            store = AuthorityStore(manifest, plan)
            check_ready_session_admission(store, self.clock())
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

        ready_file = sdir / 'watcher.ready.json'
        stop_file = sdir / 'watcher.stop'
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

        proc = None
        clean_success = False
        watcher_stdout = ''
        watcher_stderr = ''
        watcher_ready_payload = None
        watcher_db_lease_during_ready = None

        try:
            # 1. Acquire Dual Lease in legacy order (recycle -> watch)
            handoff.acquire_dual()

            # 2. Re-verify legacy evidence & READY invariants while holding Dual Lease
            self._verify_legacy(read_lock_bytes=False)
            assert_ready_only_invariants(store)

            # 3. Hand over ONLY Watch Lock; Controller retains Recycle Lock
            controller_lease = handoff.handover_watcher_lock(old_launchers_disabled=True)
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

            # 5. Wait for Watcher READY signal within bounded session timeout
            ready_deadline = min(session_deadline, time.monotonic() + min(hold_seconds + 5.0, 15.0))
            while time.monotonic() < ready_deadline:
                if ready_file.is_file() and ready_file.stat().st_size > 0:
                    break
                if proc.poll() is not None:
                    break
                time.sleep(POLL_INTERVAL_SECONDS)

            need(ready_file.is_file() and not ready_file.is_symlink(), 'WATCHER_READY_TIMEOUT_OR_FAILED')
            need(proc.poll() is None, 'WATCHER_EXITED_BEFORE_READY_VERIFICATION')

            watcher_ready_payload = _read_json_utf8_sig(ready_file)
            self._verify_watcher_ready_payload(
                watcher_ready_payload,
                manifest=manifest,
                expected_pid=proc.pid,
            )

            # 6. Never trust ready-file alone: verify DB lease AND actual OS watch.lock held
            watcher_db_lease_during_ready = store.get_lease('watcher')
            need(
                isinstance(watcher_db_lease_during_ready, dict)
                and watcher_db_lease_during_ready['active'] is True
                and watcher_db_lease_during_ready['pid'] == proc.pid
                and watcher_db_lease_during_ready['role_id'] == manifest['watcher_role_id']
                and watcher_db_lease_during_ready['lease_id'] == watcher_ready_payload['lease_id'],
                'WATCHER_DB_LEASE_MISMATCH',
            )
            need(_is_lock_busy(watch_lock_path) is True, 'WATCHER_OS_LOCK_NOT_HELD')

            # Controller must still hold Recycle Lock
            controller_lease.verify(expected_role='controller', expected_store=store)

            # Optional mid-session hook (used by offline tests for fault/tamper injection)
            if mid_session_hook is not None:
                mid_session_hook(
                    store=store,
                    controller_lease=controller_lease,
                    proc=proc,
                    ready_file=ready_file,
                    stop_file=stop_file,
                )

            # 7. Re-verify legacy evidence & READY invariants mid-session
            self._verify_legacy(read_lock_bytes=False)
            assert_ready_only_invariants(store)
            need(time.monotonic() < session_deadline, 'SESSION_TIMEOUT_EXCEEDED')

            # 8. Controlled Shutdown of Watcher via stop-file
            with stop_file.open('xb') as f:
                f.write(b'STOP_READY_HANDSHAKE\n')

            remaining = max(0.1, session_deadline - time.monotonic())
            try:
                watcher_stdout, watcher_stderr = proc.communicate(timeout=remaining)
            except subprocess.TimeoutExpired:
                raise Invalid('WATCHER_SHUTDOWN_TIMEOUT') from None

            need(proc.returncode == 0, 'WATCHER_EXIT_NONZERO:' + str(proc.returncode))

            # 9. Verify Watcher lease inactive and watch.lock released
            watch_rec_after = store.get_lease('watcher')
            need(
                isinstance(watch_rec_after, dict) and watch_rec_after['active'] is False,
                'WATCHER_LEASE_STILL_ACTIVE',
            )
            need(_is_lock_busy(watch_lock_path) is False, 'WATCHER_OS_LOCK_STILL_HELD')

            # 10. Release Controller lease and verify inactive + recycle lock free
            handoff.close()
            ctrl_rec_after = store.get_lease('controller')
            need(
                isinstance(ctrl_rec_after, dict) and ctrl_rec_after['active'] is False,
                'CONTROLLER_LEASE_STILL_ACTIVE',
            )
            need(_is_lock_busy(recycle_lock_path) is False, 'CONTROLLER_OS_LOCK_STILL_HELD')

            # 11. Close AuthorityStore to irreversible terminal state
            terminal_status = store.close_on_exit(self.clock(), abandoned=True)
            need(terminal_status in TERMINAL_SESSION_STATES, 'SESSION_NOT_TERMINAL')

            # 12. Post-shutdown integrity check (HALT, archive, slots, lock integrity)
            post_evidence = self._verify_legacy()
            lock_after = post_evidence['lock_integrity']
            need(lock_before == lock_after, 'LOCK_FILE_INTEGRITY_CHANGED')

            clean_success = True
            return {
                'status': 'READY_HANDSHAKE_COMPLETE_CLOSED',
                'session_id': manifest['session_id'],
                'authority_db_uuid': manifest['authority_db_uuid'],
                'authority_terminal_status': terminal_status,
                'watcher_pid': proc.pid,
                'watcher_lease_id': watcher_ready_payload['lease_id'],
                'watcher_db_lease_verified': True,
                'watcher_os_lock_verified': True,
                'controller_lease_released': True,
                'watcher_lease_released': True,
                'halt_preserved': True,
                'halt_sha256': post_evidence['halt_sha256'],
                'lock_file_integrity': 'MATCH',
                'real_adapter_enabled': False,
                'live_authorization': 'DISABLED',
                'github_requests': 0,
                'ai_dispatch': 0,
                'watcher_stdout': redact_text(watcher_stdout),
                'watcher_stderr': redact_text(watcher_stderr),
            }
        finally:
            if proc is not None and proc.poll() is None:
                try:
                    if not stop_file.exists():
                        stop_file.write_bytes(b'STOP_ON_ABORT\n')
                except Exception:
                    pass
                try:
                    proc.wait(timeout=3.0)
                except Exception:
                    try:
                        proc.terminate()
                        proc.wait(timeout=3.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
            if proc is not None:
                for stream in (proc.stdout, proc.stderr):
                    if stream is not None:
                        try:
                            stream.close()
                        except Exception:
                            pass
            try:
                handoff.close()
            except Exception:
                pass
            if not clean_success:
                try:
                    store.close_on_exit(self.clock(), abandoned=False)
                except Exception:
                    pass
