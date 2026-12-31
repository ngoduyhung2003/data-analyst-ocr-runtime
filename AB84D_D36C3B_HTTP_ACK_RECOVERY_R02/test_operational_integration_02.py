"""Targeted tests for AB84D-D36C3B-OPERATIONAL-INTEGRATION-02:
- OP-E01: Evidence-bound OperationalAuthorityBundle (rejects Booleans & synthetic consent)
- OP-E02: Multi-process Watcher lease verification + pinned Owner account
- Part C: Platform Host Attestation (cooperative OS evidence vs cryptographic gate)
- Part D: Operational Dispatch integration (blocks generic bypass & fails closed)
Zero real GitHub calls, zero real PATs, zero real AgentAPI/AI dispatch.
"""

import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from live_boundary_contract import AttemptJournal
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    seal_owner_consent_issuance,
    verify_operational_authority_bundle,
)
from operational_dispatch import OperationalDispatchAdapter
from operational_https_transport import OperationalHTTPSWire
from owner_permit_issuer import (
    issue_independent_live_permit,
    verify_multiprocess_watcher_lease,
    verify_windows_foreground_owner_console,
)
from plan_protocol import Invalid, digest
from platform_host_attestation import (
    PINNED_ANTIGRAVITY_HOST_SHA256,
    PlatformHostEvidence,
    verify_platform_host_evidence,
)
from test_unified_live_candidate import CAND_HASH, T0, T1, _make_plan, _make_scratch_workspace
import unified_live_candidate as ulc

TEST_OP_PAT = 'github_pat_' + 'C' * 40
TEST_UUID = '7b27e1a8-2658-4eb5-906d-ea03721fb327'
TEST_SIDECAR = 'ab84d-ready-probe-once'
TEST_ENTRY_SHA = 'e90c26ecf358ec9bcbd2f33a2f6240bb0ffd35d6e2c7793d6cb1c20e9f932b78'


def _setup_v2_session(tmp):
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
    journal = AttemptJournal(Path(tmp) / 'attempt_journal.db', manifest['plan_sha256'], plan['expires_at'], create=True)
    return ws, plan, manifest, store, ctrl_lease, journal


def _make_platform_evidence(ws, manifest, *, crypto_verified=False):
    grants = (
        f'read_file({ws}/AB7_SLOT_RULES.md)',
        f'read_file({ws}/inbox/AB7-SLOT.task.json)',
        f'write_file({ws}/outbox/AB7-SLOT.result.json)',
    )
    ev = PlatformHostEvidence(
        launcher_executable_path=r'C:\Users\Asus-FPT\AppData\Local\Programs\antigravity\resources\bin\language_server.exe',
        launcher_executable_sha256=PINNED_ANTIGRAVITY_HOST_SHA256,
        watcher_pid=os.getpid() + 1000,
        watcher_creation_time_100ns=134418891455555008,
        parent_pid=4208,
        parent_name='language_server.exe',
        parsed_entrypoint_path=str(ws / 'disposable_watcher_entrypoint.py'),
        parsed_entrypoint_sha256=TEST_ENTRY_SHA,
        sidecar_id=TEST_SIDECAR,
        project_uuid=TEST_UUID,
        workspace_path=str(ws),
        exact_grants=grants,
        candidate_sha256=manifest['candidate_sha256'],
        session_id=manifest['session_id'],
        cooperative_os_evidence_verified=True,
        cryptographic_host_attestation_verified=crypto_verified,
        attestation_status=(
            'CRYPTOGRAPHIC_HOST_ATTESTATION_VERIFIED'
            if crypto_verified
            else 'COOPERATIVE_OS_EVIDENCE_ONLY_HOST_ATTESTATION_UNVERIFIED'
        ),
    )
    return ev, grants


def _make_live_permit(manifest, plan):
    ch = ulc.build_live_bounded_challenge(
        permit_id='PRM-LIVEV2TEST001', manifest=manifest, plan=plan, issued_at=T0
    )
    with patch('unified_live_candidate.verify_windows_interactive_console', return_value={'session_id': 1, 'same_account': True}):
        return ulc.verify_live_bounded_consent(
            challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
            now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
            account_checker=lambda: {'same_account': True, 'interactive': True},
            allow_live_issuance=True,
        )


