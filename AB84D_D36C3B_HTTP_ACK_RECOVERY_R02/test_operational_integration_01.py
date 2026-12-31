"""Targeted tests for AB84D-D36C3B-OPERATIONAL-INTEGRATION-01:
- Part A: OperationalHTTPSWire integrated exclusively via UnifiedMeteredTransport
- Part B: Independent Owner Permit Issuance (owner_permit_issuer.py)
- Zero real GitHub network calls, zero real PATs, zero AgentAPI calls.
"""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request

from live_boundary_contract import AttemptJournal, route
from live_read_preflight import BASE
from loopback_https_wire import SYNTHETIC_PAT
from operational_https_transport import (
    OperationalHTTPSWire,
    ProductionActivationGate,
    validate_operational_route,
)
from owner_permit_issuer import issue_independent_live_permit
from plan_protocol import Invalid, canonical, digest
from test_unified_live_candidate import T0, T1, CAND_HASH, _make_plan, _make_scratch_workspace
import unified_live_candidate as ulc
import uuid

# Distinct non-synthetic test token format (never hits real network).
TEST_OP_PAT = 'github_pat_' + 'B' * 40


def _setup_session(tmp):
    ws = _make_scratch_workspace(tmp)
    plan = _make_plan(T0)
    db_path = Path(tmp) / 'authority.db'
    anchor_path = Path(tmp) / 'anchor.db'
    manifest = ulc.build_session_manifest(
        session_id=str(uuid.uuid4()),
        workspace_path=ws,
        authority_db_path=db_path,
        authority_db_uuid=str(uuid.uuid4()),
        plan=plan,
        candidate_sha256=CAND_HASH,
        controller_role_id=str(uuid.uuid4()),
        watcher_role_id=str(uuid.uuid4()),
    )
    anchor = ulc.IndependentAnchor.create(anchor_path)
    store = ulc.AuthorityStore.initialize(manifest, plan, T0, anchor=anchor)
    ctrl_lease = ulc.LiveRoleLease(
        ulc.canonical_role_lock_path(ws, 'controller'),
        'controller', manifest['session_id'], manifest['authority_db_uuid'], store
    )
    ctrl_lease.acquire()
    watch_lease = ulc.LiveRoleLease(
        ulc.canonical_role_lock_path(ws, 'watcher'),
        'watcher', manifest['session_id'], manifest['authority_db_uuid'], store
    )
    watch_lease.acquire()
    journal_path = Path(tmp) / 'attempt_journal.db'
    journal = AttemptJournal(journal_path, manifest['plan_sha256'], plan['expires_at'], create=True)
    return ws, plan, manifest, store, ctrl_lease, watch_lease, journal


