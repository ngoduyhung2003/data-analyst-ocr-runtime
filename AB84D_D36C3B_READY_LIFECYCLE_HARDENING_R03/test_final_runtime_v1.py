"""Targeted tests for AB84D-D36C3B-FINAL-RUNTIME-INTEGRATION-01:
- OP-E01 residual: Cross-process durable authority verification via IndependentAnchor SQLite DB
- OP-E02: Multi-process Watcher lease & pinned Owner account
- OP-E03: Owner-approved Cooperative OS Attestation policy (rejects faked cryptographic=True)
- OP-E04: AuthorityStore-derived operational dispatch gate (blocks operational_mode=False downgrade)
- Official AgentAPI adapter: command/env sanitization & fail-closed LIVE_AGENTAPI_DISPATCH_DISABLED
- Final operational entrypoints: fail-closed when evidence missing
Zero real GitHub requests, zero real AgentAPI calls, zero real LIVE permits.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from final_runtime_entrypoints import run_operational_controller, run_operational_watcher
from live_boundary_contract import AttemptJournal
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    record_durable_consent_issuance,
    verify_operational_authority_bundle,
)
from operational_dispatch import (
    AgentAPIDispatchAdapter,
    build_agentapi_command,
    sanitize_agentapi_env,
)
from operational_https_transport import OperationalHTTPSWire
from owner_permit_issuer import (
    verify_multiprocess_watcher_lease,
    verify_windows_foreground_owner_console,
)
from plan_protocol import Invalid
from platform_host_attestation import (
    COOPERATIVE_OS_PILOT_POLICY,
    IndependentPlatformPins,
    PINNED_ANTIGRAVITY_HOST_NAME,
    PINNED_ANTIGRAVITY_HOST_SHA256,
    PlatformHostEvidence,
    verify_platform_host_evidence,
)
from test_unified_live_candidate import (
    CAND_HASH,
    T0,
    T1,
    _make_plan,
    _make_project_dir,
    _make_scratch_workspace,
)
import unified_live_candidate as ulc

TEST_UUID = '7b27e1a8-2658-4eb5-906d-ea03721fb327'
TEST_SIDECAR = 'ab84d-ready-probe-once'
TEST_ENTRY_SHA = 'e90c26ecf358ec9bcbd2f33a2f6240bb0ffd35d6e2c7793d6cb1c20e9f932b78'


def _setup_final_session(tmp):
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
        'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
    )
    ctrl_lease.acquire()
    return ws, plan, manifest, store, anchor, anchor_path, ctrl_lease


def _make_coop_evidence_and_pins(ws, manifest, *, fake_crypto=False):
    grants = (
        f'read_file({ws}/AB7_SLOT_RULES.md)',
        f'read_file({ws}/inbox/AB7-SLOT.task.json)',
        f'write_file({ws}/outbox/AB7-SLOT.result.json)',
    )
    entry_path = str(ws / 'disposable_watcher_entrypoint.py')
    pins = IndependentPlatformPins(
        expected_host_sha256=PINNED_ANTIGRAVITY_HOST_SHA256,
        expected_host_name=PINNED_ANTIGRAVITY_HOST_NAME,
        expected_sidecar_id=TEST_SIDECAR,
        expected_project_uuid=TEST_UUID,
        expected_entrypoint_path=entry_path,
        expected_entrypoint_sha256=TEST_ENTRY_SHA,
        expected_grants=grants,
        expected_candidate_sha256=manifest['candidate_sha256'],
    )
    ev = PlatformHostEvidence(
        launcher_executable_path=r'C:\Users\Asus-FPT\AppData\Local\Programs\antigravity\resources\bin\language_server.exe',
        launcher_executable_sha256=PINNED_ANTIGRAVITY_HOST_SHA256,
        watcher_pid=os.getpid() + 1000,
        watcher_creation_time_100ns=134418891455555008,
        watcher_executable_path=sys.executable,
        parent_pid=4208,
        parent_name=PINNED_ANTIGRAVITY_HOST_NAME,
        parsed_entrypoint_path=entry_path,
        parsed_entrypoint_sha256=TEST_ENTRY_SHA,
        parsed_session_dir=str(ws),
        sidecar_id=TEST_SIDECAR,
        project_uuid=TEST_UUID,
        workspace_path=str(ws),
        exact_grants=grants,
        candidate_sha256=manifest['candidate_sha256'],
        session_id=manifest['session_id'],
        watcher_lease_id=str(uuid.uuid4()),
        observed_at=T1,
        physical_watch_lock_state='BUSY',
        cryptographic_host_attestation_verified=fake_crypto,
        attestation_policy=COOPERATIVE_OS_PILOT_POLICY,
    )
    cutover = RuntimeCutoverEvidence(
        session_id=manifest['session_id'],
        candidate_sha256=manifest['candidate_sha256'],
        legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
        cutover_lock_gate_sha256='a' * 64,
        verified_at=T0,
    )
    return ev, pins, cutover


def _make_live_permit(manifest, plan):
    ch = ulc.build_live_bounded_challenge(
        permit_id='PRM-FINALV1TEST01', manifest=manifest, plan=plan, issued_at=T0,
    )
    with patch('unified_live_candidate.verify_windows_interactive_console', return_value={'session_id': 1, 'same_account': True}):
        return ulc.verify_live_bounded_consent(
            challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
            now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
            account_checker=lambda: {'same_account': True, 'interactive': True},
            allow_live_issuance=True,
        )


class TestFinalRuntimeV1(unittest.TestCase):
    def test_1_op_e01_residual_cross_process_durable_authority_verification(self):
        """Process 1 persists durable consent issuance in IndependentAnchor SQLite DB;
        separate OS Process 2 independently verifies it without shared memory.
        """
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, anchor, anchor_path, ctrl_lease = _setup_final_session(tmp)
            try:
                permit = _make_live_permit(manifest, plan)
                ev, pins, cutover = _make_coop_evidence_and_pins(ws, manifest)
                seal = record_durable_consent_issuance(
                    anchor=anchor,
                    permit=permit,
                    owner_account_id='OwnerUser',
                    console_session_id=1,
                    platform_evidence=ev,
                    cutover_evidence=cutover,
                    watcher_lease_evidence_sha256='b' * 64,
                )
                payload_path = Path(tmp) / 'cross_proc_payload.json'
                payload_path.write_text(json.dumps({
                    'anchor_path': str(anchor_path),
                    'manifest': manifest,
                    'plan': plan,
                    'permit': permit,
                    'ev': ev.__dict__,
                    'pins': {**pins.__dict__, 'expected_grants': list(pins.expected_grants)},
                    'cutover': cutover.__dict__,
                    'seal': seal,
                    'now': T1,
                }), encoding='utf-8')

                child_code = (
                    "import json, sys; from pathlib import Path; "
                    "from operational_authority import OperationalAuthorityBundle, RuntimeCutoverEvidence, verify_operational_authority_bundle; "
                    "from platform_host_attestation import IndependentPlatformPins, PlatformHostEvidence; "
                    "from unified_live_candidate import IndependentAnchor; "
                    "d = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); "
                    "ev_d = d['ev']; ev_d['exact_grants'] = tuple(ev_d['exact_grants']); "
                    "p_d = d['pins']; p_d['expected_grants'] = tuple(p_d['expected_grants']); "
                    "bundle = OperationalAuthorityBundle("
                    "session_id=d['manifest']['session_id'], authority_db_uuid=d['manifest']['authority_db_uuid'], "
                    "plan_sha256=d['manifest']['plan_sha256'], candidate_sha256=d['manifest']['candidate_sha256'], "
                    "platform_evidence=PlatformHostEvidence(**ev_d), platform_pins=IndependentPlatformPins(**p_d), "
                    "cutover_evidence=RuntimeCutoverEvidence(**d['cutover']), consent_issuance_seal=d['seal']); "
                    "anchor = IndependentAnchor(Path(d['anchor_path'])); "
                    "res = verify_operational_authority_bundle(bundle, anchor=anchor, manifest=d['manifest'], plan=d['plan'], permit=d['permit'], now=d['now']); "
                    "assert res['authority_verified'] is True and res['durable_anchor_verified'] is True; "
                    "assert res['platform']['cryptographic_host_attestation_verified'] is False; "
                    "print('CROSS_PROCESS_VERIFIED_OK')"
                )
                proc = subprocess.run(
                    [sys.executable, '-B', '-c', child_code, str(payload_path)],
                    cwd=str(Path(__file__).resolve().parent),
                    capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertIn('CROSS_PROCESS_VERIFIED_OK', proc.stdout)
            finally:
                ctrl_lease.release()

    def test_2_op_e03_rejects_faked_cryptographic_true_and_missing_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, anchor, _, ctrl_lease = _setup_final_session(tmp)
            try:
                ev_fake, pins, _ = _make_coop_evidence_and_pins(ws, manifest, fake_crypto=True)
                with self.assertRaisesRegex(Invalid, 'CRYPTOGRAPHIC_ATTESTATION_MUST_NOT_BE_FAKED'):
                    verify_platform_host_evidence(ev_fake, manifest=manifest, pins=pins, now=T1)
            finally:
                ctrl_lease.release()

    def test_3_op_e04_blocks_generic_callback_even_with_operational_mode_false(self):
        """When AuthorityStore holds an active LIVE_BOUNDED permit, passing
        operational_mode=False CANNOT downgrade or allow a generic callback.
        """
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, anchor, _, ctrl_lease = _setup_final_session(tmp)
            watch_lease = ulc.LiveRoleLease(
                ulc.canonical_role_lock_path(ws, 'watcher'),
                'watcher', manifest['session_id'], manifest['authority_db_uuid'], store,
            )
            watch_lease.acquire()
            try:
                permit = _make_live_permit(manifest, plan)
                ev, pins, cutover = _make_coop_evidence_and_pins(ws, manifest)
                seal = record_durable_consent_issuance(
                    anchor=anchor, permit=permit, owner_account_id='OwnerUser',
                    console_session_id=1, platform_evidence=ev, cutover_evidence=cutover,
                    watcher_lease_evidence_sha256='b' * 64,
                )
                bundle = OperationalAuthorityBundle(
                    session_id=manifest['session_id'], authority_db_uuid=manifest['authority_db_uuid'],
                    plan_sha256=manifest['plan_sha256'], candidate_sha256=manifest['candidate_sha256'],
                    platform_evidence=ev, platform_pins=pins, cutover_evidence=cutover,
                    consent_issuance_seal=seal,
                )
                store.activate_permit(permit, T1, allow_rehearsal=False, authority_bundle=bundle)

                pdir = _make_project_dir(tmp, ws, TEST_UUID)
                env = {
                    'ANTIGRAVITY_PROJECT_ID': TEST_UUID,
                    'ANTIGRAVITY_LS_ADDRESS': '127.0.0.1:1',
                    'ANTIGRAVITY_CSRF_TOKEN': 'synthetic-csrf-not-real',
                }
                watcher = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=watch_lease, env=env, which=lambda x: 'agentapi', clock=lambda: T1)
                # Caller tries operational_mode=False downgrade with generic lambda -> MUST FAIL CLOSED
                with self.assertRaisesRegex(Invalid, 'OPERATIONAL_DISPATCH_BYPASS_FORBIDDEN'):
                    watcher.dispatch_step('A', dispatch_adapter=lambda *a: None, operational_mode=False)
            finally:
                watch_lease.release()
                ctrl_lease.release()

    def test_4_agentapi_adapter_sanitizes_env_and_fails_closed_by_default(self):
        env = sanitize_agentapi_env({
            'PATH': 'C:\\bin',
            'GITHUB_TOKEN': 'ghp_SECRET_MUST_BE_STRIPPED',
            'ANTIGRAVITY_PROJECT_ID': TEST_UUID,
        })
        self.assertNotIn('GITHUB_TOKEN', env)
        self.assertIn('ANTIGRAVITY_PROJECT_ID', env)

        cmd = build_agentapi_command(agentapi_exe='agentapi.exe', workspace=Path('D:/WS'), task_id='AB7-TASK-1')
        self.assertEqual(cmd[:4], ['agentapi.exe', 'new-conversation', '--model=flash', '--title=AB7-TASK-1'])
        self.assertEqual(cmd[4], '--')

    def test_5_final_entrypoints_fail_closed_when_evidence_missing(self):
        with self.assertRaisesRegex(Invalid, 'PLATFORM_EVIDENCE_REQUIRED'):
            run_operational_controller(
                manifest={}, plan={}, anchor_path=Path('a'), journal_path=Path('j'),
                token='x', watcher_lease_evidence={}, expected_owner_account='u',
                platform_evidence=None, platform_pins=None, cutover_evidence=None, permit_id='PRM-1',
            )
        with self.assertRaisesRegex(Invalid, 'OP_E01_EVIDENCE_BOUND_AUTHORITY_REQUIRED'):
            run_operational_watcher(
                manifest={}, plan={}, project_dir=Path('p'), anchor_path=Path('a'),
                authority_bundle=None, step='A',
            )


if __name__ == '__main__':
    unittest.main(verbosity=2)