class TestOpE01EvidenceBoundAuthority(unittest.TestCase):
    def test_1_rejects_boolean_or_unsealed_synthetic_consent_before_activation_and_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, ctrl_lease, journal = _setup_v2_session(tmp)
            try:
                permit = _make_live_permit(manifest, plan)
                # Raw Boolean or fake object rejected BEFORE activation
                with self.assertRaisesRegex(Invalid, 'OP_E01_EVIDENCE_BOUND_AUTHORITY_REQUIRED'):
                    store.activate_permit(permit, T1, allow_rehearsal=False, authority_bundle={'all_true': True})

                # Unsealed / synthetic consent seal rejected BEFORE activation
                ev, grants = _make_platform_evidence(ws, manifest, crypto_verified=False)
                cutover = RuntimeCutoverEvidence(
                    session_id=manifest['session_id'],
                    candidate_sha256=manifest['candidate_sha256'],
                    legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
                    cutover_lock_gate_sha256='a' * 64,
                    verified_at=T0,
                )
                unsealed_bundle = OperationalAuthorityBundle(
                    session_id=manifest['session_id'],
                    authority_db_uuid=manifest['authority_db_uuid'],
                    plan_sha256=manifest['plan_sha256'],
                    candidate_sha256=manifest['candidate_sha256'],
                    platform_evidence=ev,
                    platform_expected_sidecar_id=TEST_SIDECAR,
                    platform_expected_project_uuid=TEST_UUID,
                    platform_expected_entrypoint_path=str(ws / 'disposable_watcher_entrypoint.py'),
                    platform_expected_entrypoint_sha256=TEST_ENTRY_SHA,
                    platform_expected_grants=grants,
                    cutover_evidence=cutover,
                    consent_issuance_seal='forged_unsealed_token',
                )
                with self.assertRaisesRegex(Invalid, 'OP_E01_UNSEALED_OR_SYNTHETIC_CONSENT_FORBIDDEN'):
                    store.activate_permit(permit, T1, allow_rehearsal=False, authority_bundle=unsealed_bundle)

                # Even with a valid seal, cooperative OS evidence without cryptographic attestation fails closed
                valid_seal = seal_owner_consent_issuance(
                    permit=permit, owner_account_id='OwnerUser', console_session_id=1,
                    watcher_lease_evidence_sha256='b' * 64,
                )
                coop_only_bundle = OperationalAuthorityBundle(
                    session_id=manifest['session_id'],
                    authority_db_uuid=manifest['authority_db_uuid'],
                    plan_sha256=manifest['plan_sha256'],
                    candidate_sha256=manifest['candidate_sha256'],
                    platform_evidence=ev,
                    platform_expected_sidecar_id=TEST_SIDECAR,
                    platform_expected_project_uuid=TEST_UUID,
                    platform_expected_entrypoint_path=str(ws / 'disposable_watcher_entrypoint.py'),
                    platform_expected_entrypoint_sha256=TEST_ENTRY_SHA,
                    platform_expected_grants=grants,
                    cutover_evidence=cutover,
                    consent_issuance_seal=valid_seal,
                )
                with self.assertRaisesRegex(Invalid, 'PRODUCTION_ACTIVATION_DISABLED:PLATFORM_HOST_ATTESTATION_UNVERIFIED'):
                    store.activate_permit(permit, T1, allow_rehearsal=False, authority_bundle=coop_only_bundle)

                # OperationalHTTPSWire also rejects non-bundle authority at init
                with self.assertRaisesRegex(Invalid, 'OP_E01_EVIDENCE_BOUND_AUTHORITY_REQUIRED'):
                    OperationalHTTPSWire(authority_bundle={'bypass': True})
            finally:
                ctrl_lease.release()


