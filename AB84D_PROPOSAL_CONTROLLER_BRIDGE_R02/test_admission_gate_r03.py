"""Offline regression & adversarial tests for Proposal Admission Gate R03 (REG-07)."""
import concurrent.futures
import hashlib
import pathlib
import sqlite3
import sys
import tempfile
import unittest

GATE_DIR = pathlib.Path(__file__).resolve().parent
R02_DIR = pathlib.Path(r'D:\AI-SYSTEM\AB84D_PROPOSAL_ADMISSION_GATE_R02')
sys.path.insert(0, str(GATE_DIR))
import proposal_registry as pr
import admission_gate as ag

# Import all 27 preserved R02 tests dynamically against R03 modules
sys.path.insert(1, str(R02_DIR))
from test_admission_gate_r02 import (
    FUTURE,
    MOCK_SECRET,
    NOW,
    SyntheticClock,
    TestAdmissionGateR02 as _BaseTestAdmissionGateR02,
    TestRegistryPreserved,
    _make_body,
)


class TestAdmissionGateR02(_BaseTestAdmissionGateR02):
    """Preserves all R02 tests semantically against R03's stricter schema contract."""

    def test_20_reg05_missing_columns_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            conn.execute('CREATE TABLE admissions (id INTEGER PRIMARY KEY, task_id TEXT UNIQUE);')
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_COLUMNS_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_21_reg05_missing_unique_constraints_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            conn.execute(ag.ADMISSIONS_DDL.replace(' TEXT NOT NULL UNIQUE', ' TEXT NOT NULL'))
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_SCHEMA_FINGERPRINT_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_22_reg05_missing_check_constraints_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, _, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            conn.execute(ag.ADMISSIONS_DDL.replace(' CHECK (live_authorized = 0)', ''))
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_SCHEMA_FINGERPRINT_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))


