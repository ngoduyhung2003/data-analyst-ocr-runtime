"""AB84D B4.2b-R01 — Disposable Platform Operational Wrapper (DISP-E01 Corrected).

Corrective revision R01 addressing DISP-E01 and Tasks A/B/C while preserving
100% of R03 core, Coordinator R02, and Disposable V1 originals:
- Task A (End-to-End Identity Binding): passes strict `disposable_identity_pins`
  into `ExternalWatcherCoordinator` so READY & EXIT receipts MUST match pinned
  disposable mode, Sidecar ID, project UUID, canonical entrypoint path,
  entrypoint SHA-256, package hash, and workspace BEFORE `verified_identity`
  assignment or any STOP write. Reports ONLY observed verified evidence, NEVER
  echoes expected inputs as observed evidence.
- Task B (Session & Path Boundary): enforces `verify_disposable_session_boundary`
  (disjoint from real legacy workspace, confined to `approved_session_root`
  when supplied, no symlink/junction/alias/path escape) and independent
  `expected_project_uuid` pinning.
- Task C (Launcher Evidence): provides read-only Windows process/command-line/
  parent verifier (`verify_windows_disposable_launcher`) that never prints raw
  command lines or secrets and clearly distinguishes OS executable identity,
  script identity, self-reported receipt, and platform launcher identity
  (`BLOCKED_PLATFORM_LAUNCHER_UNVERIFIED` when actual platform launcher cannot
  be verified).
"""
import hashlib
import json
import os
import re
import subprocess
import uuid
from pathlib import Path

from cutover_lock_gate import LOCKS
from disposable_watcher_entrypoint import (
    LEGACY_SIDECAR_ID,
    SIDECAR_ID_RE,
    _is_related_to_real_legacy,
)
from external_watcher_adapter import (
    ExternalWatcherCoordinator,
    inspect_external_process,
    prepare_external_ready_session,
)
from https_rehearsal import utc_text
from metered_legacy_slot import slot
from plan_protocol import Invalid, canonical, need
from ready_only_coordinator import (
    EXPECTED_LEGACY_FILE_HASHES,
    EXPECTED_LEGACY_PERMIT_EXPIRY,
    MAX_READY_HOLD_SECONDS,
    MAX_SESSION_TIMEOUT_SECONDS,
    _canonical_path,
    _read_json_utf8_sig,
    default_windows_quiescence_check,
    verify_package_manifest_integrity,
)

PKG_DIR = Path(__file__).resolve().parent
HEX64_RE = re.compile(r'^[a-f0-9]{64}$')
REQUIRED_FIXTURE_HASH_KEYS = frozenset(EXPECTED_LEGACY_FILE_HASHES.keys())
HALT_REL_KEY = 'AI_AGENT_BRIDGE_AB1_1A/state/AB84_loop_service/halt.json'
MAX_DISPOSABLE_SESSION_TIMEOUT_SECONDS = 60.0


class _DisposableTimingCoordinator(ExternalWatcherCoordinator):
    """Extended cap only for the pinned, synthetic, disposable wrapper."""
    def _session_timeout_limit(self):
        pins = self.disposable_identity_pins
        need(self.allow_real_legacy_workspace is False and self.verify_package is True
             and isinstance(pins, dict)
             and pins.get('mode') == 'DISPOSABLE_SIDECAR_READY_ONLY'
             and pins.get('expected_project_uuid') is not None,
             'EXTENDED_TIMING_DISPOSABLE_SCOPE_REQUIRED')
        return MAX_DISPOSABLE_SESSION_TIMEOUT_SECONDS

