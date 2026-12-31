"""Targeted offline tests for AB84D B4.2a READY-only Coordinator.

All tests run strictly in temporary workspaces with synthetic fixture locks.
Never touches the real legacy workspace, real locks, Scheduler, sidecar.json,
GitHub API, or real agentapi.
"""
import ast
import hashlib
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import owner_review
import ready_only_coordinator as roc
import unified_live_candidate as ulc
from cutover_lock_gate import LOCKS
from metered_legacy_slot import slot
from plan_protocol import Invalid, canonical, digest

T0 = '2026-12-02T05:00:00Z'
T1 = '2026-12-02T05:01:00Z'
T_EXPIRED = '2026-11-30T11:49:08Z'
T_FUTURE = '2026-12-02T07:00:00Z'
CAND_HASH = 'b' * 64
PKG_DIR = Path(__file__).resolve().parent


def _sha_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _quiescent_ok():
    return {
        'scheduler_disabled': True,
        'legacy_pids': 0,
        'old_watcher_pid_absent': True,
    }


def _make_agentapi_bin(tmp_dir: Path) -> Path:
    bin_dir = tmp_dir / 'fake_bin'
    bin_dir.mkdir(exist_ok=True)
    if os.name == 'nt':
        cmd = bin_dir / 'agentapi.cmd'
        cmd.write_text('@echo off\r\nexit /b 99\r\n', encoding='ascii')
    else:
        sh = bin_dir / 'agentapi'
        sh.write_text('#!/bin/sh\nexit 99\n', encoding='ascii')
        sh.chmod(sh.stat().st_mode | stat.S_IEXEC)
    return bin_dir


