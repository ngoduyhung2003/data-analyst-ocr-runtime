"""End-to-End Integrated Product Chain & Adversarial Test Suite (AB84D-PRODUCER-V3-BINDING-R01).

Verifies the complete isolated offline chain:
  Proposal -> Admission (explicitly synthetic) -> V3 Handoff Reservation
  -> Synthetic R04 Fixture -> V3 Reconciliation -> Callback Adapter R02.2.1
  -> Publisher R01 -> Transport Fixture -> Ingress Receiver R01 -> Verified Receipt & ACK.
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
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (str(HERE / 'offline_test_guard'), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(HERE)

from admission_gate import MOCK_AUTH_ORIGIN, SyntheticMockOwnerVerifier
from callback_ingress_receiver import CallbackIngressReceiver
from producer_v3_bridge import ProducerBridgeError, ProducerV3Bridge
from proposal_registry import PROPOSAL_REPO_ID
from provenance_store_v3 import MODE_R04_LIVE_BOUNDED, ProvenanceError, ProvenanceStoreV3
from publish_r04_session_callback import PublisherError, publish_r04_session_callback

EVIDENCE_OUT = HERE / 'SQLITE_PRODUCER_V3_E2E_READBACK.json'
MOCK_SECRET = b'SYNTHETIC_PRODUCER_V3_BRIDGE_KEY_32B'


class _FixedClock:
    def __init__(self, ts: str = '2026-12-24T22:40:00Z'):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _make_proposal_body(task_id: str, expires_at: str = '2026-12-31T23:59:59Z') -> bytes:
    return json.dumps(
        {
            'task_id': task_id,
            'operation': 'echo_ping',
            'synthetic': True,
            'live_authorized': False,
            'dispatch_authorized': False,
            'expires_at': expires_at,
        },
        sort_keys=True,
        separators=(',', ':'),
    ).encode('utf-8')


def _build_synthetic_r04_fixture(
    root: Path,
    *,
    session_id: str,
    db_uuid: str,
    plan_sha: str,
    cand_sha: str,
    permit_id: str,
    issue_a: int,
    issue_b: int,
) -> Path:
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
    f_a.write_bytes(b_a)
    f_la.write_bytes(b_la)
    f_b.write_bytes(b_b)
    f_lb.write_bytes(b_lb)

    rec = {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'status': 'COMPLETE',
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
            'consent_proof_sha256': _sha256_bytes(f'synthetic-consent:{permit_id}:{session_id}'.encode('utf-8')),
        },
        'steps': [
            {
                'step': 'A',
                'issue': issue_a,
                'phase': 'RELEASED',
                'archive_sha256': _sha256_bytes(b_a),
                'lifecycle_archive_sha256': _sha256_bytes(b_la),
                'dispatch_confirmed_at': '2026-12-24T22:41:00Z',
            },
            {
                'step': 'B',
                'issue': issue_b,
                'phase': 'RELEASED',
                'archive_sha256': _sha256_bytes(b_b),
                'lifecycle_archive_sha256': _sha256_bytes(b_lb),
                'dispatch_confirmed_at': '2026-12-24T22:42:00Z',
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
    c = sqlite3.connect(str(auth_db))
    try:
        c.execute('CREATE TABLE meta (id INTEGER PRIMARY KEY, record TEXT NOT NULL);')
        c.execute('INSERT INTO meta (id, record) VALUES (1, ?);', (json.dumps(rec),))
        c.commit()
    finally:
        c.close()
    return auth_db


class TestProducerV3BindingE2E(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_prod_v3_'))
        self.clock = _FixedClock('2026-12-24T22:40:00Z')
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
        self.verifier = SyntheticMockOwnerVerifier(MOCK_SECRET)
        self.bridge = ProducerV3Bridge(
            store=self.store,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            authority_verifier=self.verifier,
            trusted_clock=self.clock,
        )
        self.pub_cb_db = self.tmp / 'publisher_callback.db'
        self.rx_cb_db = self.tmp / 'receiver_callback.db'
        self.ingress_db = self.tmp / 'ingress.db'
        self.transport_dir = self.tmp / 'transport_outbox'

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _stage_through_handoff(self, idx: int) -> dict:
        task_id = f'SYNTH-CHAIN-R01-{idx:03d}'
        permit_id = f'PRM-CHAINR0100{idx:04d}'
        session_id = str(uuid.uuid4())
        auth_uuid = str(uuid.uuid4())
        plan_sha = _sha256_bytes(f'chain-plan-{idx}'.encode('utf-8'))
        cand_sha = _sha256_bytes(f'chain-cand-{idx}'.encode('utf-8'))

        prop = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID,
            issue_id=97000 + idx,
            issue_number=500 + idx,
            body_bytes=_make_proposal_body(task_id),
        )
        receipt = self.verifier.issue_synthetic_receipt(
            permit_id=permit_id,
            repository_id=PROPOSAL_REPO_ID,
            issue_id=prop['issue_id'],
            task_id=task_id,
            payload_sha256=prop['payload_sha256'],
            canonical_digest=prop['canonical_digest'],
            expires_at=prop['expires_at'],
        )
        adm = self.bridge.admit_proposal(task_id=task_id, permit_evidence=receipt)
        self.assertEqual(adm['authorization_origin'], MOCK_AUTH_ORIGIN)
        self.assertTrue(adm['is_synthetic_authorization'])

        h = self.bridge.reserve_handoff(
            task_id=task_id,
            session_id=session_id,
            permit_id=permit_id,
            execution_mode=MODE_R04_LIVE_BOUNDED,
            plan_sha256=plan_sha,
            candidate_sha256=cand_sha,
            authority_db_uuid=auth_uuid,
        )
        return {
            'task_id': task_id,
            'permit_id': permit_id,
            'session_id': session_id,
            'auth_uuid': auth_uuid,
            'plan_sha': plan_sha,
            'cand_sha': cand_sha,
            'prop': prop,
            'adm': adm,
            'handoff': h,
        }

    def test_01_full_integrated_product_chain_e2e(self):
        t0 = time.perf_counter()
        st = self._stage_through_handoff(1)
        dispatch_counter = {'count': 0}

        def _synthetic_r04_runner(h_row: dict) -> Path:
            dispatch_counter['count'] += 1
            return _build_synthetic_r04_fixture(
                self.tmp,
                session_id=h_row['session_id'],
                db_uuid=h_row['authority_db_uuid'],
                plan_sha=h_row['plan_sha256'],
                cand_sha=h_row['candidate_sha256'],
                permit_id=h_row['permit_id'],
                issue_a=400,
                issue_b=401,
            )

        exec_res = self.bridge.execute_and_reconcile_synthetic(
            task_id=st['task_id'],
            expected_session_id=st['session_id'],
            synthetic_runner_fn=_synthetic_r04_runner,
        )
        self.assertTrue(exec_res['pre_execution_provenance_verified'])
        self.assertEqual(exec_res['reconciliation']['state'], 'COMPLETE')
        self.assertEqual(dispatch_counter['count'], 1)

        # Publisher R01
        pub_res = publish_r04_session_callback(
            authority_db_path=exec_res['authority_db_path'],
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            callback_db_path=self.pub_cb_db,
            outbox_dir=self.transport_dir,
            trusted_clock=self.clock,
        )
        self.assertEqual(pub_res['status'], 'PUBLISHED_VERIFIED')
        self.assertEqual(pub_res['worker_executions'], 0)

        # Ingress Receiver R01 -> Callback Adapter R02.2.1 -> Verified Receipt & ACK
        rx = CallbackIngressReceiver(
            ingress_db_path=self.ingress_db,
            callback_db_path=self.rx_cb_db,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            trusted_clock=self.clock,
        )
        detected = rx.detect_callback_files(self.transport_dir)
        self.assertEqual(len(detected), 1)
        ing_res = rx.ingest_callback_file(
            inbox_dir=self.transport_dir,
            callback_file=detected[0],
            authority_db_path=exec_res['authority_db_path'],
            stability_interval_sec=0.01,
        )
        elapsed = round(time.perf_counter() - t0, 4)

        self.assertEqual(ing_res['status'], 'INGESTED_ACKED')
        self.assertEqual(ing_res['task_id'], st['task_id'])
        self.assertEqual(ing_res['worker_executions'], 0)
        self.assertEqual(dispatch_counter['count'], 1)

        # Read-only SQLite readback across provenance.db, receiver_callback.db, ingress.db
        p_conn = sqlite3.connect(f'file:{self.prov_db.as_posix()}?mode=ro', uri=True)
        try:
            p_conn.row_factory = sqlite3.Row
            p_conn.execute('PRAGMA query_only = ON;')
            p_row = dict(p_conn.execute('SELECT * FROM proposals WHERE task_id=?;', (st['task_id'],)).fetchone())
            a_row = dict(p_conn.execute('SELECT * FROM admissions WHERE task_id=?;', (st['task_id'],)).fetchone())
            h_row = dict(p_conn.execute('SELECT * FROM handoff_sessions WHERE task_id=?;', (st['task_id'],)).fetchone())
            p_journal = [r['event'] for r in p_conn.execute('SELECT event FROM provenance_journal WHERE task_id=? ORDER BY seq;', (st['task_id'],)).fetchall()]
        finally:
            p_conn.close()

        self.assertEqual(p_row['state'], 'ADMITTED')
        self.assertEqual(a_row['state'], 'HANDOFF_RESERVED')
        self.assertEqual(a_row['authorization_origin'], MOCK_AUTH_ORIGIN)
        self.assertEqual(h_row['state'], 'COMPLETE')
        self.assertEqual(p_journal, [
            'PROPOSAL_RESERVED', 'ADMISSION_RECORDED', 'HANDOFF_RESERVED', 'HANDOFF_EXECUTING', 'RECONCILED_COMPLETE'
        ])

        EVIDENCE_OUT.write_text(
            json.dumps(
                {
                    'chain': 'Proposal -> Admission (synthetic) -> V3 Handoff -> Synthetic R04 -> V3 Reconcile -> Adapter R02.2.1 -> Publisher R01 -> Transport -> Ingress R01 -> Verified ACK',
                    'fixture_metrics': {
                        'OWNER_INTERVENTION_COUNT': 0,
                        'MANUAL_PROMPT_TRANSFER_COUNT': 0,
                        'MANUAL_EVIDENCE_TRANSFER_COUNT': 0,
                        'EXECUTION_SUCCESS': True,
                        'DUPLICATE_DISPATCH_COUNT': dispatch_counter['count'] - 1,
                        'TOTAL_EXECUTION_TIME_SEC': elapsed,
                        'ADDITIONAL_COST': 0,
                    },
                    'provenance_ro': {'proposal': p_row, 'admission': a_row, 'handoff': h_row, 'journal': p_journal},
                    'publisher_result': pub_res,
                    'ingress_result': ing_res,
                    'ingress_receipt_ro': rx.read_receipt_readonly(st['task_id']),
                },
                indent=2,
                sort_keys=True,
            )
            + '\n',
            encoding='utf-8',
        )

    def test_02_no_fabricated_or_retroactive_provenance(self):
        orphan_sess = str(uuid.uuid4())
        orphan_auth = _build_synthetic_r04_fixture(
            self.tmp,
            session_id=orphan_sess,
            db_uuid=str(uuid.uuid4()),
            plan_sha=_sha256_bytes(b'orphan-plan'),
            cand_sha=_sha256_bytes(b'orphan-cand'),
            permit_id='PRM-ORPHAN00000001',
            issue_a=410,
            issue_b=411,
        )
        # Cannot execute without pre-existing V3 provenance
        with self.assertRaises(ProducerBridgeError) as cm1:
            self.bridge.execute_and_reconcile_synthetic(
                task_id='SYNTH-UNREGISTERED-001',
                expected_session_id=orphan_sess,
                synthetic_runner_fn=lambda _h: orphan_auth,
            )
        self.assertIn('PRE_EXECUTION_PROVENANCE_MISSING_OR_INVALID', str(cm1.exception))

        # Cannot reconcile retroactively
        with self.assertRaises(ProvenanceError) as cm2:
            self.store.reconcile_from_r04_authority('SYNTH-UNREGISTERED-001', orphan_auth)
        self.assertIn('HANDOFF_NOT_FOUND', str(cm2.exception))

        # Cannot publish retroactively
        with self.assertRaises(PublisherError) as cm3:
            publish_r04_session_callback(
                authority_db_path=orphan_auth,
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.pub_cb_db,
                outbox_dir=self.transport_dir,
                trusted_clock=self.clock,
            )
        self.assertIn('PROVENANCE_SESSION_NOT_FOUND', str(cm3.exception))

    def test_03_duplicate_task_id_rejected(self):
        task_id = 'SYNTH-DUP-V3-001'
        self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID,
            issue_id=97101,
            issue_number=511,
            body_bytes=_make_proposal_body(task_id),
        )
        with self.assertRaises(ProducerBridgeError) as cm:
            self.bridge.register_proposal(
                repository_id=PROPOSAL_REPO_ID,
                issue_id=97102,
                issue_number=512,
                body_bytes=_make_proposal_body(task_id),
            )
        self.assertIn('DUPLICATE_TASK_OR_ISSUE', str(cm.exception))

    def test_04_unauthorized_admission_rejected(self):
        task_id = 'SYNTH-UNAUTH-001'
        prop = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID,
            issue_id=97201,
            issue_number=521,
            body_bytes=_make_proposal_body(task_id),
        )
        # Missing permit
        with self.assertRaises(ProducerBridgeError) as cm1:
            self.bridge.admit_proposal(task_id=task_id, permit_evidence=None)
        self.assertIn('PERMIT_EVIDENCE_MISSING', str(cm1.exception))

        # Forged signature (signed with wrong key)
        bad_verifier = SyntheticMockOwnerVerifier(b'WRONG_KEY_32BYTES_NOT_AUTHORIZED')
        bad_receipt = bad_verifier.issue_synthetic_receipt(
            permit_id='PRM-FORGED00000001',
            repository_id=PROPOSAL_REPO_ID,
            issue_id=prop['issue_id'],
            task_id=task_id,
            payload_sha256=prop['payload_sha256'],
            canonical_digest=prop['canonical_digest'],
            expires_at=prop['expires_at'],
        )
        with self.assertRaises(ProducerBridgeError) as cm2:
            self.bridge.admit_proposal(task_id=task_id, permit_evidence=bad_receipt)
        self.assertIn('UNAUTHORIZED_ADMISSION_REJECTED', str(cm2.exception))

    def test_05_crash_restart_recovery_at_every_boundary_zero_worker_reexec(self):
        # Boundary A: Crash during record_admission -> rolls back, clean retry succeeds
        task_a = 'SYNTH-CRASH-ADM-001'
        prop_a = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID,
            issue_id=97301,
            issue_number=531,
            body_bytes=_make_proposal_body(task_a),
        )
        rec_a = self.verifier.issue_synthetic_receipt(
            permit_id='PRM-CRASHADM000001',
            repository_id=PROPOSAL_REPO_ID,
            issue_id=prop_a['issue_id'],
            task_id=task_a,
            payload_sha256=prop_a['payload_sha256'],
            canonical_digest=prop_a['canonical_digest'],
            expires_at=prop_a['expires_at'],
        )
        with self.assertRaises(RuntimeError):
            self.bridge.admit_proposal(task_id=task_a, permit_evidence=rec_a, _fault='INTERRUPT_BEFORE_COMMIT')
        adm_ok = self.bridge.admit_proposal(task_id=task_a, permit_evidence=rec_a)
        self.assertEqual(adm_ok['state'], 'ADMITTED')

        # Boundary B: Crash after mark_executing before runner -> fail-closed UNCERTAIN, 0 Worker re-exec
        st_b = self._stage_through_handoff(2)
        dispatches_b = {'n': 0}
        with self.assertRaises(RuntimeError):
            self.bridge.execute_and_reconcile_synthetic(
                task_id=st_b['task_id'],
                expected_session_id=st_b['session_id'],
                synthetic_runner_fn=lambda _h: (dispatches_b.__setitem__('n', dispatches_b['n'] + 1) or Path('unused')),
                _fault='CRASH_AFTER_MARK_EXECUTING_BEFORE_RUNNER',
            )
        self.assertEqual(dispatches_b['n'], 0)
        rec_b = self.bridge.recover_without_reexecution(task_id=st_b['task_id'], authority_db_path=None)
        self.assertEqual(rec_b['state'], 'UNCERTAIN')
        self.assertFalse(rec_b['worker_reexecuted'])

        # Boundary C: Crash AFTER synthetic runner BEFORE reconcile -> fresh OS process recovers to COMPLETE
        st_c = self._stage_through_handoff(3)
        auth_holder = {}

        def _runner_c(h_row: dict) -> Path:
            p = _build_synthetic_r04_fixture(
                self.tmp,
                session_id=h_row['session_id'],
                db_uuid=h_row['authority_db_uuid'],
                plan_sha=h_row['plan_sha256'],
                cand_sha=h_row['candidate_sha256'],
                permit_id=h_row['permit_id'],
                issue_a=420,
                issue_b=421,
            )
            auth_holder['path'] = p
            return p

        with self.assertRaises(RuntimeError):
            self.bridge.execute_and_reconcile_synthetic(
                task_id=st_c['task_id'],
                expected_session_id=st_c['session_id'],
                synthetic_runner_fn=_runner_c,
                _fault='CRASH_AFTER_RUNNER_BEFORE_RECONCILE',
            )
        # Fresh OS process restart recovery
        code = (
            'import json, sys\n'
            f'sys.path.insert(0, {str(HERE)!r})\n'
            'from admission_gate import SyntheticMockOwnerVerifier\n'
            'from provenance_store_v3 import ProvenanceStoreV3\n'
            'from producer_v3_bridge import ProducerV3Bridge\n'
            f'store = ProvenanceStoreV3({str(self.anchor_path)!r}, expected_anchor_sha256={self.anchor_sha!r})\n'
            f'br = ProducerV3Bridge(store=store, anchor_path={str(self.anchor_path)!r}, '
            f'expected_anchor_sha256={self.anchor_sha!r}, '
            f'authority_verifier=SyntheticMockOwnerVerifier({MOCK_SECRET!r}))\n'
            f'res = br.recover_without_reexecution(task_id={st_c["task_id"]!r}, authority_db_path={str(auth_holder["path"])!r})\n'
            'print(json.dumps(res))\n'
        )
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        env.pop('PYTHONPATH', None)
        p = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        rec_c = json.loads(p.stdout.strip())
        self.assertEqual(rec_c['state'], 'COMPLETE')
        self.assertFalse(rec_c['worker_reexecuted'])

    def test_06_no_duplicate_dispatch_on_completed_handoff(self):
        st = self._stage_through_handoff(4)
        dispatches = {'n': 0}

        def _runner(h_row: dict) -> Path:
            dispatches['n'] += 1
            return _build_synthetic_r04_fixture(
                self.tmp,
                session_id=h_row['session_id'],
                db_uuid=h_row['authority_db_uuid'],
                plan_sha=h_row['plan_sha256'],
                cand_sha=h_row['candidate_sha256'],
                permit_id=h_row['permit_id'],
                issue_a=430,
                issue_b=431,
            )

        self.bridge.execute_and_reconcile_synthetic(
            task_id=st['task_id'],
            expected_session_id=st['session_id'],
            synthetic_runner_fn=_runner,
        )
        self.assertEqual(dispatches['n'], 1)
        with self.assertRaises(ProducerBridgeError) as cm:
            self.bridge.execute_and_reconcile_synthetic(
                task_id=st['task_id'],
                expected_session_id=st['session_id'],
                synthetic_runner_fn=_runner,
            )
        self.assertIn('PRE_EXECUTION_HANDOFF_NOT_RESERVED', str(cm.exception))
        self.assertEqual(dispatches['n'], 1)

    def test_07_initializer_cli_requires_confirm_owner_init_and_offline_guard(self):
        init_py = Path(r'D:\AI-SYSTEM\AB84D_PROVENANCE_STORE_V3_R01_1\init_canonical_provenance.py')
        fake_db = self.tmp / 'should_not_exist.db'
        fake_anchor = self.tmp / 'should_not_exist.json'
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        env.pop('PYTHONPATH', None)
        p = subprocess.run(
            [sys.executable, '-B', str(init_py), '--db-path', str(fake_db), '--anchor-path', str(fake_anchor)],
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
        )
        self.assertEqual(p.returncode, 2)
        self.assertIn('--confirm-owner-init is required', p.stderr)
        self.assertFalse(fake_db.exists())
        self.assertFalse(fake_anchor.exists())

        with self.assertRaises(PermissionError) as cm:
            socket.create_connection(('api.github.com', 443), timeout=1)
        self.assertIn('OFFLINE_GUARD_EXTERNAL_NETWORK', str(cm.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
