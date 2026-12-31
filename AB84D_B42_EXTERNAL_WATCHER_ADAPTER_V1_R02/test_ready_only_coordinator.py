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


def _make_agentapi_bin(tmp_dir: Path):
    bin_dir = tmp_dir / 'fake_bin'
    bin_dir.mkdir(exist_ok=True)
    canary_log = tmp_dir / 'agentapi_invocations.log'
    if os.name == 'nt':
        cmd = bin_dir / 'agentapi.cmd'
        cmd.write_text(f'@echo off\r\necho INVOKED>>"{canary_log}"\r\nexit /b 99\r\n', encoding='ascii')
    else:
        sh = bin_dir / 'agentapi'
        sh.write_text(f'#!/bin/sh\necho INVOKED >> "{canary_log}"\nexit 99\n', encoding='ascii')
        sh.chmod(sh.stat().st_mode | stat.S_IEXEC)
    return bin_dir, canary_log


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

    bin_dir, canary_log = _make_agentapi_bin(tmp_dir)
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
        'canary_log': canary_log,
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

    # ------------------------------------------------------------------
    # 16. E01: Legacy permit mandatory, strict schema, immutable across session
    # ------------------------------------------------------------------
    def test_16_e01_missing_bad_schema_or_mutated_legacy_permit_blocked(self):
        # Missing permit.json rejected (must NOT report permit_expired=True)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            (fx['loop_dir'] / 'permit.json').unlink()
            with self.assertRaisesRegex(Invalid, 'LEGACY_PERMIT_MISSING'):
                _make_coordinator(fx).run(
                    session_dir=t / 's16a',
                    watcher_env=fx['watcher_env'],
                    hold_seconds=2.0,
                    session_timeout_seconds=8.0,
                )

        # Malformed permit schema rejected
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            (fx['loop_dir'] / 'permit.json').write_text(
                json.dumps({'version': 1, 'expires_at': T_EXPIRED, 'max_jobs': 99}),
                encoding='utf-8',
            )
            with self.assertRaisesRegex(Invalid, 'LEGACY_PERMIT_SHAPE_INVALID'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                )

        # Permit mutated mid-session -> LEGACY_PERMIT_CHANGED & HALT_RECONCILE_REQUIRED
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 's16c'

            def mutate_permit(**kw):
                # Same historical expiry & schema, mutated bytes/formatting -> hash changes
                (fx['loop_dir'] / 'permit.json').write_text(
                    json.dumps({'version': 1, 'expires_at': T_EXPIRED, 'max_jobs': 2}, indent=2),
                    encoding='utf-8',
                )

            with self.assertRaisesRegex(Invalid, 'LEGACY_PERMIT_CHANGED'):
                _make_coordinator(fx).run(
                    session_dir=sdir,
                    watcher_env=fx['watcher_env'],
                    hold_seconds=5.0,
                    session_timeout_seconds=15.0,
                    mid_session_hook=mutate_permit,
                )
            m = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            p = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            self.assertEqual(ulc.AuthorityStore(m, p).snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    # ------------------------------------------------------------------
    # 17. E02: Controlled shutdown rejects pre-STOP exit & hold-window exhaustion
    # ------------------------------------------------------------------
    def test_17_e02_watcher_exited_before_stop_or_hold_exhausted_rejected(self):
        # Watcher naturally exits before STOP is issued -> WATCHER_EXITED_BEFORE_STOP
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 's17a'

            def wait_natural_exit(**kw):
                kw['proc'].wait(timeout=5)

            with self.assertRaisesRegex(Invalid, 'WATCHER_EXITED_BEFORE_STOP'):
                _make_coordinator(fx).run(
                    session_dir=sdir,
                    watcher_env=fx['watcher_env'],
                    hold_seconds=1.0,
                    session_timeout_seconds=8.0,
                    mid_session_hook=wait_natural_exit,
                )
            m = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            p = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            snap = ulc.AuthorityStore(m, p).snapshot()
            self.assertEqual(snap['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertEqual(snap['halt_reason'], 'WATCHER_EXITED_BEFORE_STOP')

        # Hold window nearly exhausted before STOP -> WATCHER_HOLD_WINDOW_EXHAUSTED_BEFORE_STOP
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 's17b'

            def delay_into_margin(**kw):
                time.sleep(1.75)

            with self.assertRaisesRegex(Invalid, 'WATCHER_HOLD_WINDOW_EXHAUSTED_BEFORE_STOP'):
                _make_coordinator(fx).run(
                    session_dir=sdir,
                    watcher_env=fx['watcher_env'],
                    hold_seconds=2.0,
                    session_timeout_seconds=8.0,
                    mid_session_hook=delay_into_margin,
                )

    # ------------------------------------------------------------------
    # 18. E03: Single monotonic deadline & unverified cleanup -> BLOCKED_UNCERTAIN_NO_RETRY
    # ------------------------------------------------------------------
    def test_18_e03_single_monotonic_deadline_and_unverified_cleanup(self):
        # Delayed post-evidence quiescence exceeds configured 2s deadline
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 's18a'
            calls = 0

            def slow_post_q():
                nonlocal calls
                calls += 1
                if calls == 4:
                    time.sleep(2.5)
                return _quiescent_ok()

            with self.assertRaisesRegex(Invalid, 'SESSION_TIMEOUT_EXCEEDED'):
                _make_coordinator(fx, quiescence_checker=slow_post_q).run(
                    session_dir=sdir,
                    watcher_env=fx['watcher_env'],
                    hold_seconds=1.0,
                    session_timeout_seconds=2.0,
                )
            m = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            p = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            self.assertEqual(ulc.AuthorityStore(m, p).snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

        # Unverified child exit during emergency cleanup -> BLOCKED_UNCERTAIN_NO_RETRY
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 's18b'
            captured = {}

            def fail_mid(**kw):
                captured['proc'] = kw['proc']
                raise Invalid('SYNTHETIC_MID_FAILURE')

            try:
                with patch.object(roc.ReadyOnlyCoordinator, '_emergency_cleanup_child', return_value=False):
                    with self.assertRaisesRegex(Invalid, 'BLOCKED_UNCERTAIN_NO_RETRY'):
                        _make_coordinator(fx).run(
                            session_dir=sdir,
                            watcher_env=fx['watcher_env'],
                            hold_seconds=1.5,
                            session_timeout_seconds=8.0,
                            mid_session_hook=fail_mid,
                        )
            finally:
                p_child = captured.get('proc')
                if p_child is not None and p_child.poll() is None:
                    p_child.kill()
                    p_child.wait(timeout=5)
            m = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            p = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            snap = ulc.AuthorityStore(m, p).snapshot()
            self.assertEqual(snap['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertEqual(snap['halt_reason'], 'CLEANUP_CHILD_EXIT_UNVERIFIED_BLOCKED_UNCERTAIN_NO_RETRY')

    # ------------------------------------------------------------------
    # 19. E04: Post-shutdown HALT tamper persists HALT_RECONCILE_REQUIRED (not ABANDONED)
    # ------------------------------------------------------------------
    def test_19_e04_post_shutdown_halt_tamper_persists_halt_reconcile(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 's19'
            calls = 0

            def tamper_on_post():
                nonlocal calls
                calls += 1
                if calls == 4:
                    (fx['loop_dir'] / 'halt.json').write_text('{"reason":"post-tamper"}', encoding='utf-8')
                return _quiescent_ok()

            with self.assertRaisesRegex(Invalid, 'HALT_HASH_MISMATCH'):
                _make_coordinator(fx, quiescence_checker=tamper_on_post).run(
                    session_dir=sdir,
                    watcher_env=fx['watcher_env'],
                    hold_seconds=3.0,
                    session_timeout_seconds=10.0,
                )
            m = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            p = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            snap = ulc.AuthorityStore(m, p).snapshot()
            self.assertEqual(snap['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertEqual(snap['halt_reason'], 'HALT_HASH_MISMATCH')

    # ------------------------------------------------------------------
    # 20. E05: Single-use admission (stale READY, stale STOP, pre-lease crash, wrong-identity DB untouched)
    # ------------------------------------------------------------------
    def test_20_e05_single_use_admission_stale_receipts_and_pre_lease_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            coord = _make_coordinator(fx)

            # 20a: Stale READY file transitions DB to HALT_RECONCILE_REQUIRED (single-use)
            c1 = roc.create_fresh_ready_session(
                session_dir=t / 's20a', workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            (c1['session_dir'] / 'watcher.ready.json').write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(Invalid, 'STALE_READY_FILE_FORBIDDEN'):
                coord.run(existing_session=c1, watcher_env=fx['watcher_env'], hold_seconds=2.0, session_timeout_seconds=8.0)
            self.assertEqual(c1['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

            # 20b: Stale STOP file transitions DB to HALT_RECONCILE_REQUIRED
            c2 = roc.create_fresh_ready_session(
                session_dir=t / 's20b', workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            (c2['session_dir'] / 'watcher.stop').write_text('stale', encoding='utf-8')
            with self.assertRaisesRegex(Invalid, 'STALE_STOP_FILE_FORBIDDEN'):
                coord.run(existing_session=c2, watcher_env=fx['watcher_env'], hold_seconds=2.0, session_timeout_seconds=8.0)
            self.assertEqual(c2['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

            # 20c: Pre-lease crash (session.admitted exists, no active lease) -> HALT_RECONCILE_REQUIRED
            c3 = roc.create_fresh_ready_session(
                session_dir=t / 's20c', workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            (c3['session_dir'] / 'session.admitted').write_text('{}', encoding='utf-8')
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                coord.run(existing_session=c3, watcher_env=fx['watcher_env'], hold_seconds=2.0, session_timeout_seconds=8.0)
            snap3 = c3['store'].snapshot()
            self.assertEqual(snap3['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertEqual(snap3['halt_reason'], 'INTERRUPTED_BEFORE_LEASE_ACQUISITION')

            # 20d: Wrong-identity DB is rejected WITHOUT mutating the unrelated DB
            c4 = roc.create_fresh_ready_session(
                session_dir=t / 's20d', workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            db_before = c4['authority_db_path'].read_bytes()
            bad_sess = dict(c4)
            bad_m = dict(c4['manifest'])
            bad_m['session_id'] = '00000000-0000-4000-8000-000000000001'
            bad_sess['manifest'] = bad_m
            with self.assertRaisesRegex(Invalid, 'SESSION_ID_MISMATCH'):
                coord.run(existing_session=bad_sess, watcher_env=fx['watcher_env'], hold_seconds=2.0, session_timeout_seconds=8.0)
            self.assertEqual(c4['authority_db_path'].read_bytes(), db_before)

    # ------------------------------------------------------------------
    # 21. Hardening #1: Package manifest integrity check at admission
    # ------------------------------------------------------------------
    def test_21_hardening_package_manifest_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            # Mismatched expected manifest hash rejected at admission
            with patch.object(roc, 'package_hash', return_value='f' * 64):
                coord = roc.ReadyOnlyCoordinator(
                    legacy_root=fx['legacy_root'],
                    candidate_sha256=CAND_HASH,
                    project_dir=fx['project_dir'],
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                    clock=lambda: T0,
                    verify_package=True,
                )
                with self.assertRaisesRegex(Invalid, 'PACKAGE_MANIFEST_HASH_MISMATCH'):
                    coord.run(session_dir=t / 's21', watcher_env=fx['watcher_env'], hold_seconds=2.0, session_timeout_seconds=8.0)

    # ------------------------------------------------------------------
    # 22. Hardening #2 & #3: Lock identity binding & contention vs I/O error classification
    # ------------------------------------------------------------------
    def test_22_hardening_lock_identity_and_error_classification(self):
        # Unrelated I/O error is NOT misclassified as lock contention
        self.assertFalse(roc._is_lock_contention_oserror(OSError(9, 'Bad file descriptor')))
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            base_snap = roc.capture_lock_integrity(fx['ws'], read_bytes=True)
            # Modifying lock file size triggers LOCK_IDENTITY_CHANGED
            (fx['ws'] / LOCKS[0]).write_bytes(b'01')
            with self.assertRaisesRegex(Invalid, 'LOCK_IDENTITY_CHANGED'):
                roc._verify_lock_identities(fx['ws'], base_snap)

    # ------------------------------------------------------------------
    # 23. Hardening #4 & #6: Child boundary canary + PENDING_PLATFORM_HANDSHAKE
    # ------------------------------------------------------------------
    def test_23_hardening_child_boundary_canary_and_platform_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            res = _make_coordinator(fx).run(
                session_dir=t / 's23a',
                watcher_env=fx['watcher_env'],
                hold_seconds=5.0,
                session_timeout_seconds=15.0,
                agentapi_canary_log=fx['canary_log'],
            )
            self.assertEqual(res['child_agentapi_invocations'], 0)
            self.assertFalse(fx['canary_log'].exists())
            self.assertEqual(res['platform_handshake_status'], 'PENDING_PLATFORM_HANDSHAKE')
            self.assertEqual(res['execution_mode'], 'DIRECT_SUBPROCESS_OFFLINE_ONLY')
            self.assertEqual(res['shutdown_evidence']['stdout_events'], ['READY_NO_DISPATCH', 'READY_HANDSHAKE_EXITED'])

            # Simulated agentapi invocation caught by canary
            fx['canary_log'].write_text('INVOKED\n', encoding='ascii')
            with self.assertRaisesRegex(Invalid, 'UNEXPECTED_AGENTAPI_INVOCATION'):
                _make_coordinator(fx).run(
                    session_dir=t / 's23b',
                    watcher_env=fx['watcher_env'],
                    hold_seconds=5.0,
                    session_timeout_seconds=15.0,
                    agentapi_canary_log=fx['canary_log'],
                )

    # ------------------------------------------------------------------
    # 24. Hardening #5: Operational entrypoint isolated from all test hooks
    # ------------------------------------------------------------------
    def test_24_hardening_operational_entrypoint_no_test_hooks(self):
        import inspect
        params = set(inspect.signature(roc.run_operational_ready_handshake).parameters.keys())
        forbidden_hooks = {
            'quiescence_checker', 'expected_hashes', 'expected_halt_sha256',
            'watcher_launcher', 'watcher_env', 'mid_session_hook',
            'clock', 'existing_session', 'verify_package', 'agentapi_canary_log',
        }
        self.assertTrue(params.isdisjoint(forbidden_hooks), f'Leaked test hooks: {params & forbidden_hooks}')

    # ------------------------------------------------------------------
    # 25. B4.2a V1 baseline preserved unmodified
    # ------------------------------------------------------------------
    def test_25_b42a_v1_baseline_preserved_unmodified(self):
        v1_dir = Path(r'D:\AI-SYSTEM\AB84D_B42_READY_COORDINATOR_V1')
        if v1_dir.is_dir() and (v1_dir / 'SHA256SUMS.txt').is_file():
            self.assertEqual(
                owner_review.package_hash(v1_dir),
                '1178f90dac3a149decf450b067e3167c277c799d54e5e73fe9d94016be16b9ca',
            )

    # ------------------------------------------------------------------
    # 26. E06: Late finalization after deadline rejected (no success after deadline)
    # ------------------------------------------------------------------
    def test_26_e06_late_finalization_after_deadline_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 's26'
            orig_close = ulc.AuthorityStore.close_on_exit

            def delayed_close(self_store, *args, **kwargs):
                time.sleep(2.3)
                return orig_close(self_store, *args, **kwargs)

            with patch.object(ulc.AuthorityStore, 'close_on_exit', delayed_close):
                with self.assertRaisesRegex(Invalid, 'FINALIZATION_LATE_AFTER_DEADLINE_COMMITTED_ABANDONED'):
                    _make_coordinator(fx).run(
                        session_dir=sdir,
                        watcher_env=fx['watcher_env'],
                        hold_seconds=1.0,
                        session_timeout_seconds=2.0,
                    )
            m = json.loads((sdir / 'manifest.json').read_text(encoding='utf-8'))
            p = json.loads((sdir / 'plan.json').read_text(encoding='utf-8'))
            self.assertEqual(ulc.AuthorityStore(m, p).snapshot()['status'], 'ABANDONED')

    # ------------------------------------------------------------------
    # 27. E06: Terminal persistence failure, lease-release & HALT persistence errors -> BLOCKED_UNCERTAIN_NO_RETRY
    # ------------------------------------------------------------------
    def test_27_e06_terminal_persistence_and_cleanup_uncertainty_blocked(self):
        # 27a: close_on_exit raises -> persistence uncertain -> BLOCKED_UNCERTAIN_NO_RETRY
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            with patch.object(ulc.AuthorityStore, 'close_on_exit', side_effect=OSError('disk full')):
                with self.assertRaisesRegex(Invalid, 'BLOCKED_UNCERTAIN_NO_RETRY'):
                    _make_coordinator(fx).run(
                        session_dir=t / 's27a',
                        watcher_env=fx['watcher_env'],
                        hold_seconds=2.0,
                        session_timeout_seconds=8.0,
                    )

        # 27b: store.halt raises on abort -> halt persistence uncertain -> BLOCKED_UNCERTAIN_NO_RETRY
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)

            def fail_mid(**kw):
                raise Invalid('MID_ERROR')

            with patch.object(ulc.AuthorityStore, 'halt', side_effect=OSError('db locked')):
                with self.assertRaisesRegex(Invalid, 'BLOCKED_UNCERTAIN_NO_RETRY'):
                    _make_coordinator(fx).run(
                        session_dir=t / 's27b',
                        watcher_env=fx['watcher_env'],
                        hold_seconds=2.0,
                        session_timeout_seconds=8.0,
                        mid_session_hook=fail_mid,
                    )

        # 27c: handoff.close raises during cleanup -> lease release failure -> BLOCKED_UNCERTAIN_NO_RETRY
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            orig_handoff_close = ulc.DualToRoleHandoff.close

            def fail_close(self_h):
                orig_handoff_close(self_h)
                raise OSError('lease close error')

            with patch.object(ulc.DualToRoleHandoff, 'close', fail_close):
                with self.assertRaisesRegex(Invalid, 'BLOCKED_UNCERTAIN_NO_RETRY'):
                    _make_coordinator(fx).run(
                        session_dir=t / 's27c',
                        watcher_env=fx['watcher_env'],
                        hold_seconds=2.0,
                        session_timeout_seconds=8.0,
                    )

    # ------------------------------------------------------------------
    # 28. E07: Historical permit expiry (2026-11-30T11:49:08Z) & approved baseline hash
    # ------------------------------------------------------------------
    def test_28_e07_historical_permit_expiry_and_baseline_hash(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            # Substitute another expired permit with different expiry -> REJECTED
            (fx['loop_dir'] / 'permit.json').write_text(
                json.dumps({'version': 1, 'expires_at': '2026-11-29T00:00:00Z', 'max_jobs': 2}),
                encoding='utf-8',
            )
            with self.assertRaisesRegex(Invalid, 'LEGACY_PERMIT_EXPIRY_IDENTITY_MISMATCH'):
                _make_coordinator(fx).run(
                    session_dir=t / 's28a',
                    watcher_env=fx['watcher_env'],
                    hold_seconds=2.0,
                    session_timeout_seconds=8.0,
                )

        # Approved baseline permit hash mismatch rejected; matching hash verified
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            actual_permit_sha = _sha_bytes((fx['loop_dir'] / 'permit.json').read_bytes())
            with self.assertRaisesRegex(Invalid, 'LEGACY_PERMIT_BASELINE_HASH_MISMATCH'):
                roc.verify_legacy_isolation_evidence(
                    fx['legacy_root'],
                    now=T0,
                    quiescence_checker=_quiescent_ok,
                    expected_hashes=fx['expected_hashes'],
                    expected_halt_sha256=fx['halt_sha'],
                    expected_permit_sha256='0' * 64,
                )
            ev = roc.verify_legacy_isolation_evidence(
                fx['legacy_root'],
                now=T0,
                quiescence_checker=_quiescent_ok,
                expected_hashes=fx['expected_hashes'],
                expected_halt_sha256=fx['halt_sha'],
                expected_permit_sha256=actual_permit_sha,
            )
            self.assertTrue(ev['permit_evidence']['baseline_hash_verified'])
            self.assertEqual(ev['permit_evidence']['approved_baseline_sha256'], actual_permit_sha)
            self.assertEqual(ev['permit_evidence']['expected_historical_expiry'], '2026-11-30T11:49:08Z')

    # ------------------------------------------------------------------
    # 29. R3 regression: natural exit before STOP write rejected + honest STOP classification
    # ------------------------------------------------------------------
    def test_29_r3_natural_exit_before_stop_write_and_honest_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            orig_sleep = time.sleep
            orig_open = Path.open
            proc_box = {}
            delayed = False

            def launcher(**kw):
                p = subprocess.Popen(
                    roc.ReadyOnlyCoordinator._default_watcher_command(**kw),
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=fx['watcher_env'],
                )
                proc_box['p'] = p
                return p

            def slow_sleep(sec):
                nonlocal delayed
                if 'p' in proc_box and not delayed and sec == roc.POLL_INTERVAL_SECONDS:
                    delayed = True
                    orig_sleep(0.8)
                else:
                    orig_sleep(sec)

            def open_wait(self_p, *args, **kw):
                if self_p.name == 'watcher.stop' and args and args[0] == 'xb':
                    proc_box['p'].wait(timeout=4)
                return orig_open(self_p, *args, **kw)

            with patch.object(roc.time, 'sleep', slow_sleep), patch.object(Path, 'open', open_wait):
                with self.assertRaisesRegex(Invalid, 'WATCHER_NATURAL_TIMEOUT_AMBIGUOUS'):
                    _make_coordinator(fx).run(
                        session_dir=t / 's29a',
                        watcher_env=fx['watcher_env'],
                        watcher_launcher=launcher,
                        hold_seconds=2.0,
                        session_timeout_seconds=8.0,
                    )

        # Happy path reports honest bounded-exit classification (no fabricated STOP ack)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            res = _make_coordinator(fx).run(
                session_dir=t / 's29b',
                watcher_env=fx['watcher_env'],
                hold_seconds=4.0,
                session_timeout_seconds=12.0,
                agentapi_canary_log=fx['canary_log'],
            )
            self.assertEqual(
                res['shutdown_evidence']['shutdown_classification'],
                'BOUNDED_EXIT_BEFORE_CONSERVATIVE_HOLD_BOUND_UNACKED_BY_CHILD',
            )
            self.assertFalse(res['shutdown_evidence']['stop_receipt_consumption_verified'])
            self.assertEqual(
                res['deadline_enforcement_scope'],
                'COOPERATIVE_CHECKPOINTS_BOUNDED_NOT_HARD_REALTIME',
            )
            self.assertTrue(res['terminal_readback_verified'])
            self.assertEqual(
                res['zero_effect_evidence']['evidence_scope_note'],
                'COOPERATIVE_BOUNDARY_CHECKS_NOT_OS_NETWORK_SANDBOX',
            )

    # ------------------------------------------------------------------
    # 30. Evidence Hardening #1: operational entrypoint requires independent package & permit hashes
    # ------------------------------------------------------------------
    def test_30_operational_entrypoint_requires_independent_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            with self.assertRaisesRegex(Invalid, 'APPROVED_PACKAGE_MANIFEST_HASH_REQUIRED'):
                roc.run_operational_ready_handshake(
                    legacy_root=fx['legacy_root'],
                    session_dir=t / 's30a',
                    project_dir=fx['project_dir'],
                    expected_package_manifest_sha256='',
                    expected_permit_sha256='a' * 64,
                )
            with self.assertRaisesRegex(Invalid, 'APPROVED_PERMIT_BASELINE_HASH_REQUIRED'):
                roc.run_operational_ready_handshake(
                    legacy_root=fx['legacy_root'],
                    session_dir=t / 's30b',
                    project_dir=fx['project_dir'],
                    expected_package_manifest_sha256='a' * 64,
                    expected_permit_sha256=None,
                )
            with patch.object(roc, 'package_hash', return_value='b' * 64):
                with self.assertRaisesRegex(Invalid, 'PACKAGE_MANIFEST_HASH_MISMATCH'):
                    roc.run_operational_ready_handshake(
                        legacy_root=fx['legacy_root'],
                        session_dir=t / 's30c',
                        project_dir=fx['project_dir'],
                        expected_package_manifest_sha256='a' * 64,
                        expected_permit_sha256='c' * 64,
                    )

    # ------------------------------------------------------------------
    # 31. R01 baseline preserved unmodified
    # ------------------------------------------------------------------
    def test_31_b42a_r01_baseline_preserved_unmodified(self):
        r01_dir = Path(r'D:\AI-SYSTEM\AB84D_B42_READY_COORDINATOR_V1_R01')
        if r01_dir.is_dir() and (r01_dir / 'SHA256SUMS.txt').is_file():
            self.assertEqual(
                owner_review.package_hash(r01_dir),
                '8942ae2a1a37449377ddb48d3dc15c847eadf1e5dafa008c682c00b83867134b',
            )


if __name__ == '__main__':
    unittest.main()
