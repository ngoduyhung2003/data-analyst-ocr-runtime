"""Offline regression tests for Durable Proposal Registry R01."""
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
sys.path.insert(0, str(REG_DIR))
import proposal_registry as pr

NOW = '2026-12-22T15:00:00Z'
FUTURE = '2026-12-22T15:30:00Z'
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


class TestProposalRegistryR01(unittest.TestCase):
    def test_01_valid_synthetic_proposal_staged_unapproved(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            body = _make_body('SYNTH-001')
            res = reg.register(
                repository_id=pr.PROPOSAL_REPO_ID,
                issue_id=9001,
                issue_number=2,
                body_bytes=body,
                now_utc=NOW,
            )
            self.assertEqual(res['status'], 'UNAPPROVED_PROPOSAL')
            self.assertFalse(res['executable'])

    def test_02_historical_orch07_evidence_only_never_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            res = reg.register(
                repository_id=pr.PROPOSAL_REPO_ID,
                issue_id=pr.ORCH07_ISSUE_ID,
                issue_number=1,
                body_bytes=ORCH07_BODY,
                expected_payload_sha256=pr.ORCH07_PAYLOAD_SHA256,
                now_utc=NOW,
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

    def test_05_same_task_id_changed_payload_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9006, issue_number=7, body_bytes=_make_body('SYNTH-TAMPER'), now_utc=NOW)
            modified = _make_body('SYNTH-TAMPER', extra='tampered')
            with self.assertRaisesRegex(pr.ProposalError, 'PAYLOAD_CONFLICT_TAMPERED'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9007, issue_number=8, body_bytes=modified, now_utc=NOW)

    def test_06_concurrent_duplicate_registration_exactly_one_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'registry.db'
            reg = pr.ProposalRegistry(db)
            body = _make_body('SYNTH-RACE')

            def _worker(i):
                r = pr.ProposalRegistry(db)
                return r.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9100 + i, issue_number=10 + i, body_bytes=body, now_utc=NOW)

            wins = 0
            dups = 0
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                futs = [ex.submit(_worker, i) for i in range(6)]
                for f in futs:
                    try:
                        res = f.result()
                        if res['status'] == 'UNAPPROVED_PROPOSAL':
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

    def test_09_invalid_schema_duplicate_key_or_digest_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'DUPLICATE_JSON_KEY'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9012, issue_number=13, body_bytes=b'{"task_id":"A","task_id":"B"}', now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'PAYLOAD_DIGEST_MISMATCH'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9013, issue_number=14, body_bytes=_make_body('SYNTH-DIG'), expected_payload_sha256='0' * 64, now_utc=NOW)

    def test_10_live_or_dispatch_authorization_injection_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = pr.ProposalRegistry(pathlib.Path(tmp) / 'registry.db')
            with self.assertRaisesRegex(pr.ProposalError, 'UNAUTHORIZED_EXECUTION_FLAG'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9014, issue_number=15, body_bytes=_make_body('SYNTH-LIVE', live_authorized=True), now_utc=NOW)
            with self.assertRaisesRegex(pr.ProposalError, 'UNAUTHORIZED_EXECUTION_FLAG'):
                reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9015, issue_number=16, body_bytes=_make_body('SYNTH-DISP', dispatch_authorized=True), now_utc=NOW)

    def test_11_transaction_rollback_and_database_error_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = pathlib.Path(tmp) / 'registry.db'
            reg = pr.ProposalRegistry(db)
            bad_conn = mock.MagicMock()
            bad_conn.execute.side_effect = [None, sqlite3.OperationalError('disk I/O error'), None]
            with mock.patch.object(reg, '_connect', return_value=bad_conn):
                with self.assertRaisesRegex(pr.ProposalDatabaseError, 'DB_TX_FAILED:OperationalError'):
                    reg.register(repository_id=pr.PROPOSAL_REPO_ID, issue_id=9016, issue_number=17, body_bytes=_make_body('SYNTH-DBERR'), now_utc=NOW)
            self.assertIsNone(reg.get_by_task_id('SYNTH-DBERR'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
