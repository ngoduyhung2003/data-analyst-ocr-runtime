"""Targeted, negative & fault-injection test suite for AB84D Unified Live Candidate R01.
Covers F01-F08 + audit findings R01-R06 + READY-only entrypoint.
Runs completely offline in temporary scratch directories (OS-aware).
No real GitHub network, no real PAT, no real agentapi, no live runtime changes.
"""
import copy
import datetime as dt
import hashlib
import http.client
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.request
import uuid
from pathlib import Path
from unittest.mock import patch

from plan_protocol import Invalid, canonical, digest, timestamp, REPO
from owner_review import make_plan
from live_boundary_contract import AttemptJournal, ScriptedWire, CAPS
from live_read_preflight import BASE, LOGIN
from live_publisher_candidate import wire_task
from metered_legacy_slot import slot, rec, release, dumps, ResultPublisher, Redactor
from cutover_lock_gate import LOCKS, existing_lock
from runtime_adapter import expected_wire
import AB74_LIFECYCLE_PROBE_V3_2 as life

import unified_live_candidate as ulc

FAKE_PAT = 'github_pat_' + 'A' * 40
CAND_HASH = '1' * 64
T0 = '2026-12-01T10:00:00Z'
T1 = '2026-12-01T10:01:00Z'
T2 = '2026-12-01T10:02:00Z'
T3 = '2026-12-01T10:03:00Z'
T_PAST = '2026-12-01T09:59:00Z'


def _make_scratch_workspace(base_dir):
    ws = Path(base_dir) / 'slot_ws'
    for d in ('state', 'state/AB74_runtime_service', 'inbox', 'outbox', 'config'):
        (ws / d).mkdir(parents=True, exist_ok=True)
    legacy_cfg = Path(__file__).resolve().parent / 'legacy' / 'config' / 'bridge.config.example.json'
    (ws / 'config' / 'bridge.config.example.json').write_bytes(legacy_cfg.read_bytes())
    slot.prepare(ws)
    for rel in LOCKS:
        (ws / rel).write_bytes(b'0')
    return ws.resolve()


def _make_project_dir(base_dir, ws, project_id, grants=None):
    pdir = Path(base_dir) / 'projects'
    pdir.mkdir(parents=True, exist_ok=True)
    if grants is None:
        grants = [
            f'read_file({ws}/{slot.RULE})',
            f'read_file({ws}/{slot.IN})',
            f'write_file({ws}/{slot.OUT})',
        ]
    meta = {
        'id': project_id,
        'name': slot.SIDECAR,
        'projectResources': {'resources': [{'folderUri': ws.as_uri()}]},
        'permissionGrants': {'permissionGrants': {'allow': grants}, 'v2Migrated': True},
        'sidecar': {'sidecarId': slot.SIDECAR},
    }
    (pdir / f'{project_id}.json').write_text(json.dumps(meta), encoding='utf-8')
    return pdir.resolve()


def _make_plan(now=T0):
    return make_plan(now, CAND_HASH)


def _issue_obj(plan, step, num, issue_id, created_at, comments=0):
    task = wire_task(plan, step)
    return {
        'number': num,
        'id': issue_id,
        'repository_url': BASE,
        'url': BASE + '/issues/' + str(num),
        'state': 'open',
        'user': {'login': LOGIN},
        'title': '[TASK] ' + task['task_id'],
        'body': '```agent-bridge-task\n' + dumps(task) + '\n```',
        'comments': comments,
        'created_at': created_at,
    }


def _comment_obj(num, comment_id, body, created_at):
    return {
        'id': comment_id,
        'issue_url': BASE + '/issues/' + str(num),
        'user': {'login': LOGIN},
        'body': body,
        'created_at': created_at,
        'updated_at': created_at,
    }


def _repo_obj():
    return {'id': ulc.REPO_ID, 'full_name': REPO, 'private': True}


def _prior_16_issues():
    rows = []
    for n in range(1, 17):
        rows.append({
            'number': n,
            'id': 6693800912 if n == 16 else 1000 + n,
            'repository_url': BASE,
            'url': BASE + '/issues/' + str(n),
            'state': 'open',
            'user': {'login': LOGIN},
            'title': f'[TASK] HIST-{n}',
            'body': f'historical issue {n}',
            'comments': 1,
            'created_at': '2026-11-30T10:00:00Z',
        })
    return rows


def _reply(status, url, obj, link=''):
    return (status, url, json.dumps(obj).encode('utf-8'), link)


def _step_wire_replies(plan, step, num, issue_id, comment_id, prior_issues, created_at, completed_at, comment_at):
    s_def = plan['steps']['AB'.index(step)]
    result = expected_wire(s_def, completed_at)
    c_body = ResultPublisher(None, Redactor(), {}, LOGIN).render(result)
    iss0 = _issue_obj(plan, step, num, issue_id, created_at, comments=0)
    iss1 = _issue_obj(plan, step, num, issue_id, created_at, comments=1)
    com = _comment_obj(num, comment_id, c_body, comment_at)
    inv_url = BASE + '/issues?state=all&sort=created&direction=desc&per_page=100&page=1'
    iss_url = BASE + f'/issues/{num}'
    com_url = BASE + f'/issues/{num}/comments?per_page=100&page=1'
    return [
        _reply(200, BASE, _repo_obj()),
        _reply(200, inv_url, list(prior_issues)),
        _reply(201, BASE + '/issues', iss0),
        _reply(200, iss_url, iss0),
        _reply(200, com_url, []),
        _reply(200, inv_url, list(prior_issues) + [iss0]),
        _reply(200, com_url, []),
        _reply(201, BASE + f'/issues/{num}/comments', com),
        _reply(200, inv_url, list(prior_issues) + [iss1]),
        _reply(200, com_url, [com]),
        _reply(200, inv_url, list(prior_issues) + [iss1]),
        _reply(200, com_url, [com]),
        _reply(200, inv_url, list(prior_issues) + [iss1]),
        _reply(200, com_url, [com]),
    ], iss1


