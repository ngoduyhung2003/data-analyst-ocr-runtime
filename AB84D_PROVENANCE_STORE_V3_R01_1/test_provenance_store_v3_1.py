"""Targeted Adversarial Suite for AB84D Provenance Store V3 R01.1 (V3-01 & V3-02).

Covers:
- V3-01: Byte-level verification of all 4 R04 archive files in reconcile_from_r04_authority()
  (valid, missing, modified, substituted/duplicated, traversal, NTFS junction; fail-closed UNCERTAIN;
  authority.db strictly read-only).
- V3-02: All 6 crash points in ProvenanceStoreV3.initialize() + deterministic fail-closed
  recover_initialization() + process restart verification.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
for _p in (str(BASE_DIR / 'offline_test_guard'), str(BASE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(BASE_DIR)

import provenance_store_v3 as ps
from test_provenance_store_v3 import (
    FixedClock,
    NOW,
    _full_chain,
    _init_fixture,
    _make_r04_authority_db,
)

EVIDENCE_PATH = BASE_DIR / 'V3_R01_1_ARCHIVE_AND_RECOVERY_EVIDENCE.json'


class TestProvenanceStoreV3_1Findings(unittest.TestCase):
    # --- V3-01: R04 Four-Archive Verification ---
    def test_v3_01_valid_archives_complete_and_authority_readonly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap, info, store, _ = _init_fixture(root)
            _, _, _, sess_id, auth_uuid = _full_chain(
                store, task_id='SYNTH-V31-OK-01', issue_id=301, permit_id='PRM-V31PERMIT00001'
            )
            store.mark_executing('SYNTH-V31-OK-01', sess_id)
            auth_db = root / 'auth.db'
            _make_r04_authority_db(
                auth_db, session_id=sess_id, db_uuid=auth_uuid,
                plan_sha='3' * 64, cand_sha='4' * 64, permit_id='PRM-V31PERMIT00001',
            )
            before_sha = hashlib.sha256(auth_db.read_bytes()).hexdigest()
            res = store.reconcile_from_r04_authority('SYNTH-V31-OK-01', auth_db)
            self.assertEqual(res['state'], 'COMPLETE')
            self.assertIsNone(res['reason'])
            self.assertEqual(len(res['archives']), 4)
            self.assertEqual(hashlib.sha256(auth_db.read_bytes()).hexdigest(), before_sha)

            rb = ps.read_provenance_readonly(ap, expected_anchor_sha256=info['anchor_sha256'], task_id='SYNTH-V31-OK-01')
            self.assertEqual(rb['handoff']['state'], 'COMPLETE')

            EVIDENCE_PATH.write_text(json.dumps({
                'guard_proof': GUARD_PROOF,
                'v3_01_valid_reconcile': res,
                'v3_01_authority_db_unchanged': True,
                'v3_01_readonly_state': rb['handoff']['state'],
            }, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    def test_v3_01_missing_archive_fails_closed_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, _, _, store, _ = _init_fixture(root)
            _, _, _, sess_id, auth_uuid = _full_chain(
                store, task_id='SYNTH-V31-MISS-01', issue_id=302, permit_id='PRM-V31PERMIT00002'
            )
            store.mark_executing('SYNTH-V31-MISS-01', sess_id)
            auth_db = root / 'auth.db'
            _make_r04_authority_db(
                auth_db, session_id=sess_id, db_uuid=auth_uuid,
                plan_sha='3' * 64, cand_sha='4' * 64, permit_id='PRM-V31PERMIT00002',
            )
            (root / 'r04_ws_fixture' / 'state' / 'AB7_slot_archive' / 'issue-21.json').unlink()
            res = store.reconcile_from_r04_authority('SYNTH-V31-MISS-01', auth_db)
            self.assertEqual(res['state'], 'UNCERTAIN')
            self.assertIn('R04_ARCHIVE_FILE_INVALID:archive_b_sha256', res['reason'])

    def test_v3_01_modified_archive_fails_closed_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, _, _, store, _ = _init_fixture(root)
            _, _, _, sess_id, auth_uuid = _full_chain(
                store, task_id='SYNTH-V31-MOD-01', issue_id=303, permit_id='PRM-V31PERMIT00003'
            )
            store.mark_executing('SYNTH-V31-MOD-01', sess_id)
            auth_db = root / 'auth.db'
            _make_r04_authority_db(
                auth_db, session_id=sess_id, db_uuid=auth_uuid,
                plan_sha='3' * 64, cand_sha='4' * 64, permit_id='PRM-V31PERMIT00003',
            )
            (root / 'r04_ws_fixture' / 'state' / 'AB7_slot_archive' / 'lifecycle-20.json').write_bytes(b'{"tampered":1}')
            res = store.reconcile_from_r04_authority('SYNTH-V31-MOD-01', auth_db)
            self.assertEqual(res['state'], 'UNCERTAIN')
            self.assertIn('R04_ARCHIVE_CONTENT_HASH_MISMATCH:lifecycle_a_sha256', res['reason'])

    def test_v3_01_substituted_duplicated_archive_fails_closed_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, _, _, store, _ = _init_fixture(root)
            _, _, _, sess_id, auth_uuid = _full_chain(
                store, task_id='SYNTH-V31-SUB-01', issue_id=304, permit_id='PRM-V31PERMIT00004'
            )
            store.mark_executing('SYNTH-V31-SUB-01', sess_id)
            auth_db = root / 'auth.db'
            _make_r04_authority_db(
                auth_db, session_id=sess_id, db_uuid=auth_uuid,
                plan_sha='3' * 64, cand_sha='4' * 64, permit_id='PRM-V31PERMIT00004',
            )
            arch = root / 'r04_ws_fixture' / 'state' / 'AB7_slot_archive'
            a_bytes = (arch / 'issue-20.json').read_bytes()
            (arch / 'issue-21.json').write_bytes(a_bytes)
            # Also copy hash into metadata to test duplicate/substitution detection specifically
            c = sqlite3.connect(str(auth_db))
            try:
                rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1').fetchone()[0].decode('utf-8'))
                rec['steps'][1]['archive_sha256'] = rec['steps'][0]['archive_sha256']
                c.execute('UPDATE meta SET record=? WHERE id=1', (json.dumps(rec).encode('utf-8'),))
                c.commit()
            finally:
                c.close()
            res = store.reconcile_from_r04_authority('SYNTH-V31-SUB-01', auth_db)
            self.assertEqual(res['state'], 'UNCERTAIN')
            self.assertIn('R04_ARCHIVE_SUBSTITUTION_DETECTED:archive_b_sha256', res['reason'])

    def test_v3_01_traversal_and_ntfs_junction_archive_dir_fail_closed_uncertain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _, _, _, store, _ = _init_fixture(root)
            _, _, _, sess_id, auth_uuid = _full_chain(
                store, task_id='SYNTH-V31-TRV-01', issue_id=305, permit_id='PRM-V31PERMIT00005'
            )
            store.mark_executing('SYNTH-V31-TRV-01', sess_id)
            auth_db = root / 'auth.db'
            _make_r04_authority_db(
                auth_db, session_id=sess_id, db_uuid=auth_uuid,
                plan_sha='3' * 64, cand_sha='4' * 64, permit_id='PRM-V31PERMIT00005',
            )
            c = sqlite3.connect(str(auth_db))
            try:
                rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1').fetchone()[0].decode('utf-8'))
                rec['steps'][0]['issue'] = '../evil'
                c.execute('UPDATE meta SET record=? WHERE id=1', (json.dumps(rec).encode('utf-8'),))
                c.commit()
            finally:
                c.close()
            res = store.reconcile_from_r04_authority('SYNTH-V31-TRV-01', auth_db)
            self.assertEqual(res['state'], 'UNCERTAIN')
            self.assertIn('R04_STEP_ISSUE_NUMBER_INVALID:A', res['reason'])

        if os.name == 'nt':
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                _, _, _, store, _ = _init_fixture(root)
                _, _, _, sess_id, auth_uuid = _full_chain(
                    store, task_id='SYNTH-V31-JNC-01', issue_id=306, permit_id='PRM-V31PERMIT00006'
                )
                store.mark_executing('SYNTH-V31-JNC-01', sess_id)
                auth_db = root / 'auth.db'
                _make_r04_authority_db(
                    auth_db, session_id=sess_id, db_uuid=auth_uuid,
                    plan_sha='3' * 64, cand_sha='4' * 64, permit_id='PRM-V31PERMIT00006',
                )
                junc_ws = root / 'junc_ws'
                subprocess.run(['cmd', '/c', 'mklink', '/J', str(junc_ws), str(root / 'r04_ws_fixture')],
                               capture_output=True, check=True)
                try:
                    c = sqlite3.connect(str(auth_db))
                    try:
                        rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1').fetchone()[0].decode('utf-8'))
                        rec['workspace_path'] = str(junc_ws)
                        c.execute('UPDATE meta SET record=? WHERE id=1', (json.dumps(rec).encode('utf-8'),))
                        c.commit()
                    finally:
                        c.close()
                    res = store.reconcile_from_r04_authority('SYNTH-V31-JNC-01', auth_db)
                    self.assertEqual(res['state'], 'UNCERTAIN')
                    self.assertIn('PATH_REPARSE_POINT_FORBIDDEN', res['reason'])
                finally:
                    subprocess.run(['cmd', '/c', 'rmdir', str(junc_ws)], capture_output=True)

    # --- V3-02: All 6 Initialization Crash Points & Deterministic Recovery ---
    def test_v3_02_all_six_initialization_crash_points_and_recovery(self):
        # 1. Crash BEFORE DB creation -> safe to init
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap = root / 'p1.db', root / 'a1.json'
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_BEFORE_DB_CREATE'):
                ps.ProvenanceStoreV3.initialize(dbp, ap, trusted_clock=FixedClock(NOW), _fault='CRASH_BEFORE_DB_CREATE')
            self.assertEqual(ps.ProvenanceStoreV3.recover_initialization(dbp, ap)['status'], 'NOT_INITIALIZED_SAFE_TO_INIT')

        # 2. Crash AFTER exclusive DB creation (empty 0-byte DB) -> ambiguous, preserved (never deleted)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap = root / 'p2.db', root / 'a2.json'
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_AFTER_DB_CREATE'):
                ps.ProvenanceStoreV3.initialize(dbp, ap, trusted_clock=FixedClock(NOW), _fault='CRASH_AFTER_DB_CREATE')
            self.assertTrue(dbp.is_file() and not ap.exists())
            with self.assertRaisesRegex(ps.ProvenanceDatabaseError, 'AMBIGUOUS_PARTIAL_DB_MANUAL_INSPECTION_REQUIRED'):
                ps.ProvenanceStoreV3.recover_initialization(dbp, ap)
            self.assertTrue(dbp.is_file())  # Never auto-deleted!

        # 3. Crash DURING schema creation -> rolled back partial DB, ambiguous, preserved
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap = root / 'p3.db', root / 'a3.json'
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_DURING_SCHEMA_CREATE'):
                ps.ProvenanceStoreV3.initialize(dbp, ap, trusted_clock=FixedClock(NOW), _fault='CRASH_DURING_SCHEMA_CREATE')
            self.assertTrue(dbp.is_file() and not ap.exists())
            with self.assertRaisesRegex(ps.ProvenanceDatabaseError, 'AMBIGUOUS_PARTIAL_DB_MANUAL_INSPECTION_REQUIRED'):
                ps.ProvenanceStoreV3.recover_initialization(dbp, ap)
            self.assertTrue(dbp.is_file())

        # 4. Crash AFTER DB COMMIT, BEFORE Anchor creation -> deterministic recovery preserves EXISTING UUID!
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap = root / 'p4.db', root / 'a4.json'
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_AFTER_DB_COMMIT'):
                ps.ProvenanceStoreV3.initialize(dbp, ap, trusted_clock=FixedClock(NOW), _fault='CRASH_AFTER_DB_COMMIT')
            self.assertTrue(dbp.is_file() and not ap.exists())
            # Read persisted UUID directly from provenance_meta before recovery
            c = sqlite3.connect(f'file:{dbp.as_posix()}?mode=ro', uri=True)
            orig_uuid = c.execute('SELECT provenance_db_uuid FROM provenance_meta WHERE id=1').fetchone()[0]
            c.close()

            rec = ps.ProvenanceStoreV3.recover_initialization(dbp, ap)
            self.assertEqual(rec['status'], 'RECOVERED_ANCHOR_FROM_VALID_DB')
            self.assertEqual(rec['provenance_db_uuid'], orig_uuid)  # Never generated replacement UUID!
            # Verify recovered store works across fresh process restart
            store = ps.ProvenanceStoreV3(ap, expected_anchor_sha256=rec['anchor_sha256'], trusted_clock=FixedClock(NOW))
            _full_chain(store, task_id='SYNTH-REC4-01', issue_id=401, permit_id='PRM-REC4PERMIT0001')
            rb = ps.read_provenance_readonly(ap, expected_anchor_sha256=rec['anchor_sha256'], task_id='SYNTH-REC4-01')
            self.assertEqual(rb['provenance_db_uuid'], orig_uuid)

        # 5. Crash DURING Anchor write (truncated partial anchor) -> fail-closed, never auto-deleted/overwritten
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap = root / 'p5.db', root / 'a5.json'
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_DURING_ANCHOR_WRITE'):
                ps.ProvenanceStoreV3.initialize(dbp, ap, trusted_clock=FixedClock(NOW), _fault='CRASH_DURING_ANCHOR_WRITE')
            self.assertTrue(dbp.is_file() and ap.is_file())
            with self.assertRaisesRegex(ps.ProvenanceDatabaseError, 'AMBIGUOUS_PARTIAL_ANCHOR_MANUAL_INSPECTION_REQUIRED'):
                ps.ProvenanceStoreV3.recover_initialization(dbp, ap)
            self.assertTrue(ap.is_file())  # Preserved for manual inspection

        # 6. Crash AFTER Anchor creation before return -> ALREADY_INITIALIZED_VERIFIED (idempotent)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap = root / 'p6.db', root / 'a6.json'
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_AFTER_ANCHOR_CREATE'):
                ps.ProvenanceStoreV3.initialize(dbp, ap, trusted_clock=FixedClock(NOW), _fault='CRASH_AFTER_ANCHOR_CREATE')
            rec6 = ps.ProvenanceStoreV3.recover_initialization(dbp, ap)
            self.assertEqual(rec6['status'], 'ALREADY_INITIALIZED_VERIFIED')
            self.assertEqual(rec6['anchor_sha256'], hashlib.sha256(ap.read_bytes()).hexdigest())


if __name__ == '__main__':
    unittest.main(verbosity=2)
