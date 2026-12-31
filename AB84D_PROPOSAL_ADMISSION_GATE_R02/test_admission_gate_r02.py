"""Offline regression & adversarial tests for Proposal Admission Gate R02 (REG-05 & REG-06)."""
import concurrent.futures
import hashlib
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

GATE_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(GATE_DIR))
import proposal_registry as pr
import admission_gate as ag

NOW = '2026-12-23T03:00:00Z'
FUTURE = '2026-12-23T03:30:00Z'
FUTURE_2 = '2026-12-23T03:45:00Z'
PAST = '2026-12-23T02:59:59Z'
ORCH07_BODY = b'{"task_id":"RES-AB-DOT-ORCH07","operation":"echo_ping","synthetic":true,"live_authorized":false,"dispatch_authorized":false}'
MOCK_SECRET = b'SYNTHETIC_OFFLINE_TEST_SECRET_KEY_32B!'


class SyntheticClock:
    def __init__(self, ts: str):
        self.ts = ts
    def now_utc(self) -> str:
        return self.ts


def _make_body(task_id='SYNTH-TASK-001', expires_at=FUTURE, **overrides):
    obj = {
        'task_id': task_id,
        'operation': 'echo_ping',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': expires_at,
    }
    obj.update(overrides)
    return json.dumps(obj, separators=(',', ':')).encode('utf-8')


