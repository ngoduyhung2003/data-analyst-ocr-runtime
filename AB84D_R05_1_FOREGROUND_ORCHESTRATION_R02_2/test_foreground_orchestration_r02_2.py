"""Real Dual-Process Orchestration & READY Handshake Tests for AB84D-R05-1-FOREGROUND-ORCHESTRATION-R02-2.

Uses ACTUAL separate OS subprocesses for Controller and Watcher running unmodified R05.1
`final_runtime_entrypoints.py` (`run_operational_watcher` + `run_operational_controller`),
real physical Windows locks (`AB7_slot_recycle.lock` + `watch.lock`), real `watcher.ready.json`
handshake within the 15s deadline, and real `watcher.stop` / `sidecar.json` restore cleanup.
External transport only is mocked (`offline_test_guard` active).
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

R02_2_DIR = Path(__file__).resolve().parent
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
PREP_DIR = Path(r'D:\AI-SYSTEM\AB84D_R05_1_SESSION_PREP_R01')
REAL_TRUSTED_ROOT = Path(r'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS')

for _p in (str(R05_1_DIR / 'offline_test_guard'), str(R05_1_DIR), str(PREP_DIR), str(R02_2_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_1_DIR)

from final_runtime_entrypoints import READY_FILE, _admit_ready_role_once, run_operational_controller
from operational_authority import RuntimeCutoverEvidence
from owner_permit_issuer import _inspect_windows_process, _probe_physical_lock_busy, verify_multiprocess_watcher_lease
from plan_protocol import Invalid, canonical
from platform_host_attestation import IndependentPlatformPins
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest
from provenance_store_v3 import ProvenanceStoreV3
from r05_provenance_launch_gate import R05ProvenanceLaunchGateConfig
from unified_live_candidate import AuthorityStore, IndependentAnchor, LiveRoleLease, canonical_role_lock_path
from prepare_proposal_bound_r05_session import PINNED_R05_1_MANIFEST_SHA256, prepare_proposal_bound_session
from sidecar_session_binding import (
    bind_sidecar_for_operational_watcher,
    restore_sidecar_from_backup,
    signal_watcher_stop,
    verify_trusted_root_and_historical_sessions,
)


class _FixedClock:
    def __init__(self, ts: str):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class TestForegroundOrchestrationR022(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_orch_r02_2_'))
        self.ws_dir = self.tmp / 'workspace'
        (self.ws_dir / 'state' / 'AB74_runtime_service').mkdir(parents=True, exist_ok=True)
        (self.ws_dir / 'state' / 'AB7_slot_recycle.lock').write_bytes(b'0')
        (self.ws_dir / 'state' / 'AB74_runtime_service' / 'watch.lock').write_bytes(b'0')
        shutil.copyfile(
            r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A\AB7_SLOT_RULES.md',
            self.ws_dir / 'AB7_SLOT_RULES.md',
        )

        self.trusted_root = self.tmp / 'trusted_sessions'
        self.trusted_root.mkdir(parents=True, exist_ok=True)

        self.project_dir = self.tmp / 'projects'
        self.project_dir.mkdir(parents=True, exist_ok=True)
        self.project_uuid = '7b27e1a8-2658-4eb5-906d-ea03721fb327'
        proj_meta = {
            'id': self.project_uuid,
            'name': 'ab84d-ready-probe-once',
            'projectResources': {'resources': [{'folderUri': self.ws_dir.resolve().as_uri()}]},
            'permissionGrants': {
                'permissionGrants': {
                    'allow': [
                        f'read_file({self.ws_dir.as_posix()}/AB7_SLOT_RULES.md)',
                        f'read_file({self.ws_dir.as_posix()}/inbox/AB7-SLOT.task.json)',
                        f'write_file({self.ws_dir.as_posix()}/outbox/AB7-SLOT.result.json)',
                    ]
                }
            },
            'sidecar': {'sidecarId': 'ab84d-ready-probe-once'},
        }
        (self.project_dir / f'{self.project_uuid}.json').write_text(json.dumps(proj_meta), encoding='utf-8')

        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        self.now_str = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        info = ProvenanceStoreV3.initialize(self.prov_db, self.anchor_path, trusted_clock=_FixedClock(self.now_str))
        self.anchor_sha = info['anchor_sha256']
        self.v3_store = ProvenanceStoreV3(self.anchor_path, expected_anchor_sha256=self.anchor_sha, trusted_clock=_FixedClock(self.now_str))

        self.pin_path = self.prov_dir / 'TRUSTED_ANCHOR_PIN.json'
        pin_obj = {
            'schema_version': '1.0',
            'task_id': 'SYNTH-ORCH-R022',
            'repository_id': PROPOSAL_REPO_ID,
            'canonical_db_path': str(self.prov_db.resolve()),
            'canonical_anchor_path': str(self.anchor_path.resolve()),
            'accepted_database_uuid': info['provenance_db_uuid'],
            'accepted_anchor_sha256': self.anchor_sha,
            'trust_source': 'ISOLATED_TEST_FIXTURE',
        }
        pin_bytes = json.dumps(pin_obj, indent=2, sort_keys=True).encode('utf-8')
        self.pin_path.write_bytes(pin_bytes)
        self.pin_sha = _sha256_bytes(pin_bytes)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _prepare_session(self, name: str, task_id: str, issue_num: int) -> tuple[Path, dict, dict]:
        obj = {
            'task_id': task_id,
            'operation': 'echo_ping',
            'synthetic': True,
            'live_authorized': False,
            'dispatch_authorized': False,
        }
        raw = json.dumps(obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
        self.v3_store.register_proposal(
            task_id=task_id,
            repository_id=PROPOSAL_REPO_ID,
            issue_id=97000 + issue_num,
            issue_number=issue_num,
            payload_sha256=_sha256_bytes(raw),
            canonical_digest=canonical_digest(obj),
            expires_at='2027-01-31T23:59:59Z',
        )
        sdir = self.trusted_root / name
        prep = prepare_proposal_bound_session(
            session_dir=sdir,
            proposal_task_id=task_id,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            workspace_dir=self.ws_dir,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            trusted_pin_path=self.pin_path,
            expected_pin_sha256=self.pin_sha,
        )
        meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
        return sdir, prep, meta

    def _spawn_real_watcher_subprocess(self, sdir: Path, *, tamper_session_id: bool = False) -> subprocess.Popen:
        watcher_runner = (
            "import json, sys; from pathlib import Path\n"
            f"sys.path.insert(0, r'{R05_1_DIR}')\n"
            "from final_runtime_entrypoints import run_operational_watcher\n"
            "sdir = Path(sys.argv[1])\n"
            "meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))\n"
            "if sys.argv[2] == '1': meta['manifest']['session_id'] = '00000000-0000-0000-0000-000000000000'\n"
            "res = run_operational_watcher(\n"
            "  session_dir=sdir, manifest=meta['manifest'], plan=meta['plan'],\n"
            f"  project_dir=Path(r'{self.project_dir}'), anchor_path=sdir / 'anchor.db',\n"
            "  allow_live_dispatch=False, timeout_seconds=15.0,\n"
            "  which=lambda cmd: 'C:/synthetic/stub_tool.exe',\n"
            "  expected_sidecar_id='ab84d-ready-probe-once', require_controller_ready=True,\n"
            ")\n"
            "print(json.dumps(res))\n"
        )
        env = dict(os.environ)
        env['PYTHONDONTWRITEBYTECODE'] = '1'
        env['PYTHONPATH'] = f"{R05_1_DIR / 'offline_test_guard'};{R05_1_DIR}"
        env['ANTIGRAVITY_PROJECT_ID'] = self.project_uuid
        return subprocess.Popen(
            [sys.executable, '-B', '-c', watcher_runner, str(sdir), '1' if tamper_session_id else '0'],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )

    def test_01_real_dual_process_startup_and_ready_handshake(self):
        sdir, _, meta = self._prepare_session('sess_dual_ready', 'SYNTH-ORCH-001', 1)
        manifest, plan = meta['manifest'], meta['plan']
        anchor = IndependentAnchor(sdir / 'anchor.db')
        store = AuthorityStore(manifest, plan, anchor=anchor)

        # Controller admits & acquires its physical lease FIRST (exact LIVE06/R05.1 ordering)
        ctrl_lock = canonical_role_lock_path(store.workspace, 'controller')
        watch_lock = canonical_role_lock_path(store.workspace, 'watcher')
        ctrl_lease = LiveRoleLease(ctrl_lock, 'controller', manifest['session_id'], manifest['authority_db_uuid'], store)
        _admit_ready_role_once(
            store,
            role='controller',
            attempt_id=str(uuid.uuid4()),
            pid=os.getpid(),
            lease_id=ctrl_lease.lease_id,
            nonce='a' * 32,
            now=self.now_str,
        )
        ctrl_lease.acquire()
        watcher_proc = None
        try:
            t0 = time.monotonic()
            watcher_proc = self._spawn_real_watcher_subprocess(sdir)
            ready_path = sdir / READY_FILE
            deadline = t0 + 15.0
            while not ready_path.is_file():
                self.assertLess(time.monotonic(), deadline, 'REAL_WATCHER_READY_TIMEOUT')
                if watcher_proc.poll() is not None:
                    out_e, err_e = watcher_proc.communicate(timeout=5.0)
                    self.fail(f'WATCHER_EXITED_EARLY: rc={watcher_proc.returncode} out={out_e} err={err_e}')
                time.sleep(0.05)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 15.0)

            ready = json.loads(ready_path.read_text(encoding='utf-8'))
            self.assertEqual(ready['status'], 'READY_NO_DISPATCH')
            self.assertEqual(ready['session_id'], manifest['session_id'])
            self.assertEqual(ready['role'], 'watcher')
            self.assertEqual(ready['pid'], watcher_proc.pid)
            self.assertNotEqual(ready['pid'], os.getpid())

            # Real OS process inspection + real physical watch.lock BUSY verification
            ver = verify_multiprocess_watcher_lease(
                store=store,
                manifest=manifest,
                watcher_lease_evidence=ready,
                now=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                process_inspector=_inspect_windows_process,
                lock_prober=_probe_physical_lock_busy,
            )
            self.assertTrue(ver['watcher_lease_verified'])
            self.assertEqual(_probe_physical_lock_busy(watch_lock), 'BUSY')
            self.assertIsNone(store.snapshot()['permit'])

            # Clean STOP handshake via watcher.stop -> Watcher exits 0 & releases watch.lock
            signal_watcher_stop(sdir)
            out, err = watcher_proc.communicate(timeout=10.0)
            self.assertEqual(watcher_proc.returncode, 0, msg=err)
            self.assertIn('WATCHER_CLOSED', out)
        finally:
            if watcher_proc is not None and watcher_proc.poll() is None:
                signal_watcher_stop(sdir)
                watcher_proc.wait(timeout=10.0)
            ctrl_lease.release()

        # Both physical locks MUST be FREE after controlled exit
        self.assertEqual(_probe_physical_lock_busy(ctrl_lock), 'FREE')
        self.assertEqual(_probe_physical_lock_busy(watch_lock), 'FREE')

    def test_02_missing_watcher_fails_closed_no_permit_no_dispatch(self):
        sdir, _, meta = self._prepare_session('sess_no_watcher', 'SYNTH-ORCH-002', 2)
        manifest, plan = meta['manifest'], meta['plan']
        pins = IndependentPlatformPins(
            expected_host_sha256='a' * 64,
            expected_host_name='language_server.exe',
            expected_sidecar_id='ab84d-ready-probe-once',
            expected_project_uuid=self.project_uuid,
            expected_entrypoint_path=str(R05_1_DIR / 'final_runtime_entrypoints.py'),
            expected_entrypoint_sha256=_sha256_bytes((R05_1_DIR / 'final_runtime_entrypoints.py').read_bytes()),
            expected_grants=(),
            expected_candidate_sha256=PINNED_R05_1_MANIFEST_SHA256,
        )
        ce = RuntimeCutoverEvidence(
            session_id=manifest['session_id'],
            candidate_sha256=PINNED_R05_1_MANIFEST_SHA256,
            legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
            cutover_lock_gate_sha256=_sha256_bytes((R05_1_DIR / 'cutover_lock_gate.py').read_bytes()),
            verified_at=self.now_str,
        )
        gate_cfg = R05ProvenanceLaunchGateConfig(
            proposal_task_id='SYNTH-ORCH-002',
            provenance_anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha,
            expected_canonical_db_path=self.prov_db.resolve(),
            trusted_authority_db_root=self.trusted_root,
            expected_r05_candidate_sha256=PINNED_R05_1_MANIFEST_SHA256,
        )
        with self.assertRaisesRegex(Invalid, 'WATCHER_READY_TIMEOUT'):
            run_operational_controller(
                session_dir=sdir,
                manifest=manifest,
                plan=plan,
                anchor_path=sdir / 'anchor.db',
                journal_path=sdir / 'journal.db',
                project_dir=self.project_dir,
                token='synthetic_dummy',
                expected_owner_account='Asus-FPT',
                platform_pins=pins,
                cutover_evidence=ce,
                permit_id='PRM-TESTORCH000002',
                provenance_gate_config=gate_cfg,
                ready_timeout_seconds=0.3,
                session_timeout_seconds=5.0,
            )
        store = AuthorityStore(manifest, plan, anchor=IndependentAnchor(sdir / 'anchor.db'))
        snap = store.snapshot()
        self.assertEqual(snap['status'], 'HALT_RECONCILE_REQUIRED')
        self.assertIsNone(snap['permit'])
        self.assertEqual([s['phase'] for s in snap['steps']], ['NEW', 'NEW'])
        self.assertEqual(_probe_physical_lock_busy(canonical_role_lock_path(store.workspace, 'controller')), 'FREE')

    def test_03_wrong_session_binding_rejected_by_watcher(self):
        sdir, _, meta = self._prepare_session('sess_bad_bind', 'SYNTH-ORCH-003', 3)
        manifest, plan = meta['manifest'], meta['plan']
        store = AuthorityStore(manifest, plan, anchor=IndependentAnchor(sdir / 'anchor.db'))
        ctrl_lease = LiveRoleLease(
            canonical_role_lock_path(store.workspace, 'controller'),
            'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
        )
        ctrl_lease.acquire()
        try:
            proc = self._spawn_real_watcher_subprocess(sdir, tamper_session_id=True)
            _, err = proc.communicate(timeout=10.0)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn('SESSION_ID_MISMATCH', err)
            self.assertFalse((sdir / READY_FILE).exists())
        finally:
            ctrl_lease.release()

    def test_04_sidecar_backup_bind_and_byte_verified_restore(self):
        sc_path = self.tmp / 'sidecar.json'
        bk_path = self.tmp / 'sidecar.bak.json'
        orig_obj = {
            'command': sys.executable,
            'args': ['-B', 'old_script.py'],
            'restart_policy': 'never',
            'display_name': 'AB84D Ready Probe Once',
        }
        orig_bytes = (json.dumps(orig_obj, indent=2) + '\n').encode('utf-8')
        sc_path.write_bytes(orig_bytes)
        orig_sha = _sha256_bytes(orig_bytes)

        sdir = self.trusted_root / 'sess_sidecar_test'
        sdir.mkdir()
        bound = bind_sidecar_for_operational_watcher(
            sidecar_path=sc_path,
            backup_path=bk_path,
            python_exe=sys.executable,
            watcher_script=R05_1_DIR / 'launch_operational_watcher.py',
            session_dir=sdir,
            allow_live_dispatch=True,
        )
        self.assertEqual(bound['baseline_sha256'], orig_sha)
        bound_obj = json.loads(sc_path.read_text(encoding='utf-8'))
        self.assertEqual(bound_obj['restart_policy'], 'never')
        self.assertIn('--allow-live-dispatch', bound_obj['args'])

        restored = restore_sidecar_from_backup(
            sidecar_path=sc_path,
            backup_path=bk_path,
            expected_baseline_sha256=orig_sha,
        )
        self.assertEqual(restored['restored_sha256'], orig_sha)
        self.assertEqual(sc_path.read_bytes(), orig_bytes)

    def test_05_trusted_root_preserves_real_failed_session_and_rejects_active(self):
        # Verify real trusted root passes for fresh session name while preserving live_r05_1_pilot_01 read-only
        res = verify_trusted_root_and_historical_sessions(REAL_TRUSTED_ROOT, 'live_r05_1_pilot_02')
        self.assertTrue(res['target_absent'])
        names = [h['name'] for h in res['historical_sessions_verified_terminal']]
        self.assertIn('live_r05_1_pilot_01', names)

        # Duplicate consumed session name rejected
        with self.assertRaisesRegex(Invalid, 'SESSION_ALREADY_EXISTS_NO_RETRY'):
            verify_trusted_root_and_historical_sessions(REAL_TRUSTED_ROOT, 'live_r05_1_pilot_01')

        # Active competing session in temp root rejected
        self._prepare_session('sess_competing_ready', 'SYNTH-ORCH-005', 5)
        with self.assertRaisesRegex(Invalid, 'COMPETING_NON_TERMINAL_SESSION'):
            verify_trusted_root_and_historical_sessions(self.trusted_root, 'sess_fresh_next')

    def test_06_ps1_r02_2_ast_syntax_and_offline_guard(self):
        ps1 = R02_2_DIR / 'run_r05_1_pilot_foreground_r02_2.ps1'
        cmd = (
            f"$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}; "
            f"Write-Output 'PS1_R022_AST_OK'"
        )
        proc = subprocess.run(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd],
            capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('PS1_R022_AST_OK', proc.stdout)

        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            socket.create_connection(('api.github.com', 443), timeout=1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
