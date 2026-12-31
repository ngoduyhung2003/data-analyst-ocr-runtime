"""AB84D D3.6c3b — Evidence-Bound Operational Authority (OP-E01 Fix).

Replaces caller-supplied Boolean ProductionActivationGate with an
evidence-bound OperationalAuthorityBundle verified uniformly by both
AuthorityStore.activate_permit and OperationalHTTPSWire.exchange_reserved.

Threat model: cooperative process boundary; does not defend against
arbitrary malicious same-user OS code.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any

from plan_protocol import Invalid, digest, match, need, timestamp
from platform_host_attestation import PlatformHostEvidence, verify_platform_host_evidence

# Cooperative process-internal issuance registry: only `owner_permit_issuer`
# registers fresh interactive console consent records here. Caller-supplied
# dicts, imported receipts, or synthetic consent are never in this registry.
_SEALED_CONSENT_ISSUANCE_REGISTRY: dict[str, dict[str, Any]] = {}


def seal_owner_consent_issuance(
    *,
    permit: dict[str, Any],
    owner_account_id: str,
    console_session_id: int,
    watcher_lease_evidence_sha256: str,
) -> str:
    """Register a freshly issued interactive Owner consent record and return
    its opaque issuance seal token. Only called by `owner_permit_issuer`.
    """
    need(isinstance(permit, dict) and permit.get('mode') == 'LIVE_BOUNDED' and permit.get('live_authorized') is True, 'LIVE_PERMIT_MODE_REQUIRED')
    need(isinstance(owner_account_id, str) and bool(owner_account_id.strip()), 'OWNER_ACCOUNT_REQUIRED')
    need(type(console_session_id) is int and console_session_id > 0, 'INTERACTIVE_SESSION_REQUIRED')
    need(match(watcher_lease_evidence_sha256, r'[a-f0-9]{64}'), 'WATCHER_EVIDENCE_HASH_INVALID')

    seal_id = secrets.token_hex(32)
    _SEALED_CONSENT_ISSUANCE_REGISTRY[seal_id] = {
        'permit_id': permit['permit_id'],
        'session_id': permit['session_id'],
        'authority_db_uuid': permit['authority_db_uuid'],
        'plan_sha256': permit['plan_sha256'],
        'candidate_sha256': permit['candidate_sha256'],
        'consent_proof_sha256': permit['consent_proof_sha256'],
        'expires_at': permit['expires_at'],
        'owner_account_id': owner_account_id,
        'console_session_id': console_session_id,
        'watcher_lease_evidence_sha256': watcher_lease_evidence_sha256,
    }
    return seal_id


@dataclass(frozen=True)
class RuntimeCutoverEvidence:
    """Evidence-bound cutover record (replaces raw Boolean)."""
    session_id: str
    candidate_sha256: str
    legacy_halt_disposition: str
    cutover_lock_gate_sha256: str
    verified_at: str


@dataclass(frozen=True)
class OperationalAuthorityBundle:
    """Evidence-bound authority required by AuthorityStore and OperationalHTTPSWire."""
    session_id: str
    authority_db_uuid: str
    plan_sha256: str
    candidate_sha256: str
    platform_evidence: PlatformHostEvidence
    platform_expected_sidecar_id: str
    platform_expected_project_uuid: str
    platform_expected_entrypoint_path: str
    platform_expected_entrypoint_sha256: str
    platform_expected_grants: tuple[str, ...]
    cutover_evidence: RuntimeCutoverEvidence
    consent_issuance_seal: str


def verify_operational_authority_bundle(
    bundle: Any,
    *,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    permit: dict[str, Any],
    now: str,
) -> dict[str, Any]:
    """Single shared authority verification gate used by BOTH AuthorityStore
    and OperationalHTTPSWire. Rejects raw Booleans, synthetic consent,
    imported receipts, missing cutover evidence, or unverified platform
    host attestation.
    """
    need(isinstance(bundle, OperationalAuthorityBundle), 'OP_E01_EVIDENCE_BOUND_AUTHORITY_REQUIRED')

    # 1. Exact session / DB / plan / manifest binding
    need(bundle.session_id == manifest['session_id'] == permit['session_id'], 'AUTHORITY_SESSION_MISMATCH')
    need(bundle.authority_db_uuid == manifest['authority_db_uuid'] == permit['authority_db_uuid'], 'AUTHORITY_DB_MISMATCH')
    need(bundle.plan_sha256 == manifest['plan_sha256'] == permit['plan_sha256'], 'AUTHORITY_PLAN_MISMATCH')
    need(bundle.candidate_sha256 == manifest['candidate_sha256'] == permit['candidate_sha256'], 'AUTHORITY_MANIFEST_MISMATCH')
    need(permit.get('mode') == 'LIVE_BOUNDED' and permit.get('live_authorized') is True, 'LIVE_PERMIT_MODE_REQUIRED')

    # 2. Sealed Owner consent issuance verification (blocks synthetic/imported permits)
    sealed = _SEALED_CONSENT_ISSUANCE_REGISTRY.get(bundle.consent_issuance_seal)
    need(isinstance(sealed, dict), 'OP_E01_UNSEALED_OR_SYNTHETIC_CONSENT_FORBIDDEN')
    need(
        sealed['permit_id'] == permit['permit_id']
        and sealed['session_id'] == manifest['session_id']
        and sealed['authority_db_uuid'] == manifest['authority_db_uuid']
        and sealed['plan_sha256'] == manifest['plan_sha256']
        and sealed['candidate_sha256'] == manifest['candidate_sha256']
        and sealed['consent_proof_sha256'] == permit['consent_proof_sha256']
        and sealed['expires_at'] == plan['expires_at'],
        'OP_E01_CONSENT_SEAL_BINDING_MISMATCH',
    )

    # 3. Runtime Cutover evidence verification
    ce = bundle.cutover_evidence
    need(isinstance(ce, RuntimeCutoverEvidence), 'PRODUCTION_ACTIVATION_DISABLED:RUNTIME_CUTOVER_EVIDENCE_REQUIRED')
    need(ce.session_id == manifest['session_id'] and ce.candidate_sha256 == manifest['candidate_sha256'], 'CUTOVER_EVIDENCE_BINDING_MISMATCH')
    need(ce.legacy_halt_disposition == 'EXPLICIT_OWNER_CUTOVER_APPROVED', 'PRODUCTION_ACTIVATION_DISABLED:LEGACY_HALT_DISPOSITION_REQUIRED')
    need(match(ce.cutover_lock_gate_sha256, r'[a-f0-9]{64}'), 'CUTOVER_LOCK_GATE_HASH_INVALID')
    need(timestamp(ce.verified_at) <= timestamp(now), 'CUTOVER_EVIDENCE_CLOCK_INVALID')

    # 4. Platform Host Attestation verification (fails closed unless cryptographic attestation verified)
    platform_summary = verify_platform_host_evidence(
        bundle.platform_evidence,
        manifest=manifest,
        expected_sidecar_id=bundle.platform_expected_sidecar_id,
        expected_project_uuid=bundle.platform_expected_project_uuid,
        expected_entrypoint_path=bundle.platform_expected_entrypoint_path,
        expected_entrypoint_sha256=bundle.platform_expected_entrypoint_sha256,
        expected_grants=bundle.platform_expected_grants,
        require_cryptographic_attestation=True,
    )

    return {
        'authority_verified': True,
        'session_id': bundle.session_id,
        'permit_id': permit['permit_id'],
        'owner_account_id': sealed['owner_account_id'],
        'platform': platform_summary,
    }
