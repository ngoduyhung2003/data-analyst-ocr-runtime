"""Targeted Regression Suite for AB84D-R052-INVENTORY-RECOVERY-R01.

Tests all required inventory, pagination, disposable Pilot 02 canonical reconciliation,
and R05.2 manifest/dependency hash consistency checks under offline_test_guard.
"""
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

R05_2_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_2')
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
ORCH_R05_2_DIR = Path(__file__).resolve().parent

for _p in (str(R05_2_DIR / 'offline_test_guard'), str(R05_2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_2_DIR)

from launch_operational_controller import verify_extracted_candidate_manifest
from operational_inventory_baseline import (
    ISSUE_17_PIN,
    ISSUE_18_PIN,
    ISSUE_19_PIN,
    ISSUE_20_PIN,
    ISSUE_21_PIN,
    OPERATIONAL_ISSUE_COUNT,
    check_operational_inventory,
)
from owner_review import make_plan
from plan_protocol import Invalid
from provenance_store_v3 import ProvenanceStoreV3
import unified_live_candidate as ulc

R05_2_MANIFEST_SHA = '2d5c2b0ed2b4218de1748006cc0ef84b0932d55576f194cce2fb33f234e98328'
R05_1_MANIFEST_SHA = 'bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da'


def _build_valid_21_rows() -> list[dict]:
    rows = []
    for n in range(1, 16):
        rows.append({
            'number': n, 'id': 6000000000 + n, 'state': 'closed', 'comments': 0,
            'user': {'login': 'ngoduyhung2003'}, 'title': f'hist-{n}', 'body': f'body-{n}',
        })
    rows.append({
        'number': 16, 'id': 6693800912, 'state': 'open', 'comments': 1,
        'user': {'login': 'ngoduyhung2003'}, 'title': 'hist-16', 'body': 'body-16',
    })
    # Exact bodies for #17-#19 from historical sessions + #20-#21 from LIVE06 wire_task
    live06_plan = json.loads(
        Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r04_06\session_bundle_meta.json').read_text(encoding='utf-8')
    )['plan']
    body_map = {
        20: ulc._expected_issue_body(ulc.wire_task(live06_plan, 'A'))['body'],
        21: ulc._expected_issue_body(ulc.wire_task(live06_plan, 'B'))['body'],
    }
    for sess_name, num in (('live_r03_03', 17), ('live_inv_r01_04c', 18), ('live_inv_r02_05', 19)):
        p = json.loads(
            Path(rf'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\{sess_name}\session_bundle_meta.json').read_text(encoding='utf-8')
        )['plan']
        body_map[num] = ulc._expected_issue_body(ulc.wire_task(p, 'A'))['body']

    for pin in (ISSUE_17_PIN, ISSUE_18_PIN, ISSUE_19_PIN, ISSUE_20_PIN, ISSUE_21_PIN):
        rows.append({
            'number': pin['number'],
            'id': pin['id'],
            'url': pin['url'],
            'repository_url': pin['repository_url'],
            'user': {'login': pin['author_login']},
            'state': pin['state'],
            'comments': pin['comments'],
            'created_at': pin['created_at'],
            'title': pin['title'],
            'body': body_map[pin['number']],
        })
    return rows


class TestR052InventoryRecovery(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.plan = make_plan('2026-12-26T16:40:00Z', R05_2_MANIFEST_SHA)

    def test_01_accepted_21_issue_inventory_passes(self):
        rows = _build_valid_21_rows()
        res = check_operational_inventory(rows, self.plan)
        self.assertEqual(res['issue_count'], 21)
        self.assertEqual(res['min_new_issue_exclusive'], 21)
        self.assertEqual(res['baseline_id'], 'AB84D-D36C3B-OPERATIONAL-INVENTORY-V5')

    def test_02_missing_issue_fails_closed(self):
        rows = _build_valid_21_rows()[:-1]
        with self.assertRaisesRegex(Invalid, 'OPERATIONAL_CHECKPOINT_COUNT_CHANGED'):
            check_operational_inventory(rows, self.plan)

    def test_03_unexpected_extra_issue_fails_closed(self):
        rows = _build_valid_21_rows()
        rows.append({'number': 22, 'id': 9999999, 'state': 'open', 'comments': 0, 'user': {'login': 'ngoduyhung2003'}, 'title': 'x', 'body': 'y'})
        with self.assertRaisesRegex(Invalid, 'OPERATIONAL_CHECKPOINT_COUNT_CHANGED'):
            check_operational_inventory(rows, self.plan)

    def test_04_incorrect_issue_identity_fails_closed(self):
        rows = _build_valid_21_rows()
        rows[19]['id'] = 123456789
        with self.assertRaisesRegex(Invalid, 'OPERATIONAL_CHECKPOINT_20_IDENTITY'):
            check_operational_inventory(rows, self.plan)

    def test_05_incorrect_comment_binding_fails_closed(self):
        rows = _build_valid_21_rows()
        rows[19]['comments'] = 0
        with self.assertRaisesRegex(Invalid, 'OPERATIONAL_CHECKPOINT_20_STATE'):
            check_operational_inventory(rows, self.plan)

    def test_06_malformed_response_fails_closed(self):
        with self.assertRaisesRegex(Invalid, 'OPERATIONAL_CHECKPOINT_COUNT_CHANGED'):
            check_operational_inventory({'not': 'a_list'}, self.plan)

    def test_07_disposable_pilot02_canonical_reconciliation_to_halted(self):
        tmp = Path(tempfile.mkdtemp(prefix='ab84d_p02_reconcile_'))
        try:
            canon_dir = Path(r'D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL')
            tmp_db = tmp / 'provenance.db'
            tmp_anchor = tmp / 'PROVENANCE_ANCHOR.json'
            shutil.copyfile(canon_dir / 'provenance.db', tmp_db)
            for ext in ('-wal', '-shm'):
                src_extra = canon_dir / f'provenance.db{ext}'
                if src_extra.is_file():
                    shutil.copyfile(src_extra, tmp / f'provenance.db{ext}')

            # Rewrite disposable copy's canonical_db_path so ProvenanceStoreV3 validates it cleanly in temp
            anchor_obj = json.loads((canon_dir / 'PROVENANCE_ANCHOR.json').read_text(encoding='utf-8'))
            anchor_obj['canonical_db_path'] = str(tmp_db.resolve())
            anchor_bytes = (json.dumps(anchor_obj, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
            tmp_anchor.write_bytes(anchor_bytes)
            tmp_anchor_sha = hashlib.sha256(anchor_bytes).hexdigest()

            c = sqlite3.connect(str(tmp_db))
            try:
                c.execute('UPDATE provenance_meta SET canonical_db_path=? WHERE id=1;', (str(tmp_db.resolve()),))
                c.commit()
            finally:
                c.close()

            tmp_auth = tmp / 'authority.db'
            shutil.copyfile(
                r'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS\live_r05_1_pilot_02\authority.db',
                tmp_auth,
            )

            store = ProvenanceStoreV3(tmp_anchor, expected_anchor_sha256=tmp_anchor_sha)
            rec = store.reconcile_from_r04_authority('AB84D-R05-1-INTEGRATED-PILOT-R02', tmp_auth)
            self.assertEqual(rec['state'], 'HALTED')
            self.assertEqual(rec['reason'], 'R04_NON_COMPLETE_STATUS:HALT_RECONCILE_REQUIRED')
            self.assertFalse(rec['idempotent_replay'])

            # Verify disposable handoff_sessions row transitioned EXECUTING -> HALTED
            c2 = sqlite3.connect(f'file:{tmp_db.as_posix()}?mode=ro', uri=True)
            try:
                row = c2.execute("SELECT state, reason FROM handoff_sessions WHERE task_id='AB84D-R05-1-INTEGRATED-PILOT-R02';").fetchone()
            finally:
                c2.close()
            self.assertEqual(row, ('HALTED', 'R04_NON_COMPLETE_STATUS:HALT_RECONCILE_REQUIRED'))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_08_r05_2_manifest_consistency_ps1_ast_and_r05_1_immutability(self):
        # Verify R05.2 extracted manifest 262/262
        self.assertEqual(verify_extracted_candidate_manifest(R05_2_DIR, R05_2_MANIFEST_SHA), R05_2_MANIFEST_SHA)
        # Verify R05.1 untouched 262/262
        self.assertEqual(verify_extracted_candidate_manifest(R05_1_DIR, R05_1_MANIFEST_SHA), R05_1_MANIFEST_SHA)

        ps1 = ORCH_R05_2_DIR / 'run_r05_2_pilot_foreground.ps1'
        txt = ps1.read_text(encoding='utf-8')
        self.assertIn(R05_2_MANIFEST_SHA, txt)
        self.assertNotIn(R05_1_MANIFEST_SHA, txt)
        self.assertIn('UNRECONCILED_ACTIVE_HANDOFF_PRESENT', txt)

        cmd = (
            f"$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}; "
            f"Write-Output 'PS1_R052_AST_OK'"
        )
        proc = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd], capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('PS1_R052_AST_OK', proc.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
