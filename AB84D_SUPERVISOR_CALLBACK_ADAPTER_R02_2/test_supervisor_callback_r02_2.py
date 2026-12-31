"""Comprehensive offline regression & adversarial test suite for SupervisorCallbackAdapter R02.2 (Schema v2.2).

Covers:
- SANDBOX_MOCKED vs R04_LIVE_BOUNDED two-mode separation.
- Provenance Store V3 R01.1 canonical integration (read_provenance_readonly, mode=ro, PRAGMA query_only=ON).
- CB-R02-01 / V3-01: Four-archive byte-level verification (valid, missing, modified).
- CB-R02.02A: Three-way Permit ID consistency (R04 authority.db == Admission == Handoff) + missing permit.
- CB-R02.02B: Provenance DB source authenticity (pinned Anchor SHA-256, provenance_db_uuid, canonical path).
- High-Water Mark (`provenance_high_water_mark`): monotonic advance, rollback detection, UUID/Anchor conflict.
- CB-01: Multiprocessing concurrent ACK (6 OS processes -> 1 ack_id, 1 terminal journal event, atomic HWM).
- Crash recovery: before persist, during persist, after persist, before ACK, and process restart.
- Duplicate TASK_ID, cross-mode replay, silent migration from v1.0/v2.0/v2.1, read-only byte preservation,
  and offline guard enforcement.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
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
    CALLBACK_DOMAIN,
    CALLBACK_SCHEMA_VERSION,
    MODE_SANDBOX_MOCKED,
    R04_LIVE_AUTH_ORIGIN,
    CallbackDatabaseError,
    CallbackError,
    SupervisorCallbackAdapter,
    compute_result_sha256,
)
from test_supervisor_callback_r01 import _setup_completed_handoff

EVIDENCE_OUT = HERE / 'SQLITE_R02_2_READBACK_EVIDENCE.json'


class _FixedClock:
    def __init__(self, ts: str = '2026-12-24T12:00:00Z'):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_r04_fixture(
    root: Path,
    *,
    session_id: str,
    db_uuid: str,
    plan_sha: str,
    cand_sha: str,
    permit_id: str,
    issue_a: int = 20,
    issue_b: int = 21,
    status: str = 'COMPLETE',
    write_archives: bool = True,
) -> dict[str, Path | str | dict[str, str]]:
    ws = root / f'r04_ws_{session_id[:8]}'
    arch_dir = ws / 'state' / 'AB7_slot_archive'
    arch_dir.mkdir(parents=True, exist_ok=True)

    f_a = arch_dir / f'issue-{issue_a}.json'
    f_la = arch_dir / f'lifecycle-{issue_a}.json'
    f_b = arch_dir / f'issue-{issue_b}.json'
    f_lb = arch_dir / f'lifecycle-{issue_b}.json'

    b_a = json.dumps({'step': 'A', 'issue': issue_a, 'session': session_id, 'kind': 'issue'}).encode('utf-8')
    b_la = json.dumps({'step': 'A', 'issue': issue_a, 'session': session_id, 'kind': 'lifecycle'}).encode('utf-8')
    b_b = json.dumps({'step': 'B', 'issue': issue_b, 'session': session_id, 'kind': 'issue'}).encode('utf-8')
    b_lb = json.dumps({'step': 'B', 'issue': issue_b, 'session': session_id, 'kind': 'lifecycle'}).encode('utf-8')

    if write_archives:
        f_a.write_bytes(b_a)
        f_la.write_bytes(b_la)
        f_b.write_bytes(b_b)
        f_lb.write_bytes(b_lb)

    record = {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'status': status,
        'active_reservation': None,
        'workspace_path': str(ws),
        'permit': {
            'mode': 'LIVE_BOUNDED',
            'live_authorized': True,
            'permit_id': permit_id,
            'session_id': session_id,
            'authority_db_uuid': db_uuid,
            'plan_sha256': plan_sha,
            'candidate_sha256': cand_sha,
            'consent_proof_sha256': _sha256_bytes(f'consent:{permit_id}:{session_id}'.encode('utf-8')),
        },
        'steps': [
            {
                'step': 'A',
                'issue': issue_a,
                'phase': 'RELEASED',
                'archive_sha256': _sha256_bytes(b_a),
                'lifecycle_archive_sha256': _sha256_bytes(b_la),
                'dispatch_confirmed_at': '2026-12-24T12:01:00Z',
            },
            {
                'step': 'B',
                'issue': issue_b,
                'phase': 'RELEASED',
                'archive_sha256': _sha256_bytes(b_b),
                'lifecycle_archive_sha256': _sha256_bytes(b_lb),
                'dispatch_confirmed_at': '2026-12-24T12:02:00Z',
            },
        ],
        'history': [
            {'step': 'A', 'to': 'RESERVED'},
            {'step': 'A', 'to': 'RELEASED'},
            {'step': 'B', 'to': 'RESERVED'},
            {'step': 'B', 'to': 'RELEASED'},
        ],
    }

    auth_db = ws / 'authority.db'
    conn = sqlite3.connect(str(auth_db))
    try:
        conn.execute('CREATE TABLE meta (id INTEGER PRIMARY KEY, record TEXT NOT NULL);')
        conn.execute('INSERT INTO meta (id, record) VALUES (1, ?);', (json.dumps(record),))
        conn.commit()
    finally:
        conn.close()

    return {
        'workspace': ws,
        'authority_db': auth_db,
        'archive_files': {'A': f_a, 'LA': f_la, 'B': f_b, 'LB': f_lb},
        'record': record,
    }


def _populate_v3_task(
    store: ProvenanceStoreV3,
    *,
    task_id: str,
    issue_id: int,
    issue_number: int,
    permit_id: str,
    session_id: str,
    plan_sha: str,
    cand_sha: str,
    auth_db_uuid: str,
    auth_db_path: Path,
) -> dict[str, str]:
    payload_sha = _sha256_bytes(f'payload:{task_id}'.encode('utf-8'))
    canon_dig = _sha256_bytes(f'canon:{task_id}'.encode('utf-8'))
    p = store.register_proposal(
        task_id=task_id,
        repository_id=PROPOSAL_REPO_ID,
        issue_id=issue_id,
        issue_number=issue_number,
        payload_sha256=payload_sha,
        canonical_digest=canon_dig,
        expires_at='2026-12-31T23:59:59Z',
    )
    a = store.record_admission(
        proposal_id=p['proposal_id'],
        task_id=task_id,
        permit_id=permit_id,
        authorization_origin='OWNER_FOREGROUND_LIVE_BOUNDED',
        payload_sha256=payload_sha,
        canonical_digest=canon_dig,
    )
    h = store.reserve_handoff(
        admission_id=a['admission_id'],
        task_id=task_id,
        session_id=session_id,
        permit_id=permit_id,
        execution_mode=MODE_R04_LIVE_BOUNDED,
        plan_sha256=plan_sha,
        candidate_sha256=cand_sha,
        authority_db_uuid=auth_db_uuid,
    )
    store.mark_executing(task_id, session_id)
    rec = store.reconcile_from_r04_authority(task_id, auth_db_path)
    assert rec['state'] == 'COMPLETE', f'Expected COMPLETE, got {rec}'
    return {'handoff_seq': str(h['handoff_seq'])}


class TestSupervisorCallbackR022(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_cb_r02_2_'))
        self.clock = _FixedClock('2026-12-24T12:00:00Z')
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

    def _make_live_adapter(self, cb_db: Path | None = None) -> SupervisorCallbackAdapter:
        return SupervisorCallbackAdapter.for_r04_live(
            cb_db or self.cb_db,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            trusted_clock=self.clock,
        )

    def _make_live_case(self, idx: int = 1, permit_id: str | None = None):
        task_id = f'SYNTH-R022-LIVE-{idx:03d}'
        session_id = str(uuid.uuid4())
        auth_uuid = str(uuid.uuid4())
        plan_sha = _sha256_bytes(f'plan-{idx}'.encode('utf-8'))
        cand_sha = _sha256_bytes(f'cand-{idx}'.encode('utf-8'))
        pid = permit_id or f'PRM-R022LIVE0000{idx:02d}'
        r04 = _create_r04_fixture(
            self.tmp,
            session_id=session_id,
            db_uuid=auth_uuid,
            plan_sha=plan_sha,
            cand_sha=cand_sha,
            permit_id=pid,
            issue_a=20 + idx * 2,
            issue_b=21 + idx * 2,
        )
        _populate_v3_task(
            self.store,
            task_id=task_id,
            issue_id=9000 + idx,
            issue_number=100 + idx,
            permit_id=pid,
            session_id=session_id,
            plan_sha=plan_sha,
            cand_sha=cand_sha,
            auth_db_uuid=auth_uuid,
            auth_db_path=r04['authority_db'],
        )
        payload = {'task_id': task_id, 'status': 'COMPLETE', 'seq': idx}
        res_sha = compute_result_sha256(payload)
        return {
            'task_id': task_id,
            'session_id': session_id,
            'auth_uuid': auth_uuid,
            'plan_sha': plan_sha,
            'cand_sha': cand_sha,
            'permit_id': pid,
            'r04': r04,
            'payload': payload,
            'result_sha': res_sha,
        }

    def test_01_valid_sandbox_mocked_mode(self):
        task_id = 'SYNTH-SB-R022-001'
        sb_dir = self.tmp / 'sb'
        sb_dir.mkdir(parents=True, exist_ok=True)
        env = _setup_completed_handoff(
            str(sb_dir), task_id=task_id, issue_id=77101, permit_id='PRM-SBR022000001'
        )
        cb = env['cbk']
        sess = env['session_id']
        payload = env['result_payload']
        res_sha = env['result_sha']
        sub = cb.submit_callback(
            task_id=task_id,
            session_id=sess,
            result_payload=payload,
            expected_result_sha256=res_sha,
        )
        self.assertEqual(sub['execution_mode'], MODE_SANDBOX_MOCKED)
        self.assertEqual(sub['terminal_state'], 'COMPLETE_MOCKED')
        self.assertFalse(sub['live_authorized'])
        self.assertFalse(sub['dispatch_authorized'])
        rb = cb.readback_and_verify(task_id)
        self.assertTrue(rb['verified'])
        ack = cb.acknowledge(task_id)
        self.assertEqual(ack['state'], 'ACKNOWLEDGED')
        self.assertFalse(ack['live_authorized'])
        self.assertIsNone(cb.get_high_water_mark())

    def test_02_valid_r04_live_bounded_with_v3_provenance_and_4_archives_and_ro_preservation(self):
        case = self._make_live_case(1)
        auth_before = _sha256_file(case['r04']['authority_db'])
        prov_before = _sha256_file(self.prov_db)

        cb = self._make_live_adapter()
        sub = cb.submit_r04_live_callback(
            task_id=case['task_id'],
            expected_session_id=case['session_id'],
            expected_plan_sha256=case['plan_sha'],
            expected_candidate_sha256=case['cand_sha'],
            authority_db_path=case['r04']['authority_db'],
            result_payload=case['payload'],
            expected_result_sha256=case['result_sha'],
        )
        self.assertEqual(sub['execution_mode'], MODE_R04_LIVE_BOUNDED)
        self.assertEqual(sub['terminal_state'], 'COMPLETE')
        self.assertEqual(sub['authorization_origin'], R04_LIVE_AUTH_ORIGIN)
        self.assertEqual(sub['provenance_db_uuid'], self.init_info['provenance_db_uuid'])
        self.assertEqual(sub['provenance_anchor_sha256'], self.anchor_sha)
        self.assertEqual(sub['handoff_seq'], 1)
        self.assertTrue(sub['live_authorized'])
        self.assertTrue(sub['dispatch_authorized'])

        rb = cb.readback_and_verify(case['task_id'])
        self.assertTrue(rb['verified'])
        self.assertIsNone(cb.get_high_water_mark())

        ack = cb.acknowledge(case['task_id'])
        self.assertEqual(ack['state'], 'ACKNOWLEDGED')
        self.assertFalse(ack['idempotent_replay'])

        # HWM atomically created with ACK
        hwm = cb.get_high_water_mark()
        self.assertIsNotNone(hwm)
        self.assertEqual(hwm['provenance_db_uuid'], self.init_info['provenance_db_uuid'])
        self.assertEqual(hwm['anchor_sha256'], self.anchor_sha)
        self.assertEqual(hwm['max_handoff_seq'], 1)

        # Idempotent replay returns exact same ack_id without HWM conflict
        ack2 = cb.acknowledge(case['task_id'])
        self.assertTrue(ack2['idempotent_replay'])
        self.assertEqual(ack2['ack_id'], ack['ack_id'])

        # Read-only preservation of authority.db and provenance.db
        self.assertEqual(_sha256_file(case['r04']['authority_db']), auth_before)
        self.assertEqual(_sha256_file(self.prov_db), prov_before)

    def test_03_missing_and_modified_archives_rejected(self):
        case_m = self._make_live_case(10)
        cb = self._make_live_adapter()
        # Missing archive B
        case_m['r04']['archive_files']['B'].unlink()
        with self.assertRaises(CallbackError) as cm:
            cb.submit_r04_live_callback(
                task_id=case_m['task_id'],
                expected_session_id=case_m['session_id'],
                expected_plan_sha256=case_m['plan_sha'],
                expected_candidate_sha256=case_m['cand_sha'],
                authority_db_path=case_m['r04']['authority_db'],
                result_payload=case_m['payload'],
                expected_result_sha256=case_m['result_sha'],
            )
        self.assertIn('R04_ARCHIVE_FILE_MISSING', str(cm.exception))

        # Modified archive LA after valid submit -> readback & ACK both fail closed
        case_t = self._make_live_case(11)
        cb.submit_r04_live_callback(
            task_id=case_t['task_id'],
            expected_session_id=case_t['session_id'],
            expected_plan_sha256=case_t['plan_sha'],
            expected_candidate_sha256=case_t['cand_sha'],
            authority_db_path=case_t['r04']['authority_db'],
            result_payload=case_t['payload'],
            expected_result_sha256=case_t['result_sha'],
        )
        case_t['r04']['archive_files']['LA'].write_bytes(b'{"tampered":true}')
        with self.assertRaises(CallbackError) as cm2:
            cb.readback_and_verify(case_t['task_id'])
        self.assertIn('R04_ARCHIVE_CONTENT_HASH_MISMATCH', str(cm2.exception))
        with self.assertRaises(CallbackError) as cm3:
            cb.acknowledge(case_t['task_id'])
        self.assertIn('R04_ARCHIVE_CONTENT_HASH_MISMATCH', str(cm3.exception))

    def test_04_cb_r02_02a_three_way_permit_mismatch_and_missing(self):
        cb = self._make_live_adapter()

        # 4a: R04 authority.db permit_id != Admission/Handoff permit_id
        case1 = self._make_live_case(20)
        # Tamper authority.db permit_id to a different valid permit
        c = sqlite3.connect(str(case1['r04']['authority_db']))
        try:
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['permit']['permit_id'] = 'PRM-SUBSTITUTED9999'
            c.execute('UPDATE meta SET record=? WHERE id=1;', (json.dumps(rec),))
            c.commit()
        finally:
            c.close()
        with self.assertRaises(CallbackError) as cm1:
            cb.submit_r04_live_callback(
                task_id=case1['task_id'],
                expected_session_id=case1['session_id'],
                expected_plan_sha256=case1['plan_sha'],
                expected_candidate_sha256=case1['cand_sha'],
                authority_db_path=case1['r04']['authority_db'],
                result_payload=case1['payload'],
                expected_result_sha256=case1['result_sha'],
            )
        self.assertIn('PERMIT_ID_THREE_WAY_MISMATCH:R04_VS_ADMISSION', str(cm1.exception))

        # 4b: Missing permit_id in authority.db
        case2 = self._make_live_case(21)
        c2 = sqlite3.connect(str(case2['r04']['authority_db']))
        try:
            rec = json.loads(c2.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['permit']['permit_id'] = ''
            c2.execute('UPDATE meta SET record=? WHERE id=1;', (json.dumps(rec),))
            c2.commit()
        finally:
            c2.close()
        with self.assertRaises(CallbackError) as cm2:
            cb.submit_r04_live_callback(
                task_id=case2['task_id'],
                expected_session_id=case2['session_id'],
                expected_plan_sha256=case2['plan_sha'],
                expected_candidate_sha256=case2['cand_sha'],
                authority_db_path=case2['r04']['authority_db'],
                result_payload=case2['payload'],
                expected_result_sha256=case2['result_sha'],
            )
        self.assertIn('R04_PERMIT_ID_MISSING', str(cm2.exception))

        # 4c: Admission permit_id != Handoff permit_id in provenance.db
        case3 = self._make_live_case(22)
        pc = sqlite3.connect(str(self.prov_db))
        try:
            pc.execute('UPDATE admissions SET permit_id=? WHERE task_id=?;', ('PRM-TAMPEREDADM001', case3['task_id']))
            pc.commit()
        finally:
            pc.close()
        with self.assertRaises(CallbackError) as cm3:
            cb.submit_r04_live_callback(
                task_id=case3['task_id'],
                expected_session_id=case3['session_id'],
                expected_plan_sha256=case3['plan_sha'],
                expected_candidate_sha256=case3['cand_sha'],
                authority_db_path=case3['r04']['authority_db'],
                result_payload=case3['payload'],
                expected_result_sha256=case3['result_sha'],
            )
        self.assertIn('PROVENANCE_PERMIT_MISMATCH', str(cm3.exception))

    def test_05_cb_r02_02b_wrong_anchor_wrong_uuid_and_arbitrary_db_substitution(self):
        case = self._make_live_case(30)

        # 5a: Wrong pinned Anchor SHA-256
        cb_bad_sha = SupervisorCallbackAdapter.for_r04_live(
            self.tmp / 'cb_bad_sha.db',
            anchor_path=self.anchor_path,
            expected_anchor_sha256='0' * 64,
            expected_canonical_db_path=self.prov_db,
            trusted_clock=self.clock,
        )
        with self.assertRaises(CallbackError) as cm1:
            cb_bad_sha.submit_r04_live_callback(
                task_id=case['task_id'],
                expected_session_id=case['session_id'],
                expected_plan_sha256=case['plan_sha'],
                expected_candidate_sha256=case['cand_sha'],
                authority_db_path=case['r04']['authority_db'],
                result_payload=case['payload'],
                expected_result_sha256=case['result_sha'],
            )
        self.assertIn('PROVENANCE_ANCHOR_SHA256_MISMATCH', str(cm1.exception))

        # 5b: Arbitrary DB path substitution (valid alternate V3 DB + anchor, but canonical path pinned to self.prov_db)
        alt_dir = self.tmp / 'alt_prov'
        alt_dir.mkdir()
        alt_db = alt_dir / 'provenance.db'
        alt_anchor = alt_dir / 'PROVENANCE_ANCHOR.json'
        alt_info = ProvenanceStoreV3.initialize(alt_db, alt_anchor, trusted_clock=self.clock)
        cb_alt = SupervisorCallbackAdapter.for_r04_live(
            self.tmp / 'cb_alt.db',
            anchor_path=alt_anchor,
            expected_anchor_sha256=alt_info['anchor_sha256'],
            expected_canonical_db_path=self.prov_db,  # pinned to canonical path!
            trusted_clock=self.clock,
        )
        with self.assertRaises(CallbackError) as cm2:
            cb_alt.submit_r04_live_callback(
                task_id=case['task_id'],
                expected_session_id=case['session_id'],
                expected_plan_sha256=case['plan_sha'],
                expected_candidate_sha256=case['cand_sha'],
                authority_db_path=case['r04']['authority_db'],
                result_payload=case['payload'],
                expected_result_sha256=case['result_sha'],
            )
        self.assertIn('PROVENANCE_CANONICAL_DB_PATH_MISMATCH', str(cm2.exception))

        # 5c: Wrong provenance_db_uuid in provenance_meta
        pc = sqlite3.connect(str(self.prov_db))
        try:
            pc.execute('UPDATE provenance_meta SET provenance_db_uuid=? WHERE id=1;', (str(uuid.uuid4()),))
            pc.commit()
        finally:
            pc.close()
        cb = self._make_live_adapter()
        with self.assertRaises(CallbackError) as cm3:
            cb.submit_r04_live_callback(
                task_id=case['task_id'],
                expected_session_id=case['session_id'],
                expected_plan_sha256=case['plan_sha'],
                expected_candidate_sha256=case['cand_sha'],
                authority_db_path=case['r04']['authority_db'],
                result_payload=case['payload'],
                expected_result_sha256=case['result_sha'],
            )
        self.assertIn('PROVENANCE_DB_UUID_MISMATCH', str(cm3.exception))

    def test_06_duplicate_task_id_and_cross_mode_replay_rejected(self):
        case = self._make_live_case(40)
        cb = self._make_live_adapter()
        cb.submit_r04_live_callback(
            task_id=case['task_id'],
            expected_session_id=case['session_id'],
            expected_plan_sha256=case['plan_sha'],
            expected_candidate_sha256=case['cand_sha'],
            authority_db_path=case['r04']['authority_db'],
            result_payload=case['payload'],
            expected_result_sha256=case['result_sha'],
        )
        # Duplicate TASK_ID rejected
        with self.assertRaises(CallbackError) as cm1:
            cb.submit_r04_live_callback(
                task_id=case['task_id'],
                expected_session_id=case['session_id'],
                expected_plan_sha256=case['plan_sha'],
                expected_candidate_sha256=case['cand_sha'],
                authority_db_path=case['r04']['authority_db'],
                result_payload=case['payload'],
                expected_result_sha256=case['result_sha'],
            )
        self.assertIn('DUPLICATE_CALLBACK_REJECTED', str(cm1.exception))

        # Cross-mode replay: insert a SANDBOX_MOCKED row with same task_id on a fresh DB, then submit R04_LIVE_BOUNDED
        cb2_db = self.tmp / 'cross_mode.db'
        cb2 = self._make_live_adapter(cb2_db)
        c = sqlite3.connect(str(cb2_db))
        try:
            c.execute(
                """INSERT INTO supervisor_callbacks (
                    callback_id, task_id, session_id, execution_mode, terminal_state, authorization_origin,
                    permit_id, plan_sha256, candidate_sha256, authority_db_path, provenance_db_path,
                    provenance_anchor_path, provenance_anchor_sha256, provenance_db_uuid, handoff_seq,
                    result_sha256, result_json, archive_bundle_sha256, state, ack_id, acknowledged_at,
                    live_authorized, dispatch_authorized, created_at, updated_at, reason
                ) VALUES ('CBK-SANDBOX0001', ?, 'sess-sb-1', 'SANDBOX_MOCKED', 'COMPLETE_MOCKED',
                    'SANDBOX_MOCKED_ONLY', 'PRM-SB000000000001', ?, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
                    ?, '{}', ?, 'CALLBACK_RECEIVED', NULL, NULL, 0, 0, '2026-12-24T12:00:00Z', '2026-12-24T12:00:00Z', NULL);""",
                (case['task_id'], case['plan_sha'], _sha256_bytes(b'{}'), _sha256_bytes(b'bundle')),
            )
            c.commit()
        finally:
            c.close()
        with self.assertRaises(CallbackError) as cm2:
            cb2.submit_r04_live_callback(
                task_id=case['task_id'],
                expected_session_id=case['session_id'],
                expected_plan_sha256=case['plan_sha'],
                expected_candidate_sha256=case['cand_sha'],
                authority_db_path=case['r04']['authority_db'],
                result_payload=case['payload'],
                expected_result_sha256=case['result_sha'],
            )
        self.assertIn('CROSS_MODE_REPLAY_REJECTED', str(cm2.exception))

    def test_07_stale_high_water_mark_rollback_and_uuid_switch_rejected(self):
        cb = self._make_live_adapter()
        case1 = self._make_live_case(50)
        cb.submit_r04_live_callback(
            task_id=case1['task_id'],
            expected_session_id=case1['session_id'],
            expected_plan_sha256=case1['plan_sha'],
            expected_candidate_sha256=case1['cand_sha'],
            authority_db_path=case1['r04']['authority_db'],
            result_payload=case1['payload'],
            expected_result_sha256=case1['result_sha'],
        )
        cb.acknowledge(case1['task_id'])
        self.assertEqual(cb.get_high_water_mark()['max_handoff_seq'], 1)

        # Checkpoint and take a snapshot of provenance.db at seq=1
        snap_dir = self.tmp / 'snap_seq1'
        snap_dir.mkdir()
        c_chk = sqlite3.connect(str(self.prov_db))
        try:
            c_chk.execute('PRAGMA wal_checkpoint(TRUNCATE);')
        finally:
            c_chk.close()
        shutil.copy2(self.prov_db, snap_dir / 'provenance.db')

        # Advance to seq=2 and acknowledge
        case2 = self._make_live_case(51)
        cb.submit_r04_live_callback(
            task_id=case2['task_id'],
            expected_session_id=case2['session_id'],
            expected_plan_sha256=case2['plan_sha'],
            expected_candidate_sha256=case2['cand_sha'],
            authority_db_path=case2['r04']['authority_db'],
            result_payload=case2['payload'],
            expected_result_sha256=case2['result_sha'],
        )
        cb.acknowledge(case2['task_id'])
        self.assertEqual(cb.get_high_water_mark()['max_handoff_seq'], 2)

        # Rollback provenance.db to seq=1 snapshot (preserving same UUID & Anchor!)
        for suffix in ('-wal', '-shm'):
            f = Path(str(self.prov_db) + suffix)
            if f.exists():
                f.unlink()
        shutil.copy2(snap_dir / 'provenance.db', self.prov_db)

        # Readback of case1 now detects rollback because provenance max_handoff_seq (1) < stored HWM (2)!
        with self.assertRaises(CallbackError) as cm_rb:
            cb.readback_and_verify(case1['task_id'])
        self.assertIn('PROVENANCE_ROLLBACK_DETECTED', str(cm_rb.exception))

        # Switching to a new DB/Anchor with different UUID against existing callback.db HWM -> rejected!
        alt_dir = self.tmp / 'new_prov'
        alt_dir.mkdir()
        alt_db = alt_dir / 'provenance.db'
        alt_anchor = alt_dir / 'PROVENANCE_ANCHOR.json'
        alt_info = ProvenanceStoreV3.initialize(alt_db, alt_anchor, trusted_clock=self.clock)
        alt_store = ProvenanceStoreV3(alt_anchor, expected_anchor_sha256=alt_info['anchor_sha256'], trusted_clock=self.clock)
        sid = str(uuid.uuid4())
        auuid = str(uuid.uuid4())
        psha = _sha256_bytes(b'alt-plan')
        csha = _sha256_bytes(b'alt-cand')
        pid = 'PRM-ALTUUID0000001'
        r04_alt = _create_r04_fixture(self.tmp, session_id=sid, db_uuid=auuid, plan_sha=psha, cand_sha=csha, permit_id=pid, issue_a=90, issue_b=91)
        _populate_v3_task(alt_store, task_id='SYNTH-ALT-UUID-001', issue_id=99001, issue_number=991, permit_id=pid, session_id=sid, plan_sha=psha, cand_sha=csha, auth_db_uuid=auuid, auth_db_path=r04_alt['authority_db'])
        cb_new_anchor = SupervisorCallbackAdapter.for_r04_live(
            self.cb_db,
            anchor_path=alt_anchor,
            expected_anchor_sha256=alt_info['anchor_sha256'],
            expected_canonical_db_path=alt_db,
            trusted_clock=self.clock,
        )
        with self.assertRaises(CallbackError) as cm_uuid:
            cb_new_anchor.submit_r04_live_callback(
                task_id='SYNTH-ALT-UUID-001',
                expected_session_id=sid,
                expected_plan_sha256=psha,
                expected_candidate_sha256=csha,
                authority_db_path=r04_alt['authority_db'],
                result_payload={'ok': True},
                expected_result_sha256=compute_result_sha256({'ok': True}),
            )
        self.assertIn('PROVENANCE_HWM_UUID_MISMATCH', str(cm_uuid.exception))

    def test_08_concurrent_multiprocessing_ack_and_atomic_hwm(self):
        case = self._make_live_case(60)
        cb = self._make_live_adapter()
        cb.submit_r04_live_callback(
            task_id=case['task_id'],
            expected_session_id=case['session_id'],
            expected_plan_sha256=case['plan_sha'],
            expected_candidate_sha256=case['cand_sha'],
            authority_db_path=case['r04']['authority_db'],
            result_payload=case['payload'],
            expected_result_sha256=case['result_sha'],
        )

        worker_code = (
            'import json, sys\n'
            f'sys.path.insert(0, {str(HERE)!r})\n'
            'from supervisor_callback_adapter import SupervisorCallbackAdapter\n'
            f'cb = SupervisorCallbackAdapter.for_r04_live({str(self.cb_db)!r}, '
            f'anchor_path={str(self.anchor_path)!r}, '
            f'expected_anchor_sha256={self.anchor_sha!r}, '
            f'expected_canonical_db_path={str(self.prov_db)!r})\n'
            f'res = cb.acknowledge({case["task_id"]!r})\n'
            'print(json.dumps(res))\n'
        )
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        procs = [
            subprocess.Popen(
                [sys.executable, '-B', '-c', worker_code],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            for _ in range(6)
        ]
        results = []
        for p in procs:
            out, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0, f'Child failed: {err}')
            results.append(json.loads(out.strip()))

        ack_ids = {r['ack_id'] for r in results}
        self.assertEqual(len(ack_ids), 1)
        fresh = [r for r in results if not r['idempotent_replay']]
        replays = [r for r in results if r['idempotent_replay']]
        self.assertEqual(len(fresh), 1)
        self.assertEqual(len(replays), 5)

        events = cb.journal_events(case['task_id'])
        ack_events = [e for e in events if e['event'] == 'CALLBACK_ACKNOWLEDGED']
        hwm_events = [e for e in events if e['event'] == 'PROVENANCE_HWM_ADVANCED']
        self.assertEqual(len(ack_events), 1)
        self.assertEqual(len(hwm_events), 1)
        hwm = cb.get_high_water_mark()
        self.assertEqual(hwm['max_handoff_seq'], 1)

        # Write SQLite readback evidence JSON
        ev_doc = {
            'schema_version': CALLBACK_SCHEMA_VERSION,
            'domain': CALLBACK_DOMAIN,
            'task_id': case['task_id'],
            'concurrent_processes': 6,
            'distinct_ack_ids': list(ack_ids),
            'fresh_ack_count': len(fresh),
            'idempotent_replay_count': len(replays),
            'journal_ack_event_count': len(ack_events),
            'journal_hwm_event_count': len(hwm_events),
            'high_water_mark': hwm,
            'provenance_db_uuid': self.init_info['provenance_db_uuid'],
            'anchor_sha256': self.anchor_sha,
            'three_way_permit_verified': True,
        }
        EVIDENCE_OUT.write_text(json.dumps(ev_doc, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    def test_09_crash_recovery_before_during_after_persist_and_before_ack_plus_restart(self):
        case = self._make_live_case(70)
        cb = self._make_live_adapter()

        # Crash before persist -> zero rows
        with self.assertRaises(RuntimeError):
            cb.submit_r04_live_callback(
                task_id=case['task_id'],
                expected_session_id=case['session_id'],
                expected_plan_sha256=case['plan_sha'],
                expected_candidate_sha256=case['cand_sha'],
                authority_db_path=case['r04']['authority_db'],
                result_payload=case['payload'],
                expected_result_sha256=case['result_sha'],
                _fault='CRASH_BEFORE_PERSIST',
            )
        with self.assertRaises(CallbackError):
            cb.readback_and_verify(case['task_id'])

        # Crash during persist -> rolled back, zero rows
        with self.assertRaises(RuntimeError):
            cb.submit_r04_live_callback(
                task_id=case['task_id'],
                expected_session_id=case['session_id'],
                expected_plan_sha256=case['plan_sha'],
                expected_candidate_sha256=case['cand_sha'],
                authority_db_path=case['r04']['authority_db'],
                result_payload=case['payload'],
                expected_result_sha256=case['result_sha'],
                _fault='CRASH_DURING_PERSIST',
            )
        with self.assertRaises(CallbackError):
            cb.readback_and_verify(case['task_id'])

        # Crash after persist -> row durably saved as CALLBACK_RECEIVED
        with self.assertRaises(RuntimeError):
            cb.submit_r04_live_callback(
                task_id=case['task_id'],
                expected_session_id=case['session_id'],
                expected_plan_sha256=case['plan_sha'],
                expected_candidate_sha256=case['cand_sha'],
                authority_db_path=case['r04']['authority_db'],
                result_payload=case['payload'],
                expected_result_sha256=case['result_sha'],
                _fault='CRASH_AFTER_PERSIST',
            )

        # Fresh adapter simulating process restart -> sees CALLBACK_RECEIVED
        cb_restarted = self._make_live_adapter()
        rb1 = cb_restarted.readback_and_verify(case['task_id'])
        self.assertEqual(rb1['state'], 'CALLBACK_RECEIVED')
        self.assertIsNone(cb_restarted.get_high_water_mark())

        # Crash before ACK -> CALLBACK_VERIFIED, ack_id=None, HWM not yet advanced
        with self.assertRaises(RuntimeError):
            cb_restarted.acknowledge(case['task_id'], _fault='CRASH_BEFORE_ACK')
        rb2 = cb_restarted.readback_and_verify(case['task_id'])
        self.assertEqual(rb2['state'], 'CALLBACK_VERIFIED')
        self.assertIsNone(rb2['ack_id'])
        self.assertIsNone(cb_restarted.get_high_water_mark())

        # Second process restart -> completes ACK & advances HWM atomically
        cb_restarted2 = self._make_live_adapter()
        ack = cb_restarted2.acknowledge(case['task_id'])
        self.assertEqual(ack['state'], 'ACKNOWLEDGED')
        self.assertFalse(ack['idempotent_replay'])
        self.assertEqual(cb_restarted2.get_high_water_mark()['max_handoff_seq'], 1)

    def test_10_silent_migration_forbidden_from_v1_v2_0_v2_1(self):
        for old_ver in ('1.0', '2.0', '2.1'):
            old_db = self.tmp / f'old_{old_ver.replace(".", "_")}.db'
            c = sqlite3.connect(str(old_db))
            try:
                c.execute('CREATE TABLE callback_meta (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version TEXT NOT NULL, domain TEXT NOT NULL);')
                c.execute("INSERT INTO callback_meta VALUES (1, ?, 'AB84D/OLD');", (old_ver,))
                c.commit()
            finally:
                c.close()
            with self.assertRaises(CallbackDatabaseError) as cm:
                self._make_live_adapter(old_db)
            self.assertIn('CALLBACK_SILENT_MIGRATION_FORBIDDEN', str(cm.exception))

    def test_11_offline_guard_blocks_network(self):
        self.assertTrue(bool(GUARD_PROOF))
        with self.assertRaises(PermissionError) as cm:
            socket.create_connection(('api.github.com', 443), timeout=1)
        self.assertIn('OFFLINE_GUARD_EXTERNAL_NETWORK', str(cm.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
