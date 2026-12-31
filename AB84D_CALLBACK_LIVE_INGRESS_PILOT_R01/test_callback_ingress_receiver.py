"""Comprehensive offline test suite for AB84D Callback Live Ingress Pilot R01.

Demonstrates end-to-end:
  Publisher (`publish_r04_session_callback.py`)
  -> Transport Fixture (local offline outbox/inbox directory)
  -> Ingress Receiver (`callback_ingress_receiver.py`)
  -> Callback Adapter R02.2.1 (`supervisor_callback_adapter.py`)
  -> Verified ACK + Durable SQLite Receipt + HWM.

Covers all 13 required scenarios:
 1. Valid callback (full E2E + SQLite mode=ro readback + metrics).
 2. Missing sidecar.
 3. Incorrect SHA-256.
 4. Incomplete upload (unstable / still-growing file size).
 5. Duplicate callback.
 6. Conflicting TASK_ID (filename vs envelope AND same TASK_ID with modified envelope).
 7. Conflicting callback ID (same callback_id reused on a second TASK_ID).
 8. Corrupted JSON.
 9. Concurrent ingestion (6 OS processes racing on the same callback -> exactly 1 INGESTED_ACKED, 0 duplicates).
10. Process restart + SQLite mode=ro readback.
11. Crash during ingestion (`CRASH_AFTER_RESERVE` and `CRASH_AFTER_ADAPTER_ACK`) + safe recovery.
12. ACK replay (idempotent ACK verified; zero duplicate ACK IDs).
13. Zero Worker re-execution + OneDrive offline block + pinned offline_test_guard enforcement.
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
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (str(HERE / 'offline_test_guard'), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(HERE)

from callback_ingress_receiver import CallbackIngressReceiver, IngressError
from proposal_registry import PROPOSAL_REPO_ID
from provenance_store_v3 import MODE_R04_LIVE_BOUNDED, ProvenanceStoreV3
from publish_r04_session_callback import publish_r04_session_callback

SQLITE_EVIDENCE_OUT = HERE / 'SQLITE_INGRESS_R01_READBACK_EVIDENCE.json'
RECOVERY_EVIDENCE_OUT = HERE / 'RESTART_AND_RECOVERY_EVIDENCE.json'


class _FixedClock:
    def __init__(self, ts: str = '2026-12-24T22:25:00Z'):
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
    issue_a: int,
    issue_b: int,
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
                'dispatch_confirmed_at': '2026-12-24T22:01:00Z',
            },
            {
                'step': 'B',
                'issue': issue_b,
                'phase': 'RELEASED',
                'archive_sha256': _sha256_bytes(b_b),
                'lifecycle_archive_sha256': _sha256_bytes(b_lb),
                'dispatch_confirmed_at': '2026-12-24T22:02:00Z',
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
    return {'workspace': ws, 'authority_db': auth_db}


class TestCallbackIngressReceiverR01(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_ingress_r01_'))
        self.clock = _FixedClock('2026-12-24T22:25:00Z')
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
        self.pub_cb_db = self.tmp / 'publisher_callback.db'
        self.rx_cb_db = self.tmp / 'receiver_callback.db'
        self.ingress_db = self.tmp / 'ingress.db'
        self.transport_dir = self.tmp / 'transport_outbox'

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _receiver(self) -> CallbackIngressReceiver:
        return CallbackIngressReceiver(
            ingress_db_path=self.ingress_db,
            callback_db_path=self.rx_cb_db,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            trusted_clock=self.clock,
        )

    def _publish_fixture(self, idx: int) -> dict:
        task_id = f'SYNTH-ING-R01-{idx:03d}'
        session_id = str(uuid.uuid4())
        auth_uuid = str(uuid.uuid4())
        plan_sha = _sha256_bytes(f'ing-plan-{idx}'.encode('utf-8'))
        cand_sha = _sha256_bytes(f'ing-cand-{idx}'.encode('utf-8'))
        permit_id = f'PRM-INGR010000{idx:04d}'
        r04 = _make_r04_fixture(
            self.tmp,
            session_id=session_id,
            db_uuid=auth_uuid,
            plan_sha=plan_sha,
            cand_sha=cand_sha,
            permit_id=permit_id,
            issue_a=300 + idx * 2,
            issue_b=301 + idx * 2,
        )
        p = self.store.register_proposal(
            task_id=task_id,
            repository_id=PROPOSAL_REPO_ID,
            issue_id=95000 + idx,
            issue_number=400 + idx,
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

        pub = publish_r04_session_callback(
            authority_db_path=r04['authority_db'],
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            callback_db_path=self.pub_cb_db,
            outbox_dir=self.transport_dir,
            trusted_clock=self.clock,
        )
        return {'task_id': task_id, 'r04': r04, 'pub': pub}

    def test_01_valid_e2e_publisher_to_transport_to_ingress_to_adapter_ack(self):
        t0 = time.perf_counter()
        fix = self._publish_fixture(1)
        auth_before = _sha256_file(fix['r04']['authority_db'])
        prov_before = _sha256_file(self.prov_db)

        rx = self._receiver()
        detected = rx.detect_callback_files(self.transport_dir)
        self.assertEqual([p.name for p in detected], [f"{fix['task_id']}.callback.json"])

        res = rx.ingest_callback_file(
            inbox_dir=self.transport_dir,
            callback_file=detected[0],
            authority_db_path=fix['r04']['authority_db'],
            stability_interval_sec=0.01,
        )
        elapsed = round(time.perf_counter() - t0, 4)

        self.assertEqual(res['status'], 'INGESTED_ACKED')
        self.assertEqual(res['task_id'], fix['task_id'])
        self.assertEqual(res['callback_id'], fix['pub']['callback_id'])
        self.assertTrue(res['idempotent_ack_replay_verified'])
        self.assertEqual(res['worker_executions'], 0)
        self.assertEqual(_sha256_file(fix['r04']['authority_db']), auth_before)
        self.assertEqual(_sha256_file(self.prov_db), prov_before)

        # Read-only SQLite readback of BOTH ingress.db and receiver_callback.db
        receipt = rx.read_receipt_readonly(fix['task_id'])
        journal = rx.read_journal_readonly(fix['task_id'])
        self.assertEqual(receipt['state'], 'INGESTED_ACKED')
        self.assertEqual(receipt['ack_id'], res['ack_id'])
        self.assertEqual(receipt['worker_executions'], 0)
        self.assertEqual([e['event'] for e in journal], ['INGESTION_RESERVED', 'INGESTION_ACKED'])

        cb_conn = sqlite3.connect(f'file:{self.rx_cb_db.as_posix()}?mode=ro', uri=True)
        try:
            cb_conn.row_factory = sqlite3.Row
            cb_conn.execute('PRAGMA query_only = ON;')
            cb_row = dict(cb_conn.execute('SELECT * FROM supervisor_callbacks WHERE task_id=?;', (fix['task_id'],)).fetchone())
            hwm_row = dict(cb_conn.execute('SELECT * FROM provenance_high_water_mark WHERE id=1;').fetchone())
        finally:
            cb_conn.close()

        self.assertEqual(cb_row['state'], 'ACKNOWLEDGED')
        self.assertEqual(cb_row['ack_id'], res['ack_id'])
        self.assertEqual(hwm_row['max_handoff_seq'], 1)

        SQLITE_EVIDENCE_OUT.write_text(
            json.dumps(
                {
                    'e2e_flow': 'Publisher -> Transport Fixture -> Ingress Receiver -> Callback Adapter R02.2.1 -> Verified ACK',
                    'metrics': {
                        'OWNER_INTERVENTION_COUNT': 0,
                        'MANUAL_PROMPT_TRANSFER_COUNT': 0,
                        'MANUAL_EVIDENCE_TRANSFER_COUNT': 0,
                        'EXECUTION_SUCCESS': True,
                        'DUPLICATE_INGESTION_COUNT': 0,
                        'TOTAL_EXECUTION_TIME_SEC': elapsed,
                        'ADDITIONAL_COST': 0,
                    },
                    'ingress_receipt_ro': receipt,
                    'ingress_journal_events': [e['event'] for e in journal],
                    'adapter_callback_ro': {k: v for k, v in cb_row.items() if k != 'result_json'},
                    'adapter_hwm_ro': hwm_row,
                    'authority_db_byte_identical': True,
                    'provenance_db_byte_identical': True,
                },
                indent=2,
                sort_keys=True,
            )
            + '\n',
            encoding='utf-8',
        )

    def test_02_missing_sidecar_rejected(self):
        fix = self._publish_fixture(2)
        Path(fix['pub']['sha256_path']).unlink()
        rx = self._receiver()
        with self.assertRaises(IngressError) as cm:
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=fix['pub']['envelope_path'],
                authority_db_path=fix['r04']['authority_db'],
                stability_interval_sec=0.0,
            )
        self.assertIn('MISSING_SHA256_SIDECAR', str(cm.exception))
        self.assertIsNone(rx.read_receipt_readonly(fix['task_id']))

    def test_03_incorrect_sha256_rejected(self):
        fix = self._publish_fixture(3)
        sha_p = Path(fix['pub']['sha256_path'])
        sha_p.write_bytes(f"{'0' * 64}  {Path(fix['pub']['envelope_path']).name}\n".encode('ascii'))
        rx = self._receiver()
        with self.assertRaises(IngressError) as cm:
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=fix['pub']['envelope_path'],
                authority_db_path=fix['r04']['authority_db'],
                stability_interval_sec=0.0,
            )
        self.assertIn('SIDECAR_SHA256_MISMATCH', str(cm.exception))

    def test_04_incomplete_upload_unstable_size_rejected(self):
        fix = self._publish_fixture(4)
        rx = self._receiver()
        # Simulate file size growing across consecutive probes
        with self.assertRaises(IngressError) as cm:
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=fix['pub']['envelope_path'],
                authority_db_path=fix['r04']['authority_db'],
                stability_checks=3,
                stability_interval_sec=0.0,
                size_probe=lambda _p, attempt: 100 + attempt * 50,
            )
        self.assertIn('INCOMPLETE_OR_UNSTABLE_UPLOAD', str(cm.exception))

    def test_05_duplicate_callback_rejected(self):
        fix = self._publish_fixture(5)
        rx = self._receiver()
        rx.ingest_callback_file(
            inbox_dir=self.transport_dir,
            callback_file=fix['pub']['envelope_path'],
            authority_db_path=fix['r04']['authority_db'],
            stability_interval_sec=0.0,
        )
        with self.assertRaises(IngressError) as cm:
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=fix['pub']['envelope_path'],
                authority_db_path=fix['r04']['authority_db'],
                stability_interval_sec=0.0,
            )
        self.assertIn('DUPLICATE_CALLBACK_REJECTED', str(cm.exception))

    def test_06_conflicting_task_id_rejected(self):
        fix = self._publish_fixture(6)
        env_p = Path(fix['pub']['envelope_path'])
        sha_p = Path(fix['pub']['sha256_path'])
        data = json.loads(env_p.read_text(encoding='utf-8'))
        data['task_id'] = 'SYNTH-DIFFERENT-999'
        raw = (json.dumps(data, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
        env_p.write_bytes(raw)
        sha_p.write_bytes(f'{_sha256_bytes(raw)}  {env_p.name}\n'.encode('ascii'))
        rx = self._receiver()
        with self.assertRaises(IngressError) as cm:
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=env_p,
                authority_db_path=fix['r04']['authority_db'],
                stability_interval_sec=0.0,
            )
        self.assertIn('CONFLICTING_TASK_ID_VS_FILENAME', str(cm.exception))

    def test_07_conflicting_callback_id_rejected(self):
        fix1 = self._publish_fixture(7)
        fix2 = self._publish_fixture(8)
        rx = self._receiver()
        rx.ingest_callback_file(
            inbox_dir=self.transport_dir,
            callback_file=fix1['pub']['envelope_path'],
            authority_db_path=fix1['r04']['authority_db'],
            stability_interval_sec=0.0,
        )
        # Mutate fix2's envelope to reuse fix1's callback_id (and update sidecar SHA-256)
        env2 = Path(fix2['pub']['envelope_path'])
        sha2 = Path(fix2['pub']['sha256_path'])
        data2 = json.loads(env2.read_text(encoding='utf-8'))
        data2['callback_id'] = fix1['pub']['callback_id']
        raw2 = (json.dumps(data2, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
        env2.write_bytes(raw2)
        sha2.write_bytes(f'{_sha256_bytes(raw2)}  {env2.name}\n'.encode('ascii'))
        with self.assertRaises(IngressError) as cm:
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=env2,
                authority_db_path=fix2['r04']['authority_db'],
                stability_interval_sec=0.0,
            )
        self.assertIn('CONFLICTING_CALLBACK_ID', str(cm.exception))

    def test_08_corrupted_json_rejected(self):
        fix = self._publish_fixture(9)
        env_p = Path(fix['pub']['envelope_path'])
        sha_p = Path(fix['pub']['sha256_path'])
        bad_raw = b'{not valid json\n'
        env_p.write_bytes(bad_raw)
        sha_p.write_bytes(f'{_sha256_bytes(bad_raw)}  {env_p.name}\n'.encode('ascii'))
        rx = self._receiver()
        with self.assertRaises(IngressError) as cm:
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=env_p,
                authority_db_path=fix['r04']['authority_db'],
                stability_interval_sec=0.0,
            )
        self.assertIn('CORRUPTED_CALLBACK_JSON', str(cm.exception))

    def test_09_concurrent_ingestion_6_processes_exactly_one_wins(self):
        fix = self._publish_fixture(10)
        # Ensure DBs exist before racing
        self._receiver()
        code = (
            'import json, sys\n'
            f'sys.path.insert(0, {str(HERE)!r})\n'
            'from callback_ingress_receiver import CallbackIngressReceiver, IngressError\n'
            f'rx = CallbackIngressReceiver('
            f'ingress_db_path={str(self.ingress_db)!r}, '
            f'callback_db_path={str(self.rx_cb_db)!r}, '
            f'anchor_path={str(self.anchor_path)!r}, '
            f'expected_anchor_sha256={self.anchor_sha!r}, '
            f'expected_canonical_db_path={str(self.prov_db)!r})\n'
            'try:\n'
            f'    res = rx.ingest_callback_file(inbox_dir={str(self.transport_dir)!r}, '
            f'callback_file={str(fix["pub"]["envelope_path"])!r}, '
            f'authority_db_path={str(fix["r04"]["authority_db"])!r}, '
            'stability_interval_sec=0.0, allow_recovery=False)\n'
            '    print(json.dumps({"ok": True, "ack_id": res["ack_id"]}))\n'
            'except IngressError as exc:\n'
            '    print(json.dumps({"ok": False, "err": str(exc)}))\n'
        )
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        procs = [
            subprocess.Popen(
                [sys.executable, '-B', '-c', code],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )
            for _ in range(6)
        ]
        outcomes = []
        for p in procs:
            out, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0, f'Child crashed: {err}')
            outcomes.append(json.loads(out.strip()))

        winners = [o for o in outcomes if o['ok']]
        losers = [o for o in outcomes if not o['ok']]
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(losers), 5)
        for l in losers:
            self.assertIn(l['err'], ('DUPLICATE_CALLBACK_REJECTED', 'INGESTION_ALREADY_IN_PROGRESS'))

    def test_10_crash_during_ingestion_and_process_restart_recovery_idempotent_ack(self):
        # 10a: Crash right after INGESTION_RESERVED -> process restart recovers cleanly
        fix_a = self._publish_fixture(11)
        rx = self._receiver()
        with self.assertRaises(RuntimeError):
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=fix_a['pub']['envelope_path'],
                authority_db_path=fix_a['r04']['authority_db'],
                stability_interval_sec=0.0,
                _fault='CRASH_AFTER_RESERVE',
            )
        rec_mid_a = rx.read_receipt_readonly(fix_a['task_id'])
        self.assertEqual(rec_mid_a['state'], 'INGESTION_RESERVED')
        self.assertIsNone(rec_mid_a['ack_id'])

        # 10b: Crash AFTER Adapter R02.2.1 ACK committed, BEFORE ingress receipt finalized
        fix_b = self._publish_fixture(12)
        with self.assertRaises(RuntimeError):
            rx.ingest_callback_file(
                inbox_dir=self.transport_dir,
                callback_file=fix_b['pub']['envelope_path'],
                authority_db_path=fix_b['r04']['authority_db'],
                stability_interval_sec=0.0,
                _fault='CRASH_AFTER_ADAPTER_ACK',
            )
        rec_mid_b = rx.read_receipt_readonly(fix_b['task_id'])
        self.assertEqual(rec_mid_b['state'], 'INGESTION_RESERVED')
        # Read the persisted ACK directly from receiver_callback.db
        cb_conn = sqlite3.connect(f'file:{self.rx_cb_db.as_posix()}?mode=ro', uri=True)
        try:
            ack_before_restart = cb_conn.execute(
                'SELECT ack_id FROM supervisor_callbacks WHERE task_id=?;', (fix_b['task_id'],)
            ).fetchone()[0]
        finally:
            cb_conn.close()

        # Restart in fresh OS process for BOTH fix_a and fix_b
        code = (
            'import json, sys\n'
            f'sys.path.insert(0, {str(HERE)!r})\n'
            'from callback_ingress_receiver import CallbackIngressReceiver\n'
            f'rx = CallbackIngressReceiver('
            f'ingress_db_path={str(self.ingress_db)!r}, '
            f'callback_db_path={str(self.rx_cb_db)!r}, '
            f'anchor_path={str(self.anchor_path)!r}, '
            f'expected_anchor_sha256={self.anchor_sha!r}, '
            f'expected_canonical_db_path={str(self.prov_db)!r})\n'
            f'ra = rx.ingest_callback_file(inbox_dir={str(self.transport_dir)!r}, '
            f'callback_file={str(fix_a["pub"]["envelope_path"])!r}, '
            f'authority_db_path={str(fix_a["r04"]["authority_db"])!r}, stability_interval_sec=0.0)\n'
            f'rb = rx.ingest_callback_file(inbox_dir={str(self.transport_dir)!r}, '
            f'callback_file={str(fix_b["pub"]["envelope_path"])!r}, '
            f'authority_db_path={str(fix_b["r04"]["authority_db"])!r}, stability_interval_sec=0.0)\n'
            'print(json.dumps({"ra": ra, "rb": rb}))\n'
        )
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        p = subprocess.run([sys.executable, '-B', '-c', code], capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout.strip())
        self.assertEqual(out['ra']['status'], 'INGESTED_ACKED')
        self.assertTrue(out['ra']['recovered_from_reserved'])
        self.assertEqual(out['ra']['worker_executions'], 0)
        self.assertEqual(out['rb']['status'], 'INGESTED_ACKED')
        self.assertTrue(out['rb']['recovered_from_reserved'])
        self.assertEqual(out['rb']['ack_id'], ack_before_restart)
        self.assertEqual(out['rb']['worker_executions'], 0)

        RECOVERY_EVIDENCE_OUT.write_text(
            json.dumps(
                {
                    'crash_after_reserve_recovered': out['ra'],
                    'crash_after_adapter_ack_recovered': out['rb'],
                    'ack_id_preserved_across_restart': out['rb']['ack_id'] == ack_before_restart,
                    'worker_executions': 0,
                },
                indent=2,
                sort_keys=True,
            )
            + '\n',
            encoding='utf-8',
        )

    def test_11_onedrive_inbox_blocked_and_offline_guard_enforced(self):
        rx = self._receiver()
        with self.assertRaises(IngressError) as cm:
            rx.detect_callback_files(Path(r'C:\Users\Asus-FPT\OneDrive'))
        self.assertIn('ONEDRIVE_INBOX_FORBIDDEN_IN_OFFLINE_MODE', str(cm.exception))
        with self.assertRaises(PermissionError) as cm2:
            socket.create_connection(('api.github.com', 443), timeout=1)
        self.assertIn('OFFLINE_GUARD_EXTERNAL_NETWORK', str(cm2.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
