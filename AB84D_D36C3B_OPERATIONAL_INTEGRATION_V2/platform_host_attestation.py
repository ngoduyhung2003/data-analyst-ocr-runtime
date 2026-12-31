"""AB84D D3.6c3b — Platform Host Attestation Evidence Module (Part C).

Integrates cooperative OS/process/metadata evidence from Context Probe,
Disposable Platform R01, and B4.2c without conflating cooperative OS evidence
with cryptographic Platform Host Attestation.

Current Antigravity platform status: NO_DOCUMENTED_INTERFACE_FOUND for
cryptographic host attestation; `cryptographic_host_attestation_verified`
remains False (UNVERIFIED) unless an official vendor-signed attestation is
verified.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plan_protocol import Invalid, match, need

PINNED_ANTIGRAVITY_HOST_NAME = 'language_server.exe'
PINNED_ANTIGRAVITY_HOST_SHA256 = 'a8895eeba5c358b02ef369ce239e334aa4627b2a4e95763497b5242e098ebdee'
UUID_RE = re.compile(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')


@dataclass(frozen=True)
class PlatformHostEvidence:
    """Structured platform evidence bound to session, candidate, and workspace."""
    launcher_executable_path: str
    launcher_executable_sha256: str
    watcher_pid: int
    watcher_creation_time_100ns: int
    parent_pid: int
    parent_name: str
    parsed_entrypoint_path: str
    parsed_entrypoint_sha256: str
    sidecar_id: str
    project_uuid: str
    workspace_path: str
    exact_grants: tuple[str, ...]
    candidate_sha256: str
    session_id: str
    cooperative_os_evidence_verified: bool
    cryptographic_host_attestation_verified: bool = False
    attestation_status: str = 'COOPERATIVE_OS_EVIDENCE_ONLY_HOST_ATTESTATION_UNVERIFIED'


def _norm(p: str) -> str:
    return os.path.normcase(os.path.realpath(p))


def verify_platform_host_evidence(
    evidence: PlatformHostEvidence,
    *,
    manifest: dict[str, Any],
    expected_sidecar_id: str,
    expected_project_uuid: str,
    expected_entrypoint_path: str,
    expected_entrypoint_sha256: str,
    expected_grants: list[str] | tuple[str, ...],
    expected_host_sha256: str = PINNED_ANTIGRAVITY_HOST_SHA256,
    require_cryptographic_attestation: bool = True,
) -> dict[str, Any]:
    """Verify cooperative OS/process/metadata bindings and enforce
    cryptographic host attestation gate when required.
    Never upgrades cooperative OS evidence to cryptographic attestation.
    """
    need(isinstance(evidence, PlatformHostEvidence), 'PLATFORM_EVIDENCE_REQUIRED')
    need(match(evidence.launcher_executable_sha256, r'[a-f0-9]{64}'), 'HOST_HASH_INVALID')
    need(evidence.launcher_executable_sha256 == expected_host_sha256, 'HOST_HASH_MISMATCH')
    need(evidence.parent_name.lower() == PINNED_ANTIGRAVITY_HOST_NAME, 'HOST_PARENT_NAME_MISMATCH')
    need(type(evidence.watcher_pid) is int and evidence.watcher_pid > 0, 'WATCHER_PID_INVALID')
    need(type(evidence.parent_pid) is int and evidence.parent_pid > 0, 'PARENT_PID_INVALID')
    need(type(evidence.watcher_creation_time_100ns) is int and evidence.watcher_creation_time_100ns > 0, 'CREATION_TIME_INVALID')

    need(evidence.sidecar_id == expected_sidecar_id, 'PLATFORM_SIDECAR_ID_MISMATCH')
    need(bool(UUID_RE.match(evidence.project_uuid)) and evidence.project_uuid.lower() == expected_project_uuid.lower(), 'PLATFORM_PROJECT_UUID_MISMATCH')
    need(_norm(evidence.parsed_entrypoint_path) == _norm(expected_entrypoint_path), 'PLATFORM_ENTRYPOINT_PATH_MISMATCH')
    need(evidence.parsed_entrypoint_sha256 == expected_entrypoint_sha256, 'PLATFORM_ENTRYPOINT_HASH_MISMATCH')
    need(_norm(evidence.workspace_path) == _norm(manifest['workspace_path']), 'PLATFORM_WORKSPACE_MISMATCH')
    need(evidence.candidate_sha256 == manifest['candidate_sha256'], 'PLATFORM_CANDIDATE_HASH_MISMATCH')
    need(evidence.session_id == manifest['session_id'], 'PLATFORM_SESSION_MISMATCH')

    norm_actual_grants = {g.replace('\\', '/').casefold() for g in evidence.exact_grants}
    norm_expected_grants = {g.replace('\\', '/').casefold() for g in expected_grants}
    need(len(evidence.exact_grants) == len(expected_grants) and norm_actual_grants == norm_expected_grants, 'PLATFORM_GRANTS_MISMATCH')
    need(evidence.cooperative_os_evidence_verified is True, 'COOPERATIVE_OS_EVIDENCE_UNVERIFIED')

    # Cooperative OS evidence MUST NEVER be treated as cryptographic host attestation.
    if require_cryptographic_attestation:
        need(
            evidence.cryptographic_host_attestation_verified is True
            and evidence.attestation_status == 'CRYPTOGRAPHIC_HOST_ATTESTATION_VERIFIED',
            'PRODUCTION_ACTIVATION_DISABLED:PLATFORM_HOST_ATTESTATION_UNVERIFIED',
        )

    return {
        'cooperative_os_evidence_verified': True,
        'cryptographic_host_attestation_verified': bool(evidence.cryptographic_host_attestation_verified),
        'attestation_status': evidence.attestation_status,
        'host_sha256': evidence.launcher_executable_sha256,
        'sidecar_id': evidence.sidecar_id,
        'project_uuid': evidence.project_uuid,
        'session_id': evidence.session_id,
    }
