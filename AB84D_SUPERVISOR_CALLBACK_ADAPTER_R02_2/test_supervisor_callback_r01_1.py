"""Focused Multiprocessing & Adversarial Suite for AB84D Supervisor Callback Integration R01.1.

Closes CB-01 (atomic, concurrency-safe acknowledgment across OS processes) and CB-02 (full
independent 8-point binding enforcement inside acknowledge() without prior readback_and_verify()).
Runs under verified pinned `offline_test_guard/sitecustomize.py`.
"""
from __future__ import annotations

import json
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

import supervisor_callback_adapter as sca
from test_supervisor_callback_r01 import MOCK_SECRET, NOW, _setup_completed_handoff

READBACK_EVIDENCE_PATH = BASE_DIR / 'SQLITE_CONCURRENCY_READBACK.json'


def _ro_query(db_path: Path, sql: str) -> list[dict]:
    uri = f'file:{db_path.as_posix()}?mode=ro'
    c = sqlite3.connect(uri, uri=True, timeout=10.0)
    try:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute(sql).fetchall()]
    finally:
        c.close()


def _spawn_ack_workers(db_path: Path, task_id: str, count: int) -> list[dict]:
    worker_code = (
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
        "res = cb.acknowledge(sys.argv[2])\n"
        "print(json.dumps(res, sort_keys=True))\n"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, '-B', '-c', worker_code, str(db_path), task_id],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for _ in range(count)
    ]
    results = []
    for p in procs:
        out, err = p.communicate(timeout=25)
        if p.returncode != 0:
            raise AssertionError(f'Worker process failed (rc={p.returncode}): {err}')
        results.append(json.loads(out.strip()))
    return results


