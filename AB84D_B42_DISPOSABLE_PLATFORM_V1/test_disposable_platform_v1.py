"""Offline unit tests for AB84D B4.2b Disposable Platform Integration Preparation (V1).

IMPORTANT SCOPE NOTICE:
- All tests use temporary directories, synthetic fixture files, and mock
  Sidecar project metadata strictly for offline unit verification.
- PASS of these offline unit tests does NOT establish PASS_PLATFORM or real
  Antigravity Sidecar runtime handshake (`PENDING_PLATFORM_HANDSHAKE` remains open).
"""
import hashlib
import inspect
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import disposable_platform_handshake as dph
import disposable_watcher_entrypoint as dwe
import external_watcher_adapter as ewa
import owner_review
import ready_only_coordinator as roc
import unified_live_candidate as ulc
from cutover_lock_gate import LOCKS
from metered_legacy_slot import slot
from plan_protocol import Invalid, canonical
from test_external_watcher_adapter import _close_proc, _make_ext_coordinator, _spawn_external_watcher
from test_ready_only_coordinator import CAND_HASH, T0, _build_fixture_env, _make_agentapi_bin, _quiescent_ok

PKG_DIR = Path(__file__).resolve().parent
DISPOSABLE_ID = 'ab84d-ready-probe-once'
TEST_PROJ_UUID = '22222222-3333-4444-8555-666666666666'


def _write_mock_project_meta(project_dir: Path, ws: Path, *, project_id=TEST_PROJ_UUID, sidecar_id=DISPOSABLE_ID, grants=None, folder_uri=None, top_allow=False):
    project_dir.mkdir(parents=True, exist_ok=True)
    if grants is None:
        grants = [
            f'read_file({ws}/{slot.RULE})',
            f'read_file({ws}/{slot.IN})',
            f'write_file({ws}/{slot.OUT})',
        ]
    perm_block = {'permissionGrants': {'allow': grants}, 'v2Migrated': True}
    if top_allow:
        perm_block['allow'] = grants
    meta = {
        'id': project_id,
        'name': 'Display Name Differs From Sidecar ID',
        'projectResources': {'resources': [{'folderUri': folder_uri or ws.as_uri()}]},
        'permissionGrants': perm_block,
        'sidecar': {'sidecarId': sidecar_id},
    }
    (project_dir / f'{project_id}.json').write_text(json.dumps(meta), encoding='utf-8')
    return meta


def _make_disposable_env(tmp_dir: Path, *, project_id=TEST_PROJ_UUID):
    bin_dir, canary_log = _make_agentapi_bin(tmp_dir)
    env = dict(os.environ)
    env['PATH'] = str(bin_dir) + os.pathsep + env.get('PATH', '')
    env['ANTIGRAVITY_PROJECT_ID'] = project_id
    env['ANTIGRAVITY_LS_ADDRESS'] = '127.0.0.1:0'
    env['ANTIGRAVITY_CSRF_TOKEN'] = 'synthetic-offline-unit-test-token'
    return env, canary_log


