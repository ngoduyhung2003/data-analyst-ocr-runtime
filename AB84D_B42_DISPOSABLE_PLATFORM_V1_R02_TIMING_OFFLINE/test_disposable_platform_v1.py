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

    # ------------------------------------------------------------------
    # 11. DISP-E01: Missing/wrong Sidecar ID, Project UUID, Entrypoint Path/Hash -> rejected BEFORE STOP
    # ------------------------------------------------------------------
    def test_11_disp_e01_ready_identity_pins_enforced_before_stop(self):
        entry_p = (PKG_DIR / 'disposable_watcher_entrypoint.py').resolve()
        entry_sha = hashlib.sha256(entry_p.read_bytes()).hexdigest()
        base_pins = {
            'mode': 'DISPOSABLE_SIDECAR_READY_ONLY',
            'expected_sidecar_id': DISPOSABLE_ID,
            'expected_project_uuid': TEST_PROJ_UUID,
            'expected_entrypoint_path': str(entry_p),
            'expected_entrypoint_sha256': entry_sha,
            'expected_package_manifest_sha256': CAND_HASH,
        }
        for case_name, mutate, err_code in (
            ('missing_sidecar', lambda d: d.pop('sidecar_id', None), 'WATCHER_SIDECAR_ID_MISMATCH'),
            ('wrong_sidecar', lambda d: d.__setitem__('sidecar_id', 'ab7-slot-once'), 'WATCHER_SIDECAR_ID_MISMATCH'),
            ('wrong_project_uuid', lambda d: d.__setitem__('project_uuid', '99999999-3333-4444-8555-666666666666'), 'WATCHER_PROJECT_UUID_MISMATCH'),
            ('wrong_entry_path', lambda d: d.__setitem__('entrypoint_path', str(PKG_DIR / 'other.py')), 'WATCHER_ENTRYPOINT_PATH_MISMATCH'),
            ('wrong_entry_hash', lambda d: d.__setitem__('entrypoint_sha256', '0' * 64), 'WATCHER_ENTRYPOINT_HASH_MISMATCH'),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                t = Path(tmp).resolve()
                dfx = dph.prepare_disposable_fixture_root(t / 'disp_root')
                s = t / f's11_{case_name}'
                created = dph.prepare_disposable_ready_session(
                    session_dir=s, fixture_root=dfx['fixture_root'],
                    candidate_sha256=CAND_HASH, expected_sidecar_id=DISPOSABLE_ID,
                    expected_project_uuid=TEST_PROJ_UUID, now=T0,
                )
                pins = dict(base_pins, expected_workspace=str(dfx['workspace']))

                def write_bad_ready(*, session_dir, armed_path):
                    payload = {
                        'status': 'READY_NO_DISPATCH', 'persistent_ready': True, 'lease_held': True,
                        'disposable_mode': 'DISPOSABLE_SIDECAR_READY_ONLY',
                        'role': 'watcher', 'role_id': created['manifest']['watcher_role_id'],
                        'sidecar_id': DISPOSABLE_ID, 'project_uuid': TEST_PROJ_UUID,
                        'workspace_path': str(dfx['workspace']),
                        'session_id': created['manifest']['session_id'],
                        'authority_db_uuid': created['manifest']['authority_db_uuid'],
                        'handshake_nonce': created['contract']['handshake_nonce'],
                        'pid': os.getpid() + 5000, 'creation_time_100ns': 123456,
                        'executable_path': sys.executable,
                        'entrypoint_path': str(entry_p), 'entrypoint_sha256': entry_sha,
                        'package_manifest_sha256': CAND_HASH,
                        'lease_id': '1' * 32, 'real_adapter_enabled': False,
                        'live_authorization': 'DISABLED', 'github_requests': 0, 'ai_dispatch': 0,
                    }
                    mutate(payload)
                    (session_dir / 'watcher.ready.json').write_bytes(canonical(payload))

                coord = ewa.ExternalWatcherCoordinator(
                    legacy_root=dfx['fixture_root'], candidate_sha256=CAND_HASH,
                    quiescence_checker=_quiescent_ok, expected_hashes=dfx['fixture_hashes'],
                    expected_halt_sha256=dfx['fixture_halt_sha256'], expected_permit_sha256=dfx['fixture_permit_sha256'],
                    clock=lambda: T0, expected_watcher_executable=sys.executable,
                    disposable_identity_pins=pins,
                )
                with self.assertRaisesRegex(Invalid, err_code):
                    coord.run_handshake(session_dir=s, hold_seconds=3.0, session_timeout_seconds=8.0, on_handoff_armed=write_bad_ready)
                self.assertFalse((s / 'watcher.stop').exists(), f'STOP written on {case_name}')

    # ------------------------------------------------------------------
    # 12. DISP-E01: Old external_watcher_entrypoint rejected before STOP + quiescence verified
    # ------------------------------------------------------------------
    def test_12_disp_e01_old_watcher_rejected_with_quiescence(self):
        import threading, time
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = dph.prepare_disposable_fixture_root(t / 'root')
            pdir = t / 'projects'
            _write_mock_project_meta(pdir, fx['workspace'], sidecar_id='ab7-slot-once')
            env, canary = _make_disposable_env(t)
            entry_sha = hashlib.sha256((PKG_DIR / 'disposable_watcher_entrypoint.py').read_bytes()).hexdigest()
            s = t / 'session'
            created = dph.prepare_disposable_ready_session(
                session_dir=s, fixture_root=fx['fixture_root'],
                candidate_sha256=CAND_HASH, expected_sidecar_id=DISPOSABLE_ID, now=T0,
            )
            procs = []
            done = threading.Event()

            def launch():
                dl = time.monotonic() + 10
                while not done.is_set() and time.monotonic() < dl:
                    if (s / 'handoff.armed.json').is_file() and (s / 'handoff.armed.json').stat().st_size:
                        procs.append(_spawn_external_watcher(s, {'project_dir': pdir, 'watcher_env': env}, hold_seconds=8.0))
                        return
                    time.sleep(0.025)

            th = threading.Thread(target=launch)
            th.start()
            try:
                with patch.object(dph, 'verify_package_manifest_integrity', return_value=CAND_HASH), \
                     patch.object(ewa, 'verify_package_manifest_integrity', return_value=CAND_HASH), \
                     patch.object(dph, 'default_windows_quiescence_check', _quiescent_ok), \
                     patch.object(dph, 'utc_text', lambda: T0):
                    with self.assertRaisesRegex(Invalid, 'WATCHER_DISPOSABLE_MODE_MISMATCH'):
                        dph.run_disposable_platform_handshake(
                            fixture_root=fx['fixture_root'], session_dir=s,
                            expected_package_manifest_sha256=CAND_HASH,
                            expected_fixture_hashes=fx['fixture_hashes'],
                            expected_fixture_halt_sha256=fx['fixture_halt_sha256'],
                            expected_fixture_permit_sha256=fx['fixture_permit_sha256'],
                            expected_sidecar_id=DISPOSABLE_ID,
                            expected_watcher_executable=sys.executable,
                            expected_entrypoint_sha256=entry_sha,
                            hold_seconds=8.0, session_timeout_seconds=18.0,
                        )
            finally:
                done.set()
                th.join()
                for p in procs:
                    _close_proc(p)

            self.assertEqual(len(procs), 1)
            self.assertFalse((s / 'watcher.stop').exists())
            self.assertTrue((s / 'handoff.revoked.json').is_file())
            self.assertEqual(created['store'].snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            self.assertEqual(ewa._probe_lock_state(fx['workspace'] / LOCKS[1]), 'FREE')
            self.assertFalse(canary.exists())

    # ------------------------------------------------------------------
    # 13. DISP-E01: EXIT receipt identity mismatch rejected
    # ------------------------------------------------------------------
    def test_13_disp_e01_exit_identity_mismatch_rejected(self):
        entry_p = (PKG_DIR / 'disposable_watcher_entrypoint.py').resolve()
        entry_sha = hashlib.sha256(entry_p.read_bytes()).hexdigest()
        pins = {
            'mode': 'DISPOSABLE_SIDECAR_READY_ONLY',
            'expected_sidecar_id': DISPOSABLE_ID,
            'expected_project_uuid': TEST_PROJ_UUID,
            'expected_entrypoint_path': str(entry_p),
            'expected_entrypoint_sha256': entry_sha,
            'expected_package_manifest_sha256': CAND_HASH,
            'expected_workspace': 'C:/tmp/ws',
        }
        ready = {
            'disposable_mode': 'DISPOSABLE_SIDECAR_READY_ONLY',
            'sidecar_id': DISPOSABLE_ID, 'project_uuid': TEST_PROJ_UUID,
            'entrypoint_path': str(entry_p), 'entrypoint_sha256': entry_sha,
            'package_manifest_sha256': CAND_HASH, 'workspace_path': 'C:/tmp/ws',
            'pid': 1234, 'creation_time_100ns': 5678, 'lease_id': '1' * 32,
        }
        exit_bad = dict(
            ready,
            status='EXTERNAL_WATCHER_EXITED', role='watcher', role_id='r1',
            session_id='s1', authority_db_uuid='d1', handshake_nonce='n' * 32,
            lease_released=True, real_adapter_enabled=False, live_authorization='DISABLED',
            github_requests=0, ai_dispatch=0, exit_reason='STOP_FILE_CONSUMED',
            stop_file_sha256='a' * 64, sidecar_id='tampered-sidecar',
        )
        manifest = {'watcher_role_id': 'r1', 'session_id': 's1', 'authority_db_uuid': 'd1'}
        contract = {'handshake_nonce': 'n' * 32}
        with self.assertRaisesRegex(Invalid, 'WATCHER_EXIT_IDENTITY_MISMATCH:sidecar_id'):
            ewa.ExternalWatcherCoordinator._verify_exit_receipt(
                exit_bad, manifest=manifest, contract=contract, ready_payload=ready,
                expected_stop_sha256='a' * 64, disposable_pins=pins,
            )

    # ------------------------------------------------------------------
    # 14. Task B: Wrong Project UUID, Session Path Escape & Manifest Workspace Mismatch
    # ------------------------------------------------------------------
    def test_14_task_b_project_uuid_session_escape_and_manifest_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            dfx = dph.prepare_disposable_fixture_root(t / 'disp_root')
            pdir = t / 'projects'
            _write_mock_project_meta(pdir, dfx['workspace'], project_id=TEST_PROJ_UUID, sidecar_id=DISPOSABLE_ID)
            env, _ = _make_disposable_env(t, project_id=TEST_PROJ_UUID)

            # Wrong expected_project_uuid rejected
            with self.assertRaisesRegex(Invalid, 'WRONG_DISPOSABLE_PROJECT_UUID'):
                dwe.verify_disposable_sidecar_context(
                    dfx['workspace'], pdir, expected_sidecar_id=DISPOSABLE_ID,
                    expected_project_uuid='99999999-3333-4444-8555-666666666666',
                    env=env, which=lambda _: 'agentapi',
                )

            # Session dir outside approved_session_root rejected
            approved_root = t / 'approved_sessions'
            approved_root.mkdir()
            with self.assertRaisesRegex(Invalid, 'SESSION_DIR_OUTSIDE_APPROVED_ROOT'):
                dph.prepare_disposable_ready_session(
                    session_dir=t / 'escaped_session', fixture_root=dfx['fixture_root'],
                    candidate_sha256=CAND_HASH, expected_sidecar_id=DISPOSABLE_ID,
                    approved_session_root=approved_root, now=T0,
                )

            # Manifest pointing to another workspace rejected by Coordinator
            dfx2 = dph.prepare_disposable_fixture_root(t / 'disp_root_2')
            s_other = approved_root / 's_other'
            dph.prepare_disposable_ready_session(
                session_dir=s_other, fixture_root=dfx2['fixture_root'],
                candidate_sha256=CAND_HASH, expected_sidecar_id=DISPOSABLE_ID,
                approved_session_root=approved_root, now=T0,
            )
            coord = ewa.ExternalWatcherCoordinator(
                legacy_root=dfx['fixture_root'], candidate_sha256=CAND_HASH,
                quiescence_checker=_quiescent_ok, expected_hashes=dfx['fixture_hashes'],
                expected_halt_sha256=dfx['fixture_halt_sha256'], expected_permit_sha256=dfx['fixture_permit_sha256'],
                clock=lambda: T0,
            )
            with self.assertRaisesRegex(Invalid, 'MANIFEST_WORKSPACE_MISMATCH'):
                coord.run_handshake(session_dir=s_other, hold_seconds=3.0, session_timeout_seconds=8.0)

    # ------------------------------------------------------------------
    # 15. Task C & D: Positive Disposable Operational Wrapper Fixture + Platform Launcher Gate
    # ------------------------------------------------------------------
    def test_15_positive_disposable_operational_wrapper_and_launcher_gate(self):
        import threading, time
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp).resolve()
            fx = dph.prepare_disposable_fixture_root(t / 'root')
            approved_root = t / 'approved_sessions'
            approved_root.mkdir()
            pdir = t / 'projects'
            _write_mock_project_meta(pdir, fx['workspace'], project_id=TEST_PROJ_UUID, sidecar_id=DISPOSABLE_ID)
            env, canary = _make_disposable_env(t, project_id=TEST_PROJ_UUID)
            entry_p = (PKG_DIR / 'disposable_watcher_entrypoint.py').resolve()
            entry_sha = hashlib.sha256(entry_p.read_bytes()).hexdigest()

            s = approved_root / 'disp_pos'
            dph.prepare_disposable_ready_session(
                session_dir=s, fixture_root=fx['fixture_root'],
                candidate_sha256=CAND_HASH, expected_sidecar_id=DISPOSABLE_ID,
                expected_project_uuid=TEST_PROJ_UUID, approved_session_root=approved_root, now=T0,
            )
            procs = []
            done = threading.Event()

            def launch_disp():
                dl = time.monotonic() + 10
                while not done.is_set() and time.monotonic() < dl:
                    if (s / 'handoff.armed.json').is_file() and (s / 'handoff.armed.json').stat().st_size:
                        procs.append(subprocess.Popen(
                            [
                                sys.executable, '-B', str(entry_p),
                                '--session-dir', str(s),
                                '--project-dir', str(pdir),
                                '--expected-sidecar-id', DISPOSABLE_ID,
                                '--expected-project-uuid', TEST_PROJ_UUID,
                                '--hold-seconds', '8.00',
                            ],
                            cwd=str(PKG_DIR), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                        ))
                        return
                    time.sleep(0.025)

            th = threading.Thread(target=launch_disp)
            th.start()
            pkg_sums = PKG_DIR / 'SHA256SUMS.txt'
            cur_pkg_sha = hashlib.sha256(pkg_sums.read_bytes()).hexdigest() if pkg_sums.is_file() else CAND_HASH
            try:
                # Re-prepare with cur_pkg_sha so watcher & controller agree on package hash
                import shutil
                shutil.rmtree(s)
                dph.prepare_disposable_ready_session(
                    session_dir=s, fixture_root=fx['fixture_root'],
                    candidate_sha256=cur_pkg_sha, expected_sidecar_id=DISPOSABLE_ID,
                    expected_project_uuid=TEST_PROJ_UUID, approved_session_root=approved_root, now=T0,
                )
                with patch.object(dph, 'verify_package_manifest_integrity', return_value=cur_pkg_sha), \
                     patch.object(ewa, 'verify_package_manifest_integrity', return_value=cur_pkg_sha), \
                     patch.object(dph, 'default_windows_quiescence_check', _quiescent_ok):
                    res = dph.run_disposable_platform_handshake(
                        fixture_root=fx['fixture_root'], session_dir=s,
                        expected_package_manifest_sha256=cur_pkg_sha,
                        expected_fixture_hashes=fx['fixture_hashes'],
                        expected_fixture_halt_sha256=fx['fixture_halt_sha256'],
                        expected_fixture_permit_sha256=fx['fixture_permit_sha256'],
                        expected_sidecar_id=DISPOSABLE_ID,
                        expected_project_uuid=TEST_PROJ_UUID,
                        approved_session_root=approved_root,
                        expected_watcher_executable=sys.executable,
                        expected_entrypoint_sha256=entry_sha,
                        require_verified_platform_launcher=False,
                        hold_seconds=8.0, session_timeout_seconds=20.0,
                    )
            finally:
                done.set()
                th.join()
                for p in procs:
                    _close_proc(p)

            self.assertEqual(res['status'], 'EXTERNAL_READY_HANDSHAKE_COMPLETE_CLOSED')
            self.assertEqual(res['disposable_sidecar_id'], DISPOSABLE_ID)
            self.assertEqual(res['disposable_project_uuid'], TEST_PROJ_UUID)
            self.assertEqual(res['disposable_entrypoint_sha256'], entry_sha)
            self.assertEqual(res['platform_handshake_status'], 'PENDING_PLATFORM_HANDSHAKE')
            self.assertFalse(canary.exists())
            if os.name == 'nt':
                lev = res['observed_verified_identity']['launcher_evidence']
                self.assertTrue(lev['os_executable_verified'])
                self.assertTrue(lev['script_identity_verified'])
                self.assertFalse(lev['platform_launcher_verified'])

    # ------------------------------------------------------------------
    # 16. Disposable V1 baseline preserved unmodified
    # ------------------------------------------------------------------
    def test_16_disposable_v1_baseline_preserved(self):
        v1_dir = Path(r'D:\AI-SYSTEM\AB84D_B42_DISPOSABLE_PLATFORM_V1')
        if v1_dir.is_dir() and (v1_dir / 'SHA256SUMS.txt').is_file():
            self.assertEqual(
                owner_review.package_hash(v1_dir),
                '37193b844b08a89ec1b71ddd60bbfc8da72aa0bf3f8383a08b25b041df9163f3',
            )


if __name__ == '__main__':
    unittest.main()