class TestOpE02MultiprocessLeaseAndOwnerPinning(unittest.TestCase):
    def test_2_multiprocess_watcher_lease_verification_and_physical_lock_enforcement(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, ctrl_lease, _ = _setup_v2_session(tmp)
            try:
                other_pid = os.getpid() + 5000
                lease_id = str(uuid.uuid4())
                store.record_lease('watcher', lease_id, manifest['watcher_role_id'], other_pid, active=True)
                evidence = {
                    'session_id': manifest['session_id'],
                    'authority_db_uuid': manifest['authority_db_uuid'],
                    'role': 'watcher',
                    'role_id': manifest['watcher_role_id'],
                    'lease_id': lease_id,
                    'pid': other_pid,
                    'creation_time_100ns': 134418891455555008,
                    'executable_path': sys.executable,
                    'observed_at': T1,
                }
                good_proc = lambda pid: {
                    'inspection_verified': True,
                    'alive': True,
                    'creation_time_100ns': 134418891455555008,
                    'executable_path': sys.executable,
                }

                # 1. Valid multi-process evidence + BUSY physical lock -> PASS
                res = verify_multiprocess_watcher_lease(
                    store=store, manifest=manifest, watcher_lease_evidence=evidence,
                    now=T1, process_inspector=good_proc, lock_prober=lambda p: 'BUSY',
                )
                self.assertTrue(res['watcher_lease_verified'])
                self.assertEqual(res['pid'], other_pid)

                # 2. DB active=True alone is NOT sufficient if physical lock is FREE
                with self.assertRaisesRegex(Invalid, 'WATCHER_PHYSICAL_LOCK_NOT_BUSY'):
                    verify_multiprocess_watcher_lease(
                        store=store, manifest=manifest, watcher_lease_evidence=evidence,
                        now=T1, process_inspector=good_proc, lock_prober=lambda p: 'FREE',
                    )

                # 3. Same-PID watcher rejected (must be separate process)
                same_pid_ev = dict(evidence, pid=os.getpid())
                with self.assertRaisesRegex(Invalid, 'WATCHER_MUST_BE_SEPARATE_PROCESS'):
                    verify_multiprocess_watcher_lease(
                        store=store, manifest=manifest, watcher_lease_evidence=same_pid_ev,
                        now=T1, process_inspector=good_proc, lock_prober=lambda p: 'BUSY',
                    )

                # 4. Stale evidence (>15s) rejected
                stale_ev = dict(evidence, observed_at=T0)
                with self.assertRaisesRegex(Invalid, 'WATCHER_LEASE_EVIDENCE_STALE'):
                    verify_multiprocess_watcher_lease(
                        store=store, manifest=manifest, watcher_lease_evidence=stale_ev,
                        now=T1, process_inspector=good_proc, lock_prober=lambda p: 'BUSY',
                    )
            finally:
                ctrl_lease.release()

    def test_3_pinned_owner_account_required(self):
        with self.assertRaisesRegex(Invalid, 'PINNED_OWNER_ACCOUNT_REQUIRED'):
            verify_windows_foreground_owner_console(expected_owner_account='')


class TestPlatformAttestationAndOperationalDispatch(unittest.TestCase):
    def test_4_cooperative_os_evidence_never_upgraded_to_cryptographic(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, ctrl_lease, _ = _setup_v2_session(tmp)
            try:
                ev, grants = _make_platform_evidence(ws, manifest, crypto_verified=False)
                # Cooperative OS verification succeeds when cryptographic gate is not requested
                summary = verify_platform_host_evidence(
                    ev, manifest=manifest, expected_sidecar_id=TEST_SIDECAR,
                    expected_project_uuid=TEST_UUID,
                    expected_entrypoint_path=str(ws / 'disposable_watcher_entrypoint.py'),
                    expected_entrypoint_sha256=TEST_ENTRY_SHA,
                    expected_grants=grants,
                    require_cryptographic_attestation=False,
                )
                self.assertTrue(summary['cooperative_os_evidence_verified'])
                self.assertFalse(summary['cryptographic_host_attestation_verified'])

                # Strict cryptographic gate MUST fail closed
                with self.assertRaisesRegex(Invalid, 'PRODUCTION_ACTIVATION_DISABLED:PLATFORM_HOST_ATTESTATION_UNVERIFIED'):
                    verify_platform_host_evidence(
                        ev, manifest=manifest, expected_sidecar_id=TEST_SIDECAR,
                        expected_project_uuid=TEST_UUID,
                        expected_entrypoint_path=str(ws / 'disposable_watcher_entrypoint.py'),
                        expected_entrypoint_sha256=TEST_ENTRY_SHA,
                        expected_grants=grants,
                        require_cryptographic_attestation=True,
                    )
            finally:
                ctrl_lease.release()

    def test_5_operational_dispatch_blocks_generic_bypass_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, ctrl_lease, _ = _setup_v2_session(tmp)
            watch_lease = ulc.LiveRoleLease(
                ulc.canonical_role_lock_path(ws, 'watcher'),
                'watcher', manifest['session_id'], manifest['authority_db_uuid'], store
            )
            watch_lease.acquire()
            try:
                # Build dummy project dir for UnifiedWatcher
                from test_unified_live_candidate import _make_project_dir
                pdir = _make_project_dir(tmp, ws, TEST_UUID)
                env = {
                    'ANTIGRAVITY_PROJECT_ID': TEST_UUID,
                    'ANTIGRAVITY_LS_ADDRESS': '127.0.0.1:1',
                    'ANTIGRAVITY_CSRF_TOKEN': 'synthetic-csrf-not-real',
                }
                watcher = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=watch_lease, env=env, which=lambda x: 'agentapi', clock=lambda: T1)
                # Generic callable MUST be rejected in operational_mode=True
                with self.assertRaisesRegex(Invalid, 'OPERATIONAL_DISPATCH_BYPASS_FORBIDDEN'):
                    watcher.dispatch_step('A', dispatch_adapter=lambda *a: None, operational_mode=True)
            finally:
                watch_lease.release()
                ctrl_lease.release()


if __name__ == '__main__':
    unittest.main(verbosity=2)
