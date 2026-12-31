"""Adversarial Remediation Test Suite (PERMIT-V3-01, PERMIT-V3-02, PERMIT-V3-03) for R01.1."""
from __future__ import annotations

import hashlib
import json
import shutil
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

from admission_gate import SyntheticMockOwnerVerifier
from producer_v3_bridge import ProducerBridgeError, ProducerV3Bridge
from proposal_registry import PROPOSAL_REPO_ID
from provenance_store_v3 import ProvenanceStoreV3
from r04_live_permit_verifier import (
    OPERATIONAL_REPO,
    OPERATIONAL_REPO_ID,
    compute_proposal_plan_tag,
    compute_r04_plan_sha256,
)


class _FixedClock:
    def __init__(self, ts: str = '2026-12-24T23:20:00Z'):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _make_proposal_body(task_id: str, expires_at: str = '2026-12-31T23:59:59Z') -> bytes:
    return json.dumps(
        {
            'task_id': task_id,
            'operation': 'echo_ping',
            'synthetic': True,
            'live_authorized': False,
            'dispatch_authorized': False,
            'expires_at': expires_at,
        },
        sort_keys=True,
        separators=(',', ':'),
    ).encode('utf-8')


def _make_r04_plan(proposal_task_id: str, proposal_canonical_digest: str, cand_sha: str) -> tuple[dict, str]:
    tag = compute_proposal_plan_tag(proposal_task_id, proposal_canonical_digest)
    plan = {
        'version': 1,
        'mode': 'LIVE_PROPOSAL_NOT_AUTHORIZED',
        'plan_id': f'AB84D-LIVE-{tag}',
        'repository': OPERATIONAL_REPO,
        'repository_id': OPERATIONAL_REPO_ID,
        'candidate_sha256': cand_sha,
        'created_at': '2026-12-24T23:10:00Z',
        'expires_at': '2026-12-24T23:50:00Z',
        'steps': [
            {'step': 'A', 'task_id': f'AB7-AB84D-LIVE-{tag}-A', 'nonce': 'a' * 32, 'task_type': 'echo_ping', 'after': 'START'},
            {'step': 'B', 'task_id': f'AB7-AB84D-LIVE-{tag}-B', 'nonce': 'b' * 32, 'task_type': 'echo_ping', 'after': 'A_VERIFIED_AND_RELEASED'},
        ],
    }
    return plan, compute_r04_plan_sha256(plan)


def _make_active_r04(
    root: Path,
    *,
    permit_id: str,
    session_id: str,
    db_uuid: str,
    plan_sha: str,
    cand_sha: str,
    issued_at: str = '2026-12-24T23:15:00Z',
    confirmed_at: str = '2026-12-24T23:18:00Z',
    expires_at: str = '2026-12-24T23:50:00Z',
    status: str = 'ACTIVE',
    repository: str = OPERATIONAL_REPO,
    ctrl_role: str | None = None,
    watch_role: str | None = None,
    ceilings: dict | None = None,
) -> tuple[Path, dict]:
    ws = root / f'ws_{session_id[:8]}'
    ws.mkdir(parents=True, exist_ok=True)
    permit = {
        'mode': 'LIVE_BOUNDED',
        'permit_id': permit_id,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'repository': repository,
        'repository_id': OPERATIONAL_REPO_ID,
        'authority_db_uuid': db_uuid,
        'session_id': session_id,
        'controller_role_id': ctrl_role or str(uuid.uuid4()),
        'watcher_role_id': watch_role or str(uuid.uuid4()),
        'issued_at': issued_at,
        'confirmed_at': confirmed_at,
        'expires_at': expires_at,
        'ceilings': ceilings if ceilings is not None else {'github_get': 32, 'issue_post': 2, 'comment_post': 2, 'agentapi_dispatch': 2},
        'consent_proof_sha256': _sha256_bytes(f'consent:{permit_id}:{session_id}'.encode('utf-8')),
        'live_authorized': True,
    }
    rec = {
        'session_id': session_id,
        'db_uuid': db_uuid,
        'plan_sha256': plan_sha,
        'candidate_sha256': cand_sha,
        'status': status,
        'active_reservation': None,
        'workspace_path': str(ws),
        'permit': permit,
        'steps': [{'step': 'A', 'phase': 'NEW'}, {'step': 'B', 'phase': 'NEW'}],
        'history': [],
    }
    auth_db = ws / 'authority.db'
    c = sqlite3.connect(str(auth_db))
    try:
        c.execute('CREATE TABLE meta (id INTEGER PRIMARY KEY, record TEXT NOT NULL);')
        c.execute('INSERT INTO meta (id, record) VALUES (1, ?);', (json.dumps(rec),))
        c.commit()
    finally:
        c.close()
    return auth_db, permit