class TestAdmissionGateR03Reg07(unittest.TestCase):
    """Adversarial tests closing REG-07 (canonical DDL + PRAGMA structural validation)."""

    def _setup(self, tmp):
        db = pathlib.Path(tmp) / 'gate.db'
        clock = SyntheticClock(NOW)
        verifier = ag.SyntheticMockOwnerVerifier(MOCK_SECRET)
        gate = ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=clock)
        return db, verifier, gate

    def _reg_and_permit(self, gate, verifier, task_id='SYNTH-R03-01', issue_id=9601, issue_number=81):
        rec = gate.registry.register(
            repository_id=pr.PROPOSAL_REPO_ID, issue_id=issue_id, issue_number=issue_number,
            body_bytes=_make_body(task_id, expires_at=FUTURE), now_utc=NOW,
        )
        p = verifier.issue_synthetic_receipt(
            permit_id=f'PRM-R03{issue_number:010d}', repository_id=rec['repository_id'],
            issue_id=rec['issue_id'], task_id=rec['task_id'],
            payload_sha256=rec['payload_sha256'], canonical_digest=rec['canonical_digest'], expires_at=FUTURE,
        )
        return rec, p

    def test_28_r02_evidence_unchanged(self):
        r02_zip = pathlib.Path(r'D:\AI-SYSTEM\AB84D_PROPOSAL_ADMISSION_GATE_R02_EVIDENCE.zip')
        if not r02_zip.is_file():
            self.skipTest('Local Windows R02 evidence ZIP not present in portable environment')
        self.assertEqual(
            hashlib.sha256(r02_zip.read_bytes()).hexdigest(),
            '535dba0f89cd6db5beb62508d64940b4706ef59bc34557f9166fbf1f7433345a',
        )

    def test_29_missing_journal_columns_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admission_journal;')
            conn.execute('CREATE TABLE admission_journal (task_id TEXT PRIMARY KEY, state TEXT NOT NULL);')
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_JOURNAL_COLUMNS_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_30_missing_journal_unique_constraint_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admission_journal;')
            conn.execute("""
                CREATE TABLE admission_journal (
                    task_id TEXT PRIMARY KEY,
                    permit_id TEXT NOT NULL,
                    authorization_origin TEXT NOT NULL,
                    binding_digest TEXT NOT NULL,
                    state TEXT NOT NULL CHECK (state IN ('PENDING_ADMISSION', 'COMMITTED', 'UNCERTAIN_HALTED')),
                    recorded_at TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES proposals(task_id)
                );
            """)
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_JOURNAL_SCHEMA_FINGERPRINT_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_31_missing_journal_check_constraint_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admission_journal;')
            conn.execute("""
                CREATE TABLE admission_journal (
                    task_id TEXT PRIMARY KEY,
                    permit_id TEXT NOT NULL UNIQUE,
                    authorization_origin TEXT NOT NULL,
                    binding_digest TEXT NOT NULL,
                    state TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    FOREIGN KEY (task_id) REFERENCES proposals(task_id)
                );
            """)
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_JOURNAL_SCHEMA_FINGERPRINT_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_32_missing_journal_foreign_key_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admission_journal;')
            conn.execute("""
                CREATE TABLE admission_journal (
                    task_id TEXT PRIMARY KEY,
                    permit_id TEXT NOT NULL UNIQUE,
                    authorization_origin TEXT NOT NULL,
                    binding_digest TEXT NOT NULL,
                    state TEXT NOT NULL CHECK (state IN ('PENDING_ADMISSION', 'COMMITTED', 'UNCERTAIN_HALTED')),
                    recorded_at TEXT NOT NULL
                );
            """)
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_JOURNAL_SCHEMA_FINGERPRINT_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_33_additional_unexpected_column_on_admissions_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, gate = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('ALTER TABLE admissions ADD COLUMN rogue_col TEXT;')
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_COLUMNS_MISMATCH'):
                gate.get_admission('ANY')

    def test_34_modified_admissions_check_constraint_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            conn.execute(ag.ADMISSIONS_DDL.replace('live_authorized = 0', 'live_authorized IN (0, 1)'))
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_SCHEMA_FINGERPRINT_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_35_spoofed_ddl_comments_or_tokens_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, _ = self._setup(tmp)
            conn = sqlite3.connect(str(db))
            conn.execute('DROP TABLE admissions;')
            # Attempt to spoof substring check via SQL comment while weakening CHECK
            spoofed = ag.ADMISSIONS_DDL.replace(
                'live_authorized INTEGER NOT NULL CHECK (live_authorized = 0)',
                '/* live_authorized = 0 */ live_authorized INTEGER NOT NULL',
            )
            conn.execute(spoofed)
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSIONS_SCHEMA_FINGERPRINT_MISMATCH'):
                ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))

    def test_36_schema_tampering_after_init_and_during_recovery_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, gate = self._setup(tmp)
            rec, p = self._reg_and_permit(gate, verifier, 'SYNTH-RECTMP', 9602, 82)
            with self.assertRaises(RuntimeError):
                gate.admit(task_id='SYNTH-RECTMP', permit_evidence=p, _fault_after_journal_hook=lambda: (_ for _ in ()).throw(RuntimeError('CRASH')))
            conn = sqlite3.connect(str(db))
            conn.execute('ALTER TABLE admission_journal ADD COLUMN extra_col TEXT;')
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(ag.AdmissionDatabaseError, 'ADMISSION_JOURNAL_COLUMNS_MISMATCH'):
                gate.recover_uncertain_admission('SYNTH-RECTMP')

    def test_37_concurrent_schema_validation_and_registration(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, verifier, gate = self._setup(tmp)
            def _worker(i):
                g = ag.ProposalAdmissionGate(db, authority_verifier=verifier, trusted_clock=SyntheticClock(NOW))
                rec = g.registry.register(
                    repository_id=pr.PROPOSAL_REPO_ID, issue_id=9700 + i, issue_number=100 + i,
                    body_bytes=_make_body(f'SYNTH-CONC-{i}', expires_at=FUTURE), now_utc=NOW,
                )
                p = verifier.issue_synthetic_receipt(
                    permit_id=f'PRM-CONC0000{i:04d}', repository_id=rec['repository_id'],
                    issue_id=rec['issue_id'], task_id=rec['task_id'],
                    payload_sha256=rec['payload_sha256'], canonical_digest=rec['canonical_digest'], expires_at=FUTURE,
                )
                return g.admit(task_id=rec['task_id'], permit_evidence=p)
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                results = [f.result() for f in [ex.submit(_worker, i) for i in range(6)]]
            self.assertEqual(len(results), 6)
            self.assertTrue(all(r['status'] == 'ADMITTED_NON_EXECUTABLE_CANDIDATE' and not r['executable'] for r in results))


if __name__ == '__main__':
    del _BaseTestAdmissionGateR02
    unittest.main(verbosity=2)
else:
    del _BaseTestAdmissionGateR02