class TestOperationalTransportIntegration(unittest.TestCase):
    def test_1_rejects_synthetic_pat_on_bind(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, _, store, ctrl_lease, watch_lease, journal = _setup_session(tmp)
            try:
                wire = OperationalHTTPSWire()
                with self.assertRaisesRegex(Invalid, 'SYNTHETIC_CREDENTIAL_FORBIDDEN_IN_OPERATIONAL'):
                    ulc.UnifiedMeteredTransport(store, journal, wire, SYNTHETIC_PAT, ctrl_lease, clock=lambda: T1)
            finally:
                watch_lease.release()
                ctrl_lease.release()

    def test_2_rejects_arbitrary_host_repo_endpoint(self):
        bad_reqs = [
            Request('https://evil.example.com/repos/foo/bar/issues', method='GET'),
            Request('http://api.github.com/repos/foo/bar/issues', method='GET'),
            Request(BASE + '/pulls', method='GET'),
            Request(BASE + '/issues#frag', method='GET'),
        ]
        for req in bad_reqs:
            with self.assertRaisesRegex(Invalid, 'OPERATIONAL_ROUTE_OUT_OF_SCOPE'):
                validate_operational_route(req)

    def test_3_rejects_rehearsal_permit_in_operational_wire(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, store, ctrl_lease, watch_lease, journal = _setup_session(tmp)
            try:
                ch = ulc.build_rehearsal_bounded_challenge(
                    permit_id='PRM-REHEARSAL0001', manifest=manifest, plan=plan, issued_at=T0
                )
                permit = ulc.verify_rehearsal_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan, now=T1
                )
                store.activate_permit(permit, T1, allow_rehearsal=True)

                wire = OperationalHTTPSWire()
                transport = ulc.UnifiedMeteredTransport(store, journal, wire, TEST_OP_PAT, ctrl_lease, clock=lambda: T1)
                with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                    transport.request('repo')
                self.assertEqual(wire.attempts, 0)
            finally:
                watch_lease.release()
                ctrl_lease.release()

    def test_4_blocks_real_socket_when_activation_gate_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, store, ctrl_lease, watch_lease, journal = _setup_session(tmp)
            try:
                gate_all = ProductionActivationGate(
                    platform_host_attestation_verified=True,
                    runtime_cutover_verified=True,
                    owner_live_approval_verified=True,
                )
                ch = ulc.build_live_bounded_challenge(
                    permit_id='PRM-LIVEGATE0001', manifest=manifest, plan=plan, issued_at=T0
                )
                with patch('unified_live_candidate.verify_windows_interactive_console', return_value={'session_id': 1, 'same_account': True}):
                    permit = ulc.verify_live_bounded_consent(
                        challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                        now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                        account_checker=lambda: {'same_account': True, 'interactive': True},
                        allow_live_issuance=True,
                    )
                store.activate_permit(permit, T1, allow_rehearsal=False, live_activation_gate=gate_all)

                # Wire has default (disabled) activation gate -> MUST fail before any socket connect.
                wire = OperationalHTTPSWire(activation_gate=ProductionActivationGate())
                transport = ulc.UnifiedMeteredTransport(store, journal, wire, TEST_OP_PAT, ctrl_lease, clock=lambda: T1)
                with patch.object(wire, '_send_https', side_effect=AssertionError('SOCKET_MUST_NOT_BE_CALLED')):
                    with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                        transport.request('repo')
                self.assertEqual(wire.attempts, 0)
            finally:
                watch_lease.release()
                ctrl_lease.release()

    def test_5_once_only_claim_and_no_retry_after_uncertain_side_effect(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, store, ctrl_lease, watch_lease, journal = _setup_session(tmp)
            try:
                gate_all = ProductionActivationGate(
                    platform_host_attestation_verified=True,
                    runtime_cutover_verified=True,
                    owner_live_approval_verified=True,
                )
                ch = ulc.build_live_bounded_challenge(
                    permit_id='PRM-LIVEWIRE0002', manifest=manifest, plan=plan, issued_at=T0
                )
                with patch('unified_live_candidate.verify_windows_interactive_console', return_value={'session_id': 1, 'same_account': True}):
                    permit = ulc.verify_live_bounded_consent(
                        challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                        now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                        account_checker=lambda: {'same_account': True, 'interactive': True},
                        allow_live_issuance=True,
                    )
                store.activate_permit(permit, T1, allow_rehearsal=False, live_activation_gate=gate_all)

                wire = OperationalHTTPSWire(activation_gate=gate_all)
                transport = ulc.UnifiedMeteredTransport(store, journal, wire, TEST_OP_PAT, ctrl_lease, clock=lambda: T1)
                _, url = route('repo')
                with patch.object(wire, '_send_https', side_effect=TimeoutError('ACK_LOST')):
                    with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                        transport.request('repo')
                # Journal must now be halted/unsettled; any retry is blocked before socket.
                with patch.object(wire, '_send_https', side_effect=AssertionError('RETRY_FORBIDDEN')):
                    with self.assertRaises(Invalid):
                        transport.request('repo')
            finally:
                watch_lease.release()
                ctrl_lease.release()


class TestIndependentOwnerPermitIssuance(unittest.TestCase):
    def test_6_rejects_auto_approve_injected_verifier_and_rehearsal_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, store, ctrl_lease, watch_lease, _ = _setup_session(tmp)
            try:
                with self.assertRaisesRegex(Invalid, 'AUTO_APPROVE_FORBIDDEN_FOR_LIVE'):
                    issue_independent_live_permit(
                        store=store, manifest=manifest, plan=plan,
                        controller_lease=ctrl_lease, watcher_lease=watch_lease,
                        permit_id='PRM-LIVEISSUE001', auto_approve=True,
                    )
                with self.assertRaisesRegex(Invalid, 'INJECTED_VERIFIER_FORBIDDEN_FOR_LIVE'):
                    issue_independent_live_permit(
                        store=store, manifest=manifest, plan=plan,
                        controller_lease=ctrl_lease, watcher_lease=watch_lease,
                        permit_id='PRM-LIVEISSUE001',
                        account_checker=lambda: {'same_account': True, 'interactive': True},
                    )
                with self.assertRaisesRegex(Invalid, 'REHEARSAL_RECEIPT_FORBIDDEN_FOR_LIVE'):
                    issue_independent_live_permit(
                        store=store, manifest=manifest, plan=plan,
                        controller_lease=ctrl_lease, watcher_lease=watch_lease,
                        permit_id='PRM-LIVEISSUE001', rehearsal_receipt={'mode': 'REHEARSAL_BOUNDED_ONLY'},
                    )
                with self.assertRaisesRegex(Invalid, 'LIVE_CONSENT_SOURCE_FORBIDDEN'):
                    issue_independent_live_permit(
                        store=store, manifest=manifest, plan=plan,
                        controller_lease=ctrl_lease, watcher_lease=watch_lease,
                        permit_id='PRM-LIVEISSUE001', source_kind='OFFLINE_REHEARSAL_ONLY',
                    )
            finally:
                watch_lease.release()
                ctrl_lease.release()

    def test_7_rejects_forbidden_env_and_disabled_activation_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, store, ctrl_lease, watch_lease, _ = _setup_session(tmp)
            try:
                with patch.dict(os.environ, {'AB84D_SYNTHETIC_CONSENT': '1'}):
                    with self.assertRaisesRegex(Invalid, 'LIVE_CONSENT_ENV_FORBIDDEN'):
                        issue_independent_live_permit(
                            store=store, manifest=manifest, plan=plan,
                            controller_lease=ctrl_lease, watcher_lease=watch_lease,
                            permit_id='PRM-LIVEISSUE002',
                        )
                with self.assertRaisesRegex(Invalid, 'PRODUCTION_ACTIVATION_DISABLED:PLATFORM_HOST_ATTESTATION_UNVERIFIED'):
                    issue_independent_live_permit(
                        store=store, manifest=manifest, plan=plan,
                        controller_lease=ctrl_lease, watcher_lease=watch_lease,
                        permit_id='PRM-LIVEISSUE002',
                        activation_gate=ProductionActivationGate(),
                    )
            finally:
                watch_lease.release()
                ctrl_lease.release()

    def test_8_activate_permit_requires_gate_and_active_leases(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, store, ctrl_lease, watch_lease, _ = _setup_session(tmp)
            try:
                ch = ulc.build_live_bounded_challenge(
                    permit_id='PRM-LIVELEASE001', manifest=manifest, plan=plan, issued_at=T0
                )
                with patch('unified_live_candidate.verify_windows_interactive_console', return_value={'session_id': 1, 'same_account': True}):
                    permit = ulc.verify_live_bounded_consent(
                        challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                        now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                        account_checker=lambda: {'same_account': True, 'interactive': True},
                        allow_live_issuance=True,
                    )
                # Without live_activation_gate -> preserves R03 LIVE_PERMIT_ISSUANCE_DISABLED
                with self.assertRaisesRegex(Invalid, 'LIVE_PERMIT_ISSUANCE_DISABLED'):
                    store.activate_permit(permit, T1, allow_rehearsal=False)

                # Release watcher lease -> must fail closed even with satisfied gate
                watch_lease.release()
                gate_all = ProductionActivationGate(True, True, True)
                with self.assertRaisesRegex(Invalid, 'LIVE_PERMIT_ACTIVE_LEASES_REQUIRED'):
                    store.activate_permit(permit, T1, allow_rehearsal=False, live_activation_gate=gate_all)
            finally:
                try:
                    watch_lease.release()
                except Exception:
                    pass
                ctrl_lease.release()


if __name__ == '__main__':
    unittest.main(verbosity=2)
