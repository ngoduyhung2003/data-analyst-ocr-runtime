"""Comprehensive Offline Test Suite for AB84D SupervisorCallbackAdapter R02 (Schema v2.0).

Tests both SANDBOX_MOCKED and R04_LIVE_BOUNDED modes, including:
- Valid R04_LIVE_BOUNDED callback against an isolated read-only copy of LIVE06 authority.db.
- COMPLETE vs COMPLETE_MOCKED separation & SQLite CHECK enforcement.
- live_authorized / dispatch_authorized tampering rejection.
- Missing/invalid candidate_sha256, wrong session/plan, 4-archive mismatch, permit metadata mismatch.
- Cross-mode replay, duplicate task_id, duplicate session_id.
- Concurrent multiprocessing ACK (6 OS processes), process restart, crash recovery.
- Schema tampering & v1.0 silent migration rejection.
- Immutability of Runtime R04 (230/230), Callback R01.1, Bridge R02, and offline guard blocking.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import socket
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

import supervisor_callback_adapter as sca
from test_supervisor_callback_r01 import NOW, SyntheticClock, _setup_completed_handoff

LIVE06_AUTH_DB = Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r04_06\authority.db')
READBACK_EVIDENCE_PATH = BASE_DIR / 'SQLITE_R02_READBACK_EVIDENCE.json'


def _make_r04_live_authority_db(path: Path, **overrides) -> dict:
    session_id = overrides.pop('session_id', str(uuid.uuid4()))
    db_uuid = overrides.pop('db_uuid', str(uuid.uuid4()))
    plan_sha = overrides.pop('plan_sha256', 'a' * 64)
    cand_sha = overrides.pop('candidate_sha256', 'b' * 64)
    permit_id = overrides.pop('permit_id', 'PRM-LIVEBOUNDED001')
    permit = {
        'permit_id': permit_id,
        'mode': 'LIVE_BOUNDED',
        'live_authorized': True,
        'session_id': session_id,
        'authority_db_uuid': db_uuid,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'consent_proof_sha256': 'c' * 64,
        'repository': 'ngoduyhung2003/ai-agent-bridge-queue',
        'repository_id': 1476547815,
        'issued_at': NOW,
        'confirmed_at': NOW,
        'expires_at': '2026-12-24T06:00:00Z',
    }
    permit.update(overrides.pop('permit_overrides', {}))
    rec = {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'status': 'COMPLETE',
        'active_reservation': None,
        'halt_reason': None,
        'permit': permit,
        'steps': [
            {
                'step': 'A', 'phase': 'RELEASED',
                'archive_sha256': '1' * 64, 'lifecycle_archive_sha256': '2' * 64,
                'dispatch_confirmed_at': NOW,
            },
            {
                'step': 'B', 'phase': 'RELEASED',
                'archive_sha256': '3' * 64, 'lifecycle_archive_sha256': '4' * 64,
                'dispatch_confirmed_at': NOW,
            },
        ],
        'history': [
            {'step': 'A', 'to': 'DISPATCH_CONFIRMED'},
            {'step': 'A', 'to': 'RELEASED'},
            {'step': 'B', 'to': 'ISSUE_RESERVED'},
            {'step': 'B', 'to': 'DISPATCH_CONFIRMED'},
            {'step': 'B', 'to': 'RELEASED'},
        ],
    }
    rec.update(overrides)
    c = sqlite3.connect(str(path))
    try:
        c.execute('CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), record BLOB NOT NULL)')
        c.execute('INSERT OR REPLACE INTO meta (id, record) VALUES (1, ?)', (json.dumps(rec).encode('utf-8'),))
        c.commit()
    finally:
        c.close()
    return rec


def _ro_query(db_path: Path, sql: str) -> list[dict]:
    c = sqlite3.connect(f'file:{db_path.as_posix()}?mode=ro', uri=True, timeout=10.0)
    try:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute(sql).fetchall()]
    finally:
        c.close()


class TestSupervisorCallbackR02(unittest.TestCase):
    # 1. Valid R04_LIVE_BOUNDED against read-only copy of real historical LIVE06 authority.db
    def test_01_r04_live_bounded_valid_completed_fixture_and_live06_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth_copy = root / 'live06_authority_copy.db'
            if LIVE06_AUTH_DB.is_file():
                shutil.copy2(LIVE06_AUTH_DB, auth_copy)
            else:
                _make_r04_live_authority_db(auth_copy)
            auth_before_sha = hashlib.sha256(auth_copy.read_bytes()).hexdigest()

            ev = sca.read_r04_live_authority_evidence(auth_copy)
            self.assertEqual(ev['terminal_state'], 'COMPLETE')
            self.assertTrue(ev['live_authorized'])
            self.assertTrue(ev['dispatch_authorized'])

            db_path = root / 'cb_r02_live.db'
            cb = sca.SupervisorCallbackAdapter.for_r04_live(db_path, trusted_clock=SyntheticClock(NOW))
            payload = {
                'task_id': 'R04-LIVE06-CBK-001',
                'session_id': ev['session_id'],
                'terminal_state': 'COMPLETE',
                'archive_bundle_sha256': ev['archive_bundle_sha256'],
            }
            rsha = sca.compute_result_sha256(payload)
            sub = cb.submit_r04_live_callback(
                task_id='R04-LIVE06-CBK-001',
                expected_session_id=ev['session_id'],
                expected_plan_sha256=ev['plan_sha256'],
                expected_candidate_sha256=ev['candidate_sha256'],
                authority_db_path=auth_copy,
                result_payload=payload,
                expected_result_sha256=rsha,
            )
            self.assertEqual(sub['execution_mode'], sca.MODE_R04_LIVE_BOUNDED)
            self.assertEqual(sub['terminal_state'], 'COMPLETE')
            self.assertTrue(sub['live_authorized'])
            self.assertTrue(sub['dispatch_authorized'])

            rb = cb.readback_and_verify('R04-LIVE06-CBK-001')
            self.assertTrue(rb['verified'])
            self.assertEqual(rb['terminal_state'], 'COMPLETE')
            self.assertTrue(rb['live_authorized'])
            self.assertTrue(rb['dispatch_authorized'])
            self.assertEqual(rb['candidate_sha256'], ev['candidate_sha256'])

            ack1 = cb.acknowledge('R04-LIVE06-CBK-001')
            ack2 = cb.acknowledge('R04-LIVE06-CBK-001')
            self.assertEqual(ack1['ack_id'], ack2['ack_id'])
            self.assertFalse(ack1['idempotent_replay'])
            self.assertTrue(ack2['idempotent_replay'])
            self.assertTrue(ack1['live_authorized'])
            self.assertTrue(ack1['dispatch_authorized'])

            # authority.db copy MUST be byte-identical (never modified or permit-touched)
            self.assertEqual(hashlib.sha256(auth_copy.read_bytes()).hexdigest(), auth_before_sha)

            READBACK_EVIDENCE_PATH.write_text(json.dumps({
                'guard_proof': GUARD_PROOF,
                'used_live06_readonly_copy': LIVE06_AUTH_DB.is_file(),
                'authority_db_unchanged': True,
                'r04_live_readback': {k: v for k, v in rb.items() if k != 'result_payload'},
                'r04_live_ack': ack1,
                'sqlite_meta': _ro_query(db_path, 'SELECT * FROM callback_meta'),
                'sqlite_journal': _ro_query(db_path, 'SELECT * FROM callback_journal ORDER BY seq'),
            }, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    # 2. COMPLETE vs COMPLETE_MOCKED distinction & SQLite CHECK enforcement
    def test_02_complete_vs_complete_mocked_distinction(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-DIST-01')
            sub = env['cbk'].submit_callback(
                task_id=env['task_id'], session_id=env['session_id'],
                result_payload=env['result_payload'], expected_result_sha256=env['result_sha'],
            )
            self.assertEqual(sub['execution_mode'], sca.MODE_SANDBOX_MOCKED)
            self.assertEqual(sub['terminal_state'], 'COMPLETE_MOCKED')
            self.assertFalse(sub['live_authorized'])
            self.assertFalse(sub['dispatch_authorized'])

            # SQLite CHECK forbids relabeling SANDBOX_MOCKED to COMPLETE
            c = sqlite3.connect(str(env['db_path']))
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute("UPDATE supervisor_callbacks SET terminal_state='COMPLETE' WHERE task_id=?", (env['task_id'],))
            finally:
                c.close()

            # SQLite CHECK forbids relabeling R04_LIVE_BOUNDED to COMPLETE_MOCKED
            auth_db = Path(tmp) / 'live_auth.db'
            rec = _make_r04_live_authority_db(auth_db)
            cb = sca.SupervisorCallbackAdapter.for_r04_live(Path(tmp) / 'live_cb.db', trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'LIVE-DIST-01', 'ok': True}
            cb.submit_r04_live_callback(
                task_id='LIVE-DIST-01', expected_session_id=rec['session_id'],
                expected_plan_sha256=rec['plan_sha256'], expected_candidate_sha256=rec['candidate_sha256'],
                authority_db_path=auth_db, result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
            )
            c2 = sqlite3.connect(str(Path(tmp) / 'live_cb.db'))
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    c2.execute("UPDATE supervisor_callbacks SET terminal_state='COMPLETE_MOCKED' WHERE task_id='LIVE-DIST-01'")
            finally:
                c2.close()

    # 3. live_authorized & dispatch_authorized tampering rejected
    def test_03_live_and_dispatch_authorized_tampering_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth_db = root / 'auth.db'
            rec = _make_r04_live_authority_db(auth_db)
            cb_db = root / 'cb.db'
            cb = sca.SupervisorCallbackAdapter.for_r04_live(cb_db, trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'LIVE-TAMP-01', 'ok': True}
            cb.submit_r04_live_callback(
                task_id='LIVE-TAMP-01', expected_session_id=rec['session_id'],
                expected_plan_sha256=rec['plan_sha256'], expected_candidate_sha256=rec['candidate_sha256'],
                authority_db_path=auth_db, result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
            )
            # Downgrade live_authorized to 0 -> rejected in readback & acknowledge
            c = sqlite3.connect(str(cb_db))
            try:
                c.execute("UPDATE supervisor_callbacks SET live_authorized=0 WHERE task_id='LIVE-TAMP-01'")
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_LIVE_AUTHORIZED_TAMPERED'):
                cb.readback_and_verify('LIVE-TAMP-01')
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_LIVE_AUTHORIZED_TAMPERED'):
                cb.acknowledge('LIVE-TAMP-01')

            # Restore live_authorized=1, downgrade dispatch_authorized=0 -> rejected
            c = sqlite3.connect(str(cb_db))
            try:
                c.execute("UPDATE supervisor_callbacks SET live_authorized=1, dispatch_authorized=0 WHERE task_id='LIVE-TAMP-01'")
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_DISPATCH_AUTHORIZED_TAMPERED'):
                cb.acknowledge('LIVE-TAMP-01')

    # 4. Missing or invalid candidate_sha256 rejected
    def test_04_missing_candidate_sha256_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth_db = root / 'auth_nocand.db'
            rec = _make_r04_live_authority_db(auth_db, candidate_sha256=None)
            cb = sca.SupervisorCallbackAdapter.for_r04_live(root / 'cb.db', trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'LIVE-NOCAND-01'}
            with self.assertRaisesRegex(sca.CallbackError, 'R04_CANDIDATE_SHA256_MISSING_OR_INVALID'):
                cb.submit_r04_live_callback(
                    task_id='LIVE-NOCAND-01', expected_session_id=rec['session_id'],
                    expected_plan_sha256=rec['plan_sha256'], expected_candidate_sha256='b' * 64,
                    authority_db_path=auth_db, result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
                )

    # 5. Wrong session & wrong plan binding rejected
    def test_05_wrong_session_and_plan_binding_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth_db = root / 'auth.db'
            rec = _make_r04_live_authority_db(auth_db)
            cb = sca.SupervisorCallbackAdapter.for_r04_live(root / 'cb.db', trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'LIVE-BIND-01'}
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_SESSION_MISMATCH'):
                cb.submit_r04_live_callback(
                    task_id='LIVE-BIND-01', expected_session_id=str(uuid.uuid4()),
                    expected_plan_sha256=rec['plan_sha256'], expected_candidate_sha256=rec['candidate_sha256'],
                    authority_db_path=auth_db, result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
                )
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_PLAN_MISMATCH'):
                cb.submit_r04_live_callback(
                    task_id='LIVE-BIND-01', expected_session_id=rec['session_id'],
                    expected_plan_sha256='f' * 64, expected_candidate_sha256=rec['candidate_sha256'],
                    authority_db_path=auth_db, result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
                )

    # 6. Four-archive mismatch & permit metadata mismatch rejected
    def test_06_four_archive_and_permit_metadata_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Permit mode mismatch
            auth_bad_permit = root / 'bad_permit.db'
            rec1 = _make_r04_live_authority_db(auth_bad_permit, permit_overrides={'mode': 'REHEARSAL_BOUNDED'})
            with self.assertRaisesRegex(sca.CallbackError, 'R04_PERMIT_MODE_MISMATCH'):
                sca.read_r04_live_authority_evidence(auth_bad_permit)

            # Permit session mismatch
            auth_bad_psess = root / 'bad_psess.db'
            _make_r04_live_authority_db(auth_bad_psess, permit_overrides={'session_id': str(uuid.uuid4())})
            with self.assertRaisesRegex(sca.CallbackError, 'R04_PERMIT_SESSION_MISMATCH'):
                sca.read_r04_live_authority_evidence(auth_bad_psess)

            # Four-archive mismatch on acknowledge()
            auth_ok = root / 'auth_ok.db'
            rec2 = _make_r04_live_authority_db(auth_ok)
            cb_db = root / 'cb_arc.db'
            cb = sca.SupervisorCallbackAdapter.for_r04_live(cb_db, trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'LIVE-ARC-01'}
            cb.submit_r04_live_callback(
                task_id='LIVE-ARC-01', expected_session_id=rec2['session_id'],
                expected_plan_sha256=rec2['plan_sha256'], expected_candidate_sha256=rec2['candidate_sha256'],
                authority_db_path=auth_ok, result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
            )
            c = sqlite3.connect(str(cb_db))
            try:
                c.execute("UPDATE supervisor_callbacks SET archive_bundle_sha256=? WHERE task_id='LIVE-ARC-01'", ('9' * 64,))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_ARCHIVE_BUNDLE_MISMATCH'):
                cb.acknowledge('LIVE-ARC-01')

    # 7. Cross-mode replay, duplicate task_id, duplicate session_id rejected
    def test_07_cross_mode_replay_and_duplicate_task_and_session_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_completed_handoff(tmp, 'SYNTH-XM-01')
            env['cbk'].submit_callback(
                task_id=env['task_id'], session_id=env['session_id'],
                result_payload=env['result_payload'], expected_result_sha256=env['result_sha'],
            )
            # Open same DB with R04_LIVE_BOUNDED adapter -> cross-mode readback & replay MUST fail!
            live_cb = sca.SupervisorCallbackAdapter.for_r04_live(env['db_path'], trusted_clock=SyntheticClock(NOW))
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_EXECUTION_MODE_MISMATCH'):
                live_cb.readback_and_verify(env['task_id'])
            with self.assertRaisesRegex(sca.CallbackError, 'CALLBACK_EXECUTION_MODE_MISMATCH'):
                live_cb.acknowledge(env['task_id'])

            auth_db = Path(tmp) / 'auth_xm.db'
            rec = _make_r04_live_authority_db(auth_db)
            p = {'task_id': env['task_id']}
            with self.assertRaisesRegex(sca.CallbackError, 'CROSS_MODE_REPLAY_REJECTED'):
                live_cb.submit_r04_live_callback(
                    task_id=env['task_id'], expected_session_id=rec['session_id'],
                    expected_plan_sha256=rec['plan_sha256'], expected_candidate_sha256=rec['candidate_sha256'],
                    authority_db_path=auth_db, result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
                )

            # Duplicate session_id under a different task_id MUST fail!
            p1 = {'task_id': 'LIVE-DUP-SESS-1'}
            live_cb.submit_r04_live_callback(
                task_id='LIVE-DUP-SESS-1', expected_session_id=rec['session_id'],
                expected_plan_sha256=rec['plan_sha256'], expected_candidate_sha256=rec['candidate_sha256'],
                authority_db_path=auth_db, result_payload=p1, expected_result_sha256=sca.compute_result_sha256(p1),
            )
            p2 = {'task_id': 'LIVE-DUP-SESS-2'}
            with self.assertRaisesRegex(sca.CallbackError, 'DUPLICATE_CALLBACK_REJECTED'):
                live_cb.submit_r04_live_callback(
                    task_id='LIVE-DUP-SESS-2', expected_session_id=rec['session_id'],
                    expected_plan_sha256=rec['plan_sha256'], expected_candidate_sha256=rec['candidate_sha256'],
                    authority_db_path=auth_db, result_payload=p2, expected_result_sha256=sca.compute_result_sha256(p2),
                )

    # 8. Concurrent multiprocessing ACK, process restart, and crash recovery in R04_LIVE_BOUNDED mode
    def test_08_r04_live_concurrent_multiprocess_ack_restart_and_crash_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            auth_db = root / 'auth_mp.db'
            rec = _make_r04_live_authority_db(auth_db)
            cb_db = root / 'cb_mp.db'
            cb = sca.SupervisorCallbackAdapter.for_r04_live(cb_db, trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'LIVE-MP-01'}
            cb.submit_r04_live_callback(
                task_id='LIVE-MP-01', expected_session_id=rec['session_id'],
                expected_plan_sha256=rec['plan_sha256'], expected_candidate_sha256=rec['candidate_sha256'],
                authority_db_path=auth_db, result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
            )
            # Crash before ACK -> leaves CALLBACK_VERIFIED
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_BEFORE_ACK'):
                cb.acknowledge('LIVE-MP-01', _fault='CRASH_BEFORE_ACK')

            # 6 separate OS processes race to recover & ACK
            worker_code = (
                "import sys, json\n"
                f"sys.path.insert(0, {str(BASE_DIR / 'offline_test_guard')!r})\n"
                f"sys.path.insert(0, {str(BASE_DIR)!r})\n"
                "from offline_guard_verifier import verify_and_activate_offline_guard\n"
                f"verify_and_activate_offline_guard({str(BASE_DIR)!r})\n"
                "import supervisor_callback_adapter as sca\n"
                "class C:\n"
                f"    def now_utc(self): return {NOW!r}\n"
                "cb = sca.SupervisorCallbackAdapter.for_r04_live(sys.argv[1], trusted_clock=C())\n"
                "print(json.dumps(cb.acknowledge(sys.argv[2]), sort_keys=True))\n"
            )
            procs = [
                subprocess.Popen([sys.executable, '-B', '-c', worker_code, str(cb_db), 'LIVE-MP-01'],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(6)
            ]
            res = []
            for prc in procs:
                out, err = prc.communicate(timeout=20)
                self.assertEqual(prc.returncode, 0, err)
                res.append(json.loads(out.strip()))
            self.assertEqual(len({r['ack_id'] for r in res}), 1)
            self.assertEqual(sum(1 for r in res if not r['idempotent_replay']), 1)
            self.assertEqual(sum(1 for r in res if r['idempotent_replay']), 5)
            j = _ro_query(cb_db, "SELECT * FROM callback_journal WHERE event='CALLBACK_ACKNOWLEDGED'")
            self.assertEqual(len(j), 1)

    # 9. Schema tampering & R01.1 v1.0 silent migration forbidden
    def test_09_schema_tampering_and_v1_silent_migration_forbidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            v1_db = root / 'v1_r01_1.db'
            c = sqlite3.connect(str(v1_db))
            try:
                c.execute("CREATE TABLE callback_meta (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version TEXT NOT NULL, domain TEXT NOT NULL)")
                c.execute("INSERT INTO callback_meta VALUES (1, '1.0', 'AB84D/SUPERVISOR_RESULT_CALLBACK/v1')")
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackDatabaseError, 'CALLBACK_V1_SILENT_MIGRATION_FORBIDDEN'):
                sca.SupervisorCallbackAdapter.for_r04_live(v1_db, trusted_clock=SyntheticClock(NOW))

            # Tamper v2.0 table schema
            v2_db = root / 'v2_tamper.db'
            cb = sca.SupervisorCallbackAdapter.for_r04_live(v2_db, trusted_clock=SyntheticClock(NOW))
            c2 = sqlite3.connect(str(v2_db))
            try:
                c2.execute("ALTER TABLE callback_journal ADD COLUMN extra_col TEXT")
                c2.commit()
            finally:
                c2.close()
            with self.assertRaisesRegex(sca.CallbackDatabaseError, 'CALLBACK_SCHEMA_MISMATCH:callback_journal'):
                cb.journal_events()

    # 10. Immutability of Runtime R04, Callback R01.1, Bridge R02 & offline guard blocking
    def test_10_immutability_and_offline_guard(self):
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.connect(('203.0.113.1', 443))
            finally:
                s.close()
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_AGENTAPI'):
            subprocess.Popen(['agentapi_blocked_probe.exe', '--version'])

        r04 = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_TEMPORAL_RECOVERY_INV19_R04')
        if (r04 / 'SHA256SUMS.txt').is_file():
            rows = [l.strip().split('  ', 1) for l in (r04 / 'SHA256SUMS.txt').read_text(encoding='utf-8').splitlines() if l.strip()]
            self.assertEqual(sum(1 for h, rel in rows if hashlib.sha256((r04 / rel).read_bytes()).hexdigest() == h), 230)
        cb_r01_1 = Path(r'D:\AI-SYSTEM\AB84D_SUPERVISOR_CALLBACK_INTEGRATION_R01_1\supervisor_callback_adapter.py')
        if cb_r01_1.is_file():
            self.assertEqual(hashlib.sha256(cb_r01_1.read_bytes()).hexdigest(), '2f2353efb2727970d6f6f34b78bd6a7b94ea91593547abb7723cdac24b910347')
        b02 = Path(r'D:\AI-SYSTEM\AB84D_PROPOSAL_CONTROLLER_BRIDGE_R02\proposal_handoff_adapter.py')
        if b02.is_file():
            self.assertEqual(hashlib.sha256(b02.read_bytes()).hexdigest(), 'ae892d3c9bede9280e7b0a90a048409379e8278f84241780342ef5f6b1e71517')


if __name__ == '__main__':
    unittest.main(verbosity=2)
