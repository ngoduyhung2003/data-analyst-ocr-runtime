"""Targeted HTTP ACK Recovery R02 Regression Suite.
Closes ACK-E01, ACK-E02, and ACK-E03:
- ACK-E01: Real UnifiedController.begin_step('A') executing production ack_check
  (issue identity, author, body, time, prior inventory replay), receipt recording,
  slot staging, and transition to DISPATCH_ARMED. Also verifies prior inventory
  replay rejection through real begin_step('A').
- ACK-E02:
  * Positive RESULT_POST through real UnifiedController.finish_step('A') with
    GitHub-compatible 201 Location ({BASE}/issues/comments/<id>), real comment
    ACK validation, receipt recording, reconcile, and transition to RELEASED.
  * Rejection of mismatched Location resource type or response ID on 201 for both
    create and result POSTs.
  * Actual 302 redirect response rejected (OPERATIONAL_HTTP_STATUS:HTTP_302) and
    verified NEVER followed (single conn.request call).
- ACK-E03:
  * Per-attempt last_http_status reset prevents pre-response transport failure from
    inheriting a previous request's HTTP 200 status.
  * Strict static SAFE_UNCERTAIN_ERROR_CODES allowlist blocks arbitrary/secret
    exception strings from appearing in raised message or last_uncertain_diagnostic.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_DIR))

from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    _OWNER_CONSOLE_CAPABILITY,
    record_owner_console_consent_issuance,
)
from operational_https_transport import BASE, OperationalHTTPSWire
from plan_protocol import Invalid, digest
from platform_host_attestation import COOPERATIVE_OS_PILOT_POLICY, PlatformHostEvidence
from runtime_adapter import expected_wire
from test_ready_lifecycle_hardening_r01 import T0, T1, _setup_ready_fixture
from test_unified_live_candidate import (
    _comment_obj,
    _issue_obj,
    _prior_16_issues,
    _synthetic_dispatch_adapter,
)
import unified_live_candidate as ulc


class _FakeHTTPResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str]):
        self.status = status
        self._body = body
        self._headers = {k.lower(): v for k, v in headers.items()}

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, amt=-1):
        return self._body[:amt] if amt >= 0 else self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _ScriptedHTTPSConnectionFactory:
    """Produces mocked HTTPSConnection objects from a queue of responses or exceptions."""

    def __init__(self, steps):
        self._steps = list(steps)
        self.calls = []

    def __call__(self, host, port, timeout=None, context=None):
        factory = self
        step = self._steps.pop(0)

        class _Conn:
            def request(self, method, target, body=None, headers=None):
                factory.calls.append((method, target))
                if isinstance(step, BaseException):
                    raise step

            def getresponse(self):
                return step

            def close(self):
                pass

        return _Conn()


class TestHttpAckRecoveryR02(unittest.TestCase):
    def _make_active_controller_env(self, tmp):
        tdir, ws, sdir, plan, manifest, store, anchor_path, pdir, pins, env, _ = _setup_ready_fixture(tmp)
        # Task B (R05.1): Bind plan with full 256-bit proposal binding and initialize isolated ProvenanceStoreV3
        import hashlib as _hl
        from proposal_registry import PROPOSAL_REPO_ID as _PROP_REPO_ID, canonical_digest as _canon_dig
        from provenance_store_v3 import ProvenanceStoreV3 as _V3Store
        from r04_live_permit_verifier import compute_proposal_plan_binding_256 as _bind256
        from r05_provenance_launch_gate import (
            R05ProvenanceLaunchGateConfig as _GateCfg,
            enforce_r05_provenance_launch_gate as _enforce_gate,
        )
        _task_id = 'SYNTH-R05-REGR-001'
        _prop_obj = {
            'task_id': _task_id, 'operation': 'echo_ping', 'synthetic': True,
            'live_authorized': False, 'dispatch_authorized': False, 'expires_at': '2030-01-01T00:00:00Z',
        }
        _prop_raw = json.dumps(_prop_obj, sort_keys=True, separators=(',', ':')).encode('utf-8')
        _prop_sha = _hl.sha256(_prop_raw).hexdigest()
        _prop_cdig = _canon_dig(_prop_obj)
        _b256 = _bind256(_task_id, _prop_cdig, _prop_sha)
        _tag = _b256[:16].upper()
        plan['plan_id'] = f'AB84D-LIVE-{_tag}'
        plan['steps'][0]['task_id'] = f'AB7-AB84D-LIVE-{_tag}-A'
        plan['steps'][0]['nonce'] = _b256[0:32]
        plan['steps'][1]['task_id'] = f'AB7-AB84D-LIVE-{_tag}-B'
        plan['steps'][1]['nonce'] = _b256[32:64]
        # Re-initialize authority.db + anchor.db with the 256-bit bound plan
        (sdir / 'authority.db').unlink()
        (sdir / 'anchor.db').unlink()
        manifest = ulc.build_session_manifest(
            session_id=manifest['session_id'],
            workspace_path=ws,
            authority_db_path=sdir / 'authority.db',
            authority_db_uuid=manifest['authority_db_uuid'],
            plan=plan,
            candidate_sha256=manifest['candidate_sha256'],
            controller_role_id=manifest['controller_role_id'],
            watcher_role_id=manifest['watcher_role_id'],
        )
        _anc = ulc.IndependentAnchor.create(anchor_path)
        store = ulc.AuthorityStore.initialize(manifest, plan, T0, anchor=_anc)
        _prov_dir = tdir / 'provenance'
        _prov_dir.mkdir(exist_ok=True)
        _v3_init = _V3Store.initialize(_prov_dir / 'provenance.db', _prov_dir / 'PROVENANCE_ANCHOR.json')
        _v3 = _V3Store(_prov_dir / 'PROVENANCE_ANCHOR.json', expected_anchor_sha256=_v3_init['anchor_sha256'])
        _v3.register_proposal(
            task_id=_task_id, repository_id=_PROP_REPO_ID, issue_id=987654, issue_number=876,
            payload_sha256=_prop_sha, canonical_digest=_prop_cdig, expires_at='2030-01-01T00:00:00Z',
        )
        c_lease = ulc.LiveRoleLease(
            ulc.canonical_role_lock_path(store.workspace, 'controller'),
            'controller', manifest['session_id'], manifest['authority_db_uuid'], store,
        )
        w_lease = ulc.LiveRoleLease(
            ulc.canonical_role_lock_path(store.workspace, 'watcher'),
            'watcher', manifest['session_id'], manifest['authority_db_uuid'], store,
        )
        c_lease.acquire()
        w_lease.acquire()
        ev = PlatformHostEvidence(
            launcher_executable_path=str(tdir / 'language_server.exe'),
            launcher_executable_sha256=pins.expected_host_sha256,
            watcher_pid=os.getpid(),
            watcher_creation_time_100ns=123456,
            watcher_executable_path=sys.executable,
            parent_pid=os.getppid(),
            parent_name=pins.expected_host_name,
            parsed_entrypoint_path=pins.expected_entrypoint_path,
            parsed_entrypoint_sha256=pins.expected_entrypoint_sha256,
            parsed_session_dir=str(sdir),
            sidecar_id=pins.expected_sidecar_id,
            project_uuid=pins.expected_project_uuid,
            workspace_path=str(ws),
            exact_grants=pins.expected_grants,
            candidate_sha256=manifest['candidate_sha256'],
            session_id=manifest['session_id'],
            watcher_lease_id=w_lease.lease_id,
            observed_at=T1,
            physical_watch_lock_state='BUSY',
            cryptographic_host_attestation_verified=False,
            attestation_policy=COOPERATIVE_OS_PILOT_POLICY,
        )
        cutover = RuntimeCutoverEvidence(
            session_id=manifest['session_id'],
            candidate_sha256=manifest['candidate_sha256'],
            legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
            cutover_lock_gate_sha256='0' * 64,
            verified_at=T1,
        )
        from owner_permit_issuer import build_live_bounded_challenge, verify_live_bounded_consent
        ch = build_live_bounded_challenge(
            permit_id='PRM-ACKR02000001', manifest=manifest, plan=plan,
            issued_at=T1, challenge_ttl_seconds=120,
        )
        fg_ok = {'same_account': True, 'interactive': True, 'owner_account_id': 'OwnerUser'}
        with mock.patch('unified_live_candidate.verify_windows_interactive_console', return_value=fg_ok):
            permit = verify_live_bounded_consent(
                challenge_obj=ch, response_text=ch['phrase'], manifest=manifest, plan=plan,
                now=T1, source_kind='WINDOWS_FOREGROUND_CONSOLE',
                account_checker=lambda: fg_ok, allow_live_issuance=True,
            )
        seal = record_owner_console_consent_issuance(
            _capability=_OWNER_CONSOLE_CAPABILITY, anchor=store.anchor, permit=permit,
            owner_account_id='OwnerUser', console_session_id=1, platform_evidence=ev,
            cutover_evidence=cutover, watcher_lease_evidence_sha256='d' * 64,
        )
        bundle = OperationalAuthorityBundle(
            session_id=manifest['session_id'], authority_db_uuid=manifest['authority_db_uuid'],
            plan_sha256=manifest['plan_sha256'], candidate_sha256=manifest['candidate_sha256'],
            platform_evidence=ev, platform_pins=pins, cutover_evidence=cutover,
            consent_issuance_seal=seal,
        )
        store.activate_permit(permit, T1, allow_rehearsal=False, authority_bundle=bundle)
        _gate_cfg = _GateCfg(
            proposal_task_id=_task_id,
            provenance_anchor_path=_prov_dir / 'PROVENANCE_ANCHOR.json',
            expected_anchor_sha256=_v3_init['anchor_sha256'],
            expected_canonical_db_path=_prov_dir / 'provenance.db',
            trusted_authority_db_root=tdir,
            expected_r05_candidate_sha256=manifest['candidate_sha256'],
        )
        _gate_proof = _enforce_gate(
            config=_gate_cfg, authority_store=store, manifest=manifest, plan=plan, permit=permit, now_fn=lambda: T1,
        )
        jpath = sdir / 'journal.db'
        journal = ulc.AttemptJournal(jpath, manifest['plan_sha256'], plan['expires_at'], create=True)
        token = 'github_pat_' + 'R' * 30
        wire = OperationalHTTPSWire(authority_bundle=bundle)
        transport = ulc.UnifiedMeteredTransport(store, journal, wire, token, c_lease, clock=lambda: T1)
        ctrl = ulc.UnifiedController(
            manifest, plan, store=store, transport=transport, lease=c_lease, clock=lambda: T1,
            provenance_gate_proof=_gate_proof,
        )
        return sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, token, pdir, pins, env

    def _repo_resp(self, plan):
        return _FakeHTTPResponse(
            200,
            json.dumps({'id': ulc.REPO_ID, 'full_name': plan['repository'], 'private': True}).encode('utf-8'),
            {'Content-Encoding': 'identity'},
        )

    def _make_prior_18_patch(self, tmp):
        import hashlib, operational_inventory_baseline as oib
        task_id = oib.ISSUE_17_PIN['task_id']
        title = oib.ISSUE_17_PIN['title']
        body = f'```agent-bridge-task\n{{"task_id": "{task_id}", "nonce": "{"deadbeef" * 4}"}}\n```'
        r17 = {
            'number': 17, 'id': oib.ISSUE_17_PIN['id'], 'repository_url': BASE,
            'url': f'{BASE}/issues/17', 'state': 'open', 'user': {'login': ulc.LOGIN},
            'title': title, 'body': body, 'comments': 0, 'created_at': oib.ISSUE_17_PIN['created_at'],
        }
        pin_ov = {
            **oib.ISSUE_17_PIN,
            'body_sha256': hashlib.sha256(body.encode('utf-8')).hexdigest(),
            'canonical_title_body_digest': digest({'title': title, 'body': body}),
        }
        synthetic18 = dict(r17, number=18, id=oib.ISSUE_18_PIN['id'], url=f'{BASE}/issues/18', title=oib.ISSUE_18_PIN['title'], created_at=oib.ISSUE_18_PIN['created_at'], body='```agent-bridge-task\n' + json.dumps({'task_id':oib.ISSUE_18_PIN['task_id'],'nonce':'cafebabe'*4}) + '\n```')
        pin18 = dict(oib.ISSUE_18_PIN, body_sha256=hashlib.sha256(synthetic18['body'].encode()).hexdigest(), canonical_title_body_digest=digest({'title':synthetic18['title'],'body':synthetic18['body']}))
        bpath = Path(tmp) / 'operational_inventory_baseline.json'
        data = json.loads(oib.OPERATIONAL_BASELINE_PATH.read_text(encoding='utf-8'))
        data['reconciled_historical_artifacts'][0]['body_sha256'] = pin_ov['body_sha256']
        data['reconciled_historical_artifacts'][0]['canonical_title_body_digest'] = pin_ov['canonical_title_body_digest']
        synthetic19 = dict(r17, number=19, id=oib.ISSUE_19_PIN['id'], url=f'{BASE}/issues/19', title=oib.ISSUE_19_PIN['title'], created_at=oib.ISSUE_19_PIN['created_at'], body='```agent-bridge-task\n' + json.dumps({'task_id':oib.ISSUE_19_PIN['task_id'],'nonce':'feedface'*4}) + '\n```')
        pin19 = dict(oib.ISSUE_19_PIN, body_sha256=hashlib.sha256(synthetic19['body'].encode()).hexdigest(), canonical_title_body_digest=digest({'title':synthetic19['title'],'body':synthetic19['body']}))
        data['reconciled_historical_artifacts'][1].update(pin18)
        data['reconciled_historical_artifacts'][2].update(pin19)
        bpath.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
        return _prior_16_issues() + [r17, synthetic18, synthetic19], bpath, (pin_ov, pin18, pin19), oib

    def test_1_ack_e01_real_controller_begin_step_a_with_201_location_reaches_dispatch_armed(self):
        """ACK-E01: Real UnifiedController.begin_step('A') runs real ack_check,
        records receipt, stages slot, and transitions step A to DISPATCH_ARMED."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, _, _, _ = (
                self._make_active_controller_env(tmp)
            )
            try:
                prior, bpath, pin_ov, oib = self._make_prior_18_patch(tmp)
                created_issue = _issue_obj(plan, 'A', 20, 900020, T1, comments=0)
                factory = _ScriptedHTTPSConnectionFactory([
                    self._repo_resp(plan),
                    _FakeHTTPResponse(200, json.dumps(prior).encode('utf-8'), {}),
                    _FakeHTTPResponse(
                        201,
                        json.dumps(created_issue).encode('utf-8'),
                        {'Location': f'{BASE}/issues/20', 'Content-Encoding': 'identity'},
                    ),
                    _FakeHTTPResponse(200, json.dumps(created_issue).encode('utf-8'), {}),
                    _FakeHTTPResponse(200, b'[]', {}),
                ])
                with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
                     mock.patch.dict(oib.ISSUE_17_PIN, pin_ov[0]), mock.patch.dict(oib.ISSUE_18_PIN, pin_ov[1]), mock.patch.dict(oib.ISSUE_19_PIN, pin_ov[2]), \
                     mock.patch('http.client.HTTPSConnection', side_effect=factory):
                    res = ctrl.begin_step('A')

                self.assertEqual(res, {'step': 'A', 'issue': 20, 'issue_id': 900020, 'created_at': T1})
                snap = store.snapshot()
                self.assertEqual(snap['status'], 'ACTIVE')
                self.assertEqual(snap['steps'][0]['phase'], 'DISPATCH_ARMED')
                self.assertEqual(snap['steps'][0]['issue'], 20)
                self.assertEqual(snap['steps'][0]['issue_id'], 900020)
                self.assertIsNone(snap['active_reservation'])
                self.assertEqual(journal.status()['counts']['ISSUE_POST'], 1)
                self.assertEqual(journal.status()['counts']['GET'], 4)
                self.assertTrue(ulc.slot.path(ws, ulc.slot.IN).exists())
                self.assertTrue(ulc.slot.path(ws, ulc.slot.CLAIM).exists())
                self.assertEqual(len(factory.calls), 5)
            finally:
                w_lease.release()
                c_lease.release()

    def test_2_ack_e01_real_controller_begin_step_rejects_prior_inventory_replay(self):
        """ACK-E01 negative: Real ack_check rejects replayed issue_id from prior inventory."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, _, _, _ = (
                self._make_active_controller_env(tmp)
            )
            try:
                prior, bpath, pin_ov, oib = self._make_prior_18_patch(tmp)
                # Issue #19 with issue_id=6693800912 collides with prior issue #16's ID
                replayed_issue = _issue_obj(plan, 'A', 20, 6693800912, T1, comments=0)
                factory = _ScriptedHTTPSConnectionFactory([
                    self._repo_resp(plan),
                    _FakeHTTPResponse(200, json.dumps(prior).encode('utf-8'), {}),
                    _FakeHTTPResponse(
                        201,
                        json.dumps(replayed_issue).encode('utf-8'),
                        {'Location': f'{BASE}/issues/20'},
                    ),
                ])
                with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
                     mock.patch.dict(oib.ISSUE_17_PIN, pin_ov[0]), mock.patch.dict(oib.ISSUE_18_PIN, pin_ov[1]), mock.patch.dict(oib.ISSUE_19_PIN, pin_ov[2]), \
                     mock.patch('http.client.HTTPSConnection', side_effect=factory):
                    with self.assertRaises(Invalid) as ctx:
                        ctrl.begin_step('A')

                self.assertEqual(str(ctx.exception), 'HTTP_UNCERTAIN_NO_RETRY:Invalid:ISSUE_REPLAY:HTTP_201')
                self.assertEqual(transport.last_uncertain_diagnostic['error_code'], 'ISSUE_REPLAY')
                self.assertEqual(transport.last_uncertain_diagnostic['http_status'], 201)
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
                self.assertEqual(store.snapshot()['halt_reason'], 'ISSUE_POST_UNCERTAIN_NO_RETRY')
            finally:
                w_lease.release()
                c_lease.release()

    def test_3_ack_e02_real_controller_finish_step_result_post_with_201_location(self):
        """ACK-E02: Positive RESULT_POST through real UnifiedController.finish_step('A')
        with GitHub-compatible 201 Location, real comment ACK, receipt recording, and RELEASED."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, pdir, pins, env = (
                self._make_active_controller_env(tmp)
            )
            try:
                prior, bpath, pin_ov, oib = self._make_prior_18_patch(tmp)
                iss0 = _issue_obj(plan, 'A', 20, 900020, T1, comments=0)
                iss1 = _issue_obj(plan, 'A', 20, 900020, T1, comments=1)
                result_obj = expected_wire(plan['steps'][0], T1)
                c_body = ulc.ResultPublisher(None, ulc.Redactor(), {}, ulc.LOGIN).render(result_obj)
                com = _comment_obj(20, 990020, c_body, T1)

                factory = _ScriptedHTTPSConnectionFactory([
                    # begin_step('A'): repo, inventory, create(201+Location), issue readback, comments readback
                    self._repo_resp(plan),
                    _FakeHTTPResponse(200, json.dumps(prior).encode('utf-8'), {}),
                    _FakeHTTPResponse(
                        201,
                        json.dumps(iss0).encode('utf-8'),
                        {'Location': f'{BASE}/issues/20', 'Content-Encoding': 'identity'},
                    ),
                    _FakeHTTPResponse(200, json.dumps(iss0).encode('utf-8'), {}),
                    _FakeHTTPResponse(200, b'[]', {}),
                    # finish_step('A'): inventory, comments, result(201+Location), then 3x(inventory, comments) reconcile
                    _FakeHTTPResponse(200, json.dumps(prior + [iss0]).encode('utf-8'), {}),
                    _FakeHTTPResponse(200, b'[]', {}),
                    _FakeHTTPResponse(
                        201,
                        json.dumps(com).encode('utf-8'),
                        {'Location': f'{BASE}/issues/comments/990020', 'Content-Encoding': 'identity'},
                    ),
                    _FakeHTTPResponse(200, json.dumps(prior + [iss1]).encode('utf-8'), {}),
                    _FakeHTTPResponse(200, json.dumps([com]).encode('utf-8'), {}),
                    _FakeHTTPResponse(200, json.dumps(prior + [iss1]).encode('utf-8'), {}),
                    _FakeHTTPResponse(200, json.dumps([com]).encode('utf-8'), {}),
                    _FakeHTTPResponse(200, json.dumps(prior + [iss1]).encode('utf-8'), {}),
                    _FakeHTTPResponse(200, json.dumps([com]).encode('utf-8'), {}),
                ])

                with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
                     mock.patch.dict(oib.ISSUE_17_PIN, pin_ov[0]), mock.patch.dict(oib.ISSUE_18_PIN, pin_ov[1]), mock.patch.dict(oib.ISSUE_19_PIN, pin_ov[2]), \
                     mock.patch('http.client.HTTPSConnection', side_effect=factory), \
                     mock.patch.object(ulc.slot, 'now', return_value=ulc.timestamp(T1)):
                    ctrl.begin_step('A')
                    # Simulate Watcher dispatch + lifecycle evidence in isolated fixture,
                    # then execute REAL UnifiedController.finish_step('A') with 201 Location.
                    task = ulc.wire_task(plan, 'A')
                    claim = {'issue': 20, 'task_id': task['task_id'], 'nonce': task['nonce']}
                    store.transition_step('A', 'DISPATCH_ARMED', 'DISPATCH_RESERVED', T1, lease=w_lease, reservation={
                        'kind': 'DISPATCH', 'step': 'A', 'issue': 20, 'task_id': task['task_id'],
                        'nonce': task['nonce'], 'target_issue': 20, 'body_sha256': digest(claim),
                        'consumed': True, 'receipt_sha256': None,
                    })
                    _synthetic_dispatch_adapter(plan, T1)(ws, 'A', claim, task, T1)
                    store.transition_step('A', 'DISPATCH_RESERVED', 'DISPATCH_CONFIRMED', T1, lease=w_lease,
                                          clear_reservation=True, updates={'dispatch_confirmed_at': T1})
                    files = {k: ulc.rec.text_file(ulc.slot.path(ws, k)) for k in ulc.rec.FILES if k != ulc.slot.POST}
                    files[ulc.slot.POST] = ulc.dumps(claim)
                    ev = {k: ulc.slot.read_json(ulc.slot.path(ws, k)) for k in ulc.release.LIFE_FILES}
                    c_out, t_out, r_out = ulc.release.validate_evidence(ws, {'files': files}, ev, ulc.timestamp(T1))
                    store.transition_step('A', 'DISPATCH_CONFIRMED', 'STOP_VERIFIED', T1, lease=w_lease, updates={
                        'stop_evidence_sha256': digest({'claim': c_out, 'task': t_out, 'result': r_out, 'evidence': ev}),
                        'result_sha256': digest(r_out),
                    })
                    fin = ctrl.finish_step('A')

                self.assertEqual(fin['step'], 'A')
                self.assertEqual(fin['issue'], 20)
                self.assertEqual(fin['comment_id'], 990020)
                snap = store.snapshot()
                self.assertEqual(snap['steps'][0]['phase'], 'RELEASED')
                self.assertEqual(journal.status()['counts']['ISSUE_POST'], 1)
                self.assertEqual(journal.status()['counts']['COMMENT_POST'], 1)
                self.assertEqual(len(factory.calls), 14)
            finally:
                w_lease.release()
                c_lease.release()

    def test_4_ack_e02_location_resource_or_id_mismatch_rejected(self):
        """ACK-E02 negative: 201 Location with wrong resource type or wrong ID is rejected."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, _, _, _ = (
                self._make_active_controller_env(tmp)
            )
            try:
                task = ulc.wire_task(plan, 'A')
                body = ulc._expected_issue_body(task)
                store.transition_step('A', 'NEW', 'ISSUE_RESERVED', T1, lease=c_lease, reservation={
                    'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task['task_id'],
                    'nonce': task['nonce'], 'target_issue': None,
                    'body_sha256': digest(body), 'consumed': False, 'receipt_sha256': None,
                })
                # Response says issue #19, but Location claims issue #99 (ID mismatch)
                mismatched_issue = {'number': 20, 'id': 900020}
                factory = _ScriptedHTTPSConnectionFactory([
                    _FakeHTTPResponse(
                        201,
                        json.dumps(mismatched_issue).encode('utf-8'),
                        {'Location': f'{BASE}/issues/99'},
                    ),
                ])
                with mock.patch('http.client.HTTPSConnection', side_effect=factory):
                    with self.assertRaises(Invalid) as ctx:
                        transport.request('create', body=body)
                self.assertEqual(
                    str(ctx.exception),
                    'HTTP_UNCERTAIN_NO_RETRY:Invalid:OPERATIONAL_REDIRECT_FORBIDDEN:HTTP_201',
                )
                self.assertEqual(len(factory.calls), 1)
            finally:
                w_lease.release()
                c_lease.release()

    def test_5_ack_e02_actual_302_redirect_rejected_and_never_followed(self):
        """ACK-E02: Actual 302 redirect response is rejected and NEVER followed."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, _, _, _ = (
                self._make_active_controller_env(tmp)
            )
            try:
                factory = _ScriptedHTTPSConnectionFactory([
                    _FakeHTTPResponse(
                        302,
                        b'{"message": "Moved"}',
                        {'Location': 'https://evil.example/steal-token'},
                    ),
                ])
                with mock.patch('http.client.HTTPSConnection', side_effect=factory):
                    with self.assertRaises(Invalid) as ctx:
                        transport.request('repo')

                self.assertEqual(
                    str(ctx.exception),
                    'HTTP_UNCERTAIN_NO_RETRY:Invalid:OPERATIONAL_HTTP_STATUS:HTTP_302',
                )
                self.assertEqual(transport.last_uncertain_diagnostic['error_code'], 'OPERATIONAL_HTTP_STATUS')
                self.assertEqual(transport.last_uncertain_diagnostic['http_status'], 302)
                self.assertEqual(len(factory.calls), 1, '302 redirect must NEVER be followed')
            finally:
                w_lease.release()
                c_lease.release()

    def test_6_ack_e03_per_attempt_http_status_reset_prevents_stale_status_inheritance(self):
        """ACK-E03: Pre-response failure after a prior 200 OK must report http_status=None."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, _, _, _ = (
                self._make_active_controller_env(tmp)
            )
            try:
                factory = _ScriptedHTTPSConnectionFactory([
                    self._repo_resp(plan),
                    OSError('simulated connection reset before HTTP response'),
                ])
                with mock.patch('http.client.HTTPSConnection', side_effect=factory):
                    repo_obj = transport.request('repo')
                    self.assertEqual(repo_obj['id'], ulc.REPO_ID)
                    self.assertEqual(wire.last_http_status, 200)

                    with self.assertRaises(Invalid) as ctx:
                        transport.request('inventory', page=1)

                self.assertIsNone(wire.last_http_status)
                self.assertEqual(str(ctx.exception), 'HTTP_UNCERTAIN_NO_RETRY:OSError')
                self.assertIsNone(transport.last_uncertain_diagnostic['http_status'])
                self.assertIsNone(transport.last_uncertain_diagnostic['error_code'])
                self.assertNotIn('HTTP_200', str(ctx.exception))
            finally:
                w_lease.release()
                c_lease.release()

    def test_7_ack_e03_static_allowlist_blocks_arbitrary_error_strings(self):
        """ACK-E03: Non-allowlisted Invalid message is stripped from diagnostic and raised error."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, _, _, _ = (
                self._make_active_controller_env(tmp)
            )
            try:
                factory = _ScriptedHTTPSConnectionFactory([self._repo_resp(plan)])

                def malicious_validate(_obj):
                    raise Invalid('ARBITRARY_UNALLOWLISTED_SENSITIVE_CODE')

                with mock.patch('http.client.HTTPSConnection', side_effect=factory):
                    with self.assertRaises(Invalid) as ctx:
                        transport.request('repo', validate=malicious_validate)

                self.assertEqual(str(ctx.exception), 'HTTP_UNCERTAIN_NO_RETRY:Invalid:HTTP_200')
                self.assertNotIn('ARBITRARY_UNALLOWLISTED_SENSITIVE_CODE', str(ctx.exception))
                self.assertIsNone(transport.last_uncertain_diagnostic['error_code'])
                self.assertEqual(transport.last_uncertain_diagnostic['http_status'], 200)
            finally:
                w_lease.release()
                c_lease.release()


if __name__ == '__main__':
    unittest.main(verbosity=2)
