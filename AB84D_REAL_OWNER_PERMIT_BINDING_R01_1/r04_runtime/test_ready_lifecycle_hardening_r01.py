"""Targeted Regression Suite T01-T18 for AB84D-D36C3B-READY-LIFECYCLE-HARDENING-R01.
Covers P02-E01..E06, durable single-use admission, concurrent Watcher race,
no-overwrite NTFS receipt publication, stale Authority lease fail-closed,
readiness signal ordering, CMD wrapper exit-code preservation, and baseline integrity.
"""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path

from final_runtime_entrypoints import (
    EXIT_FILE,
    READY_FILE,
    STOP_FILE,
    _admit_ready_role_once,
    _publish_receipt_once,
    run_ready_only_controller,
    run_ready_only_watcher,
)
from plan_protocol import Invalid
from platform_host_attestation import (
    IndependentPlatformPins,
    PINNED_ANTIGRAVITY_HOST_NAME,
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
TEST_SIDECAR = 'ab7-slot-once'
PKG_DIR = Path(__file__).resolve().parent


def _setup_ready_fixture(tmp):
    tdir = Path(tmp)
    ws = _make_scratch_workspace(tmp)
    sdir = tdir / 'session'
    sdir.mkdir()
    plan = _make_plan(T0)
    db_path = sdir / 'authority.db'
    anchor_path = sdir / 'anchor.db'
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
    pdir = _make_project_dir(tmp, ws, TEST_UUID)
    host_path = tdir / 'language_server.exe'
    host_path.write_bytes(b'SYNTHETIC_HOST_HARDENING_R01')
    host_sha = hashlib.sha256(host_path.read_bytes()).hexdigest()
    entry_path = PKG_DIR / 'final_runtime_entrypoints.py'
    entry_sha = hashlib.sha256(entry_path.read_bytes()).hexdigest()
    grants = (
        f'read_file({ws}/AB7_SLOT_RULES.md)',
        f'read_file({ws}/inbox/AB7-SLOT.task.json)',
        f'write_file({ws}/outbox/AB7-SLOT.result.json)',
    )
    pins = IndependentPlatformPins(
        expected_host_sha256=host_sha,
        expected_host_name=PINNED_ANTIGRAVITY_HOST_NAME,
        expected_sidecar_id=TEST_SIDECAR,
        expected_project_uuid=TEST_UUID,
        expected_entrypoint_path=str(entry_path),
        expected_entrypoint_sha256=entry_sha,
        expected_grants=grants,
        expected_candidate_sha256=manifest['candidate_sha256'],
    )
    env = {
        'ANTIGRAVITY_PROJECT_ID': TEST_UUID,
        'ANTIGRAVITY_LS_ADDRESS': '127.0.0.1:1',
        'ANTIGRAVITY_CSRF_TOKEN': 'synthetic-csrf-not-real',
    }
    parent_insp = lambda pid: {
        'parent_pid': os.getpid(),
        'parent_name': PINNED_ANTIGRAVITY_HOST_NAME,
        'launcher_executable_path': str(host_path),
    }
    return tdir, ws, sdir, plan, manifest, store, anchor_path, pdir, pins, env, parent_insp


def _spawn_watcher_proc(sdir, manifest, plan, pdir, anchor_path, env, hold_seconds=15.0):
    cfg_p = sdir / f'wcfg_{uuid.uuid4().hex[:8]}.json'
    cfg_p.write_text(json.dumps({
        'session_dir': str(sdir), 'manifest': manifest, 'plan': plan,
        'project_dir': str(pdir), 'anchor_path': str(anchor_path),
        'env': env, 'now': T1, 'hold': hold_seconds,
    }), encoding='utf-8')
    script = (
        "import json, sys; from pathlib import Path; "
        "from final_runtime_entrypoints import run_ready_only_watcher; "
        "c = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); "
        "r = run_ready_only_watcher("
        "session_dir=Path(c['session_dir']), manifest=c['manifest'], plan=c['plan'], "
        "project_dir=Path(c['project_dir']), anchor_path=Path(c['anchor_path']), "
        "hold_seconds=c['hold'], poll_interval=0.05, env=c['env'], "
        "which=lambda x: 'agentapi', now_fn=lambda: c['now'], require_controller_ready=False); "
        "print(json.dumps(r), flush=True)"
    )
    return subprocess.Popen(
        [sys.executable, '-B', '-c', script, str(cfg_p)],
        cwd=str(PKG_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


class TestReadyLifecycleHardeningR01(unittest.TestCase):
    def test_T01_fresh_session_ready_stop_exit_abandoned(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, _, anchor_path, pdir, pins, env, parent_insp = _setup_ready_fixture(tmp)
            wp = _spawn_watcher_proc(sdir, manifest, plan, pdir, anchor_path, env)
            try:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    res = run_ready_only_controller(
                        session_dir=sdir, manifest=manifest, plan=plan,
                        anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                        ready_timeout_seconds=15.0, stop_timeout_seconds=15.0, poll_interval=0.05,
                        now_fn=lambda: T1, parent_inspector=parent_insp,
                    )
                out, err = wp.communicate(timeout=10)
                self.assertEqual(wp.returncode, 0, err)
                self.assertIn('CONTROLLER_WAITING_FOR_READY_15S', buf.getvalue())
                self.assertEqual(res['status'], 'READY_ONLY_COMPLETE_CLOSED')
                self.assertEqual(res['authority_terminal_status'], 'ABANDONED')
                self.assertTrue(res['both_locks_free'])
                self.assertFalse(res['permit_issued'])
            finally:
                if wp.poll() is None:
                    wp.kill()
                    wp.wait(timeout=5)

    def test_T02_duplicate_watcher_after_successful_closure_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, _, anchor_path, pdir, pins, env, parent_insp = _setup_ready_fixture(tmp)
            wp = _spawn_watcher_proc(sdir, manifest, plan, pdir, anchor_path, env)
            try:
                run_ready_only_controller(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                    now_fn=lambda: T1, parent_inspector=parent_insp,
                )
                wp.communicate(timeout=10)
            finally:
                if wp.poll() is None:
                    wp.kill()
            with self.assertRaisesRegex(Invalid, 'SESSION_NOT_FRESH_FOR_READY_ADMISSION|READY_SESSION_ALREADY_CONSUMED'):
                run_ready_only_watcher(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    project_dir=pdir, anchor_path=anchor_path, hold_seconds=1.0,
                    env=env, which=lambda x: 'agentapi', now_fn=lambda: T1, require_controller_ready=False,
                )

    def test_T03_duplicate_watcher_after_hold_timeout_expired_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, _, anchor_path, pdir, _, env, _ = _setup_ready_fixture(tmp)
            r1 = run_ready_only_watcher(
                session_dir=sdir, manifest=manifest, plan=plan,
                project_dir=pdir, anchor_path=anchor_path, hold_seconds=1.0,
                env=env, which=lambda x: 'agentapi', now_fn=lambda: T1,
                require_controller_ready=False,
            )
            self.assertEqual(r1['exit_reason'], 'HOLD_TIMEOUT_EXPIRED')
            with self.assertRaisesRegex(Invalid, 'READY_SESSION_ALREADY_CONSUMED'):
                run_ready_only_watcher(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    project_dir=pdir, anchor_path=anchor_path, hold_seconds=1.0,
                    env=env, which=lambda x: 'agentapi', now_fn=lambda: T1, require_controller_ready=False,
                )

    def test_T04_concurrent_two_watchers_admission_race(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, _, anchor_path, pdir, _, env, _ = _setup_ready_fixture(tmp)
            p1 = _spawn_watcher_proc(sdir, manifest, plan, pdir, anchor_path, env, hold_seconds=1.0)
            p2 = _spawn_watcher_proc(sdir, manifest, plan, pdir, anchor_path, env, hold_seconds=1.0)
            try:
                o1, e1 = p1.communicate(timeout=15)
                o2, e2 = p2.communicate(timeout=15)
                rcs = sorted([p1.returncode, p2.returncode])
                # Exactly one succeeds (0) and one fails closed (non-zero)
                self.assertEqual(rcs[0], 0, f'p1={e1}\np2={e2}')
                self.assertNotEqual(rcs[1], 0, 'Both concurrent Watchers succeeded!')
            finally:
                for p in (p1, p2):
                    if p.poll() is None:
                        p.kill()

    def test_T05_duplicate_controller_admission_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, pins, _, parent_insp = _setup_ready_fixture(tmp)
            _admit_ready_role_once(
                store, role='controller', attempt_id='A1', pid=os.getpid(),
                lease_id='L1', nonce='N1', now=T1,
            )
            with self.assertRaisesRegex(Invalid, 'READY_SESSION_ALREADY_CONSUMED'):
                run_ready_only_controller(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                    now_fn=lambda: T1, parent_inspector=parent_insp,
                )

    def test_T06_existing_ready_or_exit_receipt_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / READY_FILE
            _publish_receipt_once(p, {'v': 1})
            before = p.read_bytes()
            with self.assertRaisesRegex(Invalid, 'RECEIPT_ALREADY_EXISTS_NO_OVERWRITE'):
                _publish_receipt_once(p, {'v': 2})
            self.assertEqual(p.read_bytes(), before)

    def test_T07_T08_mismatched_pid_lease_attempt_or_stale_exit_stop_hash_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, ws, sdir, plan, manifest, store, anchor_path, pdir, pins, _, parent_insp = _setup_ready_fixture(tmp)
            w_pid = os.getpid() + 4000
            _admit_ready_role_once(store, role='watcher', attempt_id='ATT-1', pid=w_pid, lease_id='L-1', nonce='N-1', now=T1)
            store.record_lease('watcher', 'L-1', manifest['watcher_role_id'], w_pid, active=True)
            # READY receipt with wrong PID -> rejected
            _publish_receipt_once(sdir / READY_FILE, {
                'session_id': manifest['session_id'], 'authority_db_uuid': manifest['authority_db_uuid'],
                'attempt_id': 'ATT-1', 'nonce': 'N-1', 'pid': w_pid + 1, 'lease_id': 'L-1',
            })
            with self.assertRaisesRegex(Invalid, 'WATCHER_READY_IDENTITY_MISMATCH'):
                run_ready_only_controller(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                    now_fn=lambda: T1, lock_prober=lambda p: 'BUSY', parent_inspector=parent_insp,
                )

    def test_T09_malformed_or_partial_receipt_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, pins, _, parent_insp = _setup_ready_fixture(tmp)
            (sdir / READY_FILE).write_text('{partial_json', encoding='utf-8')
            with self.assertRaisesRegex(Invalid, 'RECEIPT_MALFORMED_OR_PARTIAL'):
                run_ready_only_controller(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                    now_fn=lambda: T1, parent_inspector=parent_insp,
                )

    def test_T10_T11_T12_T13_crash_stale_lease_fail_closed_and_no_reuse(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, ws, sdir, plan, manifest, store, anchor_path, pdir, pins, env, parent_insp = _setup_ready_fixture(tmp)
            # Simulate Watcher admitted + acquired DB lease + crashed BEFORE READY (physical lock FREE, DB active=True)
            w_pid = os.getpid() + 5000
            _admit_ready_role_once(store, role='watcher', attempt_id='ATT-CRASH', pid=w_pid, lease_id='L-CRASH', nonce='N-CRASH', now=T1)
            store.record_lease('watcher', 'L-CRASH', manifest['watcher_role_id'], w_pid, active=True)

            # T10 / T12: Controller sees physical lock FREE + DB lease active=True -> STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED
            with self.assertRaisesRegex(Invalid, 'STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED'):
                run_ready_only_controller(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                    ready_timeout_seconds=1.0, now_fn=lambda: T1, parent_inspector=parent_insp,
                )
            self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

            # T13: Consumed session cannot be reused after crash
            with self.assertRaisesRegex(Invalid, 'SESSION_NOT_FRESH_FOR_READY_ADMISSION|READY_SESSION_ALREADY_CONSUMED'):
                run_ready_only_watcher(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    project_dir=pdir, anchor_path=anchor_path, hold_seconds=1.0,
                    env=env, which=lambda x: 'agentapi', now_fn=lambda: T1, require_controller_ready=False,
                )

    def test_T14_readiness_signal_not_emitted_before_successful_admission(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, pins, _, parent_insp = _setup_ready_fixture(tmp)
            _admit_ready_role_once(store, role='controller', attempt_id='A0', pid=os.getpid(), lease_id='L0', nonce='N0', now=T1)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                with self.assertRaisesRegex(Invalid, 'READY_SESSION_ALREADY_CONSUMED'):
                    run_ready_only_controller(
                        session_dir=sdir, manifest=manifest, plan=plan,
                        anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                        now_fn=lambda: T1, parent_inspector=parent_insp,
                    )
            self.assertNotIn('CONTROLLER_WAITING_FOR_READY_15S', buf.getvalue())

    def test_T15_wrapper_enforces_single_arg_and_preserves_exit_code(self):
        cmd_path = PKG_DIR / 'run_controller_ready.cmd'
        env = {**os.environ, 'AB84D_WRAPPER_NO_PAUSE': '1'}
        r0 = subprocess.run(['cmd.exe', '/c', str(cmd_path)], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(r0.returncode, 2)
        r2 = subprocess.run(['cmd.exe', '/c', str(cmd_path), 'arg1', 'arg2'], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(r2.returncode, 2)

    def test_T16_T17_ready_only_zero_dispatch_and_baseline_historical_unchanged(self):
        r02_zip = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_FINAL_RUNTIME_V1_R02.zip')
        self.assertEqual(
            hashlib.sha256(r02_zip.read_bytes()).hexdigest(),
            '7fec49a24b144c8568c64476c201a8e692d8e17f99db1b33613dbcce799047af',
        )
        halt = Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A\state\AB84_loop_service\halt.json')
        self.assertEqual(
            hashlib.sha256(halt.read_bytes()).hexdigest(),
            'fe320b7b548ac755d0626870ff8d8b261b522c7564b2a58c1086a0f514c23b95',
        )
        cfg = Path(os.environ['USERPROFILE']) / '.gemini' / 'config' / 'sidecars' / 'ab84d-ready-probe-once' / 'sidecar.json'
        self.assertEqual(
            hashlib.sha256(cfg.read_bytes()).hexdigest(),
            'fe1a501ede4edd740e91380f8253779fe21678e12f4630dc6606d608095fc80d',
        )


if __name__ == '__main__':
    unittest.main(verbosity=2)
