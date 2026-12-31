"""Focused Offline Test Suite (10/10) for AB84D Supervisor Result Callback Integration R01.

Verifies:
1. Valid callback (Task submission -> Worker result -> Callback persistence -> Supervisor readback -> SHA-256 -> Idempotent ACK).
2. Duplicate TASK_ID.
3. Duplicate callback.
4. Incorrect result digest (and stored tamper detection).
5. Incorrect session binding.
6. Process restart persistence & readback.
7. Crash before acknowledgment & clean recovery.
8. Out-of-order callback (no handoff / reserved-only handoff).
9. Missing callback.
10. Callback failure / uncertain state without Worker re-execution.

Runs completely offline under verified pinned `offline_test_guard/sitecustomize.py`.
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
for _p in (str(BASE_DIR / 'offline_test_guard'), str(BASE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(BASE_DIR)

import admission_gate as ag
import proposal_handoff_adapter as pha
import proposal_registry as pr
import supervisor_callback_adapter as sca

NOW = '2026-12-24T05:00:00Z'
FUTURE = '2026-12-24T05:30:00Z'
MOCK_SECRET = b'SYNTHETIC_CALLBACK_R01_SECRET_32B'


class SyntheticClock:
    def __init__(self, ts: str):
        self.ts = ts

    def now_utc(self) -> str:
        return self.ts


def _make_prop_body(task_id: str, expires_at: str = FUTURE) -> bytes:
    return json.dumps({
        'task_id': task_id,
        'operation': 'echo_ping',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': expires_at,
    }, separators=(',', ':')).encode('utf-8')


def _write_mock_authority_db(path: Path, session_id: str, plan_sha256: str, *, complete: bool = False) -> dict[str, str]:
    archives = {
        'archive_a_sha256': '1' * 64,
        'lifecycle_a_sha256': '2' * 64,
        'archive_b_sha256': '3' * 64,
        'lifecycle_b_sha256': '4' * 64,
    }
    rec = {
        'session_id': session_id,
        'plan_sha256': plan_sha256,
        'status': 'COMPLETE' if complete else 'READY_NO_DISPATCH',
        'active_reservation': None,
        'steps': [
            {'step': 'A', 'phase': 'RELEASED' if complete else 'NEW',
             'archive_sha256': archives['archive_a_sha256'],
             'lifecycle_archive_sha256': archives['lifecycle_a_sha256']},
            {'step': 'B', 'phase': 'RELEASED' if complete else 'NEW',
             'archive_sha256': archives['archive_b_sha256'],
             'lifecycle_archive_sha256': archives['lifecycle_b_sha256']},
        ],
        'history': [
            {'step': 'A', 'to': 'RELEASED'},
            {'step': 'B', 'to': 'ISSUE_RESERVED'},
            {'step': 'B', 'to': 'RELEASED'},
        ] if complete else [],
    }
    c = sqlite3.connect(str(path))
    try:
        c.execute('CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), record BLOB NOT NULL)')
        c.execute('INSERT OR REPLACE INTO meta (id, record) VALUES (1, ?)', (json.dumps(rec).encode('utf-8'),))
        c.commit()
    finally:
        c.close()
    return archives


def _setup_completed_handoff(tmp: str, task_id: str = 'SYNTH-CBK-R01-001', issue_id: int = 991101,
                             permit_id: str = 'PRM-CALLBACKR01001', complete_handoff: bool = True):
    root = Path(tmp)
    db_path = root / 'bridge_callback.db'
    auth_db = root / 'mock_authority.db'
    clock = SyntheticClock(NOW)
    verifier = ag.SyntheticMockOwnerVerifier(MOCK_SECRET)
    gate = ag.ProposalAdmissionGate(db_path, authority_verifier=verifier, trusted_clock=clock)
    handoff = pha.ProposalHandoffAdapter(gate, trusted_clock=clock)
    cbk = sca.SupervisorCallbackAdapter(handoff, trusted_clock=clock)

    # 1. Task submission (Proposal Registry -> Admission Gate)
    rec = gate.registry.register(
        repository_id=pr.PROPOSAL_REPO_ID,
        issue_id=issue_id,
        issue_number=issue_id % 1000,
        body_bytes=_make_prop_body(task_id),
        now_utc=NOW,
    )
    permit = verifier.issue_synthetic_receipt(
        permit_id=permit_id,
        repository_id=rec['repository_id'],
        issue_id=rec['issue_id'],
        task_id=rec['task_id'],
        payload_sha256=rec['payload_sha256'],
        canonical_digest=rec['canonical_digest'],
        expires_at=FUTURE,
    )
    gate.admit(task_id=task_id, permit_evidence=permit)

    session_id = str(uuid.uuid4())
    plan_sha = 'a' * 64
    archives = _write_mock_authority_db(auth_db, session_id, plan_sha, complete=False)

    worker_exec_count = {'count': 0}
    if complete_handoff:
        def mock_worker_runner(_binding):
            worker_exec_count['count'] += 1
            _write_mock_authority_db(auth_db, session_id, plan_sha, complete=True)
            return {'ok': True}

        handoff.execute_sandbox_handoff(
            task_id=task_id,
            session_id=session_id,
            plan_sha256=plan_sha,
            authority_db_path=auth_db,
            runner_fn=mock_worker_runner,
            verify_archives_fn=lambda _out, _auth: archives,
        )
    else:
        handoff.reserve_handoff(
            task_id=task_id,
            session_id=session_id,
            plan_sha256=plan_sha,
        )

    result_payload = {
        'task_id': task_id,
        'session_id': session_id,
        'operation': 'echo_ping',
        'status': 'completed',
        'synthetic': True,
        'worker_output': {'echo': 'ok'},
    }
    result_sha = sca.compute_result_sha256(result_payload)
    return {
        'root': root, 'db_path': db_path, 'auth_db': auth_db, 'clock': clock,
        'verifier': verifier, 'gate': gate, 'handoff': handoff, 'cbk': cbk,
        'task_id': task_id, 'session_id': session_id, 'plan_sha': plan_sha,
        'result_payload': result_payload, 'result_sha': result_sha,
        'worker_exec_count': worker_exec_count,
    }


class TestSupervisorCallbackR01(unittest.TestCase):
    # 1. Valid callback: full flow + idempotent ACK
    def test_01_valid_callback_e2e_readback_sha256_and_idempotent_ack(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-01')
            self.assertEqual(env['worker_exec_count']['count'], 1)

            submitted = env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            self.assertEqual(submitted['state'], 'CALLBACK_RECEIVED')
            self.assertFalse(submitted['live_authorized'])
            self.assertFalse(submitted['dispatch_authorized'])

            rb = env['cbk'].readback_and_verify(env['task_id'])
            self.assertTrue(rb['verified'])
            self.assertEqual(rb['result_sha256'], env['result_sha'])
            self.assertEqual(rb['session_id'], env['session_id'])

            ack1 = env['cbk'].acknowledge(env['task_id'])
            self.assertEqual(ack1['state'], 'ACKNOWLEDGED')
            self.assertFalse(ack1['idempotent_replay'])

            # Idempotent second ACK returns identical ack_id
            ack2 = env['cbk'].acknowledge(env['task_id'])
            self.assertEqual(ack2['ack_id'], ack1['ack_id'])
            self.assertTrue(ack2['idempotent_replay'])

    # 2. Duplicate TASK_ID rejected across Registry, Handoff, and Callback
    def test_02_duplicate_task_id_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-02')
            with self.assertRaises(pr.ProposalError):
                env['gate'].registry.register(
                    repository_id=pr.PROPOSAL_REPO_ID,
                    issue_id=991999,
                    issue_number=999,
                    body_bytes=_make_prop_body('SYNTH-CBK-02'),
                    now_utc=NOW,
                )
            with self.assertRaises(pha.HandoffError):
                env['handoff'].reserve_handoff(
                    task_id='SYNTH-CBK-02',
                    session_id=str(uuid.uuid4()),
                    plan_sha256=env['plan_sha'],
                )

    # 3. Duplicate callback rejected
    def test_03_duplicate_callback_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-03')
            first = env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            with self.assertRaisesRegex(sca.CallbackError, 'DUPLICATE_CALLBACK_REJECTED'):
                env['cbk'].submit_callback(
                    task_id=env['task_id'],
                    session_id=env['session_id'],
                    result_payload=env['result_payload'],
                    expected_result_sha256=env['result_sha'],
                )
            self.assertEqual(env['cbk'].readback_and_verify(env['task_id'])['callback_id'], first['callback_id'])

    # 4. Incorrect result digest rejected (submit-time & stored tamper)
    def test_04_incorrect_result_digest_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-04')
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_RESULT_DIGEST_MISMATCH'):
                env['cbk'].submit_callback(
                    task_id=env['task_id'],
                    session_id=env['session_id'],
                    result_payload=env['result_payload'],
                    expected_result_sha256='f' * 64,
                )
            # Submit valid, then tamper stored result_json -> readback & ACK fail closed
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            c = sqlite3.connect(str(env['db_path']))
            try:
                c.execute("UPDATE supervisor_callbacks SET result_json='{\"tampered\":true}' WHERE task_id=?",
                          (env['task_id'],))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_STORED_DIGEST_TAMPERED'):
                env['cbk'].readback_and_verify(env['task_id'])
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_STORED_DIGEST_TAMPERED'):
                env['cbk'].acknowledge(env['task_id'])

    # 5. Incorrect session binding rejected
    def test_05_incorrect_session_binding_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-05')
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_SESSION_MISMATCH'):
                env['cbk'].submit_callback(
                    task_id=env['task_id'],
                    session_id=str(uuid.uuid4()),
                    result_payload=env['result_payload'],
                    expected_result_sha256=env['result_sha'],
                )

    # 6. Process restart preserves callback receipt & idempotent acknowledgment
    def test_06_process_restart_preserves_receipt_and_ack(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-06')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            ack1 = env['cbk'].acknowledge(env['task_id'])

            code = (
                "import sys, json\n"
                f"sys.path.insert(0, {str(BASE_DIR / 'offline_test_guard')!r})\n"
                f"sys.path.insert(0, {str(BASE_DIR)!r})\n"
                "from offline_guard_verifier import verify_and_activate_offline_guard\n"
                f"verify_and_activate_offline_guard({str(BASE_DIR)!r})\n"
                "import admission_gate as ag, proposal_handoff_adapter as pha, supervisor_callback_adapter as sca\n"
                "class C:\n"
                f"    def now_utc(self): return {NOW!r}\n"
                f"g = ag.ProposalAdmissionGate(sys.argv[1], authority_verifier=ag.SyntheticMockOwnerVerifier({MOCK_SECRET!r}), trusted_clock=C())\n"
                "h = pha.ProposalHandoffAdapter(g, trusted_clock=C())\n"
                "cb = sca.SupervisorCallbackAdapter(h, trusted_clock=C())\n"
                "rb = cb.readback_and_verify(sys.argv[2])\n"
                "ak = cb.acknowledge(sys.argv[2])\n"
                "print(json.dumps({'verified': rb['verified'], 'ack_id': ak['ack_id'], 'replay': ak['idempotent_replay']}))\n"
            )
            res = subprocess.run(
                [sys.executable, '-B', '-c', code, str(env['db_path']), env['task_id']],
                capture_output=True, text=True, timeout=15, check=True,
            )
            out = json.loads(res.stdout.strip())
            self.assertTrue(out['verified'])
            self.assertEqual(out['ack_id'], ack1['ack_id'])
            self.assertTrue(out['replay'])

    # 7. Crash before acknowledgment recovers cleanly without Worker re-execution
    def test_07_crash_before_ack_recovers_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-07')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_BEFORE_ACK'):
                env['cbk'].acknowledge(env['task_id'], _fault='CRASH_BEFORE_ACK')

            # Fresh instance after crash sees CALLBACK_VERIFIED and completes ACK cleanly
            fresh_cbk = sca.SupervisorCallbackAdapter(env['handoff'], trusted_clock=env['clock'])
            rb = fresh_cbk.readback_and_verify(env['task_id'])
            self.assertEqual(rb['state'], 'CALLBACK_VERIFIED')
            self.assertIsNone(rb['ack_id'])

            ack = fresh_cbk.acknowledge(env['task_id'])
            self.assertEqual(ack['state'], 'ACKNOWLEDGED')
            self.assertFalse(ack['idempotent_replay'])
            self.assertEqual(env['worker_exec_count']['count'], 1)

    # 8. Out-of-order callback rejected (no handoff OR handoff not complete)
    def test_08_out_of_order_callback_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-08', complete_handoff=False)
            # Handoff exists only in HANDOFF_RESERVED -> rejected
            with self.assertRaisesRegex(sca.CallbackError, 'OUT_OF_ORDER_CALLBACK_HANDOFF_STATE:HANDOFF_RESERVED'):
                env['cbk'].submit_callback(
                    task_id=env['task_id'],
                    session_id=env['session_id'],
                    result_payload=env['result_payload'],
                    expected_result_sha256=env['result_sha'],
                )
            # Unknown task with no handoff -> rejected
            with self.assertRaisesRegex(sca.CallbackError, 'OUT_OF_ORDER_CALLBACK_NO_HANDOFF'):
                env['cbk'].submit_callback(
                    task_id='SYNTH-UNKNOWN-TASK',
                    session_id=str(uuid.uuid4()),
                    result_payload=env['result_payload'],
                    expected_result_sha256=env['result_sha'],
                )

    # 9. Missing callback rejected fail-closed
    def test_09_missing_callback_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-09')
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_MISSING'):
                env['cbk'].readback_and_verify(env['task_id'])
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_MISSING'):
                env['cbk'].acknowledge(env['task_id'])

    # 10. Callback failure / uncertain state NEVER causes duplicate Worker execution
    def test_10_callback_failure_and_uncertain_never_reexecute_worker(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CBK-10')
            self.assertEqual(env['worker_exec_count']['count'], 1)

            # Trigger callback failure (bad digest)
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_RESULT_DIGEST_MISMATCH'):
                env['cbk'].submit_callback(
                    task_id=env['task_id'],
                    session_id=env['session_id'],
                    result_payload=env['result_payload'],
                    expected_result_sha256='0' * 64,
                )

            # Submit valid then mark uncertain -> readback & ACK fail closed
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            self.assertEqual(env['cbk'].mark_uncertain(env['task_id'], 'NETWORK_TIMEOUT_AT_ACK'), 'UNCERTAIN_CALLBACK')
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_UNCERTAIN_FAIL_CLOSED'):
                env['cbk'].readback_and_verify(env['task_id'])
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_UNCERTAIN_FAIL_CLOSED'):
                env['cbk'].acknowledge(env['task_id'])

            # Handoff remains COMPLETE_MOCKED; attempting to re-execute Worker is permanently blocked
            self.assertEqual(env['handoff'].get_handoff(env['task_id'])['status'], 'COMPLETE_MOCKED')
            with self.assertRaises(pha.HandoffError):
                env['handoff'].execute_sandbox_handoff(
                    task_id=env['task_id'],
                    session_id=str(uuid.uuid4()),
                    plan_sha256=env['plan_sha'],
                    authority_db_path=env['auth_db'],
                    runner_fn=lambda _b: env['worker_exec_count'].__setitem__('count', 99),
                    verify_archives_fn=lambda _o, _a: {},
                )
            self.assertEqual(env['worker_exec_count']['count'], 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
