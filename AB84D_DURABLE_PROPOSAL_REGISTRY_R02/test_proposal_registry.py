"""Offline regression & adversarial tests for Durable Proposal Registry R02."""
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

REG_DIR = pathlib.Path(__file__).resolve().parent
R01_DIR = pathlib.Path(r'D:\AI-SYSTEM\AB84D_DURABLE_PROPOSAL_REGISTRY_R01')
sys.path.insert(0, str(REG_DIR))
import proposal_registry as pr

NOW = '2026-12-22T15:00:00Z'
FUTURE = '2026-12-22T15:30:00Z'
FUTURE_2 = '2026-12-22T15:45:00Z'
PAST = '2026-12-22T14:59:59Z'

ORCH07_BODY = b'{"task_id":"RES-AB-DOT-ORCH07","operation":"echo_ping","synthetic":true,"live_authorized":false,"dispatch_authorized":false}'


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


class TestProposalRegistryR02(unittest.TestCase):
    def test_00_r01_evidence_unchanged(self):
        r01_zip = pathlib.Path(r'D:\AI-SYSTEM\AB84D_DURABLE_PROPOSAL_REGISTRY_R01_EVIDENCE.zip')
        self.assertEqual(
            hashlib.sha256(r01_zip.read_bytes()).hexdigest(),
            'a975ac0aad7c6975a3f238a7f6b6c0dd39c5c2fc086920c203ef03db2d985155',
        )

    def test_01_valid_synthetic_proposal_staged_unapproved(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            res = reg.register(
                repository_id=pr.PROPOSAL_REPO_ID, issue_id=9001, issue_number=2,
                body_bytes=_make_body('SYNTH-001'), now_utc=NOW,
            )
            self.assertEqual(res['status'], 'UNAPPROVED_PROPOSAL')
            self.assertFalse(res['executable'])

    def test_02_historical_orch07_evidence_only_never_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            res = reg.register(
                repository_id=pr.PROPOSAL_REPO_ID, issue_id=pr.ORCH07_ISSUE_ID, issue_number=1,
                body_bytes=ORCH07_BODY, expected_payload_sha256=pr.ORCH07_PAYLOAD_SHA256, now_utc=NOW,
            )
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
                f"import sys; sys.path.insert(0, {str(REG_DIR)!r}); "
                "import proposal_registry as pr; "
                f"reg = pr.ProposalRegistry({str(db)!r}); "
                f"reg.register(repository_id={pr.PROPOSAL_REPO_ID}, issue_id=9005, issue_number=6, body_bytes={body!r}, now_utc={NOW!r})"
            )
            p = subprocess.run([sys.executable, '-B', '-c', child], capture_output=True, text=True)
            self.assertNotEqual(p.returncode, 0)
            self.assertIn('DUPLICATE_PROPOSAL', p.stderr)

    def test_05_same_task_id_changed_payload_valid_schema_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9006, issue_number=7, body_bytes=_make_body('SYNTH-TAMPER', expires_at=FUTURE), now_utc=NOW)
            modified = _make_body('SYNTH-TAMPER', expires_at=FUTURE_2)
            with self.assertRaisesRegex(pr.ProposalError, 'PAYLOAD_CONFLICT_TAMPERED'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9007, issue_number=8, body_bytes=modified, now_utc=NOW)

    def test_06_concurrent_duplicate_registration_exactly_one_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'registry.db'
            pr.ProposalRegistry(db)
            body = _make_body('SYNTH-RACE')
            def _worker(i):
                return pr.ProposalRegistry(db).register(
                    repository_id=pr.PROPOSAL_REPO_ID, issue_id=9100 + i, issue_number=10 + i, body_bytes=body, now_utc=NOW,
                )
            wins, dups = 0, 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                for f in [ex.submit(_worker, i) for i in range(6)]:
                    try:
                        if f.result()['status'] == 'UNAPPROVED_PROPOSAL':
                            wins += 1
                    except pr.ProposalError as e:
                        if 'DUPLICATE_PROPOSAL' in str(e):
                            dups += 1
            self.assertEqual(wins, 1)
            self.assertEqual(dups, 5)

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

    # --- ADVERSARIAL TESTS FOR REG-01, REG-02, REG-03 ---
    def test_12_reg01_historical_issue_id_with_modified_payload_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'RESERVED_HISTORICAL_IDENTITY_CONFLICT'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=pr.ORCH07_ISSUE_ID, issue_number=1, body_bytes=_make_body(pr.ORCH07_TASK_ID), now_utc=NOW)

    def test_13_reg01_historical_task_id_reused_on_another_issue_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'RESERVED_HISTORICAL_IDENTITY_CONFLICT'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=99999, issue_number=2, body_bytes=_make_body(pr.ORCH07_TASK_ID), now_utc=NOW)

    def test_14_reg01_historical_issue_number_reused_with_another_identity_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'RESERVED_HISTORICAL_IDENTITY_CONFLICT'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=99998, issue_number=1, body_bytes=_make_body('SYNTH-OTHER'), now_utc=NOW)

    def test_15_reg02_unknown_owner_permit_and_unknown_fields_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'UNKNOWN_PAYLOAD_FIELD'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9020, issue_number=20, body_bytes=_make_body('SYNTH-UNK1', owner_permit='PRM-FAKE00000001'), now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'UNKNOWN_PAYLOAD_FIELD'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9021, issue_number=21, body_bytes=_make_body('SYNTH-UNK2', extra='x'), now_utc=NOW)

    def test_16_reg03_invalid_schema_version_or_repo_id_in_existing_db_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'bad_meta.db'
            pr.ProposalRegistry(db)
            conn = sqlite3.connect(str(db))
            conn.execute("UPDATE registry_meta SET schema_version = '9.9' WHERE id = 1;")
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(pr.ProposalDatabaseError, 'REGISTRY_META_MISMATCH'):
                pr.ProposalRegistry(db)

            db2 = pathlib.Path(tmp) / 'bad_repo.db'
            pr.ProposalRegistry(db2)
            conn2 = sqlite3.connect(str(db2))
            conn2.execute('UPDATE registry_meta SET repository_id = 1476547815 WHERE id = 1;')
            conn2.commit()
            conn2.close()
            with self.assertRaisesRegex(pr.ProposalDatabaseError, 'REGISTRY_META_MISMATCH'):
                pr.ProposalRegistry(db2)

    def test_17_reg03_metadata_mismatch_after_init_rejected_during_register(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'tamper_after_init.db'
            reg = pr.ProposalRegistry(db)
            conn = sqlite3.connect(str(db))
            conn.execute("UPDATE registry_meta SET schema_version = '0.1' WHERE id = 1;")
            conn.commit()
            conn.close()
            with self.assertRaisesRegex(pr.ProposalDatabaseError, 'REGISTRY_META_MISMATCH'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9030, issue_number=30, body_bytes=_make_body('SYNTH-META'), now_utc=NOW)


if __name__ == '__main__':
    unittest.main(verbosity=2)