def _synthetic_dispatch_adapter(plan, completed_at):
    def adapter(ws, step, claim, task, now):
        s_def = plan['steps']['AB'.index(step)]
        result = expected_wire(s_def, completed_at)
        slot.new_file(slot.path(ws, slot.DISPATCH), 'one dispatch only; no retry\n')
        slot.new_file(slot.path(ws, slot.OUT), dumps(result))
        marker_hex = hashlib.sha256(f'{step}:{claim["nonce"]}'.encode()).hexdigest()
        m = {**claim, 'marker': marker_hex}
        slot.new_file(slot.path(ws, life.MARK), dumps(m))
        ev = {
            'workspacePaths': [str(ws)],
            'lastUserInput': life.prompt(marker_hex),
            'conversationId': str(uuid.uuid5(uuid.NAMESPACE_OID, marker_hex)),
            'toolCall': {
                'name': 'write_file',
                'args': {'Path': str(ws / slot.OUT), 'Overwrite': False, 'Content': dumps(result)},
            },
        }
        with patch.object(slot, 'now', return_value=timestamp(completed_at)):
            assert life.post(ev, ws) == 'POST_ACCEPTED'
            assert life.stop({**ev, 'fullyIdle': True, 'terminationReason': life.DONE, 'continuationActive': False}, ws) == 'STOP_ACCEPTED'
    return adapter


def _setup_session(tmp, *, activate=True, with_anchor=True):
    ws = _make_scratch_workspace(tmp)
    plan = _make_plan(T0)
    db_path = Path(tmp) / 'authority.db'
    db_uuid = str(uuid.uuid4())
    session_id = str(uuid.uuid4())
    ctrl_id = str(uuid.uuid4())
    watch_id = str(uuid.uuid4())
    manifest = ulc.build_session_manifest(
        session_id=session_id,
        workspace_path=ws,
        authority_db_path=db_path,
        authority_db_uuid=db_uuid,
        plan=plan,
        candidate_sha256=CAND_HASH,
        controller_role_id=ctrl_id,
        watcher_role_id=watch_id,
    )
    anchor = ulc.IndependentAnchor.create(Path(tmp) / 'anchor.db') if with_anchor else None
    store = ulc.AuthorityStore.initialize(manifest, plan, T0, anchor=anchor)
    permit = None
    if activate:
        ch = ulc.build_rehearsal_bounded_challenge(
            permit_id='PRM-' + 'A' * 16,
            manifest=manifest,
            plan=plan,
            issued_at=T0,
        )
        permit = ulc.verify_rehearsal_bounded_consent(
            challenge_obj=ch,
            response_text=ch['phrase'],
            manifest=manifest,
            plan=plan,
            now=T0,
        )
        store.activate_permit(permit, T0, allow_rehearsal=True)
    pid = str(uuid.uuid4())
    pdir = _make_project_dir(tmp, ws, pid)
    env = {
        'ANTIGRAVITY_PROJECT_ID': pid,
        'ANTIGRAVITY_LS_ADDRESS': '127.0.0.1:1',
        'ANTIGRAVITY_CSRF_TOKEN': 'synthetic-csrf-not-real',
    }
    return ws, plan, manifest, store, anchor, permit, pdir, env


