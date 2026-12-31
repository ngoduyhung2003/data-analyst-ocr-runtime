"""Task A & Task C Acceptance Tests: Independent Trust Config + Actual `run_operational_controller()` Entrypoint.

Exercises the ACTUAL `final_runtime_entrypoints.run_operational_controller()` function in isolated
offline tests using instrumented boundaries (`fixture_issuance_fn`, `ScriptedWire`, instrumented
`process_inspector`/`parent_inspector`/`lock_prober`). Zero real GitHub, AgentAPI, OneDrive, or network calls.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
for _p in (str(HERE / 'offline_test_guard'), str(HERE)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(HERE)

import launch_operational_controller as loc
import unified_live_candidate as ulc
from final_runtime_entrypoints import READY_FILE, _admit_ready_role_once, run_operational_controller
from live_boundary_contract import AttemptJournal, ScriptedWire
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    _OWNER_CONSOLE_CAPABILITY,
    record_owner_console_consent_issuance,
)
from owner_permit_issuer import build_live_bounded_challenge, verify_live_bounded_consent
from plan_protocol import Invalid
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest
from provenance_store_v3 import ProvenanceStoreV3
from r04_live_permit_verifier import compute_proposal_plan_binding_256
from r05_provenance_launch_gate import R05ProvenanceLaunchGateConfig
from test_ready_lifecycle_hardening_r01 import T0, T1, _setup_ready_fixture

EVIDENCE_OUT = HERE / 'ACTUAL_ENTRYPOINT_ACCEPTANCE_EVIDENCE.json'


def _make_observing_scripted_wire(prov_db: Path, task_id: str) -> tuple[ScriptedWire, dict]:
    """Return an exact `ScriptedWire` instance (preserving `type(wire) is ScriptedWire`)
    whose `send` method records calls and captures `provenance.db` on the first dispatch.
    """
    wire = ScriptedWire([])
    obs: dict = {'call_count': 0, 'provenance_snapshot_at_first_call': None}

    def _obs_send(*args, **kwargs):
        obs['call_count'] += 1
        if obs['call_count'] == 1:
            c = sqlite3.connect(f'file:{prov_db.as_posix()}?mode=ro', uri=True)
            try:
                c.row_factory = sqlite3.Row
                c.execute('PRAGMA query_only = ON;')
                p = dict(c.execute('SELECT state FROM proposals WHERE task_id=?;', (task_id,)).fetchone())
                a = dict(c.execute('SELECT state, permit_id FROM admissions WHERE task_id=?;', (task_id,)).fetchone())
                h = dict(c.execute('SELECT state, permit_id FROM handoff_sessions WHERE task_id=?;', (task_id,)).fetchone())
                obs['provenance_snapshot_at_first_call'] = {'proposal': p, 'admission': a, 'handoff': h}
            finally:
                c.close()
        raise Invalid('MOCKED_DISPATCH_BOUNDARY_REACHED_STOP')

    wire.exchange = _obs_send  # type: ignore[method-assign]
    return wire, obs


class TestR05ActualEntrypointAndTrustConfig(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))

    def _prepare_entrypoint_env(self, tmp: str, *, task_id: str, register_proposal: bool = True):
        tdir, ws, sdir, plan, manifest, store, anchor_path, pdir, pins, env, parent_insp = _setup_ready_fixture(tmp)
        prop_obj = {
            'task_id': task_id, 'operation': 'echo_ping', 'synthetic': True,
            'live_authorized': False, 'dispatch_authorized': False, 'expires_at': '2030-01-01T00:00:00Z',
        }
        prop_raw = json.dumps(prop_obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
        prop_sha = hashlib.sha256(prop_raw).hexdigest()
        prop_cdig = canonical_digest(prop_obj)
        b256 = compute_proposal_plan_binding_256(task_id, prop_cdig, prop_sha)
        tag = b256[:16].upper()
        plan['plan_id'] = f'AB84D-LIVE-{tag}'
        plan['steps'][0]['task_id'] = f'AB7-AB84D-LIVE-{tag}-A'
        plan['steps'][0]['nonce'] = b256[0:32]
        plan['steps'][1]['task_id'] = f'AB7-AB84D-LIVE-{tag}-B'
        plan['steps'][1]['nonce'] = b256[32:64]

        (sdir / 'authority.db').unlink()
        (sdir / 'anchor.db').unlink()
        manifest = ulc.build_session_manifest(
            session_id=manifest['session_id'],
            workspace_path=ws,
            authority_db_path=sdir / 'authority.db',
            authority_db_uuid=manifest['authority_db_uuid'],
            plan=plan,
            candidate_sha256=manifest['candidate_sha256'],
            controller_role_id=manifest['controller_role_id'],
            watcher_role_id=manifest['watcher_role_id'],
        )
        anc = ulc.IndependentAnchor.create(anchor_path)
        store = ulc.AuthorityStore.initialize(manifest, plan, T0, anchor=anc)
        jpath = sdir / 'journal.db'
        AttemptJournal(jpath, manifest['plan_sha256'], plan['expires_at'], create=True)

        # Prepare Watcher READY admission & receipt (different PID != os.getpid())
        fake_watcher_pid = os.getpid() + 10000
        with mock.patch('os.getpid', return_value=fake_watcher_pid):
            w_lease = ulc.LiveRoleLease(
                ulc.canonical_role_lock_path(store.workspace, 'watcher'),
                'watcher', manifest['session_id'], manifest['authority_db_uuid'], store,
            )
            _admit_ready_role_once(
                store, role='watcher', attempt_id=str(uuid.uuid4()),
                pid=fake_watcher_pid, lease_id=w_lease.lease_id, nonce='w' * 32, now=T1,
            )
            w_lease.acquire()
        watcher_ready = {
            'session_id': manifest['session_id'],
            'authority_db_uuid': manifest['authority_db_uuid'],
            'role': 'watcher',
            'role_id': manifest['watcher_role_id'],
            'lease_id': w_lease.lease_id,
            'pid': fake_watcher_pid,
            'creation_time_100ns': 999888,
            'executable_path': sys.executable,
            'observed_at': T1,
            'sidecar_id': pins.expected_sidecar_id,
            'project_uuid': pins.expected_project_uuid,
            'entrypoint_path': pins.expected_entrypoint_path,
            'entrypoint_sha256': pins.expected_entrypoint_sha256,
            'session_dir': str(sdir),
            'workspace_path': str(ws),
            'exact_grants': list(pins.expected_grants),
            'parent_pid': os.getppid(),
        }
        (sdir / READY_FILE).write_text(json.dumps(watcher_ready), encoding='utf-8')

        prov_dir = tdir / 'provenance'
        prov_dir.mkdir(exist_ok=True)
        v3_init = ProvenanceStoreV3.initialize(prov_dir / 'provenance.db', prov_dir / 'PROVENANCE_ANCHOR.json')
        v3 = ProvenanceStoreV3(prov_dir / 'PROVENANCE_ANCHOR.json', expected_anchor_sha256=v3_init['anchor_sha256'])
        if register_proposal:
            v3.register_proposal(
                task_id=task_id, repository_id=PROPOSAL_REPO_ID, issue_id=989001, issue_number=891,
                payload_sha256=prop_sha, canonical_digest=prop_cdig, expires_at='2030-01-01T00:00:00Z',
            )

        cutover = RuntimeCutoverEvidence(
            session_id=manifest['session_id'],
            candidate_sha256=manifest['candidate_sha256'],
            legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
            cutover_lock_gate_sha256='0' * 64,
            verified_at=T1,
        )

        def fixture_issuance(st, mf, pl, pev, ppins, cev):
            ch = build_live_bounded_challenge(
                permit_id='PRM-ENTPT000000001', manifest=mf, plan=pl, issued_at=T1, challenge_ttl_seconds=120,
            )
            fg_ok = {'same_account': True, 'interactive': True, 'owner_account_id': 'OwnerUser'}
            with mock.patch('unified_live_candidate.verify_windows_interactive_console', return_value=fg_ok):
                perm = verify_live_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'], manifest=mf, plan=pl,
                    now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                    account_checker=lambda: fg_ok, allow_live_issuance=True,
                )
            seal = record_owner_console_consent_issuance(
                _capability=_OWNER_CONSOLE_CAPABILITY, anchor=st.anchor, permit=perm,
                owner_account_id='OwnerUser', console_session_id=1, platform_evidence=pev,
                cutover_evidence=cev, watcher_lease_evidence_sha256='d' * 64,
            )
            bun = OperationalAuthorityBundle(
                session_id=mf['session_id'], authority_db_uuid=mf['authority_db_uuid'],
                plan_sha256=mf['plan_sha256'], candidate_sha256=mf['candidate_sha256'],
                platform_evidence=pev, platform_pins=ppins, cutover_evidence=cev,
                consent_issuance_seal=seal,
            )
            st.activate_permit(perm, T1, allow_rehearsal=False, authority_bundle=bun)
            return perm, bun

        proc_insp = lambda pid: {
            'inspection_verified': True, 'alive': True,
            'creation_time_100ns': 999888, 'executable_path': sys.executable,
        }
        gate_cfg = R05ProvenanceLaunchGateConfig(
            proposal_task_id=task_id,
            provenance_anchor_path=prov_dir / 'PROVENANCE_ANCHOR.json',
            expected_anchor_sha256=v3_init['anchor_sha256'],
            expected_canonical_db_path=prov_dir / 'provenance.db',
            trusted_authority_db_root=tdir,
            expected_r05_candidate_sha256=manifest['candidate_sha256'],
        )
        return {
            'tdir': tdir, 'sdir': sdir, 'ws': ws, 'plan': plan, 'manifest': manifest,
            'store': store, 'anchor_path': anchor_path, 'jpath': jpath, 'pdir': pdir,
            'pins': pins, 'cutover': cutover, 'w_lease': w_lease, 'prov_db': prov_dir / 'provenance.db',
            'fixture_issuance': fixture_issuance, 'proc_insp': proc_insp, 'parent_insp': parent_insp,
            'gate_cfg': gate_cfg,
        }

    def test_01_actual_entrypoint_gate_failure_causes_zero_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self._prepare_entrypoint_env(tmp, task_id='SYNTH-UNREG-ENTPT', register_proposal=False)
            wire, obs = _make_observing_scripted_wire(env['prov_db'], 'SYNTH-UNREG-ENTPT')
            try:
                with self.assertRaises(Invalid) as cm:
                    run_operational_controller(
                        session_dir=env['sdir'], manifest=env['manifest'], plan=env['plan'],
                        anchor_path=env['anchor_path'], journal_path=env['jpath'], project_dir=env['pdir'],
                        token='github_pat_' + 'T' * 30, expected_owner_account='OwnerUser',
                        platform_pins=env['pins'], cutover_evidence=env['cutover'],
                        permit_id='PRM-ENTPT000000001', provenance_gate_config=env['gate_cfg'],
                        now_fn=lambda: T1, wire_override=wire, fixture_issuance_fn=env['fixture_issuance'],
                        process_inspector=env['proc_insp'], parent_inspector=env['parent_insp'],
                        lock_prober=lambda _p: 'BUSY',
                    )
                self.assertIn('R05_GATE_PROPOSAL_NOT_REGISTERED', str(cm.exception))
                self.assertEqual(obs['call_count'], 0)
                self.assertEqual(env['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            finally:
                env['w_lease'].release()

    def test_02_actual_entrypoint_valid_gate_reaches_mocked_dispatch_after_durable_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            task_id = 'SYNTH-VALID-ENTPT-001'
            env = self._prepare_entrypoint_env(tmp, task_id=task_id, register_proposal=True)
            wire, obs = _make_observing_scripted_wire(env['prov_db'], task_id)
            try:
                with self.assertRaises(Invalid) as cm:
                    run_operational_controller(
                        session_dir=env['sdir'], manifest=env['manifest'], plan=env['plan'],
                        anchor_path=env['anchor_path'], journal_path=env['jpath'], project_dir=env['pdir'],
                        token='github_pat_' + 'T' * 30, expected_owner_account='OwnerUser',
                        platform_pins=env['pins'], cutover_evidence=env['cutover'],
                        permit_id='PRM-ENTPT000000001', provenance_gate_config=env['gate_cfg'],
                        now_fn=lambda: T1, wire_override=wire, fixture_issuance_fn=env['fixture_issuance'],
                        process_inspector=env['proc_insp'], parent_inspector=env['parent_insp'],
                        lock_prober=lambda _p: 'BUSY',
                    )
                self.assertIn('HTTP_UNCERTAIN_NO_RETRY:Invalid', str(cm.exception))
                self.assertEqual(obs['call_count'], 1)
                snap = obs['provenance_snapshot_at_first_call']
                self.assertIsNotNone(snap)
                self.assertEqual(snap['proposal']['state'], 'ADMITTED')
                self.assertEqual(snap['admission']['state'], 'HANDOFF_RESERVED')
                self.assertEqual(snap['handoff']['state'], 'EXECUTING')
                self.assertEqual(snap['admission']['permit_id'], 'PRM-ENTPT000000001')
                self.assertEqual(snap['handoff']['permit_id'], 'PRM-ENTPT000000001')
                EVIDENCE_OUT.write_text(
                    json.dumps(
                        {
                            'actual_entrypoint': 'final_runtime_entrypoints.run_operational_controller',
                            'gate_failure_dispatches': 0,
                            'valid_gate_reached_mocked_dispatch': True,
                            'provenance_durable_before_first_wire_call': snap,
                        },
                        indent=2,
                        sort_keys=True,
                    )
                    + '\n',
                    encoding='utf-8',
                )
            finally:
                env['w_lease'].release()

    def test_03_actual_entrypoint_crash_during_gate_halts_zero_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            task_id = 'SYNTH-CRASH-ENTPT-001'
            env = self._prepare_entrypoint_env(tmp, task_id=task_id, register_proposal=True)
            wire, obs = _make_observing_scripted_wire(env['prov_db'], task_id)
            try:
                with self.assertRaises(RuntimeError) as cm:
                    run_operational_controller(
                        session_dir=env['sdir'], manifest=env['manifest'], plan=env['plan'],
                        anchor_path=env['anchor_path'], journal_path=env['jpath'], project_dir=env['pdir'],
                        token='github_pat_' + 'T' * 30, expected_owner_account='OwnerUser',
                        platform_pins=env['pins'], cutover_evidence=env['cutover'],
                        permit_id='PRM-ENTPT000000001', provenance_gate_config=env['gate_cfg'],
                        now_fn=lambda: T1, wire_override=wire, fixture_issuance_fn=env['fixture_issuance'],
                        process_inspector=env['proc_insp'], parent_inspector=env['parent_insp'],
                        lock_prober=lambda _p: 'BUSY', _gate_fault='CRASH_AFTER_ADMISSION_BEFORE_HANDOFF',
                    )
                self.assertIn('INJECTED_CRASH_AFTER_ADMISSION_BEFORE_HANDOFF', str(cm.exception))
                self.assertEqual(obs['call_count'], 0)
                self.assertEqual(env['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            finally:
                env['w_lease'].release()

    def test_04_task_a_independent_trust_config_rejects_tampered_pin_and_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cand_dir = root / 'cand'
            cand_dir.mkdir()
            (cand_dir / 'alpha.py').write_text('x = 1\n', encoding='utf-8')
            alpha_sha = hashlib.sha256((cand_dir / 'alpha.py').read_bytes()).hexdigest()
            (cand_dir / 'SHA256SUMS.txt').write_text(f'{alpha_sha}  alpha.py\n', encoding='utf-8', newline='\n')
            mf_sha = hashlib.sha256((cand_dir / 'SHA256SUMS.txt').read_bytes()).hexdigest()

            prov_dir = root / 'prov'
            prov_dir.mkdir()
            v3_init = ProvenanceStoreV3.initialize(prov_dir / 'provenance.db', prov_dir / 'PROVENANCE_ANCHOR.json')
            pin_path = prov_dir / 'TRUSTED_ANCHOR_PIN.json'
            pin_path.write_text(
                json.dumps(
                    {
                        'accepted_anchor_sha256': v3_init['anchor_sha256'],
                        'accepted_database_uuid': v3_init['provenance_db_uuid'],
                        'canonical_anchor_path': str(prov_dir / 'PROVENANCE_ANCHOR.json'),
                        'canonical_db_path': str(prov_dir / 'provenance.db'),
                    },
                    indent=2,
                    sort_keys=True,
                )
                + '\n',
                encoding='utf-8',
            )
            pin_sha = hashlib.sha256(pin_path.read_bytes()).hexdigest()
            trusted_root = root / 'trusted_sessions'
            trusted_root.mkdir()

            # Valid independent trust config succeeds
            cfg = loc.build_launch_config(
                candidate_dir=cand_dir,
                expected_candidate_manifest_sha256=mf_sha,
                proposal_task_id='SYNTH-TRUST-001',
                manifest={'candidate_sha256': mf_sha},
                trusted_authority_root=trusted_root,
                trusted_pin_path=pin_path,
                expected_pin_sha256=pin_sha,
            )
            self.assertEqual(cfg.expected_r05_candidate_sha256, mf_sha)
            self.assertEqual(cfg.trusted_authority_db_root, trusted_root.resolve())

            # Wrong pinned TRUSTED_ANCHOR_PIN.json hash -> REJECTED
            with self.assertRaises(Invalid) as cm1:
                loc.build_launch_config(
                    candidate_dir=cand_dir, expected_candidate_manifest_sha256=mf_sha,
                    proposal_task_id='SYNTH-TRUST-001', manifest={'candidate_sha256': mf_sha},
                    trusted_authority_root=trusted_root, trusted_pin_path=pin_path,
                    expected_pin_sha256='0' * 64,
                )
            self.assertIn('TRUSTED_PIN_SHA256_MISMATCH', str(cm1.exception))

            # Manifest candidate_sha256 differs from independently pinned manifest SHA-256 -> REJECTED
            with self.assertRaises(Invalid) as cm2:
                loc.build_launch_config(
                    candidate_dir=cand_dir, expected_candidate_manifest_sha256=mf_sha,
                    proposal_task_id='SYNTH-TRUST-001', manifest={'candidate_sha256': '1' * 64},
                    trusted_authority_root=trusted_root, trusted_pin_path=pin_path,
                    expected_pin_sha256=pin_sha,
                )
            self.assertIn('SESSION_MANIFEST_CANDIDATE_SHA256_MISMATCH', str(cm2.exception))

            # Tampered extracted file -> REJECTED
            (cand_dir / 'alpha.py').write_text('x = 2\n', encoding='utf-8')
            with self.assertRaises(Invalid) as cm3:
                loc.build_launch_config(
                    candidate_dir=cand_dir, expected_candidate_manifest_sha256=mf_sha,
                    proposal_task_id='SYNTH-TRUST-001', manifest={'candidate_sha256': mf_sha},
                    trusted_authority_root=trusted_root, trusted_pin_path=pin_path,
                    expected_pin_sha256=pin_sha,
                )
            self.assertIn('CANDIDATE_FILE_HASH_MISMATCH:alpha.py', str(cm3.exception))


if __name__ == '__main__':
    unittest.main(verbosity=2)
