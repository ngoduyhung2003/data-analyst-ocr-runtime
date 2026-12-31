"""Offline timing regression only. Mock Windows quiescence and Sidecar metadata;
real Linux process, receipt, DB, locks, and package integrity. No network or live runtime.
"""
import hashlib
import json
import math
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import disposable_platform_handshake as dph
import external_watcher_adapter as ewa
import ready_only_coordinator as roc
from plan_protocol import Invalid, canonical
from test_disposable_platform_v1 import (
    DISPOSABLE_ID, TEST_PROJ_UUID, _write_mock_project_meta, _make_disposable_env,
)
from test_external_watcher_adapter import _close_proc
from unified_live_candidate import AuthorityStore

PKG = Path(__file__).resolve().parent

class TestTimingResolution(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.t = Path(self.tmp.name).resolve()
        self.fx = dph.prepare_disposable_fixture_root(self.t / 'fixture')
        self.root = self.t / 'sessions'; self.root.mkdir()
        self.s = self.root / 'offline_timing_test'
        self.sha = hashlib.sha256((PKG / 'SHA256SUMS.txt').read_bytes()).hexdigest()
        self.entry = PKG / 'disposable_watcher_entrypoint.py'
        dph.prepare_disposable_ready_session(session_dir=self.s,
            fixture_root=self.fx['fixture_root'], candidate_sha256=self.sha,
            expected_sidecar_id=DISPOSABLE_ID, expected_project_uuid=TEST_PROJ_UUID,
            approved_session_root=self.root, max_hold_seconds=15.0)
        self.kw = dict(fixture_root=self.fx['fixture_root'], session_dir=self.s,
            expected_package_manifest_sha256=self.sha,
            expected_fixture_hashes=self.fx['fixture_hashes'],
            expected_fixture_halt_sha256=self.fx['fixture_halt_sha256'],
            expected_fixture_permit_sha256=self.fx['fixture_permit_sha256'],
            expected_sidecar_id=DISPOSABLE_ID, expected_watcher_executable=sys.executable,
            expected_entrypoint_sha256=hashlib.sha256(self.entry.read_bytes()).hexdigest(),
            expected_project_uuid=TEST_PROJ_UUID, approved_session_root=self.root,
            hold_seconds=15.0, session_timeout_seconds=60.0)

    def reject(self, code, **changes):
        with self.assertRaisesRegex(Invalid, code):
            dph.run_disposable_platform_handshake(**dict(self.kw, **changes))
        self.assertFalse((self.s / 'session.admitted').exists())
        self.assertFalse((self.s / 'watcher.stop').exists())

    def test_01_standard_cap_unchanged(self):
        self.assertEqual(roc.MAX_SESSION_TIMEOUT_SECONDS, 30.0)
        self.assertEqual(ewa.MAX_SESSION_TIMEOUT_SECONDS, 30.0)
        self.assertEqual(ewa.MAX_READY_HOLD_SECONDS, 15.0)
        c = object.__new__(ewa.ExternalWatcherCoordinator)
        for n in (30.001, 60.0):
            with self.assertRaisesRegex(Invalid, 'SESSION_TIMEOUT_OUT_OF_RANGE'):
                c.run_handshake(session_dir=self.s, hold_seconds=15, session_timeout_seconds=n)
        self.assertFalse((self.s / 'session.admitted').exists())

    def test_02_reject_out_of_range(self):
        for n in (60.001, math.inf, math.nan, 15.0, -1):
            self.reject('SESSION_TIMEOUT_OUT_OF_RANGE', session_timeout_seconds=n)
        self.reject('HOLD_SECONDS_OUT_OF_RANGE', hold_seconds=15.001)

    def test_03_require_explicit_scope(self):
        self.reject('EXTENDED_TIMING_EXPLICIT_SCOPE_REQUIRED', approved_session_root=None)
        self.reject('EXTENDED_TIMING_EXPLICIT_SCOPE_REQUIRED', expected_project_uuid=None)
        other = self.t / 'other'; other.mkdir()
        self.reject('SESSION_DIR_OUTSIDE_APPROVED_ROOT', approved_session_root=other)

    def test_04_contract_uuid_required(self):
        p = self.s / 'external_session_contract.json'
        obj = json.loads(p.read_bytes()); obj.pop('expected_project_uuid')
        p.write_bytes(canonical(obj))
        self.reject('EXTENDED_TIMING_CONTRACT_UUID_REQUIRED')

    def test_05_synthetic_marker_required(self):
        p = self.fx['workspace'] / 'state/AB84_loop_service/halt.json'
        obj = json.loads(p.read_bytes()); obj.pop('fixture_marker')
        p.write_bytes(canonical(obj))
        self.reject('EXTENDED_TIMING_SYNTHETIC_FIXTURE_REQUIRED')

    def test_06_manifest_pin_required(self):
        self.reject('PACKAGE_MANIFEST_HASH_MISMATCH', expected_package_manifest_sha256='0'*64)

    def run_delayed(self, timeout):
        # Delay chosen to reproduce deadline exhaustion, not claim exact Windows latency.
        # 24s external launch delay + real subprocess handshake + 7s simulated post-gate.
        proj = self.t / 'projects'
        _write_mock_project_meta(proj, self.fx['workspace'])
        env, canary = _make_disposable_env(self.t)
        children = []; errors = []; done = threading.Event(); budgets = []
        def launch():
            try:
                while not done.wait(.025):
                    p = self.s / 'handoff.armed.json'
                    if p.is_file() and p.stat().st_size:
                        if done.wait(24.0): return
                        children.append(subprocess.Popen([
                            sys.executable, '-B', str(self.entry), '--session-dir', str(self.s),
                            '--project-dir', str(proj), '--expected-sidecar-id', DISPOSABLE_ID,
                            '--expected-project-uuid', TEST_PROJ_UUID, '--hold-seconds', '15',
                        ], cwd=str(PKG), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
                        return
            except Exception as exc: errors.append(repr(exc))
        def simulated_windows(*, timeout=15.0):
            budgets.append(timeout)
            if (self.s / 'handoff.revoked.json').is_file():
                if timeout < 7.0:
                    time.sleep(timeout)
                    raise Invalid('SESSION_TIMEOUT_EXCEEDED')
                time.sleep(7.0)
            return {'scheduler_disabled': True, 'legacy_pids': 0, 'old_watcher_pid_absent': True}
        worker = threading.Thread(target=launch); worker.start(); start=time.monotonic()
        try:
            with patch.object(dph, 'default_windows_quiescence_check', simulated_windows):
                if timeout == 30.0:
                    with self.assertRaisesRegex(Invalid, 'SESSION_TIMEOUT_EXCEEDED'):
                        dph.run_disposable_platform_handshake(**dict(self.kw, session_timeout_seconds=timeout))
                else:
                    res = dph.run_disposable_platform_handshake(**dict(self.kw, session_timeout_seconds=timeout))
                    self.assertEqual(res['status'], 'EXTERNAL_READY_HANDSHAKE_COMPLETE_CLOSED')
                    self.assertEqual(res['authority_terminal_status'], 'ABANDONED')
                    self.assertTrue(res['terminal_readback_verified'])
                    self.assertEqual(res['platform_handshake_status'], 'PENDING_PLATFORM_HANDSHAKE')
                    self.assertEqual(res['live_authorization'], 'DISABLED')
        finally:
            done.set(); worker.join(timeout=2)
            for p in children: _close_proc(p)
        self.assertFalse(errors)
        self.assertEqual(len(children), 1)
        self.assertFalse(canary.exists())
        self.assertEqual(len(budgets), 4)
        for name in ('watcher.ready.json','watcher.stop','watcher.exit.json','handoff.revoked.json'):
            self.assertTrue((self.s / name).is_file(), name)
        r = json.loads((self.s / 'watcher.ready.json').read_bytes())
        e = json.loads((self.s / 'watcher.exit.json').read_bytes())
        self.assertLessEqual(r['effective_hold_seconds'], 15.0)
        self.assertEqual(e['exit_reason'], 'STOP_FILE_CONSUMED')
        self.assertEqual(e['stop_file_sha256'], hashlib.sha256((self.s/'watcher.stop').read_bytes()).hexdigest())
        self.assertEqual(e['github_requests'], 0); self.assertEqual(e['ai_dispatch'], 0)
        self.assertEqual(e['live_authorization'], 'DISABLED')
        self.assertEqual(json.loads((self.s/'handoff.revoked.json').read_bytes())['revoked_reason'], 'HANDSHAKE_COMPLETE')
        state = AuthorityStore(json.loads((self.s/'manifest.json').read_bytes()), json.loads((self.s/'plan.json').read_bytes())).snapshot()
        self.assertEqual(state['status'], 'ABANDONED' if timeout==60 else 'HALT_RECONCILE_REQUIRED')
        if timeout==30: self.assertEqual(state['halt_reason'], 'SESSION_TIMEOUT_EXCEEDED')
        self.assertTrue(all(not x or x.get('active') is False for x in state['leases'].values()))
        self.assertIsNone(state['permit']); self.assertIsNone(state['active_reservation'])
        self.assertEqual({x['step']:x['phase'] for x in state['steps']}, {'A':'NEW','B':'NEW'})
        for path in (self.fx['workspace']/'state/AB7_slot_recycle.lock', self.fx['workspace']/'state/AB74_runtime_service/watch.lock', self.s/'admission_fence.lock'):
            self.assertEqual(roc._probe_lock_state(path), 'FREE')
        elapsed = time.monotonic()-start
        print(f'\nDELAYED_TEST limit={timeout} elapsed={elapsed:.3f} post_gate_budget={budgets[-1]:.3f} terminal={state["status"]}', flush=True)

    def test_07_delayed_30_fails_closed(self): self.run_delayed(30.0)
    def test_08_delayed_60_closes(self): self.run_delayed(60.0)

if __name__ == '__main__': unittest.main()
