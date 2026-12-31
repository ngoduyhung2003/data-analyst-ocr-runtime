"""AB84D B4.2b-R01 — External Watcher Integration Adapter (Controller Side).

Corrective revision R01 addressing ADP-E01, ADP-E02, and related hardening
while preserving 100% of R02 (`ready_only_coordinator.py`) and R03
(`unified_live_candidate.py`) unmodified:
- ADP-E01: Synchronizes handoff arming and revocation under `admission_fence.lock`,
  preventing a paused Watcher from acquiring watch.lock or publishing READY
  after Controller timeout/revocation/HALT.
- ADP-E02: Cleanup verifies physical quiescence (admission fence, DB watcher
  lease, OS watch.lock, and process exit) EVEN WHEN `observed_pid is None`
  (pre-READY stall or missing/invalid READY receipt). Never sends STOP to an
  unverified PID, never blind force-kills, and raises
  `BLOCKED_UNCERTAIN_NO_RETRY` + persists HALT if quiescence cannot be proven.
- Related hardening: arm deadline computed from remaining session budget,
  hold duration bound into contract/arm, full process identity verification
  (missing creation time or executable fails closed; POSIX checks executable
  mismatch; pre-STOP checks executable & creation time), revocation & cleanup
  errors verified rather than swallowed.
- Keeps strict 15s READY / 30s session bounds and cooperative deadline scope.
- Platform handshake remains `PENDING_PLATFORM_HANDSHAKE`.
"""
import ctypes
import datetime as dt
import hashlib
import math
import os
import re
import secrets
import time
from pathlib import Path

from external_watcher_entrypoint import ADMISSION_FENCE_FILE, admission_fence_lock
from https_rehearsal import utc_text
from plan_protocol import Invalid, canonical, need, timestamp
from ready_only_coordinator import (
    EXPECTED_HALT_SHA256,
    EXPECTED_LEGACY_FILE_HASHES,
    EXPECTED_LEGACY_PERMIT_EXPIRY,
    MAX_READY_HOLD_SECONDS,
    MAX_SESSION_TIMEOUT_SECONDS,
    MIN_READY_HOLD_SECONDS,
    POLL_INTERVAL_SECONDS,
    REAL_LEGACY_WORKSPACE,
    _canonical_path,
    _probe_lock_state,
    _read_json_utf8_sig,
    _remaining_budget,
    _verify_lock_identities,
    assert_ready_only_invariants,
    check_ready_session_admission,
    create_fresh_ready_session,
    default_windows_quiescence_check,
    verify_legacy_isolation_evidence,
    verify_package_manifest_integrity,
)
from unified_live_candidate import (
    AuthorityStore,
    DualToRoleHandoff,
    TERMINAL_SESSION_STATES,
    canonical_role_lock_path,
    validate_session_manifest,
)

PKG_DIR = Path(__file__).resolve().parent
EXIT_VERIFY_CLEANUP_BUDGET_SECONDS = 3.0


# ---------------------------------------------------------------------------
# OS Process Identity Inspection (No Popen / No Fake Returncode)
# ---------------------------------------------------------------------------
def _norm_exe_path(path_str):
    p = str(Path(path_str).resolve())
    return p.casefold() if os.name == 'nt' else p


