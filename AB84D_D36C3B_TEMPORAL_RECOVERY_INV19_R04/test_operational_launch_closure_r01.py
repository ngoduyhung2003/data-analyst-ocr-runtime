"""Targeted Operational Launch Closure Regression Suite (OC-E01..OC-E05).
Tests ONLY changed operational launch paths without repeating READY-only or Transport Admission suites.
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

PKG_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_DIR))

from final_runtime_entrypoints import (
    READY_FILE,
    _admit_ready_role_once,
    _get_ready_admission,
    run_operational_controller,
    run_operational_watcher,
)
from make_operational_wrapper import generate_operational_wrapper
from operational_dispatch import build_agentapi_command, build_operational_prompt
from plan_protocol import Invalid
import AB74_LIFECYCLE_PROBE_V3_2 as life
from test_ready_lifecycle_hardening_r01 import T1, _setup_ready_fixture


class TestOperationalLaunchClosureR01(unittest.TestCase):
    def test_OC_E02_operational_watcher_accepts_pinned_sidecar_id_and_rejects_mismatch(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, pins, env, _ = _setup_ready_fixture(tmp)
            # Default sidecar in _setup_ready_fixture is 'ab7-slot-once'; passing wrong expected_sidecar_id must fail
            with self.assertRaises(Invalid) as ctx:
                run_operational_watcher(
                    session_dir=sdir,
                    manifest=manifest,
                    plan=plan,
                    project_dir=pdir,
                    anchor_path=anchor_path,
                    timeout_seconds=5.0,
                    env=env,
                    which=lambda _x: 'agentapi',
                    now_fn=lambda: T1,
                    expected_sidecar_id='ab84d-wrong-sidecar-id',
                    require_controller_ready=False,
                )
            self.assertIn('SIDECAR', str(ctx.exception).upper())

    def test_OC_E04_E05_agentapi_prompt_matches_lifecycle_probe_v32_contract(self):
        marker = 'a' * 64
        cmd = build_agentapi_command(
            agentapi_exe='agentapi.exe',
            workspace=Path('D:/WS'),
            task_id='AB7-TASK-A',
            marker=marker,
        )
        self.assertEqual(cmd[:4], ['agentapi.exe', 'new-conversation', '--model=flash', '--title=AB7-TASK-A'])
        self.assertEqual(cmd[-1], build_operational_prompt(workspace=Path('D:/WS'), marker=marker))
        self.assertIn('echo_ping', cmd[-1])
        self.assertIn(f'AB74-{marker}', cmd[-1])

    def test_OC_E05_operational_require_controller_ready_does_not_consume_watcher_slot(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, pins, env, _ = _setup_ready_fixture(tmp)
            with self.assertRaises(Invalid) as ctx:
                run_operational_watcher(
                    session_dir=sdir,
                    manifest=manifest,
                    plan=plan,
                    project_dir=pdir,
                    anchor_path=anchor_path,
                    timeout_seconds=5.0,
                    env=env,
                    which=lambda _x: 'agentapi',
                    now_fn=lambda: T1,
                    expected_sidecar_id=pins.expected_sidecar_id,
                    require_controller_ready=True,
                )
            self.assertEqual(str(ctx.exception), 'CONTROLLER_NOT_READY_FOR_WATCHER_ADMISSION')
            self.assertIsNone(_get_ready_admission(store, 'watcher'))

    def test_OC_E05_operational_single_use_admission_rejects_duplicate_watcher(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            _, _, sdir, plan, manifest, store, anchor_path, pdir, pins, env, _ = _setup_ready_fixture(tmp)
            _admit_ready_role_once(
                store, role='watcher', attempt_id='ATT-1', pid=os.getpid(),
                lease_id='LEASE-1', nonce='NONCE-1', now=T1,
            )
            with self.assertRaises(Invalid) as ctx:
                run_operational_watcher(
                    session_dir=sdir,
                    manifest=manifest,
                    plan=plan,
                    project_dir=pdir,
                    anchor_path=anchor_path,
                    timeout_seconds=5.0,
                    env=env,
                    which=lambda _x: 'agentapi',
                    now_fn=lambda: T1,
                    expected_sidecar_id=pins.expected_sidecar_id,
                    require_controller_ready=False,
                )
            self.assertEqual(str(ctx.exception), 'READY_SESSION_ALREADY_CONSUMED')

    def test_OC_E03_operational_session_prep_and_pinned_wrapper_crlf_and_exit_code(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            tdir = Path(tmp)
            sdir = tdir / 'op_sess_01'
            ws = tdir / 'ws'
            (ws / 'state' / 'AB74_runtime_service').mkdir(parents=True)
            (ws / 'state' / 'AB7_slot_recycle.lock').write_bytes(b'0')
            (ws / 'state' / 'AB74_runtime_service' / 'watch.lock').write_bytes(b'0')

            prep = subprocess.run(
                [sys.executable, '-B', str(PKG_DIR / 'prepare_operational_session.py'), str(sdir), str(ws)],
                capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(prep.returncode, 0, prep.stdout + prep.stderr)
            self.assertTrue((sdir / 'authority.db').is_file())
            self.assertTrue((sdir / 'anchor.db').is_file())
            self.assertTrue((sdir / 'journal.db').is_file())
            self.assertTrue((sdir / 'session_bundle_meta.json').is_file())

            ce_path = tdir / 'cutover.json'
            ce_path.write_text('{}', encoding='utf-8')
            cmd_p = generate_operational_wrapper(
                approved_session_dir=sdir,
                cutover_evidence_path=ce_path,
                owner_account='owner@example.com',
                permit_id='PERMIT-TEST-01',
                output_cmd_path=tdir / 'START_OP_TEST.cmd',
            )
            raw = cmd_p.read_bytes()
            self.assertFalse(raw.startswith(b'\xef\xbb\xbf'))
            self.assertNotIn(b'\r\r\n', raw)
            self.assertEqual(raw.count(b'\n') - raw.count(b'\r\n'), 0)

            # Run wrapper without AB84D_GITHUB_TOKEN -> must fail-closed with RC=1 and no 'tlocal' error
            clean_env = {k: v for k, v in os.environ.items() if k != 'AB84D_GITHUB_TOKEN'}
            clean_env['AB84D_WRAPPER_NO_PAUSE'] = '1'
            run = subprocess.run(['cmd.exe', '/c', str(cmd_p)], env=clean_env, capture_output=True, text=True, timeout=15)
            out = run.stdout + run.stderr
            self.assertNotIn('tlocal', out.lower())
            self.assertIn('MISSING_AB84D_GITHUB_TOKEN', out)
            self.assertEqual(run.returncode, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
