"""AB84D D3.6c3b — Durable Shared Operational Authority (R01).

- Stores durable consent issuance in `IndependentAnchor` SQLite DB (`consent_issuances`
  table) with explicit `issuance_origin` separation:
  - `'OWNER_FOREGROUND_CONSOLE'`: ONLY issuable via `owner_permit_issuer` using
    internal capability `_OWNER_CONSOLE_CAPABILITY`. Required by `OperationalHTTPSWire`
    and `AgentAPIDispatchAdapter`.
  - `'OFFLINE_FIXTURE_ONLY'`: Test-only fixture authority; strictly rejected by
    real operational transport and dispatch (`FIXTURE_AUTHORITY_FORBIDDEN_IN_OPERATIONAL`).
- Public callers cannot forge operational authority from arbitrary permit/evidence dicts.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Any

from plan_protocol import Invalid, digest, match, need, timestamp
from platform_host_attestation import (
    IndependentPlatformPins,
    PlatformHostEvidence,
    verify_platform_host_evidence,
)

OWNER_CONSOLE_ORIGIN = 'OWNER_FOREGROUND_CONSOLE'
OFFLINE_FIXTURE_ORIGIN = 'OFFLINE_FIXTURE_ONLY'

# Cooperative module-internal capability object: only `owner_permit_issuer`
# passes this when issuing from a verified Windows foreground Owner console.
_OWNER_CONSOLE_CAPABILITY = object()

CONSENT_ISSUANCE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS consent_issuances (
    seal_id TEXT PRIMARY KEY,
    issuance_origin TEXT NOT NULL,
    permit_id TEXT UNIQUE NOT NULL,
    permit_digest TEXT NOT NULL,
    session_id TEXT NOT NULL,
    authority_db_uuid TEXT NOT NULL,
    plan_sha256 TEXT NOT NULL,
    candidate_sha256 TEXT NOT NULL,
    controller_role_id TEXT NOT NULL,
    watcher_role_id TEXT NOT NULL,
    owner_account_id TEXT NOT NULL,
    console_session_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    ceilings_sha256 TEXT NOT NULL,
    platform_evidence_sha256 TEXT NOT NULL,
    cutover_evidence_sha256 TEXT NOT NULL,
    watcher_lease_evidence_sha256 TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    confirmed_at TEXT NOT NULL
)
"""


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
    """Durable, evidence-bound authority shared across Controller and Watcher."""
    session_id: str
    authority_db_uuid: str
    plan_sha256: str
    candidate_sha256: str
    platform_evidence: PlatformHostEvidence
    platform_pins: IndependentPlatformPins
    cutover_evidence: RuntimeCutoverEvidence
    consent_issuance_seal: str


def _insert_consent_issuance(
    *,
    anchor,
    issuance_origin: str,
    permit: dict[str, Any],
    owner_account_id: str,
    console_session_id: int,
    platform_evidence: PlatformHostEvidence,
    cutover_evidence: RuntimeCutoverEvidence,
    watcher_lease_evidence_sha256: str,
) -> str:
    need(anchor is not None and hasattr(anchor, 'tx'), 'LIVE_ANCHOR_REQUIRED')
    need(issuance_origin in (OWNER_CONSOLE_ORIGIN, OFFLINE_FIXTURE_ORIGIN), 'ISSUANCE_ORIGIN_INVALID')
    need(isinstance(permit, dict) and permit.get('mode') == 'LIVE_BOUNDED' and permit.get('live_authorized') is True, 'LIVE_PERMIT_MODE_REQUIRED')
    need(isinstance(owner_account_id, str) and bool(owner_account_id.strip()), 'OWNER_ACCOUNT_REQUIRED')
    need(type(console_session_id) is int and console_session_id > 0, 'INTERACTIVE_SESSION_REQUIRED')
    need(isinstance(platform_evidence, PlatformHostEvidence), 'PLATFORM_EVIDENCE_REQUIRED')
    need(isinstance(cutover_evidence, RuntimeCutoverEvidence), 'CUTOVER_EVIDENCE_REQUIRED')
    need(match(watcher_lease_evidence_sha256, r'[a-f0-9]{64}'), 'WATCHER_EVIDENCE_HASH_INVALID')

    seal_id = secrets.token_hex(32)
    p_digest = digest(permit)
    c_sha = digest(permit['ceilings'])
    plat_sha = digest(platform_evidence.__dict__)
    cut_sha = digest(cutover_evidence.__dict__)

    with anchor.tx() as c:
        c.execute(CONSENT_ISSUANCE_TABLE_SQL)
        existing = c.execute(
            'SELECT permit_id FROM consent_issuances WHERE permit_id=?',
            (permit['permit_id'],),
        ).fetchone()
        need(existing is None, 'PERMIT_ISSUANCE_REPLAY_DETECTED')
        c.execute(
            """INSERT INTO consent_issuances VALUES (
                ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
            )""",
            (
                seal_id,
                issuance_origin,
                permit['permit_id'],
                p_digest,
                permit['session_id'],
                permit['authority_db_uuid'],
                permit['plan_sha256'],
                permit['candidate_sha256'],
                permit['controller_role_id'],
                permit['watcher_role_id'],
                owner_account_id,
                int(console_session_id),
                permit['expires_at'],
                c_sha,
                plat_sha,
                cut_sha,
                watcher_lease_evidence_sha256,
                permit['issued_at'],
                permit['confirmed_at'],
            ),
        )
    return seal_id


