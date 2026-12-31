"""Targeted Isolated Tests for AB84D-R05-1-ORCHESTRATION-R02-2-1 (Cleanup & Orchestration Safety Gates)."""
from __future__ import annotations

import hashlib
import io
import json
import msvcrt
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
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

R02_2_1_DIR = Path(__file__).resolve().parent
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
PREP_DIR = Path(r'D:\AI-SYSTEM\AB84D_R05_1_SESSION_PREP_R01')

for _p in (str(R05_1_DIR / 'offline_test_guard'), str(R05_1_DIR), str(PREP_DIR), str(R02_2_1_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_1_DIR)

from final_runtime_entrypoints import READY_FILE, _admit_ready_role_once
from plan_protocol import Invalid, canonical
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest
from provenance_store_v3 import ProvenanceStoreV3
from unified_live_candidate import AuthorityStore, IndependentAnchor, LiveRoleLease, canonical_role_lock_path
from prepare_proposal_bound_r05_session import PINNED_R05_1_MANIFEST_SHA256, prepare_proposal_bound_session
from sidecar_session_binding import (
    bind_sidecar_for_operational_watcher,
    main as helper_main,
    verify_cleanup_and_restore,
)


class _FixedClock:
    def __init__(self, ts: str):
        self._ts = ts

    def now_utc(self) -> str:
        return self._ts


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


class TestOrchestrationR0221(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_orch_r0221_'))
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
            'task_id': 'SYNTH-R0221',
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

        self.sidecar_path = self.tmp / 'sidecar.json'
        self.orig_sidecar_bytes = (json.dumps({
            'command': sys.executable,
            'args': ['-B', 'disposable_watcher_entrypoint.py'],
            'restart_policy': 'never',
            'display_name': 'AB84D Ready Probe Once',
        }, indent=2) + '\n').encode('utf-8')
        self.sidecar_path.write_bytes(self.orig_sidecar_bytes)
        self.orig_sidecar_sha = _sha256_bytes(self.orig_sidecar_bytes)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _prepare_session(self, name: str, task_id: str, issue_num: int) -> tuple[Path, dict]:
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
            issue_id=98000 + issue_num,
            issue_number=issue_num,
            payload_sha256=_sha256_bytes(raw),
            canonical_digest=canonical_digest(obj),
            expires_at='2027-01-31T23:59:59Z',
        )
        sdir = self.trusted_root / name
        prepare_proposal_bound_session(
            session_dir=sdir,
            proposal_task_id=task_id,
            expected_candidate_manifest_sha256=PINNED_R05_1_MANIFEST_SHA256,
            workspace_dir=self.ws_dir,
            candidate_dir=R05_1_DIR,
            trusted_authority_root=self.trusted_root,
            trusted_pin_path=self.pin_path,
            expected_pin_sha256=self.pin_sha,
        )
        return sdir, json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))

    def test_01_verify_cleanup_passes_after_real_watcher_stop_and_sidecar_restore(self):
        sdir, meta = self._prepare_session('sess_clean_pass', 'SYNTH-R0221-001', 1)
        manifest, plan = meta['manifest'], meta['plan']
        bk = sdir / 'sidecar.bak.json'
        bind_sidecar_for_operational_watcher(
            sidecar_path=self.sidecar_path,
            backup_path=bk,
            python_exe=sys.executable,
            watcher_script=R05_1_DIR / 'launch_operational_watcher.py',
            session_dir=sdir,
        )
        store = AuthorityStore(manifest, plan, anchor=IndependentAnchor(sdir / 'anchor.db'))
        ctrl_lease = LiveRoleLease(
            canonical_role_lock_path(store.workspace, 'controller'),
            'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
        )
        _admit_ready_role_once(
            store, role='controller', attempt_id=str(uuid.uuid4()),
            pid=os.getpid(), lease_id=ctrl_lease.lease_id, nonce='b' * 32, now=self.now_str,
        )
        ctrl_lease.acquire()

        runner = (
            "import json, sys; from pathlib import Path\n"
            f"sys.path.insert(0, r'{R05_1_DIR}')\n"
            "from final_runtime_entrypoints import run_operational_watcher\n"
            "sdir = Path(sys.argv[1])\n"
            "meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))\n"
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
        proc = subprocess.Popen([sys.executable, '-B', '-c', runner, str(sdir)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        try:
            deadline = time.monotonic() + 15.0
            while not (sdir / READY_FILE).is_file():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.05)
            # Release controller lease as Controller exit does, then run verify-cleanup
            ctrl_lease.release()
            res = verify_cleanup_and_restore(
                session_dir=sdir,
                sidecar_path=self.sidecar_path,
                backup_path=bk,
                expected_baseline_sha256=self.orig_sidecar_sha,
                timeout_seconds=10.0,
            )
            out, err = proc.communicate(timeout=10.0)
            self.assertEqual(proc.returncode, 0, msg=err)
            self.assertEqual(res['status'], 'CLEANUP_VERIFIED')
            self.assertTrue(res['watcher_lease_released'])
            self.assertTrue(res['both_locks_free'])
            self.assertTrue(res['sidecar_restored_verified'])
            self.assertEqual(self.sidecar_path.read_bytes(), self.orig_sidecar_bytes)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5.0)
            ctrl_lease.release()

    def test_02_verify_cleanup_fails_closed_when_lock_stays_busy(self):
        sdir, _ = self._prepare_session('sess_busy_lock', 'SYNTH-R0221-002', 2)
        bk = sdir / 'sidecar.bak.json'
        bind_sidecar_for_operational_watcher(
            sidecar_path=self.sidecar_path, backup_path=bk,
            python_exe=sys.executable, watcher_script=R05_1_DIR / 'launch_operational_watcher.py',
            session_dir=sdir,
        )
        watch_lock = self.ws_dir / 'state' / 'AB74_runtime_service' / 'watch.lock'
        with watch_lock.open('r+b') as fh:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            try:
                out_b, err_b = io.StringIO(), io.StringIO()
                with redirect_stdout(out_b), redirect_stderr(err_b):
                    rc = helper_main([
                        'verify-cleanup',
                        '--session-dir', str(sdir),
                        '--sidecar-path', str(self.sidecar_path),
                        '--backup-path', str(bk),
                        '--expected-baseline-sha256', self.orig_sidecar_sha,
                        '--timeout-seconds', '0.3',
                    ])
                self.assertEqual(rc, 2)
                self.assertIn('CLEANUP_STOP_OR_LOCKS_NOT_FREE', err_b.getvalue())
                # Even on lock failure, sidecar.json was still safely restored!
                self.assertEqual(self.sidecar_path.read_bytes(), self.orig_sidecar_bytes)
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)

    def test_03_verify_cleanup_fails_closed_when_lease_remains_active(self):
        sdir, _ = self._prepare_session('sess_active_lease', 'SYNTH-R0221-003', 3)
        bk = sdir / 'sidecar.bak.json'
        bind_sidecar_for_operational_watcher(
            sidecar_path=self.sidecar_path, backup_path=bk,
            python_exe=sys.executable, watcher_script=R05_1_DIR / 'launch_operational_watcher.py',
            session_dir=sdir,
        )
        c = sqlite3.connect(str(sdir / 'authority.db'))
        try:
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['leases']['watcher'] = {'active': True, 'pid': 99999, 'lease_id': 'stuck', 'role_id': 'r'}
            c.execute('UPDATE meta SET record=? WHERE id=1;', (canonical(rec),))
            c.commit()
        finally:
            c.close()

        with self.assertRaisesRegex(Invalid, 'CLEANUP_STOP_OR_LOCKS_NOT_FREE'):
            verify_cleanup_and_restore(
                session_dir=sdir, sidecar_path=self.sidecar_path, backup_path=bk,
                expected_baseline_sha256=self.orig_sidecar_sha, timeout_seconds=0.3,
            )

    def test_04_verify_cleanup_fails_closed_on_tampered_sidecar_backup(self):
        sdir, _ = self._prepare_session('sess_bad_bak', 'SYNTH-R0221-004', 4)
        bk = sdir / 'sidecar.bak.json'
        bind_sidecar_for_operational_watcher(
            sidecar_path=self.sidecar_path, backup_path=bk,
            python_exe=sys.executable, watcher_script=R05_1_DIR / 'launch_operational_watcher.py',
            session_dir=sdir,
        )
        bk.write_bytes(b'{"tampered":true}\n')
        out_b, err_b = io.StringIO(), io.StringIO()
        with redirect_stdout(out_b), redirect_stderr(err_b):
            rc = helper_main([
                'verify-cleanup',
                '--session-dir', str(sdir),
                '--sidecar-path', str(self.sidecar_path),
                '--backup-path', str(bk),
                '--expected-baseline-sha256', self.orig_sidecar_sha,
                '--timeout-seconds', '0.3',
            ])
        self.assertEqual(rc, 2)
        self.assertIn('SIDECAR_BACKUP_HASH_MISMATCH', err_b.getvalue())

    def test_05_ps1_r02_2_1_ast_and_safety_gate_contracts(self):
        ps1 = R02_2_1_DIR / 'run_r05_1_pilot_foreground_r02_2_1.ps1'
        txt = ps1.read_text(encoding='utf-8')
        self.assertIn('SIDECAR_VISIBLY_BOUND', txt)
        self.assertIn('verify-cleanup', txt)
        self.assertIn('CLEANUP_VERIFICATION_FAILED', txt)
        self.assertNotIn('| Out-Null', txt)

        cmd = (
            f"$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}; "
            f"Write-Output 'PS1_R0221_AST_OK'"
        )
        proc = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd], capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('PS1_R0221_AST_OK', proc.stdout)

        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            socket.create_connection(('api.github.com', 443), timeout=1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
