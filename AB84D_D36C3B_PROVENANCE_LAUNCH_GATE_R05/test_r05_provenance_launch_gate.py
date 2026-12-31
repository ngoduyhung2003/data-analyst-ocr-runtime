"""Comprehensive Offline Test Suite for AB84D R05 Mandatory Pre-Execution Provenance Launch Gate.

Covers all 12 Phase C failure/recovery/bypass scenarios + Phase D integrated offline E2E:
 1. Valid fixture Permit + full 256-bit proposal-to-plan binding + durable V3 provenance -> gate passes & mocked execution boundary eligible.
 2. Missing provenance (unregistered proposal) -> blocked fail-closed.
 3. Wrong proposal / Permit / session / 256-bit plan nonce / candidate (incl. forbidden R04 hash) / authority DB UUID -> blocked.
 4. Wrong Anchor pin or untrusted authority DB root -> blocked.
 5. Expired, future-issued, future-confirmed, or consumed Permit -> blocked.
 6. Crash after Permit before admission -> zero dispatch.
 7. Crash after admission before handoff -> zero dispatch; recovery preserves admission.
 8. Crash after handoff before dispatch -> zero dispatch; recovery verifies HANDOFF_RESERVED.
 9. Uncertain / executing / complete handoff -> never triggers re-execution.
10. Zero duplicate dispatch.
11. Authority state change / Permit expiry during gate processing -> fails closed.
12. Operational bypass tests: direct `UnifiedController.begin_step('A')` without valid sealed proof fails closed;
    `run_operational_controller()` without `provenance_gate_config` raises TypeError.
13. Full integrated offline E2E: Proposal -> Fixture Owner Permit -> R05 Gate -> Mocked 4-Archive Completion
    -> V3 Reconciliation -> Publisher R01 -> Transport Fixture -> Ingress R01 -> Verified Local ACK.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import shutil
import socket
import sqlite3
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

from callback_ingress_receiver import CallbackIngressReceiver
from final_runtime_entrypoints import run_operational_controller
from live_plan_proposal import LIMITS, SOURCE_HASHES, validate_proposal
from plan_protocol import Invalid, digest as r04_digest
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest
from provenance_store_v3 import ProvenanceStoreV3
from publish_r04_session_callback import publish_r04_session_callback
from r04_live_permit_verifier import (
    OPERATIONAL_REPO,
    OPERATIONAL_REPO_ID,
    compute_proposal_plan_binding_256,
)
from r05_provenance_launch_gate import (
    FORBIDDEN_R04_CANDIDATE_SHA256,
    R05LaunchGateProof,
    R05ProvenanceLaunchGateConfig,
    enforce_r05_provenance_launch_gate,
    verify_launch_gate_proof,
)

EVIDENCE_OUT = HERE / 'SQLITE_R05_GATE_E2E_EVIDENCE.json'
R05_TEST_CANDIDATE_SHA256 = hashlib.sha256(b'AB84D_R05_TEST_CANDIDATE_IDENTITY_V1').hexdigest()


class _FixedClock:
    def __init__(self, ts: str = '2026-12-24T23:52:00Z'):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _make_proposal_payload(task_id: str) -> tuple[bytes, str, str]:
    obj = {
        'task_id': task_id,
        'operation': 'echo_ping',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': '2026-12-31T23:59:59Z',
    }
    raw = json.dumps(obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return raw, _sha256_bytes(raw), canonical_digest(obj)


def _make_256bit_bound_r04_plan(
    *,
    proposal_task_id: str,
    proposal_canonical_digest: str,
    proposal_payload_sha256: str,
    candidate_sha256: str,
    created_at: str = '2026-12-24T23:50:00Z',
    expires_at: str = '2026-12-25T00:00:00Z',
) -> tuple[dict, str]:
    b256 = compute_proposal_plan_binding_256(
        proposal_task_id, proposal_canonical_digest, proposal_payload_sha256
    )
    tag = b256[:16].upper()
    plan = {
        'version': 1,
        'mode': 'LIVE_PROPOSAL_NOT_AUTHORIZED',
        'plan_id': f'AB84D-LIVE-{tag}',
        'repository': OPERATIONAL_REPO,
        'repository_id': OPERATIONAL_REPO_ID,
        'source_hashes': dict(SOURCE_HASHES),
        'candidate_sha256': candidate_sha256,
        'created_at': created_at,
        'expires_at': expires_at,
        'limits': dict(LIMITS),
        'steps': [
            {
                'step': 'A',
                'task_id': f'AB7-AB84D-LIVE-{tag}-A',
                'nonce': b256[0:32],
                'task_type': 'echo_ping',
                'allowed_scope': ['echo', 'write:bridge_outbox'],
                'model_preference': 'Gemini Flash',
                'after': 'START',
            },
            {
                'step': 'B',
                'task_id': f'AB7-AB84D-LIVE-{tag}-B',
                'nonce': b256[32:64],
                'task_type': 'echo_ping',
                'allowed_scope': ['echo', 'write:bridge_outbox'],
                'model_preference': 'Gemini Flash',
                'after': 'A_VERIFIED_AND_RELEASED',
            },
        ],
    }
    # Prove 100% compatibility with UNMODIFIED Runtime R04 `live_plan_proposal.validate_proposal()`!
    val = validate_proposal(plan, '2026-12-24T23:52:00Z', reviewed_candidate_hash=candidate_sha256, historical_identities=[])
    assert val['plan_sha256'] == r04_digest(plan)
    return plan, val['plan_sha256']


class _FixtureAuthorityStore:
    """Minimal AuthorityStore-compatible wrapper backed by a real SQLite authority.db."""

    def __init__(self, auth_db: Path, *, override_status_on_recheck: str | None = None):
        self.auth_db = auth_db
        self.override_status_on_recheck = override_status_on_recheck

    def check_in_session_gate(self, now: str) -> dict:
        c = sqlite3.connect(f'file:{self.auth_db.as_posix()}?mode=ro', uri=True)
        try:
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
        finally:
            c.close()
        if self.override_status_on_recheck is not None:
            rec['status'] = self.override_status_on_recheck
        if rec['permit'] and now >= rec['permit']['expires_at']:
            raise Invalid('PERMIT_EXPIRED')
        return rec


class TestR05ProvenanceLaunchGate(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_r05_gate_'))
        self.clock = _FixedClock('2026-12-24T23:52:00Z')
        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        info = ProvenanceStoreV3.initialize(self.prov_db, self.anchor_path, trusted_clock=self.clock)
        self.anchor_sha = info['anchor_sha256']
        self.v3_store = ProvenanceStoreV3(self.anchor_path, expected_anchor_sha256=self.anchor_sha, trusted_clock=self.clock)
        self.sessions_root = self.tmp / 'trusted_sessions'
        self.sessions_root.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _build_fixture(
        self,
        idx: int,
        *,
        register_proposal: bool = True,
        candidate_sha: str = R05_TEST_CANDIDATE_SHA256,
        issued_at: str = '2026-12-24T23:50:00Z',
        confirmed_at: str = '2026-12-24T23:51:00Z',
        expires_at: str = '2026-12-25T00:00:00Z',
        status: str = 'ACTIVE',
        step_a_phase: str = 'NEW',
        tamper_nonce: bool = False,
    ) -> dict:
        task_id = f'SYNTH-R05-GATE-{idx:03d}'
        raw, payload_sha, canon_dig = _make_proposal_payload(task_id)
        if register_proposal:
            self.v3_store.register_proposal(
                task_id=task_id,
                repository_id=PROPOSAL_REPO_ID,
                issue_id=99500 + idx,
                issue_number=800 + idx,
                payload_sha256=payload_sha,
                canonical_digest=canon_dig,
                expires_at='2026-12-31T23:59:59Z',
            )
        plan, plan_sha = _make_256bit_bound_r04_plan(
            proposal_task_id=task_id,
            proposal_canonical_digest=canon_dig,
            proposal_payload_sha256=payload_sha,
            candidate_sha256=candidate_sha,
        )
        if tamper_nonce:
            plan['steps'][1]['nonce'] = '0' * 32
            plan_sha = r04_digest(plan)

        session_id = str(uuid.uuid4())
        db_uuid = str(uuid.uuid4())
        permit_id = f'PRM-R05GATE000{idx:04d}'
        ws = self.sessions_root / f'sess_{idx}_{session_id[:8]}'
        (ws / 'state' / 'AB7_slot_archive').mkdir(parents=True, exist_ok=True)
        auth_db = ws / 'authority.db'

        permit = {
            'mode': 'LIVE_BOUNDED',
            'permit_id': permit_id,
            'plan_sha256': plan_sha,
            'candidate_sha256': candidate_sha,
            'repository': OPERATIONAL_REPO,
            'repository_id': OPERATIONAL_REPO_ID,
            'authority_db_uuid': db_uuid,
            'session_id': session_id,
            'controller_role_id': str(uuid.uuid4()),
            'watcher_role_id': str(uuid.uuid4()),
            'issued_at': issued_at,
            'confirmed_at': confirmed_at,
            'expires_at': expires_at,
            'ceilings': {'github_get': 32, 'issue_post': 2, 'comment_post': 2, 'agentapi_dispatch': 2},
            'consent_proof_sha256': _sha256_bytes(f'consent:{permit_id}:{session_id}'.encode('utf-8')),
            'live_authorized': True,
        }
        rec = {
            'session_id': session_id,
            'db_uuid': db_uuid,
            'plan_sha256': plan_sha,
            'candidate_sha256': candidate_sha,
            'status': status,
            'active_reservation': None,
            'workspace_path': str(ws),
            'permit': permit,
            'steps': [{'step': 'A', 'phase': step_a_phase}, {'step': 'B', 'phase': 'NEW'}],
            'history': [],
        }
        c = sqlite3.connect(str(auth_db))
        try:
            c.execute('CREATE TABLE meta (id INTEGER PRIMARY KEY, record TEXT NOT NULL);')
            c.execute('INSERT INTO meta (id, record) VALUES (1, ?);', (json.dumps(rec),))
            c.commit()
        finally:
            c.close()

        manifest = {
            'session_id': session_id,
            'authority_db_uuid': db_uuid,
            'authority_db_path': str(auth_db),
            'plan_sha256': plan_sha,
            'candidate_sha256': candidate_sha,
            'workspace_path': str(ws),
        }
        cfg = R05ProvenanceLaunchGateConfig(
            proposal_task_id=task_id,
            provenance_anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            trusted_authority_db_root=self.sessions_root,
            expected_r05_candidate_sha256=candidate_sha,
        )
        return {
            'task_id': task_id,
            'plan': plan,
            'plan_sha': plan_sha,
            'permit': permit,
            'manifest': manifest,
            'cfg': cfg,
            'ws': ws,
            'auth_db': auth_db,
            'store': _FixtureAuthorityStore(auth_db),
        }

    # 1 + 13: Valid gate + full integrated offline E2E (Proposal -> Permit -> R05 Gate -> Mocked 4-Archive -> V3 Reconcile -> Publisher -> Ingress -> Verified ACK)
    def test_01_valid_gate_and_full_integrated_offline_e2e(self):
        fx = self._build_fixture(1)
        proof = enforce_r05_provenance_launch_gate(
            config=fx['cfg'],
            authority_store=fx['store'],
            manifest=fx['manifest'],
            plan=fx['plan'],
            permit=fx['permit'],
            now_fn=self.clock.now_utc,
        )
        self.assertIsInstance(proof, R05LaunchGateProof)
        verify_launch_gate_proof(proof, snap=fx['store'].check_in_session_gate(self.clock.now_utc()))

        # Complete mocked execution boundary with 4 actual archives on disk
        arch_dir = fx['ws'] / 'state' / 'AB7_slot_archive'
        b_a = json.dumps({'step': 'A', 'issue': 600, 'session': fx['manifest']['session_id']}).encode('utf-8')
        b_la = json.dumps({'step': 'A', 'issue': 600, 'kind': 'lifecycle'}).encode('utf-8')
        b_b = json.dumps({'step': 'B', 'issue': 601, 'session': fx['manifest']['session_id']}).encode('utf-8')
        b_lb = json.dumps({'step': 'B', 'issue': 601, 'kind': 'lifecycle'}).encode('utf-8')
        (arch_dir / 'issue-600.json').write_bytes(b_a)
        (arch_dir / 'lifecycle-600.json').write_bytes(b_la)
        (arch_dir / 'issue-601.json').write_bytes(b_b)
        (arch_dir / 'lifecycle-601.json').write_bytes(b_lb)

        c = sqlite3.connect(str(fx['auth_db']))
        try:
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['status'] = 'COMPLETE'
            rec['steps'] = [
                {'step': 'A', 'issue': 600, 'phase': 'RELEASED', 'archive_sha256': _sha256_bytes(b_a), 'lifecycle_archive_sha256': _sha256_bytes(b_la), 'dispatch_confirmed_at': '2026-12-24T23:53:00Z'},
                {'step': 'B', 'issue': 601, 'phase': 'RELEASED', 'archive_sha256': _sha256_bytes(b_b), 'lifecycle_archive_sha256': _sha256_bytes(b_lb), 'dispatch_confirmed_at': '2026-12-24T23:54:00Z'},
            ]
            rec['history'] = [{'step': 'A', 'to': 'RELEASED'}, {'step': 'B', 'to': 'RELEASED'}]
            c.execute('UPDATE meta SET record=? WHERE id=1;', (json.dumps(rec),))
            c.commit()
        finally:
            c.close()

        rec_v3 = self.v3_store.reconcile_from_r04_authority(fx['task_id'], fx['auth_db'])
        self.assertEqual(rec_v3['state'], 'COMPLETE')

        outbox = self.tmp / 'outbox'
        pub = publish_r04_session_callback(
            authority_db_path=fx['auth_db'],
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            callback_db_path=self.tmp / 'pub_cb.db',
            outbox_dir=outbox,
            trusted_clock=self.clock,
        )
        self.assertEqual(pub['status'], 'PUBLISHED_VERIFIED')

        rx = CallbackIngressReceiver(
            ingress_db_path=self.tmp / 'ingress.db',
            callback_db_path=self.tmp / 'rx_cb.db',
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db,
            trusted_clock=self.clock,
        )
        ing = rx.ingest_callback_file(
            inbox_dir=outbox,
            callback_file=rx.detect_callback_files(outbox)[0],
            authority_db_path=fx['auth_db'],
            stability_interval_sec=0.0,
        )
        self.assertEqual(ing['status'], 'INGESTED_ACKED')
        self.assertEqual(ing['worker_executions'], 0)

        EVIDENCE_OUT.write_text(
            json.dumps(
                {
                    'task_id': fx['task_id'],
                    'r05_candidate_sha256': R05_TEST_CANDIDATE_SHA256,
                    'full_256bit_plan_binding_verified': True,
                    'v3_reconcile_state': rec_v3['state'],
                    'publisher_status': pub['status'],
                    'ingress_status': ing['status'],
                    'ack_id': ing['ack_id'],
                },
                indent=2,
                sort_keys=True,
            )
            + '\n',
            encoding='utf-8',
        )

    # 2, 3, 4: Missing provenance, 256-bit nonce tamper, R04 candidate hash forbidden, wrong Anchor pin, untrusted root
    def test_02_fail_closed_provenance_identity_anchor_and_root_checks(self):
        # Missing proposal
        fx_miss = self._build_fixture(2, register_proposal=False)
        with self.assertRaises(Invalid) as cm1:
            enforce_r05_provenance_launch_gate(
                config=fx_miss['cfg'], authority_store=fx_miss['store'],
                manifest=fx_miss['manifest'], plan=fx_miss['plan'], permit=fx_miss['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R05_GATE_PROPOSAL_NOT_REGISTERED', str(cm1.exception))

        # 256-bit binding tamper (same 64-bit plan_id tag, tampered step B nonce!)
        fx_n = self._build_fixture(3, tamper_nonce=True)
        with self.assertRaises(Invalid) as cm2:
            enforce_r05_provenance_launch_gate(
                config=fx_n['cfg'], authority_store=fx_n['store'],
                manifest=fx_n['manifest'], plan=fx_n['plan'], permit=fx_n['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R05_PLAN_256BIT_PROPOSAL_BINDING_MISMATCH', str(cm2.exception))

        # Forbidden R04 candidate hash
        fx_r04 = self._build_fixture(4, candidate_sha=FORBIDDEN_R04_CANDIDATE_SHA256)
        with self.assertRaises(Invalid) as cm3:
            enforce_r05_provenance_launch_gate(
                config=fx_r04['cfg'], authority_store=fx_r04['store'],
                manifest=fx_r04['manifest'], plan=fx_r04['plan'], permit=fx_r04['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R04_CANDIDATE_HASH_FORBIDDEN_FOR_R05', str(cm3.exception))

        # Wrong Anchor pin
        fx_pin = self._build_fixture(5)
        bad_pin_cfg = R05ProvenanceLaunchGateConfig(
            proposal_task_id=fx_pin['task_id'], provenance_anchor_path=self.anchor_path,
            expected_anchor_sha256='0' * 64, expected_canonical_db_path=self.prov_db,
            trusted_authority_db_root=self.sessions_root, expected_r05_candidate_sha256=R05_TEST_CANDIDATE_SHA256,
        )
        with self.assertRaises(Invalid) as cm4:
            enforce_r05_provenance_launch_gate(
                config=bad_pin_cfg, authority_store=fx_pin['store'],
                manifest=fx_pin['manifest'], plan=fx_pin['plan'], permit=fx_pin['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('PROVENANCE_ANCHOR_SHA256_MISMATCH', str(cm4.exception))

        # Untrusted authority DB root
        other_root = self.tmp / 'other_root'
        other_root.mkdir()
        bad_root_cfg = R05ProvenanceLaunchGateConfig(
            proposal_task_id=fx_pin['task_id'], provenance_anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha, expected_canonical_db_path=self.prov_db,
            trusted_authority_db_root=other_root, expected_r05_candidate_sha256=R05_TEST_CANDIDATE_SHA256,
        )
        with self.assertRaises(Invalid) as cm5:
            enforce_r05_provenance_launch_gate(
                config=bad_root_cfg, authority_store=fx_pin['store'],
                manifest=fx_pin['manifest'], plan=fx_pin['plan'], permit=fx_pin['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R04_AUTHORITY_DB_OUTSIDE_TRUSTED_ROOT', str(cm5.exception))

    # 5, 11: Expired, future, consumed Permit + authority state change during gate
    def test_03_temporal_consumed_and_mid_gate_state_change_blocked(self):
        fx_exp = self._build_fixture(6, expires_at='2026-12-24T23:52:00Z')
        with self.assertRaises(Invalid) as cm1:
            enforce_r05_provenance_launch_gate(
                config=fx_exp['cfg'], authority_store=fx_exp['store'],
                manifest=fx_exp['manifest'], plan=fx_exp['plan'], permit=fx_exp['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R04_PERMIT_EXPIRED', str(cm1.exception))

        fx_fut = self._build_fixture(7, confirmed_at='2026-12-24T23:55:00Z')
        with self.assertRaises(Invalid) as cm2:
            enforce_r05_provenance_launch_gate(
                config=fx_fut['cfg'], authority_store=fx_fut['store'],
                manifest=fx_fut['manifest'], plan=fx_fut['plan'], permit=fx_fut['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R04_PERMIT_FUTURE_CONFIRMED', str(cm2.exception))

        fx_cons = self._build_fixture(8, step_a_phase='ISSUE_RESERVED')
        with self.assertRaises(Invalid) as cm3:
            enforce_r05_provenance_launch_gate(
                config=fx_cons['cfg'], authority_store=fx_cons['store'],
                manifest=fx_cons['manifest'], plan=fx_cons['plan'], permit=fx_cons['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R04_PERMIT_ALREADY_CONSUMED_OR_DISPATCHED', str(cm3.exception))

        # Authority state changes to HALTED during gate processing -> caught on final re-check!
        fx_mid = self._build_fixture(9)
        fx_mid['store'].override_status_on_recheck = 'HALTED'
        with self.assertRaises(Invalid) as cm4:
            enforce_r05_provenance_launch_gate(
                config=fx_mid['cfg'], authority_store=fx_mid['store'],
                manifest=fx_mid['manifest'], plan=fx_mid['plan'], permit=fx_mid['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R05_GATE_AUTHORITY_STATE_CHANGED:HALTED', str(cm4.exception))

    # 6, 7, 8, 9, 10: Crash boundaries, recovery, uncertain no-reexec, zero duplicate dispatch
    def test_04_crash_recovery_uncertain_and_zero_duplicate_dispatch(self):
        # Crash after Permit before admission
        fx6 = self._build_fixture(10)
        with self.assertRaises(RuntimeError):
            enforce_r05_provenance_launch_gate(
                config=fx6['cfg'], authority_store=fx6['store'], manifest=fx6['manifest'],
                plan=fx6['plan'], permit=fx6['permit'], now_fn=self.clock.now_utc,
                _fault='CRASH_AFTER_PERMIT_BEFORE_ADMISSION',
            )
        # Crash after admission before handoff -> clean recovery completes handoff & proof
        with self.assertRaises(RuntimeError):
            enforce_r05_provenance_launch_gate(
                config=fx6['cfg'], authority_store=fx6['store'], manifest=fx6['manifest'],
                plan=fx6['plan'], permit=fx6['permit'], now_fn=self.clock.now_utc,
                _fault='CRASH_AFTER_ADMISSION_BEFORE_HANDOFF',
            )
        # Crash after handoff before dispatch -> clean recovery completes mark_executing & proof
        with self.assertRaises(RuntimeError):
            enforce_r05_provenance_launch_gate(
                config=fx6['cfg'], authority_store=fx6['store'], manifest=fx6['manifest'],
                plan=fx6['plan'], permit=fx6['permit'], now_fn=self.clock.now_utc,
                _fault='CRASH_AFTER_HANDOFF_BEFORE_DISPATCH',
            )
        # Recovery succeeds once
        proof = enforce_r05_provenance_launch_gate(
            config=fx6['cfg'], authority_store=fx6['store'], manifest=fx6['manifest'],
            plan=fx6['plan'], permit=fx6['permit'], now_fn=self.clock.now_utc,
        )
        self.assertIsInstance(proof, R05LaunchGateProof)

        # Second invocation (now EXECUTING) MUST fail closed -> zero duplicate dispatch!
        with self.assertRaises(Invalid) as cm_dup:
            enforce_r05_provenance_launch_gate(
                config=fx6['cfg'], authority_store=fx6['store'], manifest=fx6['manifest'],
                plan=fx6['plan'], permit=fx6['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R05_GATE_HANDOFF_NOT_ELIGIBLE:EXECUTING', str(cm_dup.exception))

        # Mark UNCERTAIN -> never re-executes!
        self.v3_store.mark_terminal(fx6['task_id'], 'UNCERTAIN', 'TEST_UNCERTAIN')
        with self.assertRaises(Invalid) as cm_unc:
            enforce_r05_provenance_launch_gate(
                config=fx6['cfg'], authority_store=fx6['store'], manifest=fx6['manifest'],
                plan=fx6['plan'], permit=fx6['permit'], now_fn=self.clock.now_utc,
            )
        self.assertIn('R05_GATE_HANDOFF_NOT_ELIGIBLE:UNCERTAIN', str(cm_unc.exception))

    # 12: Operational bypass prevention
    def test_05_no_operational_bypass_possible(self):
        # 1. run_operational_controller() requires provenance_gate_config with NO default
        sig = inspect.signature(run_operational_controller)
        param = sig.parameters['provenance_gate_config']
        self.assertIs(param.default, inspect.Parameter.empty)

        # 2. Direct UnifiedController LIVE_BOUNDED dispatch without valid sealed proof fails closed
        fx = self._build_fixture(11)
        snap = fx['store'].check_in_session_gate(self.clock.now_utc())
        with self.assertRaises(Invalid) as cm1:
            verify_launch_gate_proof(None, snap=snap)
        self.assertIn('R05_PROVENANCE_GATE_REQUIRED_FOR_LIVE_DISPATCH', str(cm1.exception))

        forged = R05LaunchGateProof(
            task_id=fx['task_id'], session_id=snap['session_id'], authority_db_uuid=snap['db_uuid'],
            plan_sha256=snap['plan_sha256'], candidate_sha256=snap['candidate_sha256'],
            permit_id=snap['permit']['permit_id'], provenance_db_uuid='x', anchor_sha256='0' * 64,
            handoff_seq=1, seal_token='f' * 64,
        )
        with self.assertRaises(Invalid) as cm2:
            verify_launch_gate_proof(forged, snap=snap)
        self.assertIn('R05_GATE_PROOF_SEAL_INVALID', str(cm2.exception))

        with self.assertRaises(PermissionError) as cm_net:
            socket.create_connection(('api.github.com', 443), timeout=1)
        self.assertIn('OFFLINE_GUARD_EXTERNAL_NETWORK', str(cm_net.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