def record_owner_console_consent_issuance(*, _capability, **kwargs) -> str:
    """Internal operational issuance recorder; requires _OWNER_CONSOLE_CAPABILITY."""
    need(_capability is _OWNER_CONSOLE_CAPABILITY, 'PUBLIC_OPERATIONAL_ISSUANCE_FORBIDDEN')
    return _insert_consent_issuance(issuance_origin=OWNER_CONSOLE_ORIGIN, **kwargs)


def record_fixture_only_consent_issuance(**kwargs) -> str:
    """Offline test fixture issuance ONLY. Strictly rejected by operational
    HTTPS transport and AgentAPI dispatch (`FIXTURE_AUTHORITY_FORBIDDEN_IN_OPERATIONAL`).
    """
    return _insert_consent_issuance(issuance_origin=OFFLINE_FIXTURE_ORIGIN, **kwargs)


def record_durable_consent_issuance(**kwargs) -> str:
    """Blocked public mutator: arbitrary callers cannot establish operational
    authority directly without going through independent Owner issuance.
    """
    raise Invalid('PUBLIC_OPERATIONAL_ISSUANCE_FORBIDDEN')


def verify_operational_authority_bundle(
    bundle: Any,
    *,
    anchor,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    permit: dict[str, Any],
    now: str,
    verify_files_on_disk: bool = False,
    allow_fixture_origin: bool = False,
) -> dict[str, Any]:
    """Single shared authority verifier used by AuthorityStore,
    OperationalHTTPSWire, and AgentAPIDispatchAdapter across processes.
    By default (`allow_fixture_origin=False`), rejects `OFFLINE_FIXTURE_ONLY`
    issuance so test-only authority can NEVER reach operational transport/dispatch.
    """
    need(isinstance(bundle, OperationalAuthorityBundle), 'OP_E01_EVIDENCE_BOUND_AUTHORITY_REQUIRED')
    need(anchor is not None and hasattr(anchor, 'tx'), 'LIVE_ANCHOR_REQUIRED')

    need(bundle.session_id == manifest['session_id'] == permit['session_id'], 'AUTHORITY_SESSION_MISMATCH')
    need(bundle.authority_db_uuid == manifest['authority_db_uuid'] == permit['authority_db_uuid'], 'AUTHORITY_DB_MISMATCH')
    need(bundle.plan_sha256 == manifest['plan_sha256'] == permit['plan_sha256'], 'AUTHORITY_PLAN_MISMATCH')
    need(bundle.candidate_sha256 == manifest['candidate_sha256'] == permit['candidate_sha256'], 'AUTHORITY_MANIFEST_MISMATCH')
    need(permit.get('mode') == 'LIVE_BOUNDED' and permit.get('live_authorized') is True, 'LIVE_PERMIT_MODE_REQUIRED')

    with anchor.tx() as c:
        c.execute(CONSENT_ISSUANCE_TABLE_SQL)
        row = c.execute(
            """SELECT issuance_origin, permit_id, permit_digest, session_id, authority_db_uuid,
                      plan_sha256, candidate_sha256, controller_role_id, watcher_role_id,
                      owner_account_id, console_session_id, expires_at, ceilings_sha256,
                      platform_evidence_sha256, cutover_evidence_sha256
               FROM consent_issuances WHERE seal_id=?""",
            (bundle.consent_issuance_seal,),
        ).fetchone()
    need(row is not None, 'OP_E01_UNSEALED_OR_SYNTHETIC_CONSENT_FORBIDDEN')
    (
        r_origin, r_pid, r_pdig, r_sess, r_db, r_plan, r_cand, r_ctrl, r_watch,
        r_owner, r_csess, r_exp, r_ceil, r_plat, r_cut,
    ) = row

    if not allow_fixture_origin:
        need(r_origin == OWNER_CONSOLE_ORIGIN, 'FIXTURE_AUTHORITY_FORBIDDEN_IN_OPERATIONAL')
    else:
        need(r_origin in (OWNER_CONSOLE_ORIGIN, OFFLINE_FIXTURE_ORIGIN), 'ISSUANCE_ORIGIN_INVALID')

    need(
        r_pid == permit['permit_id']
        and r_pdig == digest(permit)
        and r_sess == manifest['session_id']
        and r_db == manifest['authority_db_uuid']
        and r_plan == manifest['plan_sha256']
        and r_cand == manifest['candidate_sha256']
        and r_ctrl == manifest['controller_role_id']
        and r_watch == manifest['watcher_role_id']
        and r_exp == plan['expires_at']
        and r_ceil == digest(permit['ceilings'])
        and r_cut == digest(bundle.cutover_evidence.__dict__),
        'OP_E01_CONSENT_SEAL_BINDING_MISMATCH',
    )

    ce = bundle.cutover_evidence
    need(isinstance(ce, RuntimeCutoverEvidence), 'PRODUCTION_ACTIVATION_DISABLED:RUNTIME_CUTOVER_EVIDENCE_REQUIRED')
    need(ce.session_id == manifest['session_id'] and ce.candidate_sha256 == manifest['candidate_sha256'], 'CUTOVER_EVIDENCE_BINDING_MISMATCH')
    need(ce.legacy_halt_disposition == 'EXPLICIT_OWNER_CUTOVER_APPROVED', 'PRODUCTION_ACTIVATION_DISABLED:LEGACY_HALT_DISPOSITION_REQUIRED')
    need(match(ce.cutover_lock_gate_sha256, r'[a-f0-9]{64}'), 'CUTOVER_LOCK_GATE_HASH_INVALID')
    need(timestamp(ce.verified_at) <= timestamp(now), 'CUTOVER_EVIDENCE_CLOCK_INVALID')

    platform_summary = verify_platform_host_evidence(
        bundle.platform_evidence,
        manifest=manifest,
        pins=bundle.platform_pins,
        now=now,
        verify_files_on_disk=verify_files_on_disk,
    )

    return {
        'authority_verified': True,
        'durable_anchor_verified': True,
        'issuance_origin': r_origin,
        'session_id': bundle.session_id,
        'permit_id': permit['permit_id'],
        'owner_account_id': r_owner,
        'console_session_id': int(r_csess),
        'platform': platform_summary,
    }