class TestDisposablePlatformV1(unittest.TestCase):
    # ------------------------------------------------------------------
    # TASK A: Cleanup Guard Regression (DB inactive, Lock FREE, Lock error, Positive)
    # ------------------------------------------------------------------
    def test_01_task_a_cleanup_guard_db_inactive_omits_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 's_cg1'
            ewa.prepare_external_ready_session(session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0)
            children = []

            def launch(**kw):
                children.append(_spawn_external_watcher(s, fx, hold_seconds=8.0))

            orig_get = ulc.AuthorityStore.get_lease
            state = {'in_cleanup': False}

            def fail_mid(**kw):
                state['in_cleanup'] = True
                raise Invalid('MID_ABORT_TEST')

            def fake_get_lease(self_st, role):
                rec = orig_get(self_st, role)
                if state['in_cleanup'] and role == 'watcher' and isinstance(rec, dict):
                    state['in_cleanup'] = False
                    return dict(rec, active=False)
                return rec

            try:
                with patch.object(ulc.AuthorityStore, 'get_lease', fake_get_lease):
                    with self.assertRaisesRegex(Invalid, 'MID_ABORT_TEST|BLOCKED_UNCERTAIN_NO_RETRY'):
                        _make_ext_coordinator(fx).run_handshake(
                            session_dir=s, hold_seconds=8.0, session_timeout_seconds=15.0,
                            on_handoff_armed=launch, mid_session_hook=fail_mid,
                        )
                self.assertFalse((s / 'watcher.stop').exists(), 'Cleanup STOP must not be written when DB lease is inactive')
            finally:
                for p in children:
                    _close_proc(p)

    def test_02_task_a_cleanup_guard_lock_free_or_probe_error_omits_stop(self):
        for mode in ('lock_free', 'lock_error'):
            with tempfile.TemporaryDirectory() as tmp:
                t = Path(tmp).resolve()
                fx = _build_fixture_env(t)
                s = t / f's_cg2_{mode}'
                ewa.prepare_external_ready_session(session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0)
                children = []
                state = {'in_cleanup': False}
                orig_probe = ewa._probe_lock_state

                def launch(**kw):
                    children.append(_spawn_external_watcher(s, fx, hold_seconds=8.0))

                def fail_mid(**kw):
                    state['in_cleanup'] = True
                    raise Invalid('MID_ABORT_LOCK_TEST')

                def fake_probe(lp):
                    if state['in_cleanup'] and Path(lp).name == 'watch.lock':
                        state['in_cleanup'] = False
                        if mode == 'lock_free':
                            return 'FREE'
                        raise Invalid('LOCK_IO_OR_PERMISSION_ERROR:OSError')
                    return orig_probe(lp)

                try:
                    with patch.object(ewa, '_probe_lock_state', fake_probe):
                        with self.assertRaisesRegex(Invalid, 'MID_ABORT_LOCK_TEST|BLOCKED_UNCERTAIN_NO_RETRY'):
                            _make_ext_coordinator(fx).run_handshake(
                                session_dir=s, hold_seconds=8.0, session_timeout_seconds=15.0,
                                on_handoff_armed=launch, mid_session_hook=fail_mid,
                            )
                    self.assertFalse((s / 'watcher.stop').exists(), f'Cleanup STOP must not be written on {mode}')
                finally:
                    for p in children:
                        _close_proc(p)

    def test_03_task_a_cleanup_guard_positive_verified_writes_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = _build_fixture_env(t)
            s = t / 's_cg3'
            ewa.prepare_external_ready_session(session_dir=s, workspace=fx['ws'], candidate_sha256=CAND_HASH, now=T0)
            children = []

            def launch(**kw):
                children.append(_spawn_external_watcher(s, fx, hold_seconds=8.0))

            def fail_mid(**kw):
                raise Invalid('MID_ABORT_POSITIVE_CLEANUP')

            try:
                with self.assertRaisesRegex(Invalid, 'MID_ABORT_POSITIVE_CLEANUP'):
                    _make_ext_coordinator(fx).run_handshake(
                        session_dir=s, hold_seconds=8.0, session_timeout_seconds=15.0,
                        on_handoff_armed=launch, mid_session_hook=fail_mid,
                    )
                self.assertTrue((s / 'watcher.stop').is_file(), 'Verified active Watcher should receive cleanup STOP')
            finally:
                for p in children:
                    _close_proc(p)

    # ------------------------------------------------------------------
    # TASK C: Disposable Sidecar Identity, Project ID, Grants & Workspace Boundary
    # ------------------------------------------------------------------
    def test_04_task_c_wrong_sidecar_id_and_legacy_id_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            dfx = dph.prepare_disposable_fixture_root(t / 'disp_root')
            pdir = t / 'projects'
            env, _ = _make_disposable_env(t)
            _write_mock_project_meta(pdir, dfx['workspace'], sidecar_id='other-sidecar-id')

            with self.assertRaisesRegex(Invalid, 'WRONG_DISPOSABLE_SIDECAR_ID'):
                dwe.verify_disposable_sidecar_context(
                    dfx['workspace'], pdir, expected_sidecar_id=DISPOSABLE_ID, env=env, which=lambda _: 'agentapi'
                )
            with self.assertRaisesRegex(Invalid, 'DISPOSABLE_MUST_NOT_USE_LEGACY_SIDECAR_ID'):
                dwe.verify_disposable_sidecar_context(
                    dfx['workspace'], pdir, expected_sidecar_id='ab7-slot-once', env=env, which=lambda _: 'agentapi'
                )

    def test_05_task_c_wrong_project_id_and_missing_metadata_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            dfx = dph.prepare_disposable_fixture_root(t / 'disp_root')
            pdir = t / 'projects'
            pdir.mkdir()
            env, _ = _make_disposable_env(t, project_id='not-a-uuid')
            with self.assertRaisesRegex(Invalid, 'INVALID_DISPOSABLE_PROJECT_ID'):
                dwe.verify_disposable_sidecar_context(
                    dfx['workspace'], pdir, expected_sidecar_id=DISPOSABLE_ID, env=env, which=lambda _: 'agentapi'
                )
            env2, _ = _make_disposable_env(t, project_id=TEST_PROJ_UUID)
            with self.assertRaisesRegex(Invalid, 'PROJECT_METADATA_MISSING'):
                dwe.verify_disposable_sidecar_context(
                    dfx['workspace'], pdir, expected_sidecar_id=DISPOSABLE_ID, env=env2, which=lambda _: 'agentapi'
                )

    def test_06_task_c_missing_extra_wrong_ambiguous_grants_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            dfx = dph.prepare_disposable_fixture_root(t / 'disp_root')
            ws = dfx['workspace']
            pdir = t / 'projects'
            env, _ = _make_disposable_env(t)

            # Missing grant (only 2)
            _write_mock_project_meta(pdir, ws, grants=[f'read_file({ws}/{slot.RULE})', f'read_file({ws}/{slot.IN})'])
            with self.assertRaisesRegex(Invalid, 'UNEXPECTED_DISPOSABLE_GRANTS'):
                dwe.verify_disposable_sidecar_context(ws, pdir, expected_sidecar_id=DISPOSABLE_ID, env=env, which=lambda _: 'agentapi')

            # Extra grant (4)
            _write_mock_project_meta(pdir, ws, grants=[
                f'read_file({ws}/{slot.RULE})', f'read_file({ws}/{slot.IN})',
                f'write_file({ws}/{slot.OUT})', f'read_file({ws}/extra.txt)',
            ])
            with self.assertRaisesRegex(Invalid, 'UNEXPECTED_DISPOSABLE_GRANTS'):
                dwe.verify_disposable_sidecar_context(ws, pdir, expected_sidecar_id=DISPOSABLE_ID, env=env, which=lambda _: 'agentapi')

            # Wildcard grant
            _write_mock_project_meta(pdir, ws, grants=[
                f'read_file({ws}/*)', f'read_file({ws}/{slot.IN})', f'write_file({ws}/{slot.OUT})',
            ])
            with self.assertRaisesRegex(Invalid, 'UNSUPPORTED_DISPOSABLE_GRANT'):
                dwe.verify_disposable_sidecar_context(ws, pdir, expected_sidecar_id=DISPOSABLE_ID, env=env, which=lambda _: 'agentapi')

            # Ambiguous top-level allow
            _write_mock_project_meta(pdir, ws, top_allow=True)
            with self.assertRaisesRegex(Invalid, 'AMBIGUOUS_DISPOSABLE_GRANTS'):
                dwe.verify_disposable_sidecar_context(ws, pdir, expected_sidecar_id=DISPOSABLE_ID, env=env, which=lambda _: 'agentapi')

    def test_07_task_c_wrong_workspace_and_path_escape_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            dfx = dph.prepare_disposable_fixture_root(t / 'disp_root')
            other_ws = t / 'other_ws'
            other_ws.mkdir()
            pdir = t / 'projects'
            env, _ = _make_disposable_env(t)
            _write_mock_project_meta(pdir, dfx['workspace'], folder_uri=other_ws.as_uri())
            with self.assertRaisesRegex(Invalid, 'DISPOSABLE_WORKSPACE_MISMATCH'):
                dwe.verify_disposable_sidecar_context(
                    dfx['workspace'], pdir, expected_sidecar_id=DISPOSABLE_ID, env=env, which=lambda _: 'agentapi'
                )

    # ------------------------------------------------------------------
    # TASK B: Disposable Operational Wrapper — Real Legacy, Wrong Hash, No Hooks
    # ------------------------------------------------------------------
    def test_08_task_b_real_legacy_workspace_and_wrong_hashes_rejected(self):
        # Signature check: NO allow_real_legacy_workspace or test hooks
        params = set(inspect.signature(dph.run_disposable_platform_handshake).parameters.keys())
        self.assertTrue(params.isdisjoint({
            'allow_real_legacy_workspace', 'quiescence_checker', 'process_inspector',
            'on_handoff_armed', 'mid_session_hook', 'clock', 'verify_package',
        }))

        # Real legacy workspace rejected unconditionally
        real_root = Path(r'D:\AI-SYSTEM')
        if (real_root / 'AI_AGENT_BRIDGE_AB1_1A').is_dir():
            with self.assertRaisesRegex(Invalid, 'REAL_LEGACY_WORKSPACE_FORBIDDEN_IN_DISPOSABLE_MODE'):
                dph.verify_disposable_fixture_root_boundary(real_root)

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            dfx = dph.prepare_disposable_fixture_root(t / 'disp_root')
            s = t / 'disp_sess'
            dph.prepare_disposable_ready_session(
                session_dir=s, fixture_root=dfx['fixture_root'],
                candidate_sha256=CAND_HASH, expected_sidecar_id=DISPOSABLE_ID, now=T0,
            )
            bad_hashes = dict(dfx['fixture_hashes'])
            bad_hashes['AB84_LOOP_SERVICE.py'] = '0' * 64
            entry_sha = hashlib.sha256((PKG_DIR / 'disposable_watcher_entrypoint.py').read_bytes()).hexdigest()

            # Wrong package hash rejected
            with patch.object(dph, 'verify_package_manifest_integrity', side_effect=Invalid('PACKAGE_MANIFEST_HASH_MISMATCH')):
                with self.assertRaisesRegex(Invalid, 'PACKAGE_MANIFEST_HASH_MISMATCH'):
                    dph.run_disposable_platform_handshake(
                        fixture_root=dfx['fixture_root'], session_dir=s,
                        expected_package_manifest_sha256=CAND_HASH,
                        expected_fixture_hashes=dfx['fixture_hashes'],
                        expected_fixture_halt_sha256=dfx['fixture_halt_sha256'],
                        expected_fixture_permit_sha256=dfx['fixture_permit_sha256'],
                        expected_sidecar_id=DISPOSABLE_ID,
                        expected_watcher_executable=sys.executable,
                        expected_entrypoint_sha256=entry_sha,
                    )

            # Wrong entrypoint hash rejected
            with patch.object(dph, 'verify_package_manifest_integrity', return_value=CAND_HASH):
                with self.assertRaisesRegex(Invalid, 'ENTRYPOINT_HASH_MISMATCH'):
                    dph.run_disposable_platform_handshake(
                        fixture_root=dfx['fixture_root'], session_dir=s,
                        expected_package_manifest_sha256=CAND_HASH,
                        expected_fixture_hashes=dfx['fixture_hashes'],
                        expected_fixture_halt_sha256=dfx['fixture_halt_sha256'],
                        expected_fixture_permit_sha256=dfx['fixture_permit_sha256'],
                        expected_sidecar_id=DISPOSABLE_ID,
                        expected_watcher_executable=sys.executable,
                        expected_entrypoint_sha256='f' * 64,
                    )

            # Wrong fixture hash rejected by legacy evidence gate
            with patch.object(dph, 'verify_package_manifest_integrity', return_value=CAND_HASH), \
                 patch.object(ewa, 'verify_package_manifest_integrity', return_value=CAND_HASH), \
                 patch.object(dph, 'default_windows_quiescence_check', _quiescent_ok):
                with self.assertRaisesRegex(Invalid, 'HASH_MISMATCH'):
                    dph.run_disposable_platform_handshake(
                        fixture_root=dfx['fixture_root'], session_dir=s,
                        expected_package_manifest_sha256=CAND_HASH,
                        expected_fixture_hashes=bad_hashes,
                        expected_fixture_halt_sha256=dfx['fixture_halt_sha256'],
                        expected_fixture_permit_sha256=dfx['fixture_permit_sha256'],
                        expected_sidecar_id=DISPOSABLE_ID,
                        expected_watcher_executable=sys.executable,
                        expected_entrypoint_sha256=entry_sha,
                    )

    # ------------------------------------------------------------------
    # TASK E: Positive Disposable Context Fixture Test + Replay Rejection (Unit Scope Only)
    # ------------------------------------------------------------------
    def test_09_positive_disposable_context_fixture_and_replay_rejection(self):
        """Offline unit test using mock Sidecar metadata. NOT a real platform PASS."""
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            dfx = dph.prepare_disposable_fixture_root(t / 'disp_root')
            pdir = t / 'projects'
            _write_mock_project_meta(pdir, dfx['workspace'], sidecar_id=DISPOSABLE_ID)
            env, canary_log = _make_disposable_env(t)

            s = t / 'disp_s09'
            dph.prepare_disposable_ready_session(
                session_dir=s, fixture_root=dfx['fixture_root'],
                candidate_sha256=CAND_HASH, expected_sidecar_id=DISPOSABLE_ID, now=T0,
            )
            procs = []

            def launch_disp(*, session_dir, armed_path):
                code = (
                    'import sys; import disposable_watcher_entrypoint as dwe; '
                    f'sys.exit(dwe.disposable_watcher_main(sys.argv[1:], clock=lambda: {T0!r}))'
                )
                procs.append(subprocess.Popen(
                    [
                        sys.executable, '-B', '-c', code,
                        '--session-dir', str(session_dir),
                        '--project-dir', str(pdir),
                        '--expected-sidecar-id', DISPOSABLE_ID,
                        '--hold-seconds', '8.00',
                    ],
                    cwd=str(PKG_DIR), env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                ))

            coord = ewa.ExternalWatcherCoordinator(
                legacy_root=dfx['fixture_root'],
                candidate_sha256=CAND_HASH,
                quiescence_checker=_quiescent_ok,
                expected_hashes=dfx['fixture_hashes'],
                expected_halt_sha256=dfx['fixture_halt_sha256'],
                expected_permit_sha256=dfx['fixture_permit_sha256'],
                clock=lambda: T0,
                expected_watcher_executable=sys.executable,
            )
            try:
                res = coord.run_handshake(
                    session_dir=s, hold_seconds=8.0, session_timeout_seconds=20.0,
                    on_handoff_armed=launch_disp, agentapi_canary_log=canary_log,
                )
            finally:
                for p in procs:
                    _close_proc(p)

            self.assertEqual(res['status'], 'EXTERNAL_READY_HANDSHAKE_COMPLETE_CLOSED')
            self.assertEqual(res['authority_terminal_status'], 'ABANDONED')
            self.assertEqual(res['platform_handshake_status'], 'PENDING_PLATFORM_HANDSHAKE')
            self.assertEqual(res['stop_exit_evidence']['exit_reason'], 'STOP_FILE_CONSUMED')
            self.assertFalse(canary_log.exists())

            ready_obj = json.loads((s / 'watcher.ready.json').read_text(encoding='utf-8'))
            self.assertEqual(ready_obj['sidecar_id'], DISPOSABLE_ID)
            self.assertEqual(
                ready_obj['entrypoint_sha256'],
                hashlib.sha256((PKG_DIR / 'disposable_watcher_entrypoint.py').read_bytes()).hexdigest(),
            )

            # Replay rejected
            with self.assertRaisesRegex(Invalid, 'ABANDONED'):
                coord.run_handshake(session_dir=s, hold_seconds=5.0, session_timeout_seconds=12.0)

    # ------------------------------------------------------------------
    # Baseline Integrity Check (R03 + Coordinator R02 + Adapter R02 originals untouched)
    # ------------------------------------------------------------------
    def test_10_baselines_unmodified(self):
        for orig_dir, expected_sha in (
            (Path(r'D:\AI-SYSTEM\AB84D_UNIFIED_LIVE_CANDIDATE_V1_R03'), 'ef0bc74114723e2c6f4b204c00f766ee1931749353eff18b6f91aa8e04f313af'),
            (Path(r'D:\AI-SYSTEM\AB84D_B42_READY_COORDINATOR_V1_R02'), 'fb44b75525e241a134323d361ff4c1c40673e87d283684dc0509b619c19afddc'),
            (Path(r'D:\AI-SYSTEM\AB84D_B42_EXTERNAL_WATCHER_ADAPTER_V1_R02'), 'c948cd4ba503eededeb44c4baae83bb9d65e03e63d0b12f464756e8da323cea3'),
        ):
            if orig_dir.is_dir() and (orig_dir / 'SHA256SUMS.txt').is_file():
                self.assertEqual(owner_review.package_hash(orig_dir), expected_sha)


if __name__ == '__main__':
    unittest.main()
