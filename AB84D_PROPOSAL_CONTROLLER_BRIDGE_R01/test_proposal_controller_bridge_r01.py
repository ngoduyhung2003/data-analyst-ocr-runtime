"""Offline End-to-End Sandbox & Adversarial Tests for Proposal Controller Bridge R01.

Exercises actual isolated R04 Controller, AuthorityStore, AttemptJournal, UnifiedWatcher,
AgentAPIDispatchAdapter, and operational_lifecycle_hooks with mocked external boundaries.
Protected by offline_test_guard/sitecustomize.py (blocks non-loopback sockets and agentapi).
Zero real GitHub requests, zero real AgentAPI dispatches, zero real Owner Permits.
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

import sitecustomize  # noqa: F401 - ensures audit hook is active

import proposal_registry as pr
import admission_gate as ag
import proposal_handoff_adapter as pha

# Actual R04 runtime modules (from isolated copy)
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
MOCK_SECRET = b'SYNTHETIC_BRIDGE_OFFLINE_SECRET_32B!'
ORCH07_BODY = b'{"task_id":"RES-AB-DOT-ORCH07","operation":"echo_ping","synthetic":true,"live_authorized":false,"dispatch_authorized":false}'


class SyntheticClock:
    def __init__(self, ts: str):
        self.ts = ts
    def now_utc(self) -> str:
        return self.ts


def _make_body(task_id='SYNTH-BRIDGE-01', expires_at=FUTURE):
    return json.dumps({
        'task_id': task_id,
        'operation': 'echo_ping',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': expires_at,
    }, separators=(',', ':')).encode('utf-8')


def _run_r04_controller_sandbox(tmp_dir: str, binding: dict, *, tamper_archive: bool = False):
    """Execute actual R04 UnifiedController + UnifiedWatcher + AuthorityStore + Hooks
    inside an isolated temporary workspace with mocked HTTPS & subprocess boundaries.
    """
    harness = harness_module.TestHttpAckRecoveryR02()
    _, ws, plan, manifest, store, journal, wire, transport, ctrl, cl, wl, _, pdir, pins, env = (
        harness._make_active_controller_env(tmp_dir)
    )
    try:
        prior, bpath, pin, oib = harness._make_prior_18_patch(tmp_dir)
        a_replies, a_done = _step_wire_replies(plan, 'A', 20, 900020, 990020, prior, T1, T1, T1)
        b_replies, _ = _step_wire_replies(plan, 'B', 21, 900021, 990021, prior + [a_done], T1, T1, T1)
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
            manifest, plan, pdir, store=store, lease=wl, clock=lambda: T1,
            env=env, which=lambda _: 'mock_agentapi', expected_sidecar_id=pins.expected_sidecar_id,
        )
        adapter = AgentAPIDispatchAdapter(
            store=store, manifest=manifest, plan=plan, authority_bundle=wire._authority_bundle,
            allow_live_dispatch=True, which=lambda _: 'mock_agentapi',
        )
        dispatched = []

        def fake_process(cmd, **kwargs):
            step = 'AB'[len(dispatched)]
            s = plan['steps']['AB'.index(step)]
            result = expected_wire(s, T1)
            content = dumps(result)
            slot.new_file(slot.path(ws, slot.OUT), content)
            ev = {
                'workspacePaths': [str(ws)],
                'lastUserInput': cmd[-1],
                'conversationId': str(uuid.uuid4()),
                'toolCall': {'name': 'write_file', 'args': {'Path': str(ws / slot.OUT), 'Overwrite': False, 'Content': content}},
            }
            assert hooks.post(ev, ws) == 'POST_ACCEPTED'
            assert hooks.stop({**ev, 'fullyIdle': True, 'terminationReason': life.DONE, 'continuationActive': False}, ws) == 'STOP_ACCEPTED'
            dispatched.append(step)
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
             mock.patch.dict(oib.ISSUE_17_PIN, pin[0]), \
             mock.patch.dict(oib.ISSUE_18_PIN, pin[1]), \
             mock.patch.dict(oib.ISSUE_19_PIN, pin[2]), \
             mock.patch('http.client.HTTPSConnection', side_effect=factory), \
             mock.patch('socket.create_connection', side_effect=AssertionError('REAL_NETWORK_FORBIDDEN')), \
             mock.patch.dict(os.environ, env, clear=True), \
             mock.patch('operational_dispatch.subprocess.run', side_effect=fake_process), \
             mock.patch.object(slot, 'now', return_value=ulc.timestamp(T1)):
            for step in 'AB':
                ctrl.begin_step(step)
                watcher.dispatch_step(step, dispatch_adapter=adapter, operational_mode=True)
                ctrl.finish_step(step)

        snap = store.snapshot()
        arch_dir = ws / 'state' / 'AB7_slot_archive'
        if tamper_archive:
            (arch_dir / 'issue-20.json').write_text('{"tampered": true}', encoding='utf-8')
        return {
            'status': snap['status'],
            'session_id': binding['session_id'],
            'plan_sha256': binding['plan_sha256'],
            'history': snap['history'],
            'steps': snap['steps'],
            'active_reservation': snap['active_reservation'],
            'journal_counts': journal.status()['counts'],
            'journal_unsettled': journal.status()['unsettled'],
            'dispatch_attempts': adapter.dispatch_attempts,
            'slot_empty': ctrl._slot_empty(),
            'archive_dir': str(arch_dir),
        }
    finally:
        wl.release()
        cl.release()


def _verify_sandbox_archives(ctrl_out: dict) -> dict[str, str]:
    arch_dir = pathlib.Path(ctrl_out['archive_dir'])
    a_step, b_step = ctrl_out['steps'][0], ctrl_out['steps'][1]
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
        if expected_sha and actual != expected_sha:
            raise pha.HandoffError(f'ARCHIVE_INTEGRITY_FAILED:{fname}')
        out[key] = actual
    return out


class TestProposalControllerBridgeR01(unittest.TestCase):
    def _setup_bridge(self, tmp, now=NOW):
        db = pathlib.Path(tmp) / 'bridge.db'
        clock = SyntheticClock(now)
        verifier = ag.SyntheticMockOwnerVerifier(MOCK_SECRET)
        gate = ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=clock)
        adapter = pha.ProposalHandoffAdapter(gate, trusted_clock=clock)
        return db, clock, verifier, gate, adapter

    def _register_and_admit(self, gate, verifier, task_id='SYNTH-E2E-01', issue_id=9801, issue_number=101, permit_id='PRM-BRIDGE000001'):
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

    def test_01_valid_synthetic_e2e_r04_controller_A_to_B_complete_and_archives(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-E2E-01')
            sid = str(uuid.uuid4())
            plan_sha = 'a' * 64
            ctrl_evidence = {}

            def runner(binding):
                out = _run_r04_controller_sandbox(tmp, binding)
                ctrl_evidence.update(out)
                return out

            res = adapter.execute_sandbox_handoff(
                task_id='SYNTH-E2E-01', session_id=sid, plan_sha256=plan_sha,
                runner_fn=runner, verify_archives_fn=_verify_sandbox_archives,
            )
            self.assertEqual(res['status'], 'COMPLETE_MOCKED')
            self.assertEqual(res['controller_status'], 'COMPLETE')
            self.assertFalse(res['live_authorized'])
            self.assertFalse(res['dispatch_authorized'])
            self.assertEqual(ctrl_evidence['journal_counts'], {'GET': 24, 'ISSUE_POST': 2, 'COMMENT_POST': 2})
            self.assertEqual(ctrl_evidence['journal_unsettled'], 0)
            self.assertEqual(ctrl_evidence['dispatch_attempts'], 2)
            self.assertIsNone(ctrl_evidence['active_reservation'])
            self.assertTrue(ctrl_evidence['slot_empty'])
            hist = ctrl_evidence['history']
            a_rel = next(i for i, h in enumerate(hist) if h['step'] == 'A' and h['to'] == 'RELEASED')
            b_first = next(i for i, h in enumerate(hist) if h['step'] == 'B')
            self.assertLess(a_rel, b_first)
            print('BRIDGE_E2E_SANDBOX: A=RELEASED->B=RELEASED status=COMPLETE GET=24 ISSUE_POST=2 COMMENT_POST=2 ARCHIVES=4', flush=True)

    def test_02_historical_orch07_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            rec = gate.registry.register(
                repository_id=pr.PROPOSAL_REPO_ID, issue_id=pr.ORCH07_ISSUE_ID, issue_number=1,
                body_bytes=ORCH07_BODY, expected_payload_sha256=pr.ORCH07_PAYLOAD_SHA256, now_utc=NOW,
            )
            p = verifier.issue_synthetic_receipt(
                permit_id='PRM-ORCH07000001', repository_id=rec['repository_id'], issue_id=rec['issue_id'],
                task_id=rec['task_id'], payload_sha256=rec['payload_sha256'],
                canonical_digest=rec['canonical_digest'], expires_at=FUTURE,
            )
            with self.assertRaisesRegex(ag.AdmissionError, 'HISTORICAL_EVIDENCE_NOT_ADMITTABLE'):
                gate.admit(task_id=pr.ORCH07_TASK_ID, permit_evidence=p)
            with self.assertRaisesRegex(pha.HandoffError, 'ADMISSION_NOT_FOUND'):
                adapter.reserve_handoff(task_id=pr.ORCH07_TASK_ID, session_id=str(uuid.uuid4()), plan_sha256='b' * 64)

    def test_03_duplicate_proposal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, _, gate, _ = self._setup_bridge(tmp)
            b = _make_body('SYNTH-DUPP')
            gate.registry.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9802, issue_number=102, body_bytes=b, now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'DUPLICATE_PROPOSAL'):
                gate.registry.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9803, issue_number=103, body_bytes=b, now_utc=NOW)

    def test_04_duplicate_admission_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, _ = self._setup_bridge(tmp)
            rec, _, _ = self._register_and_admit(gate, verifier, 'SYNTH-DUPA')
            p2 = verifier.issue_synthetic_receipt(
                permit_id='PRM-DUPA00000002', repository_id=rec['repository_id'], issue_id=rec['issue_id'],
                task_id=rec['task_id'], payload_sha256=rec['payload_sha256'],
                canonical_digest=rec['canonical_digest'], expires_at=FUTURE,
            )
            with self.assertRaisesRegex(ag.AdmissionError, 'DUPLICATE_ADMISSION_REJECTED'):
                gate.admit(task_id='SYNTH-DUPA', permit_evidence=p2)

    def test_05_duplicate_controller_handoff_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-DUPH')
            sid1 = str(uuid.uuid4())
            adapter.execute_sandbox_handoff(
                task_id='SYNTH-DUPH', session_id=sid1, plan_sha256='c' * 64,
                runner_fn=lambda b: {'status': 'COMPLETE', 'session_id': sid1, 'plan_sha256': 'c' * 64},
                verify_archives_fn=lambda _: {'archive_a_sha256': '1' * 64},
            )
            with self.assertRaisesRegex(pha.HandoffError, 'DUPLICATE_HANDOFF_REJECTED'):
                adapter.reserve_handoff(task_id='SYNTH-DUPH', session_id=str(uuid.uuid4()), plan_sha256='d' * 64)

    def test_06_replay_after_process_restart_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-RESTART')
            adapter.reserve_handoff(task_id='SYNTH-RESTART', session_id=str(uuid.uuid4()), plan_sha256='e' * 64)
            child = (
                f"import sys; sys.path.insert(0, {str(BRIDGE_DIR)!r}); "
                "import admission_gate as ag, proposal_handoff_adapter as pha; "
                f"v = ag.SyntheticMockOwnerVerifier({MOCK_SECRET!r}); "
                f"c = type('C', (), {{'now_utc': lambda self: {NOW!r}}})(); "
                f"g = ag.ProposalAdmissionGate({str(db)!r}, authority_verifier=v, trusted_clock=c); "
                "a = pha.ProposalHandoffAdapter(g, trusted_clock=c); "
                "a.reserve_handoff(task_id='SYNTH-RESTART', session_id='new-sess', plan_sha256='f'*64)"
            )
            res = subprocess.run([sys.executable, '-B', '-c', child], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn('HANDOFF_UNCERTAIN_NO_RETRY', res.stderr)

    def test_07_concurrent_handoff_exactly_one_reservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate, _ = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-CONCH')
            wins, rejected = 0, 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                def _w(i):
                    c = SyntheticClock(NOW)
                    g = ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=c)
                    a = pha.ProposalHandoffAdapter(g, trusted_clock=c)
                    return a.reserve_handoff(task_id='SYNTH-CONCH', session_id=f'sess-{i}', plan_sha256='1' * 64)
                for f in [ex.submit(_w, i) for i in range(6)]:
                    try:
                        if f.result()['status'] == 'HANDOFF_RESERVED':
                            wins += 1
                    except pha.HandoffError:
                        rejected += 1
            self.assertEqual((wins, rejected), (1, 5))

    def test_08_proposal_mutation_after_admission_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-MUT')
            conn = sqlite3.connect(str(db))
            conn.execute("UPDATE proposals SET payload_sha256 = ? WHERE task_id = 'SYNTH-MUT';", ('9' * 64,))
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(pha.HandoffError, 'PROPOSAL_MUTATED_AFTER_ADMISSION'):
                adapter.reserve_handoff(task_id='SYNTH-MUT', session_id=str(uuid.uuid4()), plan_sha256='2' * 64)

    def test_09_expiry_between_admission_and_handoff_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, clock, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-EXPH')
            clock.ts = FUTURE
            with self.assertRaisesRegex(pha.HandoffError, 'PROPOSAL_EXPIRED_BEFORE_HANDOFF'):
                adapter.reserve_handoff(task_id='SYNTH-EXPH', session_id=str(uuid.uuid4()), plan_sha256='3' * 64)

    def test_10_session_or_plan_binding_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-MISM')
            with self.assertRaisesRegex(pha.HandoffError, 'SESSION_OR_PLAN_BINDING_MISMATCH'):
                adapter.execute_sandbox_handoff(
                    task_id='SYNTH-MISM', session_id='sess-expected', plan_sha256='4' * 64,
                    runner_fn=lambda _: {'status': 'COMPLETE', 'session_id': 'sess-WRONG', 'plan_sha256': '4' * 64},
                    verify_archives_fn=lambda _: {},
                )
            self.assertEqual(adapter.get_handoff('SYNTH-MISM')['status'], 'HALT_UNCERTAIN_NO_RETRY')

    def test_11_synthetic_authority_rejected_in_production_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-PROD')
            with self.assertRaisesRegex(pha.HandoffError, 'SYNTHETIC_MOCK_AUTHORITY_FORBIDDEN_IN_PRODUCTION'):
                adapter.reserve_handoff(task_id='SYNTH-PROD', session_id=str(uuid.uuid4()), plan_sha256='5' * 64, production_mode=True)

    def test_12_crash_after_durable_handoff_reservation_blocks_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-CRASHH')
            calls = {'runner': 0}
            def _run(_):
                calls['runner'] += 1
                return {}
            with self.assertRaisesRegex(RuntimeError, 'CRASH_AFTER_RESERVE'):
                adapter.execute_sandbox_handoff(
                    task_id='SYNTH-CRASHH', session_id='sess-crash', plan_sha256='6' * 64,
                    runner_fn=_run, verify_archives_fn=lambda _: {},
                    _fault_after_reserve_hook=lambda: (_ for _ in ()).throw(RuntimeError('CRASH_AFTER_RESERVE')),
                )
            self.assertEqual(calls['runner'], 0)
            with self.assertRaisesRegex(pha.HandoffError, 'HANDOFF_UNCERTAIN_NO_RETRY'):
                adapter.execute_sandbox_handoff(
                    task_id='SYNTH-CRASHH', session_id='sess-retry', plan_sha256='6' * 64,
                    runner_fn=_run, verify_archives_fn=lambda _: {},
                )
            self.assertEqual(calls['runner'], 0)

    def test_13_uncertain_controller_outcome_halts_no_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-UNCCTRL')
            with self.assertRaisesRegex(pha.HandoffError, 'CONTROLLER_OUTCOME_UNCERTAIN_NO_RETRY'):
                adapter.execute_sandbox_handoff(
                    task_id='SYNTH-UNCCTRL', session_id='sess-unc', plan_sha256='7' * 64,
                    runner_fn=lambda _: (_ for _ in ()).throw(RuntimeError('CTRL_HALTED')),
                    verify_archives_fn=lambda _: {},
                )
            self.assertEqual(adapter.get_handoff('SYNTH-UNCCTRL')['status'], 'HALT_UNCERTAIN_NO_RETRY')
            with self.assertRaisesRegex(pha.HandoffError, 'HANDOFF_UNCERTAIN_NO_RETRY'):
                adapter.reserve_handoff(task_id='SYNTH-UNCCTRL', session_id='sess-unc-2', plan_sha256='7' * 64)

    def test_14_archive_integrity_failure_no_reexecution(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-ARCHFAIL')
            runs = {'n': 0}
            def runner(b):
                runs['n'] += 1
                return _run_r04_controller_sandbox(tmp, b, tamper_archive=True)
            with self.assertRaisesRegex(pha.HandoffError, 'ARCHIVE_INTEGRITY_FAILED'):
                adapter.execute_sandbox_handoff(
                    task_id='SYNTH-ARCHFAIL', session_id='sess-arch', plan_sha256='8' * 64,
                    runner_fn=runner, verify_archives_fn=_verify_sandbox_archives,
                )
            self.assertEqual(runs['n'], 1)
            self.assertEqual(adapter.get_handoff('SYNTH-ARCHFAIL')['status'], 'HALT_UNCERTAIN_NO_RETRY')

    def test_15_result_readback_failure_no_reexecution(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate, adapter = self._setup_bridge(tmp)
            self._register_and_admit(gate, verifier, 'SYNTH-READFAIL')
            runs = {'n': 0}
            def runner(b):
                runs['n'] += 1
                return {'status': 'COMPLETE', 'session_id': b['session_id'], 'plan_sha256': b['plan_sha256']}
            with self.assertRaisesRegex(pha.HandoffError, 'RESULT_READBACK_FAILED:OSError'):
                adapter.execute_sandbox_handoff(
                    task_id='SYNTH-READFAIL', session_id='sess-rf', plan_sha256='9' * 64,
                    runner_fn=runner, verify_archives_fn=lambda _: (_ for _ in ()).throw(OSError('read error')),
                )
            self.assertEqual(runs['n'], 1)
            self.assertEqual(adapter.get_handoff('SYNTH-READFAIL')['status'], 'HALT_UNCERTAIN_NO_RETRY')

    def test_16_offline_guard_blocks_real_network_and_agentapi(self):
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            socket.getaddrinfo('api.github.com', 443)
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_AGENTAPI'):
            subprocess.Popen(['agentapi_blocked_probe.exe', 'new-conversation'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