def inspect_external_process(pid, *, expected_creation_time=None, expected_executable=None):
    """Inspect an externally launched OS process without owning a Popen handle.
    Missing creation_time or executable_path on a live process is treated as
    `inspection_verified=False` (fail closed).
    """
    need(type(pid) is int and pid > 0, 'INVALID_EXTERNAL_PID')
    if os.name == 'nt':
        from ctypes import wintypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        ERROR_INVALID_PARAMETER = 87

        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k.GetProcessTimes.restype = wintypes.BOOL
        k.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle.restype = wintypes.BOOL

        handle = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            err = ctypes.get_last_error()
            if err == ERROR_INVALID_PARAMETER:
                return {
                    'pid': pid,
                    'alive': False,
                    'pid_reused': False,
                    'creation_time_100ns': None,
                    'executable_path': None,
                    'executable_mismatch': False,
                    'inspection_verified': True,
                }
            return {
                'pid': pid,
                'alive': True,
                'pid_reused': False,
                'creation_time_100ns': None,
                'executable_path': None,
                'executable_mismatch': False,
                'inspection_verified': False,
            }
        try:
            code = wintypes.DWORD()
            if not k.GetExitCodeProcess(handle, ctypes.byref(code)):
                return {
                    'pid': pid,
                    'alive': True,
                    'pid_reused': False,
                    'creation_time_100ns': None,
                    'executable_path': None,
                    'executable_mismatch': False,
                    'inspection_verified': False,
                }
            still_alive = (code.value == STILL_ACTIVE)
            ct, et, kt, ut = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
            creation_100ns = None
            if k.GetProcessTimes(handle, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                creation_100ns = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
            buf_len = wintypes.DWORD(32768)
            buf = ctypes.create_unicode_buffer(buf_len.value)
            exe_path = None
            if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
                exe_path = buf.value
        finally:
            k.CloseHandle(handle)

        # Missing creation_time or executable_path on a live process cannot be verified
        if still_alive and (creation_100ns is None or not exe_path):
            return {
                'pid': pid,
                'alive': True,
                'pid_reused': False,
                'creation_time_100ns': creation_100ns,
                'executable_path': exe_path,
                'executable_mismatch': False,
                'inspection_verified': False,
            }
        pid_reused = (
            expected_creation_time is not None
            and creation_100ns is not None
            and creation_100ns != expected_creation_time
        )
        if pid_reused:
            still_alive = False
        exe_mismatch = (
            expected_executable is not None
            and still_alive
            and exe_path is not None
            and _norm_exe_path(exe_path) != _norm_exe_path(expected_executable)
        )
        return {
            'pid': pid,
            'alive': still_alive,
            'pid_reused': pid_reused,
            'creation_time_100ns': creation_100ns,
            'executable_path': exe_path,
            'executable_mismatch': exe_mismatch,
            'inspection_verified': True,
        }

    # POSIX /proc inspection
    proc_dir = Path(f'/proc/{pid}')
    if not proc_dir.exists():
        return {
            'pid': pid,
            'alive': False,
            'pid_reused': False,
            'creation_time_100ns': None,
            'executable_path': None,
            'executable_mismatch': False,
            'inspection_verified': True,
        }
    try:
        st_text = (proc_dir / 'stat').read_text(encoding='ascii')
        rparen = st_text.rfind(')')
        fields = st_text[rparen + 2:].split()
        state = fields[0]
        creation_100ns = int(fields[19])
        exe_path = os.readlink(proc_dir / 'exe')
    except FileNotFoundError:
        return {
            'pid': pid,
            'alive': False,
            'pid_reused': False,
            'creation_time_100ns': None,
            'executable_path': None,
            'executable_mismatch': False,
            'inspection_verified': True,
        }
    except Exception:
        return {
            'pid': pid,
            'alive': True,
            'pid_reused': False,
            'creation_time_100ns': None,
            'executable_path': None,
            'executable_mismatch': False,
            'inspection_verified': False,
        }
    still_alive = state not in ('Z', 'X')
    if still_alive and (creation_100ns is None or not exe_path):
        return {
            'pid': pid,
            'alive': True,
            'pid_reused': False,
            'creation_time_100ns': creation_100ns,
            'executable_path': exe_path,
            'executable_mismatch': False,
            'inspection_verified': False,
        }
    pid_reused = (expected_creation_time is not None and creation_100ns != expected_creation_time)
    if pid_reused:
        still_alive = False
    exe_mismatch = (
        expected_executable is not None
        and still_alive
        and exe_path is not None
        and _norm_exe_path(exe_path) != _norm_exe_path(expected_executable)
    )
    return {
        'pid': pid,
        'alive': still_alive,
        'pid_reused': pid_reused,
        'creation_time_100ns': creation_100ns,
        'executable_path': exe_path,
        'executable_mismatch': exe_mismatch,
        'inspection_verified': True,
    }


# ---------------------------------------------------------------------------
# Phase 1: Session Preparation (Decoupled from 30s Handshake Window)
# ---------------------------------------------------------------------------
def prepare_external_ready_session(
    *,
    session_dir,
    workspace,
    candidate_sha256,
    now=None,
    max_hold_seconds=MAX_READY_HOLD_SECONDS,
):
    """Phase 1: Create a fresh single-use external READY session outside the
    30-second handshake window, including `admission_fence.lock` and
    `external_session_contract.json`. Does NOT acquire legacy locks.
    """
    need(MIN_READY_HOLD_SECONDS <= max_hold_seconds <= MAX_READY_HOLD_SECONDS, 'HOLD_SECONDS_OUT_OF_RANGE')
    now_str = utc_text() if now is None else now
    created = create_fresh_ready_session(
        session_dir=session_dir,
        workspace=workspace,
        candidate_sha256=candidate_sha256,
        now=now_str,
    )
    fence_path = created['session_dir'] / ADMISSION_FENCE_FILE
    with fence_path.open('xb') as f:
        f.write(b'0')

    handshake_nonce = secrets.token_hex(16)
    contract = {
        'version': 1,
        'mode': 'EXTERNAL_WATCHER_READY_ONLY',
        'session_id': created['manifest']['session_id'],
        'authority_db_uuid': created['manifest']['authority_db_uuid'],
        'controller_role_id': created['manifest']['controller_role_id'],
        'watcher_role_id': created['manifest']['watcher_role_id'],
        'handshake_nonce': handshake_nonce,
        'max_hold_seconds': float(max_hold_seconds),
        'prepared_at': now_str,
        'real_adapter_enabled': False,
        'live_authorization': 'DISABLED',
    }
    contract_path = created['session_dir'] / 'external_session_contract.json'
    with contract_path.open('xb') as f:
        f.write(canonical(contract))

    created['contract'] = contract
    created['contract_path'] = contract_path
    created['admission_fence_path'] = fence_path
    return created


# ---------------------------------------------------------------------------
# Phase 2: Bounded External Watcher Handshake Coordinator (No Popen)
# ---------------------------------------------------------------------------
class ExternalWatcherCoordinator:
    """Controller-side coordinator for an externally launched READY-only Watcher.
    NEVER calls subprocess.Popen. Synchronizes admission/revocation via
    `admission_fence.lock` and verifies physical quiescence even before READY.
    """

    def __init__(
        self,
        *,
        legacy_root,
        candidate_sha256,
        quiescence_checker=None,
        expected_hashes=None,
        expected_halt_sha256=EXPECTED_HALT_SHA256,
        expected_permit_expiry=EXPECTED_LEGACY_PERMIT_EXPIRY,
        expected_permit_sha256=None,
        clock=utc_text,
        allow_real_legacy_workspace=False,
        verify_package=False,
        package_dir=PKG_DIR,
        process_inspector=inspect_external_process,
        expected_watcher_executable=None,
        disposable_identity_pins=None,
    ):
        self.legacy_root = _canonical_path(legacy_root, is_dir=True)
        self.workspace = _canonical_path(self.legacy_root / 'AI_AGENT_BRIDGE_AB1_1A', is_dir=True)
        if not allow_real_legacy_workspace:
            need(self.workspace != REAL_LEGACY_WORKSPACE, 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_OFFLINE_MODE')
        self.candidate_sha256 = candidate_sha256
        self.quiescence_checker = quiescence_checker
        self.expected_hashes = expected_hashes
        self.expected_halt_sha256 = expected_halt_sha256
        self.expected_permit_expiry = expected_permit_expiry
        self.expected_permit_sha256 = expected_permit_sha256
        self.clock = clock
        self.allow_real_legacy_workspace = allow_real_legacy_workspace
        self.verify_package = bool(verify_package)
        self.package_dir = Path(package_dir).resolve()
        self.process_inspector = process_inspector
        self.expected_watcher_executable = expected_watcher_executable
        self.disposable_identity_pins = disposable_identity_pins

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
    def _verify_ready_receipt(payload, *, manifest, contract, expected_executable=None, disposable_pins=None):
        need(isinstance(payload, dict), 'READY_RECEIPT_INVALID')
        need(payload.get('status') == 'READY_NO_DISPATCH', 'WATCHER_NOT_READY')
        need(payload.get('persistent_ready') is True, 'WATCHER_NOT_PERSISTENT_READY')
        need(payload.get('lease_held') is True, 'WATCHER_LEASE_NOT_REPORTED')
        need(payload.get('role') == 'watcher', 'WATCHER_ROLE_MISMATCH')
        need(payload.get('role_id') == manifest['watcher_role_id'], 'WATCHER_ROLE_ID_MISMATCH')
        need(payload.get('session_id') == manifest['session_id'], 'WATCHER_SESSION_MISMATCH')
        need(payload.get('authority_db_uuid') == manifest['authority_db_uuid'], 'WATCHER_DB_UUID_MISMATCH')
        need(payload.get('handshake_nonce') == contract['handshake_nonce'], 'WATCHER_NONCE_MISMATCH')
        need(type(payload.get('pid')) is int and payload['pid'] > 0 and payload['pid'] != os.getpid(), 'WATCHER_PID_INVALID')
        need(type(payload.get('creation_time_100ns')) is int and payload['creation_time_100ns'] > 0, 'WATCHER_CREATION_TIME_INVALID')
        need(isinstance(payload.get('executable_path'), str) and len(payload['executable_path']) > 0, 'WATCHER_EXECUTABLE_INVALID')
        if expected_executable is not None:
            need(
                _norm_exe_path(payload['executable_path']) == _norm_exe_path(expected_executable),
                'EXTERNAL_WATCHER_EXECUTABLE_MISMATCH',
            )
        need(isinstance(payload.get('lease_id'), str) and len(payload['lease_id']) >= 16, 'WATCHER_LEASE_ID_INVALID')
        need(payload.get('real_adapter_enabled') is False, 'REAL_ADAPTER_MUST_BE_DISABLED')
        need(payload.get('live_authorization') == 'DISABLED', 'LIVE_AUTH_MUST_BE_DISABLED')
        need(payload.get('github_requests') == 0, 'UNEXPECTED_GITHUB_REQUESTS')
        need(payload.get('ai_dispatch') == 0, 'UNEXPECTED_AI_DISPATCH')

        # DISP-E01: End-to-end disposable identity binding BEFORE verified_identity or STOP
        if disposable_pins is not None:
            need(payload.get('disposable_mode') == disposable_pins['mode'], 'WATCHER_DISPOSABLE_MODE_MISMATCH')
            need(payload.get('sidecar_id') == disposable_pins['expected_sidecar_id'], 'WATCHER_SIDECAR_ID_MISMATCH')
            p_uuid = payload.get('project_uuid')
            need(isinstance(p_uuid, str) and len(p_uuid) == 36, 'WATCHER_PROJECT_UUID_MISSING')
            if disposable_pins.get('expected_project_uuid') is not None:
                need(p_uuid == disposable_pins['expected_project_uuid'], 'WATCHER_PROJECT_UUID_MISMATCH')
            ep_path = payload.get('entrypoint_path')
            need(isinstance(ep_path, str) and len(ep_path) > 0, 'WATCHER_ENTRYPOINT_PATH_MISSING')
            need(
                _norm_exe_path(ep_path) == _norm_exe_path(disposable_pins['expected_entrypoint_path']),
                'WATCHER_ENTRYPOINT_PATH_MISMATCH',
            )
            need(
                payload.get('entrypoint_sha256') == disposable_pins['expected_entrypoint_sha256'],
                'WATCHER_ENTRYPOINT_HASH_MISMATCH',
            )
            if disposable_pins.get('expected_package_manifest_sha256') is not None:
                need(
                    payload.get('package_manifest_sha256') == disposable_pins['expected_package_manifest_sha256'],
                    'WATCHER_PACKAGE_HASH_MISMATCH',
                )
            ws_val = payload.get('workspace_path')
            need(isinstance(ws_val, str) and len(ws_val) > 0, 'WATCHER_WORKSPACE_MISSING')
            need(
                _norm_exe_path(ws_val) == _norm_exe_path(disposable_pins['expected_workspace']),
                'WATCHER_WORKSPACE_MISMATCH',
            )

    @staticmethod
    def _verify_exit_receipt(payload, *, manifest, contract, ready_payload, expected_stop_sha256, disposable_pins=None):
        need(isinstance(payload, dict), 'EXIT_RECEIPT_INVALID')
        need(payload.get('status') == 'EXTERNAL_WATCHER_EXITED', 'WATCHER_EXIT_STATUS_INVALID')
        need(payload.get('role') == 'watcher', 'WATCHER_EXIT_ROLE_MISMATCH')
        need(payload.get('role_id') == manifest['watcher_role_id'], 'WATCHER_EXIT_ROLE_ID_MISMATCH')
        need(payload.get('session_id') == manifest['session_id'], 'WATCHER_EXIT_SESSION_MISMATCH')
        need(payload.get('authority_db_uuid') == manifest['authority_db_uuid'], 'WATCHER_EXIT_DB_MISMATCH')
        need(payload.get('handshake_nonce') == contract['handshake_nonce'], 'WATCHER_EXIT_NONCE_MISMATCH')
        need(payload.get('pid') == ready_payload['pid'], 'WATCHER_EXIT_PID_MISMATCH')
        need(payload.get('creation_time_100ns') == ready_payload['creation_time_100ns'], 'WATCHER_EXIT_CREATION_TIME_MISMATCH')
        need(payload.get('lease_id') == ready_payload['lease_id'], 'WATCHER_EXIT_LEASE_ID_MISMATCH')
        need(payload.get('lease_released') is True, 'WATCHER_EXIT_LEASE_NOT_RELEASED')
        need(payload.get('real_adapter_enabled') is False, 'REAL_ADAPTER_MUST_BE_DISABLED')
        need(payload.get('live_authorization') == 'DISABLED', 'LIVE_AUTH_MUST_BE_DISABLED')
        need(payload.get('github_requests') == 0, 'UNEXPECTED_GITHUB_REQUESTS')
        need(payload.get('ai_dispatch') == 0, 'UNEXPECTED_AI_DISPATCH')
        if disposable_pins is not None:
            for field_name in (
                'disposable_mode', 'sidecar_id', 'project_uuid',
                'entrypoint_path', 'entrypoint_sha256', 'workspace_path',
            ):
                need(payload.get(field_name) == ready_payload.get(field_name), 'WATCHER_EXIT_IDENTITY_MISMATCH:' + field_name)
            if disposable_pins.get('expected_package_manifest_sha256') is not None:
                need(
                    payload.get('package_manifest_sha256') == ready_payload.get('package_manifest_sha256'),
                    'WATCHER_EXIT_IDENTITY_MISMATCH:package_manifest_sha256',
                )
        if payload.get('exit_reason') == 'HOLD_TIMEOUT_EXPIRED':
            raise Invalid('WATCHER_NATURAL_TIMEOUT_NOT_CONTROLLED_STOP')
        need(payload.get('exit_reason') == 'STOP_FILE_CONSUMED', 'WATCHER_STOP_NOT_CONSUMED')
        need(payload.get('stop_file_sha256') == expected_stop_sha256, 'WATCHER_STOP_SHA256_MISMATCH')

    @staticmethod
    def _revoke_handoff_verified(revoked_path, armed_path, *, session_id, reason, at):
        """Write handoff.revoked.json and remove handoff.armed.json with verification (no silent swallow)."""
        if not os.path.lexists(revoked_path):
            try:
                with revoked_path.open('xb') as f:
                    f.write(canonical({'session_id': session_id, 'revoked_reason': reason, 'revoked_at': at}))
            except FileExistsError:
                pass
        need(revoked_path.is_file() and not revoked_path.is_symlink(), 'REVOCATION_WRITE_UNVERIFIED')
        if os.path.lexists(armed_path):
            armed_path.unlink()
        need(not os.path.lexists(armed_path), 'ARMED_FILE_UNLINK_UNVERIFIED')

    def _session_timeout_limit(self):
        """Standard external coordinator keeps its original 30-second cap."""
        return MAX_SESSION_TIMEOUT_SECONDS

    def run_handshake(
        self,
        *,
        session_dir,
        hold_seconds=10.0,
        session_timeout_seconds=25.0,
        on_handoff_armed=None,
        mid_session_hook=None,
        agentapi_canary_log=None,
    ):
        """Phase 2: Bounded READY handshake; default cap 30s, scoped disposable override only."""
        need(MIN_READY_HOLD_SECONDS <= hold_seconds <= MAX_READY_HOLD_SECONDS, 'HOLD_SECONDS_OUT_OF_RANGE')
        need(
            hold_seconds < session_timeout_seconds <= self._session_timeout_limit(),
            'SESSION_TIMEOUT_OUT_OF_RANGE',
        )
        session_deadline = time.monotonic() + session_timeout_seconds
        sdir = _canonical_path(session_dir, is_dir=True)

        verified_pkg_sha = None
        if self.verify_package:
            verified_pkg_sha = verify_package_manifest_integrity(
                self.package_dir, expected_sha256=self.candidate_sha256
            )
            _remaining_budget(session_deadline)

        # Pre-lease legacy isolation gate (R02 E01/E07)
        pre_evidence = self._verify_legacy(read_lock_bytes=True, deadline=session_deadline)
        lock_before = pre_evidence['lock_integrity']
        permit_before = pre_evidence['permit_evidence']

        # Load and verify prepared session identity & workspace/DB boundaries BEFORE touching DB
        manifest = _read_json_utf8_sig(sdir / 'manifest.json')
        plan = _read_json_utf8_sig(sdir / 'plan.json')
        contract = _read_json_utf8_sig(sdir / 'external_session_contract.json')
        ws_from_manifest, db_from_manifest = validate_session_manifest(
            manifest, plan=plan, candidate_sha256=self.candidate_sha256
        )
        need(ws_from_manifest == self.workspace, 'MANIFEST_WORKSPACE_MISMATCH')
        need(db_from_manifest.parent == sdir, 'AUTHORITY_DB_OUTSIDE_SESSION_DIR')
        need(
            contract.get('session_id') == manifest['session_id']
            and contract.get('authority_db_uuid') == manifest['authority_db_uuid']
            and contract.get('watcher_role_id') == manifest['watcher_role_id']
            and isinstance(contract.get('handshake_nonce'), str)
            and len(contract['handshake_nonce']) == 32,
            'EXTERNAL_CONTRACT_MISMATCH',
        )
        contract_max_hold = float(contract.get('max_hold_seconds', MAX_READY_HOLD_SECONDS))
        need(MIN_READY_HOLD_SECONDS <= contract_max_hold <= MAX_READY_HOLD_SECONDS, 'CONTRACT_HOLD_INVALID')
        need(hold_seconds <= contract_max_hold, 'HOLD_EXCEEDS_CONTRACT_BOUND')

        store = AuthorityStore(manifest, plan)
        check_ready_session_admission(store, self.clock(), session_dir=sdir)

        admitted_marker = sdir / 'session.admitted'
        armed_path = sdir / 'handoff.armed.json'
        revoked_path = sdir / 'handoff.revoked.json'
        ready_path = sdir / 'watcher.ready.json'
        stop_path = sdir / 'watcher.stop'
        exit_path = sdir / 'watcher.exit.json'
        watch_lock_path = canonical_role_lock_path(self.workspace, 'watcher')
        recycle_lock_path = canonical_role_lock_path(self.workspace, 'controller')

        handoff = None
        clean_success = False
        failure_reason = None
        terminal_abandoned_committed = False
        persistence_uncertain = False
        cleanup_uncertain = False
        revocation_failed = False
        lease_release_failed = False
        halt_persist_uncertain = False

        observed_pid = None
        observed_creation_time = None
        observed_exe = None
        observed_lease_id = None
        # ADP-E03: Strictly separate unverified receipt fields from fully verified identity.
        # Only set after OS PID+creation+exe, DB role/session/lease, and OS watch.lock checks ALL pass.
        verified_identity = None

        try:
            _remaining_budget(session_deadline)
            try:
                with admitted_marker.open('xb') as f:
                    f.write(canonical({
                        'session_id': manifest['session_id'],
                        'authority_db_uuid': manifest['authority_db_uuid'],
                        'admitted_at': self.clock(),
                    }))
            except FileExistsError:
                raise Invalid('INTERRUPTED_BEFORE_LEASE_ACQUISITION') from None

            for stale_p, err_code in (
                (ready_path, 'STALE_READY_FILE_FORBIDDEN'),
                (stop_path, 'STALE_STOP_FILE_FORBIDDEN'),
                (exit_path, 'STALE_EXIT_FILE_FORBIDDEN'),
                (armed_path, 'STALE_HANDOFF_ARMED_FORBIDDEN'),
                (revoked_path, 'HANDOFF_ALREADY_REVOKED'),
            ):
                need(not os.path.lexists(stale_p), err_code)

            handoff = DualToRoleHandoff(
                self.workspace,
                manifest['session_id'],
                manifest['authority_db_uuid'],
                store,
            )

            # 1. Acquire Dual Lease & re-verify legacy evidence
            _remaining_budget(session_deadline)
            handoff.acquire_dual()
            self._verify_legacy(
                read_lock_bytes=False,
                expected_permit_evidence=permit_before,
                expected_lock_identities=lock_before,
                deadline=session_deadline,
            )
            assert_ready_only_invariants(store)

            # 2. Hand over ONLY Watch Lock & arm handoff UNDER admission_fence.lock
            controller_lease = handoff.handover_watcher_lock(old_launchers_disabled=True)
            _verify_lock_identities(self.workspace, lock_before)

            rem_at_arm = _remaining_budget(session_deadline)
            bound_hold = round(min(float(hold_seconds), contract_max_hold, max(MIN_READY_HOLD_SECONDS, rem_at_arm)), 3)
            now_dt = timestamp(self.clock())
            # Arm deadline derived strictly from remaining session budget
            deadline_utc = (now_dt + dt.timedelta(seconds=max(1, int(math.ceil(rem_at_arm))))).strftime('%Y-%m-%dT%H:%M:%SZ')
            armed_obj = {
                'session_id': manifest['session_id'],
                'authority_db_uuid': manifest['authority_db_uuid'],
                'watcher_role_id': manifest['watcher_role_id'],
                'handshake_nonce': contract['handshake_nonce'],
                'controller_pid': os.getpid(),
                'bound_hold_seconds': bound_hold,
                'armed_at': self.clock(),
                'deadline_utc': deadline_utc,
            }
            with admission_fence_lock(sdir, timeout=min(1.0, rem_at_arm)):
                with armed_path.open('xb') as f:
                    f.write(canonical(armed_obj))

            if on_handoff_armed is not None:
                need(callable(on_handoff_armed), 'ON_HANDOFF_ARMED_INVALID')
                on_handoff_armed(session_dir=sdir, armed_path=armed_path)

            # 3. Wait for External Watcher READY receipt (NO Popen!)
            while time.monotonic() < session_deadline:
                if ready_path.is_file() and ready_path.stat().st_size > 0:
                    break
                time.sleep(POLL_INTERVAL_SECONDS)

            _remaining_budget(session_deadline, 'EXTERNAL_WATCHER_READY_TIMEOUT')
            need(ready_path.is_file() and not ready_path.is_symlink(), 'EXTERNAL_WATCHER_READY_MISSING')

            ready_payload = _read_json_utf8_sig(ready_path)
            self._verify_ready_receipt(
                ready_payload,
                manifest=manifest,
                contract=contract,
                expected_executable=self.expected_watcher_executable,
                disposable_pins=self.disposable_identity_pins,
            )
            observed_pid = ready_payload['pid']
            observed_creation_time = ready_payload['creation_time_100ns']
            observed_exe = ready_payload['executable_path']
            observed_lease_id = ready_payload['lease_id']

            # 4. Verify live OS process identity + launcher evidence + DB lease + OS watch.lock BUSY
            proc_info = self.process_inspector(
                observed_pid,
                expected_creation_time=observed_creation_time,
                expected_executable=self.expected_watcher_executable or observed_exe,
            )
            need(proc_info.get('inspection_verified') is True, 'EXTERNAL_PROCESS_INSPECTION_UNVERIFIED')
            need(proc_info.get('alive') is True and not proc_info.get('pid_reused'), 'EXTERNAL_WATCHER_NOT_ALIVE')
            need(not proc_info.get('executable_mismatch'), 'EXTERNAL_WATCHER_EXECUTABLE_MISMATCH')
            need(proc_info.get('creation_time_100ns') == observed_creation_time, 'EXTERNAL_WATCHER_CREATION_TIME_MISMATCH')

            launcher_evidence = None
            if self.disposable_identity_pins is not None and self.disposable_identity_pins.get('launcher_verifier') is not None:
                lv = self.disposable_identity_pins['launcher_verifier']
                launcher_evidence = lv(
                    pid=observed_pid,
                    expected_executable=self.expected_watcher_executable or observed_exe,
                    expected_entrypoint_path=self.disposable_identity_pins['expected_entrypoint_path'],
                    expected_session_dir=sdir,
                    expected_sidecar_id=self.disposable_identity_pins['expected_sidecar_id'],
                )
                need(
                    isinstance(launcher_evidence, dict) and launcher_evidence.get('script_identity_verified') is True,
                    'BLOCKED_PLATFORM_LAUNCHER_UNVERIFIED',
                )
                if self.disposable_identity_pins.get('require_verified_platform_launcher'):
                    need(
                        launcher_evidence.get('platform_launcher_verified') is True,
                        'BLOCKED_PLATFORM_LAUNCHER_UNVERIFIED',
                    )

            db_watch = store.get_lease('watcher')
            need(
                isinstance(db_watch, dict)
                and db_watch['active'] is True
                and db_watch['pid'] == observed_pid
                and db_watch['role_id'] == manifest['watcher_role_id']
                and db_watch['lease_id'] == observed_lease_id,
                'WATCHER_DB_LEASE_MISMATCH',
            )
            need(_probe_lock_state(watch_lock_path) == 'BUSY', 'WATCHER_OS_LOCK_NOT_HELD')
            controller_lease.verify(expected_role='controller', expected_store=store)
            _verify_lock_identities(self.workspace, lock_before)

            # ADP-E03: All OS, DB, and lock checks passed -> identity is now verified
            verified_identity = {
                'pid': observed_pid,
                'creation_time_100ns': observed_creation_time,
                'executable_path': observed_exe,
                'lease_id': observed_lease_id,
            }

            if mid_session_hook is not None:
                mid_session_hook(
                    store=store,
                    controller_lease=controller_lease,
                    session_dir=sdir,
                    ready_payload=ready_payload,
                )

            # 5. Mid-session legacy evidence gate
            self._verify_legacy(
                read_lock_bytes=False,
                expected_permit_evidence=permit_before,
                expected_lock_identities=lock_before,
                deadline=session_deadline,
            )
            assert_ready_only_invariants(store)

            # 6. Pre-STOP live re-verification (including creation_time & executable)
            need(not os.path.lexists(exit_path), 'WATCHER_EXITED_BEFORE_STOP')
            pre_stop_proc = self.process_inspector(
                observed_pid,
                expected_creation_time=observed_creation_time,
                expected_executable=self.expected_watcher_executable or observed_exe,
            )
            need(
                pre_stop_proc.get('inspection_verified') is True
                and pre_stop_proc.get('alive') is True
                and not pre_stop_proc.get('pid_reused')
                and not pre_stop_proc.get('executable_mismatch')
                and pre_stop_proc.get('creation_time_100ns') == observed_creation_time,
                'WATCHER_EXITED_BEFORE_STOP',
            )
            pre_stop_db = store.get_lease('watcher')
            need(
                isinstance(pre_stop_db, dict)
                and pre_stop_db['active'] is True
                and pre_stop_db['pid'] == observed_pid
                and pre_stop_db['lease_id'] == observed_lease_id,
                'WATCHER_LEASE_INACTIVE_BEFORE_STOP',
            )
            need(_probe_lock_state(watch_lock_path) == 'BUSY', 'WATCHER_OS_LOCK_NOT_HELD_BEFORE_STOP')
            _remaining_budget(session_deadline)

            # 7. Write session/nonce-bound STOP receipt
            stop_bytes = canonical({
                'action': 'STOP_READY_HANDSHAKE',
                'session_id': manifest['session_id'],
                'handshake_nonce': contract['handshake_nonce'],
                'watcher_pid': observed_pid,
                'watcher_lease_id': observed_lease_id,
                'issued_at': self.clock(),
            })
            expected_stop_sha256 = hashlib.sha256(stop_bytes).hexdigest()
            with stop_path.open('xb') as f:
                f.write(stop_bytes)

            # 8. Wait for external Watcher exit receipt + OS process exit confirmation
            while time.monotonic() < session_deadline:
                p_chk = self.process_inspector(
                    observed_pid,
                    expected_creation_time=observed_creation_time,
                )
                if exit_path.is_file() and exit_path.stat().st_size > 0 and p_chk.get('inspection_verified') and not p_chk.get('alive'):
                    break
                if p_chk.get('inspection_verified') and not p_chk.get('alive') and not os.path.lexists(exit_path):
                    time.sleep(0.1)
                    if not os.path.lexists(exit_path):
                        raise Invalid('WATCHER_CRASHED_WITHOUT_EXIT_RECEIPT')
                time.sleep(POLL_INTERVAL_SECONDS)

            _remaining_budget(session_deadline, 'EXTERNAL_WATCHER_SHUTDOWN_TIMEOUT')
            need(exit_path.is_file() and not exit_path.is_symlink(), 'WATCHER_EXIT_RECEIPT_MISSING')
            post_exit_proc = self.process_inspector(observed_pid, expected_creation_time=observed_creation_time)
            need(
                post_exit_proc.get('inspection_verified') is True and post_exit_proc.get('alive') is False,
                'EXTERNAL_WATCHER_EXIT_UNVERIFIED',
            )

            exit_payload = _read_json_utf8_sig(exit_path)
            self._verify_exit_receipt(
                exit_payload,
                manifest=manifest,
                contract=contract,
                ready_payload=ready_payload,
                expected_stop_sha256=expected_stop_sha256,
                disposable_pins=self.disposable_identity_pins,
            )

            canary_checked = agentapi_canary_log is not None
            if canary_checked:
                need(not os.path.lexists(agentapi_canary_log), 'UNEXPECTED_AGENTAPI_INVOCATION')

            # 9. Revoke handoff under admission_fence.lock, verify leases & locks FREE
            with admission_fence_lock(sdir, timeout=min(1.0, _remaining_budget(session_deadline))):
                self._revoke_handoff_verified(
                    revoked_path, armed_path,
                    session_id=manifest['session_id'], reason='HANDSHAKE_COMPLETE', at=self.clock(),
                )
            watch_after = store.get_lease('watcher')
            need(isinstance(watch_after, dict) and watch_after['active'] is False, 'WATCHER_LEASE_STILL_ACTIVE')
            need(_probe_lock_state(watch_lock_path) == 'FREE', 'WATCHER_OS_LOCK_STILL_HELD')

            handoff.close()
            ctrl_after = store.get_lease('controller')
            need(isinstance(ctrl_after, dict) and ctrl_after['active'] is False, 'CONTROLLER_LEASE_STILL_ACTIVE')
            need(_probe_lock_state(recycle_lock_path) == 'FREE', 'CONTROLLER_OS_LOCK_STILL_HELD')

            # 10. Post-shutdown evidence gate BEFORE closing AuthorityStore as ABANDONED
            post_evidence = self._verify_legacy(
                read_lock_bytes=True,
                expected_permit_evidence=permit_before,
                expected_lock_identities=lock_before,
                deadline=session_deadline,
            )
            need(lock_before == post_evidence['lock_integrity'], 'LOCK_FILE_INTEGRITY_CHANGED')
            need(permit_before == post_evidence['permit_evidence'], 'LEGACY_PERMIT_CHANGED')

            # 11. Finalization deadline check BEFORE and AFTER close + terminal readback
            _remaining_budget(session_deadline, 'FINALIZATION_DEADLINE_EXCEEDED_BEFORE_CLOSE')
            try:
                terminal_status = store.close_on_exit(self.clock(), abandoned=True)
                rb_snap = store.snapshot()
            except BaseException:
                persistence_uncertain = True
                raise
            need(
                terminal_status == 'ABANDONED'
                and terminal_status in TERMINAL_SESSION_STATES
                and rb_snap.get('status') == 'ABANDONED',
                'TERMINAL_PERSISTENCE_READBACK_MISMATCH',
            )
            terminal_abandoned_committed = True
            if time.monotonic() >= session_deadline:
                raise Invalid('FINALIZATION_LATE_AFTER_DEADLINE_COMMITTED_ABANDONED')

            clean_success = True
            return {
                'status': 'EXTERNAL_READY_HANDSHAKE_COMPLETE_CLOSED',
                'execution_mode': 'EXTERNAL_WATCHER_ADAPTER_OFFLINE_ONLY',
                'platform_handshake_status': 'PENDING_PLATFORM_HANDSHAKE',
                'deadline_enforcement_scope': 'COOPERATIVE_CHECKPOINTS_BOUNDED_NOT_HARD_REALTIME',
                'session_id': manifest['session_id'],
                'authority_db_uuid': manifest['authority_db_uuid'],
                'authority_terminal_status': terminal_status,
                'terminal_readback_verified': True,
                'watcher_pid': observed_pid,
                'watcher_creation_time_100ns': observed_creation_time,
                'watcher_executable_path': observed_exe,
                'watcher_lease_id': observed_lease_id,
                'observed_verified_identity': {
                    'disposable_mode': ready_payload.get('disposable_mode'),
                    'sidecar_id': ready_payload.get('sidecar_id'),
                    'project_uuid': ready_payload.get('project_uuid'),
                    'entrypoint_path': ready_payload.get('entrypoint_path'),
                    'entrypoint_sha256': ready_payload.get('entrypoint_sha256'),
                    'package_manifest_sha256': ready_payload.get('package_manifest_sha256'),
                    'workspace_path': ready_payload.get('workspace_path'),
                    'launcher_evidence': launcher_evidence,
                },
                'stop_exit_evidence': {
                    'exit_reason': exit_payload['exit_reason'],
                    'stop_file_sha256': exit_payload['stop_file_sha256'],
                    'stop_receipt_consumption_verified': True,
                    'os_process_exit_verified': True,
                    'db_lease_inactive_verified': True,
                    'os_lock_free_verified': True,
                },
                'halt_preserved': True,
                'halt_sha256': post_evidence['halt_sha256'],
                'permit_expired': True,
                'permit_evidence': post_evidence['permit_evidence'],
                'lock_file_integrity': 'MATCH',
                'zero_effect_evidence': {
                    'controller_uses_popen': False,
                    'watcher_reported_github_requests': exit_payload['github_requests'],
                    'watcher_reported_ai_dispatch': exit_payload['ai_dispatch'],
                    'agentapi_canary_checked': canary_checked,
                    'agentapi_canary_invocations': 0 if canary_checked else None,
                    'evidence_scope_note': 'COOPERATIVE_BOUNDARY_CHECKS_NOT_OS_NETWORK_SANDBOX',
                },
                'real_adapter_enabled': False,
                'live_authorization': exit_payload['live_authorization'],
                'github_requests': exit_payload['github_requests'],
                'ai_dispatch': exit_payload['ai_dispatch'],
            }
        except BaseException as exc:
            failure_reason = str(exc) if isinstance(exc, Invalid) else type(exc).__name__
            raise
        finally:
            if not clean_success:
                cleanup_dl = time.monotonic() + EXIT_VERIFY_CLEANUP_BUDGET_SECONDS

                # ADP-E01: Synchronized revocation under admission_fence.lock
                fence_acquired = False
                try:
                    with admission_fence_lock(sdir, timeout=min(1.0, max(0.05, cleanup_dl - time.monotonic()))):
                        fence_acquired = True
                        try:
                            self._revoke_handoff_verified(
                                revoked_path, armed_path,
                                session_id=manifest['session_id'],
                                reason=failure_reason or 'ABORTED',
                                at=self.clock(),
                            )
                        except Exception:
                            revocation_failed = True
                        # Release controller lease & persist HALT inside fence so late Watcher sees both
                        if handoff is not None:
                            try:
                                handoff.close()
                                handoff = None
                            except Exception:
                                lease_release_failed = True
                        if not terminal_abandoned_committed:
                            try:
                                store.halt(failure_reason or 'EXTERNAL_COORDINATOR_ABORTED', self.clock())
                                rb = store.snapshot()
                                if rb.get('status') not in TERMINAL_SESSION_STATES:
                                    halt_persist_uncertain = True
                            except Exception:
                                halt_persist_uncertain = True
                except Invalid:
                    # Fence busy -> a Watcher is currently inside admission/pre-READY critical section (ADP-E02)
                    cleanup_uncertain = True
                    try:
                        self._revoke_handoff_verified(
                            revoked_path, armed_path,
                            session_id=manifest['session_id'],
                            reason=failure_reason or 'ABORTED',
                            at=self.clock(),
                        )
                    except Exception:
                        revocation_failed = True
                except Exception:
                    cleanup_uncertain = True

                # ADP-E03: Never write targeted STOP unless identity was fully verified AND
                # passes a fresh OS + DB re-verification right before writing STOP.
                # Never overwrite an existing STOP file.
                if verified_identity is not None and not os.path.lexists(stop_path):
                    v_pid = verified_identity['pid']
                    v_ct = verified_identity['creation_time_100ns']
                    v_exe = self.expected_watcher_executable or verified_identity['executable_path']
                    v_lid = verified_identity['lease_id']
                    try:
                        fresh_proc = self.process_inspector(
                            v_pid,
                            expected_creation_time=v_ct,
                            expected_executable=v_exe,
                        )
                        fresh_db_w = store.get_lease('watcher')
                        # Task A cleanup guard: require active DB lease AND OS watch.lock BUSY
                        # (reduces stale STOP window; does not claim absolute race elimination)
                        watch_lock_busy = (_probe_lock_state(watch_lock_path) == 'BUSY')
                        can_issue_stop = (
                            fresh_proc.get('inspection_verified') is True
                            and fresh_proc.get('alive') is True
                            and not fresh_proc.get('pid_reused')
                            and not fresh_proc.get('executable_mismatch')
                            and fresh_proc.get('creation_time_100ns') == v_ct
                            and isinstance(fresh_db_w, dict)
                            and fresh_db_w.get('active') is True
                            and fresh_db_w.get('pid') == v_pid
                            and fresh_db_w.get('role_id') == manifest['watcher_role_id']
                            and fresh_db_w.get('lease_id') == v_lid
                            and watch_lock_busy is True
                        )
                    except Exception:
                        can_issue_stop = False
                    if can_issue_stop:
                        try:
                            with stop_path.open('xb') as f:
                                f.write(canonical({
                                    'action': 'STOP_READY_HANDSHAKE',
                                    'session_id': manifest['session_id'],
                                    'handshake_nonce': contract['handshake_nonce'],
                                    'watcher_pid': v_pid,
                                    'watcher_lease_id': v_lid,
                                    'issued_at': self.clock(),
                                }))
                        except FileExistsError:
                            pass
                        except Exception:
                            cleanup_uncertain = True

                # ADP-E02 / ADP-E03: Verify physical quiescence EVEN WHEN verified_identity is None!
                quiescent = False
                while time.monotonic() < cleanup_dl:
                    # 1. Check OS watch.lock
                    try:
                        lock_free = (_probe_lock_state(watch_lock_path) == 'FREE')
                    except Exception:
                        lock_free = False
                    # 2. Check DB watcher lease
                    try:
                        db_w = store.get_lease('watcher')
                        db_inactive = (db_w is None or db_w.get('active') is False)
                    except Exception:
                        db_w = None
                        db_inactive = False
                    # 3. Check external process exit (verified identity, observed PID, or active DB PID)
                    if verified_identity is not None:
                        chk = self.process_inspector(
                            verified_identity['pid'],
                            expected_creation_time=verified_identity['creation_time_100ns'],
                        )
                        proc_exited = bool(chk.get('inspection_verified') and not chk.get('alive'))
                    elif observed_pid is not None:
                        chk = self.process_inspector(
                            observed_pid,
                            expected_creation_time=observed_creation_time,
                        )
                        proc_exited = bool(chk.get('inspection_verified') and not chk.get('alive'))
                    elif (
                        isinstance(db_w, dict)
                        and db_w.get('active') is True
                        and type(db_w.get('pid')) is int
                        and db_w['pid'] > 0
                        and db_w['pid'] != os.getpid()
                    ):
                        chk = self.process_inspector(db_w['pid'])
                        proc_exited = bool(chk.get('inspection_verified') and not chk.get('alive'))
                    else:
                        proc_exited = True
                    # 4. Check admission_fence.lock is free (no Watcher stuck in critical section)
                    fence_free = fence_acquired
                    if not fence_free:
                        try:
                            with admission_fence_lock(sdir, timeout=0.0):
                                fence_free = True
                        except Exception:
                            fence_free = False

                    # Stale DB active flag after verified OS death of known verified PID is acceptable on HALT DB
                    db_ok = db_inactive or (verified_identity is not None and proc_exited)
                    if lock_free and db_ok and proc_exited and fence_free:
                        quiescent = True
                        break
                    time.sleep(POLL_INTERVAL_SECONDS)

                if not quiescent:
                    cleanup_uncertain = True

            if handoff is not None:
                try:
                    handoff.close()
                except Exception:
                    lease_release_failed = True

            if not clean_success and not terminal_abandoned_committed:
                halt_code = (
                    'EXTERNAL_CLEANUP_UNVERIFIED_BLOCKED_UNCERTAIN_NO_RETRY'
                    if cleanup_uncertain
                    else (
                        'REVOCATION_FAILED_BLOCKED_UNCERTAIN_NO_RETRY'
                        if revocation_failed
                        else (
                            'LEASE_RELEASE_FAILED_BLOCKED_UNCERTAIN_NO_RETRY'
                            if lease_release_failed
                            else (failure_reason or 'EXTERNAL_COORDINATOR_ABORTED')
                        )
                    )
                )
                try:
                    store.halt(halt_code, self.clock())
                    rb = store.snapshot()
                    if rb.get('status') not in TERMINAL_SESSION_STATES:
                        halt_persist_uncertain = True
                except Exception:
                    halt_persist_uncertain = True

            if cleanup_uncertain or revocation_failed or lease_release_failed or halt_persist_uncertain or persistence_uncertain:
                raise Invalid('BLOCKED_UNCERTAIN_NO_RETRY')


def run_operational_external_handshake(
    *,
    legacy_root,
    session_dir,
    expected_package_manifest_sha256,
    expected_permit_sha256,
    expected_watcher_executable,
    hold_seconds=10.0,
    session_timeout_seconds=25.0,
    allow_real_legacy_workspace=False,
):
    """Operational external-watcher entrypoint isolated from ALL test hooks.

    Requires independently reviewed & pinned `expected_package_manifest_sha256`,
    `expected_permit_sha256`, and `expected_watcher_executable`. Uses real
    Windows quiescence check, real UTC clock, and real OS process inspection.
    Never calls subprocess.Popen.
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
    need(
        isinstance(expected_watcher_executable, str) and Path(expected_watcher_executable).is_file(),
        'APPROVED_WATCHER_EXECUTABLE_REQUIRED',
    )
    verified_sha = verify_package_manifest_integrity(
        PKG_DIR, expected_sha256=expected_package_manifest_sha256
    )
    coord = ExternalWatcherCoordinator(
        legacy_root=legacy_root,
        candidate_sha256=verified_sha,
        quiescence_checker=default_windows_quiescence_check,
        expected_hashes=EXPECTED_LEGACY_FILE_HASHES,
        expected_halt_sha256=EXPECTED_HALT_SHA256,
        expected_permit_expiry=EXPECTED_LEGACY_PERMIT_EXPIRY,
        expected_permit_sha256=expected_permit_sha256,
        clock=utc_text,
        allow_real_legacy_workspace=allow_real_legacy_workspace,
        verify_package=True,
        package_dir=PKG_DIR,
        process_inspector=inspect_external_process,
        expected_watcher_executable=expected_watcher_executable,
    )
    return coord.run_handshake(
        session_dir=session_dir,
        hold_seconds=hold_seconds,
        session_timeout_seconds=session_timeout_seconds,
    )