_PS_LAUNCHER_CHECK = r"""
$ErrorActionPreference = 'Stop'
$proc = Get-CimInstance Win32_Process -Filter ("ProcessId = " + [int]$env:AB84D_CHK_PID) -ErrorAction Stop
if ($null -eq $proc) { throw 'PROCESS_NOT_FOUND' }
$parent = Get-CimInstance Win32_Process -Filter ("ProcessId = " + [int]$proc.ParentProcessId) -ErrorAction SilentlyContinue
$cmd = [string]$proc.CommandLine
$exe = [string]$proc.ExecutablePath
[ordered]@{
    exe_match = ($exe.ToLowerInvariant() -eq $env:AB84D_CHK_EXE.ToLowerInvariant())
    entrypoint_arg_match = ($cmd.ToLowerInvariant().Contains($env:AB84D_CHK_ENTRY.ToLowerInvariant()))
    session_dir_arg_match = ($cmd.ToLowerInvariant().Contains($env:AB84D_CHK_SDIR.ToLowerInvariant()))
    sidecar_id_arg_match = ($cmd.Contains($env:AB84D_CHK_SID))
    parent_pid = [int]$proc.ParentProcessId
    parent_name = if ($null -ne $parent) { [string]$parent.Name } else { '' }
} | ConvertTo-Json -Compress
"""


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_uuid_str(val, err_code):
    try:
        ok = isinstance(val, str) and str(uuid.UUID(val)) == val
    except (ValueError, TypeError, AttributeError):
        ok = False
    need(ok, err_code)
    return val


