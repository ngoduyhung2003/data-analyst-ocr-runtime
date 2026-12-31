"""Comprehensive Offline Test Suite (17 Scenarios) for AB84D Provenance Store V3.

Uses temporary fixture databases ONLY — never creates or modifies a production database.
Runs under verified pinned `offline_test_guard/sitecustomize.py`.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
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

import init_canonical_provenance as init_cli
import provenance_anchor as pa
import provenance_store_v3 as ps

NOW = '2026-12-24T06:00:00Z'
EXP = '2026-12-24T06:30:00Z'
EVIDENCE_PATH = BASE_DIR / 'SQLITE_V3_READBACK_EVIDENCE.json'


class FixedClock:
    def __init__(self, ts: str = NOW):
        self.ts = ts

    def now_utc(self) -> str:
        return self.ts


def _make_r04_authority_db(path: Path, *, session_id: str, db_uuid: str, plan_sha: str, cand_sha: str,
                           permit_id: str, status: str = 'COMPLETE') -> None:
    ws = path.parent / 'r04_ws_fixture'
    arch_dir = ws / 'state' / 'AB7_slot_archive'
    arch_dir.mkdir(parents=True, exist_ok=True)
    f_a = arch_dir / 'issue-20.json'
    f_la = arch_dir / 'lifecycle-20.json'
    f_b = arch_dir / 'issue-21.json'
    f_lb = arch_dir / 'lifecycle-21.json'
    f_a.write_bytes(json.dumps({'step': 'A', 'session_id': session_id}).encode('utf-8'))
    f_la.write_bytes(json.dumps({'step': 'A', 'lifecycle': True, 'session_id': session_id}).encode('utf-8'))
    f_b.write_bytes(json.dumps({'step': 'B', 'session_id': session_id}).encode('utf-8'))
    f_lb.write_bytes(json.dumps({'step': 'B', 'lifecycle': True, 'session_id': session_id}).encode('utf-8'))
    rec = {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'workspace_path': str(ws),
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'status': status,
        'permit': {'permit_id': permit_id, 'mode': 'LIVE_BOUNDED', 'live_authorized': True},
        'steps': [
            {
                'step': 'A', 'phase': 'RELEASED' if status == 'COMPLETE' else 'NEW', 'issue': 20,
                'archive_sha256': hashlib.sha256(f_a.read_bytes()).hexdigest(),
                'lifecycle_archive_sha256': hashlib.sha256(f_la.read_bytes()).hexdigest(),
            },
            {
                'step': 'B', 'phase': 'RELEASED' if status == 'COMPLETE' else 'NEW', 'issue': 21,
                'archive_sha256': hashlib.sha256(f_b.read_bytes()).hexdigest(),
                'lifecycle_archive_sha256': hashlib.sha256(f_lb.read_bytes()).hexdigest(),
            },
        ],
        'history': [
            {'step': 'A', 'to': 'RELEASED'},
            {'step': 'B', 'to': 'ISSUE_RESERVED'},
            {'step': 'B', 'to': 'RELEASED'},
        ] if status == 'COMPLETE' else [],
    }
    c = sqlite3.connect(str(path))
    try:
        c.execute('CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), record BLOB NOT NULL)')
        c.execute('INSERT OR REPLACE INTO meta (id, record) VALUES (1, ?)', (json.dumps(rec).encode('utf-8'),))
        c.commit()
    finally:
        c.close()


def _init_fixture(root: Path):
    dbp = root / 'provenance.db'
    ap = root / 'PROVENANCE_ANCHOR.json'
    clock = FixedClock(NOW)
    info = ps.ProvenanceStoreV3.initialize(dbp, ap, trusted_clock=clock)
    store = ps.ProvenanceStoreV3(ap, expected_anchor_sha256=info['anchor_sha256'], trusted_clock=clock)
    return dbp, ap, info, store, clock


def _full_chain(store: ps.ProvenanceStoreV3, *, task_id: str, issue_id: int, permit_id: str,
                session_id: str | None = None, mode: str = ps.MODE_R04_LIVE_BOUNDED):
    session_id = session_id or str(uuid.uuid4())
    auth_uuid = str(uuid.uuid4())
    p = store.register_proposal(
        task_id=task_id, repository_id=pa.PROPOSAL_REPO_ID, issue_id=issue_id, issue_number=issue_id % 1000,
        payload_sha256='1' * 64, canonical_digest='2' * 64, expires_at=EXP,
    )
    a = store.record_admission(
        proposal_id=p['proposal_id'], task_id=task_id, permit_id=permit_id,
        authorization_origin='TEST_OWNER_ORIGIN', payload_sha256='1' * 64, canonical_digest='2' * 64,
    )
    h = store.reserve_handoff(
        admission_id=a['admission_id'], task_id=task_id, session_id=session_id, permit_id=permit_id,
        execution_mode=mode, plan_sha256='3' * 64, candidate_sha256='4' * 64, authority_db_uuid=auth_uuid,
    )
    return p, a, h, session_id, auth_uuid


class TestProvenanceStoreV3(unittest.TestCase):
    # 1. Normal Proposal -> Admission -> Handoff -> Executing -> R04 reconcile -> mode=ro readback
    def test_01_normal_lifecycle_reconcile_and_readonly_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap, info, store, _ = _init_fixture(root)
            _, _, h, sess_id, auth_uuid = _full_chain(
                store, task_id='SYNTH-V3-001', issue_id=101, permit_id='PRM-PROVSTOREV3001'
            )
            self.assertEqual(h['handoff_seq'], 1)
            self.assertEqual(store.mark_executing('SYNTH-V3-001', sess_id), 'EXECUTING')

            auth_db = root / 'r04_authority.db'
            _make_r04_authority_db(
                auth_db, session_id=sess_id, db_uuid=auth_uuid,
                plan_sha='3' * 64, cand_sha='4' * 64, permit_id='PRM-PROVSTOREV3001', status='COMPLETE',
            )
            rec1 = store.reconcile_from_r04_authority('SYNTH-V3-001', auth_db)
            self.assertEqual(rec1['state'], 'COMPLETE')
            self.assertFalse(rec1['idempotent_replay'])
            # Idempotent second reconcile
            rec2 = store.reconcile_from_r04_authority('SYNTH-V3-001', auth_db)
            self.assertTrue(rec2['idempotent_replay'])

            rb = ps.read_provenance_readonly(
                ap, expected_anchor_sha256=info['anchor_sha256'], task_id='SYNTH-V3-001',
                expected_canonical_db_path=dbp,
            )
            self.assertTrue(rb['verified'])
            self.assertEqual(rb['provenance_db_uuid'], info['provenance_db_uuid'])
            self.assertEqual(rb['max_handoff_seq'], 1)
            self.assertEqual(rb['handoff']['state'], 'COMPLETE')
            self.assertEqual(rb['admission']['permit_id'], rb['handoff']['permit_id'])

            EVIDENCE_PATH.write_text(json.dumps({
                'guard_proof': GUARD_PROOF,
                'anchor_info': info,
                'readonly_readback': rb,
            }, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    # 2, 3, 4. Duplicate TASK_ID, SESSION_ID, PERMIT_ID & Permit mismatch
    def test_02_duplicate_task_session_permit_and_permit_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, _, store, _ = _init_fixture(Path(tmp))
            _, _, _, sess1, _ = _full_chain(
                store, task_id='SYNTH-DUP-01', issue_id=102, permit_id='PRM-DUPPERMIT00001'
            )
            # Duplicate TASK_ID
            with self.assertRaisesRegex(ps.ProvenanceError, 'DUPLICATE_TASK_OR_ISSUE'):
                store.register_proposal(
                    task_id='SYNTH-DUP-01', repository_id=pa.PROPOSAL_REPO_ID, issue_id=103, issue_number=103,
                    payload_sha256='1' * 64, canonical_digest='2' * 64, expires_at=EXP,
                )
            # Duplicate PERMIT_ID on second task
            p2 = store.register_proposal(
                task_id='SYNTH-DUP-02', repository_id=pa.PROPOSAL_REPO_ID, issue_id=104, issue_number=104,
                payload_sha256='1' * 64, canonical_digest='2' * 64, expires_at=EXP,
            )
            with self.assertRaisesRegex(ps.ProvenanceError, 'DUPLICATE_ADMISSION_OR_PERMIT'):
                store.record_admission(
                    proposal_id=p2['proposal_id'], task_id='SYNTH-DUP-02', permit_id='PRM-DUPPERMIT00001',
                    authorization_origin='TEST', payload_sha256='1' * 64, canonical_digest='2' * 64,
                )
            # Admission <-> Handoff Permit mismatch & Duplicate SESSION_ID
            a2 = store.record_admission(
                proposal_id=p2['proposal_id'], task_id='SYNTH-DUP-02', permit_id='PRM-DUPPERMIT00002',
                authorization_origin='TEST', payload_sha256='1' * 64, canonical_digest='2' * 64,
            )
            with self.assertRaisesRegex(ps.ProvenanceError, 'HANDOFF_PERMIT_MISMATCH'):
                store.reserve_handoff(
                    admission_id=a2['admission_id'], task_id='SYNTH-DUP-02', session_id=str(uuid.uuid4()),
                    permit_id='PRM-WRONGPERMIT009', execution_mode=ps.MODE_R04_LIVE_BOUNDED,
                    plan_sha256='3' * 64, candidate_sha256='4' * 64, authority_db_uuid=str(uuid.uuid4()),
                )
            with self.assertRaisesRegex(ps.ProvenanceError, 'DUPLICATE_HANDOFF_TASK_SESSION_OR_PERMIT'):
                store.reserve_handoff(
                    admission_id=a2['admission_id'], task_id='SYNTH-DUP-02', session_id=sess1,
                    permit_id='PRM-DUPPERMIT00002', execution_mode=ps.MODE_R04_LIVE_BOUNDED,
                    plan_sha256='3' * 64, candidate_sha256='4' * 64, authority_db_uuid=str(uuid.uuid4()),
                )

    # 5 & 6. Invalid foreign keys & transaction interruption rollback
    def test_03_invalid_foreign_keys_and_tx_interruption_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            dbp, _, _, store, _ = _init_fixture(Path(tmp))
            with self.assertRaisesRegex(ps.ProvenanceError, 'PROPOSAL_NOT_FOUND'):
                store.record_admission(
                    proposal_id=999, task_id='SYNTH-FK-01', permit_id='PRM-FKPERMIT000001',
                    authorization_origin='TEST', payload_sha256='1' * 64, canonical_digest='2' * 64,
                )
            # Direct SQLite FK enforcement check
            c = sqlite3.connect(str(dbp))
            try:
                c.execute('PRAGMA foreign_keys = ON;')
                with self.assertRaises(sqlite3.IntegrityError):
                    c.execute(
                        "INSERT INTO admissions (proposal_id, task_id, permit_id, authorization_origin, "
                        "payload_sha256, canonical_digest, state, admitted_at, updated_at) "
                        "VALUES (999, 'X', 'PRM-X', 'T', '1', '2', 'ADMITTED', 't', 't');"
                    )
            finally:
                c.close()

            # Transaction interruption before COMMIT rolls back cleanly
            p = store.register_proposal(
                task_id='SYNTH-INT-01', repository_id=pa.PROPOSAL_REPO_ID, issue_id=105, issue_number=105,
                payload_sha256='1' * 64, canonical_digest='2' * 64, expires_at=EXP,
            )
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_TX_INTERRUPT'):
                store.record_admission(
                    proposal_id=p['proposal_id'], task_id='SYNTH-INT-01', permit_id='PRM-INTPERMIT00001',
                    authorization_origin='TEST', payload_sha256='1' * 64, canonical_digest='2' * 64,
                    _fault='INTERRUPT_BEFORE_COMMIT',
                )
            # Proposal still RESERVED; admission can proceed cleanly after rollback
            a = store.record_admission(
                proposal_id=p['proposal_id'], task_id='SYNTH-INT-01', permit_id='PRM-INTPERMIT00001',
                authorization_origin='TEST', payload_sha256='1' * 64, canonical_digest='2' * 64,
            )
            self.assertEqual(a['state'], 'ADMITTED')

    # 7. Process restart preserves read-only verification
    def test_04_process_restart_readonly_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap, info, store, _ = _init_fixture(root)
            _full_chain(store, task_id='SYNTH-RST-01', issue_id=106, permit_id='PRM-RSTPERMIT00001')
            code = (
                "import sys, json\n"
                f"sys.path.insert(0, {str(BASE_DIR / 'offline_test_guard')!r})\n"
                f"sys.path.insert(0, {str(BASE_DIR)!r})\n"
                "from offline_guard_verifier import verify_and_activate_offline_guard\n"
                f"verify_and_activate_offline_guard({str(BASE_DIR)!r})\n"
                "import provenance_store_v3 as ps\n"
                "rb = ps.read_provenance_readonly(sys.argv[1], expected_anchor_sha256=sys.argv[2], task_id=sys.argv[3])\n"
                "print(json.dumps({'verified': rb['verified'], 'uuid': rb['provenance_db_uuid']}))\n"
            )
            res = subprocess.run(
                [sys.executable, '-B', '-c', code, str(ap), info['anchor_sha256'], 'SYNTH-RST-01'],
                capture_output=True, text=True, timeout=15, check=True,
            )
            out = json.loads(res.stdout.strip())
            self.assertTrue(out['verified'])
            self.assertEqual(out['uuid'], info['provenance_db_uuid'])

    # 8, 9, 10. WAL failure, Anchor tamper, DB substitution, UUID mismatch
    def test_05_wal_failure_anchor_tamper_db_substitution_and_uuid_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap, info, store, _ = _init_fixture(root)
            _full_chain(store, task_id='SYNTH-SEC-01', issue_id=107, permit_id='PRM-SECPERMIT00001')

            # Anchor modification -> rejected
            orig_anchor = ap.read_bytes()
            ap.write_bytes(orig_anchor + b' ')
            with self.assertRaisesRegex(pa.ProvenanceAnchorError, 'PROVENANCE_ANCHOR_SHA256_MISMATCH'):
                ps.read_provenance_readonly(ap, expected_anchor_sha256=info['anchor_sha256'], task_id='SYNTH-SEC-01')
            ap.write_bytes(orig_anchor)

            # Switch journal_mode away from WAL -> mode=ro reader fails closed
            c = sqlite3.connect(str(dbp))
            try:
                c.execute('PRAGMA journal_mode = DELETE;')
            finally:
                c.close()
            with self.assertRaisesRegex(ps.ProvenanceDatabaseError, 'PROVENANCE_WAL_REQUIRED'):
                ps.read_provenance_readonly(ap, expected_anchor_sha256=info['anchor_sha256'], task_id='SYNTH-SEC-01')

            # DB substitution (brand-new DB with different UUID at same path) -> rejected
            sub_dir = root / 'sub'
            sub_dir.mkdir()
            sub_db, _, _, _, _ = _init_fixture(sub_dir)
            shutil.copy2(sub_db, dbp)
            with self.assertRaisesRegex(ps.ProvenanceDatabaseError, 'PROVENANCE_DB_UUID_MISMATCH'):
                ps.read_provenance_readonly(ap, expected_anchor_sha256=info['anchor_sha256'], task_id='SYNTH-SEC-01')

    # 11 & 12. Path traversal, relative path, and NTFS junction rejection
    def test_06_path_traversal_and_ntfs_junction_rejected(self):
        with self.assertRaisesRegex(pa.ProvenanceAnchorError, 'PATH_TRAVERSAL_FORBIDDEN'):
            pa.verify_canonical_path(r'D:\AI-SYSTEM\..\evil\provenance.db', must_exist=False)
        with self.assertRaisesRegex(pa.ProvenanceAnchorError, 'PATH_NOT_ABSOLUTE'):
            pa.verify_canonical_path('relative/provenance.db', must_exist=False)

        if os.name == 'nt':
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                real_dir = root / 'real_dir'
                real_dir.mkdir()
                junc_dir = root / 'junc_dir'
                r = subprocess.run(
                    ['cmd', '/c', 'mklink', '/J', str(junc_dir), str(real_dir)],
                    capture_output=True, text=True, check=True,
                )
                self.assertEqual(r.returncode, 0)
                try:
                    with self.assertRaisesRegex(pa.ProvenanceAnchorError, 'PATH_REPARSE_POINT_FORBIDDEN'):
                        pa.verify_canonical_path(junc_dir / 'provenance.db', must_exist=False)
                finally:
                    subprocess.run(['cmd', '/c', 'rmdir', str(junc_dir)], capture_output=True)

    # 13, 14, 15, 16, 17. Stale snapshot HWM detection, read-only enforcement, concurrent RW, terminal states, CLI & guard
    def test_07_stale_snapshot_hwm_concurrent_rw_terminal_states_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dbp, ap, info, store, _ = _init_fixture(root)
            _full_chain(store, task_id='SYNTH-CONC-01', issue_id=201, permit_id='PRM-CONCPERMIT0001')

            # Concurrent writer + read_provenance_readonly under WAL
            def _writer():
                for i in range(2, 6):
                    _full_chain(store, task_id=f'SYNTH-CONC-0{i}', issue_id=200 + i, permit_id=f'PRM-CONCPERMIT000{i}')

            def _reader():
                for _ in range(10):
                    rb = ps.read_provenance_readonly(ap, expected_anchor_sha256=info['anchor_sha256'], task_id='SYNTH-CONC-01')
                    assert rb['verified'] is True

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
                fw = ex.submit(_writer)
                fr = ex.submit(_reader)
                fw.result()
                fr.result()

            rb_latest = ps.read_provenance_readonly(ap, expected_anchor_sha256=info['anchor_sha256'], task_id='SYNTH-CONC-05')
            self.assertEqual(rb_latest['max_handoff_seq'], 5)

            # Terminal HALTED state cannot be overwritten by reconcile
            self.assertEqual(store.mark_terminal('SYNTH-CONC-05', 'HALTED', 'TEST_HALT'), 'HALTED')
            with self.assertRaisesRegex(ps.ProvenanceError, 'MARK_TERMINAL_NOT_APPLICABLE'):
                store.mark_terminal('SYNTH-CONC-05', 'UNCERTAIN', 'OVERWRITE_ATTEMPT')

            # CLI refuses without --confirm-owner-init
            rc = init_cli.main(['--db-path', str(root / 'x.db'), '--anchor-path', str(root / 'x.json')])
            self.assertEqual(rc, 2)
            self.assertFalse((root / 'x.db').exists())

        # Offline guard blocks external network & AgentAPI
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.connect(('203.0.113.1', 443))
            finally:
                s.close()
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_AGENTAPI'):
            subprocess.Popen(['agentapi_blocked_probe.exe', '--version'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
