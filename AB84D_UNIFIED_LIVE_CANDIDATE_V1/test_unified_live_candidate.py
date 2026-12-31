"""Targeted & fault-injection test suite for AB84D Unified Live Candidate (F01-F08).
Runs completely offline in temporary Windows scratch directories.
No real GitHub network, no real PAT, no real agentapi, no live runtime changes.
"""
import copy
import datetime as dt
import hashlib
import http.client
import io
import json
import os
import sqlite3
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
T_EXPIRED = '2026-12-01T12:30:00Z'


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
    task = wire_task(plan, step)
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
        # begin_step: repo(1), inventory(1), create(POST), issue(1), comments(1)
        _reply(200, BASE, _repo_obj()),
        _reply(200, inv_url, list(prior_issues)),
        _reply(201, BASE + '/issues', iss0),
        _reply(200, iss_url, iss0),
        _reply(200, com_url, []),
        # finish_step pre-check: inventory(1), comments(1)
        _reply(200, inv_url, list(prior_issues) + [iss0]),
        _reply(200, com_url, []),
        # finish_step POST result
        _reply(201, BASE + f'/issues/{num}/comments', com),
        # rec.reconcile(release=False): inventory(1), comments(1)
        _reply(200, inv_url, list(prior_issues) + [iss1]),
        _reply(200, com_url, [com]),
        # release.release(): receipt(inv+com=2) + reconcile(release=True)(inv+com=2)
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
        ch = ulc.build_live_bounded_challenge(
            permit_id='PRM-' + 'A' * 16,
            manifest=manifest,
            plan=plan,
            issued_at=T0,
        )
        permit = ulc.verify_live_bounded_consent(
            challenge_obj=ch,
            response_text=ch['phrase'],
            manifest=manifest,
            plan=plan,
            now=T0,
            source_kind='WINDOWS_FOREGROUND_CONSOLE',
            console_verifier=lambda: {'session_id': 1, 'same_account': True},
            allow_live_issuance=True,
        )
        store.activate_permit(permit, T0)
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
            # Opening non-existent DB must fail closed (no silent new DB)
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
            # Both roles start at READY_NO_DISPATCH; no authorization blocks actions
            self.assertEqual(store.snapshot()['status'], 'READY_NO_DISPATCH')
            # Child process opens same existing DB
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

            # Mismatched DB identity rejected
            bad_m = copy.deepcopy(manifest)
            bad_m['authority_db_uuid'] = str(uuid.uuid4())
            with self.assertRaisesRegex(Invalid, 'DB_IDENTITY_MISMATCH'):
                ulc.AuthorityStore(bad_m, plan)

            # Missing context rejected
            with self.assertRaisesRegex(Invalid, 'SIDECAR_CONTEXT_MISSING'):
                ulc.check_watcher_context(ws, pdir, env={}, which=lambda _: 'agentapi')

            # Wrong grants rejected
            bad_pid = str(uuid.uuid4())
            bad_pdir = _make_project_dir(tmp + '_bad', ws, bad_pid, grants=['read_file(*)'])
            with self.assertRaisesRegex(Invalid, 'SIDECAR_GRANTS_INVALID'):
                ulc.check_watcher_context(
                    ws, bad_pdir,
                    env={**env, 'ANTIGRAVITY_PROJECT_ID': bad_pid},
                    which=lambda _: 'agentapi',
                )

            # Controller cannot dispatch; Watcher rejects disabled real adapter
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            t = ulc.UnifiedMeteredTransport(j, ScriptedWire([]), FAKE_PAT, clock=lambda: T0)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T0)
                watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, env=env, which=lambda _: 'agentapi', clock=lambda: T0)
                self.assertEqual(ctrl.state, 'READY_NO_DISPATCH')
                self.assertEqual(watch.state, 'READY_NO_DISPATCH')
                with self.assertRaisesRegex(Invalid, 'CONTROLLER_CANNOT_DISPATCH'):
                    ctrl.dispatch('A')
                with self.assertRaisesRegex(Invalid, 'REAL_ADAPTER_DISABLED'):
                    watch.dispatch_step('A', dispatch_adapter=None)
                # Without authorization, begin_step fails closed
                with self.assertRaisesRegex(Invalid, 'SESSION_NOT_ACTIVE:READY_NO_DISPATCH'):
                    ctrl.begin_step('A')

    # ------------------------------------------------------------------
    # F02 / F06 / F07 / F08: Full A -> B End-to-End & Metered GET Count
    # ------------------------------------------------------------------
    def test_f02_f06_full_two_step_A_to_B_and_unmetered_egress_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, anchor, _, pdir, env = _setup_session(tmp, activate=True)
            prior16 = _prior_16_issues()
            replies_a, iss_a = _step_wire_replies(plan, 'A', 17, 10017, 50017, prior16, T0, T1, T1)
            replies_b, iss_b = _step_wire_replies(plan, 'B', 18, 10018, 50018, prior16 + [iss_a], T1, T2, T2)
            wire = ScriptedWire(replies_a + replies_b)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            t = ulc.UnifiedMeteredTransport(j, wire, FAKE_PAT, clock=lambda: T2)

            def deny_egress(*args, **kwargs):
                raise AssertionError('UNMETERED_EGRESS_FORBIDDEN')

            with patch.object(urllib.request, 'urlopen', side_effect=deny_egress), \
                 patch.object(http.client, 'HTTPSConnection', side_effect=deny_egress), \
                 ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T2)
                watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, env=env, which=lambda _: 'agentapi', clock=lambda: T2)

                # B before A release must be refused
                with self.assertRaisesRegex(Invalid, 'STEP_A_NOT_RELEASED'):
                    ctrl.begin_step('B')

                # Step A
                ctrl.begin_step('A')
                watch.dispatch_step('A', dispatch_adapter=_synthetic_dispatch_adapter(plan, T1))
                res_a = ctrl.finish_step('A')
                self.assertEqual(res_a['issue'], 17)
                self.assertEqual(store.snapshot()['steps'][0]['phase'], 'RELEASED')

                # Step B
                ctrl.begin_step('B')
                watch.dispatch_step('B', dispatch_adapter=_synthetic_dispatch_adapter(plan, T2))
                res_b = ctrl.finish_step('B')
                self.assertEqual(res_b['issue'], 18)
                self.assertEqual(store.snapshot()['status'], 'COMPLETE')
                self.assertEqual(j.status()['counts'], {'GET': 24, 'ISSUE_POST': 2, 'COMMENT_POST': 2})
                self.assertEqual(wire.replies, [])

    # ------------------------------------------------------------------
    # F02 / F08: Hard Process Exit Fault Injections (os._exit in child)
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
from test_unified_live_candidate import _step_wire_replies, _synthetic_dispatch_adapter, _prior_16_issues, FAKE_PAT, T0, T1, T2
from live_boundary_contract import AttemptJournal, ScriptedWire
from plan_protocol import digest

