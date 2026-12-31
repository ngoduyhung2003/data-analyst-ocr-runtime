"""Targeted Operational Final Wiring R03 Tests (Fix 1 & Fix 2).
- Fix 1: Isolated positive-path regression exercising post-consent refresh_cooperative_os_evidence
  and permit activation sequencing with controlled test boundaries (no genuine LIVE Permit).
- Fix 2: Subprocess CLI tests for operational_lifecycle_hooks.py (`{}` / `{"decision":"stop"}`
  and malformed payload rejection).
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PKG_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_DIR))

from metered_legacy_slot import dumps, slot
import AB74_LIFECYCLE_PROBE_V3_2 as life
from operational_authority import RuntimeCutoverEvidence
from operational_dispatch import LITERAL_ONE_DISPATCH_MARKER, build_operational_prompt
import owner_permit_issuer as opi
from platform_host_attestation import COOPERATIVE_OS_PILOT_POLICY, PlatformHostEvidence
from test_ready_lifecycle_hardening_r01 import T1, _setup_ready_fixture
import unified_live_candidate as ulc


class TestOperationalFinalWiringR03(unittest.TestCase):
    def test_FIX1_post_consent_refresh_with_real_args_and_permit_activation(self):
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
                w_pid = os.getpid() + 1
                store.record_lease('watcher', w_lease.lease_id, manifest['watcher_role_id'], w_pid, active=True)
                w_ev = {
                    'session_id': manifest['session_id'],
                    'authority_db_uuid': manifest['authority_db_uuid'],
                    'role': 'watcher',
                    'role_id': manifest['watcher_role_id'],
                    'pid': w_pid,
                    'lease_id': w_lease.lease_id,
                    'creation_time_100ns': 123456,
                    'executable_path': sys.executable,
                    'observed_at': T1,
                }
                ev = PlatformHostEvidence(
                    launcher_executable_path=str(tdir / 'language_server.exe'),
                    launcher_executable_sha256=pins.expected_host_sha256,
                    watcher_pid=w_pid,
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
                    watcher_lease_id=w_lease.lease_id,
                    observed_at=T1,
                    physical_watch_lock_state='BUSY',
                    cryptographic_host_attestation_verified=False,
                    attestation_policy=COOPERATIVE_OS_PILOT_POLICY,
                )
                cutover = RuntimeCutoverEvidence(
                    session_id=manifest['session_id'],
                    candidate_sha256=manifest['candidate_sha256'],
                    legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
                    cutover_lock_gate_sha256='0' * 64,
                    verified_at=T1,
                )
                ch = opi.build_live_bounded_challenge(
                    permit_id='PRM-R03TEST000001', manifest=manifest, plan=plan,
                    issued_at=T1, challenge_ttl_seconds=120,
                )
                fg_ok = {'session_id': 1, 'owner_account_id': 'OwnerUser', 'same_account': True, 'interactive': True}
                proc_ok = {'inspection_verified': True, 'alive': True, 'pid': w_pid, 'creation_time_100ns': 123456, 'executable_path': sys.executable}
                captured_prompt = []
                def _cap_write(s):
                    captured_prompt.append(s)
                    return len(s)
                def _read_phrase():
                    txt = ''.join(captured_prompt)
                    lines = [ln for ln in txt.splitlines() if ln.startswith('APPROVE ')]
                    return (lines[-1] if lines else '') + '\n'
                tty = SimpleNamespace(isatty=lambda: True, write=_cap_write, flush=lambda: None)

                with mock.patch.object(opi, 'verify_windows_foreground_owner_console', return_value=fg_ok), \
                     mock.patch.object(opi, '_inspect_windows_process', return_value=proc_ok), \
                     mock.patch.object(opi, '_probe_physical_lock_busy', return_value='BUSY'), \
                     mock.patch('unified_live_candidate.verify_windows_interactive_console', return_value=fg_ok), \
                     mock.patch('sys.stdin', SimpleNamespace(isatty=lambda: True, readline=_read_phrase)), \
                     mock.patch('sys.stdout', tty):
                    permit, bundle = opi.issue_independent_live_permit(
                        store=store, manifest=manifest, plan=plan,
                        controller_lease=c_lease, watcher_lease_evidence=w_ev,
                        expected_owner_account='OwnerUser', platform_evidence=ev,
                        platform_pins=pins, cutover_evidence=cutover,
                        permit_id='PRM-R03TEST000001', now_fn=lambda: T1,
                    )
                self.assertEqual(permit['permit_id'], 'PRM-R03TEST000001')
                self.assertEqual(store.snapshot()['status'], 'ACTIVE')
                self.assertEqual(bundle.platform_evidence.observed_at, T1)
            finally:
                w_lease.release()
                c_lease.release()

    def test_FIX2_hook_cli_subprocess_stdout_and_malformed_rejection(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, ws, _, plan, _, _, _, _, _, _, _ = _setup_ready_fixture(tmp)
            step_a = plan['steps'][0]
            claim = {'issue': 101, 'task_id': step_a['task_id'], 'nonce': step_a['nonce']}
            task_obj = {
                'protocol_version': '1.0', 'project_id': 'AI_AGENT_BRIDGE', 'checkpoint': 'D3.6c3b',
                'task_id': step_a['task_id'], 'task_type': 'echo_ping', 'sender': 'supervisor',
                'receiver': 'worker', 'status': 'queued', 'instructions': 'Echo ping R03',
                'allowed_scope': ['echo_ping'], 'expected_output': 'echo_ping_ok',
                'approval_required': False, 'max_attempts': 1, 'model_preference': 'flash',
                'nonce': step_a['nonce'], 'expires_at': '2099-12-31T23:59:59Z',
            }
            slot.new_file(slot.path(ws, slot.CLAIM), dumps(claim))
            slot.new_file(slot.path(ws, slot.IN), dumps({'issue': 101, 'task': task_obj}))
            slot.new_file(slot.path(ws, slot.DISPATCH), LITERAL_ONE_DISPATCH_MARKER)
            marker = 'b' * 64
            life.v2.put(ws, life.MARK, {**claim, 'marker': marker})
            result_text = dumps({
                'protocol_version': '1.0', 'project_id': 'AI_AGENT_BRIDGE', 'task_id': step_a['task_id'],
                'sender': 'worker', 'receiver': 'supervisor', 'status': 'completed',
                'result': {'echo_nonce': step_a['nonce']}, 'evidence': [], 'blocker': None,
                'model_actual': None, 'nonce': step_a['nonce'], 'completed_at': T1,
            })
            slot.new_file(slot.path(ws, slot.OUT), result_text)

            hook_py = str(PKG_DIR / 'operational_lifecycle_hooks.py')
            prompt = build_operational_prompt(workspace=ws, marker=marker)
            cid = '11111111-2222-3333-4444-555555555555'

            # 1. Post-tool CLI -> exact stdout '{}'
            post_in = json.dumps({
                'workspacePaths': [str(ws)], 'lastUserInput': prompt, 'conversationId': cid,
                'toolCall': {'name': 'write_file', 'args': {'Path': str(ws / slot.OUT), 'Overwrite': False, 'Content': result_text}},
            })
            p_post = subprocess.run(
                [sys.executable, '-B', hook_py, 'post', str(ws)],
                input=post_in, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(p_post.returncode, 0, p_post.stderr)
            self.assertEqual(p_post.stdout.strip(), '{}')

            # 2. Stop CLI -> exact stdout '{"decision":"stop"}'
            stop_in = json.dumps({
                'workspacePaths': [str(ws)], 'lastUserInput': prompt, 'conversationId': cid,
                'fullyIdle': True, 'terminationReason': life.DONE, 'continuationActive': False,
            })
            p_stop = subprocess.run(
                [sys.executable, '-B', hook_py, 'stop', str(ws)],
                input=stop_in, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(p_stop.returncode, 0, p_stop.stderr)
            self.assertEqual(p_stop.stdout.strip(), '{"decision":"stop"}')

            # 3. Malformed payload -> fail-closed non-zero exit
            p_bad = subprocess.run(
                [sys.executable, '-B', hook_py, 'post', str(ws)],
                input='{bad-json', capture_output=True, text=True, timeout=10,
            )
            self.assertNotEqual(p_bad.returncode, 0)
            self.assertEqual(p_bad.stdout.strip(), '')


if __name__ == '__main__':
    unittest.main(verbosity=2)
