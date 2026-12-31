"""Comprehensive Offline Test Suite for AB84D-R052-CONSENT-TIMING-REMEDIATION (R05.3).

Exercises the ACTUAL patched `owner_permit_issuer.issue_independent_live_permit()` implementation
with deterministic clocks and mocked OS/console/transport boundaries under pinned offline_test_guard.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock
import uuid
from pathlib import Path

ORCH_R05_3_DIR = Path(__file__).resolve().parent
R05_3_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_3')
R05_2_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_2')
R05_1_DIR = Path(r'D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_1')
PREP_DIR = Path(r'D:\AI-SYSTEM\AB84D_R05_1_SESSION_PREP_R01')
ORCH_HELPER_DIR = Path(r'D:\AI-SYSTEM\AB84D_R05_1_ORCHESTRATION_R02_2_1')
R05_2_ORCH_DIR = Path(r'D:\AI-SYSTEM\AB84D_R05_2_ORCHESTRATION_R01')

for _p in (
    str(R05_3_DIR / 'offline_test_guard'),
    str(R05_3_DIR),
    str(PREP_DIR),
    str(ORCH_HELPER_DIR),
):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(R05_3_DIR)

import owner_permit_issuer as opi
from launch_operational_controller import verify_extracted_candidate_manifest
from operational_authority import RuntimeCutoverEvidence
from operational_inventory_baseline import (
    ISSUE_17_PIN,
    ISSUE_18_PIN,
    ISSUE_19_PIN,
    ISSUE_20_PIN,
    ISSUE_21_PIN,
    check_operational_inventory,
)
from plan_protocol import Invalid, canonical
from platform_host_attestation import IndependentPlatformPins, PlatformHostEvidence
from proposal_registry import PROPOSAL_REPO_ID, canonical_digest
from provenance_store_v3 import ProvenanceStoreV3
from publish_r04_session_callback import publish_r04_session_callback
from r05_provenance_launch_gate import (
    R05ProvenanceLaunchGateConfig,
    enforce_r05_provenance_launch_gate,
    verify_launch_gate_proof,
)
from prepare_proposal_bound_r05_session import prepare_proposal_bound_session
from sidecar_session_binding import bind_sidecar_for_operational_watcher, verify_cleanup_and_restore
import unified_live_candidate as ulc


def _build_valid_21_rows() -> list[dict]:
    rows = [
        {'number': n, 'id': 6000000000 + n, 'state': 'closed', 'comments': 0, 'user': {'login': 'ngoduyhung2003'}, 'title': f'h-{n}', 'body': f'b-{n}'}
        for n in range(1, 16)
    ]
    rows.append({'number': 16, 'id': 6693800912, 'state': 'open', 'comments': 1, 'user': {'login': 'ngoduyhung2003'}, 'title': 'h-16', 'body': 'b-16'})
    live06_plan = json.loads(Path(r'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r04_06\session_bundle_meta.json').read_text(encoding='utf-8'))['plan']
    body_map = {
        20: ulc._expected_issue_body(ulc.wire_task(live06_plan, 'A'))['body'],
        21: ulc._expected_issue_body(ulc.wire_task(live06_plan, 'B'))['body'],
    }
    for sess_name, num in (('live_r03_03', 17), ('live_inv_r01_04c', 18), ('live_inv_r02_05', 19)):
        p = json.loads(Path(rf'D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\{sess_name}\session_bundle_meta.json').read_text(encoding='utf-8'))['plan']
        body_map[num] = ulc._expected_issue_body(ulc.wire_task(p, 'A'))['body']
    for pin in (ISSUE_17_PIN, ISSUE_18_PIN, ISSUE_19_PIN, ISSUE_20_PIN, ISSUE_21_PIN):
        rows.append({
            'number': pin['number'], 'id': pin['id'], 'url': pin['url'], 'repository_url': pin['repository_url'],
            'user': {'login': pin['author_login']}, 'state': pin['state'], 'comments': pin['comments'],
            'created_at': pin['created_at'], 'title': pin['title'], 'body': body_map[pin['number']],
        })
    return rows

R05_3_MANIFEST = '962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745'
R05_2_MANIFEST = '2d5c2b0ed2b4218de1748006cc0ef84b0932d55576f194cce2fb33f234e98328'
R05_1_MANIFEST = 'bf46c4342760d984e79b43eac2f560cce5d7074be1f2bbf095a64598724db3da'


class _SeqClock:
    def __init__(self, times: list[str]):
        self._times = list(times)
        self._idx = 0

    def __call__(self) -> str:
        val = self._times[min(self._idx, len(self._times) - 1)]
        self._idx += 1
        return val

    def now_utc(self) -> str:
        return self()


class _EchoChallengeStdin:
    """Captures the displayed challenge phrase from stdout and returns it on readline()."""

    def __init__(self, out_buf: io.StringIO, *, on_read=None):
        self._out = out_buf
        self._on_read = on_read

    def isatty(self) -> bool:
        return True

    def readline(self) -> str:
        if self._on_read is not None:
            self._on_read()
        lines = [ln for ln in self._out.getvalue().splitlines() if ln.startswith('APPROVE LIVE_BOUNDED ')]
        assert lines, f'CHALLENGE_PHRASE_NOT_DISPLAYED:{self._out.getvalue()}'
        return lines[-1] + '\n'


class TestR053ConsentTimingAndE2E(unittest.TestCase):
    def setUp(self):
        self.assertTrue(bool(GUARD_PROOF))
        self.tmp = Path(tempfile.mkdtemp(prefix='ab84d_r053_'))
        self.ws_dir = self.tmp / 'workspace'
        (self.ws_dir / 'state' / 'AB74_runtime_service').mkdir(parents=True, exist_ok=True)
        (self.ws_dir / 'state' / 'AB7_slot_archive').mkdir(parents=True, exist_ok=True)
        (self.ws_dir / 'state' / 'AB7_slot_recycle.lock').write_bytes(b'0')
        (self.ws_dir / 'state' / 'AB74_runtime_service' / 'watch.lock').write_bytes(b'0')

        self.trusted_root = self.tmp / 'trusted_sessions'
        self.trusted_root.mkdir(parents=True, exist_ok=True)
        self.prov_dir = self.tmp / 'provenance'
        self.prov_dir.mkdir(parents=True, exist_ok=True)
        self.prov_db = self.prov_dir / 'provenance.db'
        self.anchor_path = self.prov_dir / 'PROVENANCE_ANCHOR.json'
        info = ProvenanceStoreV3.initialize(self.prov_db, self.anchor_path, trusted_clock=_SeqClock(['2026-12-28T06:01:40Z']))
        self.anchor_sha = info['anchor_sha256']
        self.v3_store = ProvenanceStoreV3(self.anchor_path, expected_anchor_sha256=self.anchor_sha, trusted_clock=_SeqClock(['2026-12-28T06:01:45Z']))

        self.pin_path = self.prov_dir / 'TRUSTED_ANCHOR_PIN.json'
        pin_bytes = json.dumps({
            'schema_version': '1.0',
            'task_id': 'SYNTH-R053-PIN',
            'repository_id': PROPOSAL_REPO_ID,
            'canonical_db_path': str(self.prov_db.resolve()),
            'canonical_anchor_path': str(self.anchor_path.resolve()),
            'accepted_database_uuid': info['provenance_db_uuid'],
            'accepted_anchor_sha256': self.anchor_sha,
            'trust_source': 'ISOLATED_TEST_FIXTURE',
        }).encode('utf-8')
        self.pin_path.write_bytes(pin_bytes)
        self.pin_sha = hashlib.sha256(pin_bytes).hexdigest()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _prepare_fixture(self, name: str, task_id: str, issue_num: int, created_at: str = '2026-12-28T06:01:47Z'):
        obj = {'task_id': task_id, 'operation': 'echo_ping', 'synthetic': True, 'live_authorized': False, 'dispatch_authorized': False}
        raw = json.dumps(obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
        self.v3_store.register_proposal(
            task_id=task_id, repository_id=PROPOSAL_REPO_ID, issue_id=99500 + issue_num, issue_number=issue_num,
            payload_sha256=hashlib.sha256(raw).hexdigest(), canonical_digest=canonical_digest(obj), expires_at='2027-01-31T23:59:59Z',
        )
        sdir = self.trusted_root / name
        prepare_proposal_bound_session(
            session_dir=sdir, proposal_task_id=task_id, expected_candidate_manifest_sha256=R05_3_MANIFEST,
            workspace_dir=self.ws_dir, candidate_dir=R05_3_DIR, trusted_authority_root=self.trusted_root,
            trusted_pin_path=self.pin_path, expected_pin_sha256=self.pin_sha, now_fn=lambda: created_at,
        )
        meta = json.loads((sdir / 'session_bundle_meta.json').read_text(encoding='utf-8'))
        manifest, plan = meta['manifest'], meta['plan']
        anchor = ulc.IndependentAnchor(sdir / 'anchor.db')
        store = ulc.AuthorityStore(manifest, plan, anchor=anchor)
        ctrl_lease = ulc.LiveRoleLease(
            ulc.canonical_role_lock_path(store.workspace, 'controller'),
            'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
        )
        ctrl_lease.acquire()

        w_pid = os.getpid() + 1000
        w_lease_id = str(uuid.uuid4())
        store.record_lease('watcher', w_lease_id, manifest['watcher_role_id'], w_pid, active=True)
        w_ev = {
            'session_id': manifest['session_id'],
            'authority_db_uuid': manifest['authority_db_uuid'],
            'role': 'watcher',
            'role_id': manifest['watcher_role_id'],
            'lease_id': w_lease_id,
            'pid': w_pid,
            'creation_time_100ns': 1234567890,
            'executable_path': sys.executable,
            'observed_at': created_at,
        }
        entry_p = R05_3_DIR / 'final_runtime_entrypoints.py'
        entry_sha = hashlib.sha256(entry_p.read_bytes()).hexdigest()
        host_sha = 'a' * 64
        grants = (
            f'read_file({self.ws_dir.as_posix()}/AB7_SLOT_RULES.md)',
            f'read_file({self.ws_dir.as_posix()}/inbox/AB7-SLOT.task.json)',
            f'write_file({self.ws_dir.as_posix()}/outbox/AB7-SLOT.result.json)',
        )
        pins = IndependentPlatformPins(
            expected_host_sha256=host_sha, expected_host_name='language_server.exe',
            expected_sidecar_id='ab84d-ready-probe-once', expected_project_uuid='7b27e1a8-2658-4eb5-906d-ea03721fb327',
            expected_entrypoint_path=str(entry_p), expected_entrypoint_sha256=entry_sha,
            expected_grants=grants, expected_candidate_sha256=R05_3_MANIFEST,
        )
        plat_ev = PlatformHostEvidence(
            launcher_executable_path=r'C:\synthetic\language_server.exe', launcher_executable_sha256=host_sha,
            watcher_pid=w_pid, watcher_creation_time_100ns=1234567890, watcher_executable_path=sys.executable,
            parent_pid=9999, parent_name='language_server.exe', parsed_entrypoint_path=str(entry_p),
            parsed_entrypoint_sha256=entry_sha, parsed_session_dir=str(sdir), sidecar_id='ab84d-ready-probe-once',
            project_uuid='7b27e1a8-2658-4eb5-906d-ea03721fb327', workspace_path=str(self.ws_dir),
            exact_grants=grants, candidate_sha256=R05_3_MANIFEST, session_id=manifest['session_id'],
            watcher_lease_id=w_lease_id, observed_at=created_at, physical_watch_lock_state='BUSY',
        )
        ce = RuntimeCutoverEvidence(
            session_id=manifest['session_id'], candidate_sha256=R05_3_MANIFEST,
            legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
            cutover_lock_gate_sha256=hashlib.sha256((R05_3_DIR / 'cutover_lock_gate.py').read_bytes()).hexdigest(),
            verified_at=created_at,
        )
        return sdir, store, manifest, plan, ctrl_lease, w_ev, plat_ev, pins, ce

    def _run_patched_issuer(
        self,
        *,
        store, manifest, plan, ctrl_lease, w_ev, plat_ev, pins, ce, permit_id: str,
        clock_seq: list[str],
        challenge_ttl_seconds: int | None = None,
        focus_retries: int = 0,
    ) -> tuple[dict, object, str]:
        out_buf = io.StringIO()
        fake_stdin = _EchoChallengeStdin(out_buf)
        clock = _SeqClock(clock_seq)
        console_ok = {'session_id': 1, 'owner_account_id': 'Asus-FPT', 'console_hwnd_verified': True, 'foreground_verified': True, 'same_account': True, 'interactive': True}
        focus_calls = {'n': 0}

        def fake_console(*, expected_owner_account, stdin=None, stdout=None):
            focus_calls['n'] += 1
            if focus_calls['n'] <= focus_retries:
                raise Invalid('WINDOWS_FOREGROUND_CONSOLE_REQUIRED')
            return console_ok

        def fake_proc_insp(pid):
            return {'inspection_verified': True, 'alive': True, 'creation_time_100ns': 1234567890, 'executable_path': sys.executable}

        kwargs = dict(
            store=store, manifest=manifest, plan=plan, controller_lease=ctrl_lease,
            watcher_lease_evidence=w_ev, expected_owner_account='Asus-FPT',
            platform_evidence=plat_ev, platform_pins=pins, cutover_evidence=ce,
            permit_id=permit_id, now_fn=clock,
        )
        if challenge_ttl_seconds is not None:
            kwargs['challenge_ttl_seconds'] = challenge_ttl_seconds

        with mock.patch.object(opi, 'verify_windows_foreground_owner_console', side_effect=fake_console), \
             mock.patch.object(opi, '_inspect_windows_process', side_effect=fake_proc_insp), \
             mock.patch.object(opi, '_probe_physical_lock_busy', return_value='BUSY'), \
             mock.patch.object(opi.time, 'sleep', return_value=None), \
             mock.patch.object(ulc, 'verify_windows_interactive_console', return_value=console_ok), \
             mock.patch.object(opi.sys, 'stdout', out_buf), \
             mock.patch.object(opi.sys, 'stdin', fake_stdin):
            permit, bundle = opi.issue_independent_live_permit(**kwargs)
        return permit, bundle, out_buf.getvalue()

    def test_01_pilot03_historical_120s_failure_repro(self):
        _, store, man, plan, lease, w_ev, p_ev, pins, ce = self._prepare_fixture('s1', 'SYNTH-R053-001', 1)
        w_ev['observed_at'] = '2026-12-28T06:03:30Z'
        try:
            with self.assertRaisesRegex(Invalid, 'CHALLENGE_EXPIRED'):
                self._run_patched_issuer(
                    store=store, manifest=man, plan=plan, ctrl_lease=lease, w_ev=w_ev,
                    plat_ev=p_ev, pins=pins, ce=ce, permit_id='PRM-R053TEST0001',
                    clock_seq=['2026-12-28T06:03:30Z', '2026-12-28T06:03:30Z', '2026-12-28T06:05:44Z'],
                    challenge_ttl_seconds=120,
                )
        finally:
            lease.release()

    def test_02_focus_wait_does_not_consume_ttl_and_134s_succeeds(self):
        _, store, man, plan, lease, w_ev, p_ev, pins, ce = self._prepare_fixture('s2', 'SYNTH-R053-002', 2)
        w_ev['observed_at'] = '2026-12-28T06:03:30Z'
        try:
            # pre-focus at 06:03:30Z, 2 focus retries (12s elapsed -> post-focus issued_at=06:03:42Z),
            # Owner responds 134s after post-focus (06:05:56Z) -> default 240s TTL SUCCEEDS!
            permit, _, disp = self._run_patched_issuer(
                store=store, manifest=man, plan=plan, ctrl_lease=lease, w_ev=w_ev,
                plat_ev=p_ev, pins=pins, ce=ce, permit_id='PRM-R053TEST0002',
                clock_seq=['2026-12-28T06:03:30Z', '2026-12-28T06:03:42Z', '2026-12-28T06:05:56Z'],
                focus_retries=2,
            )
            self.assertEqual(permit['issued_at'], '2026-12-28T06:03:42Z')
            self.assertEqual(permit['confirmed_at'], '2026-12-28T06:05:56Z')
            self.assertIn('Plan Expires     : 2026-12-28T06:11:47Z', disp)
            self.assertIn('Challenge Exp    : 2026-12-28T06:07:42Z (240s)', disp)
            self.assertIn('Effective Cutoff : 2026-12-28T06:07:42Z (240s max;', disp)
        finally:
            lease.release()

    def test_03_challenge_expiry_boundary_240s_exact_vs_241s(self):
        _, store1, man1, plan1, lease1, w1, p1, pins1, ce1 = self._prepare_fixture('s3a', 'SYNTH-R053-003A', 3)
        w1['observed_at'] = '2026-12-28T06:03:00Z'
        try:
            permit, _, _ = self._run_patched_issuer(
                store=store1, manifest=man1, plan=plan1, ctrl_lease=lease1, w_ev=w1,
                plat_ev=p1, pins=pins1, ce=ce1, permit_id='PRM-R053TEST003A',
                clock_seq=['2026-12-28T06:03:00Z', '2026-12-28T06:03:00Z', '2026-12-28T06:07:00Z'],
            )
            self.assertEqual(permit['confirmed_at'], '2026-12-28T06:07:00Z')
        finally:
            lease1.release()

        _, store2, man2, plan2, lease2, w2, p2, pins2, ce2 = self._prepare_fixture('s3b', 'SYNTH-R053-003B', 4)
        w2['observed_at'] = '2026-12-28T06:03:00Z'
        try:
            with self.assertRaisesRegex(Invalid, 'CHALLENGE_EXPIRED'):
                self._run_patched_issuer(
                    store=store2, manifest=man2, plan=plan2, ctrl_lease=lease2, w_ev=w2,
                    plat_ev=p2, pins=pins2, ce=ce2, permit_id='PRM-R053TEST003B',
                    clock_seq=['2026-12-28T06:03:00Z', '2026-12-28T06:03:00Z', '2026-12-28T06:07:01Z'],
                )
        finally:
            lease2.release()

    def test_04_plan_30s_safety_boundary_and_capped_effective_cutoff_display(self):
        # Plan expires at 06:11:47Z; issued at 06:10:07Z (100s left -> effective cutoff 06:11:16Z, 69s max!)
        _, store1, man1, plan1, lease1, w1, p1, pins1, ce1 = self._prepare_fixture('s4a', 'SYNTH-R053-004A', 5)
        w1['observed_at'] = '2026-12-28T06:10:07Z'
        try:
            permit, _, disp = self._run_patched_issuer(
                store=store1, manifest=man1, plan=plan1, ctrl_lease=lease1, w_ev=w1,
                plat_ev=p1, pins=pins1, ce=ce1, permit_id='PRM-R053TEST004A',
                clock_seq=['2026-12-28T06:10:07Z', '2026-12-28T06:10:07Z', '2026-12-28T06:11:16Z'],
            )
            self.assertIn('Effective Cutoff : 2026-12-28T06:11:16Z (69s max;', disp)
            self.assertEqual(permit['confirmed_at'], '2026-12-28T06:11:16Z')
        finally:
            lease1.release()

        # Exactly 30s remaining (06:11:17Z -> 06:11:17Z + 30s == 06:11:47Z, NOT strictly <) MUST fail closed!
        _, store2, man2, plan2, lease2, w2, p2, pins2, ce2 = self._prepare_fixture('s4b', 'SYNTH-R053-004B', 6)
        w2['observed_at'] = '2026-12-28T06:10:07Z'
        try:
            with self.assertRaisesRegex(Invalid, 'PERMIT_EXPIRED'):
                self._run_patched_issuer(
                    store=store2, manifest=man2, plan=plan2, ctrl_lease=lease2, w_ev=w2,
                    plat_ev=p2, pins=pins2, ce=ce2, permit_id='PRM-R053TEST004B',
                    clock_seq=['2026-12-28T06:10:07Z', '2026-12-28T06:10:07Z', '2026-12-28T06:11:17Z'],
                )
        finally:
            lease2.release()

    def test_05_insufficient_plan_lifetime_fails_before_display(self):
        _, store, man, plan, lease, w_ev, p_ev, pins, ce = self._prepare_fixture('s5', 'SYNTH-R053-005', 7)
        w_ev['observed_at'] = '2026-12-28T06:11:17Z'
        try:
            with self.assertRaisesRegex(Invalid, 'PERMIT_EXPIRED'):
                self._run_patched_issuer(
                    store=store, manifest=man, plan=plan, ctrl_lease=lease, w_ev=w_ev,
                    plat_ev=p_ev, pins=pins, ce=ce, permit_id='PRM-R053TEST0005',
                    clock_seq=['2026-12-28T06:11:17Z', '2026-12-28T06:11:17Z'],
                )
        finally:
            lease.release()

    def test_06_replay_rejection(self):
        _, store, man, plan, lease, w_ev, p_ev, pins, ce = self._prepare_fixture('s6', 'SYNTH-R053-006', 8)
        w_ev['observed_at'] = '2026-12-28T06:03:00Z'
        try:
            self._run_patched_issuer(
                store=store, manifest=man, plan=plan, ctrl_lease=lease, w_ev=w_ev,
                plat_ev=p_ev, pins=pins, ce=ce, permit_id='PRM-R053TEST0006',
                clock_seq=['2026-12-28T06:03:00Z', '2026-12-28T06:03:00Z', '2026-12-28T06:03:10Z'],
            )
            with self.assertRaisesRegex(Invalid, 'PERMIT_ISSUANCE_REPLAY_DETECTED|SESSION_TERMINAL_NO_REACTIVATE'):
                self._run_patched_issuer(
                    store=store, manifest=man, plan=plan, ctrl_lease=lease, w_ev=w_ev,
                    plat_ev=p_ev, pins=pins, ce=ce, permit_id='PRM-R053TEST0006',
                    clock_seq=['2026-12-28T06:03:12Z', '2026-12-28T06:03:12Z', '2026-12-28T06:03:15Z'],
                )
        finally:
            lease.release()

    def test_07_complete_offline_integrated_e2e_consent_to_callback_and_rollback(self):
        sdir, store, man, plan, lease, w_ev, p_ev, pins, ce = self._prepare_fixture('s7_e2e', 'SYNTH-R053-E2E', 9)
        w_ev['observed_at'] = '2026-12-28T06:03:30Z'
        sc = self.tmp / 'sidecar.json'
        bk = sdir / 'sidecar.bak.json'
        orig_sc = (json.dumps({'command': sys.executable, 'args': ['-B', 'old.py'], 'restart_policy': 'never'}) + '\n').encode('utf-8')
        sc.write_bytes(orig_sc)
        orig_sc_sha = hashlib.sha256(orig_sc).hexdigest()
        bind_sidecar_for_operational_watcher(
            sidecar_path=sc, backup_path=bk, python_exe=sys.executable,
            watcher_script=R05_3_DIR / 'launch_operational_watcher.py', session_dir=sdir,
        )
        try:
            # 1. Patched consent at 134s
            permit, _, _ = self._run_patched_issuer(
                store=store, manifest=man, plan=plan, ctrl_lease=lease, w_ev=w_ev,
                plat_ev=p_ev, pins=pins, ce=ce, permit_id='PRM-R053E2E00009',
                clock_seq=['2026-12-28T06:03:30Z', '2026-12-28T06:03:30Z', '2026-12-28T06:05:44Z'],
            )
            # 2. Provenance Launch Gate
            gcfg = R05ProvenanceLaunchGateConfig(
                proposal_task_id='SYNTH-R053-E2E', provenance_anchor_path=self.anchor_path,
                expected_anchor_sha256=self.anchor_sha, expected_canonical_db_path=self.prov_db.resolve(),
                trusted_authority_db_root=self.trusted_root, expected_r05_candidate_sha256=R05_3_MANIFEST,
            )
            proof = enforce_r05_provenance_launch_gate(
                config=gcfg, authority_store=store, manifest=man, plan=plan, permit=permit,
                now_fn=lambda: '2026-12-28T06:05:45Z',
            )
            verify_launch_gate_proof(proof, snap=store.snapshot())
            # 3. V5 21-issue Inventory Validation
            inv = check_operational_inventory(_build_valid_21_rows(), plan)
            self.assertEqual(inv['issue_count'], 21)
            # 4. Mocked A/B 4-archive completion
            ad = self.ws_dir / 'state' / 'AB7_slot_archive'
            a1, a2, b1, b2 = b'{"s":"A","i":22}\n', b'{"s":"A","l":"R"}\n', b'{"s":"B","i":23}\n', b'{"s":"B","l":"R"}\n'
            (ad / 'issue-22.json').write_bytes(a1); (ad / 'lifecycle-22.json').write_bytes(a2)
            (ad / 'issue-23.json').write_bytes(b1); (ad / 'lifecycle-23.json').write_bytes(b2)
            c = sqlite3.connect(str(sdir / 'authority.db'))
            rec = json.loads(c.execute('SELECT record FROM meta WHERE id=1;').fetchone()[0])
            rec['status'] = 'COMPLETE'
            rec['leases']['watcher']['active'] = False
            rec['steps'] = [
                {'step': 'A', 'phase': 'RELEASED', 'issue': 22, 'task_id': plan['steps'][0]['task_id'], 'nonce': plan['steps'][0]['nonce'], 'dispatch_confirmed_at': '2026-12-28T06:06:00Z', 'archive_sha256': hashlib.sha256(a1).hexdigest(), 'lifecycle_archive_sha256': hashlib.sha256(a2).hexdigest()},
                {'step': 'B', 'phase': 'RELEASED', 'issue': 23, 'task_id': plan['steps'][1]['task_id'], 'nonce': plan['steps'][1]['nonce'], 'dispatch_confirmed_at': '2026-12-28T06:06:30Z', 'archive_sha256': hashlib.sha256(b1).hexdigest(), 'lifecycle_archive_sha256': hashlib.sha256(b2).hexdigest()},
            ]
            rec['history'] = [{'step': 'A', 'to': 'RELEASED'}, {'step': 'B', 'to': 'RELEASED'}]
            c.execute('UPDATE meta SET record=? WHERE id=1;', (canonical(rec),)); c.commit(); c.close()
        finally:
            lease.release()

        # 5. Reconciliation + Callback publication + Rollback verification
        rrec = self.v3_store.reconcile_from_r04_authority('SYNTH-R053-E2E', sdir / 'authority.db')
        self.assertEqual(rrec['state'], 'COMPLETE')
        pub = publish_r04_session_callback(
            authority_db_path=sdir / 'authority.db', anchor_path=self.anchor_path,
            expected_anchor_sha256=self.anchor_sha, callback_db_path=self.tmp / 'cb.db',
            outbox_dir=self.tmp / 'outbox', expected_canonical_db_path=self.prov_db.resolve(),
            expected_task_id='SYNTH-R053-E2E', trusted_clock=_SeqClock(['2026-12-28T06:06:40Z']), offline_only=True,
        )
        self.assertEqual(pub['status'], 'PUBLISHED_VERIFIED')
        self.assertTrue(pub['sidecar_ends_with_lf'])
        clean = verify_cleanup_and_restore(
            session_dir=sdir, sidecar_path=sc, backup_path=bk,
            expected_baseline_sha256=orig_sc_sha, timeout_seconds=5.0,
        )
        self.assertEqual(clean['status'], 'CLEANUP_VERIFIED')
        self.assertEqual(sc.read_bytes(), orig_sc)

    def test_08_r05_3_manifest_launcher_pins_and_historical_immutability(self):
        self.assertEqual(verify_extracted_candidate_manifest(R05_3_DIR, R05_3_MANIFEST), R05_3_MANIFEST)
        self.assertEqual(verify_extracted_candidate_manifest(R05_2_DIR, R05_2_MANIFEST), R05_2_MANIFEST)
        self.assertEqual(verify_extracted_candidate_manifest(R05_1_DIR, R05_1_MANIFEST), R05_1_MANIFEST)

        ps1 = ORCH_R05_3_DIR / 'run_r05_3_pilot_foreground.ps1'
        txt = ps1.read_text(encoding='utf-8')
        self.assertIn(R05_3_MANIFEST, txt)
        self.assertNotIn(R05_2_MANIFEST, txt)
        self.assertNotIn(R05_1_MANIFEST, txt)

        cmd = (
            f"$errors = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1}', [ref]$null, [ref]$errors); "
            f"if ($errors.Count -gt 0) {{ $errors | ForEach-Object {{ Write-Error $_.Message }}; exit 1 }}; "
            f"Write-Output 'PS1_R053_AST_OK'"
        )
        proc = subprocess.run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', cmd], capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn('PS1_R053_AST_OK', proc.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
