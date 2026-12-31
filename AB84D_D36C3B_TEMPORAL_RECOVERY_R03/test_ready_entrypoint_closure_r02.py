"""Targeted tests for AB84D-D36C3B-READY-ENTRYPOINT-CLOSURE-01 (RA-E01/02/03):
- RA-E01: Actual observed OS/metadata/disk-hash evidence acquisition (never copies pins)
- RA-E02: Verified fresh evidence propagation to OperationalHTTPSWire & OperationalDispatchAdapter
- RA-E03: Dedicated 2-process READY-only execution (`run_ready_only_controller` + `run_ready_only_watcher`)
  with ZERO permit issuance, ZERO HTTP, ZERO dispatch, ZERO AgentAPI, terminal ABANDONED,
  and both physical locks FREE after exit.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from final_runtime_entrypoints import run_ready_only_controller
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    record_fixture_only_consent_issuance,
    refresh_authority_bundle,
)
from operational_dispatch import FixtureBoundedDispatchAdapter
from plan_protocol import Invalid
from platform_host_attestation import (
    COOPERATIVE_OS_PILOT_POLICY,
    IndependentPlatformPins,
    PINNED_ANTIGRAVITY_HOST_NAME,
    PlatformHostEvidence,
    acquire_observed_platform_evidence,
    refresh_cooperative_os_evidence,
)
from test_unified_live_candidate import (
    CAND_HASH,
    T0,
    T1,
    _make_plan,
    _make_project_dir,
    _make_scratch_workspace,
)
import unified_live_candidate as ulc

TEST_UUID = '7b27e1a8-2658-4eb5-906d-ea03721fb327'
TEST_SIDECAR = 'ab7-slot-once'
T1_PLUS_5S = '2026-12-01T10:01:05Z'


def _fake_host_file(tmp_dir: Path) -> tuple[Path, str]:
    p = tmp_dir / 'language_server.exe'
    p.write_bytes(b'SYNTHETIC_HOST_BINARY_FOR_OFFLINE_HASH_CHECK')
    return p, hashlib.sha256(p.read_bytes()).hexdigest()


class TestReadyEntrypointClosureR02(unittest.TestCase):
    def test_1_ra_e01_acquires_actual_observed_evidence_and_blocks_missing_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            ws = _make_scratch_workspace(tmp)
            plan = _make_plan(T0)
            manifest = ulc.build_session_manifest(
                session_id=str(uuid.uuid4()), workspace_path=ws,
                authority_db_path=tdir / 'authority.db', authority_db_uuid=str(uuid.uuid4()),
                plan=plan, candidate_sha256=CAND_HASH,
                controller_role_id=str(uuid.uuid4()), watcher_role_id=str(uuid.uuid4()),
            )
            pdir = _make_project_dir(tmp, ws, TEST_UUID)
            host_path, host_sha = _fake_host_file(tdir)
            entry_path = Path(__file__).resolve().parent / 'final_runtime_entrypoints.py'
            entry_sha = hashlib.sha256(entry_path.read_bytes()).hexdigest()
            ready = {
                'pid': os.getpid() + 2000,
                'creation_time_100ns': 134418891455555008,
                'executable_path': sys.executable,
                'lease_id': 'LEASE-1',
                'entrypoint_path': str(entry_path),
                'session_dir': str(tdir),
                'project_uuid': TEST_UUID,
            }
            parent_insp = lambda pid: {
                'parent_pid': 4208,
                'parent_name': PINNED_ANTIGRAVITY_HOST_NAME,
                'launcher_executable_path': str(host_path),
            }
            ev = acquire_observed_platform_evidence(
                watcher_ready=ready, manifest=manifest, project_dir=pdir,
                watch_lock_path=ulc.canonical_role_lock_path(ws, 'watcher'),
                now=T1, lock_prober=lambda p: 'BUSY', parent_inspector=parent_insp,
            )
            self.assertEqual(ev.launcher_executable_sha256, host_sha)
            self.assertEqual(ev.parsed_entrypoint_sha256, entry_sha)
            self.assertEqual(ev.sidecar_id, TEST_SIDECAR)
            self.assertFalse(ev.cryptographic_host_attestation_verified)

            # Missing metadata file MUST fail closed
            with self.assertRaisesRegex(Invalid, 'PROJECT_METADATA_FILE_MISSING'):
                acquire_observed_platform_evidence(
                    watcher_ready={**ready, 'project_uuid': str(uuid.uuid4())},
                    manifest=manifest, project_dir=pdir,
                    watch_lock_path=ulc.canonical_role_lock_path(ws, 'watcher'),
                    now=T1, lock_prober=lambda p: 'BUSY', parent_inspector=parent_insp,
                )

    def test_2_ra_e02_refreshed_bundle_propagates_and_blocks_identity_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            ws = _make_scratch_workspace(tmp)
            plan = _make_plan(T0)
            manifest = ulc.build_session_manifest(
                session_id=str(uuid.uuid4()), workspace_path=ws,
                authority_db_path=tdir / 'authority.db', authority_db_uuid=str(uuid.uuid4()),
                plan=plan, candidate_sha256=CAND_HASH,
                controller_role_id=str(uuid.uuid4()), watcher_role_id=str(uuid.uuid4()),
            )
            anchor = ulc.IndependentAnchor.create(tdir / 'anchor.db')
            store = ulc.AuthorityStore.initialize(manifest, plan, T0, anchor=anchor)
            pdir = _make_project_dir(tmp, ws, TEST_UUID)
            host_path, host_sha = _fake_host_file(tdir)
            entry_path = Path(__file__).resolve().parent / 'final_runtime_entrypoints.py'
            entry_sha = hashlib.sha256(entry_path.read_bytes()).hexdigest()
            grants = (
                f'read_file({ws}/AB7_SLOT_RULES.md)',
                f'read_file({ws}/inbox/AB7-SLOT.task.json)',
                f'write_file({ws}/outbox/AB7-SLOT.result.json)',
            )
            pins = IndependentPlatformPins(
                expected_host_sha256=host_sha, expected_host_name=PINNED_ANTIGRAVITY_HOST_NAME,
                expected_sidecar_id=TEST_SIDECAR, expected_project_uuid=TEST_UUID,
                expected_entrypoint_path=str(entry_path), expected_entrypoint_sha256=entry_sha,
                expected_grants=grants, expected_candidate_sha256=manifest['candidate_sha256'],
            )
            w_pid = os.getpid() + 3000
            store.record_lease('watcher', 'L-WATCH', manifest['watcher_role_id'], w_pid, active=True)
            store.record_lease('controller', 'L-CTRL', manifest['controller_role_id'], os.getpid(), active=True)
            ev = PlatformHostEvidence(
                launcher_executable_path=str(host_path), launcher_executable_sha256=host_sha,
                watcher_pid=w_pid, watcher_creation_time_100ns=123456, watcher_executable_path=sys.executable,
                parent_pid=4208, parent_name=PINNED_ANTIGRAVITY_HOST_NAME,
                parsed_entrypoint_path=str(entry_path), parsed_entrypoint_sha256=entry_sha,
                parsed_session_dir=str(tdir), sidecar_id=TEST_SIDECAR, project_uuid=TEST_UUID,
                workspace_path=str(ws), exact_grants=grants,
                candidate_sha256=manifest['candidate_sha256'], session_id=manifest['session_id'],
                watcher_lease_id='L-WATCH', observed_at=T1, physical_watch_lock_state='BUSY',
            )
            cutover = RuntimeCutoverEvidence(
                session_id=manifest['session_id'], candidate_sha256=manifest['candidate_sha256'],
                legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
                cutover_lock_gate_sha256='a' * 64, verified_at=T0,
            )
            ch = ulc.build_live_bounded_challenge(permit_id='PRM-RAE02TEST001', manifest=manifest, plan=plan, issued_at=T0)
            with patch('unified_live_candidate.verify_windows_interactive_console', return_value={'session_id': 1, 'same_account': True}):
                permit = ulc.verify_live_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                    now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                    account_checker=lambda: {'same_account': True, 'interactive': True}, allow_live_issuance=True,
                )
            seal = record_fixture_only_consent_issuance(
                anchor=anchor, permit=permit, owner_account_id='FixtureOwner', console_session_id=1,
                platform_evidence=ev, cutover_evidence=cutover, watcher_lease_evidence_sha256='b' * 64,
            )
            bundle = OperationalAuthorityBundle(
                session_id=manifest['session_id'], authority_db_uuid=manifest['authority_db_uuid'],
                plan_sha256=manifest['plan_sha256'], candidate_sha256=manifest['candidate_sha256'],
                platform_evidence=ev, platform_pins=pins, cutover_evidence=cutover, consent_issuance_seal=seal,
            )
            store.activate_permit(permit, T1, allow_rehearsal=False, authority_bundle=bundle, allow_fixture_origin=True)
            adapter = FixtureBoundedDispatchAdapter(
                store=store, manifest=manifest, plan=plan, authority_bundle=bundle, fixture_handler=lambda *a: None,
            )
            refreshed_ev = refresh_cooperative_os_evidence(
                ev, store=store, manifest=manifest, now=T1_PLUS_5S,
                process_inspector=lambda pid: {'inspection_verified': True, 'alive': True, 'creation_time_100ns': 123456, 'executable_path': sys.executable},
                lock_prober=lambda p: 'BUSY', watch_lock_path=ulc.canonical_role_lock_path(ws, 'watcher'),
            )
            new_bundle = refresh_authority_bundle(bundle, refreshed_ev, now=T1_PLUS_5S)
            adapter.update_refreshed_bundle(new_bundle, now=T1_PLUS_5S)
            self.assertEqual(adapter._authority_bundle.platform_evidence.observed_at, T1_PLUS_5S)

            # Mutating watcher_pid in replacement evidence MUST fail closed
            mutated_ev = PlatformHostEvidence(**{**refreshed_ev.__dict__, 'watcher_pid': w_pid + 1})
            with self.assertRaisesRegex(Invalid, 'EVIDENCE_IDENTITY_MUTATION_FORBIDDEN:watcher_pid'):
                refresh_authority_bundle(bundle, mutated_ev, now=T1_PLUS_5S)

    def test_3_ra_e03_two_process_ready_only_closed_abandoned_zero_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            ws = _make_scratch_workspace(tmp)
            sdir = tdir / 'ready_session'
            sdir.mkdir()
            plan = _make_plan(T0)
            db_path = sdir / 'authority.db'
            anchor_path = sdir / 'anchor.db'
            manifest = ulc.build_session_manifest(
                session_id=str(uuid.uuid4()), workspace_path=ws,
                authority_db_path=db_path, authority_db_uuid=str(uuid.uuid4()),
                plan=plan, candidate_sha256=CAND_HASH,
                controller_role_id=str(uuid.uuid4()), watcher_role_id=str(uuid.uuid4()),
            )
            ulc.IndependentAnchor.create(anchor_path)
            ulc.AuthorityStore.initialize(manifest, plan, T0, anchor=ulc.IndependentAnchor(anchor_path))
            pdir = _make_project_dir(tmp, ws, TEST_UUID)
            host_path, host_sha = _fake_host_file(tdir)
            entry_path = Path(__file__).resolve().parent / 'final_runtime_entrypoints.py'
            entry_sha = hashlib.sha256(entry_path.read_bytes()).hexdigest()
            grants = (
                f'read_file({ws}/AB7_SLOT_RULES.md)',
                f'read_file({ws}/inbox/AB7-SLOT.task.json)',
                f'write_file({ws}/outbox/AB7-SLOT.result.json)',
            )
            pins = IndependentPlatformPins(
                expected_host_sha256=host_sha, expected_host_name=PINNED_ANTIGRAVITY_HOST_NAME,
                expected_sidecar_id=TEST_SIDECAR, expected_project_uuid=TEST_UUID,
                expected_entrypoint_path=str(entry_path), expected_entrypoint_sha256=entry_sha,
                expected_grants=grants, expected_candidate_sha256=manifest['candidate_sha256'],
            )
            watcher_env = {
                'ANTIGRAVITY_PROJECT_ID': TEST_UUID,
                'ANTIGRAVITY_LS_ADDRESS': '127.0.0.1:1',
                'ANTIGRAVITY_CSRF_TOKEN': 'synthetic-csrf-not-real',
            }
            w_cfg = sdir / 'ready_watcher_cfg.json'
            w_cfg.write_text(json.dumps({
                'session_dir': str(sdir), 'manifest': manifest, 'plan': plan,
                'project_dir': str(pdir), 'anchor_path': str(anchor_path),
                'env': watcher_env, 'now': T1,
            }), encoding='utf-8')
            w_script = (
                "import json, sys; from pathlib import Path; "
                "from final_runtime_entrypoints import run_ready_only_watcher; "
                "cfg = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); "
                "res = run_ready_only_watcher("
                "session_dir=Path(cfg['session_dir']), manifest=cfg['manifest'], plan=cfg['plan'], "
                "project_dir=Path(cfg['project_dir']), anchor_path=Path(cfg['anchor_path']), "
                "hold_seconds=15.0, poll_interval=0.05, env=cfg['env'], which=lambda x: 'agentapi', "
                "now_fn=lambda: cfg['now'], require_controller_ready=False); print(json.dumps(res), flush=True)"
            )
            watcher_proc = subprocess.Popen(
                [sys.executable, '-B', '-c', w_script, str(w_cfg)],
                cwd=str(Path(__file__).resolve().parent),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                ctrl_res = run_ready_only_controller(
                    session_dir=sdir, manifest=manifest, plan=plan,
                    anchor_path=anchor_path, project_dir=pdir, platform_pins=pins,
                    ready_timeout_seconds=15.0, stop_timeout_seconds=15.0, poll_interval=0.05,
                    now_fn=lambda: T1,
                    parent_inspector=lambda pid: {
                        'parent_pid': os.getpid(),
                        'parent_name': PINNED_ANTIGRAVITY_HOST_NAME,
                        'launcher_executable_path': str(host_path),
                    },
                )
                w_out, w_err = watcher_proc.communicate(timeout=10)
                self.assertEqual(watcher_proc.returncode, 0, w_err)
                w_res = json.loads(w_out.strip().splitlines()[-1])

                self.assertEqual(ctrl_res['status'], 'READY_ONLY_COMPLETE_CLOSED')
                self.assertEqual(ctrl_res['authority_terminal_status'], 'ABANDONED')
                self.assertFalse(ctrl_res['permit_issued'])
                self.assertTrue(ctrl_res['both_locks_free'])
                self.assertEqual(ctrl_res['github_requests'], 0)
                self.assertEqual(ctrl_res['ai_dispatch'], 0)
                self.assertEqual(ctrl_res['live_authorization'], 'DISABLED')
                self.assertEqual(w_res['exit_reason'], 'STOP_FILE_CONSUMED')
                self.assertEqual(w_res['stop_file_sha256'], ctrl_res['stop_file_sha256'])
            finally:
                if watcher_proc.poll() is None:
                    watcher_proc.kill()
                    watcher_proc.wait(timeout=5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