def verify_disposable_fixture_root_boundary(fixture_root):
    """Verify fixture_root and nested AI_AGENT_BRIDGE_AB1_1A are canonical,
    non-symlink/non-junction, and strictly disjoint from REAL_LEGACY_WORKSPACE.
    """
    root = _canonical_path(fixture_root, is_dir=True)
    need(not _is_related_to_real_legacy(root), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')
    ws = root / 'AI_AGENT_BRIDGE_AB1_1A'
    need(not ws.is_symlink(), 'PATH_SYMLINK_FORBIDDEN')
    need(ws.is_dir(), 'FIXTURE_NESTED_WORKSPACE_MISSING')
    ws_res = ws.resolve()
    need(str(ws_res) == str(ws.absolute()), 'PATH_ALIAS_FORBIDDEN')
    need(ws_res.is_relative_to(root), 'FIXTURE_WORKSPACE_PATH_ESCAPE')
    need(not _is_related_to_real_legacy(ws_res), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')
    return root, ws_res


def verify_disposable_session_boundary(session_dir, *, approved_session_root=None, must_exist=False):
    """Task B: Verify session_dir is canonical, non-symlink/junction, disjoint
    from REAL_LEGACY_WORKSPACE, and confined inside `approved_session_root`
    when supplied.
    """
    sp = Path(session_dir)
    need(sp.is_absolute(), 'PATH_NOT_ABSOLUTE')
    need(not sp.is_symlink(), 'PATH_SYMLINK_FORBIDDEN')
    if must_exist:
        s_res = _canonical_path(sp, is_dir=True)
    else:
        parent = sp.parent
        need(not parent.is_symlink(), 'PATH_SYMLINK_FORBIDDEN')
        if parent.exists():
            p_res = parent.resolve()
            need(str(p_res) == str(parent.absolute()), 'PATH_ALIAS_FORBIDDEN')
        s_res = sp.resolve()
        need(str(s_res) == str(sp.absolute()), 'PATH_ALIAS_FORBIDDEN')
    need(not _is_related_to_real_legacy(s_res), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')
    if approved_session_root is not None:
        root_res = _canonical_path(approved_session_root, is_dir=True)
        need(not _is_related_to_real_legacy(root_res), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')
        need(s_res != root_res and s_res.is_relative_to(root_res), 'SESSION_DIR_OUTSIDE_APPROVED_ROOT')
    return s_res


def verify_windows_disposable_launcher(
    *,
    pid,
    expected_executable,
    expected_entrypoint_path,
    expected_session_dir,
    expected_sidecar_id,
    timeout=5.0,
):
    """Task C: Read-only Windows Win32_Process inspection distinguishing OS
    executable identity, script/entrypoint command-line binding, and parent
    launcher identity. NEVER outputs raw command lines or secret values.
    """
    need(os.name == 'nt', 'WINDOWS_LAUNCHER_VERIFICATION_REQUIRED')
    exe = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    need(exe.is_file(), 'POWERSHELL_NOT_FOUND')
    env = dict(os.environ)
    env['AB84D_CHK_PID'] = str(int(pid))
    env['AB84D_CHK_EXE'] = str(Path(expected_executable).resolve())
    env['AB84D_CHK_ENTRY'] = str(Path(expected_entrypoint_path).resolve())
    env['AB84D_CHK_SDIR'] = str(Path(expected_session_dir).resolve())
    env['AB84D_CHK_SID'] = str(expected_sidecar_id)
    try:
        proc = subprocess.run(
            [str(exe), '-NoProfile', '-NonInteractive', '-Command', _PS_LAUNCHER_CHECK],
            capture_output=True,
            timeout=float(timeout),
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise Invalid('BLOCKED_PLATFORM_LAUNCHER_UNVERIFIED') from None
    need(proc.returncode == 0, 'BLOCKED_PLATFORM_LAUNCHER_UNVERIFIED')
    try:
        info = json.loads(proc.stdout.decode('utf-8-sig'))
    except Exception:
        raise Invalid('BLOCKED_PLATFORM_LAUNCHER_UNVERIFIED') from None

    script_ok = bool(
        info.get('exe_match') is True
        and info.get('entrypoint_arg_match') is True
        and info.get('session_dir_arg_match') is True
        and info.get('sidecar_id_arg_match') is True
    )
    parent_name = str(info.get('parent_name') or '')
    # Actual Antigravity Sidecar platform host attestation is NOT claimed from generic Python parent
    platform_host_verified = False
    return {
        'os_executable_verified': bool(info.get('exe_match') is True),
        'script_identity_verified': script_ok,
        'parent_pid': int(info.get('parent_pid') or 0),
        'parent_name': parent_name,
        'platform_launcher_verified': platform_host_verified,
        'launcher_status': (
            'SCRIPT_BOUND_PLATFORM_HOST_UNVERIFIED'
            if script_ok
            else 'BLOCKED_PLATFORM_LAUNCHER_UNVERIFIED'
        ),
    }


def prepare_disposable_fixture_root(fixture_root):
    """Create a brand-new synthetic disposable fixture root compatible with
    the Coordinator's evidence gate. Clearly labeled synthetic (never copies
    production runtime state or secrets).
    """
    root_p = Path(fixture_root).absolute()
    need(not root_p.exists(), 'FIXTURE_ROOT_ALREADY_EXISTS')
    need(not _is_related_to_real_legacy(root_p), 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE')

    ws = root_p / 'AI_AGENT_BRIDGE_AB1_1A'
    state = ws / 'state'
    loop_dir = state / 'AB84_loop_service'
    job1 = loop_dir / 'jobs' / '1'
    arch = state / 'AB7_slot_archive'
    b41a = state / 'B41A_backup_20261201_2120'
    watch_dir = state / 'AB74_runtime_service'

    for d in (ws / 'inbox', ws / 'outbox', ws / 'config', job1, arch, b41a, watch_dir):
        d.mkdir(parents=True, exist_ok=False)

    legacy_cfg = PKG_DIR / 'legacy' / 'config' / 'bridge.config.example.json'
    (ws / 'config' / 'bridge.config.example.json').write_bytes(legacy_cfg.read_bytes())
    slot.prepare(ws)

    runtime_bytes = b'# SYNTHETIC DISPOSABLE FIXTURE ONLY - NOT PRODUCTION RUNTIME\n'
    (root_p / 'AB84_LOOP_SERVICE.py').write_bytes(runtime_bytes)

    halt_bytes = canonical({
        'fixture_marker': 'DISPOSABLE_SYNTHETIC_FIXTURE',
        'reason': 'REVIEW_REQUIRED_NO_RETRY',
    })
    (loop_dir / 'halt.json').write_bytes(halt_bytes)

    permit_bytes = canonical({
        'version': 1,
        'expires_at': EXPECTED_LEGACY_PERMIT_EXPIRY,
        'max_jobs': 2,
    })
    (loop_dir / 'permit.json').write_bytes(permit_bytes)

    claim = {'issue': 16, 'task_id': 'AB7-AB84-A', 'nonce': '00000000000000000000000000000000'}
    stop_ev = {'fullyIdle': True, 'terminationReason': 'NO_TOOL_CALL', 'conversationId': 'disposable-fixture-16'}
    for fname in ('arm.json', 'ready.json', 'released.json'):
        (job1 / fname).write_bytes(canonical(claim))
    (job1 / 'done.json').write_bytes(canonical({'claim': claim, 'stop': stop_ev}))

    issue_arch_bytes = canonical({**claim, 'comment_id': 1})
    life_arch_bytes = canonical({
        'issue': 16,
        'comment_id': 1,
        'evidence': {'state/AB74V32_stop.json': stop_ev},
    })
    (arch / 'issue-16.json').write_bytes(issue_arch_bytes)
    (arch / 'lifecycle-16.json').write_bytes(life_arch_bytes)

    xml_bytes = b'<Task><Settings><Enabled>false</Enabled></Settings></Task>\n'
    manifest_bytes = canonical({'fixture_marker': 'DISPOSABLE_SYNTHETIC_FIXTURE', 'scheduler': 'Disabled'})
    (b41a / 'AI_AGENT_BRIDGE_RUNTIME_SERVICE.xml').write_bytes(xml_bytes)
    (b41a / 'manifest.json').write_bytes(manifest_bytes)

    for rel in LOCKS:
        (ws / rel).write_bytes(b'0')

    root_res, ws_res = verify_disposable_fixture_root_boundary(root_p)
    halt_sha = _sha_bytes(halt_bytes)
    permit_sha = _sha_bytes(permit_bytes)
    fixture_hashes = {
        'AB84_LOOP_SERVICE.py': _sha_bytes(runtime_bytes),
        HALT_REL_KEY: halt_sha,
        'AI_AGENT_BRIDGE_AB1_1A/state/AB7_slot_archive/issue-16.json': _sha_bytes(issue_arch_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/AB7_slot_archive/lifecycle-16.json': _sha_bytes(life_arch_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/B41A_backup_20261201_2120/AI_AGENT_BRIDGE_RUNTIME_SERVICE.xml': _sha_bytes(xml_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/B41A_backup_20261201_2120/manifest.json': _sha_bytes(manifest_bytes),
    }
    return {
        'fixture_root': root_res,
        'workspace': ws_res,
        'fixture_hashes': fixture_hashes,
        'fixture_halt_sha256': halt_sha,
        'fixture_permit_sha256': permit_sha,
    }


def prepare_disposable_ready_session(
    *,
    session_dir,
    fixture_root,
    candidate_sha256,
    expected_sidecar_id,
    expected_project_uuid=None,
    approved_session_root=None,
    now=None,
    max_hold_seconds=MAX_READY_HOLD_SECONDS,
):
    """Prepare a fresh disposable READY session bound to `expected_sidecar_id`,
    optional pinned `expected_project_uuid`, `approved_session_root`, and an
    isolated synthetic fixture workspace.
    """
    need(
        isinstance(expected_sidecar_id, str) and SIDECAR_ID_RE.fullmatch(expected_sidecar_id) is not None,
        'EXPECTED_SIDECAR_ID_INVALID',
    )
    need(expected_sidecar_id != LEGACY_SIDECAR_ID, 'DISPOSABLE_MUST_NOT_USE_LEGACY_SIDECAR_ID')
    if expected_project_uuid is not None:
        _validate_uuid_str(expected_project_uuid, 'EXPECTED_PROJECT_UUID_INVALID')
    _, ws = verify_disposable_fixture_root_boundary(fixture_root)
    s_checked = verify_disposable_session_boundary(
        session_dir, approved_session_root=approved_session_root, must_exist=False
    )

    created = prepare_external_ready_session(
        session_dir=s_checked,
        workspace=ws,
        candidate_sha256=candidate_sha256,
        now=now,
        max_hold_seconds=max_hold_seconds,
    )
    contract = dict(created['contract'])
    contract['mode'] = 'DISPOSABLE_SIDECAR_READY_ONLY'
    contract['expected_sidecar_id'] = expected_sidecar_id
    if expected_project_uuid is not None:
        contract['expected_project_uuid'] = expected_project_uuid
    created['contract_path'].write_bytes(canonical(contract))
    created['contract'] = contract
    return created


def run_disposable_platform_handshake(
    *,
    fixture_root,
    session_dir,
    expected_package_manifest_sha256,
    expected_fixture_hashes,
    expected_fixture_halt_sha256,
    expected_fixture_permit_sha256,
    expected_sidecar_id,
    expected_watcher_executable,
    expected_entrypoint_sha256,
    expected_project_uuid=None,
    approved_session_root=None,
    require_verified_platform_launcher=False,
    hold_seconds=10.0,
    session_timeout_seconds=25.0,
):
    """Operational wrapper for a disposable READY-only Sidecar trial.

    - Enforces end-to-end identity binding (DISP-E01) BEFORE verified_identity
      assignment or STOP write.
    - Strictly isolated from ALL test hooks and mock context.
    - NEVER allows `allow_real_legacy_workspace=True`.
    - Reports ONLY observed verified evidence from READY/EXIT receipts, OS
      inspection, and launcher verification (never echoes expected inputs).
    """
    need(type(session_timeout_seconds) in (int, float)
         and hold_seconds < session_timeout_seconds <= MAX_DISPOSABLE_SESSION_TIMEOUT_SECONDS,
         'SESSION_TIMEOUT_OUT_OF_RANGE')
    extended_timing = session_timeout_seconds > MAX_SESSION_TIMEOUT_SECONDS
    if extended_timing:
        need(approved_session_root is not None and expected_project_uuid is not None,
             'EXTENDED_TIMING_EXPLICIT_SCOPE_REQUIRED')

    need(
        isinstance(expected_package_manifest_sha256, str)
        and HEX64_RE.fullmatch(expected_package_manifest_sha256) is not None,
        'APPROVED_PACKAGE_MANIFEST_HASH_REQUIRED',
    )
    need(
        isinstance(expected_fixture_halt_sha256, str)
        and HEX64_RE.fullmatch(expected_fixture_halt_sha256) is not None,
        'APPROVED_FIXTURE_HALT_HASH_REQUIRED',
    )
    need(
        isinstance(expected_fixture_permit_sha256, str)
        and HEX64_RE.fullmatch(expected_fixture_permit_sha256) is not None,
        'APPROVED_FIXTURE_PERMIT_HASH_REQUIRED',
    )
    need(
        isinstance(expected_entrypoint_sha256, str)
        and HEX64_RE.fullmatch(expected_entrypoint_sha256) is not None,
        'APPROVED_ENTRYPOINT_HASH_REQUIRED',
    )
    need(
        isinstance(expected_fixture_hashes, dict)
        and frozenset(expected_fixture_hashes.keys()) == REQUIRED_FIXTURE_HASH_KEYS
        and all(isinstance(v, str) and HEX64_RE.fullmatch(v) is not None for v in expected_fixture_hashes.values())
        and expected_fixture_hashes[HALT_REL_KEY] == expected_fixture_halt_sha256,
        'APPROVED_FIXTURE_HASHES_INVALID',
    )
    need(
        isinstance(expected_sidecar_id, str) and SIDECAR_ID_RE.fullmatch(expected_sidecar_id) is not None,
        'EXPECTED_SIDECAR_ID_INVALID',
    )
    need(expected_sidecar_id != LEGACY_SIDECAR_ID, 'DISPOSABLE_MUST_NOT_USE_LEGACY_SIDECAR_ID')
    if expected_project_uuid is not None:
        _validate_uuid_str(expected_project_uuid, 'EXPECTED_PROJECT_UUID_INVALID')
    need(
        isinstance(expected_watcher_executable, str) and Path(expected_watcher_executable).is_file(),
        'APPROVED_WATCHER_EXECUTABLE_REQUIRED',
    )

    root, ws_res = verify_disposable_fixture_root_boundary(fixture_root)
    sdir = verify_disposable_session_boundary(
        session_dir, approved_session_root=approved_session_root, must_exist=True
    )

    verified_pkg_sha = verify_package_manifest_integrity(
        PKG_DIR, expected_sha256=expected_package_manifest_sha256
    )
    entry_path = (PKG_DIR / 'disposable_watcher_entrypoint.py').resolve()
    need(entry_path.is_file() and not entry_path.is_symlink(), 'DISPOSABLE_ENTRYPOINT_MISSING')
    actual_entry_sha = hashlib.sha256(entry_path.read_bytes()).hexdigest()
    need(actual_entry_sha == expected_entrypoint_sha256, 'ENTRYPOINT_HASH_MISMATCH')

    contract = _read_json_utf8_sig(sdir / 'external_session_contract.json')
    need(contract.get('mode') == 'DISPOSABLE_SIDECAR_READY_ONLY', 'CONTRACT_MODE_MISMATCH')
    need(contract.get('expected_sidecar_id') == expected_sidecar_id, 'CONTRACT_SIDECAR_ID_MISMATCH')
    pinned_proj_uuid = expected_project_uuid or contract.get('expected_project_uuid')
    if expected_project_uuid is not None and contract.get('expected_project_uuid') is not None:
        need(expected_project_uuid == contract['expected_project_uuid'], 'CONTRACT_PROJECT_UUID_MISMATCH')

    if extended_timing:
        need(contract.get('expected_project_uuid') == expected_project_uuid,
             'EXTENDED_TIMING_CONTRACT_UUID_REQUIRED')
        halt_path = ws_res / 'state/AB84_loop_service/halt.json'
        halt = _read_json_utf8_sig(halt_path)
        need(isinstance(halt, dict) and halt.get('fixture_marker') == 'DISPOSABLE_SYNTHETIC_FIXTURE',
             'EXTENDED_TIMING_SYNTHETIC_FIXTURE_REQUIRED')

    # DISP-E01: End-to-end disposable identity pins enforced inside Coordinator BEFORE verified_identity & STOP
    disposable_pins = {
        'mode': 'DISPOSABLE_SIDECAR_READY_ONLY',
        'expected_sidecar_id': expected_sidecar_id,
        'expected_project_uuid': pinned_proj_uuid,
        'expected_entrypoint_path': str(entry_path),
        'expected_entrypoint_sha256': actual_entry_sha,
        'expected_package_manifest_sha256': verified_pkg_sha,
        'expected_workspace': str(ws_res),
        'launcher_verifier': verify_windows_disposable_launcher if os.name == 'nt' else None,
        'require_verified_platform_launcher': bool(require_verified_platform_launcher),
    }

    coordinator_type = _DisposableTimingCoordinator if extended_timing else ExternalWatcherCoordinator
    coord = coordinator_type(
        legacy_root=root,
        candidate_sha256=verified_pkg_sha,
        quiescence_checker=default_windows_quiescence_check,
        expected_hashes=dict(expected_fixture_hashes),
        expected_halt_sha256=expected_fixture_halt_sha256,
        expected_permit_expiry=EXPECTED_LEGACY_PERMIT_EXPIRY,
        expected_permit_sha256=expected_fixture_permit_sha256,
        clock=utc_text,
        allow_real_legacy_workspace=False,
        verify_package=True,
        package_dir=PKG_DIR,
        process_inspector=inspect_external_process,
        expected_watcher_executable=expected_watcher_executable,
        disposable_identity_pins=disposable_pins,
    )
    res = coord.run_handshake(
        session_dir=sdir,
        hold_seconds=hold_seconds,
        session_timeout_seconds=session_timeout_seconds,
    )
    # Report ONLY observed verified evidence from READY/EXIT receipts (never echo expected inputs)
    obs = res['observed_verified_identity']
    res['disposable_sidecar_id'] = obs['sidecar_id']
    res['disposable_project_uuid'] = obs['project_uuid']
    res['disposable_entrypoint_sha256'] = obs['entrypoint_sha256']
    res['disposable_entrypoint_path'] = obs['entrypoint_path']
    res['fixture_mode'] = 'DISPOSABLE_SYNTHETIC_FIXTURE'
    return res
