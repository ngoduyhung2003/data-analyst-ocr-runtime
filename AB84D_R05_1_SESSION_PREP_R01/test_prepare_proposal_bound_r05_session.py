"""Offline Test Suite for AB84D-R05-1-SESSION-PREP-R01 (`prepare_proposal_bound_r05_session.py`).

Tests all 5 required acceptance cases + CLI smoke + offline guard enforcement
against the REAL immutable R05.1 candidate directory and isolated temp Provenance V3 stores.
"""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import socket
import sqlite3
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

PREP_DIR = Path(__file__).resolve().parent
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
for _p in (str(R05_1_DIR / 'offline_test_guard'), str(R05_1_DIR), str(PREP_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_1_DIR)

from launch_operational_controller import build_launch_config
from live_plan_proposal import validate_proposal
from plan_protocol import Invalid, canonical, digest as r04_digest
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest
from provenance_store_v3 import ProvenanceStoreV3, read_provenance_readonly
from r04_live_permit_verifier import (
    OPERATIONAL_REPO,
    OPERATIONAL_REPO_ID,
    R04PermitVerificationError,
    compute_proposal_plan_binding_256,
    verify_plan_binds_proposal,
)
from r05_provenance_launch_gate import (
    FORBIDDEN_R04_CANDIDATE_SHA256,
    R05LaunchGateProof,
    enforce_r05_provenance_launch_gate,
    verify_launch_gate_proof,
)
import unified_live_candidate as ulc

from prepare_proposal_bound_r05_session import (
    PINNED_R05_1_MANIFEST_SHA256,
    main as prep_main,
    prepare_proposal_bound_session,
)


class _FixedClock:
    def __init__(self, ts: str):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_proposal_payload(task_id: str, expires_at: str = '2027-01-31T23:59:59Z') -> tuple[str, str]:
    obj = {
        'task_id': task_id,
        'operation': 'echo_ping',
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': expires_at,
    }
    raw = json.dumps(obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return _sha256_bytes(raw), canonical_digest(obj)


class TestPrepareProposalBoundR05Session(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_sess_prep_'))
        self.fixed_now = '2026-12-24T23:52:00Z'
        self.clock = _FixedClock(self.fixed_now)

        # Isolated temp workspace (no mutation to real fixture workspace)
        self.ws_dir = self.tmp / 'workspace'
        self.ws_dir.mkdir(parents=True, exist_ok=True)

        # Isolated temp trusted authority root
        self.trusted_root = self.tmp / 'trusted_sessions'
        self.trusted_root.mkdir(parents=True, exist_ok=True)

        # Isolated temp canonical Provenance V3 DB + Anchor + Trusted Pin JSON
        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        init_info = ProvenanceStoreV3.initialize(self.prov_db, self.anchor_path, trusted_clock=self.clock)
        self.anchor_sha = init_info['anchor_sha256']
        self.prov_db_uuid = init_info['provenance_db_uuid']
        self.v3_store = ProvenanceStoreV3(
            self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            trusted_clock=self.clock,
        )

        self.pin_path = self.prov_dir / 'TRUSTED_ANCHOR_PIN.json'
        pin_obj = {
            'schema_version': '1.0',
            'task_id': 'SYNTH-TEST-PIN-R01',
            'repository_id': PROPOSAL_REPO_ID,
            'canonical_db_path': str(self.prov_db.resolve()),
            'canonical_anchor_path': str(self.anchor_path.resolve()),
            'accepted_database_uuid': self.prov_db_uuid,
            'accepted_anchor_sha256': self.anchor_sha,
            'trust_source': 'ISOLATED_OFFLINE_TEST_FIXTURE',
        }
        pin_bytes = json.dumps(pin_obj, indent=2, sort_keys=True).encode('utf-8')
        self.pin_path.write_bytes(pin_bytes)
        self.pin_sha = _sha256_bytes(pin_bytes)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _register_proposal(
        self,
        task_id: str,
        issue_num: int,
        *,
        expires_at: str = '2027-01-31T23:59:59Z',
    ) -> dict[str, str]:
        payload_sha, canon_dig = _make_proposal_payload(task_id, expires_at=expires_at)
        self.v3_store.register_proposal(
            task_id=task_id,
            repository_id=PROPOSAL_REPO_ID,
            issue_id=88000 + issue_num,
            issue_number=issue_num,
            payload_sha256=payload_sha,
            canonical_digest=canon_dig,
            expires_at=expires_at,
        )
        return {
            'task_id': task_id,
            'payload_sha256': payload_sha,
            'canonical_digest': canon_dig,
            'expires_at': expires_at,
        }

    def _prepare(self, session_name: str, task_id: str, **overrides) -> dict:
        kwargs = {
            'session_dir': self.trusted_root / session_name,
            'proposal_task_id': task_id,
            'expected_candidate_manifest_sha256': PINNED_R05_1_MANIFEST_SHA256,
            'workspace_dir': self.ws_dir,
            'candidate_dir': R05_1_DIR,
            'trusted_authority_root': self.trusted_root,
            'trusted_pin_path': self.pin_path,
            'expected_pin_sha256': self.pin_sha,
            'now_fn': lambda: self.fixed_now,
        }
        kwargs.update(overrides)
        return prepare_proposal_bound_session(**kwargs)

    def test_01_valid_256bit_binding_and_exact_plan_validation(self):
        prop = self._register_proposal('SYNTH-PREP-001', 1)
        res = self._prepare('sess_valid_001', prop['task_id'])

        sdir = Path(res['session_dir'])
        self.assertTrue((sdir / 'authority.db').is_file())
        self.assertTrue((sdir / 'anchor.db').is_file())
        self.assertTrue((sdir / 'journal.db').is_file())
        self.assertTrue((sdir / 'session_bundle_meta.json').is_file())

        meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
        manifest = meta['manifest']
        plan = meta['plan']

        expected_b256 = compute_proposal_plan_binding_256(
            prop['task_id'], prop['canonical_digest'], prop['payload_sha256']
        )
        expected_tag = expected_b256[:16].upper()
        self.assertEqual(res['binding_256'], expected_b256)
        self.assertEqual(len(expected_b256), 64)
        self.assertNotEqual(plan['steps'][0]['nonce'], plan['steps'][1]['nonce'])
        self.assertEqual(plan['steps'][0]['nonce'] + plan['steps'][1]['nonce'], expected_b256)
        self.assertEqual(plan['plan_id'], f'AB84D-LIVE-{expected_tag}')
        self.assertEqual(plan['steps'][0]['task_id'], f'AB7-AB84D-LIVE-{expected_tag}-A')
        self.assertEqual(plan['steps'][1]['task_id'], f'AB7-AB84D-LIVE-{expected_tag}-B')

        # Validate with unmodified R05.1 live_plan_proposal.validate_proposal()
        val = validate_proposal(
            plan,
            self.fixed_now,
            reviewed_candidate_hash=PINNED_R05_1_MANIFEST_SHA256,
            historical_identities=[],
        )
        self.assertEqual(val['plan_sha256'], manifest['plan_sha256'])
        self.assertEqual(val['plan_sha256'], r04_digest(plan))

        # Validate full 256-bit binding
        verified_plan_sha = verify_plan_binds_proposal(
            plan,
            proposal_task_id=prop['task_id'],
            proposal_canonical_digest=prop['canonical_digest'],
            expected_plan_sha256=manifest['plan_sha256'],
            proposal_payload_sha256=prop['payload_sha256'],
            require_full_256_binding=True,
        )
        self.assertEqual(verified_plan_sha, manifest['plan_sha256'])

        # Verify authority.db read-only: READY_NO_DISPATCH, permit=None, steps=['NEW','NEW']
        c = sqlite3.connect(f'file:{(sdir / "authority.db").as_posix()}?mode=ro', uri=True)
        try:
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
        finally:
            c.close()
        self.assertEqual(rec['status'], 'READY_NO_DISPATCH')
        self.assertIsNone(rec['permit'])
        self.assertIsNone(rec['active_reservation'])
        self.assertEqual([s['phase'] for s in rec['steps']], ['NEW', 'NEW'])
        self.assertEqual(res['status'], 'READY_NO_DISPATCH')
        self.assertIsNone(res['permit'])
        self.assertFalse(res['live_authorized'])

        # Verify provenance.db was NOT mutated (read-only prep): still RESERVED, 0 admissions, 0 handoffs
        pc = sqlite3.connect(f'file:{self.prov_db.as_posix()}?mode=ro', uri=True)
        try:
            pc.execute('PRAGMA query_only = ON;')
            p_state = pc.execute('SELECT state FROM proposals WHERE task_id=?;', (prop['task_id'],)).fetchone()
            adm_cnt = pc.execute('SELECT COUNT(*) FROM admissions WHERE task_id=?;', (prop['task_id'],)).fetchone()[0]
            h_cnt = pc.execute('SELECT COUNT(*) FROM handoff_sessions WHERE task_id=?;', (prop['task_id'],)).fetchone()[0]
        finally:
            pc.close()
        self.assertEqual(p_state, ('RESERVED',))
        self.assertEqual(adm_cnt, 0)
        self.assertEqual(h_cnt, 0)

    def test_02_wrong_proposal_rejected(self):
        # Unregistered task_id
        missing_dir = self.trusted_root / 'sess_missing'
        with self.assertRaisesRegex(Invalid, 'PROPOSAL_NOT_FOUND_IN_PROVENANCE'):
            self._prepare('sess_missing', 'SYNTH-DOES-NOT-EXIST')
        self.assertFalse(missing_dir.exists())

        # Expired proposal
        expired_prop = self._register_proposal('SYNTH-PREP-EXPIRED', 2, expires_at='2026-12-24T23:52:00Z')
        expired_dir = self.trusted_root / 'sess_expired'
        with self.assertRaisesRegex(Invalid, 'PROPOSAL_EXPIRED'):
            self._prepare('sess_expired', expired_prop['task_id'])
        self.assertFalse(expired_dir.exists())

        # Already-admitted (non-RESERVED) proposal
        admitted_prop = self._register_proposal('SYNTH-PREP-ADMITTED', 3)
        c = sqlite3.connect(str(self.prov_db))
        try:
            pid = c.execute('SELECT id FROM proposals WHERE task_id=?;', (admitted_prop['task_id'],)).fetchone()[0]
            c.close()
        except BaseException:
            c.close()
            raise
        self.v3_store.record_admission(
            proposal_id=int(pid),
            task_id=admitted_prop['task_id'],
            permit_id='PRM-PREPTEST0000003',
            authorization_origin='R04_FOREGROUND_OWNER_LIVE_PERMIT',
            payload_sha256=admitted_prop['payload_sha256'],
            canonical_digest=admitted_prop['canonical_digest'],
        )
        admitted_dir = self.trusted_root / 'sess_admitted'
        with self.assertRaisesRegex(Invalid, 'PROPOSAL_NOT_RESERVED'):
            self._prepare('sess_admitted', admitted_prop['task_id'])
        self.assertFalse(admitted_dir.exists())

        # Cross-proposal binding check rejects wrong proposal digest
        p_a = self._register_proposal('SYNTH-PREP-A', 4)
        p_b = self._register_proposal('SYNTH-PREP-B', 5)
        res_a = self._prepare('sess_prop_a', p_a['task_id'])
        meta_a = json.loads((Path(res_a['session_dir']) / 'session_bundle_meta.json').read_text(encoding='utf-8'))
        with self.assertRaisesRegex(R04PermitVerificationError, 'R05_PLAN_256BIT_PROPOSAL_BINDING_MISMATCH'):
            verify_plan_binds_proposal(
                meta_a['plan'],
                proposal_task_id=p_b['task_id'],
                proposal_canonical_digest=p_b['canonical_digest'],
                expected_plan_sha256=meta_a['manifest']['plan_sha256'],
                proposal_payload_sha256=p_b['payload_sha256'],
                require_full_256_binding=True,
            )

    def test_03_duplicate_session_and_untrusted_paths_rejected(self):
        prop = self._register_proposal('SYNTH-PREP-DUP', 6)
        res = self._prepare('sess_dup', prop['task_id'])
        meta_path = Path(res['session_dir']) / 'session_bundle_meta.json'
        orig_bytes = meta_path.read_bytes()

        # Duplicate session directory rejected; original file untouched
        with self.assertRaisesRegex(Invalid, 'SESSION_ALREADY_EXISTS_NO_RETRY'):
            self._prepare('sess_dup', prop['task_id'])
        self.assertEqual(meta_path.read_bytes(), orig_bytes)

        # Session directory outside trusted authority root rejected
        outside_dir = self.tmp / 'untrusted_outside' / 'sess_escape'
        outside_dir.parent.mkdir(parents=True, exist_ok=True)
        with self.assertRaisesRegex(Invalid, 'SESSION_DIR_OUTSIDE_TRUSTED_ROOT'):
            self._prepare('unused', prop['task_id'], session_dir=outside_dir)
        self.assertFalse(outside_dir.exists())

        # Tampered Anchor pin SHA-256 rejected
        bad_pin_dir = self.trusted_root / 'sess_bad_pin'
        with self.assertRaisesRegex(Invalid, 'TRUSTED_PIN_SHA256_MISMATCH'):
            self._prepare('sess_bad_pin', prop['task_id'], expected_pin_sha256='f' * 64)
        self.assertFalse(bad_pin_dir.exists())

        # Forbidden R04 candidate hash rejected
        r04_dir = self.trusted_root / 'sess_r04_forbidden'
        with self.assertRaisesRegex(Invalid, 'R04_CANDIDATE_HASH_FORBIDDEN_FOR_R05'):
            self._prepare(
                'sess_r04_forbidden',
                prop['task_id'],
                expected_candidate_manifest_sha256=FORBIDDEN_R04_CANDIDATE_SHA256,
            )
        self.assertFalse(r04_dir.exists())

        # Wrong candidate manifest SHA-256 rejected
        wrong_cand_dir = self.trusted_root / 'sess_wrong_cand'
        with self.assertRaisesRegex(Invalid, 'CANDIDATE_MANIFEST_SHA256_MISMATCH'):
            self._prepare(
                'sess_wrong_cand',
                prop['task_id'],
                expected_candidate_manifest_sha256='e' * 64,
            )
        self.assertFalse(wrong_cand_dir.exists())

    def test_04_r05_1_launch_gate_and_build_launch_config_compatibility(self):
        prop = self._register_proposal('SYNTH-PREP-GATE', 7)
        res = self._prepare('sess_gate_compat', prop['task_id'])
        sdir = Path(res['session_dir'])
        meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
        manifest = meta['manifest']
        plan = meta['plan']

        # Build R05ProvenanceLaunchGateConfig using REAL launch_operational_controller.build_launch_config()
        gate_cfg = build_launch_config(
            candidate_dir=R05_1_DIR,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            proposal_task_id=prop['task_id'],
            manifest=manifest,
            trusted_authority_root=self.trusted_root,
            trusted_pin_path=self.pin_path,
            expected_pin_sha256=self.pin_sha,
        )
        self.assertEqual(gate_cfg.expected_r05_candidate_sha256, PINNED_R05_1_MANIFEST_SHA256)
        self.assertEqual(gate_cfg.expected_anchor_sha256, self.anchor_sha)

        # Activate a synthetic fixture LIVE_BOUNDED permit on the prepared authority.db + anchor.db
        permit_id = 'PRM-SESSPREP000007'
        permit = {
            'mode': ulc.LIVE_BOUNDED_MODE,
            'permit_id': permit_id,
            'plan_sha256': manifest['plan_sha256'],
            'candidate_sha256': manifest['candidate_sha256'],
            'repository': OPERATIONAL_REPO,
            'repository_id': OPERATIONAL_REPO_ID,
            'authority_db_uuid': manifest['authority_db_uuid'],
            'session_id': manifest['session_id'],
            'controller_role_id': manifest['controller_role_id'],
            'watcher_role_id': manifest['watcher_role_id'],
            'issued_at': '2026-12-24T23:52:00Z',
            'confirmed_at': '2026-12-24T23:52:05Z',
            'expires_at': plan['expires_at'],
            'ceilings': dict(ulc.PROPOSED_CEILINGS),
            'consent_proof_sha256': _sha256_bytes(f'fixture:{permit_id}:{manifest["session_id"]}'.encode('utf-8')),
            'live_authorized': True,
        }
        anchor_path = sdir / 'anchor.db'
        anchor = ulc.IndependentAnchor(anchor_path)
        anchor.register(
            permit_id=permit_id,
            db_uuid=manifest['authority_db_uuid'],
            session_id=manifest['session_id'],
            plan_sha256=manifest['plan_sha256'],
            candidate_sha256=manifest['candidate_sha256'],
            status='ACTIVE',
            clock='2026-12-24T23:52:05Z',
        )
        auth_db = sdir / 'authority.db'
        conn = sqlite3.connect(str(auth_db))
        try:
            rec = json.loads(conn.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['permit'] = permit
            rec['status'] = 'ACTIVE'
            rec['clock'] = '2026-12-24T23:52:05Z'
            rec['leases'] = {
                'controller': {
                    'lease_id': str(uuid.uuid4()),
                    'role_id': manifest['controller_role_id'],
                    'pid': 1001,
                    'active': True,
                },
                'watcher': {
                    'lease_id': str(uuid.uuid4()),
                    'role_id': manifest['watcher_role_id'],
                    'pid': 1002,
                    'active': True,
                },
            }
            conn.execute('UPDATE meta SET record=? WHERE id=1;', (canonical(rec),))
            conn.commit()
        finally:
            conn.close()

        # Instantiate REAL R05.1 AuthorityStore and run REAL enforce_r05_provenance_launch_gate()
        store = ulc.AuthorityStore(manifest, plan, anchor=anchor)
        proof = enforce_r05_provenance_launch_gate(
            config=gate_cfg,
            authority_store=store,
            manifest=manifest,
            plan=plan,
            permit=permit,
            now_fn=lambda: '2026-12-24T23:52:10Z',
        )
        self.assertIsInstance(proof, R05LaunchGateProof)
        verify_launch_gate_proof(proof, snap=store.snapshot())

        rb = read_provenance_readonly(
            self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            task_id=prop['task_id'],
            expected_canonical_db_path=self.prov_db.resolve(),
        )
        self.assertEqual(rb['proposal']['state'], 'ADMITTED')
        self.assertEqual(rb['admission']['state'], 'HANDOFF_RESERVED')
        self.assertEqual(rb['handoff']['state'], 'EXECUTING')
        self.assertEqual(rb['handoff']['session_id'], manifest['session_id'])
        self.assertEqual(rb['handoff']['plan_sha256'], manifest['plan_sha256'])
        self.assertEqual(rb['handoff']['permit_id'], permit_id)
        self.assertEqual(rb['handoff']['candidate_sha256'], PINNED_R05_1_MANIFEST_SHA256)

    def test_05_cli_entrypoint_smoke(self):
        prop = self._register_proposal('SYNTH-PREP-CLI', 8)
        target = self.trusted_root / 'sess_cli_smoke'
        argv = [
            '--session-dir', str(target),
            '--proposal-task-id', prop['task_id'],
            '--expected-candidate-manifest-sha256', PINNED_R05_1_MANIFEST_SHA256,
            '--workspace-dir', str(self.ws_dir),
            '--candidate-dir', str(R05_1_DIR),
            '--trusted-authority-root', str(self.trusted_root),
            '--trusted-pin-path', str(self.pin_path),
            '--expected-pin-sha256', self.pin_sha,
        ]
        out_buf, err_buf = io.StringIO(), io.StringIO()
        with redirect_stdout(out_buf), redirect_stderr(err_buf):
            rc1 = prep_main(argv)
        self.assertEqual(rc1, 0, msg=err_buf.getvalue())
        payload = json.loads(out_buf.getvalue())
        self.assertEqual(payload['status'], 'READY_NO_DISPATCH')
        self.assertFalse(payload['live_authorized'])
        self.assertIsNone(payload['permit'])

        out2, err2 = io.StringIO(), io.StringIO()
        with redirect_stdout(out2), redirect_stderr(err2):
            rc2 = prep_main(argv)
        self.assertEqual(rc2, 2)
        self.assertIn('SESSION_ALREADY_EXISTS_NO_RETRY', err2.getvalue())

    def test_06_offline_guard_enforced(self):
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            socket.create_connection(('api.github.com', 443), timeout=1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