class TestRegistryPreserved(unittest.TestCase):
    """Preserves all Registry R02/R02.1 functional tests semantically."""

    def test_01_valid_synthetic_proposal_staged_unapproved(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            res = reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9001, issue_number=2, body_bytes=_make_body('SYNTH-001'), now_utc=NOW)
            self.assertEqual(res['status'], 'UNAPPROVED_PROPOSAL')
            self.assertFalse(res['executable'])

    def test_02_historical_orch07_evidence_only_never_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            res = reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=pr.ORCH07_ISSUE_ID, issue_number=1, body_bytes=ORCH07_BODY, expected_payload_sha256=pr.ORCH07_PAYLOAD_SHA256, now_utc=NOW)
            self.assertEqual(res['status'], 'HISTORICAL_TRANSPORT_EVIDENCE_ONLY')
            self.assertFalse(res['executable'])

    def test_03_duplicate_submission_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            body = _make_body('SYNTH-DUP')
            reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9002, issue_number=3, body_bytes=body, now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'DUPLICATE_PROPOSAL'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9003, issue_number=4, body_bytes=body, now_utc=NOW)

    def test_04_duplicate_after_process_restart_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'registry.db'
            reg = pr.ProposalRegistry(db)
            body = _make_body('SYNTH-RESTART')
            reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9004, issue_number=5, body_bytes=body, now_utc=NOW)
            child = (
                f"import sys; sys.path.insert(0, {str(GATE_DIR)!r}); import proposal_registry as pr; "
                f"pr.ProposalRegistry({str(db)!r}).register(repository_id={pr.PROPOSAL_REPO_ID}, issue_id=9005, issue_number=6, body_bytes={body!r}, now_utc={NOW!r})"
            )
            p = subprocess.run([sys.executable, '-B', '-c', child], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('DUPLICATE_PROPOSAL', p.stderr)

    def test_05_same_task_id_changed_payload_valid_schema_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9006, issue_number=7, body_bytes=_make_body('SYNTH-TAMPER', expires_at=FUTURE), now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'PAYLOAD_CONFLICT_TAMPERED'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9007, issue_number=8, body_bytes=_make_body('SYNTH-TAMPER', expires_at=FUTURE_2), now_utc=NOW)

    def test_06_concurrent_duplicate_registration_exactly_one_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'registry.db'
            pr.ProposalRegistry(db)
            body = _make_body('SYNTH-RACE')
            wins, dups = 0, 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                for f in [ex.submit(lambda i: pr.ProposalRegistry(db).register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9100 + i, issue_number=10 + i, body_bytes=body, now_utc=NOW), i) for i in range(6)]:
                    try:
                        if f.result()['status'] == 'UNAPPROVED_PROPOSAL':
                            wins += 1
                    except pr.ProposalError as e:
                        if 'DUPLICATE_PROPOSAL' in str(e):
                            dups += 1
            self.assertEqual((wins, dups), (1, 5))

    def test_07_expired_proposal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'PROPOSAL_EXPIRED'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9010, issue_number=11, body_bytes=_make_body('SYNTH-EXP', expires_at=PAST), now_utc=NOW)

    def test_08_invalid_repository_identity_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'INVALID_REPOSITORY_ID'):
                reg.register(repository_id=1476547815, issue_id=9011, issue_number=12, body_bytes=_make_body('SYNTH-REPO'), now_utc=NOW)

    def test_09_invalid_schema_duplicate_key_nan_and_digest_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'DUPLICATE_JSON_KEY'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9012, issue_number=13, body_bytes=b'{"task_id":"A","task_id":"B"}', now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'NON_STANDARD_JSON_CONSTANT'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9013, issue_number=14, body_bytes=b'{"task_id":"A","operation":"echo_ping","synthetic":true,"live_authorized":false,"dispatch_authorized":false,"expires_at":NaN}', now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'PAYLOAD_DIGEST_MISMATCH'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9014, issue_number=15, body_bytes=_make_body('SYNTH-DIG'), expected_payload_sha256='0' * 64, now_utc=NOW)

    def test_10_live_or_dispatch_authorization_injection_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'UNAUTHORIZED_EXECUTION_FLAG'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9015, issue_number=16, body_bytes=_make_body('SYNTH-LIVE', live_authorized=True), now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'UNAUTHORIZED_EXECUTION_FLAG'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9016, issue_number=17, body_bytes=_make_body('SYNTH-DISP', dispatch_authorized=True), now_utc=NOW)

    def test_11_transaction_rollback_and_database_error_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'registry.db'
            reg = pr.ProposalRegistry(db)
            bad_conn = mock.MagicMock()
            bad_conn.execute.side_effect = [None, sqlite3.OperationalError('disk I/O error'), None]
            with mock.patch.object(reg, '_connect', return_value=bad_conn):
                with self.assertRaisesRegex(pr.ProposalDatabaseError, 'DB_TX_FAILED:OperationalError'):
                    reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9017, issue_number=18, body_bytes=_make_body('SYNTH-DBERR'), now_utc=NOW)
            self.assertIsNone(reg.get_by_task_id('SYNTH-DBERR'))

    def test_12_reg01_historical_identities_reserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            for iid, inum, tid in [(pr.ORCH07_ISSUE_ID, 1, pr.ORCH07_TASK_ID), (99999, 2, pr.ORCH07_TASK_ID), (99998, 1, 'SYNTH-OTHER')]:
                with self.assertRaisesRegex(pr.ProposalError, 'RESERVED_HISTORICAL_IDENTITY_CONFLICT'):
                    reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=iid, issue_number=inum, body_bytes=_make_body(tid), now_utc=NOW)

    def test_13_reg02_unknown_fields_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'UNKNOWN_PAYLOAD_FIELD'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9020, issue_number=20, body_bytes=_make_body('SYNTH-UNK1', owner_permit='PRM-FAKE00000001'), now_utc=NOW)

    def test_14_reg03_reg04_registry_meta_tamper_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'meta.db'
            reg = pr.ProposalRegistry(db)
            reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9021, issue_number=21, body_bytes=_make_body('SYNTH-M'), now_utc=NOW)
            conn = sqlite3.connect(str(db))
            conn.execute("UPDATE registry_meta SET schema_version = '9.9' WHERE id = 1;")
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(pr.ProposalDatabaseError, 'REGISTRY_META_MISMATCH'):
                pr.ProposalRegistry(db)
            with self.assertRaisesRegex(pr.ProposalDatabaseError, 'REGISTRY_META_MISMATCH'):
                reg.get_by_task_id('SYNTH-M')


