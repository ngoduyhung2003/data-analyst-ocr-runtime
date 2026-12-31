"""R01.1 Adversarial & Regression Suite — Closing FINDING 01 (Global Single-Use) & FINDING 02 (Offline Guard Identity).

Runs completely offline under verified pinned `offline_test_guard/sitecustomize.py`.
Zero real GitHub requests, zero AgentAPI dispatches, zero Windows foreground verification attempts.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
for _p in (str(BASE_DIR / 'offline_test_guard'), str(BASE_DIR), str(BASE_DIR / 'r04_runtime')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import (
    EXPECTED_GUARD_SHA256,
    OfflineGuardError,
    verify_and_activate_offline_guard,
)

GUARD_PROOF = verify_and_activate_offline_guard(BASE_DIR)

import owner_verification_adapter as ova
import proposal_registry as pr
import run_owner_foreground_verification as runner
from test_owner_verification_r01 import (
    MutableClock,
    T0,
    T1,
    _make_prop_bytes,
    _setup_env,
    _synthetic_fg_ok,
)


class TestFinding01GlobalSingleUse(unittest.TestCase):
    def _make_run_env(self, parent: Path, name: str, task_id: str, global_reg: ova.GlobalAttemptRegistry, clock: MutableClock):
        rdir = parent / name
        rdir.mkdir()
        env = _setup_env(str(rdir), task_id=task_id)
        vstore = ova.VerificationStore(
            env['ver_db'],
            mode=ova.MODE_SYNTHETIC,
            clock=clock,
            foreground_checker=_synthetic_fg_ok,
            global_registry=global_reg,
        )
        return rdir, env, vstore

    def test_f01_01_same_task_same_run_dir_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clock = MutableClock(T1)
            greg = ova.GlobalAttemptRegistry(root / 'global.db', mode=ova.MODE_SYNTHETIC, clock=clock)
            _, env, vstore = self._make_run_env(root, 'run1', 'SYNTH-GLOBAL-001', greg, clock)
            ch = vstore.issue_challenge(env['source'])
            vstore.consume(ch['challenge_id'], ch['phrase'], env['source'])
            self.assertEqual(greg.readback('SYNTH-GLOBAL-001')['state'], 'CONSUMED')
            with self.assertRaisesRegex(ova.VerificationError, 'GLOBAL_ATTEMPT_ALREADY_RESERVED_OR_CONSUMED'):
                vstore.issue_challenge(env['source'])

    def test_f01_02_same_task_different_run_dirs_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clock = MutableClock(T1)
            greg = ova.GlobalAttemptRegistry(root / 'global.db', mode=ova.MODE_SYNTHETIC, clock=clock)
            _, env1, vstore1 = self._make_run_env(root, 'run_alpha', 'SYNTH-GLOBAL-002', greg, clock)
            ch1 = vstore1.issue_challenge(env1['source'])
            vstore1.consume(ch1['challenge_id'], ch1['phrase'], env1['source'])

            # Alternate run_dir with brand-new local owner_verification.db MUST be blocked globally!
            _, env2, vstore2 = self._make_run_env(root, 'run_beta', 'SYNTH-GLOBAL-002', greg, clock)
            with self.assertRaisesRegex(ova.VerificationError, 'GLOBAL_ATTEMPT_ALREADY_RESERVED_OR_CONSUMED'):
                vstore2.issue_challenge(env2['source'])
            # Original consumed record remains intact
            self.assertEqual(greg.readback('SYNTH-GLOBAL-002')['state'], 'CONSUMED')
            self.assertIn('run_alpha', greg.readback('SYNTH-GLOBAL-002')['run_dir'])

    def test_f01_03_concurrent_processes_exactly_one_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gdb = root / 'global_concurrent.db'
            ova.GlobalAttemptRegistry(gdb, mode=ova.MODE_SYNTHETIC, clock=MutableClock(T1))

            worker_code = (
                "import sys\n"
                f"sys.path.insert(0, {str(BASE_DIR / 'offline_test_guard')!r})\n"
                f"sys.path.insert(0, {str(BASE_DIR)!r})\n"
                "from offline_guard_verifier import verify_and_activate_offline_guard\n"
                f"verify_and_activate_offline_guard({str(BASE_DIR)!r})\n"
                "import owner_verification_adapter as ova\n"
                "class C:\n"
                "    def now_utc(self): return '2026-12-01T10:01:00Z'\n"
                "g = ova.GlobalAttemptRegistry(sys.argv[1], mode=ova.MODE_SYNTHETIC, clock=C())\n"
                "try:\n"
                "    g.reserve_task('SYNTH-CONC-PROC-01', sys.argv[2], sys.argv[3])\n"
                "    print('WON')\n"
                "except ova.VerificationError as e:\n"
                "    print('REJECTED:' + str(e))\n"
            )
            procs = []
            for i in range(6):
                rdir = root / f'proc_run_{i}'
                rdir.mkdir()
                p = subprocess.Popen(
                    [sys.executable, '-B', '-c', worker_code, str(gdb), str(rdir), str(rdir / 'v.db')],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                procs.append(p)

            outs = []
            for p in procs:
                out, err = p.communicate(timeout=20)
                self.assertEqual(p.returncode, 0, f'Worker failed: {err}')
                outs.append(out.strip())

            self.assertEqual(outs.count('WON'), 1, f'Expected exactly 1 winner, got: {outs}')
            self.assertEqual(
                sum(1 for o in outs if o == 'REJECTED:GLOBAL_ATTEMPT_ALREADY_RESERVED_OR_CONSUMED'),
                5,
                f'Expected 5 global rejections, got: {outs}',
            )

    def test_f01_04_process_restart_preserves_global_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gdb = root / 'global_restart.db'
            clock = MutableClock(T1)
            greg = ova.GlobalAttemptRegistry(gdb, mode=ova.MODE_SYNTHETIC, clock=clock)
            greg.reserve_task('SYNTH-RESTART-001', root / 'r1', root / 'r1' / 'v.db')

            # Separate fresh Python process simulating restart with different run_dir
            code = (
                "import sys\n"
                f"sys.path.insert(0, {str(BASE_DIR / 'offline_test_guard')!r})\n"
                f"sys.path.insert(0, {str(BASE_DIR)!r})\n"
                "import owner_verification_adapter as ova\n"
                "class C:\n"
                "    def now_utc(self): return '2026-12-01T10:02:00Z'\n"
                "g = ova.GlobalAttemptRegistry(sys.argv[1], mode=ova.MODE_SYNTHETIC, clock=C())\n"
                "try:\n"
                "    g.reserve_task('SYNTH-RESTART-001', sys.argv[2], sys.argv[3])\n"
                "    print('UNEXPECTED_OK')\n"
                "except ova.VerificationError as e:\n"
                "    print(str(e))\n"
            )
            res = subprocess.run(
                [sys.executable, '-B', '-c', code, str(gdb), str(root / 'r2'), str(root / 'r2' / 'v.db')],
                capture_output=True, text=True, timeout=15, check=True,
            )
            self.assertEqual(res.stdout.strip(), 'GLOBAL_ATTEMPT_ALREADY_RESERVED_OR_CONSUMED')

    def test_f01_05_crash_after_global_reservation_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clock = MutableClock(T1)
            gdb = root / 'global_crash.db'
            crash_greg = ova.GlobalAttemptRegistry(
                gdb, mode=ova.MODE_SYNTHETIC, clock=clock, _fault='CRASH_AFTER_GLOBAL_RESERVE'
            )
            _, env1, vstore1 = self._make_run_env(root, 'run_crash', 'SYNTH-CRASH-G01', crash_greg, clock)
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_AFTER_GLOBAL_RESERVE'):
                vstore1.issue_challenge(env1['source'])

            # After crash, global row is RESERVED -> alternate run_dir fails closed, no auto-retry
            fresh_greg = ova.GlobalAttemptRegistry(gdb, mode=ova.MODE_SYNTHETIC, clock=clock)
            self.assertEqual(fresh_greg.readback('SYNTH-CRASH-G01')['state'], 'RESERVED')
            _, env2, vstore2 = self._make_run_env(root, 'run_retry', 'SYNTH-CRASH-G01', fresh_greg, clock)
            with self.assertRaisesRegex(ova.VerificationError, 'GLOBAL_ATTEMPT_ALREADY_RESERVED_OR_CONSUMED'):
                vstore2.issue_challenge(env2['source'])

    def test_f01_06_tampered_global_reservation_metadata_and_schema_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clock = MutableClock(T1)
            gdb = root / 'global_tamper.db'
            greg = ova.GlobalAttemptRegistry(gdb, mode=ova.MODE_SYNTHETIC, clock=clock)
            greg.reserve_task('SYNTH-TAMPER-01', root / 'r1', root / 'r1' / 'v.db')

            # Opening SYNTHETIC_TEST global DB in PRODUCTION_VERIFICATION mode MUST fail
            with self.assertRaisesRegex(ova.VerificationDatabaseError, 'GLOBAL_META_MISMATCH'):
                ova.GlobalAttemptRegistry(gdb, mode=ova.MODE_PRODUCTION)

            # Tamper global_meta schema_version -> fail-closed on readback & reservation
            c = sqlite3.connect(str(gdb))
            try:
                c.execute("UPDATE global_meta SET schema_version='9.9' WHERE id=1")
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(ova.VerificationDatabaseError, 'GLOBAL_META_MISMATCH'):
                greg.readback('SYNTH-TAMPER-01')
            with self.assertRaisesRegex(ova.VerificationDatabaseError, 'GLOBAL_META_MISMATCH'):
                greg.reserve_task('SYNTH-TAMPER-02', root / 'r2', root / 'r2' / 'v.db')

    def test_f01_07_uncertain_state_recovery_permanent_no_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clock = MutableClock(T1)
            gdb = root / 'global_uncertain.db'
            greg = ova.GlobalAttemptRegistry(gdb, mode=ova.MODE_SYNTHETIC, clock=clock)
            greg.reserve_task('SYNTH-UNCERT-01', root / 'r1', root / 'r1' / 'v.db')
            self.assertEqual(greg.reconcile_uncertain('SYNTH-UNCERT-01'), 'UNCERTAIN')
            self.assertEqual(greg.readback('SYNTH-UNCERT-01')['state'], 'UNCERTAIN')
            # Second reconcile fails; re-reserving fails; evidence preserved
            with self.assertRaisesRegex(ova.VerificationError, 'GLOBAL_RECONCILE_NOT_APPLICABLE'):
                greg.reconcile_uncertain('SYNTH-UNCERT-01')
            with self.assertRaisesRegex(ova.VerificationError, 'GLOBAL_ATTEMPT_ALREADY_RESERVED_OR_CONSUMED'):
                greg.reserve_task('SYNTH-UNCERT-01', root / 'r2', root / 'r2' / 'v.db')

    def test_f01_08_runner_rejects_global_db_inside_run_dir_and_production_injection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaisesRegex(ova.VerificationError, 'PRODUCTION_INJECTION_FORBIDDEN'):
                ova.GlobalAttemptRegistry(root / 'p.db', mode=ova.MODE_PRODUCTION, clock=MutableClock(T1))
            with self.assertRaisesRegex(ova.VerificationError, 'PRODUCTION_INJECTION_FORBIDDEN'):
                ova.GlobalAttemptRegistry(root / 'p.db', mode=ova.MODE_PRODUCTION, _fault='CRASH_AFTER_GLOBAL_RESERVE')
            rc = runner.main([
                '--expected-owner-account', 'Owner',
                '--run-dir', str(root / 'run_x'),
                '--global-registry-db', str(root / 'run_x' / 'global.db'),
            ])
            self.assertEqual(rc, 2)


class TestFinding02OfflineGuardIdentity(unittest.TestCase):
    def test_f02_01_valid_pinned_guard_verified_and_blocks_socket_and_agentapi(self):
        self.assertTrue(GUARD_PROOF['guard_verified'])
        self.assertEqual(GUARD_PROOF['guard_sha256'], EXPECTED_GUARD_SHA256)
        self.assertTrue(GUARD_PROOF['socket_blocked'])
        self.assertTrue(GUARD_PROOF['agentapi_blocked'])

    def test_f02_02_missing_guard_rejected_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(OfflineGuardError, 'OFFLINE_GUARD_MISSING'):
                verify_and_activate_offline_guard(tmp)

    def test_f02_03_tampered_guard_hash_rejected_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            gdir = Path(tmp) / 'offline_test_guard'
            gdir.mkdir()
            (gdir / 'sitecustomize.py').write_text('# tampered guard\n', encoding='utf-8')
            with self.assertRaisesRegex(OfflineGuardError, 'OFFLINE_GUARD_HASH_MISMATCH'):
                verify_and_activate_offline_guard(tmp)

    def test_f02_04_conflicting_preloaded_sitecustomize_rejected_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_dir = Path(tmp) / 'fake_site'
            fake_dir.mkdir()
            (fake_dir / 'sitecustomize.py').write_text('def audit(e, a): pass\n', encoding='utf-8')
            code = (
                "import sys\n"
                f"sys.path.insert(0, {str(fake_dir)!r})\n"
                "import sitecustomize\n"
                f"sys.path.insert(0, {str(BASE_DIR)!r})\n"
                "from offline_guard_verifier import verify_and_activate_offline_guard, OfflineGuardError\n"
                "try:\n"
                f"    verify_and_activate_offline_guard({str(BASE_DIR)!r})\n"
                "    print('UNEXPECTED_OK')\n"
                "except OfflineGuardError as e:\n"
                "    print(str(e))\n"
            )
            env = {k: v for k, v in os.environ.items() if k.upper() != 'PYTHONPATH'}
            res = subprocess.run(
                [sys.executable, '-B', '-S', '-c', code],
                capture_output=True, text=True, env=env, timeout=15, check=True,
            )
            self.assertEqual(res.stdout.strip(), 'CONFLICTING_PRELOADED_SITECUSTOMIZE')

    def test_f02_05_guard_without_active_blocking_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Create a dummy guard that matches its own hash but does NOT block AgentAPI
            gdir = Path(tmp) / 'offline_test_guard'
            gdir.mkdir()
            noop = gdir / 'sitecustomize.py'
            noop.write_text('import sys\ndef audit(e, a):\n if e == "socket.connect": raise PermissionError("OFFLINE_GUARD_EXTERNAL_NETWORK")\nsys.addaudithook(audit)\n', encoding='utf-8')
            noop_sha = hashlib.sha256(noop.read_bytes()).hexdigest()
            code = (
                "import sys\n"
                f"sys.path.insert(0, {str(BASE_DIR)!r})\n"
                "from offline_guard_verifier import verify_and_activate_offline_guard, OfflineGuardError\n"
                "try:\n"
                f"    verify_and_activate_offline_guard({str(tmp)!r}, expected_sha256={noop_sha!r})\n"
                "    print('UNEXPECTED_OK')\n"
                "except OfflineGuardError as e:\n"
                "    print(str(e))\n"
            )
            env = {k: v for k, v in os.environ.items() if k.upper() != 'PYTHONPATH'}
            res = subprocess.run(
                [sys.executable, '-B', '-S', '-c', code],
                capture_output=True, text=True, env=env, timeout=15, check=True,
            )
            self.assertEqual(res.stdout.strip(), 'OFFLINE_GUARD_AGENTAPI_NOT_BLOCKED')


if __name__ == '__main__':
    unittest.main(verbosity=2)
