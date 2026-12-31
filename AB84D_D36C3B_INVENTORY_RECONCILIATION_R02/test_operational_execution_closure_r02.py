"""Targeted Operational Execution Closure R02 Tests (OC-R01-E01..E04).
Exercises REAL AgentAPIDispatchAdapter (intercepting ONLY subprocess.run),
REAL operational_lifecycle_hooks.post/stop, REAL refresh_cooperative_os_evidence,
and REAL issue_independent_live_permit fail-closed guards.
Zero real network requests and zero real AgentAPI calls.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_DIR))

from metered_legacy_slot import dumps, slot
import AB74_LIFECYCLE_PROBE_V3_2 as life
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    _OWNER_CONSOLE_CAPABILITY,
    record_owner_console_consent_issuance,
)
from operational_dispatch import (
    AgentAPIDispatchAdapter,
    LITERAL_ONE_DISPATCH_MARKER,
    build_operational_prompt,
)
import operational_lifecycle_hooks as op_hooks
from owner_permit_issuer import issue_independent_live_permit
from owner_review import make_plan
from plan_protocol import Invalid
from platform_host_attestation import (
    COOPERATIVE_OS_PILOT_POLICY,
    PlatformHostEvidence,
    refresh_cooperative_os_evidence,
)
from test_ready_lifecycle_hardening_r01 import T0, T1, _setup_ready_fixture
import unified_live_candidate as ulc


class TestOperationalExecutionClosureR02(unittest.TestCase):
    def _make_ev(self, tdir, ws, sdir, manifest, pins, w_lease_id):
        return PlatformHostEvidence(
            launcher_executable_path=str(tdir / 'language_server.exe'),
            launcher_executable_sha256=pins.expected_host_sha256,
            watcher_pid=os.getpid(),
            watcher_creation_time_100ns=123456,
            watcher_executable_path=sys.executable,
            parent_pid=os.getppid(),
            parent_name=pins.expected_host_name,
            parsed_entrypoint_path=pins.expected_entrypoint_path,
            parsed_entrypoint_sha256=pins.expected_entrypoint_sha256,
            parsed_session_dir=str(sdir),
            sidecar_id=pins.expected_sidecar_id,
            project_uuid=pins.expected_project_uuid,
            workspace_path=str(ws),
            exact_grants=pins.expected_grants,
            candidate_sha256=manifest['candidate_sha256'],
            session_id=manifest['session_id'],
            watcher_lease_id=w_lease_id,
            observed_at=T1,
            physical_watch_lock_state='BUSY',
            cryptographic_host_attestation_verified=False,
            attestation_policy=COOPERATIVE_OS_PILOT_POLICY,
        )

    def test_OC_R01_E01_E02_real_agentapi_adapter_fixture_prompt_literal_marker_and_real_hooks(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tdir, ws, sdir, plan, manifest, store, anchor_path, pdir, pins, env, _ = _setup_ready_fixture(tmp)
            # Prepare active LIVE_BOUNDED permit & DISPATCH_RESERVED step A
            c_lease = ulc.LiveRoleLease(
                ulc.canonical_role_lock_path(store.workspace, 'controller'),
                'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
            )
            w_lease = ulc.LiveRoleLease(
                ulc.canonical_role_lock_path(store.workspace, 'watcher'),
                'watcher', manifest['session_id'], manifest['authority_db_uuid'], store,
            )
            c_lease.acquire()
            w_lease.acquire()
            try:
                ev = self._make_ev(tdir, ws, sdir, manifest, pins, w_lease.lease_id)
                cutover = RuntimeCutoverEvidence(
                    session_id=manifest['session_id'],
                    candidate_sha256=manifest['candidate_sha256'],
                    legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
                    cutover_lock_gate_sha256='63570d3950dbd2a98033be48fef983f6e66b6e0776e631ac37afe197880e576d',
                    verified_at=T1,
                )
                from types import SimpleNamespace
                from owner_permit_issuer import build_live_bounded_challenge, verify_live_bounded_consent
                ch = build_live_bounded_challenge(
                    permit_id='PRM-R02TEST000001', manifest=manifest, plan=plan,
                    issued_at=T1, challenge_ttl_seconds=120,
                )
                with mock.patch('unified_live_candidate.verify_windows_interactive_console', return_value={'same_account': True, 'interactive': True, 'owner_account_id': 'OwnerUser'}):
                    permit = verify_live_bounded_consent(
                        challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                        now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                        account_checker=lambda: {'same_account': True, 'interactive': True, 'owner_account_id': 'OwnerUser'},
                        allow_live_issuance=True,
                    )
                seal = record_owner_console_consent_issuance(
                    _capability=_OWNER_CONSOLE_CAPABILITY,
                    anchor=store.anchor,
                    permit=permit,
                    owner_account_id='OwnerUser',
                    console_session_id=1,
                    platform_evidence=ev,
                    cutover_evidence=cutover,
                    watcher_lease_evidence_sha256='d' * 64,
                )
                bundle = OperationalAuthorityBundle(
                    session_id=manifest['session_id'],
                    authority_db_uuid=manifest['authority_db_uuid'],
                    plan_sha256=manifest['plan_sha256'],
                    candidate_sha256=manifest['candidate_sha256'],
                    platform_evidence=ev,
                    platform_pins=pins,
                    cutover_evidence=cutover,
                    consent_issuance_seal=seal,
                )
                store.activate_permit(permit, T1, allow_rehearsal=False, authority_bundle=bundle)

                step_a = plan['steps'][0]
                claim = {'issue': 101, 'task_id': step_a['task_id'], 'nonce': step_a['nonce']}
                task_obj = {
                    'protocol_version': '1.0',
                    'project_id': 'AI_AGENT_BRIDGE',
                    'checkpoint': 'D3.6c3b',
                    'task_id': step_a['task_id'],
                    'task_type': 'echo_ping',
                    'sender': 'supervisor',
                    'receiver': 'worker',
                    'status': 'queued',
                    'instructions': 'Echo ping R02',
                    'allowed_scope': ['echo_ping'],
                    'expected_output': 'echo_ping_ok',
                    'approval_required': False,
                    'max_attempts': 1,
                    'model_preference': 'flash',
                    'nonce': step_a['nonce'],
                    'expires_at': '2099-12-31T23:59:59Z',
                }
                task_doc = {'issue': 101, 'task': task_obj}
                slot.new_file(slot.path(ws, slot.CLAIM), dumps(claim))
                slot.new_file(slot.path(ws, slot.IN), dumps(task_doc))

                # Transition step A to DISPATCH_RESERVED via AuthorityStore.tx
                with store.tx() as conn:
                    rec = json.loads(conn.execute('SELECT record FROM meta WHERE id=1').fetchone()[0])
                    rec['steps'][0]['phase'] = 'DISPATCH_RESERVED'
                    rec['steps'][0]['issue'] = 101
                    rec['active_reservation'] = {
                        'kind': 'DISPATCH',
                        'step': 'A',
                        'issue': 101,
                        'task_id': step_a['task_id'],
                        'nonce': step_a['nonce'],
                    }
                    conn.execute('UPDATE meta SET record=? WHERE id=1', (json.dumps(rec).encode('utf-8'),))

                captured = {}

                def _fake_subprocess_run(cmd, **kwargs):
                    captured['cmd'] = cmd
                    # 1. Verify exact fixture path in prompt (NOT legacy slot.ROOT)
                    ws_norm = str(ws).replace('\\', '/')
                    self.assertIn(ws_norm, cmd[-1])
                    # 2. Verify literal one-dispatch marker on disk & legacy identity() compatibility
                    self.assertEqual(slot.path(ws, slot.DISPATCH).read_text(encoding='utf-8'), LITERAL_ONE_DISPATCH_MARKER)
                    self.assertEqual(life.old.identity(ws), claim)
                    # 3. Write valid echo_ping result and run REAL operational_lifecycle_hooks.post & stop
                    result_obj = {
                        'protocol_version': '1.0',
                        'project_id': 'AI_AGENT_BRIDGE',
                        'task_id': step_a['task_id'],
                        'sender': 'worker',
                        'receiver': 'supervisor',
                        'status': 'completed',
                        'result': {'echo_nonce': step_a['nonce']},
                        'evidence': [],
                        'blocker': None,
                        'model_actual': None,
                        'nonce': step_a['nonce'],
                        'completed_at': T1,
                    }
                    result_text = dumps(result_obj)
                    slot.new_file(slot.path(ws, slot.OUT), result_text)
                    cid = '11111111-2222-3333-4444-555555555555'
                    post_res = op_hooks.post({
                        'workspacePaths': [str(ws)],
                        'lastUserInput': cmd[-1],
                        'conversationId': cid,
                        'toolCall': {
                            'name': 'write_file',
                            'args': {
                                'Path': str(Path(ws) / slot.OUT),
                                'Overwrite': False,
                                'Content': result_text,
                            },
                        },
                    }, ws)
                    self.assertEqual(post_res, 'POST_ACCEPTED')
                    stop_res = op_hooks.stop({
                        'workspacePaths': [str(ws)],
                        'lastUserInput': cmd[-1],
                        'conversationId': cid,
                        'fullyIdle': True,
                        'terminationReason': life.DONE,
                        'continuationActive': False,
                    }, ws)
                    self.assertEqual(stop_res, 'STOP_ACCEPTED')
                    return subprocess.CompletedProcess(cmd, 0)

                adapter = AgentAPIDispatchAdapter(
                    store=store, manifest=manifest, plan=plan,
                    authority_bundle=bundle, allow_live_dispatch=True,
                    which=lambda _x: 'agentapi.exe',
                )
                with mock.patch.dict(os.environ, env, clear=False), \
                     mock.patch('operational_dispatch.subprocess.run', side_effect=_fake_subprocess_run):
                    adapter(ws, 'A', claim, task_doc['task'], T1)

                self.assertEqual(adapter.dispatch_attempts, 1)
                self.assertTrue(slot.path(ws, life.ID).is_file())
                self.assertTrue(slot.path(ws, life.STOP).is_file())
            finally:
                w_lease.release()
                c_lease.release()

    def test_OC_R01_E03_freshness_refresh_rejects_identity_or_lock_mutation(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tdir, ws, sdir, plan, manifest, store, anchor_path, pdir, pins, env, _ = _setup_ready_fixture(tmp)
            c_lease = ulc.LiveRoleLease(
                ulc.canonical_role_lock_path(store.workspace, 'controller'),
                'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
            )
            w_lease = ulc.LiveRoleLease(
                ulc.canonical_role_lock_path(store.workspace, 'watcher'),
                'watcher', manifest['session_id'], manifest['authority_db_uuid'], store,
            )
            c_lease.acquire()
            w_lease.acquire()
            try:
                ev = self._make_ev(tdir, ws, sdir, manifest, pins, w_lease.lease_id)
                watch_lock = ulc.canonical_role_lock_path(store.workspace, 'watcher')
                # Valid live refresh succeeds with updated observed_at
                T_LATER = '2026-12-19T12:00:30Z'
                refreshed = refresh_cooperative_os_evidence(
                    ev, store=store, manifest=manifest, now=T_LATER,
                    process_inspector=lambda pid: {
                        'inspection_verified': True, 'alive': True, 'pid': pid,
                        'creation_time_100ns': 123456, 'executable_path': sys.executable,
                    },
                    lock_prober=lambda _p: 'BUSY',
                    watch_lock_path=watch_lock,
                )
                self.assertEqual(refreshed.observed_at, T_LATER)
                # Lock FREE mutation must be rejected
                with self.assertRaises(Invalid):
                    refresh_cooperative_os_evidence(
                        ev, store=store, manifest=manifest, now=T_LATER,
                        process_inspector=lambda pid: {
                            'inspection_verified': True, 'alive': True, 'pid': pid,
                            'creation_time_100ns': 123456, 'executable_path': sys.executable,
                        },
                        lock_prober=lambda _p: 'FREE',
                        watch_lock_path=watch_lock,
                    )
            finally:
                w_lease.release()
                c_lease.release()

    def test_OC_R01_E04_consent_sequencing_bypasses_fail_closed(self):
        with self.assertRaises(Invalid) as c1:
            issue_independent_live_permit(
                store=None, manifest={}, plan={}, controller_lease=None,
                watcher_lease_evidence={}, expected_owner_account='OwnerUser',
                platform_evidence=None, platform_pins=None, cutover_evidence=None,
                permit_id='PRM-1', auto_approve=True,
            )
        self.assertEqual(str(c1.exception), 'AUTO_APPROVE_FORBIDDEN_FOR_LIVE')

        with self.assertRaises(Invalid) as c2:
            issue_independent_live_permit(
                store=None, manifest={}, plan={}, controller_lease=None,
                watcher_lease_evidence={}, expected_owner_account='OwnerUser',
                platform_evidence=None, platform_pins=None, cutover_evidence=None,
                permit_id='PRM-1', source_kind='SYNTHETIC_API',
            )
        self.assertEqual(str(c2.exception), 'LIVE_CONSENT_SOURCE_FORBIDDEN')

    def test_allowlist_outbound_plan_uses_echo_ping_and_no_secrets(self):
        plan = make_plan(T0, 'a' * 64)
        raw = json.dumps(plan)
        self.assertEqual(plan['repository'], 'ngoduyhung2003/ai-agent-bridge-queue')
        self.assertEqual(len(plan['steps']), 2)
        for forbidden in ('ghp_', 'github_pat_', 'CSRF', 'LS_ADDRESS'):
            self.assertNotIn(forbidden, raw)


if __name__ == '__main__':
    unittest.main(verbosity=2)