class TestAdmissionGateR02(unittest.TestCase):
    """Functional + adversarial tests for Admission Gate R02 (REG-05 & REG-06)."""

    def _setup(self, tmp, now=NOW):
        db = pathlib.Path(tmp) / 'gate.db'
        clock = SyntheticClock(now)
        verifier = ag.SyntheticMockOwnerVerifier(MOCK_SECRET)
        gate = ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=clock)
        return db, clock, verifier, gate

    def _register_sample(self, gate, task_id='SYNTH-ADM-01', issue_id=9501, issue_number=51, expires_at=FUTURE):
        return gate.registry.register(
            repository_id=pr.PROPOSAL_REPO_ID, issue_id=issue_id, issue_number=issue_number,
            body_bytes=_make_body(task_id, expires_at=expires_at), now_utc=NOW,
        )

    def _issue_mock_permit(self, verifier, reg_rec, permit_id='PRM-MOCKGATE000001', **overrides):
        kw = dict(
            permit_id=permit_id,
            repository_id=reg_rec['repository_id'],
            issue_id=reg_rec['issue_id'],
            task_id=reg_rec['task_id'],
            payload_sha256=reg_rec['payload_sha256'],
            canonical_digest=reg_rec['canonical_digest'],
            expires_at=FUTURE,
        )
        kw.update(overrides)
        return verifier.issue_synthetic_receipt(**kw)

    def test_15_historical_orch07_cannot_be_admitted(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate = self._setup(tmp)
            rec = gate.registry.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=pr.ORCH07_ISSUE_ID, issue_number=1, body_bytes=ORCH07_BODY, expected_payload_sha256=pr.ORCH07_PAYLOAD_SHA256, now_utc=NOW)
            permit = self._issue_mock_permit(verifier, rec, permit_id='PRM-HIST00000001')
            with self.assertRaisesRegex(ag.AdmissionError, 'HISTORICAL_EVIDENCE_NOT_ADMITTABLE'):
                gate.admit(task_id=pr.ORCH07_TASK_ID, permit_evidence=permit)

    def test_16_missing_and_expired_proposal_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, clock, verifier, gate = self._setup(tmp)
            p_miss = verifier.issue_synthetic_receipt(permit_id='PRM-MISS00000001', repository_id=pr.PROPOSAL_REPO_ID, issue_id=999, task_id='NONE', payload_sha256='a' * 64, canonical_digest='b' * 64, expires_at=FUTURE)
            with self.assertRaisesRegex(ag.AdmissionError, 'PROPOSAL_NOT_FOUND'):
                gate.admit(task_id='NONE', permit_evidence=p_miss)
            rec = self._register_sample(gate, 'SYNTH-EXP')
            permit = self._issue_mock_permit(verifier, rec, expires_at=FUTURE_2)
            clock.ts = FUTURE
            with self.assertRaisesRegex(ag.AdmissionError, 'PROPOSAL_EXPIRED'):
                gate.admit(task_id='SYNTH-EXP', permit_evidence=permit)

    def test_17_unverified_cross_task_digest_tamper_and_injection_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate = self._setup(tmp)
            rec_a = self._register_sample(gate, 'SYNTH-A', issue_id=9510, issue_number=60)
            rec_b = self._register_sample(gate, 'SYNTH-B', issue_id=9511, issue_number=61)
            for bad in (None, True, 'PRM-REGEXONLY12345'):
                with self.assertRaisesRegex(ag.AdmissionError, 'UNVERIFIED_PERMIT_AUTHORITY'):
                    gate.admit(task_id='SYNTH-A', permit_evidence=bad)
            p_a = self._issue_mock_permit(verifier, rec_a, permit_id='PRM-TASKA0000001')
            with self.assertRaisesRegex(ag.AdmissionError, 'PERMIT_IDENTITY_BINDING_MISMATCH|PERMIT_TASK_BINDING_MISMATCH'):
                gate.admit(task_id='SYNTH-B', permit_evidence=p_a)
            p_inj = self._issue_mock_permit(verifier, rec_a, permit_id='PRM-INJ000000001', live_authorized=True)
            with self.assertRaisesRegex(ag.AdmissionError, 'UNAUTHORIZED_EXECUTION_FLAG_IN_PERMIT'):
                gate.admit(task_id='SYNTH-A', permit_evidence=p_inj)
            conn = sqlite3.connect(str(db))
            conn.execute("UPDATE proposals SET payload_sha256 = ? WHERE task_id = 'SYNTH-A';", ('f' * 64,))
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionError, 'PERMIT_DIGEST_BINDING_MISMATCH'):
                gate.admit(task_id='SYNTH-A', permit_evidence=p_a)

    def test_18_valid_admit_duplicate_concurrent_and_restart_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate = self._setup(tmp)
            rec = self._register_sample(gate, 'SYNTH-OK')
            p1 = self._issue_mock_permit(verifier, rec, permit_id='PRM-OKMOCK000001')
            cand = gate.admit(task_id='SYNTH-OK', permit_evidence=p1)
            self.assertEqual(cand['status'], 'ADMITTED_NON_EXECUTABLE_CANDIDATE')
            self.assertEqual(cand['authorization_origin'], ag.MOCK_AUTH_ORIGIN)
            self.assertFalse(cand['live_authorized'])
            self.assertFalse(cand['dispatch_authorized'])
            self.assertFalse(cand['executable'])
            with self.assertRaisesRegex(ag.AdmissionError, 'DUPLICATE_ADMISSION_REJECTED'):
                gate.admit(task_id='SYNTH-OK', permit_evidence=self._issue_mock_permit(verifier, rec, permit_id='PRM-OKMOCK000002'))

            # Process restart replay
            child = (
                f"import sys; sys.path.insert(0, {str(GATE_DIR)!r}); import admission_gate as ag; "
                f"v = ag.SyntheticMockOwnerVerifier({MOCK_SECRET!r}); "
                f"c = type('C', (), {{'now_utc': lambda self: {NOW!r}}})(); "
                f"g = ag.ProposalAdmissionGate({str(db)!r}, authority_verifier=v, trusted_clock=c); "
                f"p = v.issue_synthetic_receipt(permit_id='PRM-OKMOCK000003', repository_id={rec['repository_id']}, issue_id={rec['issue_id']}, task_id={rec['task_id']!r}, payload_sha256={rec['payload_sha256']!r}, canonical_digest={rec['canonical_digest']!r}, expires_at={FUTURE!r}); "
                "g.admit(task_id='SYNTH-OK', permit_evidence=p)"
            )
            res = subprocess.run([sys.executable, '-B', '-c', child], capture_output=True, text=True)
            self.assertNotEqual(res.returncode, 0)
            self.assertIn('DUPLICATE_ADMISSION_REJECTED', res.stderr)

            # Concurrent admission race
            rec2 = self._register_sample(gate, 'SYNTH-RACE', issue_id=9520, issue_number=70)
            wins, dups = 0, 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                def _w(i):
                    g = ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))
                    return g.admit(task_id='SYNTH-RACE', permit_evidence=self._issue_mock_permit(verifier, rec2, permit_id=f'PRM-RACE0000000{i}'))
                for f in [ex.submit(_w, i) for i in range(6)]:
                    try:
                        if f.result()['status'] == 'ADMITTED_NON_EXECUTABLE_CANDIDATE':
                            wins += 1
                    except ag.AdmissionError:
                        dups += 1
            self.assertEqual((wins, dups), (1, 5))

    # --- REG-05 ADVERSARIAL SCHEMA TESTS ---
    def test_19_reg05_missing_admissions_table_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate = self._setup(tmp)
            rec = self._register_sample(gate, 'SYNTH-S1')
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_TABLE_MISSING'):
                gate.get_admission('SYNTH-S1')
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_TABLE_MISSING'):
                gate.admit(task_id='SYNTH-S1', permit_evidence=self._issue_mock_permit(verifier, rec))

    def test_20_reg05_missing_columns_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            conn.execute('CREATE TABLE admissions (id INTEGER PRIMARY KEY, task_id TEXT UNIQUE);')
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_COLUMNS_MISSING'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_21_reg05_missing_unique_constraints_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            conn.execute("""
                CREATE TABLE admissions (
                    id INTEGER PRIMARY KEY, admission_schema_version TEXT, repository_id INTEGER,
                    issue_id INTEGER, issue_number INTEGER, task_id TEXT, payload_sha256 TEXT,
                    canonical_digest TEXT, permit_id TEXT, authorization_origin TEXT, binding_digest TEXT,
                    status TEXT CHECK (status IN ('ADMITTED_NON_EXECUTABLE_CANDIDATE', 'ADMISSION_UNCERTAIN_HALTED')),
                    live_authorized INTEGER CHECK (live_authorized = 0),
                    dispatch_authorized INTEGER CHECK (dispatch_authorized = 0),
                    admitted_at TEXT, FOREIGN KEY (task_id) REFERENCES proposals(task_id)
                );
            """)
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_UNIQUE_CONSTRAINT_MISSING'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_22_reg05_missing_check_constraints_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            conn.execute("""
                CREATE TABLE admissions (
                    id INTEGER PRIMARY KEY, admission_schema_version TEXT, repository_id INTEGER,
                    issue_id INTEGER, issue_number INTEGER, task_id TEXT UNIQUE, payload_sha256 TEXT,
                    canonical_digest TEXT, permit_id TEXT UNIQUE, authorization_origin TEXT, binding_digest TEXT,
                    status TEXT, live_authorized INTEGER, dispatch_authorized INTEGER,
                    admitted_at TEXT, FOREIGN KEY (task_id) REFERENCES proposals(task_id)
                );
            """)
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_CHECK_CONSTRAINT_MISSING'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_23_reg05_wrong_admission_schema_version_and_post_init_meta_tamper_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate = self._setup(tmp)
            rec = self._register_sample(gate, 'SYNTH-VER')
            conn = sqlite3.connect(str(db))
            conn.execute("UPDATE admission_meta SET admission_schema_version = '1.0' WHERE id = 1;")
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_META_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_META_MISMATCH'):
                gate.get_admission('SYNTH-VER')
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_META_MISMATCH'):
                gate.admit(task_id='SYNTH-VER', permit_evidence=self._issue_mock_permit(verifier, rec))
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_META_MISMATCH'):
                gate.recover_uncertain_admission('SYNTH-VER')

    # --- REG-06 ADVERSARIAL UNCERTAIN-STATE & RECOVERY TESTS ---
    def test_24_reg06_unrestricted_mark_uncertain_removed_and_arbitrary_recovery_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, _, gate = self._setup(tmp)
            self.assertFalse(hasattr(gate, 'mark_uncertain_halted'))
            self._register_sample(gate, 'SYNTH-NOJ')
            with self.assertRaisesRegex(ag.AdmissionError, 'NO_UNCERTAIN_EVIDENCE_FOR_RECOVERY'):
                gate.recover_uncertain_admission('SYNTH-NOJ')
            with self.assertRaisesRegex(ag.AdmissionError, 'NO_UNCERTAIN_EVIDENCE_FOR_RECOVERY'):
                gate.recover_uncertain_admission('ARBITRARY-UNKNOWN-TASK')

    def test_25_reg06_genuine_crash_blocks_retry_and_controlled_recovery_succeeds_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate = self._setup(tmp)
            rec = self._register_sample(gate, 'SYNTH-CRASH')
            p1 = self._issue_mock_permit(verifier, rec, permit_id='PRM-CRASH0000001')

            def _boom():
                raise RuntimeError('SIMULATED_PROCESS_CRASH_AFTER_JOURNAL')

            with self.assertRaisesRegex(RuntimeError, 'SIMULATED_PROCESS_CRASH_AFTER_JOURNAL'):
                gate.admit(task_id='SYNTH-CRASH', permit_evidence=p1, _fault_after_journal_hook=_boom)

            # Retry of admit() MUST fail closed with ADMISSION_UNCERTAIN_NO_RETRY
            with self.assertRaisesRegex(ag.AdmissionError, 'ADMISSION_UNCERTAIN_NO_RETRY'):
                gate.admit(task_id='SYNTH-CRASH', permit_evidence=self._issue_mock_permit(verifier, rec, permit_id='PRM-CRASH0000002'))

            # Controlled recovery transitions genuinely uncertain PENDING_ADMISSION -> ADMISSION_UNCERTAIN_HALTED
            rec_res = gate.recover_uncertain_admission('SYNTH-CRASH')
            self.assertEqual(rec_res['status'], 'ADMISSION_UNCERTAIN_HALTED')
            self.assertFalse(rec_res['live_authorized'])
            self.assertFalse(rec_res['dispatch_authorized'])
            self.assertFalse(rec_res['executable'])

            # Repeated recovery invocation rejected
            with self.assertRaisesRegex(ag.AdmissionError, 'ALREADY_RECOVERED_UNCERTAIN_HALTED'):
                gate.recover_uncertain_admission('SYNTH-CRASH')

    def test_26_reg06_crash_during_recovery_rolls_back_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, verifier, gate = self._setup(tmp)
            rec = self._register_sample(gate, 'SYNTH-RECCRASH')
            p1 = self._issue_mock_permit(verifier, rec, permit_id='PRM-RECCRASH0001')
            with self.assertRaises(RuntimeError):
                gate.admit(task_id='SYNTH-RECCRASH', permit_evidence=p1, _fault_after_journal_hook=lambda: (_ for _ in ()).throw(RuntimeError('CRASH')))
            bad_conn = mock.MagicMock()
            bad_conn.execute.side_effect = [None, sqlite3.OperationalError('io error'), None]
            with mock.patch.object(gate.registry, '_connect', return_value=bad_conn):
                with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'RECOVERY_TX_FAILED:OperationalError'):
                    gate.recover_uncertain_admission('SYNTH-RECCRASH')
            # Still no admissions row; subsequent recovery can proceed cleanly
            self.assertIsNone(gate.get_admission('SYNTH-RECCRASH'))
            self.assertEqual(gate.recover_uncertain_admission('SYNTH-RECCRASH')['status'], 'ADMISSION_UNCERTAIN_HALTED')

    def test_27_reg06_concurrent_recovery_exactly_one_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, gate = self._setup(tmp)
            rec = self._register_sample(gate, 'SYNTH-CONCREC')
            p1 = self._issue_mock_permit(verifier, rec, permit_id='PRM-CONCREC00001')
            with self.assertRaises(RuntimeError):
                gate.admit(task_id='SYNTH-CONCREC', permit_evidence=p1, _fault_after_journal_hook=lambda: (_ for _ in ()).throw(RuntimeError('CRASH')))
            wins, rejected = 0, 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                def _r(_):
                    return ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW)).recover_uncertain_admission('SYNTH-CONCREC')
                for f in [ex.submit(_r, i) for i in range(6)]:
                    try:
                        if f.result()['status'] == 'ADMISSION_UNCERTAIN_HALTED':
                            wins += 1
                    except ag.AdmissionError as e:
                        if 'ALREADY_RECOVERED_UNCERTAIN_HALTED' in str(e):
                            rejected += 1
            self.assertEqual((wins, rejected), (1, 5))


if __name__ == '__main__':
    unittest.main(verbosity=2)
