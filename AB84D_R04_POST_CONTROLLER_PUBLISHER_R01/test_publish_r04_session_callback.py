"""Comprehensive offline test suite for AB84D Post-Controller Callback Publisher R01.

Covers all 13 required scenarios:
- Valid end-to-end synthetic callback & strict read-only preservation of R04 authority.db and provenance.db.
- Missing provenance.
- Permit mismatch (3-way).
- Archive tampering.
- Wrong Anchor SHA-256.
- Duplicate publication.
- Callback tampering & SHA-256 sidecar mismatch / CRLF rejection.
- Crash before publication + process restart + idempotent ACK + zero Worker re-execution.
- Crash after first file (clean rollback) & simulated abrupt power loss (fail-closed partial blocker).
- OneDrive offline-mode block & pinned offline_test_guard enforcement.
"""
from __future__ import annotations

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

HERE = Path(__file__).resolve().parent
for _p in (str(HERE / 'offline_test_guard'), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(HERE)

from proposal_registry import PROPOSAL_REPO_ID
from provenance_store_v3 import MODE_R04_LIVE_BOUNDED, ProvenanceStoreV3
from publish_r04_session_callback import (
    PublisherError,
    publish_r04_session_callback,
    verify_published_callback_pair,
)

EVIDENCE_OUT = HERE / 'SQLITE_PUBLISHER_R01_READBACK_EVIDENCE.json'


class _FixedClock:
    def __init__(self, ts: str = '2026-12-24T15:10:00Z'):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _make_r04_fixture(
    root: Path,
    *,
    session_id: str,
    db_uuid: str,
    plan_sha: str,
    cand_sha: str,
    permit_id: str,
    issue_a: int = 20,
    issue_b: int = 21,
) -> dict:
    ws = root / f'r04_ws_{session_id[:8]}'
    arch_dir = ws / 'state' / 'AB7_slot_archive'
    arch_dir.mkdir(parents=True, exist_ok=True)
    f_a = arch_dir / f'issue-{issue_a}.json'
    f_la = arch_dir / f'lifecycle-{issue_a}.json'
    f_b = arch_dir / f'issue-{issue_b}.json'
    f_lb = arch_dir / f'lifecycle-{issue_b}.json'

    b_a = json.dumps({'step': 'A', 'issue': issue_a, 'session': session_id, 'kind': 'issue'}).encode('utf-8')
    b_la = json.dumps({'step': 'A', 'issue': issue_a, 'session': session_id, 'kind': 'lifecycle'}).encode('utf-8')
    b_b = json.dumps({'step': 'B', 'issue': issue_b, 'session': session_id, 'kind': 'issue'}).encode('utf-8')
    b_lb = json.dumps({'step': 'B', 'issue': issue_b, 'session': session_id, 'kind': 'lifecycle'}).encode('utf-8')
    f_a.write_bytes(b_a)
    f_la.write_bytes(b_la)
    f_b.write_bytes(b_b)
    f_lb.write_bytes(b_lb)

    rec = {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'status': 'COMPLETE',
        'active_reservation': None,
        'workspace_path': str(ws),
        'permit': {
            'mode': 'LIVE_BOUNDED',
            'live_authorized': True,
            'permit_id': permit_id,
            'session_id': session_id,
            'authority_db_uuid': db_uuid,
            'plan_sha256': plan_sha,
            'candidate_sha256': cand_sha,
            'consent_proof_sha256': _sha256_bytes(f'consent:{permit_id}:{session_id}'.encode('utf-8')),
        },
        'steps': [
            {
                'step': 'A',
                'issue': issue_a,
                'phase': 'RELEASED',
                'archive_sha256': _sha256_bytes(b_a),
                'lifecycle_archive_sha256': _sha256_bytes(b_la),
                'dispatch_confirmed_at': '2026-12-24T15:01:00Z',
            },
            {
                'step': 'B',
                'issue': issue_b,
                'phase': 'RELEASED',
                'archive_sha256': _sha256_bytes(b_b),
                'lifecycle_archive_sha256': _sha256_bytes(b_lb),
                'dispatch_confirmed_at': '2026-12-24T15:02:00Z',
            },
        ],
        'history': [
            {'step': 'A', 'to': 'RESERVED'},
            {'step': 'A', 'to': 'RELEASED'},
            {'step': 'B', 'to': 'RESERVED'},
            {'step': 'B', 'to': 'RELEASED'},
        ],
    }
    auth_db = ws / 'authority.db'
    c = sqlite3.connect(str(auth_db))
    try:
        c.execute('CREATE TABLE meta (id INTEGER PRIMARY KEY, record TEXT NOT NULL);')
        c.execute('INSERT INTO meta (id, record) VALUES (1, ?);', (json.dumps(rec),))
        c.commit()
    finally:
        c.close()
    return {'workspace': ws, 'authority_db': auth_db, 'archives': {'A': f_a, 'LA': f_la, 'B': f_b, 'LB': f_lb}}


class TestPublishR04SessionCallbackR01(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_pub_r01_'))
        self.clock = _FixedClock('2026-12-24T15:10:00Z')
        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        self.init_info = ProvenanceStoreV3.initialize(
            self.prov_db, self.anchor_path, trusted_clock=self.clock
        )
        self.anchor_sha = self.init_info['anchor_sha256']
        self.store = ProvenanceStoreV3(
            self.anchor_path, expected_anchor_sha256=self.anchor_sha, trusted_clock=self.clock
        )
        self.cb_db = self.tmp / 'callback.db'
        self.outbox = self.tmp / 'outbox'

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _setup_case(self, idx: int = 1, *, register_in_prov: bool = True) -> dict:
        task_id = f'SYNTH-PUB-R01-{idx:03d}'
        session_id = str(uuid.uuid4())
        auth_uuid = str(uuid.uuid4())
        plan_sha = _sha256_bytes(f'pub-plan-{idx}'.encode('utf-8'))
        cand_sha = _sha256_bytes(f'pub-cand-{idx}'.encode('utf-8'))
        permit_id = f'PRM-PUBR010000{idx:04d}'
        r04 = _make_r04_fixture(
            self.tmp,
            session_id=session_id,
            db_uuid=auth_uuid,
            plan_sha=plan_sha,
            cand_sha=cand_sha,
            permit_id=permit_id,
            issue_a=200 + idx * 2,
            issue_b=201 + idx * 2,
        )
        if register_in_prov:
            p = self.store.register_proposal(
                task_id=task_id,
                repository_id=PROPOSAL_REPO_ID,
                issue_id=91000 + idx,
                issue_number=300 + idx,
                payload_sha256=_sha256_bytes(f'p:{task_id}'.encode('utf-8')),
                canonical_digest=_sha256_bytes(f'c:{task_id}'.encode('utf-8')),
                expires_at='2026-12-31T23:59:59Z',
            )
            a = self.store.record_admission(
                proposal_id=p['proposal_id'],
                task_id=task_id,
                permit_id=permit_id,
                authorization_origin='OWNER_FOREGROUND_LIVE_BOUNDED',
                payload_sha256=_sha256_bytes(f'p:{task_id}'.encode('utf-8')),
                canonical_digest=_sha256_bytes(f'c:{task_id}'.encode('utf-8')),
            )
            self.store.reserve_handoff(
                admission_id=a['admission_id'],
                task_id=task_id,
                session_id=session_id,
                permit_id=permit_id,
                execution_mode=MODE_R04_LIVE_BOUNDED,
                plan_sha256=plan_sha,
                candidate_sha256=cand_sha,
                authority_db_uuid=auth_uuid,
            )
            self.store.mark_executing(task_id, session_id)
            rec = self.store.reconcile_from_r04_authority(task_id, r04['authority_db'])
            self.assertEqual(rec['state'], 'COMPLETE')
        return {
            'task_id': task_id,
            'session_id': session_id,
            'permit_id': permit_id,
            'r04': r04,
        }

    def test_01_valid_e2e_synthetic_callback_and_ro_preservation(self):
        case = self._setup_case(1)
        auth_before = _sha256_file(case['r04']['authority_db'])
        prov_before = _sha256_file(self.prov_db)

        res = publish_r04_session_callback(
            authority_db_path=case['r04']['authority_db'],
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            callback_db_path=self.cb_db,
            outbox_dir=self.outbox,
            trusted_clock=self.clock,
        )
        self.assertEqual(res['status'], 'PUBLISHED_VERIFIED')
        self.assertEqual(res['task_id'], case['task_id'])
        self.assertEqual(res['session_id'], case['session_id'])
        self.assertEqual(res['permit_id'], case['permit_id'])
        self.assertEqual(res['worker_executions'], 0)
        self.assertTrue(res['idempotent_ack_replay_verified'])
        self.assertTrue(res['sidecar_ends_with_lf'])
        self.assertEqual(sorted(x.name for x in self.outbox.iterdir()), [
            f"{case['task_id']}.callback.json",
            f"{case['task_id']}.sha256",
        ])

        # Independent read-only verification of R04 authority.db and provenance.db
        self.assertEqual(_sha256_file(case['r04']['authority_db']), auth_before)
        self.assertEqual(_sha256_file(self.prov_db), prov_before)

        # Independent SQLite mode=ro readback of callback.db
        conn = sqlite3.connect(f'file:{self.cb_db.as_posix()}?mode=ro', uri=True)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only = ON;')
            cb_row = dict(conn.execute('SELECT * FROM supervisor_callbacks WHERE task_id=?;', (case['task_id'],)).fetchone())
            hwm_row = dict(conn.execute('SELECT * FROM provenance_high_water_mark WHERE id=1;').fetchone())
            journal = [dict(r) for r in conn.execute('SELECT * FROM callback_journal ORDER BY seq;').fetchall()]
        finally:
            conn.close()

        self.assertEqual(cb_row['state'], 'ACKNOWLEDGED')
        self.assertEqual(cb_row['ack_id'], res['ack_id'])
        self.assertEqual(hwm_row['max_handoff_seq'], 1)
        EVIDENCE_OUT.write_text(
            json.dumps(
                {
                    'publish_result': res,
                    'sqlite_ro_callback_row': {k: v for k, v in cb_row.items() if k != 'result_json'},
                    'sqlite_ro_hwm_row': hwm_row,
                    'sqlite_ro_journal_events': [e['event'] for e in journal],
                    'authority_db_byte_identical': True,
                    'provenance_db_byte_identical': True,
                },
                indent=2,
                sort_keys=True,
            )
            + '\n',
            encoding='utf-8',
        )

    def test_02_missing_provenance_rejected(self):
        case = self._setup_case(2, register_in_prov=False)
        with self.assertRaises(PublisherError) as cm:
            publish_r04_session_callback(
                authority_db_path=case['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=self.outbox,
                trusted_clock=self.clock,
            )
        self.assertIn('PROVENANCE_SESSION_NOT_FOUND', str(cm.exception))
        self.assertFalse(self.outbox.exists())

    def test_03_permit_mismatch_rejected(self):
        case = self._setup_case(3)
        c = sqlite3.connect(str(case['r04']['authority_db']))
        try:
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['permit']['permit_id'] = 'PRM-WRONGPERMIT999'
            c.execute('UPDATE meta SET record=? WHERE id=1;', (json.dumps(rec),))
            c.commit()
        finally:
            c.close()
        with self.assertRaises(PublisherError) as cm:
            publish_r04_session_callback(
                authority_db_path=case['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=self.outbox,
                trusted_clock=self.clock,
            )
        self.assertIn('PERMIT_ID_THREE_WAY_MISMATCH', str(cm.exception))
        self.assertFalse(self.outbox.exists())

    def test_04_archive_tampering_rejected(self):
        case = self._setup_case(4)
        case['r04']['archives']['B'].write_bytes(b'{"tampered":true}')
        with self.assertRaises(PublisherError) as cm:
            publish_r04_session_callback(
                authority_db_path=case['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=self.outbox,
                trusted_clock=self.clock,
            )
        self.assertIn('R04_ARCHIVE_CONTENT_HASH_MISMATCH', str(cm.exception))
        self.assertFalse(self.outbox.exists())

    def test_05_wrong_anchor_rejected(self):
        case = self._setup_case(5)
        with self.assertRaises(PublisherError) as cm:
            publish_r04_session_callback(
                authority_db_path=case['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256='0' * 64,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=self.outbox,
                trusted_clock=self.clock,
            )
        self.assertIn('PROVENANCE_ANCHOR_SHA256_MISMATCH', str(cm.exception))
        self.assertFalse(self.outbox.exists())

    def test_06_duplicate_publication_rejected(self):
        case = self._setup_case(6)
        res1 = publish_r04_session_callback(
            authority_db_path=case['r04']['authority_db'],
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            callback_db_path=self.cb_db,
            outbox_dir=self.outbox,
            trusted_clock=self.clock,
        )
        env_before = _sha256_file(Path(res1['envelope_path']))
        with self.assertRaises(PublisherError) as cm:
            publish_r04_session_callback(
                authority_db_path=case['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=self.outbox,
                trusted_clock=self.clock,
            )
        self.assertIn('DUPLICATE_PUBLICATION_FORBIDDEN', str(cm.exception))
        self.assertEqual(_sha256_file(Path(res1['envelope_path'])), env_before)

    def test_07_callback_tampering_and_sha256_mismatch_detected(self):
        case = self._setup_case(7)
        res = publish_r04_session_callback(
            authority_db_path=case['r04']['authority_db'],
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            callback_db_path=self.cb_db,
            outbox_dir=self.outbox,
            trusted_clock=self.clock,
        )
        env_p = Path(res['envelope_path'])
        sha_p = Path(res['sha256_path'])
        orig_env = env_p.read_bytes()
        orig_sha = sha_p.read_bytes()

        # 7a: Modify callback JSON -> SHA-256 mismatch
        tampered = json.loads(orig_env.decode('utf-8'))
        tampered['result_payload']['terminal_state'] = 'TAMPERED'
        tampered_bytes = (json.dumps(tampered, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
        env_p.write_bytes(tampered_bytes)
        with self.assertRaises(PublisherError) as cm1:
            verify_published_callback_pair(self.outbox, case['task_id'])
        self.assertIn('CALLBACK_SHA256_MISMATCH', str(cm1.exception))

        # 7b: Forge sidecar to match tampered bytes -> internal result_sha256 tamper caught!
        forged_sha = _sha256_bytes(tampered_bytes)
        sha_p.write_bytes(f'{forged_sha}  {env_p.name}\n'.encode('ascii'))
        with self.assertRaises(PublisherError) as cm2:
            verify_published_callback_pair(self.outbox, case['task_id'])
        self.assertIn('CALLBACK_ENVELOPE_RESULT_SHA256_TAMPERED', str(cm2.exception))

        # 7c: CRLF sidecar rejected
        env_p.write_bytes(orig_env)
        sha_p.write_bytes(orig_sha.replace(b'\n', b'\r\n'))
        with self.assertRaises(PublisherError) as cm3:
            verify_published_callback_pair(self.outbox, case['task_id'])
        self.assertIn('SIDECAR_NEWLINE_INVALID', str(cm3.exception))

    def test_08_crash_before_publication_process_restart_idempotent_ack_zero_worker_reexec(self):
        case = self._setup_case(8)
        with self.assertRaises(RuntimeError) as cm:
            publish_r04_session_callback(
                authority_db_path=case['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=self.outbox,
                trusted_clock=self.clock,
                _fault='CRASH_BEFORE_PUBLICATION',
            )
        self.assertIn('INJECTED_CRASH_BEFORE_PUBLICATION', str(cm.exception))
        # Zero files in outbox, but ACK is already persisted in callback.db
        self.assertEqual(list(self.outbox.iterdir()), [])
        conn = sqlite3.connect(f'file:{self.cb_db.as_posix()}?mode=ro', uri=True)
        try:
            first_ack_id = conn.execute('SELECT ack_id FROM supervisor_callbacks WHERE task_id=?;', (case['task_id'],)).fetchone()[0]
        finally:
            conn.close()
        self.assertTrue(first_ack_id.startswith('ACK-'))

        # Simulate full OS process restart running publish_r04_session_callback again
        code = (
            'import json, sys\n'
            f'sys.path.insert(0, {str(HERE)!r})\n'
            'from publish_r04_session_callback import publish_r04_session_callback\n'
            f'res = publish_r04_session_callback('
            f'authority_db_path={str(case["r04"]["authority_db"])!r}, '
            f'anchor_path={str(self.anchor_path)!r}, '
            f'expected_anchor_sha256={self.anchor_sha!r}, '
            f'expected_canonical_db_path={str(self.prov_db)!r}, '
            f'callback_db_path={str(self.cb_db)!r}, '
            f'outbox_dir={str(self.outbox)!r})\n'
            'print(json.dumps(res))\n'
        )
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        p = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        recovered = json.loads(p.stdout.strip())
        self.assertEqual(recovered['status'], 'PUBLISHED_VERIFIED')
        self.assertTrue(recovered['already_persisted_recovered'])
        self.assertEqual(recovered['ack_id'], first_ack_id)
        self.assertEqual(recovered['worker_executions'], 0)

    def test_09_crash_after_first_file_rollback_and_power_loss_partial_blocker(self):
        # 9a: Exception after first file rolls back cleanly; subsequent run succeeds
        case_a = self._setup_case(9)
        with self.assertRaises(RuntimeError) as cm1:
            publish_r04_session_callback(
                authority_db_path=case_a['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=self.outbox,
                trusted_clock=self.clock,
                _fault='CRASH_AFTER_FIRST_FILE',
            )
        self.assertIn('INJECTED_CRASH_AFTER_FIRST_FILE', str(cm1.exception))
        # File 1 was rolled back cleanly
        self.assertEqual(list(self.outbox.iterdir()), [])
        res_ok = publish_r04_session_callback(
            authority_db_path=case_a['r04']['authority_db'],
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            callback_db_path=self.cb_db,
            outbox_dir=self.outbox,
            trusted_clock=self.clock,
        )
        self.assertEqual(res_ok['status'], 'PUBLISHED_VERIFIED')
        self.assertTrue(res_ok['already_persisted_recovered'])
        self.assertEqual(res_ok['worker_executions'], 0)

        # 9b: Simulated abrupt power loss leaves file 1 on disk -> next run FAILS CLOSED as blocker
        case_b = self._setup_case(10)
        outbox_b = self.tmp / 'outbox_b'
        with self.assertRaises(RuntimeError) as cm2:
            publish_r04_session_callback(
                authority_db_path=case_b['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=outbox_b,
                trusted_clock=self.clock,
                _fault='POWER_LOSS_AFTER_FIRST_FILE',
            )
        self.assertIn('INJECTED_POWER_LOSS_AFTER_FIRST_FILE', str(cm2.exception))
        self.assertEqual(len(list(outbox_b.iterdir())), 1)

        with self.assertRaises(PublisherError) as cm3:
            publish_r04_session_callback(
                authority_db_path=case_b['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=outbox_b,
                trusted_clock=self.clock,
            )
        self.assertIn('PARTIAL_PUBLICATION_BLOCKER', str(cm3.exception))

    def test_10_onedrive_outbox_blocked_and_offline_guard_enforced(self):
        case = self._setup_case(11)
        with self.assertRaises(PublisherError) as cm:
            publish_r04_session_callback(
                authority_db_path=case['r04']['authority_db'],
                anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha,
                expected_canonical_db_path=self.prov_db,
                callback_db_path=self.cb_db,
                outbox_dir=Path(r'C:\Users\Asus-FPT\OneDrive\AB84D_SHOULD_BLOCK'),
                trusted_clock=self.clock,
            )
        self.assertIn('ONEDRIVE_OUTBOX_FORBIDDEN_IN_OFFLINE_MODE', str(cm.exception))
        with self.assertRaises(PermissionError) as cm2:
            socket.create_connection(('api.github.com', 443), timeout=1)
        self.assertIn('OFFLINE_GUARD_EXTERNAL_NETWORK', str(cm2.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
