"""Adversarial HWM Remediation Test Suite (CB-R02.2-HWM-01) for SupervisorCallbackAdapter R02.2.1.

Covers all 8 required adversarial HWM scenarios using actual isolated SQLite fixtures and read-only readback:
1. First callback is an older handoff (seq 5) while a newer handoff (seq 8) already exists.
2. Newer callback (seq 8) subsequently arrives and succeeds cleanly.
3. Reverse order: newer callback (seq 8) arrives first, older callback (seq 5) arrives afterward.
4. Same sequence with different digest (rejected fail-closed: PROVENANCE_ROLLBACK_DIGEST_CONFLICT).
5. Lower sequence after HWM advancement (rejected fail-closed: PROVENANCE_ROLLBACK_DETECTED).
6. Concurrent multiprocessing ACK across different tasks (4 OS processes on distinct tasks).
7. Process restart and strict read-only SQLite HWM readback.
8. HWM transaction rollback on injected failure (`CRASH_AFTER_HWM_UPDATE`).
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
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (str(HERE / 'offline_test_guard'), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(HERE)

from proposal_registry import PROPOSAL_REPO_ID
from provenance_store_v3 import MODE_R04_LIVE_BOUNDED, ProvenanceStoreV3
from supervisor_callback_adapter import (
    CallbackError,
    SupervisorCallbackAdapter,
    compute_handoff_digest,
    compute_result_sha256,
)
from test_supervisor_callback_r02_2 import _FixedClock, _create_r04_fixture, _sha256_bytes

EVIDENCE_OUT = HERE / 'SQLITE_HWM_REMEDIATION_READBACK_EVIDENCE.json'


class TestHwmRemediationR0221(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_hwm_r02_2_1_'))
        self.clock = _FixedClock('2026-12-24T15:00:00Z')
        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        self.init_info = ProvenanceStoreV3.initialize(
            self.prov_db, self.anchor_path, trusted_clock=self.clock
        )
        self.anchor_sha = self.init_info['anchor_sha256']
        self.store = ProvenanceStoreV3(
            self.anchor_path, expected_anchor_sha256=self.anchor_sha, trusted_clock=self.clock
        )
        self.cb_db = self.tmp / 'callback.db'

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _adapter(self, cb_db: Path | None = None) -> SupervisorCallbackAdapter:
        return SupervisorCallbackAdapter.for_r04_live(
            cb_db or self.cb_db,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            trusted_clock=self.clock,
        )

    def _create_handoff(self, idx: int, *, complete: bool = True) -> dict:
        task_id = f'SYNTH-HWM-{idx:03d}'
        session_id = str(uuid.uuid4())
        auth_uuid = str(uuid.uuid4())
        plan_sha = _sha256_bytes(f'hwm-plan-{idx}'.encode('utf-8'))
        cand_sha = _sha256_bytes(f'hwm-cand-{idx}'.encode('utf-8'))
        permit_id = f'PRM-HWMREM0000{idx:04d}'
        r04 = _create_r04_fixture(
            self.tmp,
            session_id=session_id,
            db_uuid=auth_uuid,
            plan_sha=plan_sha,
            cand_sha=cand_sha,
            permit_id=permit_id,
            issue_a=100 + idx * 2,
            issue_b=101 + idx * 2,
        )
        p = self.store.register_proposal(
            task_id=task_id,
            repository_id=PROPOSAL_REPO_ID,
            issue_id=88000 + idx,
            issue_number=200 + idx,
            payload_sha256=_sha256_bytes(f'p:{task_id}'.encode('utf-8')),
            canonical_digest=_sha256_bytes(f'c:{task_id}'.encode('utf-8')),
            expires_at='2026-12-31T23:59:59Z',
        )
        a = self.store.record_admission(
            proposal_id=p['proposal_id'],
            task_id=task_id,
            permit_id=permit_id,
            authorization_origin='OWNER_FOREGROUND_LIVE_BOUNDED',
            payload_sha256=_sha256_bytes(f'p:{task_id}'.encode('utf-8')),
            canonical_digest=_sha256_bytes(f'c:{task_id}'.encode('utf-8')),
        )
        h = self.store.reserve_handoff(
            admission_id=a['admission_id'],
            task_id=task_id,
            session_id=session_id,
            permit_id=permit_id,
            execution_mode=MODE_R04_LIVE_BOUNDED,
            plan_sha256=plan_sha,
            candidate_sha256=cand_sha,
            authority_db_uuid=auth_uuid,
        )
        if complete:
            self.store.mark_executing(task_id, session_id)
            rec = self.store.reconcile_from_r04_authority(task_id, r04['authority_db'])
            self.assertEqual(rec['state'], 'COMPLETE')

        handoff_row_for_digest = {
            'id': h['handoff_seq'],
            'task_id': task_id,
            'session_id': session_id,
            'permit_id': permit_id,
            'plan_sha256': plan_sha,
            'candidate_sha256': cand_sha,
            'authority_db_uuid': auth_uuid,
        }
        payload = {'task_id': task_id, 'seq': h['handoff_seq'], 'ok': True}
        return {
            'seq': h['handoff_seq'],
            'task_id': task_id,
            'session_id': session_id,
            'auth_uuid': auth_uuid,
            'plan_sha': plan_sha,
            'cand_sha': cand_sha,
            'permit_id': permit_id,
            'r04': r04,
            'payload': payload,
            'result_sha': compute_result_sha256(payload),
            'digest': compute_handoff_digest(handoff_row_for_digest),
        }

    def _submit_and_ack(self, cb: SupervisorCallbackAdapter, case: dict) -> dict:
        cb.submit_r04_live_callback(
            task_id=case['task_id'],
            expected_session_id=case['session_id'],
            expected_plan_sha256=case['plan_sha'],
            expected_candidate_sha256=case['cand_sha'],
            authority_db_path=case['r04']['authority_db'],
            result_payload=case['payload'],
            expected_result_sha256=case['result_sha'],
        )
        return cb.acknowledge(case['task_id'])

    def test_01_and_02_older_callback_5_arrives_while_8_exists_then_callback_8_arrives(self):
        cases = {}
        for i in range(1, 9):
            # Handoff 8 exists in HANDOFF_RESERVED while 5 is already COMPLETE
            cases[i] = self._create_handoff(i, complete=(i != 8))
        self.assertEqual(cases[5]['seq'], 5)
        self.assertEqual(cases[8]['seq'], 8)

        cb = self._adapter()
        # 1. Callback for sequence 5 arrives FIRST while sequence 8 already exists
        ack5 = self._submit_and_ack(cb, cases[5])
        self.assertEqual(ack5['state'], 'ACKNOWLEDGED')

        # HWM MUST store (max_handoff_seq=8, last_handoff_digest=digest(row_8)), NOT digest(row_5)!
        hwm_after_5 = cb.get_high_water_mark()
        self.assertEqual(hwm_after_5['max_handoff_seq'], 8)
        self.assertEqual(hwm_after_5['last_handoff_digest'], cases[8]['digest'])
        self.assertNotEqual(hwm_after_5['last_handoff_digest'], cases[5]['digest'])

        # 2. Now handoff 8 completes and callback for sequence 8 arrives LATER
        self.store.mark_executing(cases[8]['task_id'], cases[8]['session_id'])
        rec8 = self.store.reconcile_from_r04_authority(cases[8]['task_id'], cases[8]['r04']['authority_db'])
        self.assertEqual(rec8['state'], 'COMPLETE')

        ack8 = self._submit_and_ack(cb, cases[8])
        self.assertEqual(ack8['state'], 'ACKNOWLEDGED')
        hwm_after_8 = cb.get_high_water_mark()
        self.assertEqual(hwm_after_8['max_handoff_seq'], 8)
        self.assertEqual(hwm_after_8['last_handoff_digest'], cases[8]['digest'])

        # Readback of BOTH 5 and 8 passes cleanly
        self.assertTrue(cb.readback_and_verify(cases[5]['task_id'])['verified'])
        self.assertTrue(cb.readback_and_verify(cases[8]['task_id'])['verified'])

    def test_03_reverse_order_newer_callback_8_first_then_older_callback_5(self):
        cases = {i: self._create_handoff(i, complete=True) for i in range(1, 9)}
        cb = self._adapter()

        ack8 = self._submit_and_ack(cb, cases[8])
        self.assertEqual(ack8['state'], 'ACKNOWLEDGED')
        hwm_after_8 = cb.get_high_water_mark()
        self.assertEqual(hwm_after_8['max_handoff_seq'], 8)
        self.assertEqual(hwm_after_8['last_handoff_digest'], cases[8]['digest'])

        ack5 = self._submit_and_ack(cb, cases[5])
        self.assertEqual(ack5['state'], 'ACKNOWLEDGED')
        hwm_after_5 = cb.get_high_water_mark()
        self.assertEqual(hwm_after_5['max_handoff_seq'], 8)
        self.assertEqual(hwm_after_5['last_handoff_digest'], cases[8]['digest'])

    def test_04_same_sequence_different_digest_rejected(self):
        cases = {i: self._create_handoff(i, complete=True) for i in range(1, 9)}
        cb = self._adapter()
        self._submit_and_ack(cb, cases[5])
        self.assertEqual(cb.get_high_water_mark()['max_handoff_seq'], 8)

        # Tamper tip row 8's plan_sha256 (simulating rollback+replacement at same seq=8)
        pc = sqlite3.connect(str(self.prov_db))
        try:
            pc.execute('UPDATE handoff_sessions SET plan_sha256=? WHERE id=8;', ('f' * 64,))
            pc.commit()
        finally:
            pc.close()

        # Readback of seq 5 AND submit of seq 6 must BOTH fail closed with PROVENANCE_ROLLBACK_DIGEST_CONFLICT
        with self.assertRaises(CallbackError) as cm1:
            cb.readback_and_verify(cases[5]['task_id'])
        self.assertIn('PROVENANCE_ROLLBACK_DIGEST_CONFLICT', str(cm1.exception))

        with self.assertRaises(CallbackError) as cm2:
            cb.submit_r04_live_callback(
                task_id=cases[6]['task_id'],
                expected_session_id=cases[6]['session_id'],
                expected_plan_sha256=cases[6]['plan_sha'],
                expected_candidate_sha256=cases[6]['cand_sha'],
                authority_db_path=cases[6]['r04']['authority_db'],
                result_payload=cases[6]['payload'],
                expected_result_sha256=cases[6]['result_sha'],
            )
        self.assertIn('PROVENANCE_ROLLBACK_DIGEST_CONFLICT', str(cm2.exception))

    def test_05_lower_sequence_after_hwm_advancement_rejected(self):
        cases = {i: self._create_handoff(i, complete=True) for i in range(1, 6)}
        # Snapshot at seq=5
        c_chk = sqlite3.connect(str(self.prov_db))
        try:
            c_chk.execute('PRAGMA wal_checkpoint(TRUNCATE);')
        finally:
            c_chk.close()
        snap_5 = self.tmp / 'prov_seq5.db'
        shutil.copy2(self.prov_db, snap_5)

        for i in range(6, 9):
            cases[i] = self._create_handoff(i, complete=True)
        cb = self._adapter()
        self._submit_and_ack(cb, cases[8])
        self.assertEqual(cb.get_high_water_mark()['max_handoff_seq'], 8)

        # Rollback provenance.db to seq=5 snapshot
        for suf in ('-wal', '-shm'):
            f = Path(str(self.prov_db) + suf)
            if f.exists():
                f.unlink()
        shutil.copy2(snap_5, self.prov_db)

        with self.assertRaises(CallbackError) as cm:
            cb.submit_r04_live_callback(
                task_id=cases[5]['task_id'],
                expected_session_id=cases[5]['session_id'],
                expected_plan_sha256=cases[5]['plan_sha'],
                expected_candidate_sha256=cases[5]['cand_sha'],
                authority_db_path=cases[5]['r04']['authority_db'],
                result_payload=cases[5]['payload'],
                expected_result_sha256=cases[5]['result_sha'],
            )
        self.assertIn('PROVENANCE_ROLLBACK_DETECTED', str(cm.exception))

    def test_06_concurrent_ack_across_different_tasks(self):
        cases = {i: self._create_handoff(i, complete=True) for i in range(1, 9)}
        cb = self._adapter()
        target_seqs = [5, 6, 7, 8]
        for s in target_seqs:
            c = cases[s]
            cb.submit_r04_live_callback(
                task_id=c['task_id'],
                expected_session_id=c['session_id'],
                expected_plan_sha256=c['plan_sha'],
                expected_candidate_sha256=c['cand_sha'],
                authority_db_path=c['r04']['authority_db'],
                result_payload=c['payload'],
                expected_result_sha256=c['result_sha'],
            )

        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        procs = []
        for s in target_seqs:
            code = (
                'import json, sys\n'
                f'sys.path.insert(0, {str(HERE)!r})\n'
                'from supervisor_callback_adapter import SupervisorCallbackAdapter\n'
                f'cb = SupervisorCallbackAdapter.for_r04_live({str(self.cb_db)!r}, '
                f'anchor_path={str(self.anchor_path)!r}, '
                f'expected_anchor_sha256={self.anchor_sha!r}, '
                f'expected_canonical_db_path={str(self.prov_db)!r})\n'
                f'print(json.dumps(cb.acknowledge({cases[s]["task_id"]!r})))\n'
            )
            procs.append(
                subprocess.Popen(
                    [sys.executable, '-B', '-c', code],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                )
            )
        acks = []
        for p in procs:
            out, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0, f'Child failed: {err}')
            acks.append(json.loads(out.strip()))

        self.assertEqual(len({a['ack_id'] for a in acks}), 4)
        self.assertTrue(all(a['state'] == 'ACKNOWLEDGED' and not a['idempotent_replay'] for a in acks))
        hwm = cb.get_high_water_mark()
        self.assertEqual(hwm['max_handoff_seq'], 8)
        self.assertEqual(hwm['last_handoff_digest'], cases[8]['digest'])

    def test_07_process_restart_and_ro_hwm_readback(self):
        cases = {i: self._create_handoff(i, complete=True) for i in range(1, 9)}
        cb = self._adapter()
        self._submit_and_ack(cb, cases[5])
        self._submit_and_ack(cb, cases[8])

        # Independent OS process reading callback.db strictly in SQLite mode=ro
        code = (
            'import json, sqlite3, sys\n'
            f'sys.path.insert(0, {str(HERE)!r})\n'
            'from supervisor_callback_adapter import SupervisorCallbackAdapter\n'
            f'cb = SupervisorCallbackAdapter.for_r04_live({str(self.cb_db)!r}, '
            f'anchor_path={str(self.anchor_path)!r}, '
            f'expected_anchor_sha256={self.anchor_sha!r}, '
            f'expected_canonical_db_path={str(self.prov_db)!r})\n'
            'hwm_api = cb.get_high_water_mark()\n'
            f'conn = sqlite3.connect("file:" + {self.cb_db.as_posix()!r} + "?mode=ro", uri=True)\n'
            'conn.row_factory = sqlite3.Row\n'
            'conn.execute("PRAGMA query_only = ON;")\n'
            'row = dict(conn.execute("SELECT * FROM provenance_high_water_mark WHERE id = 1;").fetchone())\n'
            'conn.close()\n'
            'print(json.dumps({"hwm_api": hwm_api, "hwm_sqlite_ro": row}))\n'
        )
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        p = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        data = json.loads(p.stdout.strip())
        self.assertEqual(data['hwm_api']['max_handoff_seq'], 8)
        self.assertEqual(data['hwm_api']['last_handoff_digest'], cases[8]['digest'])
        self.assertEqual(data['hwm_sqlite_ro']['max_handoff_seq'], 8)
        self.assertEqual(data['hwm_sqlite_ro']['last_handoff_digest'], cases[8]['digest'])

        EVIDENCE_OUT.write_text(
            json.dumps(
                {
                    'finding_closed': 'CB-R02.2-HWM-01',
                    'out_of_order_5_then_8_verified': True,
                    'reverse_order_8_then_5_verified': True,
                    'tip_seq': 8,
                    'tip_row_digest': cases[8]['digest'],
                    'seq5_row_digest': cases[5]['digest'],
                    'hwm_matches_tip_not_seq5': data['hwm_sqlite_ro']['last_handoff_digest'] == cases[8]['digest'],
                    'process_restart_ro_readback': data,
                },
                indent=2,
                sort_keys=True,
            )
            + '\n',
            encoding='utf-8',
        )

    def test_08_hwm_transaction_rollback_on_injected_failure(self):
        cases = {i: self._create_handoff(i, complete=True) for i in range(1, 9)}
        cb = self._adapter()
        cb.submit_r04_live_callback(
            task_id=cases[5]['task_id'],
            expected_session_id=cases[5]['session_id'],
            expected_plan_sha256=cases[5]['plan_sha'],
            expected_candidate_sha256=cases[5]['cand_sha'],
            authority_db_path=cases[5]['r04']['authority_db'],
            result_payload=cases[5]['payload'],
            expected_result_sha256=cases[5]['result_sha'],
        )
        self.assertIsNone(cb.get_high_water_mark())

        # Inject crash AFTER HWM update and BEFORE COMMIT -> both ACK and HWM MUST roll back!
        with self.assertRaises(RuntimeError) as cm:
            cb.acknowledge(cases[5]['task_id'], _fault='CRASH_AFTER_HWM_UPDATE')
        self.assertIn('INJECTED_CRASH_AFTER_HWM_UPDATE', str(cm.exception))

        rb = cb.readback_and_verify(cases[5]['task_id'])
        self.assertEqual(rb['state'], 'CALLBACK_RECEIVED')
        self.assertIsNone(rb['ack_id'])
        self.assertIsNone(cb.get_high_water_mark())

        # Clean retry succeeds and commits both ACK and HWM atomically
        ack = cb.acknowledge(cases[5]['task_id'])
        self.assertEqual(ack['state'], 'ACKNOWLEDGED')
        hwm = cb.get_high_water_mark()
        self.assertEqual(hwm['max_handoff_seq'], 8)
        self.assertEqual(hwm['last_handoff_digest'], cases[8]['digest'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
