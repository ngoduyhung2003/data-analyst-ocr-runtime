"""Comprehensive offline adversarial & E2E test suite for AB84D-REAL-PERMIT-V3-BINDING-R01.

Exercises the actual Runtime R04 LIVE_BOUNDED Permit contract (`PERMIT_REQUIRED_FIELDS`,
`LIVE_PERMIT_ACTIVE`, steps A/B = NEW -> COMPLETE + 4 archives) against `ProducerV3Bridge`,
`ProvenanceStoreV3`, `Publisher R01`, `Ingress R01`, and `Callback Adapter R02.2.1`.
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

from admission_gate import SyntheticMockOwnerVerifier
from callback_ingress_receiver import CallbackIngressReceiver
from producer_v3_bridge import ProducerBridgeError, ProducerV3Bridge
from proposal_registry import PROPOSAL_REPO_ID
from provenance_store_v3 import ProvenanceStoreV3
from publish_r04_session_callback import publish_r04_session_callback
from r04_live_permit_verifier import (
    OPERATIONAL_REPO,
    OPERATIONAL_REPO_ID,
    compute_proposal_plan_tag,
    compute_r04_plan_sha256,
)
from supervisor_callback_adapter import R04_LIVE_AUTH_ORIGIN

EVIDENCE_OUT = HERE / 'SQLITE_REAL_PERMIT_V3_E2E_EVIDENCE.json'


class _FixedClock:
    def __init__(self, ts: str = '2026-12-24T23:15:00Z'):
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


def _make_r04_permit_dict(
    *,
    permit_id: str,
    session_id: str,
    db_uuid: str,
    plan_sha: str,
    cand_sha: str,
    issued_at: str = '2026-12-24T23:10:00Z',
    confirmed_at: str = '2026-12-24T23:12:00Z',
    expires_at: str = '2026-12-24T23:45:00Z',
) -> dict:
    return {
        'mode': 'LIVE_BOUNDED',
        'permit_id': permit_id,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'repository': 'ngoduyhung2003/ai-agent-bridge-queue',
        'repository_id': OPERATIONAL_REPO_ID,
        'authority_db_uuid': db_uuid,
        'session_id': session_id,
        'controller_role_id': str(uuid.uuid4()),
        'watcher_role_id': str(uuid.uuid4()),
        'issued_at': issued_at,
        'confirmed_at': confirmed_at,
        'expires_at': expires_at,
        'ceilings': {'github_get': 32, 'issue_post': 2, 'comment_post': 2, 'agentapi_dispatch': 2},
        'consent_proof_sha256': _sha256_bytes(f'fixture-consent:{permit_id}:{session_id}'.encode('utf-8')),
        'live_authorized': True,
    }


def _write_r04_authority_active(
    root: Path,
    *,
    session_id: str,
    db_uuid: str,
    plan_sha: str,
    cand_sha: str,
    permit: dict | None,
    status: str = 'LIVE_PERMIT_ACTIVE',
    step_a_phase: str = 'NEW',
) -> tuple[Path, Path]:
    ws = root / f'r04_ws_{session_id[:8]}'
    (ws / 'state' / 'AB7_slot_archive').mkdir(parents=True, exist_ok=True)
    rec = {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'status': status,
        'active_reservation': None,
        'workspace_path': str(ws),
        'permit': permit,
        'steps': [
            {'step': 'A', 'phase': step_a_phase},
            {'step': 'B', 'phase': 'NEW'},
        ],
        'history': [],
    }
    auth_db = ws / 'authority.db'
    c = sqlite3.connect(str(auth_db))
    try:
        c.execute('CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY, record TEXT NOT NULL);')
        c.execute('INSERT OR REPLACE INTO meta (id, record) VALUES (1, ?);', (json.dumps(rec),))
        c.commit()
    finally:
        c.close()
    return ws, auth_db


def _complete_r04_authority_fixture(ws: Path, auth_db: Path, *, issue_a: int, issue_b: int) -> Path:
    c = sqlite3.connect(str(auth_db))
    try:
        rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
    finally:
        c.close()
    arch_dir = ws / 'state' / 'AB7_slot_archive'
    sid = rec['session_id']
    b_a = json.dumps({'step': 'A', 'issue': issue_a, 'session': sid, 'kind': 'issue'}).encode('utf-8')
    b_la = json.dumps({'step': 'A', 'issue': issue_a, 'session': sid, 'kind': 'lifecycle'}).encode('utf-8')
    b_b = json.dumps({'step': 'B', 'issue': issue_b, 'session': sid, 'kind': 'issue'}).encode('utf-8')
    b_lb = json.dumps({'step': 'B', 'issue': issue_b, 'session': sid, 'kind': 'lifecycle'}).encode('utf-8')
    (arch_dir / f'issue-{issue_a}.json').write_bytes(b_a)
    (arch_dir / f'lifecycle-{issue_a}.json').write_bytes(b_la)
    (arch_dir / f'issue-{issue_b}.json').write_bytes(b_b)
    (arch_dir / f'lifecycle-{issue_b}.json').write_bytes(b_lb)

    rec['status'] = 'COMPLETE'
    rec['steps'] = [
        {
            'step': 'A', 'issue': issue_a, 'phase': 'RELEASED',
            'archive_sha256': _sha256_bytes(b_a),
            'lifecycle_archive_sha256': _sha256_bytes(b_la),
            'dispatch_confirmed_at': '2026-12-24T23:16:00Z',
        },
        {
            'step': 'B', 'issue': issue_b, 'phase': 'RELEASED',
            'archive_sha256': _sha256_bytes(b_b),
            'lifecycle_archive_sha256': _sha256_bytes(b_lb),
            'dispatch_confirmed_at': '2026-12-24T23:17:00Z',
        },
    ]
    rec['history'] = [
        {'step': 'A', 'to': 'RESERVED'},
        {'step': 'A', 'to': 'RELEASED'},
        {'step': 'B', 'to': 'RESERVED'},
        {'step': 'B', 'to': 'RELEASED'},
    ]
    c2 = sqlite3.connect(str(auth_db))
    try:
        c2.execute('UPDATE meta SET record=? WHERE id=1;', (json.dumps(rec),))
        c2.commit()
    finally:
        c2.close()
    return auth_db


class TestRealPermitV3BindingR01(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_real_prm_'))
        self.clock = _FixedClock('2026-12-24T23:15:00Z')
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
        self.bridge = ProducerV3Bridge(
            store=self.store,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            authority_verifier=SyntheticMockOwnerVerifier(b'UNUSED_SYNTHETIC_KEY_32BYTES_OK!'),
            trusted_clock=self.clock,
        )
        self.pub_cb_db = self.tmp / 'publisher_callback.db'
        self.rx_cb_db = self.tmp / 'receiver_callback.db'
        self.ingress_db = self.tmp / 'ingress.db'
        self.transport_dir = self.tmp / 'transport_outbox'

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _prepare_proposal_and_active_r04(self, idx: int, *, expires_at: str = '2026-12-24T23:45:00Z', status: str = 'LIVE_PERMIT_ACTIVE', step_a_phase: str = 'NEW') -> dict:
        task_id = f'SYNTH-RPRM-R01-{idx:03d}'
        permit_id = f'PRM-REALV30000{idx:04d}'
        session_id = str(uuid.uuid4())
        db_uuid = str(uuid.uuid4())
        plan_sha = _sha256_bytes(f'rprm-plan-{idx}'.encode('utf-8'))
        cand_sha = _sha256_bytes(f'rprm-cand-{idx}'.encode('utf-8'))

        prop = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID,
            issue_id=98000 + idx,
            issue_number=600 + idx,
            body_bytes=_make_proposal_body(task_id),
        )
        tag = compute_proposal_plan_tag(task_id, prop['canonical_digest'])
        plan_obj = {
            'version': 1,
            'mode': 'LIVE_PROPOSAL_NOT_AUTHORIZED',
            'plan_id': f'AB84D-LIVE-{tag}',
            'repository': OPERATIONAL_REPO,
            'repository_id': OPERATIONAL_REPO_ID,
            'candidate_sha256': cand_sha,
            'created_at': '2026-12-24T23:10:00Z',
            'expires_at': expires_at,
            'steps': [
                {'step': 'A', 'task_id': f'AB7-AB84D-LIVE-{tag}-A', 'nonce': 'a' * 32, 'task_type': 'echo_ping', 'after': 'START'},
                {'step': 'B', 'task_id': f'AB7-AB84D-LIVE-{tag}-B', 'nonce': 'b' * 32, 'task_type': 'echo_ping', 'after': 'A_VERIFIED_AND_RELEASED'},
            ],
        }
        plan_sha = compute_r04_plan_sha256(plan_obj)
        permit = _make_r04_permit_dict(
            permit_id=permit_id,
            session_id=session_id,
            db_uuid=db_uuid,
            plan_sha=plan_sha,
            cand_sha=cand_sha,
            expires_at=expires_at,
        )
        ws, auth_db = _write_r04_authority_active(
            self.tmp,
            session_id=session_id,
            db_uuid=db_uuid,
            plan_sha=plan_sha,
            cand_sha=cand_sha,
            permit=permit if status != 'READY_NO_DISPATCH' else None,
            status=status,
            step_a_phase=step_a_phase,
        )
        return {
            'task_id': task_id,
            'permit_id': permit_id,
            'session_id': session_id,
            'db_uuid': db_uuid,
            'plan_sha': plan_sha,
            'plan_obj': plan_obj,
            'cand_sha': cand_sha,
            'permit': permit,
            'ws': ws,
            'auth_db': auth_db,
        }

    def test_01_valid_r04_live_permit_full_offline_e2e_chain(self):
        t0 = time.perf_counter()
        fx = self._prepare_proposal_and_active_r04(1)

        bound = self.bridge.admit_and_reserve_with_r04_live_permit(
            task_id=fx['task_id'],
            authority_db_path=fx['auth_db'],
            permit_evidence=fx['permit'],
            plan_obj=fx['plan_obj'],
            expected_session_id=fx['session_id'],
            expected_authority_db_uuid=fx['db_uuid'],
            expected_plan_sha256=fx['plan_sha'],
            expected_candidate_sha256=fx['cand_sha'],
        )
        self.assertEqual(bound['verified_permit']['authorization_origin'], R04_LIVE_AUTH_ORIGIN)
        self.assertEqual(bound['handoff']['state'], 'HANDOFF_RESERVED')

        dispatches = {'n': 0}

        def _runner(_h: dict) -> Path:
            dispatches['n'] += 1
            return _complete_r04_authority_fixture(fx['ws'], fx['auth_db'], issue_a=500, issue_b=501)

        exec_res = self.bridge.execute_and_reconcile_synthetic(
            task_id=fx['task_id'],
            expected_session_id=fx['session_id'],
            synthetic_runner_fn=_runner,
        )
        self.assertEqual(exec_res['reconciliation']['state'], 'COMPLETE')
        self.assertEqual(dispatches['n'], 1)

        pub = publish_r04_session_callback(
            authority_db_path=fx['auth_db'],
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            callback_db_path=self.pub_cb_db,
            outbox_dir=self.transport_dir,
            trusted_clock=self.clock,
        )
        self.assertEqual(pub['status'], 'PUBLISHED_VERIFIED')

        rx = CallbackIngressReceiver(
            ingress_db_path=self.ingress_db,
            callback_db_path=self.rx_cb_db,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            trusted_clock=self.clock,
        )
        ing = rx.ingest_callback_file(
            inbox_dir=self.transport_dir,
            callback_file=rx.detect_callback_files(self.transport_dir)[0],
            authority_db_path=fx['auth_db'],
            stability_interval_sec=0.01,
        )
        elapsed = round(time.perf_counter() - t0, 4)
        self.assertEqual(ing['status'], 'INGESTED_ACKED')
        self.assertEqual(ing['worker_executions'], 0)

        EVIDENCE_OUT.write_text(
            json.dumps(
                {
                    'authorization_origin': R04_LIVE_AUTH_ORIGIN,
                    'task_id': fx['task_id'],
                    'permit_id': fx['permit_id'],
                    'session_id': fx['session_id'],
                    'dispatches': dispatches['n'],
                    'publisher_status': pub['status'],
                    'ingress_status': ing['status'],
                    'ack_id': ing['ack_id'],
                    'elapsed_sec': elapsed,
                },
                indent=2,
                sort_keys=True,
            )
            + '\n',
            encoding='utf-8',
        )

    def test_02_missing_and_forged_permit_rejected(self):
        fx = self._prepare_proposal_and_active_r04(2)
        with self.assertRaises(ProducerBridgeError) as cm1:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx['task_id'], authority_db_path=fx['auth_db'], permit_evidence=None, plan_obj=fx['plan_obj'],
                expected_session_id=fx['session_id'], expected_authority_db_uuid=fx['db_uuid'],
                expected_plan_sha256=fx['plan_sha'], expected_candidate_sha256=fx['cand_sha'],
            )
        self.assertIn('R04_PERMIT_MISSING', str(cm1.exception))

        forged = {**fx['permit'], 'consent_proof_sha256': 'f' * 64}
        with self.assertRaises(ProducerBridgeError) as cm2:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx['task_id'], authority_db_path=fx['auth_db'], permit_evidence=forged, plan_obj=fx['plan_obj'],
                expected_session_id=fx['session_id'], expected_authority_db_uuid=fx['db_uuid'],
                expected_plan_sha256=fx['plan_sha'], expected_candidate_sha256=fx['cand_sha'],
            )
        self.assertIn('R04_PERMIT_FORGED_OR_MISMATCHED', str(cm2.exception))

        # READY_NO_DISPATCH authority.db (no permit activated)
        fx_unact = self._prepare_proposal_and_active_r04(3, status='READY_NO_DISPATCH')
        with self.assertRaises(ProducerBridgeError) as cm3:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx_unact['task_id'], authority_db_path=fx_unact['auth_db'], permit_evidence=fx_unact['permit'], plan_obj=fx_unact['plan_obj'],
                expected_session_id=fx_unact['session_id'], expected_authority_db_uuid=fx_unact['db_uuid'],
                expected_plan_sha256=fx_unact['plan_sha'], expected_candidate_sha256=fx_unact['cand_sha'],
            )
        self.assertIn('R04_AUTHORITY_STATUS_NOT_ACTIVE:READY_NO_DISPATCH', str(cm3.exception))

    def test_03_verification_only_receipt_rejected(self):
        fx = self._prepare_proposal_and_active_r04(4)
        ver_only_receipt = {
            'consent_id': 'CNS-48f597e2c23d5e8a3f879d1e',
            'consent_type': 'OWNER_FOREGROUND_VERIFICATION_ONLY',
            'verification_source': 'WINDOWS_FOREGROUND_CONSOLE',
            'scope': {'executable': False, 'live_authorized': False, 'dispatch_authorized': False},
        }
        with self.assertRaises(ProducerBridgeError) as cm:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx['task_id'], authority_db_path=fx['auth_db'], permit_evidence=ver_only_receipt, plan_obj=fx['plan_obj'],
                expected_session_id=fx['session_id'], expected_authority_db_uuid=fx['db_uuid'],
                expected_plan_sha256=fx['plan_sha'], expected_candidate_sha256=fx['cand_sha'],
            )
        self.assertIn('VERIFICATION_ONLY_RECEIPT_FORBIDDEN', str(cm.exception))

    def test_04_expired_and_consumed_permit_rejected(self):
        # Expired
        fx_exp = self._prepare_proposal_and_active_r04(5, expires_at='2026-12-24T23:14:00Z')
        with self.assertRaises(ProducerBridgeError) as cm1:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx_exp['task_id'], authority_db_path=fx_exp['auth_db'], permit_evidence=fx_exp['permit'], plan_obj=fx_exp['plan_obj'],
                expected_session_id=fx_exp['session_id'], expected_authority_db_uuid=fx_exp['db_uuid'],
                expected_plan_sha256=fx_exp['plan_sha'], expected_candidate_sha256=fx_exp['cand_sha'],
            )
        self.assertIn('R04_PERMIT_EXPIRED', str(cm1.exception))

        # Already dispatched / consumed step A
        fx_disp = self._prepare_proposal_and_active_r04(6, step_a_phase='ISSUE_RESERVED')
        with self.assertRaises(ProducerBridgeError) as cm2:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx_disp['task_id'], authority_db_path=fx_disp['auth_db'], permit_evidence=fx_disp['permit'], plan_obj=fx_disp['plan_obj'],
                expected_session_id=fx_disp['session_id'], expected_authority_db_uuid=fx_disp['db_uuid'],
                expected_plan_sha256=fx_disp['plan_sha'], expected_candidate_sha256=fx_disp['cand_sha'],
            )
        self.assertIn('R04_PERMIT_ALREADY_CONSUMED_OR_DISPATCHED', str(cm2.exception))

    def test_05_wrong_task_session_plan_candidate_binding_rejected(self):
        fx = self._prepare_proposal_and_active_r04(7)
        with self.assertRaises(ProducerBridgeError) as cm_t:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id='SYNTH-WRONG-TASK', authority_db_path=fx['auth_db'], permit_evidence=fx['permit'], plan_obj=fx['plan_obj'],
                expected_session_id=fx['session_id'], expected_authority_db_uuid=fx['db_uuid'],
                expected_plan_sha256=fx['plan_sha'], expected_candidate_sha256=fx['cand_sha'],
            )
        self.assertIn('PROPOSAL_NOT_FOUND_IN_V3', str(cm_t.exception))

        with self.assertRaises(ProducerBridgeError) as cm_s:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx['task_id'], authority_db_path=fx['auth_db'], permit_evidence=fx['permit'], plan_obj=fx['plan_obj'],
                expected_session_id=str(uuid.uuid4()), expected_authority_db_uuid=fx['db_uuid'],
                expected_plan_sha256=fx['plan_sha'], expected_candidate_sha256=fx['cand_sha'],
            )
        self.assertIn('R04_PERMIT_SESSION_BINDING_MISMATCH', str(cm_s.exception))

        with self.assertRaises(ProducerBridgeError) as cm_p:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx['task_id'], authority_db_path=fx['auth_db'], permit_evidence=fx['permit'], plan_obj=fx['plan_obj'],
                expected_session_id=fx['session_id'], expected_authority_db_uuid=fx['db_uuid'],
                expected_plan_sha256='0' * 64, expected_candidate_sha256=fx['cand_sha'],
            )
        self.assertIn('R04_PERMIT_PLAN_BINDING_MISMATCH', str(cm_p.exception))

        with self.assertRaises(ProducerBridgeError) as cm_c:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx['task_id'], authority_db_path=fx['auth_db'], permit_evidence=fx['permit'], plan_obj=fx['plan_obj'],
                expected_session_id=fx['session_id'], expected_authority_db_uuid=fx['db_uuid'],
                expected_plan_sha256=fx['plan_sha'], expected_candidate_sha256='1' * 64,
            )
        self.assertIn('R04_PERMIT_CANDIDATE_BINDING_MISMATCH', str(cm_c.exception))

    def test_06_duplicate_admission_rejected(self):
        fx = self._prepare_proposal_and_active_r04(8)
        self.bridge.admit_and_reserve_with_r04_live_permit(
            task_id=fx['task_id'], authority_db_path=fx['auth_db'], permit_evidence=fx['permit'], plan_obj=fx['plan_obj'],
            expected_session_id=fx['session_id'], expected_authority_db_uuid=fx['db_uuid'],
            expected_plan_sha256=fx['plan_sha'], expected_candidate_sha256=fx['cand_sha'],
        )
        with self.assertRaises(ProducerBridgeError) as cm:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx['task_id'], authority_db_path=fx['auth_db'], permit_evidence=fx['permit'], plan_obj=fx['plan_obj'],
                expected_session_id=fx['session_id'], expected_authority_db_uuid=fx['db_uuid'],
                expected_plan_sha256=fx['plan_sha'], expected_candidate_sha256=fx['cand_sha'],
            )
        self.assertIn('PROPOSAL_NOT_RESERVED:ADMITTED', str(cm.exception))

    def test_07_crash_restart_before_and_after_execution_zero_duplicate_dispatch(self):
        # 7a: Crash after V3 admission, before handoff reservation -> restart finishes via recover_handoff_from_r04_authority
        fx_pre = self._prepare_proposal_and_active_r04(9)
        with self.assertRaises(RuntimeError):
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=fx_pre['task_id'], authority_db_path=fx_pre['auth_db'], permit_evidence=fx_pre['permit'], plan_obj=fx_pre['plan_obj'],
                expected_session_id=fx_pre['session_id'], expected_authority_db_uuid=fx_pre['db_uuid'],
                expected_plan_sha256=fx_pre['plan_sha'], expected_candidate_sha256=fx_pre['cand_sha'],
                _fault_after_admission=True,
            )
        h_ok = self.bridge.recover_handoff_from_r04_authority(
            task_id=fx_pre['task_id'],
            authority_db_path=fx_pre['auth_db'],
            permit_evidence=fx_pre['permit'],
            plan_obj=fx_pre['plan_obj'],
        )
        self.assertEqual(h_ok['state'], 'HANDOFF_RESERVED')

        # 7b: Crash AFTER synthetic execution, BEFORE V3 reconcile -> fresh OS process recovers without re-exec
        dispatches = {'n': 0}

        def _runner(_h: dict) -> Path:
            dispatches['n'] += 1
            return _complete_r04_authority_fixture(fx_pre['ws'], fx_pre['auth_db'], issue_a=510, issue_b=511)

        with self.assertRaises(RuntimeError):
            self.bridge.execute_and_reconcile_synthetic(
                task_id=fx_pre['task_id'],
                expected_session_id=fx_pre['session_id'],
                synthetic_runner_fn=_runner,
                _fault='CRASH_AFTER_RUNNER_BEFORE_RECONCILE',
            )
        self.assertEqual(dispatches['n'], 1)

        code = (
            'import json, sys\n'
            f'sys.path.insert(0, {str(HERE)!r})\n'
            'from admission_gate import SyntheticMockOwnerVerifier\n'
            'from provenance_store_v3 import ProvenanceStoreV3\n'
            'from producer_v3_bridge import ProducerV3Bridge\n'
            f'store = ProvenanceStoreV3({str(self.anchor_path)!r}, expected_anchor_sha256={self.anchor_sha!r})\n'
            f'br = ProducerV3Bridge(store=store, anchor_path={str(self.anchor_path)!r}, '
            f'expected_anchor_sha256={self.anchor_sha!r}, '
            'authority_verifier=SyntheticMockOwnerVerifier(b"UNUSED_SYNTHETIC_KEY_32BYTES_OK!"))\n'
            f'res = br.recover_without_reexecution(task_id={fx_pre["task_id"]!r}, authority_db_path={str(fx_pre["auth_db"])!r})\n'
            'print(json.dumps(res))\n'
        )
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        p = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        rec = json.loads(p.stdout.strip())
        self.assertEqual(rec['state'], 'COMPLETE')
        self.assertFalse(rec['worker_reexecuted'])
        self.assertEqual(dispatches['n'], 1)

        with self.assertRaises(PermissionError) as cm_net:
            socket.create_connection(('api.github.com', 443), timeout=1)
        self.assertIn('OFFLINE_GUARD_EXTERNAL_NETWORK', str(cm_net.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
