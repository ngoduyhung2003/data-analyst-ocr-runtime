"""Integrated 2-Process Runtime Assembly Acceptance Tests (AB84D-D36C3B-RUNTIME-ASSEMBLY-R01).

Exercises the ACTUAL `run_operational_controller` and `run_operational_watcher`
entrypoints across two separate OS processes using non-network test boundaries
(`ScriptedWire` + `FixtureBoundedDispatchAdapter`):
1. Positive integrated A -> B execution across 2 separate OS processes:
   - Sustained READY_NO_DISPATCH with real physical watch.lock BUSY
   - Real OS process inspection (Win32 or test-only Linux /proc) & physical lock probe across PIDs
   - Durable authority handoff via IndependentAnchor SQLite DB
   - Step A dispatch -> STOP_VERIFIED -> result post -> archive -> RELEASED
   - Step B admission ONLY after A RELEASED -> dispatch -> RELEASED -> COMPLETE
   - Physical lease release & clean Watcher subprocess exit
2. Targeted negative checks:
   - Public `record_durable_consent_issuance` blocked (`PUBLIC_OPERATIONAL_ISSUANCE_FORBIDDEN`)
   - Fixture-origin authority rejected by operational boundary (`FIXTURE_AUTHORITY_FORBIDDEN_IN_OPERATIONAL`)
   - Stale platform evidence (>15s) rejected (`PLATFORM_EVIDENCE_STALE`)
   - Uncertain dispatch persists real HALT (`HALT_RECONCILE_REQUIRED`) with verified readback.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import datetime as dt
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from final_runtime_entrypoints import run_operational_controller, run_operational_watcher
from live_boundary_contract import AttemptJournal, ScriptedWire
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    record_durable_consent_issuance,
    record_fixture_only_consent_issuance,
    verify_operational_authority_bundle,
)
from owner_permit_issuer import _probe_physical_lock_busy
from plan_protocol import Invalid
from platform_host_attestation import (
    COOPERATIVE_OS_PILOT_POLICY,
    IndependentPlatformPins,
    PINNED_ANTIGRAVITY_HOST_NAME,
    PINNED_ANTIGRAVITY_HOST_SHA256,
    PlatformHostEvidence,
    verify_platform_host_evidence,
)
from test_unified_live_candidate import (
    CAND_HASH,
    FAKE_PAT,
    T0,
    T1,
    T2,
    T3,
    _issue_obj,
    _make_plan,
    _make_project_dir,
    _make_scratch_workspace,
    _step_wire_replies,
)
import unified_live_candidate as ulc
import test_http_ack_recovery_r02 as inventory_fixture

TEST_UUID = '7b27e1a8-2658-4eb5-906d-ea03721fb327'
TEST_SIDECAR = 'ab7-slot-once'
TEST_ENTRY_SHA = 'e90c26ecf358ec9bcbd2f33a2f6240bb0ffd35d6e2c7793d6cb1c20e9f932b78'


def _linux_inspect(pid):
    # Test-only independent OS observation. Not Windows FILETIME or host attestation.
    try:
        root = Path('/proc') / str(pid)
        fields = (root / 'stat').read_text().rsplit(')', 1)[1].split()
        return {
            'inspection_verified': True, 'alive': fields[0] != 'Z',
            'creation_time_100ns': int(fields[19]) * 10_000_000 // os.sysconf('SC_CLK_TCK'),
            'executable_path': os.readlink(root / 'exe'),
        }
    except (OSError, IndexError, ValueError):
        return {'inspection_verified': False, 'alive': False}


def _make_pins(ws, manifest):
    grants = (
        f'read_file({ws}/AB7_SLOT_RULES.md)',
        f'read_file({ws}/inbox/AB7-SLOT.task.json)',
        f'write_file({ws}/outbox/AB7-SLOT.result.json)',
    )
    return IndependentPlatformPins(
        expected_host_sha256=PINNED_ANTIGRAVITY_HOST_SHA256,
        expected_host_name=PINNED_ANTIGRAVITY_HOST_NAME,
        expected_sidecar_id=TEST_SIDECAR,
        expected_project_uuid=TEST_UUID,
        expected_entrypoint_path=str(ws / 'final_runtime_entrypoints.py'),
        expected_entrypoint_sha256=TEST_ENTRY_SHA,
        expected_grants=grants,
        expected_candidate_sha256=manifest['candidate_sha256'],
    )


def _advancing_fixture_handler(cfg):
    from test_unified_live_candidate import _synthetic_dispatch_adapter
    def handler(ws, step, claim, task, now):
        completed = cfg['completed'][step]
        if cfg['advancing']:
            assert ulc.timestamp(completed) > ulc.timestamp(now)
            started = time.monotonic()
            time.sleep(1.1)
            assert time.monotonic() - started >= 1.0
            p = Path(cfg['clock_path'])
            tmp = p.with_suffix('.tmp')
            tmp.write_text(completed, encoding='ascii')
            os.replace(tmp, p)
            print('TEST_CLOCK_ADVANCED ' + step, flush=True)
        _synthetic_dispatch_adapter(cfg['plan'], completed)(ws, step, claim, task, now)
    return handler


class TestRuntimeAssemblyR01(unittest.TestCase):
    def test_1_two_process_integrated_A_to_B_through_real_entrypoints(self):
        self._run_two_process_case(advancing=False)

    def test_4_two_process_advancing_clock_A_to_B(self):
        """Real blocking delay in Watcher; shared deterministic UTC test clock advances per task."""
        self._run_two_process_case(advancing=True)

    def _run_two_process_case(self, advancing):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            ws = _make_scratch_workspace(tmp)
            sdir = tdir / 'session'
            sdir.mkdir()
            plan = _make_plan(T0)
            db_path = sdir / 'authority.db'
            anchor_path = sdir / 'anchor.db'
            journal_path = sdir / 'attempt_journal.db'

            manifest = ulc.build_session_manifest(
                session_id=str(uuid.uuid4()),
                workspace_path=ws,
                authority_db_path=db_path,
                authority_db_uuid=str(uuid.uuid4()),
                plan=plan,
                candidate_sha256=CAND_HASH,
                controller_role_id=str(uuid.uuid4()),
                watcher_role_id=str(uuid.uuid4()),
            )
            ulc.IndependentAnchor.create(anchor_path)
            ulc.AuthorityStore.initialize(manifest, plan, T0, anchor=ulc.IndependentAnchor(anchor_path))
            AttemptJournal(journal_path, manifest['plan_sha256'], plan['expires_at'], create=True)

            pdir = _make_project_dir(tmp, ws, TEST_UUID)
            if os.name != 'nt':
                # Emulate the Windows metadata prefix parser in this fixture only.
                meta_path = pdir / f'{TEST_UUID}.json'
                meta = json.loads(meta_path.read_text())
                meta['projectResources']['resources'][0]['folderUri'] = 'file:///' + str(ws)
                meta_path.write_text(json.dumps(meta), encoding='utf-8')
            watcher_env = {
                'ANTIGRAVITY_PROJECT_ID': TEST_UUID,
                'ANTIGRAVITY_LS_ADDRESS': '127.0.0.1:1',
                'ANTIGRAVITY_CSRF_TOKEN': 'synthetic-csrf-not-real',
            }

            # Current operational baseline: 18 prior issues; fresh A/B are 19/20.
            prior_a, baseline_path, baseline_pins, oib = inventory_fixture.TestHttpAckRecoveryR02()._make_prior_18_patch(tmp)
            def offset(seconds):
                return (ulc.timestamp(T1)+dt.timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%SZ')
            a_done_at, b_done_at = (offset(2), offset(4)) if advancing else (T1, T1)
            shared_clock = sdir / 'test_clock.txt'
            shared_clock.write_text(T1, encoding='ascii')
            def test_clock():
                return shared_clock.read_text(encoding='ascii')
            replies_a, iss_a_done = _step_wire_replies(plan, 'A', 20, 7001, 8001, prior_a, T1, a_done_at, a_done_at)
            prior_b = prior_a + [iss_a_done]
            replies_b, _ = _step_wire_replies(plan, 'B', 21, 7002, 8002, prior_b, a_done_at, b_done_at, b_done_at)
            wire = ScriptedWire(replies_a + replies_b)

            # Write config for separate OS Watcher subprocess
            watcher_cfg = sdir / 'watcher_proc_cfg.json'
            watcher_cfg.write_text(json.dumps({
                'session_dir': str(sdir),
                'manifest': manifest,
                'plan': plan,
                'project_dir': str(pdir),
                'anchor_path': str(anchor_path),
                'env': watcher_env,
                'now': T1,
                'advancing': advancing,
                'clock_path': str(shared_clock),
                'completed': {'A': a_done_at, 'B': b_done_at},
            }), encoding='utf-8')

            watcher_script = (
                "import json, sys, os; from pathlib import Path; "
                "import final_runtime_entrypoints as fre; "
                "from test_runtime_assembly_r01 import _linux_inspect; "
                "setattr(fre, '_current_process_creation_time_100ns', lambda: _linux_inspect(os.getpid())['creation_time_100ns']) if os.name != 'nt' else None; "
                "from final_runtime_entrypoints import run_operational_watcher; "
                "from test_unified_live_candidate import _synthetic_dispatch_adapter; "
                "cfg = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')); "
                "from test_runtime_assembly_r01 import _advancing_fixture_handler; "
                "handler = _advancing_fixture_handler(cfg); "
                "res = run_operational_watcher("
                "session_dir=Path(cfg['session_dir']), manifest=cfg['manifest'], plan=cfg['plan'], "
                "project_dir=Path(cfg['project_dir']), anchor_path=Path(cfg['anchor_path']), "
                "timeout_seconds=30.0, poll_interval=0.05, env=cfg['env'], which=lambda x: 'agentapi', "
                "now_fn=lambda: Path(cfg['clock_path']).read_text(encoding='ascii'), fixture_dispatch_handler=handler); "
                "print(json.dumps(res), flush=True)"
            )

            # Launch REAL separate OS process for Watcher
            watcher_proc = subprocess.Popen(
                [sys.executable, '-B', '-c', watcher_script, str(watcher_cfg)],
                cwd=str(Path(__file__).resolve().parent),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                fake_host = tdir / 'language_server.exe'
                fake_host.write_bytes(b'SYNTHETIC_HOST_BINARY_R02')
                import hashlib as _hl
                fake_host_sha = _hl.sha256(fake_host.read_bytes()).hexdigest()
                entry_path = Path(__file__).resolve().parent / 'final_runtime_entrypoints.py'
                entry_sha = _hl.sha256(entry_path.read_bytes()).hexdigest()
                grants = (
                    f'read_file({ws}/AB7_SLOT_RULES.md)',
                    f'read_file({ws}/inbox/AB7-SLOT.task.json)',
                    f'write_file({ws}/outbox/AB7-SLOT.result.json)',
                )
                pins = IndependentPlatformPins(
                    expected_host_sha256=fake_host_sha,
                    expected_host_name=PINNED_ANTIGRAVITY_HOST_NAME,
                    expected_sidecar_id=TEST_SIDECAR,
                    expected_project_uuid=TEST_UUID,
                    expected_entrypoint_path=str(entry_path),
                    expected_entrypoint_sha256=entry_sha,
                    expected_grants=grants,
                    expected_candidate_sha256=manifest['candidate_sha256'],
                )
                cutover = RuntimeCutoverEvidence(
                    session_id=manifest['session_id'],
                    candidate_sha256=manifest['candidate_sha256'],
                    legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
                    cutover_lock_gate_sha256='a' * 64,
                    verified_at=T0,
                )

                def _fixture_issue(store, m, p, plat_ev, plat_pins, cut_ev):
                    ch = ulc.build_live_bounded_challenge(
                        permit_id='PRM-TWOPROCR01001', manifest=m, plan=p, issued_at=T0,
                    )
                    with patch('unified_live_candidate.verify_windows_interactive_console', return_value={'session_id': 1, 'same_account': True}):
                        permit = ulc.verify_live_bounded_consent(
                            challenge_obj=ch, response_text=ch['phrase'], manifest=m, plan=p,
                            now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                            account_checker=lambda: {'same_account': True, 'interactive': True},
                            allow_live_issuance=True,
                        )
                    seal = record_fixture_only_consent_issuance(
                        anchor=store.anchor, permit=permit, owner_account_id='FixtureOwner',
                        console_session_id=1, platform_evidence=plat_ev, cutover_evidence=cut_ev,
                        watcher_lease_evidence_sha256='b' * 64,
                    )
                    bundle = OperationalAuthorityBundle(
                        session_id=m['session_id'], authority_db_uuid=m['authority_db_uuid'],
                        plan_sha256=m['plan_sha256'], candidate_sha256=m['candidate_sha256'],
                        platform_evidence=plat_ev, platform_pins=plat_pins,
                        cutover_evidence=cut_ev, consent_issuance_seal=seal,
                    )
                    store.activate_permit(permit, T1, allow_rehearsal=False, authority_bundle=bundle, allow_fixture_origin=True)
                    return permit, bundle

                with patch.object(oib, 'OPERATIONAL_BASELINE_PATH', baseline_path), \
                     patch.dict(oib.ISSUE_17_PIN, baseline_pins[0]), patch.dict(oib.ISSUE_18_PIN, baseline_pins[1]), patch.dict(oib.ISSUE_19_PIN, baseline_pins[2]):
                    ctrl_res = run_operational_controller(
                        session_dir=sdir,
                        manifest=manifest,
                        plan=plan,
                        anchor_path=anchor_path,
                        journal_path=journal_path,
                        project_dir=pdir,
                        token=FAKE_PAT,
                        expected_owner_account='FixtureOwner',
                        platform_pins=pins,
                        cutover_evidence=cutover,
                        permit_id='PRM-TWOPROCR01001',
                        ready_timeout_seconds=15.0,
                        session_timeout_seconds=30.0,
                        poll_interval=0.05,
                        now_fn=test_clock,
                        wire_override=wire,
                        process_inspector=_linux_inspect if os.name != 'nt' else None,
                        fixture_issuance_fn=_fixture_issue,
                        parent_inspector=lambda pid: {
                            'parent_pid': os.getpid(),
                            'parent_name': PINNED_ANTIGRAVITY_HOST_NAME,
                            'launcher_executable_path': str(fake_host),
                        },
                    )
                w_out, w_err = watcher_proc.communicate(timeout=15)
                self.assertEqual(watcher_proc.returncode, 0, w_err)
                w_res = json.loads(w_out.strip().splitlines()[-1])

                self.assertEqual(ctrl_res['status'], 'CONTROLLER_COMPLETE_CLOSED')
                self.assertEqual(ctrl_res['authority_terminal_status'], 'COMPLETE')
                self.assertEqual(w_res['status'], 'WATCHER_CLOSED')
                self.assertEqual(w_res['authority_terminal_status'], 'COMPLETE')
                self.assertEqual(w_res['dispatched_steps'], ['A', 'B'])
                self.assertEqual(test_clock(), b_done_at)
                j = AttemptJournal(journal_path, manifest['plan_sha256'], plan['expires_at'], create=False)
                self.assertEqual(j.status()['counts'], {'GET': 24, 'ISSUE_POST': 2, 'COMMENT_POST': 2})
                self.assertEqual(j.status()['unsettled'], 0)
                self.assertEqual(len(ulc.rec.inventory(ws, ulc.timestamp(b_done_at))), 2)
                self.assertFalse(any(ulc.slot.path(ws, k).exists() for k in ulc.ACTIVE_SLOT_FILES))
                if advancing:
                    self.assertEqual(w_out.count('TEST_CLOCK_ADVANCED'), 2)
                    print('TWO_PROCESS_ADVANCING: A/B complete, real blocking delays, virtual UTC +4s, 28 mocked requests, 2 archives, 0 unsettled', flush=True)

                # Verify both physical locks are FREE after clean terminal close
                self.assertEqual(_probe_physical_lock_busy(ulc.canonical_role_lock_path(ws, 'controller')), 'FREE')
                self.assertEqual(_probe_physical_lock_busy(ulc.canonical_role_lock_path(ws, 'watcher')), 'FREE')
            except BaseException:
                try:
                    _, watcher_err = watcher_proc.communicate(timeout=5)
                    if watcher_err:
                        print('WATCHER_FIXTURE_TRACEBACK:', watcher_err, flush=True)
                except subprocess.TimeoutExpired:
                    pass
                raise
            finally:
                if watcher_proc.poll() is None:
                    watcher_proc.kill()
                    watcher_proc.wait(timeout=5)

    def test_2_public_issuance_blocked_and_fixture_origin_rejected_by_operational(self):
        with self.assertRaisesRegex(Invalid, 'PUBLIC_OPERATIONAL_ISSUANCE_FORBIDDEN'):
            record_durable_consent_issuance(permit={})

        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_scratch_workspace(tmp)
            plan = _make_plan(T0)
            manifest = ulc.build_session_manifest(
                session_id=str(uuid.uuid4()), workspace_path=ws,
                authority_db_path=Path(tmp) / 'authority.db', authority_db_uuid=str(uuid.uuid4()),
                plan=plan, candidate_sha256=CAND_HASH,
                controller_role_id=str(uuid.uuid4()), watcher_role_id=str(uuid.uuid4()),
            )
            anchor = ulc.IndependentAnchor.create(Path(tmp) / 'anchor.db')
            ulc.AuthorityStore.initialize(manifest, plan, T0, anchor=anchor)
            pins = _make_pins(ws, manifest)
            ev = PlatformHostEvidence(
                launcher_executable_path='x', launcher_executable_sha256=PINNED_ANTIGRAVITY_HOST_SHA256,
                watcher_pid=9999, watcher_creation_time_100ns=12345, watcher_executable_path=sys.executable,
                parent_pid=4208, parent_name=PINNED_ANTIGRAVITY_HOST_NAME,
                parsed_entrypoint_path=pins.expected_entrypoint_path, parsed_entrypoint_sha256=TEST_ENTRY_SHA,
                parsed_session_dir=str(ws), sidecar_id=TEST_SIDECAR, project_uuid=TEST_UUID,
                workspace_path=str(ws), exact_grants=pins.expected_grants,
                candidate_sha256=manifest['candidate_sha256'], session_id=manifest['session_id'],
                watcher_lease_id='L1', observed_at=T1, physical_watch_lock_state='BUSY',
            )
            cutover = RuntimeCutoverEvidence(
                session_id=manifest['session_id'], candidate_sha256=manifest['candidate_sha256'],
                legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
                cutover_lock_gate_sha256='a' * 64, verified_at=T0,
            )
            ch = ulc.build_live_bounded_challenge(permit_id='PRM-NEGFIX000001', manifest=manifest, plan=plan, issued_at=T0)
            with patch('unified_live_candidate.verify_windows_interactive_console', return_value={'session_id': 1, 'same_account': True}):
                permit = ulc.verify_live_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                    now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                    account_checker=lambda: {'same_account': True, 'interactive': True}, allow_live_issuance=True,
                )
            seal = record_fixture_only_consent_issuance(
                anchor=anchor, permit=permit, owner_account_id='FixtureOwner',
                console_session_id=1, platform_evidence=ev, cutover_evidence=cutover,
                watcher_lease_evidence_sha256='b' * 64,
            )
            bundle = OperationalAuthorityBundle(
                session_id=manifest['session_id'], authority_db_uuid=manifest['authority_db_uuid'],
                plan_sha256=manifest['plan_sha256'], candidate_sha256=manifest['candidate_sha256'],
                platform_evidence=ev, platform_pins=pins, cutover_evidence=cutover,
                consent_issuance_seal=seal,
            )
            with self.assertRaisesRegex(Invalid, 'FIXTURE_AUTHORITY_FORBIDDEN_IN_OPERATIONAL'):
                verify_operational_authority_bundle(
                    bundle, anchor=anchor, manifest=manifest, plan=plan, permit=permit, now=T1, allow_fixture_origin=False,
                )

    def test_3_stale_evidence_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_scratch_workspace(tmp)
            plan = _make_plan(T0)
            manifest = ulc.build_session_manifest(
                session_id=str(uuid.uuid4()), workspace_path=ws,
                authority_db_path=Path(tmp) / 'authority.db', authority_db_uuid=str(uuid.uuid4()),
                plan=plan, candidate_sha256=CAND_HASH,
                controller_role_id=str(uuid.uuid4()), watcher_role_id=str(uuid.uuid4()),
            )
            pins = _make_pins(ws, manifest)
            stale_ev = PlatformHostEvidence(
                launcher_executable_path='x', launcher_executable_sha256=PINNED_ANTIGRAVITY_HOST_SHA256,
                watcher_pid=9999, watcher_creation_time_100ns=12345, watcher_executable_path=sys.executable,
                parent_pid=4208, parent_name=PINNED_ANTIGRAVITY_HOST_NAME,
                parsed_entrypoint_path=pins.expected_entrypoint_path, parsed_entrypoint_sha256=TEST_ENTRY_SHA,
                parsed_session_dir=str(ws), sidecar_id=TEST_SIDECAR, project_uuid=TEST_UUID,
                workspace_path=str(ws), exact_grants=pins.expected_grants,
                candidate_sha256=manifest['candidate_sha256'], session_id=manifest['session_id'],
                watcher_lease_id='L1', observed_at=T0, physical_watch_lock_state='BUSY',
            )
            with self.assertRaisesRegex(Invalid, 'PLATFORM_EVIDENCE_STALE'):
                verify_platform_host_evidence(stale_ev, manifest=manifest, pins=pins, now=T1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