class TestPermitRemediationR011(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_prm_r01_1_'))
        self.clock = _FixedClock('2026-12-24T23:20:00Z')
        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        info = ProvenanceStoreV3.initialize(self.prov_db, self.anchor_path, trusted_clock=self.clock)
        self.anchor_sha = info['anchor_sha256']
        self.store = ProvenanceStoreV3(self.anchor_path, expected_anchor_sha256=self.anchor_sha, trusted_clock=self.clock)
        self.bridge = ProducerV3Bridge(
            store=self.store,
            anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            authority_verifier=SyntheticMockOwnerVerifier(b'UNUSED_KEY_32BYTES_FOR_SYNTHETIC'),
            trusted_clock=self.clock,
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # FINDING PERMIT-V3-01: Cross-proposal Permit substitution MUST fail closed
    def test_01_permit_v3_01_cross_proposal_substitution_rejected(self):
        prop_a = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID, issue_id=99001, issue_number=701,
            body_bytes=_make_proposal_body('SYNTH-PROP-A-001'),
        )
        prop_b = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID, issue_id=99002, issue_number=702,
            body_bytes=_make_proposal_body('SYNTH-PROP-B-002'),
        )
        cand_sha = _sha256_bytes(b'cand-a')
        plan_a, plan_a_sha = _make_r04_plan(prop_a['task_id'], prop_a['canonical_digest'], cand_sha)
        auth_a, permit_a = _make_active_r04(
            self.tmp, permit_id='PRM-PROPA000000001', session_id=str(uuid.uuid4()),
            db_uuid=str(uuid.uuid4()), plan_sha=plan_a_sha, cand_sha=cand_sha,
        )

        # Attack 1: Substitute Proposal A's valid Permit+Plan to admit Proposal B -> REJECTED!
        with self.assertRaises(ProducerBridgeError) as cm1:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=prop_b['task_id'],
                authority_db_path=auth_a,
                permit_evidence=permit_a,
                plan_obj=plan_a,
            )
        self.assertIn('R04_PLAN_PROPOSAL_BINDING_MISMATCH', str(cm1.exception))

        # Attack 2: Forge plan_obj with Proposal B's tag while reusing Proposal A's Permit -> DIGEST MISMATCH!
        plan_b, _ = _make_r04_plan(prop_b['task_id'], prop_b['canonical_digest'], cand_sha)
        with self.assertRaises(ProducerBridgeError) as cm2:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=prop_b['task_id'],
                authority_db_path=auth_a,
                permit_evidence=permit_a,
                plan_obj=plan_b,
            )
        self.assertIn('R04_PLAN_DIGEST_MISMATCH', str(cm2.exception))

        # Valid admission for Proposal A succeeds
        ok = self.bridge.admit_and_reserve_with_r04_live_permit(
            task_id=prop_a['task_id'],
            authority_db_path=auth_a,
            permit_evidence=permit_a,
            plan_obj=plan_a,
        )
        self.assertEqual(ok['handoff']['state'], 'HANDOFF_RESERVED')

    # FINDING PERMIT-V3-02: Crash after admission -> recovery CANNOT substitute any binding
    def test_02_permit_v3_02_recovery_binding_substitution_rejected(self):
        prop = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID, issue_id=99010, issue_number=710,
            body_bytes=_make_proposal_body('SYNTH-RECOV-001'),
        )
        cand_sha = _sha256_bytes(b'cand-recov')
        plan, plan_sha = _make_r04_plan(prop['task_id'], prop['canonical_digest'], cand_sha)
        orig_sess = str(uuid.uuid4())
        orig_uuid = str(uuid.uuid4())
        auth_db, permit = _make_active_r04(
            self.tmp, permit_id='PRM-RECOV000000001', session_id=orig_sess,
            db_uuid=orig_uuid, plan_sha=plan_sha, cand_sha=cand_sha,
        )

        # Crash right after admission persisted
        with self.assertRaises(RuntimeError):
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=prop['task_id'], authority_db_path=auth_db,
                permit_evidence=permit, plan_obj=plan, _fault_after_admission=True,
            )

        # Attack 1: Raw reserve_handoff() with substituted session_id is FORBIDDEN
        with self.assertRaises(ProducerBridgeError) as cm_raw:
            self.bridge.reserve_handoff(
                task_id=prop['task_id'], session_id=str(uuid.uuid4()), permit_id='PRM-RECOV000000001',
                execution_mode='R04_LIVE_BOUNDED', plan_sha256='0' * 64,
                candidate_sha256='1' * 64, authority_db_uuid=str(uuid.uuid4()),
            )
        self.assertIn('RAW_RESERVE_HANDOFF_FORBIDDEN_FOR_R04_LIVE', str(cm_raw.exception))

        # Attack 2: recover_handoff_from_r04_authority() with substituted session/plan/candidate/db_uuid -> REJECTED!
        for field, bad_val in (
            ('expected_session_id', str(uuid.uuid4())),
            ('expected_authority_db_uuid', str(uuid.uuid4())),
            ('expected_plan_sha256', '0' * 64),
            ('expected_candidate_sha256', '1' * 64),
        ):
            with self.assertRaises(ProducerBridgeError) as cm_sub:
                self.bridge.recover_handoff_from_r04_authority(
                    task_id=prop['task_id'], authority_db_path=auth_db,
                    permit_evidence=permit, plan_obj=plan, **{field: bad_val},
                )
            self.assertIn('R04_RECOVERY_BINDING_SUBSTITUTION_REJECTED', str(cm_sub.exception))

        # Attack 3: Different authority.db with a different permit_id -> REJECTED!
        alt_auth, alt_permit = _make_active_r04(
            self.tmp, permit_id='PRM-ALTPERM0000002', session_id=str(uuid.uuid4()),
            db_uuid=str(uuid.uuid4()), plan_sha=plan_sha, cand_sha=cand_sha,
        )
        with self.assertRaises(ProducerBridgeError) as cm_alt:
            self.bridge.recover_handoff_from_r04_authority(
                task_id=prop['task_id'], authority_db_path=alt_auth,
                permit_evidence=alt_permit, plan_obj=plan,
            )
        self.assertIn('R04_PERMIT_ID_BINDING_MISMATCH', str(cm_alt.exception))

        # Legitimate recovery succeeds with exact original verified bindings
        h = self.bridge.recover_handoff_from_r04_authority(
            task_id=prop['task_id'], authority_db_path=auth_db,
            permit_evidence=permit, plan_obj=plan,
        )
        self.assertEqual(h['state'], 'HANDOFF_RESERVED')
        self.assertEqual(h['session_id'], orig_sess)

    # FINDING PERMIT-V3-03: Complete temporal contract
    def test_03_permit_v3_03_temporal_contract_enforced(self):
        cases = [
            ('future_issued', '2026-12-24T23:25:00Z', '2026-12-24T23:26:00Z', '2026-12-24T23:50:00Z', 'R04_PERMIT_FUTURE_ISSUED'),
            ('future_confirmed', '2026-12-24T23:15:00Z', '2026-12-24T23:21:00Z', '2026-12-24T23:50:00Z', 'R04_PERMIT_FUTURE_CONFIRMED'),
            ('issued_after_confirmed', '2026-12-24T23:19:00Z', '2026-12-24T23:18:00Z', '2026-12-24T23:50:00Z', 'R04_PERMIT_ISSUED_AFTER_CONFIRMED'),
            ('exact_expiry_boundary', '2026-12-24T23:10:00Z', '2026-12-24T23:15:00Z', '2026-12-24T23:20:00Z', 'R04_PERMIT_EXPIRED'),
        ]
        for idx, (label, iss, conf, exp, err) in enumerate(cases, 1):
            prop = self.bridge.register_proposal(
                repository_id=PROPOSAL_REPO_ID, issue_id=99100 + idx, issue_number=720 + idx,
                body_bytes=_make_proposal_body(f'SYNTH-TIME-{idx:03d}'),
            )
            cand_sha = _sha256_bytes(f'cand-{label}'.encode('utf-8'))
            plan, plan_sha = _make_r04_plan(prop['task_id'], prop['canonical_digest'], cand_sha)
            auth_db, permit = _make_active_r04(
                self.tmp, permit_id=f'PRM-TIME0000000{idx:03d}', session_id=str(uuid.uuid4()),
                db_uuid=str(uuid.uuid4()), plan_sha=plan_sha, cand_sha=cand_sha,
                issued_at=iss, confirmed_at=conf, expires_at=exp,
            )
            with self.assertRaises(ProducerBridgeError) as cm:
                self.bridge.admit_and_reserve_with_r04_live_permit(
                    task_id=prop['task_id'], authority_db_path=auth_db,
                    permit_evidence=permit, plan_obj=plan,
                )
            self.assertIn(err, str(cm.exception), f'Failed case {label}')

        # Exact valid boundary: issued_at == confirmed_at == now_utc < expires_at -> ACCEPTED
        prop_ok = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID, issue_id=99199, issue_number=799,
            body_bytes=_make_proposal_body('SYNTH-TIME-VALID-001'),
        )
        cand_ok = _sha256_bytes(b'cand-ok')
        plan_ok, plan_ok_sha = _make_r04_plan(prop_ok['task_id'], prop_ok['canonical_digest'], cand_ok)
        auth_ok, permit_ok = _make_active_r04(
            self.tmp, permit_id='PRM-TIMEVALID00001', session_id=str(uuid.uuid4()),
            db_uuid=str(uuid.uuid4()), plan_sha=plan_ok_sha, cand_sha=cand_ok,
            issued_at='2026-12-24T23:20:00Z', confirmed_at='2026-12-24T23:20:00Z', expires_at='2026-12-24T23:20:01Z',
        )
        res = self.bridge.admit_and_reserve_with_r04_live_permit(
            task_id=prop_ok['task_id'], authority_db_path=auth_ok,
            permit_evidence=permit_ok, plan_obj=plan_ok,
        )
        self.assertEqual(res['handoff']['state'], 'HANDOFF_RESERVED')

    # Additional contract checks: repo, role collision, ceilings, trusted root containment
    def test_04_additional_r04_contract_checks(self):
        prop = self.bridge.register_proposal(
            repository_id=PROPOSAL_REPO_ID, issue_id=99201, issue_number=801,
            body_bytes=_make_proposal_body('SYNTH-CONTRACT-001'),
        )
        cand_sha = _sha256_bytes(b'cand-contract')
        plan, plan_sha = _make_r04_plan(prop['task_id'], prop['canonical_digest'], cand_sha)

        # Colliding role UUIDs
        same_role = str(uuid.uuid4())
        auth1, perm1 = _make_active_r04(
            self.tmp, permit_id='PRM-ROLECOL0000001', session_id=str(uuid.uuid4()),
            db_uuid=str(uuid.uuid4()), plan_sha=plan_sha, cand_sha=cand_sha,
            ctrl_role=same_role, watch_role=same_role,
        )
        with self.assertRaises(ProducerBridgeError) as cm1:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=prop['task_id'], authority_db_path=auth1, permit_evidence=perm1, plan_obj=plan,
            )
        self.assertIn('R04_PERMIT_ROLE_IDS_COLLIDE', str(cm1.exception))

        # Exceeded ceiling (issue_post = 3 > 2)
        auth2, perm2 = _make_active_r04(
            self.tmp, permit_id='PRM-CEILBAD0000001', session_id=str(uuid.uuid4()),
            db_uuid=str(uuid.uuid4()), plan_sha=plan_sha, cand_sha=cand_sha,
            ceilings={'github_get': 32, 'issue_post': 3, 'comment_post': 2, 'agentapi_dispatch': 2},
        )
        with self.assertRaises(ProducerBridgeError) as cm2:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=prop['task_id'], authority_db_path=auth2, permit_evidence=perm2, plan_obj=plan,
            )
        self.assertIn('R04_PERMIT_CEILING_EXCEEDED:issue_post', str(cm2.exception))

        # Outside trusted_authority_db_root
        trusted_root = self.tmp / 'trusted_only'
        trusted_root.mkdir()
        auth3, perm3 = _make_active_r04(
            self.tmp, permit_id='PRM-ROOTBAD0000001', session_id=str(uuid.uuid4()),
            db_uuid=str(uuid.uuid4()), plan_sha=plan_sha, cand_sha=cand_sha,
        )
        with self.assertRaises(ProducerBridgeError) as cm3:
            self.bridge.admit_and_reserve_with_r04_live_permit(
                task_id=prop['task_id'], authority_db_path=auth3, permit_evidence=perm3, plan_obj=plan,
                trusted_authority_db_root=trusted_root,
            )
        self.assertIn('R04_AUTHORITY_DB_OUTSIDE_TRUSTED_ROOT', str(cm3.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
