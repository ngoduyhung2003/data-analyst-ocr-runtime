"""Offline fixture tests for AB84D B4.2b External Watcher Integration Adapter.

Covers all 10 required scenarios using temporary directories and fixture locks.
Never touches the real legacy workspace, sidecar.json, Scheduler, GitHub API,
or real agentapi. Does NOT claim real Antigravity Sidecar platform PASS.
"""
import ast
import hashlib
import inspect
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import external_watcher_adapter as ewa
import external_watcher_entrypoint as ewe
import owner_review
import unified_live_candidate as ulc
from cutover_lock_gate import LOCKS
from plan_protocol import Invalid, canonical
from test_ready_only_coordinator import CAND_HASH, T0, _build_fixture_env, _quiescent_ok

PKG_DIR = Path(__file__).resolve().parent


def _spawn_external_watcher(session_dir, fx, *, hold_seconds=8.0, clock_iso=T0):
    """Test-harness helper simulating an independent external launcher (NOT Controller Popen)."""
    code = (
        'import sys; import external_watcher_entrypoint as ewe; '
        f'sys.exit(ewe.external_watcher_main(sys.argv[1:], clock=lambda: {clock_iso!r}))'
    )
    return subprocess.Popen(
        [
            sys.executable, '-B', '-c', code,
            '--session-dir', str(session_dir),
            '--project-dir', str(fx['project_dir']),
            '--hold-seconds', f'{hold_seconds:.2f}',
        ],
        cwd=str(PKG_DIR),
        env=fx['watcher_env'],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _make_ext_coordinator(fx, *, clock=lambda: T0, process_inspector=ewa.inspect_external_process):
    return ewa.ExternalWatcherCoordinator(
        legacy_root=fx['legacy_root'],
        candidate_sha256=CAND_HASH,
        quiescence_checker=_quiescent_ok,
        expected_hashes=fx['expected_hashes'],
        expected_halt_sha256=fx['halt_sha'],
        clock=clock,
        process_inspector=process_inspector,
    )


def _close_proc(p):
    if p is None:
        return
    try:
        if p.poll() is None:
            p.kill()
        p.wait(timeout=5)
    except Exception:
        pass
    for st in (p.stdout, p.stderr):
        if st is not None:
            try:
                st.close()
            except Exception:
                pass


class TestExternalWatcherAdapter(unittest.TestCase):
    # ------------------------------------------------------------------
    # 1. Happy path: external Watcher handshake + real STOP consumption
    # ------------------------------------------------------------------
    def test_01_external_watcher_handshake_happy_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s01'
            ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            ext_procs = []

            def launch_external(*, session_dir, armed_path):
                ext_procs.append(_spawn_external_watcher(session_dir, fx, hold_seconds=8.0))

            try:
                res = _make_ext_coordinator(fx).run_handshake(
                    session_dir=sdir,
                    hold_seconds=8.0,
                    session_timeout_seconds=20.0,
                    on_handoff_armed=launch_external,
                    agentapi_canary_log=fx['canary_log'],
                )
            finally:
                for p in ext_procs:
                    _close_proc(p)

            self.assertEqual(res['status'], 'EXTERNAL_READY_HANDSHAKE_COMPLETE_CLOSED')
            self.assertEqual(res['authority_terminal_status'], 'ABANDONED')
            self.assertTrue(res['terminal_readback_verified'])
            self.assertEqual(res['platform_handshake_status'], 'PENDING_PLATFORM_HANDSHAKE')
            self.assertEqual(res['stop_exit_evidence']['exit_reason'], 'STOP_FILE_CONSUMED')
            self.assertTrue(res['stop_exit_evidence']['stop_receipt_consumption_verified'])
            self.assertTrue(res['stop_exit_evidence']['os_process_exit_verified'])
            self.assertTrue(res['stop_exit_evidence']['db_lease_inactive_verified'])
            self.assertTrue(res['stop_exit_evidence']['os_lock_free_verified'])
            self.assertFalse(res['zero_effect_evidence']['controller_uses_popen'])
            self.assertEqual(res['github_requests'], 0)
            self.assertEqual(res['ai_dispatch'], 0)
            self.assertEqual(res['live_authorization'], 'DISABLED')
            self.assertFalse(fx['canary_log'].exists())
            self.assertTrue((sdir / 'handoff.revoked.json').is_file())
            self.assertFalse((sdir / 'handoff.armed.json').exists())

    # ------------------------------------------------------------------
    # 2. Duplicate external Watcher rejected while Watcher #1 holds lock
    # ------------------------------------------------------------------
    def test_02_duplicate_watcher_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s02'
            ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            ext_procs = []
            dup_result = {}

            def launch_first(*, session_dir, armed_path):
                ext_procs.append(_spawn_external_watcher(session_dir, fx, hold_seconds=8.0))

            def launch_duplicate(**kw):
                p2 = _spawn_external_watcher(sdir, fx, hold_seconds=5.0)
                out, err = p2.communicate(timeout=10)
                dup_result['rc'] = p2.returncode
                dup_result['err'] = err
                _close_proc(p2)

            try:
                res = _make_ext_coordinator(fx).run_handshake(
                    session_dir=sdir,
                    hold_seconds=8.0,
                    session_timeout_seconds=20.0,
                    on_handoff_armed=launch_first,
                    mid_session_hook=launch_duplicate,
                )
            finally:
                for p in ext_procs:
                    _close_proc(p)

            self.assertEqual(res['status'], 'EXTERNAL_READY_HANDSHAKE_COMPLETE_CLOSED')
            self.assertEqual(dup_result['rc'], 3)
            self.assertIn('LEGACY_LOCK_BUSY', dup_result['err'])

    # ------------------------------------------------------------------
    # 3. Wrong session / nonce / PID / creation_time identity rejected
    # ------------------------------------------------------------------
    def test_03_wrong_session_nonce_or_pid_identity_rejected(self):
        # 3a: Wrong handshake_nonce in ready receipt
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s03a'
            created = ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            me = ewe.get_current_process_identity()

            def write_bad_nonce(*, session_dir, armed_path):
                bad = {
                    'status': 'READY_NO_DISPATCH', 'persistent_ready': True, 'lease_held': True,
                    'role': 'watcher', 'role_id': created['manifest']['watcher_role_id'],
                    'session_id': created['manifest']['session_id'],
                    'authority_db_uuid': created['manifest']['authority_db_uuid'],
                    'handshake_nonce': '0' * 32,
                    'pid': me['pid'] + 1000, 'creation_time_100ns': 12345,
                    'executable_path': sys.executable, 'lease_id': '1' * 32,
                    'real_adapter_enabled': False, 'live_authorization': 'DISABLED',
                    'github_requests': 0, 'ai_dispatch': 0,
                }
                (session_dir / 'watcher.ready.json').write_bytes(canonical(bad))

            with self.assertRaisesRegex(Invalid, 'WATCHER_NONCE_MISMATCH'):
                _make_ext_coordinator(fx).run_handshake(
                    session_dir=sdir, hold_seconds=3.0, session_timeout_seconds=8.0,
                    on_handoff_armed=write_bad_nonce,
                )

        # 3b: Forged PID / dead process rejected by OS process inspection
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s03b'
            created = ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )

            def write_dead_pid(*, session_dir, armed_path):
                bad = {
                    'status': 'READY_NO_DISPATCH', 'persistent_ready': True, 'lease_held': True,
                    'role': 'watcher', 'role_id': created['manifest']['watcher_role_id'],
                    'session_id': created['manifest']['session_id'],
                    'authority_db_uuid': created['manifest']['authority_db_uuid'],
                    'handshake_nonce': created['contract']['handshake_nonce'],
                    'pid': 99999999, 'creation_time_100ns': 12345,
                    'executable_path': sys.executable, 'lease_id': '1' * 32,
                    'real_adapter_enabled': False, 'live_authorization': 'DISABLED',
                    'github_requests': 0, 'ai_dispatch': 0,
                }
                (session_dir / 'watcher.ready.json').write_bytes(canonical(bad))

            with self.assertRaisesRegex(Invalid, 'EXTERNAL_WATCHER_NOT_ALIVE'):
                _make_ext_coordinator(fx).run_handshake(
                    session_dir=sdir, hold_seconds=3.0, session_timeout_seconds=8.0,
                    on_handoff_armed=write_dead_pid,
                )

    # ------------------------------------------------------------------
    # 4. Stale READY receipt rejected & session marked HALT_RECONCILE_REQUIRED
    # ------------------------------------------------------------------
    def test_04_stale_ready_receipt_rejected_single_use(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s04'
            created = ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            (sdir / 'watcher.ready.json').write_text('{"stale":true}', encoding='utf-8')
            with self.assertRaisesRegex(Invalid, 'STALE_READY_FILE_FORBIDDEN'):
                _make_ext_coordinator(fx).run_handshake(
                    session_dir=sdir, hold_seconds=3.0, session_timeout_seconds=8.0
                )
            self.assertEqual(created['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertTrue((sdir / 'handoff.revoked.json').is_file())

    # ------------------------------------------------------------------
    # 5. Late launch after timeout rejected
    # ------------------------------------------------------------------
    def test_05_late_launch_after_timeout_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s05'
            created = ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            with self.assertRaisesRegex(Invalid, 'EXTERNAL_WATCHER_READY_TIMEOUT'):
                _make_ext_coordinator(fx).run_handshake(
                    session_dir=sdir, hold_seconds=0.5, session_timeout_seconds=1.2
                )
            self.assertEqual(created['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertTrue((sdir / 'handoff.revoked.json').is_file())

            # Attempt late launch of external watcher after timeout -> MUST fail closed
            p_late = _spawn_external_watcher(sdir, fx, hold_seconds=3.0)
            try:
                _, err = p_late.communicate(timeout=10)
                self.assertEqual(p_late.returncode, 3)
                self.assertIn('HANDOFF_REVOKED_NO_LATE_LAUNCH', err)
            finally:
                _close_proc(p_late)

    # ------------------------------------------------------------------
    # 6. Natural exit before STOP rejected
    # ------------------------------------------------------------------
    def test_06_natural_exit_before_stop_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s06'
            created = ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            ext_procs = []

            def launch_short(*, session_dir, armed_path):
                ext_procs.append(_spawn_external_watcher(session_dir, fx, hold_seconds=0.5))

            def wait_natural_timeout(**kw):
                ext_procs[0].wait(timeout=5)

            try:
                with self.assertRaisesRegex(Invalid, 'WATCHER_EXITED_BEFORE_STOP'):
                    _make_ext_coordinator(fx).run_handshake(
                        session_dir=sdir,
                        hold_seconds=5.0,
                        session_timeout_seconds=12.0,
                        on_handoff_armed=launch_short,
                        mid_session_hook=wait_natural_timeout,
                    )
            finally:
                for p in ext_procs:
                    _close_proc(p)

            exit_obj = json.loads((sdir / 'watcher.exit.json').read_text(encoding='utf-8'))
            self.assertEqual(exit_obj['exit_reason'], 'HOLD_TIMEOUT_EXPIRED')
            self.assertIsNone(exit_obj['stop_file_sha256'])
            self.assertEqual(created['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    # ------------------------------------------------------------------
    # 7. Watcher crash (killed without exit receipt) rejected
    # ------------------------------------------------------------------
    def test_07_watcher_crash_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s07'
            created = ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            ext_procs = []

            def launch_ext(*, session_dir, armed_path):
                ext_procs.append(_spawn_external_watcher(session_dir, fx, hold_seconds=8.0))

            def crash_watcher(**kw):
                ext_procs[0].kill()
                ext_procs[0].wait(timeout=5)

            try:
                with self.assertRaisesRegex(Invalid, 'WATCHER_EXITED_BEFORE_STOP'):
                    _make_ext_coordinator(fx).run_handshake(
                        session_dir=sdir,
                        hold_seconds=8.0,
                        session_timeout_seconds=15.0,
                        on_handoff_armed=launch_ext,
                        mid_session_hook=crash_watcher,
                    )
            finally:
                for p in ext_procs:
                    _close_proc(p)

            self.assertFalse((sdir / 'watcher.exit.json').exists())
            self.assertEqual(created['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    # ------------------------------------------------------------------
    # 8. Cleanup uncertainty -> BLOCKED_UNCERTAIN_NO_RETRY
    # ------------------------------------------------------------------
    def test_08_cleanup_uncertainty_blocks_uncertain_no_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s08'
            created = ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            ext_procs = []
            inspect_calls = {'n': 0}

            def inspector_uncertain_on_cleanup(pid, **kw):
                inspect_calls['n'] += 1
                if inspect_calls['n'] == 1:
                    return ewa.inspect_external_process(pid, **kw)
                return {
                    'pid': pid, 'alive': True, 'pid_reused': False,
                    'creation_time_100ns': None, 'executable_path': None,
                    'inspection_verified': False,
                }

            def launch_ext(*, session_dir, armed_path):
                ext_procs.append(_spawn_external_watcher(session_dir, fx, hold_seconds=8.0))

            def fail_mid(**kw):
                raise Invalid('SIMULATED_MID_FAIL')

            try:
                with self.assertRaisesRegex(Invalid, 'BLOCKED_UNCERTAIN_NO_RETRY'):
                    _make_ext_coordinator(fx, process_inspector=inspector_uncertain_on_cleanup).run_handshake(
                        session_dir=sdir,
                        hold_seconds=8.0,
                        session_timeout_seconds=15.0,
                        on_handoff_armed=launch_ext,
                        mid_session_hook=fail_mid,
                    )
            finally:
                for p in ext_procs:
                    _close_proc(p)

            snap = created['store'].snapshot()
            self.assertEqual(snap['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertEqual(snap['halt_reason'], 'EXTERNAL_CLEANUP_UNVERIFIED_BLOCKED_UNCERTAIN_NO_RETRY')

    # ------------------------------------------------------------------
    # 9. Terminal session replay rejected
    # ------------------------------------------------------------------
    def test_09_terminal_session_replay_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            sdir = t / 'ext_s09'
            ewa.prepare_external_ready_session(
                session_dir=sdir, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            ext_procs = []

            def launch_ext(*, session_dir, armed_path):
                ext_procs.append(_spawn_external_watcher(session_dir, fx, hold_seconds=8.0))

            try:
                res = _make_ext_coordinator(fx).run_handshake(
                    session_dir=sdir, hold_seconds=8.0, session_timeout_seconds=20.0,
                    on_handoff_armed=launch_ext,
                )
                self.assertEqual(res['authority_terminal_status'], 'ABANDONED')
            finally:
                for p in ext_procs:
                    _close_proc(p)

            # Replay handshake on terminal session -> rejected ABANDONED
            with self.assertRaisesRegex(Invalid, 'ABANDONED'):
                _make_ext_coordinator(fx).run_handshake(
                    session_dir=sdir, hold_seconds=5.0, session_timeout_seconds=12.0
                )
            # Replay external watcher on terminal session -> rejected exit code 3
            p_rep = _spawn_external_watcher(sdir, fx, hold_seconds=3.0)
            try:
                _, err = p_rep.communicate(timeout=10)
                self.assertEqual(p_rep.returncode, 3)
                self.assertIn('HANDOFF_REVOKED_NO_LATE_LAUNCH', err)
            finally:
                _close_proc(p_rep)

    # ------------------------------------------------------------------
    # 10. R02/R03 baseline integrity, NO subprocess/Popen/network, strict bounds
    # ------------------------------------------------------------------
    def test_10_r02_r03_integrity_and_static_safety_boundaries(self):
        # Static AST verification: external_watcher_adapter.py NEVER imports subprocess or network
        src = (PKG_DIR / 'external_watcher_adapter.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        forbidden = {'subprocess', 'socket', 'urllib', 'http', 'requests'}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.assertNotIn(a.name.split('.')[0], forbidden)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    self.assertNotIn(node.module.split('.')[0], forbidden)
            elif isinstance(node, ast.Attribute):
                self.assertNotEqual(node.attr, 'Popen')

        # Bounds preserved: 15s READY / 30s session
        self.assertEqual(ewa.MAX_READY_HOLD_SECONDS, 15.0)
        self.assertEqual(ewa.MAX_SESSION_TIMEOUT_SECONDS, 30.0)

        # Operational entrypoint isolated from test hooks
        params = set(inspect.signature(ewa.run_operational_external_handshake).parameters.keys())
        self.assertIn('expected_package_manifest_sha256', params)
        self.assertIn('expected_permit_sha256', params)
        self.assertTrue(params.isdisjoint({
            'quiescence_checker', 'expected_hashes', 'on_handoff_armed',
            'mid_session_hook', 'clock', 'process_inspector', 'verify_package',
        }))

        # R03 (129/129) and R02 (143/143) byte-identical
        r03_sums = PKG_DIR / 'R03_BASELINE_SHA256SUMS.txt'
        self.assertEqual(
            hashlib.sha256(r03_sums.read_bytes()).hexdigest(),
            'ef0bc74114723e2c6f4b204c00f766ee1931749353eff18b6f91aa8e04f313af',
        )
        r02_sums = PKG_DIR / 'R02_BASELINE_SHA256SUMS.txt'
        self.assertEqual(
            hashlib.sha256(r02_sums.read_bytes()).hexdigest(),
            'fb44b75525e241a134323d361ff4c1c40673e87d283684dc0509b619c19afddc',
        )
        for sums_file, expected_count in ((r03_sums, 129), (r02_sums, 143)):
            rows = [l.strip() for l in sums_file.read_text(encoding='utf-8').splitlines() if l.strip()]
            self.assertEqual(len(rows), expected_count)
            for row in rows:
                h, rel = row.split(None, 1)
                p = PKG_DIR / rel.lstrip('*')
                self.assertTrue(p.is_file(), f'Missing baseline file: {rel}')
                self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), h, f'Altered baseline file: {rel}')

    # ------------------------------------------------------------------
    # 11. ADP-E01: Barrier after admission before lease acquire -> fence blocks late READY
    # ------------------------------------------------------------------
    def test_11_adp_e01_barrier_after_admission_revocation_race(self):
        child_src = (
            'import sys, time\n'
            'from pathlib import Path\n'
            'import external_watcher_entrypoint as e\n'
            's = Path(sys.argv[1]); project = sys.argv[2]\n'
            'orig = e.check_watcher_context\n'
            'def ctx(*a, **kw):\n'
            '    v = orig(*a, **kw)\n'
            '    (s / "probe.barrier").write_text("reached")\n'
            '    end = time.monotonic() + 10\n'
            '    while not (s / "probe.resume").exists() and time.monotonic() < end: time.sleep(0.01)\n'
            '    return v\n'
            'e.check_watcher_context = ctx\n'
            'sys.exit(e.external_watcher_main(["--session-dir", str(s), "--project-dir", project, "--hold-seconds", "2"], clock=lambda: "2026-12-02T05:00:00Z"))\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 'ext_s11'
            c = ewa.prepare_external_ready_session(
                session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            children = []

            def launch(**kw):
                p = subprocess.Popen(
                    [sys.executable, '-B', '-c', child_src, str(s), str(fx['project_dir'])],
                    cwd=str(PKG_DIR), env=fx['watcher_env'],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                children.append(p)
                end = time.monotonic() + 3.0
                while not (s / 'probe.barrier').exists() and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertTrue((s / 'probe.barrier').exists())

            try:
                with self.assertRaisesRegex(Invalid, 'EXTERNAL_WATCHER_READY_TIMEOUT'):
                    _make_ext_coordinator(fx).run_handshake(
                        session_dir=s, hold_seconds=0.5, session_timeout_seconds=1.5, on_handoff_armed=launch
                    )
                (s / 'probe.resume').write_text('resume', encoding='utf-8')
                _, err = children[0].communicate(timeout=6)
                self.assertEqual(children[0].returncode, 3)
                self.assertIn('HANDOFF_REVOKED_NO_LATE_LAUNCH', err)
                store = ulc.AuthorityStore(c['manifest'], c['plan'])
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
                self.assertFalse(store.get_lease('watcher')['active'])
                self.assertFalse((s / 'watcher.ready.json').exists())
                self.assertEqual(ewa._probe_lock_state(fx['ws'] / LOCKS[1]), 'FREE')
            finally:
                for p in children:
                    _close_proc(p)

    # ------------------------------------------------------------------
    # 12. ADP-E02: Barrier after acquire before READY -> BLOCKED_UNCERTAIN_NO_RETRY
    # ------------------------------------------------------------------
    def test_12_adp_e02_barrier_before_ready_blocks_uncertain(self):
        child_src = (
            'import sys, time\n'
            'from pathlib import Path\n'
            'import external_watcher_entrypoint as e\n'
            's = Path(sys.argv[1]); project = sys.argv[2]\n'
            'orig = e.LiveRoleLease.verify\n'
            'def verify(self, *a, **kw):\n'
            '    v = orig(self, *a, **kw)\n'
            '    if not (s / "probe.barrier").exists():\n'
            '        (s / "probe.barrier").write_text("reached")\n'
            '        end = time.monotonic() + 10\n'
            '        while not (s / "probe.resume").exists() and time.monotonic() < end: time.sleep(0.01)\n'
            '    return v\n'
            'e.LiveRoleLease.verify = verify\n'
            'sys.exit(e.external_watcher_main(["--session-dir", str(s), "--project-dir", project, "--hold-seconds", "2"], clock=lambda: "2026-12-02T05:00:00Z"))\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 'ext_s12'
            c = ewa.prepare_external_ready_session(
                session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            children = []

            def launch(**kw):
                p = subprocess.Popen(
                    [sys.executable, '-B', '-c', child_src, str(s), str(fx['project_dir'])],
                    cwd=str(PKG_DIR), env=fx['watcher_env'],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                children.append(p)
                end = time.monotonic() + 3.0
                while not (s / 'probe.barrier').exists() and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertTrue((s / 'probe.barrier').exists())

            try:
                with self.assertRaisesRegex(Invalid, 'BLOCKED_UNCERTAIN_NO_RETRY'):
                    _make_ext_coordinator(fx).run_handshake(
                        session_dir=s, hold_seconds=0.5, session_timeout_seconds=1.5, on_handoff_armed=launch
                    )
                # Controller did NOT send targeted STOP to unverified pre-READY PID
                self.assertFalse((s / 'watcher.stop').exists())
                self.assertTrue((s / 'handoff.revoked.json').is_file())
                (s / 'probe.resume').write_text('resume', encoding='utf-8')
                _, err = children[0].communicate(timeout=6)
                self.assertEqual(children[0].returncode, 3)
                self.assertIn('HANDOFF_REVOKED_NO_LATE_LAUNCH', err)
                self.assertFalse((s / 'watcher.ready.json').exists())
                store = ulc.AuthorityStore(c['manifest'], c['plan'])
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
                self.assertFalse(store.get_lease('watcher')['active'])
                self.assertEqual(ewa._probe_lock_state(fx['ws'] / LOCKS[1]), 'FREE')
            finally:
                for p in children:
                    _close_proc(p)

    # ------------------------------------------------------------------
    # 13. ADP-E02: Invalid READY receipt while watch.lock is BUSY -> BLOCKED_UNCERTAIN_NO_RETRY
    # ------------------------------------------------------------------
    def test_13_adp_e02_invalid_ready_with_busy_watch_lock_blocks_uncertain(self):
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
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 'ext_s13'
            ewa.prepare_external_ready_session(
                session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            holders = []

            def hold_lock_and_bad_ready(*, session_dir, armed_path):
                p = subprocess.Popen(
                    [sys.executable, '-c', holder_code, str(fx['ws'] / LOCKS[1])],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                holders.append(p)
                self.assertEqual(p.stdout.readline().strip(), 'HELD')
                (session_dir / 'watcher.ready.json').write_text('{"status":"INVALID"}', encoding='utf-8')

            try:
                with self.assertRaisesRegex(Invalid, 'BLOCKED_UNCERTAIN_NO_RETRY'):
                    _make_ext_coordinator(fx).run_handshake(
                        session_dir=s, hold_seconds=2.0, session_timeout_seconds=8.0,
                        on_handoff_armed=hold_lock_and_bad_ready,
                    )
            finally:
                for p in holders:
                    _close_proc(p)

    # ------------------------------------------------------------------
    # 14. Related Hardening: contract hold bound & operational exe requirement
    # ------------------------------------------------------------------
    def test_14_hardening_contract_hold_bound_and_operational_requirements(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 'ext_s14'
            ewa.prepare_external_ready_session(
                session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0, max_hold_seconds=3.0
            )
            with self.assertRaisesRegex(Invalid, 'HOLD_EXCEEDS_CONTRACT_BOUND'):
                _make_ext_coordinator(fx).run_handshake(
                    session_dir=s, hold_seconds=5.0, session_timeout_seconds=10.0
                )
            with self.assertRaisesRegex(Invalid, 'APPROVED_WATCHER_EXECUTABLE_REQUIRED'):
                ewa.run_operational_external_handshake(
                    legacy_root=fx['legacy_root'],
                    session_dir=s,
                    expected_package_manifest_sha256='a' * 64,
                    expected_permit_sha256='b' * 64,
                    expected_watcher_executable='',
                )

    # ------------------------------------------------------------------
    # 15. Related Hardening: executable mismatch rejected
    # ------------------------------------------------------------------
    def test_15_hardening_executable_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 'ext_s15'
            ewa.prepare_external_ready_session(
                session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            ext_procs = []

            def launch_ext(*, session_dir, armed_path):
                ext_procs.append(_spawn_external_watcher(session_dir, fx, hold_seconds=5.0))

            coord = ewa.ExternalWatcherCoordinator(
                legacy_root=fx['legacy_root'],
                candidate_sha256=CAND_HASH,
                quiescence_checker=_quiescent_ok,
                expected_hashes=fx['expected_hashes'],
                expected_halt_sha256=fx['halt_sha'],
                clock=lambda: T0,
                expected_watcher_executable=str(t / 'other_python.exe'),
            )
            try:
                with self.assertRaisesRegex(Invalid, 'EXTERNAL_WATCHER_EXECUTABLE_MISMATCH'):
                    coord.run_handshake(
                        session_dir=s, hold_seconds=5.0, session_timeout_seconds=12.0,
                        on_handoff_armed=launch_ext,
                    )
            finally:
                for p in ext_procs:
                    _close_proc(p)

    # ------------------------------------------------------------------
    # 16. Adapter V1 baseline preserved unmodified
    # ------------------------------------------------------------------
    def test_16_adapter_v1_baseline_preserved_unmodified(self):
        v1_dir = Path(r'D:\AI-SYSTEM\AB84D_B42_EXTERNAL_WATCHER_ADAPTER_V1')
        if v1_dir.is_dir() and (v1_dir / 'SHA256SUMS.txt').is_file():
            self.assertEqual(
                owner_review.package_hash(v1_dir),
                '0edf48c33d3f42e10c4e4883ee5926051e838941b5656721e45ce8a01dfca286',
            )

    # ------------------------------------------------------------------
    # 17. ADP-E03: OS query failure -> NO cleanup STOP written
    # ------------------------------------------------------------------
    def test_17_adp_e03_os_query_failure_no_stop_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 'ext_s17'
            c = ewa.prepare_external_ready_session(
                session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            children = []
            calls = []

            def launch(**kw):
                children.append(_spawn_external_watcher(s, fx, hold_seconds=8.0))

            def inspect_fail_first(pid, **kw):
                info = ewa.inspect_external_process(pid, **kw)
                calls.append(pid)
                if len(calls) == 1:
                    return dict(info, inspection_verified=False)
                return info

            try:
                with self.assertRaisesRegex(Invalid, 'EXTERNAL_PROCESS_INSPECTION_UNVERIFIED|BLOCKED_UNCERTAIN_NO_RETRY'):
                    _make_ext_coordinator(fx, process_inspector=inspect_fail_first).run_handshake(
                        session_dir=s, hold_seconds=8.0, session_timeout_seconds=15.0, on_handoff_armed=launch
                    )
                self.assertFalse((s / 'watcher.stop').exists())
                self.assertTrue((s / 'handoff.revoked.json').is_file())
                self.assertEqual(ulc.AuthorityStore(c['manifest'], c['plan']).snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            finally:
                for p in children:
                    _close_proc(p)

    # ------------------------------------------------------------------
    # 18. ADP-E03: PID reuse, creation_time mismatch, executable mismatch -> NO STOP written
    # ------------------------------------------------------------------
    def test_18_adp_e03_pid_reuse_creation_and_exe_mismatch_no_stop(self):
        for mode, expected_err in (
            ('pid_reuse', 'EXTERNAL_WATCHER_NOT_ALIVE'),
            ('creation_mismatch', 'EXTERNAL_WATCHER_CREATION_TIME_MISMATCH'),
            ('exe_mismatch', 'EXTERNAL_WATCHER_EXECUTABLE_MISMATCH'),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                t = Path(tmp).resolve()
                fx = _build_fixture_env(t)
                s = t / f'ext_s18_{mode}'
                c = ewa.prepare_external_ready_session(
                    session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
                )
                children = []
                first = {'done': False}

                def launch(**kw):
                    children.append(_spawn_external_watcher(s, fx, hold_seconds=8.0))

                def custom_inspect(pid, **kw):
                    info = ewa.inspect_external_process(pid, **kw)
                    if not first['done']:
                        first['done'] = True
                        if mode == 'pid_reuse':
                            return dict(info, alive=False, pid_reused=True)
                        if mode == 'creation_mismatch':
                            return dict(info, creation_time_100ns=(info.get('creation_time_100ns') or 1) + 999)
                        if mode == 'exe_mismatch':
                            return dict(info, executable_mismatch=True)
                    return info

                try:
                    with self.assertRaisesRegex(Invalid, f'{expected_err}|BLOCKED_UNCERTAIN_NO_RETRY'):
                        _make_ext_coordinator(fx, process_inspector=custom_inspect).run_handshake(
                            session_dir=s, hold_seconds=8.0, session_timeout_seconds=15.0, on_handoff_armed=launch
                        )
                    self.assertFalse((s / 'watcher.stop').exists(), f'STOP written on {mode}')
                    self.assertEqual(ulc.AuthorityStore(c['manifest'], c['plan']).snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
                finally:
                    for p in children:
                        _close_proc(p)

    # ------------------------------------------------------------------
    # 19. ADP-E03: DB lease mismatch -> verified_identity stays None -> NO STOP written
    # ------------------------------------------------------------------
    def test_19_adp_e03_db_lease_mismatch_no_stop_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 'ext_s19'
            c = ewa.prepare_external_ready_session(
                session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            children = []

            def launch(**kw):
                children.append(_spawn_external_watcher(s, fx, hold_seconds=8.0))

            orig_get_lease = ulc.AuthorityStore.get_lease
            tampered = {'done': False}

            def fake_get_lease(self_st, role):
                rec = orig_get_lease(self_st, role)
                if role == 'watcher' and isinstance(rec, dict) and rec.get('active') and rec.get('pid') != os.getpid() and not tampered['done']:
                    tampered['done'] = True
                    return dict(rec, lease_id='9' * 32)
                return rec

            from unittest.mock import patch
            try:
                with patch.object(ulc.AuthorityStore, 'get_lease', fake_get_lease):
                    with self.assertRaisesRegex(Invalid, 'WATCHER_DB_LEASE_MISMATCH|BLOCKED_UNCERTAIN_NO_RETRY'):
                        _make_ext_coordinator(fx).run_handshake(
                            session_dir=s, hold_seconds=8.0, session_timeout_seconds=15.0, on_handoff_armed=launch
                        )
                self.assertFalse((s / 'watcher.stop').exists())
                self.assertEqual(ulc.AuthorityStore(c['manifest'], c['plan']).snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            finally:
                for p in children:
                    _close_proc(p)

    # ------------------------------------------------------------------
    # 20. ADP-E03: Cleanup re-verify failure omits STOP & never overwrites existing STOP
    # ------------------------------------------------------------------
    def test_20_adp_e03_cleanup_recheck_omits_stop_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 'ext_s20'
            ewa.prepare_external_ready_session(
                session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0
            )
            children = []
            inspect_count = {'n': 0}

            def launch(**kw):
                children.append(_spawn_external_watcher(s, fx, hold_seconds=8.0))

            def fail_mid(**kw):
                raise Invalid('SYNTHETIC_MID_ABORT')

            def inspect_fail_on_cleanup_recheck(pid, **kw):
                inspect_count['n'] += 1
                info = ewa.inspect_external_process(pid, **kw)
                # 1st call passes live verification; 2nd call (cleanup re-verify before STOP) fails
                if inspect_count['n'] == 2:
                    return dict(info, inspection_verified=False)
                return info

            try:
                with self.assertRaisesRegex(Invalid, 'SYNTHETIC_MID_ABORT|BLOCKED_UNCERTAIN_NO_RETRY'):
                    _make_ext_coordinator(fx, process_inspector=inspect_fail_on_cleanup_recheck).run_handshake(
                        session_dir=s, hold_seconds=8.0, session_timeout_seconds=15.0,
                        on_handoff_armed=launch, mid_session_hook=fail_mid,
                    )
                self.assertFalse((s / 'watcher.stop').exists())
            finally:
                for p in children:
                    _close_proc(p)

    # ------------------------------------------------------------------
    # 21. Adapter R01 baseline preserved unmodified
    # ------------------------------------------------------------------
    def test_21_adapter_r01_baseline_preserved_unmodified(self):
        r01_dir = Path(r'D:\AI-SYSTEM\AB84D_B42_EXTERNAL_WATCHER_ADAPTER_V1_R01')
        if r01_dir.is_dir() and (r01_dir / 'SHA256SUMS.txt').is_file():
            self.assertEqual(
                owner_review.package_hash(r01_dir),
                '1eebc45b951c3c011b8a72e4fe1295c0595daa6a87c6ae11e09acbd1d0e22c57',
            )


if __name__ == '__main__':
    unittest.main()
