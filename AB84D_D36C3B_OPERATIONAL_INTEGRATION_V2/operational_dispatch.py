"""AB84D D3.6c3b — Operational Dispatch Integration (Part D).

Integrates operational dispatch through `UnifiedWatcher.dispatch_step` and
durable `AuthorityStore` reservation, reusing legacy slot/lifecycle contracts.

Because no supported operational AgentAPI/Sidecar dispatch execution interface
is verified or authorized yet, `OperationalDispatchAdapter` fails closed with
`BLOCKED_OPERATIONAL_DISPATCH_INTERFACE_UNVERIFIED` before executing any
real AI dispatch (`BRIDGE_AI_DISPATCH=0`).
"""

from __future__ import annotations

from typing import Any

from metered_legacy_slot import slot
from operational_authority import OperationalAuthorityBundle, verify_operational_authority_bundle
from plan_protocol import Invalid, need


class OperationalDispatchAdapter:
    """Authority-bound operational dispatch adapter for UnifiedWatcher.
    Binds exact session, step, task_id, nonce, issue, and OperationalAuthorityBundle.
    Prevents generic caller-supplied callbacks from bypassing operational authorization.
    """

    def __init__(self, *, store, manifest: dict[str, Any], plan: dict[str, Any], authority_bundle: OperationalAuthorityBundle):
        need(isinstance(authority_bundle, OperationalAuthorityBundle), 'OP_E01_EVIDENCE_BOUND_AUTHORITY_REQUIRED')
        self._store = store
        self._manifest = manifest
        self._plan = plan
        self._authority_bundle = authority_bundle
        self.dispatch_attempts = 0

    def __call__(self, workspace, step: str, claim: dict[str, Any], task: dict[str, Any], now: str):
        need(step in ('A', 'B'), 'DISPATCH_STEP_INVALID')
        snap = self._store.check_in_session_gate(now)
        need(snap['status'] == 'ACTIVE', 'SESSION_NOT_ACTIVE:' + snap['status'])
        permit = snap.get('permit')
        need(isinstance(permit, dict), 'PERMIT_REQUIRED')

        # 1. Verify full evidence-bound operational authority (including Platform Host Attestation)
        verify_operational_authority_bundle(
            self._authority_bundle,
            manifest=self._manifest,
            plan=self._plan,
            permit=permit,
            now=now,
        )

        # 2. Verify durable AuthorityStore DISPATCH_RESERVED reservation matches exact step/task/nonce/issue
        res = snap.get('active_reservation')
        need(
            isinstance(res, dict)
            and res.get('kind') == 'DISPATCH'
            and res.get('step') == step
            and res.get('issue') == claim.get('issue')
            and res.get('task_id') == task.get('task_id')
            and res.get('nonce') == task.get('nonce'),
            'DISPATCH_RESERVATION_BINDING_MISMATCH',
        )
        slot.rules_ok(workspace)

        # 3. Fail closed: no supported operational AgentAPI/Sidecar dispatch execution interface is verified.
        raise Invalid('BLOCKED_OPERATIONAL_DISPATCH_INTERFACE_UNVERIFIED')
