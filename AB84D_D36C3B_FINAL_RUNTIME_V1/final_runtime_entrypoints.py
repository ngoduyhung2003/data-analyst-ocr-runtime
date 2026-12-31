"""AB84D D3.6c3b — Final Operational Controller & Watcher Entrypoints (Task D).

Provides fail-closed operational entrypoints for Windows / Antigravity runtime
after formal Runtime Cutover and Owner LIVE approval:
- `run_operational_controller(...)`
- `run_operational_watcher(...)`

Lifecycle phases strictly separated:
1. READY_NO_DISPATCH (physical lease acquisition + pre-issuance verification)
2. Owner Permit Issuance (independent Windows foreground console + durable anchor)
3. ACTIVE_LIVE_BOUNDED (metered HTTPS transport + AgentAPI dispatch)
4. HALT_RECONCILE_REQUIRED (on any uncertain side effect or gate failure)
5. Terminal close (COMPLETE or ABANDONED, physical lease release)

Never hardcodes PASS evidence and never auto-activates LIVE.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from https_rehearsal import utc_text
from live_boundary_contract import AttemptJournal
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    verify_operational_authority_bundle,
)
from operational_dispatch import AgentAPIDispatchAdapter
from operational_https_transport import OperationalHTTPSWire
from owner_permit_issuer import issue_independent_live_permit
from plan_protocol import Invalid, need
from platform_host_attestation import IndependentPlatformPins, PlatformHostEvidence
from unified_live_candidate import (
    AuthorityStore,
    IndependentAnchor,
    LiveRoleLease,
    UnifiedMeteredTransport,
    UnifiedWatcher,
    canonical_role_lock_path,
)


def run_operational_controller(
    *,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    anchor_path: Path,
    journal_path: Path,
    token: str,
    watcher_lease_evidence: dict[str, Any],
    expected_owner_account: str,
    platform_evidence: PlatformHostEvidence,
    platform_pins: IndependentPlatformPins,
    cutover_evidence: RuntimeCutoverEvidence,
    permit_id: str,
    now_fn=utc_text,
) -> dict[str, Any]:
    """Operational Controller entrypoint.
    Fails closed if anchor, leases, platform evidence, cutover evidence, or
    fresh Windows foreground Owner consent is missing or invalid.
    """
    need(isinstance(platform_evidence, PlatformHostEvidence), 'PLATFORM_EVIDENCE_REQUIRED')
    need(isinstance(platform_pins, IndependentPlatformPins), 'INDEPENDENT_PLATFORM_PINS_REQUIRED')
    need(isinstance(cutover_evidence, RuntimeCutoverEvidence), 'CUTOVER_EVIDENCE_REQUIRED')

    anchor = IndependentAnchor(anchor_path)
    store = AuthorityStore(manifest, plan, anchor=anchor)
    ctrl_lease = LiveRoleLease(
        canonical_role_lock_path(store.workspace, 'controller'),
        'controller',
        manifest['session_id'],
        manifest['authority_db_uuid'],
        store,
    )
    ctrl_lease.acquire()
    try:
        # Phase 1: READY_NO_DISPATCH -> Phase 2: Independent Owner Permit Issuance
        permit, bundle = issue_independent_live_permit(
            store=store,
            manifest=manifest,
            plan=plan,
            controller_lease=ctrl_lease,
            watcher_lease_evidence=watcher_lease_evidence,
            expected_owner_account=expected_owner_account,
            platform_evidence=platform_evidence,
            platform_pins=platform_pins,
            cutover_evidence=cutover_evidence,
            permit_id=permit_id,
            now_fn=now_fn,
        )

        # Phase 3: ACTIVE_LIVE_BOUNDED metered HTTPS transport binding
        journal = AttemptJournal(journal_path, manifest['plan_sha256'], plan['expires_at'], create=False)
        wire = OperationalHTTPSWire(authority_bundle=bundle)
        transport = UnifiedMeteredTransport(store, journal, wire, token, ctrl_lease, clock=now_fn)
        return {
            'phase': 'ACTIVE_LIVE_BOUNDED',
            'session_id': manifest['session_id'],
            'permit_id': permit['permit_id'],
            'transport_bound': transport is not None,
        }
    except BaseException:
        try:
            store.halt_session('CONTROLLER_OPERATIONAL_FAIL_CLOSED', now_fn())
        except Exception:
            pass
        raise
    finally:
        ctrl_lease.release()


def run_operational_watcher(
    *,
    manifest: dict[str, Any],
    plan: dict[str, Any],
    project_dir: Path,
    anchor_path: Path,
    authority_bundle: OperationalAuthorityBundle,
    step: str,
    allow_live_dispatch: bool = False,
    now_fn=utc_text,
) -> dict[str, Any]:
    """Operational Watcher entrypoint (runs in separate OS process from Controller).
    Independently verifies durable OperationalAuthorityBundle from `IndependentAnchor`
    before dispatching a single reserved step via AgentAPIDispatchAdapter.
    """
    need(isinstance(authority_bundle, OperationalAuthorityBundle), 'OP_E01_EVIDENCE_BOUND_AUTHORITY_REQUIRED')
    need(step in ('A', 'B'), 'DISPATCH_STEP_INVALID')

    anchor = IndependentAnchor(anchor_path)
    store = AuthorityStore(manifest, plan, anchor=anchor)
    watch_lease = LiveRoleLease(
        canonical_role_lock_path(store.workspace, 'watcher'),
        'watcher',
        manifest['session_id'],
        manifest['authority_db_uuid'],
        store,
    )
    watch_lease.acquire()
    try:
        now = now_fn()
        snap = store.check_in_session_gate(now)
        need(snap['status'] == 'ACTIVE', 'SESSION_NOT_ACTIVE:' + snap['status'])
        permit = snap.get('permit')
        need(isinstance(permit, dict), 'PERMIT_REQUIRED')

        # Independent cross-process verification against durable IndependentAnchor SQLite DB
        verify_operational_authority_bundle(
            authority_bundle,
            anchor=anchor,
            manifest=manifest,
            plan=plan,
            permit=permit,
            now=now,
        )

        watcher = UnifiedWatcher(
            manifest, plan, project_dir,
            store=store, lease=watch_lease, clock=now_fn,
        )
        adapter = AgentAPIDispatchAdapter(
            store=store,
            manifest=manifest,
            plan=plan,
            authority_bundle=authority_bundle,
            allow_live_dispatch=allow_live_dispatch,
        )
        watcher.dispatch_step(step, dispatch_adapter=adapter, operational_mode=True)
        return {
            'phase': 'DISPATCH_CONFIRMED',
            'session_id': manifest['session_id'],
            'step': step,
        }
    except BaseException:
        try:
            store.halt_session('WATCHER_OPERATIONAL_FAIL_CLOSED', now_fn())
        except Exception:
            pass
        raise
    finally:
        watch_lease.release()
