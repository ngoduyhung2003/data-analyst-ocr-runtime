"""Targeted End-to-End PowerShell-to-Python Base64 JSON Transport Tests (R02.2.3)."""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

R02_2_3_DIR = Path(__file__).resolve().parent
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')

for _p in (str(R05_1_DIR / 'offline_test_guard'), str(R05_1_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_1_DIR)

from provenance_store_v3 import ProvenanceStoreV3

EXPECTED_BODY = '{"task_id":"AB84D-R05-1-INTEGRATED-PILOT-R02","operation":"echo_ping","synthetic":true,"live_authorized":false,"dispatch_authorized":false}'
EXPECTED_LEN = 139
EXPECTED_SHA = 'ae578f166158ce72943abd331862ad2af30f1cfa4717bb98a42423d20b8aff7e'


class TestJsonTransportR0223(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_r0223_'))
        self.prov_db = self.tmp / 'provenance.db'
        self.anchor_path = self.tmp / 'PROVENANCE_ANCHOR.json'
        info = ProvenanceStoreV3.initialize(self.prov_db, self.anchor_path)
        self.anchor_sha = info['anchor_sha256']

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run_ps_to_py_registration(self, body_str: str, exp_len: int, exp_sha: str) -> subprocess.CompletedProcess:
        ps_script = f"""
$ErrorActionPreference = 'Stop'
$env:PYTHONDONTWRITEBYTECODE = '1'
$bodyJson = '{body_str}'
$bodyB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($bodyJson))
$code = @'
import base64, datetime as dt, hashlib, hmac, json, sys
sys.path.insert(0, sys.argv[1])
from provenance_store_v3 import ProvenanceStoreV3
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest

task_id, issue_id, issue_num, body_b64, exp_len, exp_sha, anchor_p, anchor_sha = (
    sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5], int(sys.argv[6]), sys.argv[7], sys.argv[8], sys.argv[9]
)
body = base64.b64decode(body_b64, validate=True)
if len(body) != exp_len:
    raise SystemExit(f'PAYLOAD_LENGTH_MISMATCH:{{len(body)}}!={{exp_len}}')
actual_sha = hashlib.sha256(body).hexdigest()
if not hmac.compare_digest(actual_sha, exp_sha):
    raise SystemExit('PAYLOAD_SHA256_MISMATCH')
obj = json.loads(body.decode('utf-8'))
if obj.get('task_id') != task_id:
    raise SystemExit('BODY_TASK_ID_MISMATCH')
store = ProvenanceStoreV3(anchor_p, expected_anchor_sha256=anchor_sha)
res = store.register_proposal(
    task_id=task_id, repository_id=PROPOSAL_REPO_ID, issue_id=issue_id, issue_number=issue_num,
    payload_sha256=actual_sha, canonical_digest=canonical_digest(obj), expires_at='2027-01-31T23:59:59Z',
)
print(json.dumps(res, sort_keys=True))
'@
$code | & '{sys.executable}' -B - '{R05_1_DIR}' 'AB84D-R05-1-INTEGRATED-PILOT-R02' 7293176200 3 $bodyB64 {exp_len} '{exp_sha}' '{self.anchor_path}' '{self.anchor_sha}'
exit $LASTEXITCODE
"""
        return subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', ps_script],
            capture_output=True, text=True, timeout=20, check=False,
        )

    def test_01_actual_powershell_base64_transport_and_disposable_registration(self):
        proc = self._run_ps_to_py_registration(EXPECTED_BODY, EXPECTED_LEN, EXPECTED_SHA)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        res = json.loads(proc.stdout.strip())
        self.assertEqual(res['state'], 'RESERVED')
        self.assertEqual(res['task_id'], 'AB84D-R05-1-INTEGRATED-PILOT-R02')

        conn = sqlite3.connect(f'file:{self.prov_db.as_posix()}?mode=ro', uri=True)
        try:
            row = conn.execute('SELECT task_id, payload_sha256, state FROM proposals WHERE id=1;').fetchone()
        finally:
            conn.close()
        self.assertEqual(row, ('AB84D-R05-1-INTEGRATED-PILOT-R02', EXPECTED_SHA, 'RESERVED'))

    def test_02_invalid_payload_or_sha256_fails_before_db_mutation(self):
        proc = self._run_ps_to_py_registration(EXPECTED_BODY, EXPECTED_LEN, '0' * 64)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('PAYLOAD_SHA256_MISMATCH', proc.stderr)

        conn = sqlite3.connect(f'file:{self.prov_db.as_posix()}?mode=ro', uri=True)
        try:
            cnt = conn.execute('SELECT COUNT(*) FROM proposals;').fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(cnt, 0)

    def test_03_ps1_r02_2_3_ast_and_safety_gates(self):
        ps1 = R02_2_3_DIR / 'run_r05_1_pilot_foreground_r02_2_3.ps1'
        txt = ps1.read_text(encoding='utf-8')
        for marker in ('ToBase64String', 'PAYLOAD_SHA256_MISMATCH', 'SIDECAR_VISIBLY_BOUND', 'SIDECAR_PAUSED_CONFIRMED', 'CLEANUP_VERIFICATION_FAILED'):
            self.assertIn(marker, txt)
        cmd = (
            f"$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}; "
            f"Write-Output 'PS1_R0223_AST_OK'"
        )
        proc = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd], capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('PS1_R0223_AST_OK', proc.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
