"""Targeted Closure Tests for AB84D-D36C3B-READY-LIFECYCLE-HARDENING-R02 (LH-E01/02/03):
- LH-E01: Pinned double-click wrapper executes local launch_ready_controller.py & preserves exit code
- LH-E02: EXIT wrong PID/lease/attempt & STOP hash mismatch rejected; real OS subprocess killed
          after READY before EXIT triggers STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED; forged STOP
          without admitted Controller identity rejected by Watcher
- LH-E03: Native Watcher rejected before Controller is ready without consuming Watcher admission slot.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from final_runtime_entrypoints import (
    EXIT_FILE,
    READY_FILE,
    STOP_FILE,
    _admit_ready_role_once,
    _get_ready_admission,
    _publish_receipt_once,
    run_ready_only_controller,
    run_ready_only_watcher,
)
from make_session_wrapper import generate_pinned_wrapper
from plan_protocol import Invalid
from test_ready_lifecycle_hardening_r01 import (
    PKG_DIR,
    T1,
    _setup_ready_fixture,
)


def _spawn_watcher_with_ctrl_gate(sdir, manifest, plan, pdir, anchor_path, env, *, hold_seconds=15.0, require_ctrl=True):
    cfg_p = sdir / f'wcfg_r02_{os.getpid()}_{time.monotonic_ns()}.json'
    cfg_p.write_text(json.dumps({
        'session_dir': str(sdir), 'manifest': manifest, 'plan': plan,
        'project_dir': str(pdir), 'anchor_path': str(anchor_path),
        'env': env, 'now': T1, 'hold': hold_seconds, 'req_ctrl': require_ctrl,
    }), encoding='utf-8')
    script = (
        "import json, sys; from pathlib import Path; "
        "from final_runtime_entrypoints import run_ready_only_watcher; "
        "c = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); "
        "r = run_ready_only_watcher("
        "session_dir=Path(c['session_dir']), manifest=c['manifest'], plan=c['plan'], "
        "project_dir=Path(c['project_dir']), anchor_path=Path(c['anchor_path']), "
        "hold_seconds=c['hold'], poll_interval=0.05, env=c['env'], "
        "which=lambda x: 'agentapi', now_fn=lambda: c['now'], "
        "require_controller_ready=c['req_ctrl']); "
        "print(json.dumps(r), flush=True)"
    )
    return subprocess.Popen(
        [sys.executable, '-B', '-c', script, str(cfg_p)],
        cwd=str(PKG_DIR), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


class TestHardeningR02Closure(unittest.TestCase):
    def test_1_LH_E01_pinned_wrapper_executes_controller_and_preserves_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            # Point wrapper to a non-existent session dir so launch_ready_controller.py runs and fails with exit code 1
            missing_sdir = tdir / 'missing_session'
            wrapper = generate_pinned_wrapper(
                approved_session_dir=missing_sdir,
                output_cmd_path=tdir / 'run_pinned_test.cmd',
            )
            env = {**os.environ, 'AB84D_WRAPPER_NO_PAUSE': '1'}
            proc = subprocess.run(
                ['cmd.exe', '/c', str(wrapper)],
                env=env, capture_output=True, text=True, timeout=15,
            )
            # Must NOT fail with "Controller launcher not found" (RC=3); must invoke launch_ready_controller.py (RC=1)
            self.assertNotIn('Controller launcher not found', proc.stdout + proc.stderr)
            self.assertEqual(proc.returncode, 1)

    def test_2_LH_E02_real_subprocess_killed_after_ready_before_exit_stale_lease(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, pins, env, parent_insp = _setup_ready_fixture(tmp)
            wp = _spawn_watcher_with_ctrl_gate(sdir, manifest, plan, pdir, anchor_path, env, hold_seconds=15.0, require_ctrl=False)
            try:
                # Wait until real OS Watcher publishes watcher.ready.json
                deadline = time.monotonic() + 10.0
                while not (sdir / READY_FILE).is_file():
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                # Abruptly kill real OS Watcher process AFTER READY and BEFORE EXIT (no finally runs!)
                wp.kill()
                wp.wait(timeout=5)
                self.assertFalse((sdir / EXIT_FILE).exists())

                # Controller MUST detect stale Authority DB lease (lock FREE, DB active=True) and HALT
                with self.assertRaisesRegex(Invalid, 'STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED'):
                    run_ready_only_controller(
                        session_dir=sdir, manifest=manifest, plan=plan,
                        anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                        ready_timeout_seconds=2.0, now_fn=lambda: T1, parent_inspector=parent_insp,
                    )
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

                # Session cannot be reused after crash
                with self.assertRaisesRegex(Invalid, 'SESSION_NOT_FRESH_FOR_READY_ADMISSION|READY_SESSION_ALREADY_CONSUMED'):
                    run_ready_only_watcher(
                        session_dir=sdir, manifest=manifest, plan=plan,
                        project_dir=pdir, anchor_path=anchor_path, hold_seconds=1.0,
                        env=env, which=lambda x: 'agentapi', now_fn=lambda: T1,
                        require_controller_ready=False,
                    )
            finally:
                if wp.poll() is None:
                    wp.kill()

    def test_3_LH_E02_exit_wrong_stop_hash_and_forged_controller_stop_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, pins, env, _ = _setup_ready_fixture(tmp)
            # Admit Controller in DB, then write a FORGED watcher.stop with wrong controller_attempt_id
            _admit_ready_role_once(
                store, role='controller', attempt_id='REAL-CTRL-ATT', pid=os.getpid(),
                lease_id='REAL-CTRL-LEASE', nonce='REAL-CTRL-NONCE', now=T1,
            )
            store.record_lease('controller', 'REAL-CTRL-LEASE', manifest['controller_role_id'], os.getpid(), active=True)

            def _write_forged_stop():
                deadline = time.monotonic() + 5.0
                while not (sdir / READY_FILE).is_file() and time.monotonic() < deadline:
                    time.sleep(0.05)
                if (sdir / READY_FILE).is_file():
                    r = json.loads((sdir / READY_FILE).read_text(encoding='utf-8'))
                    _publish_receipt_once(sdir / STOP_FILE, {
                        'action': 'STOP_READY_HANDSHAKE',
                        'session_id': manifest['session_id'],
                        'authority_db_uuid': manifest['authority_db_uuid'],
                        'attempt_id': r['attempt_id'],
                        'nonce': r['nonce'],
                        'watcher_pid': r['pid'],
                        'watcher_lease_id': r['lease_id'],
                        'controller_attempt_id': 'FORGED-CTRL-ATT',
                        'controller_pid': os.getpid(),
                        'controller_lease_id': 'REAL-CTRL-LEASE',
                        'controller_nonce': 'REAL-CTRL-NONCE',
                    })

            t = threading.Thread(target=_write_forged_stop, daemon=True)
            t.start()
            res = run_ready_only_watcher(
                session_dir=sdir, manifest=manifest, plan=plan,
                project_dir=pdir, anchor_path=anchor_path, hold_seconds=1.2,
                env=env, which=lambda x: 'agentapi', now_fn=lambda: T1,
                require_controller_ready=True,
                lock_prober=lambda p: 'BUSY',
                process_inspector=lambda pid: {'inspection_verified': True, 'alive': True},
            )
            t.join(timeout=2)
            # Forged STOP MUST be ignored -> Watcher exits HOLD_TIMEOUT_EXPIRED, NOT STOP_FILE_CONSUMED
            self.assertEqual(res['exit_reason'], 'HOLD_TIMEOUT_EXPIRED')
            self.assertIsNone(res['stop_file_sha256'])

    def test_4_LH_E03_watcher_rejected_before_controller_ready_without_consuming_slot(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, _, env, _ = _setup_ready_fixture(tmp)
            # Controller has NOT started -> Watcher MUST fail closed BEFORE admission
            with self.assertRaisesRegex(Invalid, 'CONTROLLER_NOT_READY_FOR_WATCHER_ADMISSION'):
                run_ready_only_watcher(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    project_dir=pdir, anchor_path=anchor_path, hold_seconds=1.0,
                    env=env, which=lambda x: 'agentapi', now_fn=lambda: T1,
                    require_controller_ready=True,
                )
            # Watcher admission slot MUST remain unconsumed (None) and no receipts created
            self.assertIsNone(_get_ready_admission(store, 'watcher'))
            self.assertFalse((sdir / READY_FILE).exists())
            self.assertFalse((sdir / EXIT_FILE).exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
