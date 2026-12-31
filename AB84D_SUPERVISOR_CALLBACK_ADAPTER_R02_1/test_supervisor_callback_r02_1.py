"""Comprehensive Adversarial & Regression Suite for AB84D SupervisorCallbackAdapter R02.1.

Closes CB-R02-01 (actual 4-archive content verification on disk) and CB-R02-02
(independent authoritative TASK_ID -> Proposal -> Admission -> Session provenance).
Runs completely offline under verified pinned `offline_test_guard/sitecustomize.py`.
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

import admission_gate as ag
import proposal_handoff_adapter as pha
import proposal_registry as pr
import supervisor_callback_adapter as sca
from test_supervisor_callback_r01 import FUTURE, MOCK_SECRET, NOW, SyntheticClock, _make_prop_body

LIVE06_AUTH_DB = Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r04_06\authority.db')
LIVE06_ARCH_DIR = Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A\state\AB7_slot_archive')
READBACK_EVIDENCE_PATH = BASE_DIR / 'SQLITE_R02_1_READBACK_EVIDENCE.json'


def _build_r04_live_fixture(root: Path, *, task_id: str = 'SYNTH-R04-PROV-001', issue_a: int = 20, issue_b: int = 21,
                            with_provenance: bool = True, **overrides) -> dict:
    ws = root / 'r04_ws'
    arch_dir = ws / 'state' / 'AB7_slot_archive'
    arch_dir.mkdir(parents=True, exist_ok=True)

    f_a = arch_dir / f'issue-{issue_a}.json'
    f_la = arch_dir / f'lifecycle-{issue_a}.json'
    f_b = arch_dir / f'issue-{issue_b}.json'
    f_lb = arch_dir / f'lifecycle-{issue_b}.json'

    f_a.write_bytes(json.dumps({'step': 'A', 'issue': issue_a, 'task_id': task_id}).encode('utf-8'))
    f_la.write_bytes(json.dumps({'step': 'A', 'lifecycle': True, 'issue': issue_a}).encode('utf-8'))
    f_b.write_bytes(json.dumps({'step': 'B', 'issue': issue_b, 'task_id': task_id}).encode('utf-8'))
    f_lb.write_bytes(json.dumps({'step': 'B', 'lifecycle': True, 'issue': issue_b}).encode('utf-8'))

    sha_a = hashlib.sha256(f_a.read_bytes()).hexdigest()
    sha_la = hashlib.sha256(f_la.read_bytes()).hexdigest()
    sha_b = hashlib.sha256(f_b.read_bytes()).hexdigest()
    sha_lb = hashlib.sha256(f_lb.read_bytes()).hexdigest()

    session_id = overrides.pop('session_id', str(uuid.uuid4()))
    db_uuid = overrides.pop('db_uuid', str(uuid.uuid4()))
    plan_sha = overrides.pop('plan_sha256', 'a' * 64)
    cand_sha = overrides.pop('candidate_sha256', 'b' * 64)
    permit_id = overrides.pop('permit_id', 'PRM-LIVEPROV000001')

    rec = {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'workspace_path': str(ws),
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'status': 'COMPLETE',
        'active_reservation': None,
        'halt_reason': None,
        'permit': {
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
            'expires_at': FUTURE,
        },
        'steps': [
            {
                'step': 'A', 'phase': 'RELEASED', 'issue': issue_a,
                'task_id': f'AB7-LIVE-{session_id[:8]}-A',
                'archive_sha256': sha_a, 'lifecycle_archive_sha256': sha_la,
                'dispatch_confirmed_at': NOW,
            },
            {
                'step': 'B', 'phase': 'RELEASED', 'issue': issue_b,
                'task_id': f'AB7-LIVE-{session_id[:8]}-B',
                'archive_sha256': sha_b, 'lifecycle_archive_sha256': sha_lb,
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
    auth_db = root / 'authority.db'
    c = sqlite3.connect(str(auth_db))
    try:
        c.execute('CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY CHECK(id=1), record BLOB NOT NULL)')
        c.execute('INSERT OR REPLACE INTO meta (id, record) VALUES (1, ?)', (json.dumps(rec).encode('utf-8'),))
        c.commit()
    finally:
        c.close()

    prov_db = None
    if with_provenance:
        prov_db = root / 'provenance.db'
        clock = SyntheticClock(NOW)
        verifier = ag.SyntheticMockOwnerVerifier(MOCK_SECRET)
        gate = ag.ProposalAdmissionGate(prov_db, authority_verifier=verifier, trusted_clock=clock)
        handoff = pha.ProposalHandoffAdapter(gate, trusted_clock=clock)
        prop_rec = gate.registry.register(
            repository_id=pr.PROPOSAL_REPO_ID,
            issue_id=993101,
            issue_number=301,
            body_bytes=_make_prop_body(task_id),
            now_utc=NOW,
        )
        p_receipt = verifier.issue_synthetic_receipt(
            permit_id=permit_id,
            repository_id=prop_rec['repository_id'],
            issue_id=prop_rec['issue_id'],
            task_id=prop_rec['task_id'],
            payload_sha256=prop_rec['payload_sha256'],
            canonical_digest=prop_rec['canonical_digest'],
            expires_at=FUTURE,
        )
        gate.admit(task_id=task_id, permit_evidence=p_receipt)
        handoff.reserve_handoff(task_id=task_id, session_id=session_id, plan_sha256=plan_sha)

    return {
        'ws': ws, 'arch_dir': arch_dir, 'auth_db': auth_db, 'prov_db': prov_db,
        'rec': rec, 'task_id': task_id, 'files': {'A': f_a, 'LA': f_la, 'B': f_b, 'LB': f_lb},
    }


class TestCallbackR02_1Findings(unittest.TestCase):
    # --- CB-R02-01: Actual 4-archive content verification ---
    def test_cb_r02_01_valid_four_archives_and_live06_actual_archives_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fix = _build_r04_live_fixture(root, task_id='SYNTH-R021-OK-01')
            cb_db = root / 'cb_r021.db'
            cb = sca.SupervisorCallbackAdapter.for_r04_live(cb_db, trusted_clock=SyntheticClock(NOW))
            payload = {'task_id': fix['task_id'], 'session_id': fix['rec']['session_id'], 'ok': True}
            rsha = sca.compute_result_sha256(payload)
            sub = cb.submit_r04_live_callback(
                task_id=fix['task_id'],
                expected_session_id=fix['rec']['session_id'],
                expected_plan_sha256=fix['rec']['plan_sha256'],
                expected_candidate_sha256=fix['rec']['candidate_sha256'],
                authority_db_path=fix['auth_db'],
                provenance_db_path=fix['prov_db'],
                result_payload=payload,
                expected_result_sha256=rsha,
            )
            self.assertEqual(sub['terminal_state'], 'COMPLETE')
            self.assertTrue(sub['live_authorized'])
            self.assertTrue(sub['dispatch_authorized'])
            rb = cb.readback_and_verify(fix['task_id'])
            ack = cb.acknowledge(fix['task_id'])
            self.assertEqual(ack['state'], 'ACKNOWLEDGED')

            # Also independently verify actual copied LIVE06 4 archive files on disk!
            live06_4_verified = False
            if LIVE06_AUTH_DB.is_file() and LIVE06_ARCH_DIR.is_dir():
                l6_ev = sca.read_r04_live_authority_evidence(LIVE06_AUTH_DB)
                self.assertEqual(l6_ev['session_id'], '70c60df8-f5b3-4208-9944-88dbee4b6fb5')
                self.assertEqual(len(l6_ev['archives']), 4)
                live06_4_verified = True

            READBACK_EVIDENCE_PATH.write_text(json.dumps({
                'guard_proof': GUARD_PROOF,
                'live06_four_archives_on_disk_verified': live06_4_verified,
                'readback': {k: v for k, v in rb.items() if k != 'result_payload'},
                'ack': ack,
                'journal': cb.journal_events(fix['task_id']),
            }, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    def test_cb_r02_01_archive_modified_after_metadata_capture_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fix = _build_r04_live_fixture(root, task_id='SYNTH-R021-MOD-01')
            cb = sca.SupervisorCallbackAdapter.for_r04_live(root / 'cb.db', trusted_clock=SyntheticClock(NOW))
            payload = {'task_id': fix['task_id'], 'ok': True}
            rsha = sca.compute_result_sha256(payload)
            cb.submit_r04_live_callback(
                task_id=fix['task_id'], expected_session_id=fix['rec']['session_id'],
                expected_plan_sha256=fix['rec']['plan_sha256'], expected_candidate_sha256=fix['rec']['candidate_sha256'],
                authority_db_path=fix['auth_db'], provenance_db_path=fix['prov_db'],
                result_payload=payload, expected_result_sha256=rsha,
            )
            # Tamper Step B archive file on disk AFTER submission -> readback & ACK MUST fail!
            fix['files']['B'].write_bytes(b'{"tampered": true}')
            with self.assertRaisesRegex(sca.CallbackError, 'R04_ARCHIVE_CONTENT_HASH_MISMATCH:archive_b_sha256'):
                cb.readback_and_verify(fix['task_id'])
            with self.assertRaisesRegex(sca.CallbackError, 'R04_ARCHIVE_CONTENT_HASH_MISMATCH:archive_b_sha256'):
                cb.acknowledge(fix['task_id'])

    def test_cb_r02_01_missing_archive_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fix = _build_r04_live_fixture(Path(tmp), task_id='SYNTH-R021-MISS-01')
            fix['files']['LA'].unlink()
            with self.assertRaisesRegex(sca.CallbackError, 'R04_ARCHIVE_FILE_MISSING:lifecycle_a_sha256'):
                sca.read_r04_live_authority_evidence(fix['auth_db'])

    def test_cb_r02_01_substituted_archive_and_hash_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fix = _build_r04_live_fixture(Path(tmp), task_id='SYNTH-R021-SUB-01')
            # Substitute Step A archive bytes into Step B archive file
            fix['files']['B'].write_bytes(fix['files']['A'].read_bytes())
            with self.assertRaisesRegex(sca.CallbackError, 'R04_ARCHIVE_CONTENT_HASH_MISMATCH:archive_b_sha256'):
                sca.read_r04_live_authority_evidence(fix['auth_db'])

            # Even if metadata also had duplicate hashes pointing to identical content -> substitution detected!
            c = sqlite3.connect(str(fix['auth_db']))
            try:
                rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1').fetchone()[0].decode('utf-8'))
                rec['steps'][1]['archive_sha256'] = rec['steps'][0]['archive_sha256']
                c.execute('UPDATE meta SET record=? WHERE id=1', (json.dumps(rec).encode('utf-8'),))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'R04_ARCHIVE_SUBSTITUTION_DETECTED:archive_b_sha256'):
                sca.read_r04_live_authority_evidence(fix['auth_db'])

    def test_cb_r02_01_path_traversal_and_issue_collision_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fix = _build_r04_live_fixture(Path(tmp), task_id='SYNTH-R021-TRAV-01')
            c = sqlite3.connect(str(fix['auth_db']))
            try:
                rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1').fetchone()[0].decode('utf-8'))
                rec['steps'][0]['issue'] = '../evil'
                c.execute('UPDATE meta SET record=? WHERE id=1', (json.dumps(rec).encode('utf-8'),))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'R04_STEP_ISSUE_NUMBER_INVALID:A'):
                sca.read_r04_live_authority_evidence(fix['auth_db'])

            # Colliding issue numbers A == B
            c = sqlite3.connect(str(fix['auth_db']))
            try:
                rec['steps'][0]['issue'] = 21
                c.execute('UPDATE meta SET record=? WHERE id=1', (json.dumps(rec).encode('utf-8'),))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'R04_STEP_ISSUE_NUMBERS_COLLIDE'):
                sca.read_r04_live_authority_evidence(fix['auth_db'])

    # --- CB-R02-02: Independent TASK_ID -> R04 session provenance ---
    def test_cb_r02_02_caller_injected_task_id_and_wrong_session_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fix = _build_r04_live_fixture(root, task_id='SYNTH-PROV-REAL-01')
            cb = sca.SupervisorCallbackAdapter.for_r04_live(root / 'cb.db', trusted_clock=SyntheticClock(NOW))

            # Caller injects an arbitrary unauthenticated TASK_ID -> MUST fail closed
            bad_payload = {'task_id': 'CALLER-INJECTED-TASK'}
            with self.assertRaisesRegex(sca.CallbackError, 'TASK_SESSION_PROVENANCE_UNAVAILABLE'):
                cb.submit_r04_live_callback(
                    task_id='CALLER-INJECTED-TASK',
                    expected_session_id=fix['rec']['session_id'],
                    expected_plan_sha256=fix['rec']['plan_sha256'],
                    expected_candidate_sha256=fix['rec']['candidate_sha256'],
                    authority_db_path=fix['auth_db'],
                    provenance_db_path=fix['prov_db'],
                    result_payload=bad_payload,
                    expected_result_sha256=sca.compute_result_sha256(bad_payload),
                )

            # Wrong session mapping in provenance DB
            with self.assertRaisesRegex(sca.CallbackError, 'TASK_SESSION_PROVENANCE_SESSION_MISMATCH'):
                sca.verify_task_session_provenance(
                    provenance_db_path=fix['prov_db'],
                    task_id='SYNTH-PROV-REAL-01',
                    session_id=str(uuid.uuid4()),
                    plan_sha256=fix['rec']['plan_sha256'],
                )

    def test_cb_r02_02_missing_provenance_source_and_historical_live06_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fix = _build_r04_live_fixture(root, task_id='SYNTH-NOPROV-01', with_provenance=False)
            cb = sca.SupervisorCallbackAdapter.for_r04_live(root / 'cb.db', trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'SYNTH-NOPROV-01'}
            with self.assertRaisesRegex(sca.CallbackError, 'TASK_SESSION_PROVENANCE_UNAVAILABLE'):
                cb.submit_r04_live_callback(
                    task_id='SYNTH-NOPROV-01',
                    expected_session_id=fix['rec']['session_id'],
                    expected_plan_sha256=fix['rec']['plan_sha256'],
                    expected_candidate_sha256=fix['rec']['candidate_sha256'],
                    authority_db_path=fix['auth_db'],
                    provenance_db_path=None,
                    result_payload=p,
                    expected_result_sha256=sca.compute_result_sha256(p),
                )

            # Historical LIVE06 has no Proposal->Admission->Session provenance -> MUST remain BLOCKED
            if LIVE06_AUTH_DB.is_file():
                l6 = sca.read_r04_live_authority_evidence(LIVE06_AUTH_DB)
                lp = {'task_id': 'LIVE06-UNPROVEN'}
                with self.assertRaisesRegex(sca.CallbackError, 'TASK_SESSION_PROVENANCE_UNAVAILABLE'):
                    cb.submit_r04_live_callback(
                        task_id='LIVE06-UNPROVEN',
                        expected_session_id=l6['session_id'],
                        expected_plan_sha256=l6['plan_sha256'],
                        expected_candidate_sha256=l6['candidate_sha256'],
                        authority_db_path=LIVE06_AUTH_DB,
                        provenance_db_path=None,
                        result_payload=lp,
                        expected_result_sha256=sca.compute_result_sha256(lp),
                    )

    def test_cb_r02_02_duplicate_and_conflicting_mappings_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fix = _build_r04_live_fixture(root, task_id='SYNTH-PROV-DUP-01')
            cb = sca.SupervisorCallbackAdapter.for_r04_live(root / 'cb.db', trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'SYNTH-PROV-DUP-01'}
            cb.submit_r04_live_callback(
                task_id='SYNTH-PROV-DUP-01', expected_session_id=fix['rec']['session_id'],
                expected_plan_sha256=fix['rec']['plan_sha256'], expected_candidate_sha256=fix['rec']['candidate_sha256'],
                authority_db_path=fix['auth_db'], provenance_db_path=fix['prov_db'],
                result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
            )
            # Duplicate callback mapping rejected
            with self.assertRaisesRegex(sca.CallbackError, 'DUPLICATE_CALLBACK_REJECTED'):
                cb.submit_r04_live_callback(
                    task_id='SYNTH-PROV-DUP-01', expected_session_id=fix['rec']['session_id'],
                    expected_plan_sha256=fix['rec']['plan_sha256'], expected_candidate_sha256=fix['rec']['candidate_sha256'],
                    authority_db_path=fix['auth_db'], provenance_db_path=fix['prov_db'],
                    result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
                )

            # Conflicting provenance table (task A -> session 1, task B -> session 2, querying task A + session 2)
            conflict_db = root / 'conflict_prov.db'
            c = sqlite3.connect(str(conflict_db))
            try:
                c.execute('CREATE TABLE proposals (task_id TEXT, repository_id INT, issue_id INT, payload_sha256 TEXT, canonical_digest TEXT, status TEXT)')
                c.execute('CREATE TABLE admissions (task_id TEXT, permit_id TEXT, status TEXT)')
                c.execute('CREATE TABLE handoff_sessions (task_id TEXT, session_id TEXT, plan_sha256 TEXT, permit_id TEXT)')
                c.execute("INSERT INTO proposals VALUES ('TASK-A', 1507366094, 10, '1', '2', 'UNAPPROVED_PROPOSAL')")
                c.execute("INSERT INTO admissions VALUES ('TASK-A', 'PRM-1', 'ADMITTED')")
                c.execute("INSERT INTO handoff_sessions VALUES ('TASK-A', 'SESS-1', 'a', 'PRM-1')")
                c.execute("INSERT INTO handoff_sessions VALUES ('TASK-B', 'SESS-2', 'a', 'PRM-2')")
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackError, 'TASK_SESSION_PROVENANCE_CONFLICT'):
                sca.verify_task_session_provenance(
                    provenance_db_path=conflict_db,
                    task_id='TASK-A',
                    session_id='SESS-2',
                    plan_sha256='a',
                )

    def test_cb_r02_02_process_restart_and_replay_preserves_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fix = _build_r04_live_fixture(root, task_id='SYNTH-PROV-RST-01')
            cb_db = root / 'cb_rst.db'
            cb = sca.SupervisorCallbackAdapter.for_r04_live(cb_db, trusted_clock=SyntheticClock(NOW))
            p = {'task_id': 'SYNTH-PROV-RST-01'}
            cb.submit_r04_live_callback(
                task_id='SYNTH-PROV-RST-01', expected_session_id=fix['rec']['session_id'],
                expected_plan_sha256=fix['rec']['plan_sha256'], expected_candidate_sha256=fix['rec']['candidate_sha256'],
                authority_db_path=fix['auth_db'], provenance_db_path=fix['prov_db'],
                result_payload=p, expected_result_sha256=sca.compute_result_sha256(p),
            )
            ack1 = cb.acknowledge('SYNTH-PROV-RST-01')

            code = (
                "import sys, json\n"
                f"sys.path.insert(0, {str(BASE_DIR / 'offline_test_guard')!r})\n"
                f"sys.path.insert(0, {str(BASE_DIR)!r})\n"
                "from offline_guard_verifier import verify_and_activate_offline_guard\n"
                f"verify_and_activate_offline_guard({str(BASE_DIR)!r})\n"
                "import supervisor_callback_adapter as sca\n"
                "class C:\n"
                f"    def now_utc(self): return {NOW!r}\n"
                "cb = sca.SupervisorCallbackAdapter.for_r04_live(sys.argv[1], trusted_clock=C())\n"
                "rb = cb.readback_and_verify(sys.argv[2])\n"
                "ak = cb.acknowledge(sys.argv[2])\n"
                "print(json.dumps({'verified': rb['verified'], 'ack_id': ak['ack_id'], 'replay': ak['idempotent_replay']}))\n"
            )
            res = subprocess.run(
                [sys.executable, '-B', '-c', code, str(cb_db), 'SYNTH-PROV-RST-01'],
                capture_output=True, text=True, timeout=15, check=True,
            )
            out = json.loads(res.stdout.strip())
            self.assertTrue(out['verified'])
            self.assertEqual(out['ack_id'], ack1['ack_id'])
            self.assertTrue(out['replay'])

    def test_v2_0_silent_migration_forbidden_and_offline_guard_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            v20 = Path(tmp) / 'v20.db'
            c = sqlite3.connect(str(v20))
            try:
                c.execute('CREATE TABLE callback_meta (id INTEGER PRIMARY KEY CHECK (id = 1), schema_version TEXT NOT NULL, domain TEXT NOT NULL)')
                c.execute("INSERT INTO callback_meta VALUES (1, '2.0', 'AB84D/SUPERVISOR_RESULT_CALLBACK/v2')")
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(sca.CallbackDatabaseError, 'CALLBACK_SILENT_MIGRATION_FORBIDDEN'):
                sca.SupervisorCallbackAdapter.for_r04_live(v20, trusted_clock=SyntheticClock(NOW))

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