class TestCallbackR01_1Remediation(unittest.TestCase):
    # 1. Concurrent multiprocess acknowledgment -> single ACK ID, single terminal journal event
    def test_cb01_01_concurrent_multiprocess_acknowledgment_single_ack_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CB01-MP-01')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            results = _spawn_ack_workers(env['db_path'], env['task_id'], 6)
            ack_ids = {r['ack_id'] for r in results}
            self.assertEqual(len(ack_ids), 1, f'Conflicting ACK IDs: {ack_ids}')
            self.assertEqual(sum(1 for r in results if not r['idempotent_replay']), 1)
            self.assertEqual(sum(1 for r in results if r['idempotent_replay']), 5)

            cb_rows = _ro_query(env['db_path'], 'SELECT * FROM supervisor_callbacks')
            j_rows = _ro_query(env['db_path'], 'SELECT * FROM callback_journal ORDER BY seq')
            self.assertEqual(len(cb_rows), 1)
            self.assertEqual(cb_rows[0]['state'], 'ACKNOWLEDGED')
            self.assertEqual(cb_rows[0]['ack_id'], next(iter(ack_ids)))
            ack_events = [j for j in j_rows if j['event'] == 'CALLBACK_ACKNOWLEDGED']
            replay_events = [j for j in j_rows if j['event'] == 'ACK_IDEMPOTENT_REPLAY']
            self.assertEqual(len(ack_events), 1)
            self.assertEqual(len(replay_events), 5)
            self.assertEqual(env['worker_exec_count']['count'], 1)

            # Save sanitized SQLite read-only readback evidence
            READBACK_EVIDENCE_PATH.write_text(json.dumps({
                'guard_proof': GUARD_PROOF,
                'multiprocess_workers': 6,
                'unique_ack_ids': list(ack_ids),
                'primary_ack_count': 1,
                'idempotent_replay_count': 5,
                'terminal_ack_journal_events': len(ack_events),
                'worker_execution_count': env['worker_exec_count']['count'],
                'supervisor_callback_row': cb_rows[0],
                'callback_journal': j_rows,
            }, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    # 2. Concurrent process restart after ACK preserves exact ACK identity
    def test_cb01_02_concurrent_process_restart_preserves_ack_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CB01-RST-02')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            first = env['cbk'].acknowledge(env['task_id'])
            restarts = _spawn_ack_workers(env['db_path'], env['task_id'], 4)
            self.assertTrue(all(r['ack_id'] == first['ack_id'] for r in restarts))
            self.assertTrue(all(r['idempotent_replay'] is True for r in restarts))
            j_rows = _ro_query(env['db_path'], 'SELECT * FROM callback_journal ORDER BY seq')
            self.assertEqual(sum(1 for j in j_rows if j['event'] == 'CALLBACK_ACKNOWLEDGED'), 1)

    # 3. Duplicate ACK replay & journal consistency
    def test_cb01_03_duplicate_ack_replay_and_journal_consistency(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CB01-DUP-03')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            a1 = env['cbk'].acknowledge(env['task_id'])
            a2 = env['cbk'].acknowledge(env['task_id'])
            a3 = env['cbk'].acknowledge(env['task_id'])
            self.assertEqual(a1['ack_id'], a2['ack_id'])
            self.assertEqual(a1['ack_id'], a3['ack_id'])
            self.assertFalse(a1['idempotent_replay'])
            self.assertTrue(a2['idempotent_replay'] and a3['idempotent_replay'])
            events = [e['event'] for e in env['cbk'].journal_events(env['task_id'])]
            self.assertEqual(events, [
                'CALLBACK_PERSISTED',
                'CALLBACK_VERIFIED',
                'CALLBACK_ACKNOWLEDGED',
                'ACK_IDEMPOTENT_REPLAY',
                'ACK_IDEMPOTENT_REPLAY',
            ])

    # 4. Crash during acknowledgment + concurrent multiprocess recovery
    def test_cb01_04_crash_during_ack_and_concurrent_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CB01-CRSH-04')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_BEFORE_ACK'):
                env['cbk'].acknowledge(env['task_id'], _fault='CRASH_BEFORE_ACK')

            # Four OS processes race to recover from CALLBACK_VERIFIED
            recovered = _spawn_ack_workers(env['db_path'], env['task_id'], 4)
            ack_ids = {r['ack_id'] for r in recovered}
            self.assertEqual(len(ack_ids), 1)
            self.assertEqual(sum(1 for r in recovered if not r['idempotent_replay']), 1)
            self.assertEqual(sum(1 for r in recovered if r['idempotent_replay']), 3)
            j_rows = _ro_query(env['db_path'], 'SELECT * FROM callback_journal ORDER BY seq')
            self.assertEqual(sum(1 for j in j_rows if j['event'] == 'CALLBACK_ACKNOWLEDGED'), 1)
            self.assertEqual(env['worker_exec_count']['count'], 1)

    # 5. CB-02: Archive bundle tampering rejected directly in acknowledge() (without readback_and_verify)
    def test_cb02_01_archive_bundle_tampering_rejected_directly_in_acknowledge(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CB02-ARC-01')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            c = sqlite3.connect(str(env['db_path']))
            try:
                c.execute("UPDATE supervisor_callbacks SET archive_bundle_sha256=? WHERE task_id=?",
                          ('f' * 64, env['task_id']))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_ARCHIVE_BUNDLE_MISMATCH'):
                env['cbk'].acknowledge(env['task_id'])

    # 6. CB-02: Plan binding tampering rejected directly in acknowledge()
    def test_cb02_02_plan_binding_tampering_rejected_directly_in_acknowledge(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CB02-PLN-02')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            c = sqlite3.connect(str(env['db_path']))
            try:
                c.execute("UPDATE supervisor_callbacks SET plan_sha256=? WHERE task_id=?",
                          ('e' * 64, env['task_id']))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_PLAN_MISMATCH'):
                env['cbk'].acknowledge(env['task_id'])

    # 7. CB-02: Handoff state mutation rejected directly in acknowledge()
    def test_cb02_03_handoff_state_mutation_rejected_directly_in_acknowledge(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-CB02-HST-03')
            env['cbk'].submit_callback(
                task_id=env['task_id'],
                session_id=env['session_id'],
                result_payload=env['result_payload'],
                expected_result_sha256=env['result_sha'],
            )
            c = sqlite3.connect(str(env['db_path']))
            try:
                c.execute("UPDATE handoff_sessions SET status='HALT_UNCERTAIN_NO_RETRY' WHERE task_id=?",
                          (env['task_id'],))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_HANDOFF_STATE_INVALID:HALT_UNCERTAIN_NO_RETRY'):
                env['cbk'].acknowledge(env['task_id'])

    # 8. CB-02: Authorization flag checks enforced directly in _verify_callback_bindings & acknowledge()
    def test_cb02_04_authorization_flag_enforcement(self):
        base_c = {
            'task_id': 'SYNTH-CB02-FLG', 'session_id': 's1', 'plan_sha256': 'a' * 64,
            'result_json': '{}', 'result_sha256': sca.compute_result_sha256({}),
            'archive_bundle_sha256': '0' * 64, 'live_authorized': 1, 'dispatch_authorized': 0,
        }
        base_h = {
            'task_id': 'SYNTH-CB02-FLG', 'session_id': 's1', 'plan_sha256': 'a' * 64,
            'status': 'COMPLETE_MOCKED', 'live_authorized': 0, 'dispatch_authorized': 0,
            'archive_a_sha256': '1' * 64, 'archive_b_sha256': '2' * 64,
            'lifecycle_a_sha256': '3' * 64, 'lifecycle_b_sha256': '4' * 64,
        }
        with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_LIVE_AUTHORIZED_VIOLATION'):
            sca._verify_callback_bindings('SYNTH-CB02-FLG', base_c, base_h)
        base_c['live_authorized'] = 0
        base_h['dispatch_authorized'] = 1
        with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_DISPATCH_AUTHORIZED_VIOLATION'):
            sca._verify_callback_bindings('SYNTH-CB02-FLG', base_c, base_h)


if __name__ == '__main__':
    unittest.main(verbosity=2)
