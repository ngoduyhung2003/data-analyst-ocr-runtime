"""AB84D D3.6c3b — Cooperative OS Attestation (Owner-Approved Pilot Policy).

Implements the Owner-approved Cooperative OS Attestation policy for the
LIVE_BOUNDED pilot (accepting cooperative process threat model):
- Does NOT require cryptographic Platform Host Attestation for this pilot.
- NEVER fakes `cryptographic_host_attestation_verified = True`.
- Replaces self-reported Booleans with real OS/process/metadata/file-hash
  verification against independently pinned expectations.
- Fails closed (BLOCKED) if any required evidence is missing or mismatched.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plan_protocol import Invalid, digest, match, need, timestamp

PINNED_ANTIGRAVITY_HOST_NAME = 'language_server.exe'
PINNED_ANTIGRAVITY_HOST_SHA256 = 'a8895eeba5c358b02ef369ce239e334aa4627b2a4e95763497b5242e098ebdee'
COOPERATIVE_OS_PILOT_POLICY = 'OWNER_APPROVED_COOPERATIVE_OS_PILOT'
UUID_RE = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
MAX_EVIDENCE_AGE_SECONDS = 15.0


@dataclass(frozen=True)
class IndependentPlatformPins:
    """Independently approved expected pins (never derived from the receipt being verified)."""
    expected_host_sha256: str
    expected_host_name: str
    expected_sidecar_id: str
    expected_project_uuid: str
    expected_entrypoint_path: str
    expected_entrypoint_sha256: str
    expected_grants: tuple[str, ...]
    expected_candidate_sha256: str


@dataclass(frozen=True)
class PlatformHostEvidence:
    """Observed cooperative OS/process/metadata evidence bound to session and leases."""
    launcher_executable_path: str
    launcher_executable_sha256: str
    watcher_pid: int
    watcher_creation_time_100ns: int
    watcher_executable_path: str
    parent_pid: int
    parent_name: str
    parsed_entrypoint_path: str
    parsed_entrypoint_sha256: str
    parsed_session_dir: str
    sidecar_id: str
    project_uuid: str
    workspace_path: str
    exact_grants: tuple[str, ...]
    candidate_sha256: str
    session_id: str
    watcher_lease_id: str
    observed_at: str
    physical_watch_lock_state: str
    # Cryptographic attestation is NEVER faked to True for cooperative OS evidence.
    cryptographic_host_attestation_verified: bool = False
    attestation_policy: str = COOPERATIVE_OS_PILOT_POLICY


def _norm(p: str) -> str:
    return os.path.normcase(os.path.realpath(p))


def _sha256_file(path: Path) -> str:
    need(path.is_file() and not path.is_symlink(), 'PINNED_FILE_MISSING_OR_SYMLINK')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_platform_host_evidence(
    evidence: PlatformHostEvidence,
    *,
    manifest: dict[str, Any],
    pins: IndependentPlatformPins,
    now: str,
    verify_files_on_disk: bool = False,
) -> dict[str, Any]:
    """Verify actual cooperative OS/process/metadata evidence against
    independently approved pins under OWNER_APPROVED_COOPERATIVE_OS_PILOT.
    Never accepts self-reported PASS Booleans; never sets cryptographic=True.
    """
    need(isinstance(evidence, PlatformHostEvidence), 'PLATFORM_EVIDENCE_REQUIRED')
    need(isinstance(pins, IndependentPlatformPins), 'INDEPENDENT_PLATFORM_PINS_REQUIRED')
    need(evidence.attestation_policy == COOPERATIVE_OS_PILOT_POLICY, 'ATTESTATION_POLICY_INVALID')
    need(evidence.cryptographic_host_attestation_verified is False, 'CRYPTOGRAPHIC_ATTESTATION_MUST_NOT_BE_FAKED')

    # 1. Launcher host identity
    need(match(evidence.launcher_executable_sha256, r'[a-f0-9]{64}'), 'HOST_HASH_INVALID')
    need(evidence.launcher_executable_sha256 == pins.expected_host_sha256, 'HOST_HASH_MISMATCH')
    need(evidence.parent_name.lower() == pins.expected_host_name.lower(), 'HOST_PARENT_NAME_MISMATCH')
    need(type(evidence.parent_pid) is int and evidence.parent_pid > 0, 'PARENT_PID_INVALID')

    # 2. Watcher OS process identity & physical lock & freshness
    need(type(evidence.watcher_pid) is int and evidence.watcher_pid > 0, 'WATCHER_PID_INVALID')
    need(type(evidence.watcher_creation_time_100ns) is int and evidence.watcher_creation_time_100ns > 0, 'CREATION_TIME_INVALID')
    need(isinstance(evidence.watcher_executable_path, str) and bool(evidence.watcher_executable_path.strip()), 'WATCHER_EXE_MISSING')
    need(evidence.physical_watch_lock_state == 'BUSY', 'WATCHER_PHYSICAL_LOCK_NOT_BUSY')
    age = (timestamp(now) - timestamp(evidence.observed_at)).total_seconds()
    need(0.0 <= age <= MAX_EVIDENCE_AGE_SECONDS, 'PLATFORM_EVIDENCE_STALE')

    # 3. Entrypoint, Sidecar ID, Project UUID, Workspace, Grants, Candidate, Session/Lease
    need(evidence.sidecar_id == pins.expected_sidecar_id, 'PLATFORM_SIDECAR_ID_MISMATCH')
    need(bool(UUID_RE.match(evidence.project_uuid)) and evidence.project_uuid.lower() == pins.expected_project_uuid.lower(), 'PLATFORM_PROJECT_UUID_MISMATCH')
    need(_norm(evidence.parsed_entrypoint_path) == _norm(pins.expected_entrypoint_path), 'PLATFORM_ENTRYPOINT_PATH_MISMATCH')
    need(evidence.parsed_entrypoint_sha256 == pins.expected_entrypoint_sha256, 'PLATFORM_ENTRYPOINT_HASH_MISMATCH')
    need(_norm(evidence.workspace_path) == _norm(manifest['workspace_path']), 'PLATFORM_WORKSPACE_MISMATCH')
    need(evidence.candidate_sha256 == pins.expected_candidate_sha256 == manifest['candidate_sha256'], 'PLATFORM_CANDIDATE_HASH_MISMATCH')
    need(evidence.session_id == manifest['session_id'], 'PLATFORM_SESSION_MISMATCH')
    need(isinstance(evidence.watcher_lease_id, str) and bool(evidence.watcher_lease_id.strip()), 'WATCHER_LEASE_ID_MISSING')

    norm_actual_grants = {g.replace('\\', '/').casefold() for g in evidence.exact_grants}
    norm_expected_grants = {g.replace('\\', '/').casefold() for g in pins.expected_grants}
    need(len(evidence.exact_grants) == len(pins.expected_grants) and norm_actual_grants == norm_expected_grants, 'PLATFORM_GRANTS_MISMATCH')

    if verify_files_on_disk:
        need(_sha256_file(Path(evidence.launcher_executable_path)) == pins.expected_host_sha256, 'HOST_DISK_HASH_MISMATCH')
        need(_sha256_file(Path(evidence.parsed_entrypoint_path)) == pins.expected_entrypoint_sha256, 'ENTRYPOINT_DISK_HASH_MISMATCH')

    return {
        'cooperative_os_evidence_verified': True,
        'cryptographic_host_attestation_verified': False,
        'attestation_policy': COOPERATIVE_OS_PILOT_POLICY,
        'host_sha256': evidence.launcher_executable_sha256,
        'sidecar_id': evidence.sidecar_id,
        'project_uuid': evidence.project_uuid,
        'session_id': evidence.session_id,
        'evidence_sha256': digest(evidence.__dict__),
    }


def refresh_cooperative_os_evidence(
    evidence: PlatformHostEvidence,
    *,
    store,
    manifest: dict[str, Any],
    now: str,
    process_inspector,
    lock_prober,
    watch_lock_path: Path,
) -> PlatformHostEvidence:
    """Perform a fresh OS process, physical lock, and AuthorityStore DB lease
    readback to refresh `observed_at` without weakening the 15s freshness check.
    """
    need(isinstance(evidence, PlatformHostEvidence), 'PLATFORM_EVIDENCE_REQUIRED')
    db_lease = store.get_lease('watcher')
    need(
        isinstance(db_lease, dict)
        and db_lease.get('active') is True
        and db_lease.get('pid') == evidence.watcher_pid
        and db_lease.get('role_id') == manifest['watcher_role_id']
        and db_lease.get('lease_id') == evidence.watcher_lease_id,
        'WATCHER_DB_LEASE_MISMATCH',
    )
    proc_info = process_inspector(evidence.watcher_pid)
    need(
        isinstance(proc_info, dict)
        and proc_info.get('inspection_verified') is True
        and proc_info.get('alive') is True
        and proc_info.get('creation_time_100ns') == evidence.watcher_creation_time_100ns
        and isinstance(proc_info.get('executable_path'), str)
        and _norm(proc_info['executable_path']) == _norm(evidence.watcher_executable_path),
        'WATCHER_OS_PROCESS_IDENTITY_MISMATCH',
    )
    lock_state = lock_prober(watch_lock_path)
    need(lock_state == 'BUSY', 'WATCHER_PHYSICAL_LOCK_NOT_BUSY')
    return PlatformHostEvidence(
        **{
            **evidence.__dict__,
            'observed_at': now,
            'physical_watch_lock_state': lock_state,
        }
    )


def _inspect_windows_parent_process(watcher_pid: int) -> dict[str, Any]:
    """Read-only Windows CIM query for parent process PID, name, and executable path."""
    import subprocess
    need(os.name == 'nt', 'WINDOWS_REQUIRED')
    need(type(watcher_pid) is int and watcher_pid > 0, 'WATCHER_PID_INVALID')
    ps = (
        f"$w = Get-CimInstance Win32_Process -Filter 'ProcessId={watcher_pid}' -ErrorAction Stop; "
        f"$p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $w.ParentProcessId) -ErrorAction Stop; "
        f"[PSCustomObject]@{{parent_pid=[int]$p.ProcessId; parent_name=[string]$p.Name; "
        f"launcher_executable_path=[string]$p.ExecutablePath}} | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', ps],
        capture_output=True, text=True, timeout=10.0, check=False,
    )
    need(proc.returncode == 0 and bool(proc.stdout.strip()), 'PARENT_PROCESS_INSPECTION_FAILED')
    return json.loads(proc.stdout.strip())


def acquire_observed_platform_evidence(
    *,
    watcher_ready: dict[str, Any],
    manifest: dict[str, Any],
    project_dir: Path,
    watch_lock_path: Path,
    now: str,
    lock_prober,
    parent_inspector=None,
) -> PlatformHostEvidence:
    """RA-E01: Acquire ACTUAL observed OS/process/metadata/file-hash evidence.
    NEVER copies expected pins into observed fields. Missing or unreadable
    evidence fails closed immediately.
    """
    need(isinstance(watcher_ready, dict), 'WATCHER_READY_REQUIRED')
    w_pid = watcher_ready.get('pid')
    w_ctime = watcher_ready.get('creation_time_100ns')
    w_exe = watcher_ready.get('executable_path')
    w_lease_id = watcher_ready.get('lease_id')
    parsed_entry = watcher_ready.get('entrypoint_path')
    parsed_sdir = watcher_ready.get('session_dir')
    project_uuid = watcher_ready.get('project_uuid')

    need(type(w_pid) is int and w_pid > 0, 'OBSERVED_WATCHER_PID_MISSING')
    need(type(w_ctime) is int and w_ctime > 0, 'OBSERVED_CREATION_TIME_MISSING')
    need(isinstance(w_exe, str) and bool(w_exe.strip()), 'OBSERVED_WATCHER_EXE_MISSING')
    need(isinstance(w_lease_id, str) and bool(w_lease_id.strip()), 'OBSERVED_LEASE_ID_MISSING')
    need(isinstance(parsed_entry, str) and bool(parsed_entry.strip()), 'OBSERVED_ENTRYPOINT_PATH_MISSING')
    need(isinstance(parsed_sdir, str) and bool(parsed_sdir.strip()), 'OBSERVED_SESSION_DIR_MISSING')
    need(isinstance(project_uuid, str) and bool(UUID_RE.match(project_uuid)), 'OBSERVED_PROJECT_UUID_INVALID')

    # 1. Actual parent / launcher OS identity & disk SHA-256
    p_insp = _inspect_windows_parent_process if parent_inspector is None else parent_inspector
    parent_info = p_insp(w_pid)
    need(isinstance(parent_info, dict), 'PARENT_PROCESS_INSPECTION_FAILED')
    launcher_exe = parent_info.get('launcher_executable_path')
    parent_name = parent_info.get('parent_name')
    parent_pid = parent_info.get('parent_pid')
    need(isinstance(launcher_exe, str) and bool(launcher_exe.strip()), 'OBSERVED_LAUNCHER_EXE_MISSING')
    need(isinstance(parent_name, str) and bool(parent_name.strip()), 'OBSERVED_PARENT_NAME_MISSING')
    need(type(parent_pid) is int and parent_pid > 0, 'OBSERVED_PARENT_PID_INVALID')

    launcher_sha = _sha256_file(Path(launcher_exe))
    entry_sha = _sha256_file(Path(parsed_entry))

    # 2. Actual Antigravity project metadata on disk (Sidecar ID, workspace URI, exact grants)
    meta_path = Path(project_dir) / f'{project_uuid}.json'
    need(meta_path.is_file() and not meta_path.is_symlink(), 'PROJECT_METADATA_FILE_MISSING')
    meta = json.loads(meta_path.read_text(encoding='utf-8-sig'))
    need(isinstance(meta, dict), 'PROJECT_METADATA_INVALID')
    obs_sidecar_id = meta.get('sidecar', {}).get('sidecarId')
    need(isinstance(obs_sidecar_id, str) and bool(obs_sidecar_id.strip()), 'OBSERVED_SIDECAR_ID_MISSING')

    resources = meta.get('projectResources', {}).get('resources')
    need(isinstance(resources, list) and len(resources) == 1 and isinstance(resources[0], dict), 'OBSERVED_WORKSPACE_MISSING')
    folder_uri = resources[0].get('folderUri')
    need(isinstance(folder_uri, str) and folder_uri.startswith('file:///'), 'OBSERVED_WORKSPACE_URI_INVALID')
    obs_workspace = folder_uri[len('file:///'):]

    grants_obj = meta.get('permissionGrants')
    need(isinstance(grants_obj, dict) and 'allow' not in grants_obj, 'OBSERVED_GRANTS_SCHEMA_INVALID')
    allow_list = grants_obj.get('permissionGrants', {}).get('allow')
    need(isinstance(allow_list, list) and all(isinstance(g, str) for g in allow_list), 'OBSERVED_GRANTS_MISSING')

    # 3. Actual physical watch.lock state
    lock_state = lock_prober(watch_lock_path)
    need(lock_state == 'BUSY', 'WATCHER_PHYSICAL_LOCK_NOT_BUSY')

    return PlatformHostEvidence(
        launcher_executable_path=launcher_exe,
        launcher_executable_sha256=launcher_sha,
        watcher_pid=w_pid,
        watcher_creation_time_100ns=w_ctime,
        watcher_executable_path=w_exe,
        parent_pid=parent_pid,
        parent_name=parent_name,
        parsed_entrypoint_path=parsed_entry,
        parsed_entrypoint_sha256=entry_sha,
        parsed_session_dir=parsed_sdir,
        sidecar_id=obs_sidecar_id,
        project_uuid=project_uuid,
        workspace_path=obs_workspace,
        exact_grants=tuple(allow_list),
        candidate_sha256=manifest['candidate_sha256'],
        session_id=manifest['session_id'],
        watcher_lease_id=w_lease_id,
        observed_at=now,
        physical_watch_lock_state=lock_state,
        cryptographic_host_attestation_verified=False,
        attestation_policy=COOPERATIVE_OS_PILOT_POLICY,
    )
