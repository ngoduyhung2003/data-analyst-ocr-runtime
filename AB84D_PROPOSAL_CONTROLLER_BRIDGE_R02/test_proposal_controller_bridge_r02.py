"""Offline End-to-End Sandbox & BRIDGE-01 Adversarial Tests for Proposal Controller Bridge R02.

Proves authoritative proposal -> admission -> handoff -> R04 Controller AuthorityStore binding:
- Actual R04 Controller session and canonical plan prepared BEFORE handoff reservation.
- Actual session_id and plan_sha256 derived directly from R04 AuthorityStore / manifest.
- Pre-execution and post-execution readback read authority.db directly in read-only SQLite mode.
- Fabricated caller result dicts cannot satisfy authoritative readback.
- All 4 archive SHA-256 hashes verified against AuthorityStore steps before COMPLETE_MOCKED.
- Terminal DB UPDATE verifies rowcount == 1.
"""
import concurrent.futures
import hashlib
import json
import os
import pathlib
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest import mock

BRIDGE_DIR = pathlib.Path(__file__).resolve().parent
R04_COPY_DIR = BRIDGE_DIR / 'r04_runtime'
GUARD_DIR = BRIDGE_DIR / 'offline_test_guard'

for p in (str(GUARD_DIR), str(BRIDGE_DIR), str(R04_COPY_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import sitecustomize  # noqa: F401 - activates offline audit hook

import proposal_registry as pr
import admission_gate as ag
import proposal_handoff_adapter as pha

import unified_live_candidate as ulc
import operational_lifecycle_hooks as hooks
from operational_dispatch import AgentAPIDispatchAdapter
from metered_legacy_slot import dumps, slot
from runtime_adapter import expected_wire
import AB74_LIFECYCLE_PROBE_V3_2 as life
import test_http_ack_recovery_r02 as harness_module
from test_http_ack_recovery_r02 import _FakeHTTPResponse, _ScriptedHTTPSConnectionFactory
from test_ready_lifecycle_hardening_r01 import T1
from test_unified_live_candidate import _step_wire_replies

NOW = '2026-12-23T04:00:00Z'
FUTURE = '2026-12-23T04:30:00Z'
MOCK_SECRET = b'SYNTHETIC_BRIDGE_R02_SECRET_KEY_32B!'
ORCH07_BODY = b'{"task_id":"RES-AB-DOT-ORCH07","operation":"echo_ping","synthetic":true,"live_authorized":false,"dispatch_authorized":false}'


class SyntheticClock:
    def __init__(self, ts: str):
        self.ts = ts
    def now_utc(self) -> str:
        return self.ts


def _make_body(task_id='SYNTH-BRIDGE-R02-01', expires_at=FUTURE):
    return json.dumps({
        'task_id': task_id,
        'operation': 'echo_ping',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': expires_at,
    }, separators=(',', ':')).encode('utf-8')


class _PreparedR04Session:
    """Prepares an actual isolated R04 Controller session BEFORE handoff reservation
    so session_id, plan_sha256, and authority.db are authoritative R04 artifacts.
    """

    def __init__(self, tmp_dir: str):
        self.tmp_dir = tmp_dir
        self.harness = harness_module.TestHttpAckRecoveryR02()
        (
            self.sdir, self.ws, self.plan, self.manifest, self.store, self.journal,
            self.wire, self.transport, self.ctrl, self.cl, self.wl, _, self.pdir, self.pins, self.env,
        ) = self.harness._make_active_controller_env(tmp_dir)
        self.authority_db_path = pathlib.Path(self.manifest['authority_db_path'])
        self.session_id = self.manifest['session_id']
        self.plan_sha256 = self.manifest['plan_sha256']
        self.dispatch_count = 0

    def execute(self, *, tamper_archive: bool = False) -> dict:
        prior, bpath, pin, oib = self.harness._make_prior_18_patch(self.tmp_dir)
        a_replies, a_done = _step_wire_replies(self.plan, 'A', 20, 900020, 990020, prior, T1, T1, T1)
        b_replies, _ = _step_wire_replies(self.plan, 'B', 21, 900021, 990021, prior + [a_done], T1, T1, T1)
        responses = []
        for status, _, raw, _ in a_replies + b_replies:
            headers = {'Content-Encoding': 'identity'}
            if status == 201:
                obj = json.loads(raw)
                headers['Location'] = ulc.BASE + (
                    '/issues/' + str(obj['number']) if 'number' in obj else '/issues/comments/' + str(obj['id'])
                )
                headers['Link'] = '<https://example.invalid/never-follow>; rel="related"'
            responses.append(_FakeHTTPResponse(status, raw, headers))
        factory = _ScriptedHTTPSConnectionFactory(responses)
        watcher = ulc.UnifiedWatcher(
            self.manifest, self.plan, self.pdir, store=self.store, lease=self.wl, clock=lambda: T1,
            env=self.env, which=lambda _: 'mock_agentapi', expected_sidecar_id=self.pins.expected_sidecar_id,
        )
        adapter = AgentAPIDispatchAdapter(
            store=self.store, manifest=self.manifest, plan=self.plan, authority_bundle=self.wire._authority_bundle,
            allow_live_dispatch=True, which=lambda _: 'mock_agentapi',
        )
        dispatched = []

        def fake_process(cmd, **kwargs):
            step = 'AB'[len(dispatched)]
            s = self.plan['steps']['AB'.index(step)]
            result = expected_wire(s, T1)
            content = dumps(result)
            slot.new_file(slot.path(self.ws, slot.OUT), content)
            ev = {
                'workspacePaths': [str(self.ws)],
                'lastUserInput': cmd[-1],
                'conversationId': str(uuid.uuid4()),
                'toolCall': {'name': 'write_file', 'args': {'Path': str(self.ws / slot.OUT), 'Overwrite': False, 'Content': content}},
            }
            assert hooks.post(ev, self.ws) == 'POST_ACCEPTED'
            assert hooks.stop({**ev, 'fullyIdle': True, 'terminationReason': life.DONE, 'continuationActive': False}, self.ws) == 'STOP_ACCEPTED'
            dispatched.append(step)
            self.dispatch_count += 1
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
             mock.patch.dict(oib.ISSUE_17_PIN, pin[0]), \
             mock.patch.dict(oib.ISSUE_18_PIN, pin[1]), \
             mock.patch.dict(oib.ISSUE_19_PIN, pin[2]), \
             mock.patch('http.client.HTTPSConnection', side_effect=factory), \
             mock.patch('socket.create_connection', side_effect=AssertionError('REAL_NETWORK_FORBIDDEN')), \
             mock.patch.dict(os.environ, self.env, clear=True), \
             mock.patch('operational_dispatch.subprocess.run', side_effect=fake_process), \
             mock.patch.object(slot, 'now', return_value=ulc.timestamp(T1)):
            for step in 'AB':
                self.ctrl.begin_step(step)
                watcher.dispatch_step(step, dispatch_adapter=adapter, operational_mode=True)
                self.ctrl.finish_step(step)

        arch_dir = self.ws / 'state' / 'AB7_slot_archive'
        if tamper_archive:
            (arch_dir / 'issue-20.json').write_text('{"tampered": true}', encoding='utf-8')
        return {
            'archive_dir': str(arch_dir),
            'journal_counts': self.journal.status()['counts'],
            'journal_unsettled': self.journal.status()['unsettled'],
            'slot_empty': self.ctrl._slot_empty(),
        }

    def close(self):
        self.wl.release()
        self.cl.release()


def _verify_4_archives(ctrl_out: dict, post_auth: dict) -> dict[str, str]:
    arch_dir = pathlib.Path(ctrl_out['archive_dir'])
    a_step, b_step = post_auth['steps'][0], post_auth['steps'][1]
    out = {}
    for key, fname, expected_sha in [
        ('archive_a_sha256', 'issue-20.json', a_step.get('archive_sha256')),
        ('lifecycle_a_sha256', 'lifecycle-20.json', a_step.get('lifecycle_archive_sha256')),
        ('archive_b_sha256', 'issue-21.json', b_step.get('archive_sha256')),
        ('lifecycle_b_sha256', 'lifecycle-21.json', b_step.get('lifecycle_archive_sha256')),
    ]:
        p = arch_dir / fname
        if not p.is_file():
            raise pha.HandoffError(f'ARCHIVE_MISSING:{fname}')
        actual = hashlib.sha256(p.read_bytes()).hexdigest()
        if actual != expected_sha:
            raise pha.HandoffError(f'ARCHIVE_INTEGRITY_FAILED:{fname}')
        out[key] = actual
    return out


class TestProposalControllerBridgeR02(unittest.TestCase):
    def _setup_bridge(self, tmp, now=NOW):
        db = pathlib.Path(tmp) / 'bridge.db'
        clock = SyntheticClock(now)
        verifier = ag.SyntheticMockOwnerVerifier(MOCK_SECRET)
        gate = ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=clock)
        adapter = pha.ProposalHandoffAdapter(gate, trusted_clock=clock)
        return db, clock, verifier, gate, adapter

    def _register_and_admit(self, gate, verifier, task_id='SYNTH-R02-01', issue_id=9801, issue_number=101, permit_id='PRM-BRIDGER02001'):
        rec = gate.registry.register(
            repository_id=pr.PROPOSAL_REPO_ID, issue_id=issue_id, issue_number=issue_number,
            body_bytes=_make_body(task_id, expires_at=FUTURE), now_utc=NOW,
        )
        p = verifier.issue_synthetic_receipt(
            permit_id=permit_id, repository_id=rec['repository_id'], issue_id=rec['issue_id'],
            task_id=rec['task_id'], payload_sha256=rec['payload_sha256'],
            canonical_digest=rec['canonical_digest'], expires_at=FUTURE,
        )
        cand = gate.admit(task_id=task_id, permit_evidence=p)
        return rec, p, cand

    # --- 1. E2E WITH TRUE AUTHORITATIVE R04 SESSION & PLAN BINDING (BRIDGE-01) ---
    def test_01_e2e_authoritative_r04_session_plan_binding_complete_and_4_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-E2E-R02')
            r04_sess = _PreparedR04Session(tmp)
            try:
                # Derive actual session_id & plan_sha256 directly from AuthorityStore BEFORE handoff
                pre_db = pha.read_authoritative_controller_state(r04_sess.authority_db_path)
                self.assertEqual(pre_db['session_id'], r04_sess.session_id)
                self.assertEqual(pre_db['plan_sha256'], r04_sess.plan_sha256)

                ctrl_meta = {}
                def runner(_binding):
                    out = r04_sess.execute()
                    ctrl_meta.update(out)
                    return out

                res = adapter.execute_sandbox_handoff(
                    task_id='SYNTH-E2E-R02',
                    session_id=pre_db['session_id'],
                    plan_sha256=pre_db['plan_sha256'],
                    authority_db_path=r04_sess.authority_db_path,
                    runner_fn=runner,
                    verify_archives_fn=_verify_4_archives,
                )
                self.assertEqual(res['status'], 'COMPLETE_MOCKED')
                self.assertEqual(res['authoritative_session_id'], r04_sess.session_id)
                self.assertEqual(res['authoritative_plan_sha256'], r04_sess.plan_sha256)
                self.assertEqual(res['controller_status'], 'COMPLETE')
                self.assertEqual(set(res['archives'].keys()), set(pha.REQUIRED_ARCHIVE_KEYS))
                self.assertEqual(ctrl_meta['journal_counts'], {'GET': 24, 'ISSUE_POST': 2, 'COMMENT_POST': 2})
                self.assertEqual(ctrl_meta['journal_unsettled'], 0)
                self.assertTrue(ctrl_meta['slot_empty'])
                self.assertEqual(r04_sess.dispatch_count, 2)
                row = adapter.get_handoff('SYNTH-E2E-R02')
                self.assertEqual(row['status'], 'COMPLETE_MOCKED')
                self.assertEqual(row['session_id'], r04_sess.session_id)
                self.assertEqual(row['plan_sha256'], r04_sess.plan_sha256)
                self.assertEqual(row['archive_a_sha256'], res['archives']['archive_a_sha256'])
                self.assertEqual(row['lifecycle_b_sha256'], res['archives']['lifecycle_b_sha256'])
            finally:
                r04_sess.close()

    # --- 2..15. PRESERVED R01 REGRESSION TESTS ---
    def test_02_historical_orch07_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            rec = gate.registry.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=pr.ORCH07_ISSUE_ID, issue_number=1, body_bytes=ORCH07_BODY, expected_payload_sha256=pr.ORCH07_PAYLOAD_SHA256, now_utc=NOW)
            p = verifier.issue_synthetic_receipt(permit_id='PRM-ORCH07000001', repository_id=rec['repository_id'], issue_id=rec['issue_id'], task_id=rec['task_id'], payload_sha256=rec['payload_sha256'], canonical_digest=rec['canonical_digest'], expires_at=FUTURE)
            with self.assertRaisesRegex(ag.AdmissionError, 'HISTORICAL_EVIDENCE_NOT_ADMITTABLE'):
                gate.admit(task_id=pr.ORCH07_TASK_ID, permit_evidence=p)
            with self.assertRaisesRegex(pha.HandoffError, 'ADMISSION_NOT_FOUND'):
                adapter.reserve_handoff(task_id=pr.ORCH07_TASK_ID, session_id='s1', plan_sha256='b' * 64)

    def test_03_duplicate_proposal_admission_and_handoff_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            b = _make_body('SYNTH-DUP')
            gate.registry.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9802, issue_number=102, body_bytes=b, now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'DUPLICATE_PROPOSAL'):
                gate.registry.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9803, issue_number=103, body_bytes=b, now_utc=NOW)
            rec, _, _ = self._register_and_admit(gate, verifier, 'SYNTH-DUP2', 9804, 104, 'PRM-DUP200000001')
            with self.assertRaisesRegex(ag.AdmissionError, 'DUPLICATE_ADMISSION_REJECTED'):
                gate.admit(task_id='SYNTH-DUP2', permit_evidence=verifier.issue_synthetic_receipt(permit_id='PRM-DUP200000002', repository_id=rec['repository_id'], issue_id=rec['issue_id'], task_id=rec['task_id'], payload_sha256=rec['payload_sha256'], canonical_digest=rec['canonical_digest'], expires_at=FUTURE))
            r04_sess = _PreparedR04Session(tmp)
            try:
                adapter.execute_sandbox_handoff(
                    task_id='SYNTH-DUP2', session_id=r04_sess.session_id, plan_sha256=r04_sess.plan_sha256,
                    authority_db_path=r04_sess.authority_db_path, runner_fn=lambda _: r04_sess.execute(), verify_archives_fn=_verify_4_archives,
                )
                with self.assertRaisesRegex(pha.HandoffError, 'DUPLICATE_HANDOFF_REJECTED'):
                    adapter.reserve_handoff(task_id='SYNTH-DUP2', session_id='other-sess', plan_sha256='d' * 64)
            finally:
                r04_sess.close()

    def test_04_replay_after_restart_and_concurrent_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-RESTART', 9805, 105, 'PRM-RESTART00001')
            adapter.reserve_handoff(task_id='SYNTH-RESTART', session_id='sess-r', plan_sha256='e' * 64)
            child = (
                f"import sys; sys.path.insert(0, {str(BRIDGE_DIR)!r}); "
                "import admission_gate as ag, proposal_handoff_adapter as pha; "
                f"v = ag.SyntheticMockOwnerVerifier({MOCK_SECRET!r}); "
                f"c = type('C', (), {{'now_utc': lambda self: {NOW!r}}})(); "
                f"g = ag.ProposalAdmissionGate({str(db)!r}, authority_verifier=v, trusted_clock=c); "
                "pha.ProposalHandoffAdapter(g, trusted_clock=c).reserve_handoff(task_id='SYNTH-RESTART', session_id='sess-r2', plan_sha256='f'*64)"
            )
            res = subprocess.run([sys.executable, '-B', '-c', child], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn('HANDOFF_UNCERTAIN_NO_RETRY', res.stderr)

            self._register_and_admit(gate, verifier, 'SYNTH-CONCH', 9806, 106, 'PRM-CONCH0000001')
            wins, rej = 0, 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                def _w(i):
                    c = SyntheticClock(NOW)
                    g = ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=c)
                    return pha.ProposalHandoffAdapter(g, trusted_clock=c).reserve_handoff(task_id='SYNTH-CONCH', session_id=f'cs-{i}', plan_sha256='1' * 64)
                for f in [ex.submit(_w, i) for i in range(6)]:
                    try:
                        if f.result()['status'] == 'HANDOFF_RESERVED':
                            wins += 1
                    except pha.HandoffError:
                        rej += 1
            self.assertEqual((wins, rej), (1, 5))

    def test_05_mutation_expiry_and_production_mode_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, clock, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-MUT', 9807, 107, 'PRM-MUT000000001')
            with self.assertRaisesRegex(pha.HandoffError, 'SYNTHETIC_MOCK_AUTHORITY_FORBIDDEN_IN_PRODUCTION'):
                adapter.reserve_handoff(task_id='SYNTH-MUT', session_id='sp1', plan_sha256='2' * 64, production_mode=True)
            conn = sqlite3.connect(str(db))
            conn.execute("UPDATE proposals SET payload_sha256 = ? WHERE task_id = 'SYNTH-MUT';", ('9' * 64,))
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(pha.HandoffError, 'PROPOSAL_MUTATED_AFTER_ADMISSION'):
                adapter.reserve_handoff(task_id='SYNTH-MUT', session_id='sp2', plan_sha256='2' * 64)
            self._register_and_admit(gate, verifier, 'SYNTH-EXPH', 9808, 108, 'PRM-EXPH00000001')
            clock.ts = FUTURE
            with self.assertRaisesRegex(pha.HandoffError, 'PROPOSAL_EXPIRED_BEFORE_HANDOFF'):
                adapter.reserve_handoff(task_id='SYNTH-EXPH', session_id='sp3', plan_sha256='3' * 64)

    def test_06_crash_after_reserve_and_uncertain_controller_no_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-CRASHH', 9809, 109, 'PRM-CRASHH000001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                runs = {'n': 0}
                def _run(_):
                    runs['n'] += 1
                    return {}
                with self.assertRaisesRegex(RuntimeError, 'CRASH'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-CRASHH', session_id=r04_sess.session_id, plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path, runner_fn=_run, verify_archives_fn=_verify_4_archives,
                        _fault_after_reserve_hook=lambda: (_ for _ in ()).throw(RuntimeError('CRASH')),
                    )
                self.assertEqual(runs['n'], 0)
                with self.assertRaisesRegex(pha.HandoffError, 'HANDOFF_UNCERTAIN_NO_RETRY'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-CRASHH', session_id='other', plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path, runner_fn=_run, verify_archives_fn=_verify_4_archives,
                    )
                self.assertEqual(runs['n'], 0)
            finally:
                r04_sess.close()

    # --- BRIDGE-01 SPECIFIC ADVERSARIAL TESTS ---
    def test_07_bridge01_different_controller_session_rejected_zero_dispatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-DIFFSESS', 9810, 110, 'PRM-DIFFSESS0001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                with self.assertRaisesRegex(pha.HandoffError, 'PRE_EXECUTION_AUTHORITY_BINDING_MISMATCH'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-DIFFSESS',
                        session_id='wrong-session-id-not-in-authority-db',
                        plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path,
                        runner_fn=lambda _: r04_sess.execute(),
                        verify_archives_fn=_verify_4_archives,
                    )
                self.assertEqual(r04_sess.dispatch_count, 0)
                self.assertEqual(adapter.get_handoff('SYNTH-DIFFSESS')['status'], 'HALT_UNCERTAIN_NO_RETRY')
            finally:
                r04_sess.close()

    def test_08_bridge01_different_controller_plan_rejected_zero_dispatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-DIFFPLAN', 9811, 111, 'PRM-DIFFPLAN0001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                with self.assertRaisesRegex(pha.HandoffError, 'PRE_EXECUTION_AUTHORITY_BINDING_MISMATCH'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-DIFFPLAN',
                        session_id=r04_sess.session_id,
                        plan_sha256='a' * 64,  # fabricated hash != actual R04 plan_sha256
                        authority_db_path=r04_sess.authority_db_path,
                        runner_fn=lambda _: r04_sess.execute(),
                        verify_archives_fn=_verify_4_archives,
                    )
                self.assertEqual(r04_sess.dispatch_count, 0)
                self.assertEqual(adapter.get_handoff('SYNTH-DIFFPLAN')['status'], 'HALT_UNCERTAIN_NO_RETRY')
            finally:
                r04_sess.close()

    def test_09_bridge01_fabricated_caller_result_dict_cannot_satisfy_authority_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-FABDICT', 9812, 112, 'PRM-FABDICT00001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                # Runner returns fabricated COMPLETE dict WITHOUT actually completing AuthorityStore!
                fake_runner = lambda b: {
                    'status': 'COMPLETE', 'session_id': b['session_id'], 'plan_sha256': b['plan_sha256'],
                }
                with self.assertRaisesRegex(pha.HandoffError, 'AUTHORITY_NOT_COMPLETE'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-FABDICT',
                        session_id=r04_sess.session_id,
                        plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path,
                        runner_fn=fake_runner,
                        verify_archives_fn=lambda *_: {k: '1' * 64 for k in pha.REQUIRED_ARCHIVE_KEYS},
                    )
                self.assertEqual(adapter.get_handoff('SYNTH-FABDICT')['status'], 'HALT_UNCERTAIN_NO_RETRY')
            finally:
                r04_sess.close()

    def test_10_bridge01_missing_or_malformed_archive_hashes_cannot_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-BADARCH', 9813, 113, 'PRM-BADARCH00001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                with self.assertRaisesRegex(pha.HandoffError, 'ARCHIVE_EVIDENCE_INCOMPLETE_OR_MALFORMED'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-BADARCH', session_id=r04_sess.session_id, plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path, runner_fn=lambda _: r04_sess.execute(),
                        verify_archives_fn=lambda *_: {'archive_a_sha256': '1' * 64},  # missing 3 of 4 keys!
                    )
                self.assertEqual(adapter.get_handoff('SYNTH-BADARCH')['status'], 'HALT_UNCERTAIN_NO_RETRY')
            finally:
                r04_sess.close()

        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-MALARCH', 9814, 114, 'PRM-MALARCH00001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                with self.assertRaisesRegex(pha.HandoffError, 'ARCHIVE_HASH_MALFORMED'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-MALARCH', session_id=r04_sess.session_id, plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path, runner_fn=lambda _: r04_sess.execute(),
                        verify_archives_fn=lambda *_: {k: 'NOT-HEX-64' for k in pha.REQUIRED_ARCHIVE_KEYS},
                    )
                self.assertEqual(adapter.get_handoff('SYNTH-MALARCH')['status'], 'HALT_UNCERTAIN_NO_RETRY')
            finally:
                r04_sess.close()

    def test_11_bridge01_tampered_archive_file_halts_no_reexecution(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-TAMPARCH', 9815, 115, 'PRM-TAMPARCH0001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                with self.assertRaisesRegex(pha.HandoffError, 'ARCHIVE_INTEGRITY_FAILED'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-TAMPARCH', session_id=r04_sess.session_id, plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path,
                        runner_fn=lambda _: r04_sess.execute(tamper_archive=True),
                        verify_archives_fn=_verify_4_archives,
                    )
                self.assertEqual(r04_sess.dispatch_count, 2)
                self.assertEqual(adapter.get_handoff('SYNTH-TAMPARCH')['status'], 'HALT_UNCERTAIN_NO_RETRY')
            finally:
                r04_sess.close()

    def test_12_bridge01_failed_terminal_update_rowcount_mismatch_cannot_report_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-ROWCNT', 9816, 116, 'PRM-ROWCNT000001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                def runner_that_deletes_row(_):
                    out = r04_sess.execute()
                    # Mutate status externally so WHERE status='HANDOFF_RESERVED' matches 0 rows
                    conn = sqlite3.connect(str(db))
                    conn.execute("UPDATE handoff_sessions SET status = 'HALT_UNCERTAIN_NO_RETRY' WHERE task_id = 'SYNTH-ROWCNT';")
                    conn.commit()
                    conn.close()
                    return out
                with self.assertRaisesRegex(pha.HandoffDatabaseError, 'HANDOFF_TERMINAL_UPDATE_ROWCOUNT_MISMATCH'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-ROWCNT', session_id=r04_sess.session_id, plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path,
                        runner_fn=runner_that_deletes_row,
                        verify_archives_fn=_verify_4_archives,
                    )
            finally:
                r04_sess.close()

    def test_13_bridge01_post_execution_binding_mismatch_halts_no_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-POSTMISM', 9817, 117, 'PRM-POSTMISM0001')
            r04_sess = _PreparedR04Session(tmp)
            try:
                def runner_swaps_plan(_):
                    out = r04_sess.execute()
                    # Tamper plan_sha256 in authority.db after execution
                    conn = sqlite3.connect(str(r04_sess.authority_db_path))
                    raw = conn.execute('SELECT record FROM meta WHERE id = 1;').fetchone()[0]
                    rec = json.loads(raw.decode('utf-8') if isinstance(raw, bytes) else raw)
                    rec['plan_sha256'] = '0' * 64
                    conn.execute('UPDATE meta SET record = ? WHERE id = 1;', (json.dumps(rec).encode('utf-8'),))
                    conn.commit()
                    conn.close()
                    return out
                with self.assertRaisesRegex(pha.HandoffError, 'POST_EXECUTION_AUTHORITY_BINDING_MISMATCH'):
                    adapter.execute_sandbox_handoff(
                        task_id='SYNTH-POSTMISM', session_id=r04_sess.session_id, plan_sha256=r04_sess.plan_sha256,
                        authority_db_path=r04_sess.authority_db_path,
                        runner_fn=runner_swaps_plan, verify_archives_fn=_verify_4_archives,
                    )
                self.assertEqual(adapter.get_handoff('SYNTH-POSTMISM')['status'], 'HALT_UNCERTAIN_NO_RETRY')
                with self.assertRaisesRegex(pha.HandoffError, 'HANDOFF_UNCERTAIN_NO_RETRY'):
                    adapter.reserve_handoff(task_id='SYNTH-POSTMISM', session_id='retry-sess', plan_sha256=r04_sess.plan_sha256)
            finally:
                r04_sess.close()

    def test_14_offline_guard_blocks_real_network_and_agentapi(self):
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            socket.getaddrinfo('api.github.com', 443)
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_AGENTAPI'):
            subprocess.Popen(['agentapi_blocked_probe.exe', 'new-conversation'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