cfg = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
ws = Path(cfg['ws']); plan = cfg['plan']; manifest = cfg['manifest']
tmp = Path(cfg['tmp']); fault = cfg['fault']
anchor = ulc.IndependentAnchor(tmp / 'anchor.db')
store = ulc.AuthorityStore(manifest, plan, anchor=anchor)
replies_a, _ = _step_wire_replies(plan, 'A', 17, 10017, 50017, _prior_16_issues(), T0, T1, T1)
j = AttemptJournal(tmp / 'http.db', digest(plan), plan['expires_at'], create=True)
t = ulc.UnifiedMeteredTransport(j, ScriptedWire(replies_a), FAKE_PAT, clock=lambda: T1)
def crash_at(point):
    if point == fault:
        os._exit(99)
with ulc.LiveRoleLease(ws / ulc.LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
     ulc.LiveRoleLease(ws / ulc.LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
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
                reopened.check_startup_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_f02_fault_hard_exit_after_dispatch_before_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_DISPATCH_BEFORE_RECEIPT')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'DISPATCH_RESERVED')
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_startup_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_f02_fault_hard_exit_after_result_post_before_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_RESULT_POST_BEFORE_RECEIPT')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'RESULT_POST_RESERVED')
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_startup_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_f08_fault_hard_exit_after_result_confirmed_before_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_RESULT_CONFIRMED_BEFORE_CLEANUP')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'RESULT_CONFIRMED')
            # Slot files must still be preserved; B must be refused
            self.assertTrue(slot.path(ws, slot.OUT).exists())
            j = AttemptJournal(Path(tmp) / 'http2.db', digest(plan), plan['expires_at'], create=True)
            t = ulc.UnifiedMeteredTransport(j, ScriptedWire([]), FAKE_PAT, clock=lambda: T2)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=reopened) as cl:
                ctrl = ulc.UnifiedController(manifest, plan, store=reopened, transport=t, lease=cl, clock=lambda: T2)
                with self.assertRaisesRegex(Invalid, 'STEP_A_NOT_RELEASED'):
                    ctrl.begin_step('B')

    def test_f08_fault_hard_exit_after_cleanup_before_release_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, plan, manifest, _, anchor = self._run_fault_child(tmp, 'AFTER_CLEANUP_BEFORE_RELEASE_COMMIT')
            reopened = ulc.AuthorityStore(manifest, plan, anchor=anchor)
            self.assertEqual(reopened.snapshot()['steps'][0]['phase'], 'SLOT_CLEARING')
            with self.assertRaisesRegex(Invalid, 'HALT_RECONCILE_REQUIRED'):
                reopened.check_startup_gate(T2)
            self.assertEqual(reopened.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')

    def test_f08_stale_A_artifacts_and_late_write_refusal(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, pdir, env = _setup_session(tmp, activate=True)
            replies_a, _ = _step_wire_replies(plan, 'A', 17, 10017, 50017, _prior_16_issues(), T0, T1, T1)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            t = ulc.UnifiedMeteredTransport(j, ScriptedWire(replies_a), FAKE_PAT, clock=lambda: T1)

            def inject_late_write(point):
                if point == 'AFTER_RESULT_CONFIRMED_BEFORE_CLEANUP':
                    slot.path(ws, slot.OUT).write_text('{"tampered":true}', encoding='utf-8')

            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
                 ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t, lease=cl, clock=lambda: T1)
                watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, env=env, which=lambda _: 'agentapi', clock=lambda: T1)
                ctrl.begin_step('A')
                watch.dispatch_step('A', dispatch_adapter=_synthetic_dispatch_adapter(plan, T1))
                with self.assertRaisesRegex(Invalid, 'LATE_WRITE_DETECTED'):
                    ctrl.finish_step('A', fault_hook=inject_late_write)
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
                self.assertNotEqual(store.snapshot()['steps'][0]['phase'], 'RELEASED')

    # ------------------------------------------------------------------
    # F03: LIVE_BOUNDED Consent, Anti-Replay, Non-TTY, Expiry, Rollback
    # ------------------------------------------------------------------
    def test_f03_live_consent_guards_and_cross_db_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, anchor, _, _, _ = _setup_session(tmp, activate=False, with_anchor=True)
            ch = ulc.build_live_bounded_challenge(permit_id='PRM-' + 'B' * 16, manifest=manifest, plan=plan, issued_at=T0)
            # Default disabled
            with self.assertRaisesRegex(Invalid, 'LIVE_PERMIT_ISSUANCE_DISABLED'):
                ulc.verify_live_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                    now=T0, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                    console_verifier=lambda: {'session_id': 1, 'same_account': True},
                )
            # Non-TTY / piped stdin rejected
            with self.assertRaisesRegex(Invalid, 'NON_TTY_CONSENT_FORBIDDEN'):
                ulc.verify_windows_interactive_console(stdin=io.StringIO('x'), stdout=io.StringIO())
            # Fixture / pipe / env / imported receipt rejected
            for bad_src in ('FIXTURE', 'PIPE', 'ENV', 'IMPORTED_RECEIPT', 'GENERIC_CALLBACK'):
                with self.assertRaisesRegex(Invalid, 'LIVE_CONSENT_SOURCE_FORBIDDEN'):
                    ulc.verify_live_bounded_consent(
                        challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                        now=T0, source_kind=bad_src,
                        console_verifier=lambda: {'session_id': 1, 'same_account': True},
                        allow_live_issuance=True,
                    )
            # Expired challenge rejected
            with self.assertRaisesRegex(Invalid, 'CHALLENGE_EXPIRED'):
                ulc.verify_live_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                    now='2026-12-01T10:05:00Z', source_kind='WINDOWS_FOREGROUND_CONSOLE',
                    console_verifier=lambda: {'session_id': 1, 'same_account': True},
                    allow_live_issuance=True,
                )
            # Clock rollback rejected
            with self.assertRaisesRegex(Invalid, 'CLOCK_ROLLBACK'):
                ulc.verify_live_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                    now=T_PAST, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                    console_verifier=lambda: {'session_id': 1, 'same_account': True},
                    allow_live_issuance=True,
                )
            # Changed manifest rejected
            bad_m = copy.deepcopy(manifest)
            bad_m['candidate_sha256'] = '2' * 64
            with self.assertRaisesRegex(Invalid, 'CONSENT_MANIFEST_MISMATCH'):
                ulc.verify_live_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'], manifest=bad_m, plan=plan,
                    now=T0, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                    console_verifier=lambda: {'session_id': 1, 'same_account': True},
                    allow_live_issuance=True,
                )
            # Activate, then revoke -> cannot reactivate; cross-DB replay rejected
            permit = ulc.verify_live_bounded_consent(
                challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                now=T0, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                console_verifier=lambda: {'session_id': 1, 'same_account': True},
                allow_live_issuance=True,
            )
            store.activate_permit(permit, T0)
            store.revoke(T1)
            with self.assertRaisesRegex(Invalid, 'SESSION_TERMINAL_NO_REACTIVATE'):
                store.activate_permit(permit, T2)
            # Cross-DB replay against same anchor
            with self.assertRaisesRegex(Invalid, 'CROSS_DB_REPLAY'):
                anchor.verify_and_advance(
                    permit_id=permit['permit_id'],
                    db_uuid=str(uuid.uuid4()),
                    session_id=manifest['session_id'],
                    plan_sha256=manifest['plan_sha256'],
                    candidate_sha256=manifest['candidate_sha256'],
                    clock=T2,
                )

    # ------------------------------------------------------------------
    # F04 / F05: Lock Cross-Compatibility, Contention, Lease Invalidation,
    #            One-Sided Dual -> Role Handoff, SQLite Closure
    # ------------------------------------------------------------------
    def test_f04_f05_lock_compat_invalidation_and_one_sided_handoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            # Cross-compatibility with original existing_lock & rec.lock
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                with self.assertRaisesRegex(Invalid, 'LEGACY_LOCK_BUSY'):
                    with existing_lock(ws / LOCKS[0]):
                        pass
                # Wrong role rejected
                with self.assertRaisesRegex(Invalid, 'LEASE_ROLE_MISMATCH'):
                    cl.verify(expected_role='watcher')
            # Stale lease rejected after exit
            with self.assertRaisesRegex(Invalid, 'LEASE_INACTIVE'):
                cl.verify(expected_role='controller')

            # One-sided Dual -> Role handoff: retain Controller lock, release ONLY Watcher lock
            with ulc.DualToRoleHandoff(ws, manifest['session_id'], manifest['authority_db_uuid'], store=store) as handoff:
                with self.assertRaisesRegex(Invalid, 'OLD_LAUNCHERS_NOT_DISABLED'):
                    handoff.handover_watcher_lock(old_launchers_disabled=False)
                ctrl_lease = handoff.handover_watcher_lock(old_launchers_disabled=True)
                ctrl_lease.verify(expected_role='controller')
                # Child process can now acquire Watcher lock, but NOT Controller lock!
                probe_code = (
                    'import sys; from pathlib import Path; import unified_live_candidate as ulc; '
                    'ws=Path(sys.argv[1]); s=sys.argv[2]; d=sys.argv[3]; '
                    'ok_w=False; blocked_c=False\n'
                    'with ulc.LiveRoleLease(ws/ulc.LOCKS[1],"watcher",s,d): ok_w=True\n'
                    'try:\n'
                    ' with ulc.LiveRoleLease(ws/ulc.LOCKS[0],"controller",s,d): pass\n'
                    'except ulc.Invalid: blocked_c=True\n'
                    'print(ok_w, blocked_c)'
                )
                proc = subprocess.run(
                    [sys.executable, '-B', '-c', probe_code, str(ws), manifest['session_id'], manifest['authority_db_uuid']],
                    cwd=str(Path(__file__).resolve().parent),
                    capture_output=True, text=True, timeout=15, check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual(proc.stdout.strip(), 'True True')

    # ------------------------------------------------------------------
    # F06 / F07: Forbidden Endpoints, Wrong Repo, Pagination, Redaction
    # ------------------------------------------------------------------
    def test_f06_f07_forbidden_endpoint_wrong_repo_pagination_and_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            t = ulc.UnifiedMeteredTransport(j, ScriptedWire([]), FAKE_PAT, clock=lambda: T0)
            # Forbidden route
            with self.assertRaisesRegex(Invalid, 'ROUTE'):
                t.request('delete_repo')
            # Wrong repo identity rejected
            bad_repo_wire = ScriptedWire([_reply(200, BASE, {'id': 999, 'full_name': 'evil/repo', 'private': False})])
            j2 = AttemptJournal(Path(tmp) / 'http2.db', digest(plan), plan['expires_at'], create=True)
            t2 = ulc.UnifiedMeteredTransport(j2, bad_repo_wire, FAKE_PAT, clock=lambda: T0)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=t2, lease=cl, clock=lambda: T0)
                with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                    ctrl.begin_step('A')
            # Pagination fail-closed
            page_wire = ScriptedWire([
                _reply(200, BASE, _repo_obj()),
                _reply(200, BASE + '/issues?state=all&sort=created&direction=desc&per_page=100&page=1', [], link='<next>; rel="next"'),
            ])
            j3 = AttemptJournal(Path(tmp) / 'http3.db', digest(plan), plan['expires_at'], create=True)
            t3 = ulc.UnifiedMeteredTransport(j3, page_wire, FAKE_PAT, clock=lambda: T0)
            t3.request('repo')
            with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                t3.metered_get()
            # Redaction removes PAT and Bearer tokens
            redacted = ulc.redact_text(f'Authorization: Bearer {FAKE_PAT} token={FAKE_PAT}', [FAKE_PAT])
            self.assertNotIn(FAKE_PAT, redacted)
            self.assertIn('[REDACTED]', redacted)


if __name__ == '__main__':
    unittest.main()