def refresh_authority_bundle(
    bundle: OperationalAuthorityBundle,
    refreshed_evidence: PlatformHostEvidence,
    *,
    now: str,
) -> OperationalAuthorityBundle:
    """RA-E02: Propagate verified fresh OS/lease evidence into OperationalAuthorityBundle
    while strictly forbidding any mutation of identity, session, lease, host,
    entrypoint, grants, or policy fields. Only `observed_at` may advance monotonically.
    """
    need(isinstance(bundle, OperationalAuthorityBundle), 'OP_E01_EVIDENCE_BOUND_AUTHORITY_REQUIRED')
    need(isinstance(refreshed_evidence, PlatformHostEvidence), 'PLATFORM_EVIDENCE_REQUIRED')
    old_ev = bundle.platform_evidence
    immutable_keys = (
        'launcher_executable_path', 'launcher_executable_sha256',
        'watcher_pid', 'watcher_creation_time_100ns', 'watcher_executable_path',
        'parent_pid', 'parent_name', 'parsed_entrypoint_path', 'parsed_entrypoint_sha256',
        'parsed_session_dir', 'sidecar_id', 'project_uuid', 'workspace_path',
        'exact_grants', 'candidate_sha256', 'session_id', 'watcher_lease_id',
        'cryptographic_host_attestation_verified', 'attestation_policy',
    )
    for k in immutable_keys:
        need(getattr(refreshed_evidence, k) == getattr(old_ev, k), f'EVIDENCE_IDENTITY_MUTATION_FORBIDDEN:{k}')
    need(refreshed_evidence.physical_watch_lock_state == 'BUSY', 'WATCHER_PHYSICAL_LOCK_NOT_BUSY')
    need(timestamp(refreshed_evidence.observed_at) >= timestamp(old_ev.observed_at), 'EVIDENCE_CLOCK_ROLLBACK')
    need(timestamp(refreshed_evidence.observed_at) <= timestamp(now), 'EVIDENCE_FUTURE_CLOCK')
    return OperationalAuthorityBundle(
        session_id=bundle.session_id,
        authority_db_uuid=bundle.authority_db_uuid,
        plan_sha256=bundle.plan_sha256,
        candidate_sha256=bundle.candidate_sha256,
        platform_evidence=refreshed_evidence,
        platform_pins=bundle.platform_pins,
        cutover_evidence=bundle.cutover_evidence,
        consent_issuance_seal=bundle.consent_issuance_seal,
    )
