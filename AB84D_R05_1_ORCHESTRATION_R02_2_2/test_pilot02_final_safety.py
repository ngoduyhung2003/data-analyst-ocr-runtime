"""Targeted Offline Test for R02.2.2 Sidecar Binding Rollback Protection & AST Verification."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

R02_2_2_DIR = Path(__file__).resolve().parent
R02_2_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_R05_1_ORCHESTRATION_R02_2_1')
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')

for _p in (str(R05_1_DIR / 'offline_test_guard'), str(R05_1_DIR), str(R02_2_1_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_1_DIR)

from sidecar_session_binding import bind_sidecar_for_operational_watcher, restore_sidecar_from_backup


class TestPilot02FinalSafety(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_r0222_'))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_partial_binding_failure_restores_baseline_byte_for_byte(self):
        sc = self.tmp / 'sidecar.json'
        bk = self.tmp / 'sidecar.baseline.bak.json'
        orig_bytes = (json.dumps({
            'command': sys.executable,
            'args': ['-B', 'disposable_watcher_entrypoint.py'],
            'restart_policy': 'never',
        }, indent=2) + '\n').encode('utf-8')
        sc.write_bytes(orig_bytes)
        baseline_sha = hashlib.sha256(orig_bytes).hexdigest()

        # Simulate bind succeeding then downstream failure inside try -> finally restores exact baseline
        sdir = self.tmp / 'sess_partial'
        sdir.mkdir()
        try:
            bind_sidecar_for_operational_watcher(
                sidecar_path=sc,
                backup_path=bk,
                python_exe=sys.executable,
                watcher_script=R05_1_DIR / 'launch_operational_watcher.py',
                session_dir=sdir,
            )
            self.assertNotEqual(sc.read_bytes(), orig_bytes)
            raise RuntimeError('SIMULATED_POST_BIND_ABORT')
        except RuntimeError:
            res = restore_sidecar_from_backup(
                sidecar_path=sc,
                backup_path=bk,
                expected_baseline_sha256=baseline_sha,
            )
            self.assertEqual(res['restored_sha256'], baseline_sha)
        self.assertEqual(sc.read_bytes(), orig_bytes)

    def test_02_ps1_r02_2_2_ast_and_try_finally_ordering(self):
        ps1 = R02_2_2_DIR / 'run_r05_1_pilot_foreground_r02_2_2.ps1'
        txt = ps1.read_text(encoding='utf-8')
        idx_hash = txt.index('$baselineSidecarSha = (Get-FileHash')
        idx_try = txt.index('try {', idx_hash)
        idx_bind = txt.index('bind-sidecar', idx_try)
        self.assertLess(idx_hash, idx_try)
        self.assertLess(idx_try, idx_bind)
        self.assertIn('SIDECAR_VISIBLY_BOUND', txt)
        self.assertIn('SIDECAR_PAUSED_CONFIRMED', txt)
        self.assertIn('CLEANUP_VERIFICATION_FAILED', txt)

        cmd = (
            f"$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}; "
            f"Write-Output 'PS1_R0222_AST_OK'"
        )
        proc = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd], capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('PS1_R0222_AST_OK', proc.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
