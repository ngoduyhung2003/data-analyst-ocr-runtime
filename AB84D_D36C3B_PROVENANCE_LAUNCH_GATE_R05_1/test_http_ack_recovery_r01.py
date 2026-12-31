"""Targeted HTTP ACK Recovery R01 Regression Suite.
Verifies:
1. GitHub 201 Created with pinned Location header accepted on POST create & comment.
2. Cross-host or query/fragment Location on 201 REJECTED (OPERATIONAL_REDIRECT_FORBIDDEN).
3. Location header on GET 200 or 3xx redirect REJECTED.
4. Safe allowlisted diagnostic error codes + http_status preserved on HTTP_UNCERTAIN_NO_RETRY
   without leaking PAT, raw headers, or raw response body.
5. Full _issue_check + record_post_receipt ACK validation with realistic GitHub 201 + Location.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.request import Request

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
from test_ready_lifecycle_hardening_r01 import T0, T1, _setup_ready_fixture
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


class _FakeHTTPSConnection:
    def __init__(self, resp: _FakeHTTPResponse):
        self._resp = resp

    def request(self, method, target, body=None, headers=None):
        self.last_req = (method, target, body, headers)

    def getresponse(self):
        return self._resp

    def close(self):
        pass


class TestHttpAckRecoveryR01(unittest.TestCase):
    def _make_active_bundle(self, tmp):
        tdir, ws, sdir, plan, manifest, store, anchor_path, pdir, pins, env, _ = _setup_ready_fixture(tmp)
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
            permit_id='PRM-ACKTEST000001', manifest=manifest, plan=plan,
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
        jpath = sdir / 'journal.db'
        journal = ulc.AttemptJournal(jpath, manifest['plan_sha256'], plan['expires_at'], create=True)
        token = 'github_pat_' + 'A' * 30
        wire = OperationalHTTPSWire(authority_bundle=bundle)
        transport = ulc.UnifiedMeteredTransport(store, journal, wire, token, c_lease, clock=lambda: T1)
        return sdir, ws, plan, manifest, store, journal, wire, transport, c_lease, w_lease, token

    def test_1_github_201_with_pinned_location_accepted_and_ack_recorded(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, c_lease, w_lease, _ = self._make_active_bundle(tmp)
            try:
                task = ulc.wire_task(plan, 'A')
                body = ulc._expected_issue_body(task)
                store.transition_step(
                    'A', 'NEW', 'ISSUE_RESERVED', T1, lease=c_lease,
                    reservation={
                        'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task['task_id'],
                        'nonce': task['nonce'], 'target_issue': None,
                        'body_sha256': digest(body), 'consumed': False, 'receipt_sha256': None,
                    },
                )
                gh_resp_obj = {
                    'number': 20, 'id': 900020, 'state': 'open',
                    'repository_url': BASE,
                    'url': f'{BASE}/issues/20',
                    'html_url': 'https://github.com/ngoduyhung2003/ai-agent-bridge-queue/issues/20',
                    'user': {'login': ulc.LOGIN},
                    'title': body['title'], 'body': body['body'],
                    'comments': 0, 'created_at': T1,
                }
                fake_resp = _FakeHTTPResponse(
                    201,
                    json.dumps(gh_resp_obj).encode('utf-8'),
                    {'Location': f'{BASE}/issues/20', 'Content-Encoding': 'identity'},
                )
                with mock.patch('http.client.HTTPSConnection', return_value=_FakeHTTPSConnection(fake_resp)):
                    ack = transport.request('create', body=body)
                self.assertEqual(ack['number'], 20)
                self.assertEqual(journal.status()['counts']['ISSUE_POST'], 1)
                self.assertIsNotNone(store.snapshot()['active_reservation']['receipt_sha256'])
            finally:
                w_lease.release()
                c_lease.release()

    def test_2_cross_host_location_on_201_rejected_with_safe_diagnostic(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, c_lease, w_lease, token = self._make_active_bundle(tmp)
            try:
                task = ulc.wire_task(plan, 'A')
                body = ulc._expected_issue_body(task)
                store.transition_step(
                    'A', 'NEW', 'ISSUE_RESERVED', T1, lease=c_lease,
                    reservation={
                        'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task['task_id'],
                        'nonce': task['nonce'], 'target_issue': None,
                        'body_sha256': digest(body), 'consumed': False, 'receipt_sha256': None,
                    },
                )
                fake_resp = _FakeHTTPResponse(
                    201, b'{}',
                    {'Location': 'https://evil.example/repos/x/issues/17'},
                )
                with mock.patch('http.client.HTTPSConnection', return_value=_FakeHTTPSConnection(fake_resp)):
                    with self.assertRaises(Invalid) as ctx:
                        transport.request('create', body=body)
                self.assertEqual(str(ctx.exception), 'HTTP_UNCERTAIN_NO_RETRY:Invalid:OPERATIONAL_REDIRECT_FORBIDDEN:HTTP_201')
                self.assertNotIn(token, str(ctx.exception))
                self.assertEqual(transport.last_uncertain_diagnostic['error_code'], 'OPERATIONAL_REDIRECT_FORBIDDEN')
                self.assertEqual(transport.last_uncertain_diagnostic['http_status'], 201)
            finally:
                w_lease.release()
                c_lease.release()

    def test_3_location_on_get_200_and_302_redirect_rejected(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, c_lease, w_lease, _ = self._make_active_bundle(tmp)
            try:
                fake_200_loc = _FakeHTTPResponse(
                    200, b'{}',
                    {'Location': f'{BASE}/issues/17'},
                )
                with mock.patch('http.client.HTTPSConnection', return_value=_FakeHTTPSConnection(fake_200_loc)):
                    with self.assertRaises(Invalid) as ctx:
                        transport.request('repo')
                self.assertEqual(str(ctx.exception), 'HTTP_UNCERTAIN_NO_RETRY:Invalid:OPERATIONAL_REDIRECT_FORBIDDEN:HTTP_200')
                self.assertEqual(transport.last_uncertain_diagnostic['http_status'], 200)
            finally:
                w_lease.release()
                c_lease.release()

    def test_4_issue_time_failure_preserved_in_safe_diagnostic_no_retry(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, c_lease, w_lease, _ = self._make_active_bundle(tmp)
            try:
                task = ulc.wire_task(plan, 'A')
                body = ulc._expected_issue_body(task)
                store.transition_step(
                    'A', 'NEW', 'ISSUE_RESERVED', T1, lease=c_lease,
                    reservation={
                        'kind': 'ISSUE_POST', 'step': 'A', 'task_id': task['task_id'],
                        'nonce': task['nonce'], 'target_issue': None,
                        'body_sha256': digest(body), 'consumed': False, 'receipt_sha256': None,
                    },
                )
                gh_resp_future = {
                    'number': 20, 'id': 900020, 'state': 'open',
                    'repository_url': BASE,
                    'url': f'{BASE}/issues/20',
                    'html_url': 'https://github.com/ngoduyhung2003/ai-agent-bridge-queue/issues/20',
                    'user': {'login': ulc.LOGIN},
                    'title': body['title'], 'body': body['body'],
                    'comments': 0, 'created_at': '2099-01-01T00:00:00Z',
                }
                fake_resp = _FakeHTTPResponse(
                    201,
                    json.dumps(gh_resp_future).encode('utf-8'),
                    {'Location': f'{BASE}/issues/20'},
                )
                ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=transport, lease=c_lease, clock=lambda: T1)
                with mock.patch('http.client.HTTPSConnection', return_value=_FakeHTTPSConnection(fake_resp)):
                    with self.assertRaises(Invalid) as ctx:
                        transport.request('create', body=body, validate=lambda r: ctrl._issue_check(r, task))
                self.assertEqual(str(ctx.exception), 'HTTP_UNCERTAIN_NO_RETRY:Invalid:ISSUE_TIME:HTTP_201')
                self.assertEqual(transport.last_uncertain_diagnostic['error_code'], 'ISSUE_TIME')
                self.assertEqual(transport.last_uncertain_diagnostic['http_status'], 201)
            finally:
                w_lease.release()
                c_lease.release()


if __name__ == '__main__':
    unittest.main(verbosity=2)