class UnifiedCandidateTests(unittest.TestCase):

    # ------------------------------------------------------------------
    # F01: Manifest, Existing-DB Open, Role Separation, Context & Grants
    # ------------------------------------------------------------------
    def test_f01_manifest_rejects_secret_and_real_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = _make_scratch_workspace(tmp)
            plan = _make_plan(T0)
            with self.assertRaisesRegex(Invalid, 'REAL_ADAPTER_DISABLED'):
                ulc.build_session_manifest(
                    session_id=str(uuid.uuid4()),
                    workspace_path=ws,
                    authority_db_path=Path(tmp) / 'a.db',
                    authority_db_uuid=str(uuid.uuid4()),
                    plan=plan,
                    candidate_sha256=CAND_HASH,
                    controller_role_id=str(uuid.uuid4()),
                    watcher_role_id=str(uuid.uuid4()),
                    real_adapter_enabled=True,
                )
            m = ulc.build_session_manifest(
                session_id=str(uuid.uuid4()),
                workspace_path=ws,
                authority_db_path=Path(tmp) / 'missing.db',
                authority_db_uuid=str(uuid.uuid4()),
                plan=plan,
                candidate_sha256=CAND_HASH,
                controller_role_id=str(uuid.uuid4()),
                watcher_role_id=str(uuid.uuid4()),
            )
            with self.assertRaisesRegex(Invalid, 'FILE_MISSING'):
                ulc.AuthorityStore(m, plan)
            self.assertFalse((Path(tmp) / 'missing.db').exists())

    def test_f01_two_processes_open_existing_db_and_reject_mismatches(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, pdir, env = _setup_session(tmp, activate=False)
            self.assertEqual(store.snapshot()['status'], 'READY_NO_DISPATCH')
            m_file = Path(tmp) / 'manifest.json'
            p_file = Path(tmp) / 'plan.json'
            m_file.write_text(json.dumps(manifest), encoding='utf-8')
            p_file.write_text(json.dumps(plan), encoding='utf-8')
            code = (
                'import json, sys; from pathlib import Path; '
                'import unified_live_candidate as ulc; '
                'm=json.loads(Path(sys.argv[1]).read_text()); p=json.loads(Path(sys.argv[2]).read_text()); '
                's=ulc.AuthorityStore(m,p); print(s.snapshot()["status"])'
            )
            proc = subprocess.run(
                [sys.executable, '-B', '-c', code, str(m_file), str(p_file)],
                cwd=str(Path(__file__).resolve().parent),
                capture_output=True, text=True, timeout=15, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), 'READY_NO_DISPATCH')

            bad_m = copy.deepcopy(manifest)
            bad_m['authority_db_uuid'] = str(uuid.uuid4())
            with self.assertRaisesRegex(Invalid, 'DB_IDENTITY_MISMATCH'):
                ulc.AuthorityStore(bad_m, plan)

            with self.assertRaisesRegex(Invalid, 'SIDECAR_CONTEXT_MISSING'):
                ulc.check_watcher_context(ws, pdir, env={}, which=lambda _: 'agentapi')

            bad_pid = str(uuid.uuid4())
            bad_pdir = _make_project_dir(tmp + '_bad', ws, bad_pid, grants=['read_file(*)'])
            with self.assertRaisesRegex(Invalid, 'SIDECAR_GRANTS_INVALID'):
                ulc.check_watcher_context(
                    ws, bad_pdir,
                    env={**env, 'ANTIGRAVITY_PROJECT_ID': bad_pid},
                    which=lambda _: 'agentapi',
                )

            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                t = ulc.UnifiedMeteredTransport(store, j, ScriptedWire([]), FAKE_PAT, cl, clock=lambda: T0)
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T0)
                watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, env=env, which=lambda _: 'agentapi', clock=lambda: T0)
                self.assertEqual(ctrl.state, 'READY_NO_DISPATCH')
                self.assertEqual(watch.state, 'READY_NO_DISPATCH')
                with self.assertRaisesRegex(Invalid, 'CONTROLLER_CANNOT_DISPATCH'):
                    ctrl.dispatch('A')
                with self.assertRaisesRegex(Invalid, 'REAL_ADAPTER_DISABLED'):
                    watch.dispatch_step('A', dispatch_adapter=None)
                with self.assertRaisesRegex(Invalid, 'SESSION_NOT_ACTIVE:READY_NO_DISPATCH'):
                    ctrl.begin_step('A')

    # ------------------------------------------------------------------
    # F02 / F06 / F07 / F08: Full A -> B Happy Path (24 GET) & No Egress
    # ------------------------------------------------------------------
    def test_f02_f06_full_two_step_A_to_B_and_unmetered_egress_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, anchor, _, pdir, env = _setup_session(tmp, activate=True)
            prior16 = _prior_16_issues()
            replies_a, iss_a = _step_wire_replies(plan, 'A', 17, 10017, 50017, prior16, T0, T1, T1)
            replies_b, iss_b = _step_wire_replies(plan, 'B', 18, 10018, 50018, prior16 + [iss_a], T1, T2, T2)
            wire = ScriptedWire(replies_a + replies_b)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)

            def deny_egress(*args, **kwargs):
                raise AssertionError('UNMETERED_EGRESS_FORBIDDEN')

            with patch.object(urllib.request, 'urlopen', side_effect=deny_egress), \
                 patch.object(http.client, 'HTTPSConnection', side_effect=deny_egress), \
                 ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                t = ulc.UnifiedMeteredTransport(store, j, wire, FAKE_PAT, cl, clock=lambda: T2)
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T2)
                watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, env=env, which=lambda _: 'agentapi', clock=lambda: T2)

                with self.assertRaisesRegex(Invalid, 'STEP_A_NOT_RELEASED'):
                    ctrl.begin_step('B')

                ctrl.begin_step('A')
                watch.dispatch_step('A', dispatch_adapter=_synthetic_dispatch_adapter(plan, T1))
                res_a = ctrl.finish_step('A')
                self.assertEqual(res_a['issue'], 17)
                self.assertEqual(store.snapshot()['steps'][0]['phase'], 'RELEASED')

                ctrl.begin_step('B')
                watch.dispatch_step('B', dispatch_adapter=_synthetic_dispatch_adapter(plan, T2))
                res_b = ctrl.finish_step('B')
                self.assertEqual(res_b['issue'], 18)
                self.assertEqual(store.snapshot()['status'], 'COMPLETE')
                self.assertEqual(j.status()['counts'], {'GET': 24, 'ISSUE_POST': 2, 'COMMENT_POST': 2})
                self.assertEqual(wire.replies, [])

    # ------------------------------------------------------------------
    # R01 / F02 / F08: Hard Process Exit Fault Injections (os._exit(99))
    # ------------------------------------------------------------------
    def _run_fault_child(self, tmp, fault_point):
        ws, plan, manifest, store, anchor, _, pdir, env = _setup_session(tmp, activate=True)
        cfg_file = Path(tmp) / 'fault_cfg.json'
        cfg_file.write_text(json.dumps({
            'ws': str(ws), 'plan': plan, 'manifest': manifest,
            'pdir': str(pdir), 'env': env, 'tmp': str(tmp), 'fault': fault_point,
        }), encoding='utf-8')
        child_code = r"""
import json, os, sys
from pathlib import Path
import unified_live_candidate as ulc
from test_unified_live_candidate import _step_wire_replies, _synthetic_dispatch_adapter, _prior_16_issues, FAKE_PAT, T0, T1
from live_boundary_contract import AttemptJournal, ScriptedWire
from plan_protocol import digest

cfg = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
ws = Path(cfg['ws']); plan = cfg['plan']; manifest = cfg['manifest']
tmp = Path(cfg['tmp']); fault = cfg['fault']
anchor = ulc.IndependentAnchor(tmp / 'anchor.db')
store = ulc.AuthorityStore(manifest, plan, anchor=anchor)
replies_a, _ = _step_wire_replies(plan, 'A', 17, 10017, 50017, _prior_16_issues(), T0, T1, T1)
j = AttemptJournal(tmp / 'http.db', digest(plan), plan['expires_at'], create=True)
def crash_at(point):
    if point == fault:
        os._exit(99)
with ulc.LiveRoleLease(ws / ulc.LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
     ulc.LiveRoleLease(ws / ulc.LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
    t = ulc.UnifiedMeteredTransport(store, j, ScriptedWire(replies_a), FAKE_PAT, cl, clock=lambda: T1)
    ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T1)
    watch = ulc.UnifiedWatcher(manifest, plan, Path(cfg['pdir']), store=store, lease=wl, env=cfg['env'], which=lambda _: 'agentapi', clock=lambda: T1)
    ctrl.begin_step('A', fault_hook=crash_at)
    watch.dispatch_step('A', dispatch_adapter=_synthetic_dispatch_adapter(plan, T1), fault_hook=crash_at)
    ctrl.finish_step('A', fault_hook=crash_at)
"""
        proc = subprocess.run(
            [sys.executable, '-B', '-c', child_code, str(cfg_file)],
            cwd=str(Path(__file__).resolve().parent),
            capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertEqual(proc.returncode, 99, f'Expected hard exit 99 at {fault_point}, got {proc.returncode}: {proc.stderr}')
        return ws, plan, manifest, store, anchor

    def test_f02_fault_hard_exit_after_issue_post_before_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_ISSUE_POST_BEFORE_RECEIPT')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'ISSUE_RESERVED')
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_restart_admission_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_f02_fault_hard_exit_after_dispatch_before_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_DISPATCH_BEFORE_RECEIPT')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'DISPATCH_RESERVED')
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_restart_admission_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_f02_fault_hard_exit_after_result_post_before_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_RESULT_POST_BEFORE_RECEIPT')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'RESULT_POST_RESERVED')
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_restart_admission_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_r01_fault_hard_exit_after_result_confirmed_before_cleanup_halts_on_reopen(self):
        """R01 fix proof: hard exit at RESULT_CONFIRMED before cleanup MUST
        persist HALT_RECONCILE_REQUIRED on reopen, not remain ACTIVE."""
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_RESULT_CONFIRMED_BEFORE_CLEANUP')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'RESULT_CONFIRMED')
            self.assertTrue(slot.path(ws, slot.OUT).exists())
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_restart_admission_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            # Re-check remains halted; B cannot proceed
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_in_session_gate(T3)

    def test_f08_fault_hard_exit_after_cleanup_before_release_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_CLEANUP_BEFORE_RELEASE_COMMIT')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'SLOT_CLEARING')
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_restart_admission_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_f08_stale_A_artifacts_and_late_write_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, pdir, env = _setup_session(tmp, activate=True)
            replies_a, _ = _step_wire_replies(plan, 'A', 17, 10017, 50017, _prior_16_issues(), T0, T1, T1)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)

            def inject_late_write(point):
                if point == 'AFTER_RESULT_CONFIRMED_BEFORE_CLEANUP':
                    slot.path(ws, slot.OUT).write_text('{"tampered":true}', encoding='utf-8')

            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                t = ulc.UnifiedMeteredTransport(store, j, ScriptedWire(replies_a), FAKE_PAT, cl, clock=lambda: T1)
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T1)
                watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, env=env, which=lambda _: 'agentapi', clock=lambda: T1)
                ctrl.begin_step('A')
                watch.dispatch_step('A', dispatch_adapter=_synthetic_dispatch_adapter(plan, T1))
                with self.assertRaisesRegex(Invalid, 'LATE_WRITE_DETECTED'):
                    ctrl.finish_step('A', fault_hook=inject_late_write)
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
                self.assertNotEqual(store.snapshot()['steps'][0]['phase'], 'RELEASED')

    # ------------------------------------------------------------------
    # R02 / R06 / F03: Strict LIVE_BOUNDED Activation, OS-Aware Console
    #                  Rejection, Rehearsal Separation & Cross-DB Replay
    # ------------------------------------------------------------------
    def test_r02_r06_live_consent_guards_and_cross_db_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, anchor, _, _, _ = _setup_session(tmp, activate=False, with_anchor=True)
            live_ch = ulc.build_live_bounded_challenge(permit_id='PRM-' + 'B' * 16, manifest=manifest, plan=plan, issued_at=T0)
            reh_ch = ulc.build_rehearsal_bounded_challenge(permit_id='PRM-' + 'C' * 16, manifest=manifest, plan=plan, issued_at=T0)

            # R06: OS-aware console rejection without skipping remaining F03 checks
            expected_console_err = 'NON_TTY_CONSENT_FORBIDDEN' if os.name == 'nt' else 'WINDOWS_INTERACTIVE_REQUIRED'
            with self.assertRaisesRegex(Invalid, expected_console_err):
                ulc.verify_windows_interactive_console(stdin=io.StringIO('x'), stdout=io.StringIO())

            # R02: Default LIVE issuance disabled
            with self.assertRaisesRegex(Invalid, 'LIVE_PERMIT_ISSUANCE_DISABLED'):
                ulc.verify_live_bounded_consent(
                    challenge_obj=live_ch, response_text=live_ch['phrase'], manifest=manifest, plan=plan,
                    now=T0, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                )
            # R02: Non-console sources rejected
            for bad_src in ('FIXTURE', 'PIPE', 'ENV', 'IMPORTED_RECEIPT', 'GENERIC_CALLBACK'):
                with self.assertRaisesRegex(Invalid, 'LIVE_CONSENT_SOURCE_FORBIDDEN'):
                    ulc.verify_live_bounded_consent(
                        challenge_obj=live_ch, response_text=live_ch['phrase'], manifest=manifest, plan=plan,
                        now=T0, source_kind=bad_src, allow_live_issuance=True,
                    )
            # R02: Rehearsal / malformed permit rejected at LIVE activation path
            fake_rehearsal = {
                'mode': 'REHEARSAL_ONLY', 'permit_id': 'FAKE-1',
                'authority_db_uuid': manifest['authority_db_uuid'], 'session_id': manifest['session_id'],
                'plan_sha256': manifest['plan_sha256'], 'candidate_sha256': manifest['candidate_sha256'],
                'expires_at': plan['expires_at'],
            }
            with self.assertRaisesRegex(Invalid, 'FIELD_SET'):
                store.activate_permit(fake_rehearsal, T0, allow_rehearsal=False)
            reh_permit = ulc.verify_rehearsal_bounded_consent(
                challenge_obj=reh_ch, response_text=reh_ch['phrase'], manifest=manifest, plan=plan, now=T0,
            )
            with self.assertRaisesRegex(Invalid, 'LIVE_PERMIT_MODE_REQUIRED'):
                store.activate_permit(reh_permit, T0, allow_rehearsal=False)

            # Expiry, clock rollback & manifest change checks run on ALL OSes
            with self.assertRaisesRegex(Invalid, 'CHALLENGE_EXPIRED'):
                ulc.verify_rehearsal_bounded_consent(
                    challenge_obj=reh_ch, response_text=reh_ch['phrase'], manifest=manifest, plan=plan,
                    now='2026-12-01T10:05:00Z',
                )
            with self.assertRaisesRegex(Invalid, 'CLOCK_ROLLBACK'):
                ulc.verify_rehearsal_bounded_consent(
                    challenge_obj=reh_ch, response_text=reh_ch['phrase'], manifest=manifest, plan=plan,
                    now=T_PAST,
                )
            bad_m = copy.deepcopy(manifest)
            bad_m['candidate_sha256'] = '2' * 64
            with self.assertRaisesRegex(Invalid, 'CONSENT_MANIFEST_MISMATCH'):
                ulc.verify_rehearsal_bounded_consent(
                    challenge_obj=reh_ch, response_text=reh_ch['phrase'], manifest=bad_m, plan=plan, now=T0,
                )

            # Activate rehearsal, revoke -> cannot reactivate; cross-DB replay blocked
            store.activate_permit(reh_permit, T0, allow_rehearsal=True)
            store.revoke(T1)
            with self.assertRaisesRegex(Invalid, 'SESSION_TERMINAL_NO_REACTIVATE'):
                store.activate_permit(reh_permit, T2, allow_rehearsal=True)
            with self.assertRaisesRegex(Invalid, 'CROSS_DB_REPLAY'):
                anchor.verify_and_advance(
                    permit_id=reh_permit['permit_id'],
                    db_uuid=str(uuid.uuid4()),
                    session_id=manifest['session_id'],
                    plan_sha256=manifest['plan_sha256'],
                    candidate_sha256=manifest['candidate_sha256'],
                    clock=T2,
                )

    # ------------------------------------------------------------------
    # R03: Explicit Transition Edges, Role/Lease & Arbitrary Update Gates
    # ------------------------------------------------------------------
    def test_r03_reject_phase_skip_wrong_role_and_arbitrary_update(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                # NEW -> RELEASED skip rejected
                with self.assertRaisesRegex(Invalid, 'ILLEGAL_STEP_TRANSITION'):
                    store.transition_step('A', 'NEW', 'RELEASED', T0, lease=cl)
                # Missing lease rejected
                with self.assertRaisesRegex(Invalid, 'TRANSITION_LEASE_REQUIRED'):
                    store.transition_step(
                        'A', 'NEW', 'ISSUE_RESERVED', T0, lease=None,
                        reservation={'kind': 'ISSUE_POST', 'step': 'A'},
                    )
                # Wrong role (watcher trying controller transition) rejected
                with self.assertRaisesRegex(Invalid, 'LEASE_ROLE_MISMATCH'):
                    store.transition_step(
                        'A', 'NEW', 'ISSUE_RESERVED', T0, lease=wl,
                        reservation={'kind': 'ISSUE_POST', 'step': 'A'},
                    )
                # Arbitrary field update rejected
                with self.assertRaisesRegex(Invalid, 'ARBITRARY_STEP_UPDATE_FORBIDDEN'):
                    store.transition_step(
                        'A', 'NEW', 'ISSUE_RESERVED', T0, lease=cl,
                        reservation={'kind': 'ISSUE_POST', 'step': 'A'},
                        updates={'task_id': 'HIJACKED'},
                    )

    # ------------------------------------------------------------------
    # R04 / F04 / F05: Canonical Lock Path, Store Binding & One-Sided Handoff
    # ------------------------------------------------------------------
    def test_r04_f04_canonical_lock_store_binding_and_one_sided_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            unrelated = Path(tmp) / 'unrelated.lock'
            unrelated.write_bytes(b'0')

            # R04: store=None rejected
            with self.assertRaisesRegex(Invalid, 'LEASE_STORE_REQUIRED'):
                ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=None)
            # R04: unrelated lock path rejected
            with self.assertRaisesRegex(Invalid, 'LEASE_LOCK_PATH_MISMATCH'):
                ulc.LiveRoleLease(unrelated, 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store)
            # R04: cross-role lock path (watcher lock passed for controller) rejected
            with self.assertRaisesRegex(Invalid, 'LEASE_LOCK_PATH_MISMATCH'):
                ulc.LiveRoleLease(ws / LOCKS[1], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store)

            # Cross-compatibility with original existing_lock + stale lease check
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                with self.assertRaisesRegex(Invalid, 'LEGACY_LOCK_BUSY'):
                    with existing_lock(ws / LOCKS[0]):
                        pass
                with self.assertRaisesRegex(Invalid, 'LEASE_ROLE_MISMATCH'):
                    cl.verify(expected_role='watcher', expected_store=store)
            with self.assertRaisesRegex(Invalid, 'LEASE_INACTIVE'):
                cl.verify(expected_role='controller', expected_store=store)

            # One-sided Dual -> Role handoff
            with ulc.DualToRoleHandoff(ws, manifest['session_id'], manifest['authority_db_uuid'], store=store) as handoff:
                with self.assertRaisesRegex(Invalid, 'OLD_LAUNCHERS_NOT_DISABLED'):
                    handoff.handover_watcher_lock(old_launchers_disabled=False)
                ctrl_lease = handoff.handover_watcher_lock(old_launchers_disabled=True)
                ctrl_lease.verify(expected_role='controller', expected_store=store)
                m_file = Path(tmp) / 'm.json'; p_file = Path(tmp) / 'p.json'
                m_file.write_text(json.dumps(manifest), encoding='utf-8')
                p_file.write_text(json.dumps(plan), encoding='utf-8')
                probe_code = (
                    'import json, sys; from pathlib import Path; import unified_live_candidate as ulc; '
                    'm=json.loads(Path(sys.argv[1]).read_text()); p=json.loads(Path(sys.argv[2]).read_text()); '
                    's=ulc.AuthorityStore(m,p); ws=Path(m["workspace_path"]); '
                    'ok_w=False; blocked_c=False\n'
                    'with ulc.LiveRoleLease(ws/ulc.LOCKS[1],"watcher",m["session_id"],m["authority_db_uuid"],store=s): ok_w=True\n'
                    'try:\n'
                    ' with ulc.LiveRoleLease(ws/ulc.LOCKS[0],"controller",m["session_id"],m["authority_db_uuid"],store=s): pass\n'
                    'except ulc.Invalid: blocked_c=True\n'
                    'print(ok_w, blocked_c)'
                )
                proc = subprocess.run(
                    [sys.executable, '-B', '-c', probe_code, str(m_file), str(p_file)],
                    cwd=str(Path(__file__).resolve().parent),
                    capture_output=True, text=True, timeout=15, check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(), 'True True')

    # ------------------------------------------------------------------
    # R05 / F06 / F07 / F08: Transport Authority Binding, Mid-Flow Revoke,
    #                        Wrong Journal, STOP/Result Digest Recheck
    # ------------------------------------------------------------------
    def test_r05_f06_transport_gates_revoke_journal_and_digest_recheck(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Direct transport.request blocked when READY_NO_DISPATCH (no active permit)
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=False)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                t = ulc.UnifiedMeteredTransport(store, j, ScriptedWire([_reply(200, BASE, _repo_obj())]), FAKE_PAT, cl, clock=lambda: T0)
                with self.assertRaisesRegex(Invalid, 'SESSION_NOT_ACTIVE:READY_NO_DISPATCH'):
                    t.request('repo')
                self.assertEqual(j.status()['counts']['GET'], 0)

        with tempfile.TemporaryDirectory() as tmp:
            # 2) Mid-flow revoke blocks next request; wrong journal rejected; forbidden route & redaction
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            j1 = AttemptJournal(Path(tmp) / 'http1.db', digest(plan), plan['expires_at'], create=True)
            j2 = AttemptJournal(Path(tmp) / 'http2.db', digest(plan), plan['expires_at'], create=True)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                t = ulc.UnifiedMeteredTransport(store, j1, ScriptedWire([_reply(200, BASE, _repo_obj()), _reply(200, BASE, _repo_obj())]), FAKE_PAT, cl, clock=lambda: T1)
                with self.assertRaisesRegex(Invalid, 'ROUTE'):
                    t.request('delete_repo')
                t.request('repo')
                # Switching to a second journal DB for the same session is forbidden
                with self.assertRaisesRegex(Invalid, 'JOURNAL_REPLACED_FORBIDDEN'):
                    ulc.UnifiedMeteredTransport(store, j2, ScriptedWire([]), FAKE_PAT, cl, clock=lambda: T1)
                # Mid-flow revoke blocks subsequent request
                store.revoke(T2)
                with self.assertRaisesRegex(Invalid, 'SESSION_NOT_ACTIVE:REVOKED'):
                    t.request('repo')
                redacted = ulc.redact_text(f'Authorization: Bearer {FAKE_PAT} token={FAKE_PAT}', [FAKE_PAT])
                self.assertNotIn(FAKE_PAT, redacted)

        with tempfile.TemporaryDirectory() as tmp:
            # 3) F08 Controller finish_step rechecks Watcher's committed stop_evidence_sha256
            ws, plan, manifest, store, _, _, pdir, env = _setup_session(tmp, activate=True)
            replies_a, _ = _step_wire_replies(plan, 'A', 17, 10017, 50017, _prior_16_issues(), T0, T1, T1)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                t = ulc.UnifiedMeteredTransport(store, j, ScriptedWire(replies_a), FAKE_PAT, cl, clock=lambda: T1)
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T1)
                watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, env=env, which=lambda _: 'agentapi', clock=lambda: T1)
                ctrl.begin_step('A')
                watch.dispatch_step('A', dispatch_adapter=_synthetic_dispatch_adapter(plan, T1))
                # Tamper with committed stop_evidence_sha256 in DB to prove Controller rechecks it
                with store.tx() as c:
                    s = store._read(c)
                    s['steps'][0]['stop_evidence_sha256'] = '0' * 64
                    store._save(c, s)
                with self.assertRaisesRegex(Invalid, 'WATCHER_STOP_DIGEST_MISMATCH'):
                    ctrl.finish_step('A')

    # ------------------------------------------------------------------
    # P01: Deep Evidence Validation Inside Mutation Gates
    # ------------------------------------------------------------------
    def test_p01_legal_edge_chain_without_evidence_and_fake_evidence_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            task_a = wire_task(plan, 'A')
            good_body = {'title': '[TASK] ' + task_a['task_id'], 'body': '```agent-bridge-task\n' + dumps(task_a) + '\n```'}
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                # Without bound journal, cannot even enter ISSUE_RESERVED
                with self.assertRaisesRegex(Invalid, 'JOURNAL_NOT_BOUND'):
                    store.transition_step(
                        'A', 'NEW', 'ISSUE_RESERVED', T0, lease=cl,
                        reservation={
                            'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task_a['task_id'],
                            'nonce': task_a['nonce'], 'target_issue': None,
                            'body_sha256': digest(good_body), 'consumed': False, 'receipt_sha256': None,
                        },
                    )
                # Bind journal, then fake/minimal reservation rejected
                j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
                store.bind_journal_path(j.path)
                with self.assertRaisesRegex(Invalid, 'ISSUE_RESERVATION_BINDING_INVALID'):
                    store.transition_step(
                        'A', 'NEW', 'ISSUE_RESERVED', T0, lease=cl,
                        reservation={'kind': 'ISSUE_POST', 'step': 'A'},
                    )
                # Valid reservation enters ISSUE_RESERVED, but fake evidence cannot confirm ISSUE_CONFIRMED
                store.transition_step(
                    'A', 'NEW', 'ISSUE_RESERVED', T0, lease=cl,
                    reservation={
                        'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task_a['task_id'],
                        'nonce': task_a['nonce'], 'target_issue': None,
                        'body_sha256': digest(good_body), 'consumed': False, 'receipt_sha256': None,
                    },
                )
                with self.assertRaisesRegex(Invalid, 'ISSUE_POST_NOT_CONSUMED'):
                    store.transition_step(
                        'A', 'ISSUE_RESERVED', 'ISSUE_CONFIRMED', T0, lease=cl,
                        clear_reservation=True,
                        updates={'issue': 'fake', 'issue_id': 'fake', 'issue_created_at': 'fake'},
                    )
                self.assertEqual(store.snapshot()['steps'][0]['phase'], 'ISSUE_RESERVED')

    # ------------------------------------------------------------------
    # P02: Once-Only POST Consumption, Body/Target & Wrong-Step Receipt
    # ------------------------------------------------------------------
    def test_p02_once_only_post_consumption_wrong_body_target_and_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Wrong body rejected BEFORE exchange; 2nd POST on same reservation rejected BEFORE exchange
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            task_a = wire_task(plan, 'A')
            good_body = {'title': '[TASK] ' + task_a['task_id'], 'body': '```agent-bridge-task\n' + dumps(task_a) + '\n```'}
            iss_a = _issue_obj(plan, 'A', 17, 10017, T0, comments=0)
            wire = ScriptedWire([_reply(201, BASE + '/issues', iss_a), _reply(201, BASE + '/issues', iss_a)])
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                t = ulc.UnifiedMeteredTransport(store, j, wire, FAKE_PAT, cl, clock=lambda: T0)
                store.transition_step(
                    'A', 'NEW', 'ISSUE_RESERVED', T0, lease=cl,
                    reservation={
                        'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task_a['task_id'],
                        'nonce': task_a['nonce'], 'target_issue': None,
                        'body_sha256': digest(good_body), 'consumed': False, 'receipt_sha256': None,
                    },
                )
                # Non-task body rejected BEFORE ScriptedWire.exchange
                with self.assertRaisesRegex(Invalid, 'RESERVATION_BODY_MISMATCH'):
                    t.request('create', body={'title': 'NOT_A_TASK', 'body': 'junk'})
                self.assertEqual(len(wire.calls), 0)
                self.assertEqual(j.status()['counts']['ISSUE_POST'], 0)

                # First valid POST consumes reservation once
                t.request('create', body=good_body)
                self.assertEqual(len(wire.calls), 1)
                self.assertEqual(j.status()['counts']['ISSUE_POST'], 1)

                # Second POST on SAME ISSUE_RESERVED reservation fails BEFORE ScriptedWire.exchange
                with self.assertRaisesRegex(Invalid, 'RESERVATION_ALREADY_CONSUMED'):
                    t.request('create', body=good_body)
                self.assertEqual(len(wire.calls), 1)
                self.assertEqual(j.status()['counts']['ISSUE_POST'], 1)

        with tempfile.TemporaryDirectory() as tmp:
            # 2) Wrong-step receipt (B issue returned for A create) rejected by mandatory receipt check & no retry
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            task_a = wire_task(plan, 'A')
            good_body = {'title': '[TASK] ' + task_a['task_id'], 'body': '```agent-bridge-task\n' + dumps(task_a) + '\n```'}
            wrong_step_iss = _issue_obj(plan, 'B', 17, 10017, T0, comments=0)
            wire = ScriptedWire([_reply(201, BASE + '/issues', wrong_step_iss), _reply(201, BASE + '/issues', wrong_step_iss)])
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                t = ulc.UnifiedMeteredTransport(store, j, wire, FAKE_PAT, cl, clock=lambda: T0)
                store.transition_step(
                    'A', 'NEW', 'ISSUE_RESERVED', T0, lease=cl,
                    reservation={
                        'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task_a['task_id'],
                        'nonce': task_a['nonce'], 'target_issue': None,
                        'body_sha256': digest(good_body), 'consumed': False, 'receipt_sha256': None,
                    },
                )
                with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                    t.request('create', body=good_body)
                # Retry after uncertain failure is blocked BEFORE exchange
                with self.assertRaisesRegex(Invalid, 'RESERVATION_ALREADY_CONSUMED'):
                    t.request('create', body=good_body)
                self.assertEqual(len(wire.calls), 1)

    # ------------------------------------------------------------------
    # P03: Distinct Transient Diagnostic vs Sustained READY-Only Handshake
    # ------------------------------------------------------------------
    def test_p03_ready_diagnostic_vs_two_process_sustained_ready_handshake(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, pdir, env = _setup_session(tmp, activate=False)
            m_file = Path(tmp) / 'manifest.json'
            p_file = Path(tmp) / 'plan.json'
            m_file.write_text(json.dumps(manifest), encoding='utf-8')
            p_file.write_text(json.dumps(plan), encoding='utf-8')

            # 1) Transient diagnostic explicitly reports READY_DIAGNOSTIC_ONLY, lease_held=False
            buf = io.StringIO()
            with patch('sys.stdout', buf):
                rc = ulc.ready_entrypoint(
                    ['--mode=ready-diagnostic', f'--manifest={m_file}', f'--plan={p_file}', '--role=controller'],
                    clock=lambda: T0,
                )
            self.assertEqual(rc, 0)
            out = json.loads(buf.getvalue())
            self.assertEqual(out['status'], 'READY_DIAGNOSTIC_ONLY')
            self.assertFalse(out['persistent_ready'])
            self.assertFalse(out['lease_held'])
            self.assertEqual(out['live_authorization'], 'DISABLED')
            self.assertEqual(out['github_requests'], 0)
            self.assertEqual(out['ai_dispatch'], 0)

            # 2) Two-process sustained READY-only handshake:
            #    Parent holds Controller lease while child holds Watcher lease throughout READY interval
            ready_file = Path(tmp) / 'watcher.ready.json'
            stop_file = Path(tmp) / 'watcher.stop'
            child_code = (
                'import sys; import unified_live_candidate as ulc; '
                'sys.exit(ulc.ready_entrypoint(sys.argv[1:], which=lambda _: "agentapi", clock=lambda: "2026-12-01T10:00:00Z"))'
            )
            child_env = {**os.environ, **env}
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                proc = subprocess.Popen(
                    [
                        sys.executable, '-B', '-c', child_code,
                        '--mode=ready-handshake', f'--manifest={m_file}', f'--plan={p_file}',
                        '--role=watcher', f'--project-dir={pdir}',
                        '--hold-seconds=15', f'--ready-file={ready_file}', f'--stop-file={stop_file}',
                    ],
                    cwd=str(Path(__file__).resolve().parent),
                    env=child_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                try:
                    import time as _t
                    deadline = _t.monotonic() + 10.0
                    while not ready_file.is_file() and _t.monotonic() < deadline:
                        _t.sleep(0.05)
                    self.assertTrue(ready_file.is_file(), 'Watcher ready handshake file did not appear')
                    r_info = json.loads(ready_file.read_text(encoding='utf-8'))
                    self.assertEqual(r_info['status'], 'READY_NO_DISPATCH')
                    self.assertTrue(r_info['persistent_ready'])
                    self.assertTrue(r_info['lease_held'])
                    self.assertEqual(r_info['github_requests'], 0)
                    self.assertEqual(r_info['ai_dispatch'], 0)
                    self.assertEqual(r_info['live_authorization'], 'DISABLED')
                    # While child is in READY handshake: watcher lease active in DB & OS lock busy; controller lock still held
                    self.assertTrue(store.get_lease('watcher')['active'])
                    cl.verify(expected_role='controller', expected_store=store)
                    with self.assertRaisesRegex(Invalid, 'LEGACY_LOCK_BUSY'):
                        with existing_lock(ws / LOCKS[1]):
                            pass
                    # Trigger controlled exit
                    stop_file.write_text('stop', encoding='utf-8')
                    stdout, stderr = proc.communicate(timeout=10)
                    self.assertEqual(proc.returncode, 0, stderr)
                    self.assertIn('READY_HANDSHAKE_EXITED', stdout)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)
                # After controlled exit, watcher lease is released and lock can be reacquired
                self.assertFalse(store.get_lease('watcher')['active'])
                with existing_lock(ws / LOCKS[1]):
                    pass

    # ------------------------------------------------------------------
    # Q01: Journal-Bound Issue & Result Receipt + Readback & Crash Tests
    # ------------------------------------------------------------------
    def test_q01_direct_issue_receipt_without_journal_and_without_readback_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            store.bind_journal_path(j.path)
            task_a = wire_task(plan, 'A')
            body = {'title': '[TASK] ' + task_a['task_id'], 'body': '```agent-bridge-task\n' + dumps(task_a) + '\n```'}
            iss_a = _issue_obj(plan, 'A', 17, 10017, T0, comments=0)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                store.transition_step(
                    'A', 'NEW', 'ISSUE_RESERVED', T0, lease=cl,
                    reservation={
                        'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task_a['task_id'],
                        'nonce': task_a['nonce'], 'target_issue': None,
                        'body_sha256': digest(body), 'consumed': False, 'receipt_sha256': None,
                    },
                )
                # Direct receipt recording with 0 journal attempts MUST fail closed
                store.consume_post_reservation('create', None, body, T0, lease=cl)
                with self.assertRaisesRegex(Invalid, 'JOURNAL_ATTEMPT_MISSING'):
                    store.record_post_receipt('create', iss_a, T0, lease=cl, journal_seq=1)
                self.assertEqual(store.snapshot()['steps'][0]['phase'], 'ISSUE_RESERVED')
                self.assertEqual(j.status()['counts'], {'GET': 0, 'ISSUE_POST': 0, 'COMMENT_POST': 0})

        with tempfile.TemporaryDirectory() as tmp:
            # Even with a real confirmed POST in AttemptJournal, missing GET readback blocks ISSUE_CONFIRMED
            ws, plan, manifest, store, anchor, _, _, _ = _setup_session(tmp, activate=True)
            task_a = wire_task(plan, 'A')
            body = {'title': '[TASK] ' + task_a['task_id'], 'body': '```agent-bridge-task\n' + dumps(task_a) + '\n```'}
            iss_a = _issue_obj(plan, 'A', 17, 10017, T0, comments=0)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            wire = ScriptedWire([_reply(201, BASE + '/issues', iss_a)])
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                t = ulc.UnifiedMeteredTransport(store, j, wire, FAKE_PAT, cl, clock=lambda: T0)
                store.transition_step(
                    'A', 'NEW', 'ISSUE_RESERVED', T0, lease=cl,
                    reservation={
                        'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task_a['task_id'],
                        'nonce': task_a['nonce'], 'target_issue': None,
                        'body_sha256': digest(body), 'consumed': False, 'receipt_sha256': None,
                    },
                )
                t.request('create', body=body)
                # Reusing POST seq as readback rejected
                with self.assertRaisesRegex(Invalid, 'READBACK_BEFORE_POST'):
                    store.record_readback_receipt('issue', iss_a, T0, lease=cl, journal_seq=t.last_seq, issue=17)
                # Promoting ISSUE_CONFIRMED without confirmed GET readback rejected
                with self.assertRaisesRegex(Invalid, 'JOURNAL_READBACK_RECEIPT_MISSING'):
                    store.transition_step(
                        'A', 'ISSUE_RESERVED', 'ISSUE_CONFIRMED', T0, lease=cl,
                        clear_reservation=True,
                        updates={'issue': 17, 'issue_id': 10017, 'issue_created_at': T0},
                    )
            # Reopening after crash between POST and readback halts cleanly (no retry)
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_restart_admission_gate(T1)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_q01_result_receipt_without_journal_or_readback_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, anchor, _, pdir, env = _setup_session(tmp, activate=True)
            replies_a, _ = _step_wire_replies(plan, 'A', 17, 10017, 50017, _prior_16_issues(), T0, T1, T1)
            # Keep only begin_step replies (5) + result POST (1), omit readback GETs
            s_def = plan['steps'][0]
            result_obj = expected_wire(s_def, T1)
            body_text = ResultPublisher(None, Redactor(), {}, LOGIN).render(result_obj)
            post_body = {'body': body_text}
            com = _comment_obj(17, 50017, body_text, T1)
            wire = ScriptedWire(replies_a[:5] + [_reply(201, BASE + '/issues/17/comments', com)])
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                t = ulc.UnifiedMeteredTransport(store, j, wire, FAKE_PAT, cl, clock=lambda: T1)
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T1)
                watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, env=env, which=lambda _: 'agentapi', clock=lambda: T1)
                ctrl.begin_step('A')
                watch.dispatch_step('A', dispatch_adapter=_synthetic_dispatch_adapter(plan, T1))
                task_a = wire_task(plan, 'A')
                store.transition_step(
                    'A', 'STOP_VERIFIED', 'RESULT_POST_RESERVED', T1, lease=cl,
                    reservation={
                        'kind': 'RESULT_POST', 'step': 'A', 'issue': 17,
                        'task_id': task_a['task_id'], 'nonce': task_a['nonce'],
                        'target_issue': 17, 'body_sha256': digest(post_body),
                        'consumed': False, 'receipt_sha256': None,
                    },
                )
                # Real POST settles in journal, but NO GET comments readback follows
                t.request('result', issue=17, body=post_body)
                with self.assertRaisesRegex(Invalid, 'JOURNAL_READBACK_RECEIPT_MISSING'):
                    store.transition_step(
                        'A', 'RESULT_POST_RESERVED', 'RESULT_CONFIRMED', T1, lease=cl,
                        clear_reservation=True,
                        updates={'comment_id': 50017, 'comment_created_at': T1, 'archive_sha256': 'a' * 64},
                    )
            # Restart after crash between result POST and readback -> HALT_RECONCILE_REQUIRED
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_restart_admission_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')


if __name__ == '__main__':
    unittest.main()