def _build_fixture_env(tmp_dir: Path):
    """Build a complete synthetic offline legacy workspace + Sidecar project
    metadata + fake agentapi PATH stub inside a temporary directory.
    """
    legacy_root = tmp_dir / 'legacy_root'
    ws = legacy_root / 'AI_AGENT_BRIDGE_AB1_1A'
    state = ws / 'state'
    loop_dir = state / 'AB84_loop_service'
    job1 = loop_dir / 'jobs' / '1'
    arch = state / 'AB7_slot_archive'
    b41a = state / 'B41A_backup_20261201_2120'
    watch_dir = state / 'AB74_runtime_service'

    for d in (ws / 'inbox', ws / 'outbox', ws / 'config', job1, arch, b41a, watch_dir):
        d.mkdir(parents=True, exist_ok=True)

    # AB7_SLOT_RULES.md via legacy slot.prepare(ws)
    legacy_cfg = PKG_DIR / 'legacy' / 'config' / 'bridge.config.example.json'
    (ws / 'config' / 'bridge.config.example.json').write_bytes(legacy_cfg.read_bytes())
    slot.prepare(ws)

    # Synthetic legacy runtime file
    runtime_bytes = b'# synthetic legacy runtime fixture\n'
    (legacy_root / 'AB84_LOOP_SERVICE.py').write_bytes(runtime_bytes)

    # HALT fixture (immutable evidence with exact required reason)
    halt_bytes = json.dumps({'reason': 'REVIEW_REQUIRED_NO_RETRY', 'at': '2026-12-01T18:48:56+07:00'}).encode('utf-8')
    (loop_dir / 'halt.json').write_bytes(halt_bytes)

    # Expired legacy permit
    permit_bytes = json.dumps({'version': 1, 'expires_at': T_EXPIRED, 'max_jobs': 2}).encode('utf-8')
    (loop_dir / 'permit.json').write_bytes(permit_bytes)

    # Job 1 settled checkpoint (Issue #16, AB7-AB84-A)
    claim = {'issue': 16, 'task_id': 'AB7-AB84-A', 'nonce': '538bba641670d2c3becfbcabf22d0e78'}
    stop_ev = {'fullyIdle': True, 'terminationReason': 'NO_TOOL_CALL', 'conversationId': 'conv-16'}
    (job1 / 'arm.json').write_text(json.dumps(claim), encoding='utf-8')
    (job1 / 'ready.json').write_text(json.dumps(claim), encoding='utf-8')
    (job1 / 'released.json').write_text(json.dumps(claim), encoding='utf-8')
    (job1 / 'done.json').write_text(json.dumps({'claim': claim, 'stop': stop_ev}), encoding='utf-8')

    issue_arch_bytes = json.dumps({**claim, 'comment_id': 7275214119}).encode('utf-8')
    life_arch_bytes = json.dumps({
        'issue': 16,
        'comment_id': 7275214119,
        'evidence': {'state/AB74V32_stop.json': stop_ev},
    }).encode('utf-8')
    (arch / 'issue-16.json').write_bytes(issue_arch_bytes)
    (arch / 'lifecycle-16.json').write_bytes(life_arch_bytes)

    # B4.1a backup fixtures
    xml_bytes = b'<Task><Settings><Enabled>false</Enabled></Settings></Task>\n'
    manifest_bytes = json.dumps({'backup': 'B41A', 'scheduler': 'Disabled'}).encode('utf-8')
    (b41a / 'AI_AGENT_BRIDGE_RUNTIME_SERVICE.xml').write_bytes(xml_bytes)
    (b41a / 'manifest.json').write_bytes(manifest_bytes)

    # Fixture lock files (byte-0 length >= 1)
    for rel in LOCKS:
        (ws / rel).write_bytes(b'0')

    # Expected hashes for this synthetic fixture
    halt_sha = _sha_bytes(halt_bytes)
    expected_hashes = {
        'AB84_LOOP_SERVICE.py': _sha_bytes(runtime_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/AB84_loop_service/halt.json': halt_sha,
        'AI_AGENT_BRIDGE_AB1_1A/state/AB7_slot_archive/issue-16.json': _sha_bytes(issue_arch_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/AB7_slot_archive/lifecycle-16.json': _sha_bytes(life_arch_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/B41A_backup_20261201_2120/AI_AGENT_BRIDGE_RUNTIME_SERVICE.xml': _sha_bytes(xml_bytes),
        'AI_AGENT_BRIDGE_AB1_1A/state/B41A_backup_20261201_2120/manifest.json': _sha_bytes(manifest_bytes),
    }

    # Sidecar project metadata matching verifier.verify_runtime_project
    project_dir = tmp_dir / 'sidecar_projects'
    project_dir.mkdir(exist_ok=True)
    proj_id = '11111111-2222-4333-8444-555555555555'
    ws_resolved = ws.resolve()
    grants = [
        f'read_file({ws_resolved}/{slot.RULE})',
        f'read_file({ws_resolved}/{slot.IN})',
        f'write_file({ws_resolved}/{slot.OUT})',
    ]
    (project_dir / f'{proj_id}.json').write_text(
        json.dumps({
            'id': proj_id,
            'name': slot.SIDECAR,
            'projectResources': {'resources': [{'folderUri': ws_resolved.as_uri()}]},
            'permissionGrants': {'permissionGrants': {'allow': grants}, 'v2Migrated': True},
            'sidecar': {'sidecarId': slot.SIDECAR},
        }),
        encoding='utf-8',
    )

    bin_dir = _make_agentapi_bin(tmp_dir)
    watcher_env = dict(os.environ)
    watcher_env['PATH'] = str(bin_dir) + os.pathsep + watcher_env.get('PATH', '')
    watcher_env['ANTIGRAVITY_PROJECT_ID'] = proj_id
    watcher_env['ANTIGRAVITY_LS_ADDRESS'] = '127.0.0.1:0'
    watcher_env['ANTIGRAVITY_CSRF_TOKEN'] = 'synthetic-offline-csrf-token-only'

    return {
        'legacy_root': legacy_root.resolve(),
        'ws': ws_resolved,
        'loop_dir': loop_dir.resolve(),
        'project_dir': project_dir.resolve(),
        'watcher_env': watcher_env,
        'expected_hashes': expected_hashes,
        'halt_sha': halt_sha,
    }


def _make_coordinator(fx, *, quiescence_checker=_quiescent_ok, clock=lambda: T0):
    return roc.ReadyOnlyCoordinator(
        legacy_root=fx['legacy_root'],
        candidate_sha256=CAND_HASH,
        project_dir=fx['project_dir'],
        quiescence_checker=quiescence_checker,
        expected_hashes=fx['expected_hashes'],
        expected_halt_sha256=fx['halt_sha'],
        clock=clock,
    )


class TestReadyOnlyCoordinator(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Happy path: two-process READY-only handshake + Dual-to-Role handoff
    # ------------------------------------------------------------------
    def test_01_happy_path_two_process_dual_to_role_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)
            sdir = t / 'session_01'

            observed = {}

            def mid_hook(*, store, controller_lease, proc, ready_file, stop_file):
                observed['ctrl_lease'] = store.get_lease('controller')
                observed['watch_lease'] = store.get_lease('watcher')
                observed['snap'] = store.snapshot()
                observed['watch_busy'] = roc._is_lock_busy(fx['ws'] / LOCKS[1])
                observed['ctrl_busy_from_self_verified'] = controller_lease.verify(
                    expected_role='controller', expected_store=store
                )

            res = coord.run(
                session_dir=sdir,
                hold_seconds=10.0,
                session_timeout_seconds=20.0,
                watcher_env=fx['watcher_env'],
                mid_session_hook=mid_hook,
            )

            self.assertEqual(res['status'], 'READY_HANDSHAKE_COMPLETE_CLOSED')
            self.assertEqual(res['authority_terminal_status'], 'ABANDONED')
            self.assertTrue(res['watcher_db_lease_verified'])
            self.assertTrue(res['watcher_os_lock_verified'])
            self.assertTrue(res['controller_lease_released'])
            self.assertTrue(res['watcher_lease_released'])
            self.assertTrue(res['halt_preserved'])
            self.assertEqual(res['halt_sha256'], fx['halt_sha'])
            self.assertEqual(res['lock_file_integrity'], 'MATCH')
            self.assertFalse(res['real_adapter_enabled'])
            self.assertEqual(res['live_authorization'], 'DISABLED')
            self.assertEqual(res['github_requests'], 0)
            self.assertEqual(res['ai_dispatch'], 0)

            # Mid-session observations: dual roles held concurrently by 2 distinct PIDs
            self.assertTrue(observed['ctrl_lease']['active'])
            self.assertEqual(observed['ctrl_lease']['pid'], os.getpid())
            self.assertTrue(observed['watch_lease']['active'])
            self.assertEqual(observed['watch_lease']['pid'], res['watcher_pid'])
            self.assertNotEqual(observed['ctrl_lease']['pid'], observed['watch_lease']['pid'])
            self.assertTrue(observed['watch_busy'])
            self.assertTrue(observed['ctrl_busy_from_self_verified'])
            self.assertEqual(observed['snap']['status'], 'READY_NO_DISPATCH')
            self.assertIsNone(observed['snap']['permit'])
            self.assertIsNone(observed['snap']['active_reservation'])
            self.assertIsNone(observed['snap']['journal_path'])
            self.assertEqual([s['phase'] for s in observed['snap']['steps']], ['NEW', 'NEW'])

            # Post-shutdown: Authority DB closed in irreversible terminal state
            manifest = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            plan = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            reopened = ulc.AuthorityStore(manifest, plan)
            self.assertEqual(reopened.snapshot()['status'], 'ABANDONED')
            self.assertFalse(reopened.get_lease('controller')['active'])
            self.assertFalse(reopened.get_lease('watcher')['active'])
            with self.assertRaisesRegex(Invalid, 'ABANDONED'):
                reopened.check_restart_admission_gate(T1)

    # ------------------------------------------------------------------
    # 2. HALT preserved in READY-only while owner_review.local_slot remains strict
    # ------------------------------------------------------------------
    def test_02_halt_preserved_and_live_local_slot_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            # READY-only gate accepts exact HALT evidence
            ev = roc.verify_legacy_isolation_evidence(
                fx['legacy_root'],
                now=T0,
                quiescence_checker=_quiescent_ok,
                expected_hashes=fx['expected_hashes'],
                expected_halt_sha256=fx['halt_sha'],
            )
            self.assertTrue(ev['halt_preserved'])
            self.assertEqual(ev['halt_reason'], 'REVIEW_REQUIRED_NO_RETRY')
            self.assertEqual(ev['halt_sha256'], fx['halt_sha'])

            # Legacy LIVE gate owner_review.local_slot() MUST still reject HALT presence
            with self.assertRaisesRegex(Invalid, 'RUNTIME_HALTED_OR_STAGING'):
                owner_review.local_slot(fx['legacy_root'], T0)

    # ------------------------------------------------------------------
    # 3. HALT missing, wrong hash, wrong reason, or staging present -> BLOCKED
    # ------------------------------------------------------------------
    def test_03_halt_missing_wrong_hash_wrong_reason_or_staging_blocked(self):
        self.assertEqual(
            roc.EXPECTED_HALT_SHA256,
            'afe095b923a9fae93a734cde9bf4d602a0f34c30eabc69a7ef45ec6fb7ecddc0',
        )
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)

            # Default gate (production EXPECTED_HALT_SHA256) rejects non-matching fixture HALT
            with self.assertRaisesRegex(Invalid, 'HALT_HASH_MISMATCH'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                )

            # Wrong HALT reason rejected even if hash matches expected_halt_sha256
            bad_reason = json.dumps({'reason': 'OTHER_REASON'}).encode('utf-8')
            (fx['loop_dir'] / 'halt.json').write_bytes(bad_reason)
            bad_sha = _sha_bytes(bad_reason)
            bad_hashes = dict(fx['expected_hashes'])
            bad_hashes['AI_AGENT_BRIDGE_AB1_1A/state/AB84_loop_service/halt.json'] = bad_sha
            with self.assertRaisesRegex(Invalid, 'HALT_REASON_MISMATCH'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=bad_hashes,
                    expected_halt_sha256=bad_sha,
                )

            # Missing HALT rejected
            (fx['loop_dir'] / 'halt.json').unlink()
            with self.assertRaisesRegex(Invalid, 'HALT_MISSING'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                )

        # Staging directory present -> STAGING_PRESENT
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            (fx['loop_dir'] / 'staging').mkdir()
            with self.assertRaisesRegex(Invalid, 'STAGING_PRESENT'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                )

    # ------------------------------------------------------------------
    # 4. HALT tampered mid-session -> fail closed & HALT_RECONCILE_REQUIRED
    # ------------------------------------------------------------------
    def test_04_halt_modified_mid_session_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)
            sdir = t / 'session_04'

            def tamper_halt(**kwargs):
                (fx['loop_dir'] / 'halt.json').write_text('{"reason":"TAMPERED"}', encoding='utf-8')

            with self.assertRaisesRegex(Invalid, 'HALT_HASH_MISMATCH'):
                coord.run(
                    session_dir=sdir,
                    hold_seconds=10.0,
                    session_timeout_seconds=20.0,
                    watcher_env=fx['watcher_env'],
                    mid_session_hook=tamper_halt,
                )

            manifest = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            plan = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            reopened = ulc.AuthorityStore(manifest, plan)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertFalse(roc._is_lock_busy(fx['ws'] / LOCKS[0]))
            self.assertFalse(roc._is_lock_busy(fx['ws'] / LOCKS[1]))

    # ------------------------------------------------------------------
    # 5. Active (unexpired) legacy permit -> BLOCKED
    # ------------------------------------------------------------------
    def test_05_unexpired_legacy_permit_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            (fx['loop_dir'] / 'permit.json').write_text(
                json.dumps({'version': 1, 'expires_at': T_FUTURE, 'max_jobs': 2}),
                encoding='utf-8',
            )
            with self.assertRaisesRegex(Invalid, 'LEGACY_PERMIT_ACTIVE'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                )

    # ------------------------------------------------------------------
    # 6. Active slot file or pending job present -> BLOCKED
    # ------------------------------------------------------------------
    def test_06_active_slot_or_pending_job_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            (fx['ws'] / 'inbox/AB7-SLOT.task.json').write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(Invalid, 'ACTIVE_SLOT_PRESENT'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                )

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            (fx['loop_dir'] / 'jobs' / '2').mkdir()
            with self.assertRaisesRegex(Invalid, 'JOB_SEQUENCE_CHANGED'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                )

    # ------------------------------------------------------------------
    # 7. Lock busy, zero-byte/invalid, or missing/alias -> BLOCKED
    # ------------------------------------------------------------------
    def test_07_lock_busy_invalid_or_missing_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)
            # Another process holds watch.lock
            holder_code = (
                'import os, sys, time\n'
                'f = open(sys.argv[1], "r+b")\n'
                'if os.name == "nt":\n'
                '    import msvcrt; f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)\n'
                'else:\n'
                '    import fcntl; fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)\n'
                'print("HELD", flush=True)\n'
                'time.sleep(10)\n'
            )
            proc = subprocess.Popen(
                [sys.executable, '-c', holder_code, str(fx['ws'] / LOCKS[1])],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                line = proc.stdout.readline().strip()
                self.assertEqual(line, 'HELD')
                with self.assertRaisesRegex(Invalid, 'LEGACY_LOCK_BUSY'):
                    coord.run(
                        session_dir=t / 'session_07_busy',
                        hold_seconds=3.0,
                        session_timeout_seconds=10.0,
                        watcher_env=fx['watcher_env'],
                    )
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                proc.stdout.close()
                proc.stderr.close()

        # Zero-byte lock file rejected
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            (fx['ws'] / LOCKS[0]).write_bytes(b'')
            with self.assertRaisesRegex(Invalid, 'LOCK_FILE_INVALID'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                )

        # Missing lock file rejected
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            (fx['ws'] / LOCKS[1]).unlink()
            with self.assertRaisesRegex(Invalid, 'FILE_MISSING'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                )

    # ------------------------------------------------------------------
    # 8. Watcher fails to READY or reports wrong role/session/lease -> BLOCKED
    # ------------------------------------------------------------------
    def test_08_watcher_not_ready_or_wrong_identity_blocked(self):
        # 8a: Watcher exits immediately without READY (missing Sidecar context)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)
            bad_env = dict(fx['watcher_env'])
            bad_env.pop('ANTIGRAVITY_CSRF_TOKEN', None)
            with self.assertRaisesRegex(Invalid, 'WATCHER_READY_TIMEOUT_OR_FAILED'):
                coord.run(
                    session_dir=t / 'session_08a',
                    hold_seconds=2.0,
                    session_timeout_seconds=8.0,
                    watcher_env=bad_env,
                )

        # 8b: Watcher reports wrong role in ready payload
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)

            def bad_role_launcher(*, manifest_path, ready_file, stop_file, **kwargs):
                code = (
                    'import json, os, pathlib, sys, time; '
                    'm = json.loads(pathlib.Path(sys.argv[1]).read_text()); '
                    'pathlib.Path(sys.argv[2]).write_text(json.dumps({'
                    '"status":"READY_NO_DISPATCH","persistent_ready":True,"lease_held":True,'
                    '"role":"controller","pid":os.getpid(),"lease_id":"0"*32,'
                    '"session_id":m["session_id"],"real_adapter_enabled":False,'
                    '"live_authorization":"DISABLED","github_requests":0,"ai_dispatch":0})); '
                    'time.sleep(5)'
                )
                return subprocess.Popen(
                    [sys.executable, '-c', code, str(manifest_path), str(ready_file)],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )

            with self.assertRaisesRegex(Invalid, 'WATCHER_ROLE_MISMATCH'):
                coord.run(
                    session_dir=t / 'session_08b',
                    hold_seconds=3.0,
                    session_timeout_seconds=10.0,
                    watcher_launcher=bad_role_launcher,
                )

    # ------------------------------------------------------------------
    # 9. Stale ready-file or forged ready-file without OS lock -> BLOCKED
    # ------------------------------------------------------------------
    def test_09_stale_or_forged_ready_file_blocked(self):
        # 9a: Stale ready-file already exists before launch
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)
            created = roc.create_fresh_ready_session(
                session_dir=t / 'session_09a',
                workspace=fx['ws'],
                candidate_sha256=CAND_HASH,
                now=T0,
            )
            (created['session_dir'] / 'watcher.ready.json').write_text('{"stale":true}', encoding='utf-8')
            with self.assertRaisesRegex(Invalid, 'STALE_READY_FILE_FORBIDDEN'):
                coord.run(
                    existing_session=created,
                    hold_seconds=3.0,
                    session_timeout_seconds=10.0,
                    watcher_env=fx['watcher_env'],
                )

        # 9b: Forged ready-file + fake DB lease record WITHOUT actually holding OS watch.lock
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)

            def forged_launcher(*, manifest_path, plan_path, ready_file, **kwargs):
                code = (
                    'import json, os, pathlib, sys, time, uuid; '
                    'import unified_live_candidate as ulc; '
                    'm = json.loads(pathlib.Path(sys.argv[1]).read_text()); '
                    'p = json.loads(pathlib.Path(sys.argv[2]).read_text()); '
                    'st = ulc.AuthorityStore(m, p); '
                    'lid = str(uuid.uuid4()); '
                    'st.record_lease("watcher", lid, m["watcher_role_id"], os.getpid(), active=True); '
                    'pathlib.Path(sys.argv[3]).write_text(json.dumps({'
                    '"status":"READY_NO_DISPATCH","persistent_ready":True,"lease_held":True,'
                    '"role":"watcher","pid":os.getpid(),"lease_id":lid,'
                    '"session_id":m["session_id"],"real_adapter_enabled":False,'
                    '"live_authorization":"DISABLED","github_requests":0,"ai_dispatch":0})); '
                    'time.sleep(5)'
                )
                return subprocess.Popen(
                    [sys.executable, '-B', '-c', code, str(manifest_path), str(plan_path), str(ready_file)],
                    cwd=str(PKG_DIR),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )

            with self.assertRaisesRegex(Invalid, 'WATCHER_OS_LOCK_NOT_HELD'):
                coord.run(
                    session_dir=t / 'session_09b',
                    hold_seconds=3.0,
                    session_timeout_seconds=10.0,
                    watcher_launcher=forged_launcher,
                )

    # ------------------------------------------------------------------
    # 10. Bounded timeout (>15s hold, >30s session, shutdown timeout)
    # ------------------------------------------------------------------
    def test_10_timeout_bounds_and_shutdown_timeout_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)

            with self.assertRaisesRegex(Invalid, 'HOLD_SECONDS_OUT_OF_RANGE'):
                coord.run(session_dir=t / 's10a', hold_seconds=15.1, session_timeout_seconds=20.0)

            with self.assertRaisesRegex(Invalid, 'SESSION_TIMEOUT_OUT_OF_RANGE'):
                coord.run(session_dir=t / 's10b', hold_seconds=5.0, session_timeout_seconds=31.0)

            # Watcher ignores stop-file -> WATCHER_SHUTDOWN_TIMEOUT, fails closed
            def unresponsive_launcher(*, manifest_path, plan_path, ready_file, **kwargs):
                code = (
                    'import json, os, pathlib, sys, time\n'
                    'import unified_live_candidate as ulc\n'
                    'm = json.loads(pathlib.Path(sys.argv[1]).read_text())\n'
                    'p = json.loads(pathlib.Path(sys.argv[2]).read_text())\n'
                    'st = ulc.AuthorityStore(m, p)\n'
                    'lp = ulc.canonical_role_lock_path(m["workspace_path"], "watcher")\n'
                    'with ulc.LiveRoleLease(lp, "watcher", m["session_id"], m["authority_db_uuid"], store=st) as lease:\n'
                    '    pathlib.Path(sys.argv[3]).write_text(json.dumps({\n'
                    '        "status":"READY_NO_DISPATCH","persistent_ready":True,"lease_held":True,\n'
                    '        "role":"watcher","pid":os.getpid(),"lease_id":lease.lease_id,\n'
                    '        "session_id":m["session_id"],"real_adapter_enabled":False,\n'
                    '        "live_authorization":"DISABLED","github_requests":0,"ai_dispatch":0}))\n'
                    '    time.sleep(10)\n'
                )
                return subprocess.Popen(
                    [sys.executable, '-B', '-c', code, str(manifest_path), str(plan_path), str(ready_file)],
                    cwd=str(PKG_DIR),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )

            sdir = t / 's10c'
            with self.assertRaisesRegex(Invalid, 'WATCHER_SHUTDOWN_TIMEOUT'):
                coord.run(
                    session_dir=sdir,
                    hold_seconds=1.0,
                    session_timeout_seconds=3.5,
                    watcher_launcher=unresponsive_launcher,
                )
            manifest = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            plan = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            self.assertEqual(ulc.AuthorityStore(manifest, plan).snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    # ------------------------------------------------------------------
    # 11. Crash / interrupted session & restart rejection
    # ------------------------------------------------------------------
    def test_11_crash_interrupted_session_rejected_on_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            created = roc.create_fresh_ready_session(
                session_dir=t / 'session_11',
                workspace=fx['ws'],
                candidate_sha256=CAND_HASH,
                now=T0,
            )
            # Simulate hard crash leaving an active lease record behind
            created['store'].record_lease(
                'controller', 'crashed-lease-id-123456', created['manifest']['controller_role_id'], 99999, active=True
            )
            coord = _make_coordinator(fx, clock=lambda: T1)
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                coord.run(
                    existing_session=created,
                    hold_seconds=3.0,
                    session_timeout_seconds=10.0,
                    watcher_env=fx['watcher_env'],
                )
            reopened = ulc.AuthorityStore(created['manifest'], created['plan'])
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    # ------------------------------------------------------------------
    # 12. Authority DB wrong identity or already terminal -> BLOCKED
    # ------------------------------------------------------------------
    def test_12_authority_db_wrong_identity_or_terminal_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            created = roc.create_fresh_ready_session(
                session_dir=t / 'session_12a',
                workspace=fx['ws'],
                candidate_sha256=CAND_HASH,
                now=T0,
            )
            # Terminal session cannot be reused
            created['store'].close_on_exit(T0, abandoned=True)
            coord = _make_coordinator(fx, clock=lambda: T1)
            with self.assertRaisesRegex(Invalid, 'ABANDONED'):
                coord.run(
                    existing_session=created,
                    hold_seconds=3.0,
                    session_timeout_seconds=10.0,
                    watcher_env=fx['watcher_env'],
                )

            # Wrong DB UUID identity in manifest rejected
            created2 = roc.create_fresh_ready_session(
                session_dir=t / 'session_12b',
                workspace=fx['ws'],
                candidate_sha256=CAND_HASH,
                now=T0,
            )
            bad_session = dict(created2)
            bad_manifest = dict(created2['manifest'])
            bad_manifest['authority_db_uuid'] = '00000000-0000-4000-8000-000000000000'
            bad_session['manifest'] = bad_manifest
            with self.assertRaisesRegex(Invalid, 'DB_IDENTITY_MISMATCH'):
                coord.run(
                    existing_session=bad_session,
                    hold_seconds=3.0,
                    session_timeout_seconds=10.0,
                    watcher_env=fx['watcher_env'],
                )

    # ------------------------------------------------------------------
    # 13. Zero network / POST / AI dispatch paths (AST + runtime guard)
    # ------------------------------------------------------------------
    def test_13_no_network_post_or_ai_dispatch_paths(self):
        src = (PKG_DIR / 'ready_only_coordinator.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        forbidden_names = {
            'urllib', 'http', 'socket', 'requests',
            'UnifiedMeteredTransport', 'Publisher', 'ResultPublisher',
            'UnifiedController', 'UnifiedWatcher',
            'activate_permit', 'verify_live_bounded_consent', 'verify_rehearsal_bounded_consent',
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split('.')[0], forbidden_names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    self.assertNotIn(node.module.split('.')[0], forbidden_names)
                for alias in node.names:
                    self.assertNotIn(alias.name, forbidden_names)
            elif isinstance(node, ast.Attribute):
                self.assertNotIn(node.attr, {'dispatch_step', 'activate_permit', 'begin_step', 'finish_step'})

        # Runtime guard: forbid any socket connection during full handshake
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)
            with patch.object(socket, 'create_connection', side_effect=AssertionError('NETWORK_FORBIDDEN')):
                res = coord.run(
                    session_dir=t / 'session_13',
                    hold_seconds=5.0,
                    session_timeout_seconds=15.0,
                    watcher_env=fx['watcher_env'],
                )
            self.assertEqual(res['github_requests'], 0)
            self.assertEqual(res['ai_dispatch'], 0)
            self.assertEqual(res['live_authorization'], 'DISABLED')

    # ------------------------------------------------------------------
    # 14. Baseline R03 integrity unchanged (129/129 byte-identical)
    # ------------------------------------------------------------------
    def test_14_baseline_r03_integrity_unmodified(self):
        r03_sums = PKG_DIR / 'R03_BASELINE_SHA256SUMS.txt'
        self.assertTrue(r03_sums.is_file(), 'R03_BASELINE_SHA256SUMS.txt missing')
        self.assertEqual(
            hashlib.sha256(r03_sums.read_bytes()).hexdigest(),
            'ef0bc74114723e2c6f4b204c00f766ee1931749353eff18b6f91aa8e04f313af',
        )
        lines = [l.strip() for l in r03_sums.read_text(encoding='utf-8').splitlines() if l.strip()]
        self.assertEqual(len(lines), 129)
        orig_r03 = Path(r'D:\AI-SYSTEM\AB84D_UNIFIED_LIVE_CANDIDATE_V1_R03')
        for line in lines:
            expected_h, rel = line.split(None, 1)
            rel = rel.lstrip('*')
            local_p = PKG_DIR / rel
            self.assertTrue(local_p.is_file(), f'Missing R03 file in B42 package: {rel}')
            self.assertEqual(hashlib.sha256(local_p.read_bytes()).hexdigest(), expected_h, f'Modified R03 file: {rel}')
            if orig_r03.is_dir():
                orig_p = orig_r03 / rel
                self.assertTrue(orig_p.is_file(), f'Missing file in original R03: {rel}')
                self.assertEqual(hashlib.sha256(orig_p.read_bytes()).hexdigest(), expected_h, f'Original R03 altered: {rel}')

    # ------------------------------------------------------------------
    # Extra safety guard: real legacy workspace blocked by default
    # ------------------------------------------------------------------
    def test_15_real_legacy_workspace_blocked_by_default(self):
        real_root = Path(r'D:\AI-SYSTEM')
        if (real_root / 'AI_AGENT_BRIDGE_AB1_1A').is_dir():
            with self.assertRaisesRegex(Invalid, 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_OFFLINE_MODE'):
                roc.verify_legacy_isolation_evidence(real_root, now=T0, quiescence_checker=_quiescent_ok)


if __name__ == '__main__':
    unittest.main()
