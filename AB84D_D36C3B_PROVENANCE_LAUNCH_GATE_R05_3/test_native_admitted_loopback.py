"""Native admitted loopback candidate; synthetic queue, no LIVE activation."""
import copy
import json
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import Request

import unified_live_candidate as ulc
from cutover_lock_gate import LOCKS
from live_boundary_contract import AttemptJournal, ScriptedWire, CAPS, route
from live_read_preflight import BASE, LOGIN, MAX_BYTES, strict_json
from loopback_https_wire import LoopbackHTTPSWire, SYNTHETIC_PAT, FIXTURE_HEADER
from admitted_loopback_wire import AdmittedLoopbackWire
from plan_protocol import Invalid, digest, canonical
from test_unified_live_candidate import (
    _setup_session, _prior_16_issues, _repo_obj, _synthetic_dispatch_adapter,
    T0, T1, T2,
)

BASE_PATH = urlsplit(BASE).path


def generate_cert(root):
    cert, key = root / 'tls-cert.pem', root / 'tls-key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                    '-keyout', str(key), '-out', str(cert), '-days', '1',
                    '-subj', '/CN=127.0.0.1', '-addext', 'subjectAltName=IP:127.0.0.1',
                    '-addext', 'basicConstraints=critical,CA:FALSE'],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return cert, key


class Queue:
    def __init__(self, fault=None):
        self.issues = {r['number']: r for r in _prior_16_issues()}
        self.comments = {i: [] for i in self.issues}
        self.requests = []
        self.fault = fault
        self.fault_used = False

    def request(self, method, path, body):
        self.requests.append((method, path))
        u = urlsplit(path)
        assert u.path.startswith(BASE_PATH)
        suffix = u.path[len(BASE_PATH):]
        if method == 'GET':
            if suffix == '':
                result = _repo_obj()
            elif suffix == '/issues':
                result = list(self.issues.values())
            else:
                parts = suffix.split('/')
                n = int(parts[2])
                result = self.comments[n] if len(parts) == 4 else self.issues[n]
            return 200, copy.deepcopy(result), 'get'
        assert method == 'POST' and type(body) is dict
        if suffix == '/issues':
            assert set(body) == {'title', 'body'}
            n = max(self.issues) + 1
            assert n in (17, 18)
            row = {'number': n, 'id': 10000 + n, 'repository_url': BASE,
                   'url': BASE + '/issues/' + str(n), 'state': 'open',
                   'user': {'login': LOGIN}, 'title': body['title'], 'body': body['body'],
                   'comments': 0, 'created_at': T0 if n == 17 else T1}
            self.issues[n] = row
            self.comments[n] = []
            return 201, copy.deepcopy(row), 'create'
        n = int(suffix.split('/')[2])
        assert suffix == f'/issues/{n}/comments' and set(body) == {'body'}
        assert n in (17, 18) and not self.comments[n]
        at = T1 if n == 17 else T2
        row = {'id': 50000 + n, 'issue_url': BASE + '/issues/' + str(n),
               'user': {'login': LOGIN}, 'body': body['body'], 'created_at': at, 'updated_at': at}
        self.comments[n].append(row)
        self.issues[n]['comments'] = len(self.comments[n])
        return 201, copy.deepcopy(row), 'result'


@contextmanager
def tls_queue(cert, key, fault=None):
    q = Queue(fault)
    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'
        def log_message(self, *args):
            pass
        def do_GET(self): self.handle_request()
        def do_POST(self): self.handle_request()
        def handle_request(self):
            self.close_connection = True
            assert self.headers.get('X-AB84D-Fixture') == FIXTURE_HEADER
            assert self.headers.get('Authorization') is None
            length = int(self.headers.get('Content-Length', '0'))
            assert 0 <= length <= 16384
            body = strict_json(self.rfile.read(length)) if length else None
            status, obj, kind = q.request(self.command, self.path, body)
            raw = json.dumps(obj).encode('utf-8')
            fault_kind, action = q.fault or (None, None)
            if not q.fault_used and kind == fault_kind:
                q.fault_used = True
                if action == 'drop':
                    # Effect already committed to the synthetic queue. No ACK.
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                if action == 'delay':
                    time.sleep(0.5)
                if action == 'redirect':
                    self.send_response(302)
                    self.send_header('Location', 'https://example.invalid/never-follow')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                if action == 'oversize':
                    self.send_response(status)
                    self.send_header('Content-Length', str(MAX_BYTES + 1))
                    self.end_headers()
                    return
                if action == 'truncated':
                    self.send_response(status)
                    self.send_header('Content-Length', str(len(raw) + 4))
                    self.end_headers()
                    self.wfile.write(raw)
                    return
            try:
                self.send_response(status)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except (OSError, ssl.SSLError):
                pass  # Expected for a client timeout in a fault test.
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.daemon_threads = True
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .05}, daemon=True)
    thread.start()
    try:
        yield q, server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        assert not thread.is_alive()


@contextmanager
def fixture_transport(tmp, wire, *, activate=True):
    ws, plan, manifest, store, _, _, pdir, env = _setup_session(tmp, activate=activate)
    journal = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
    native = wire
    real_connect = socket.create_connection
    def guard(address, *a, **kw):
        assert address[0] == '127.0.0.1' and address[1] == wire._wire._port, 'NON_FIXTURE_SOCKET'
        return real_connect(address, *a, **kw)
    with patch.object(socket, 'create_connection', side_effect=guard), \
         ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl, \
         ulc.LiveRoleLease(ws / LOCKS[1], 'watcher', manifest['session_id'], manifest['authority_db_uuid'], store=store) as wl:
        transport = ulc.UnifiedMeteredTransport(store, journal, native, SYNTHETIC_PAT, cl, clock=lambda: T2)
        ctrl = ulc.UnifiedController(manifest, plan, store=store, transport=transport, lease=cl, clock=lambda: T2)
        watch = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl,
                                  env=env, which=lambda _: 'agentapi', clock=lambda: T2)
        yield ctrl, watch, plan, store, journal, ws


class LoopbackIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.certs = tempfile.TemporaryDirectory()
        root = Path(cls.certs.name)
        cls.cert, cls.key = generate_cert(root)
        (root / 'other').mkdir()
        cls.other_cert, _ = generate_cert(root / 'other')
    @classmethod
    def tearDownClass(cls):
        cls.certs.cleanup()

    def test_A_to_B_over_tls_stateful_queue(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key) as (q, port):
            wire = AdmittedLoopbackWire(port, self.cert)
            with fixture_transport(tmp, wire) as (ctrl, watch, plan, store, j, ws):
                with self.assertRaisesRegex(Invalid, 'STEP_A_NOT_RELEASED'):
                    ctrl.begin_step('B')
                self.assertEqual(wire.attempts, 0)
                for step, n, at in [('A', 17, T1), ('B', 18, T2)]:
                    ctrl.begin_step(step)
                    watch.dispatch_step(step, dispatch_adapter=_synthetic_dispatch_adapter(plan, at))
                    self.assertEqual(ctrl.finish_step(step)['issue'], n)
                    self.assertEqual(store.snapshot()['steps']['AB'.index(step)]['phase'], 'RELEASED')
                self.assertEqual(store.snapshot()['status'], 'COMPLETE')
                self.assertEqual(j.status()['counts'], {'GET':24, 'ISSUE_POST':2, 'COMMENT_POST':2})
                self.assertEqual(j.status()['unsettled'], 0)
                self.assertEqual(len(q.requests), 28)
                self.assertEqual(wire.attempts, 28)
                self.assertEqual([len(q.comments[n]) for n in (17,18)], [1,1])
                self.assertTrue(all(not ulc.slot.path(ws, k).exists() for k in ulc.ACTIVE_SLOT_FILES))
                print('EVIDENCE A/B=RELEASED/RELEASED; AUTHORITY=COMPLETE; LOOPBACK_GET=24; LOOPBACK_ISSUE_POST=2; LOOPBACK_COMMENT_POST=2; UNSETTLED=0; SLOT_EMPTY=True', flush=True)

    def test_issue_effect_ack_lost_no_retry(self):
        self.check_uncertain('create')

    def test_result_effect_ack_lost_no_retry(self):
        self.check_uncertain('result')

    def check_uncertain(self, kind):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key, (kind, 'drop')) as (q, port):
            wire = AdmittedLoopbackWire(port, self.cert)
            with fixture_transport(tmp, wire) as (ctrl, watch, plan, store, j, ws):
                if kind == 'create':
                    op = lambda: ctrl.begin_step('A')
                else:
                    ctrl.begin_step('A')
                    watch.dispatch_step('A', dispatch_adapter=_synthetic_dispatch_adapter(plan, T1))
                    op = lambda: ctrl.finish_step('A')
                with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                    op()
                before = len(q.requests)
                self.assertTrue(q.fault_used)
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
                self.assertEqual(store.snapshot()['steps'][1]['phase'], 'NEW')
                self.assertTrue(j.status()['halted'])
                self.assertGreater(j.status()['unsettled'], 0)
                self.assertIn(17, q.issues)
                self.assertEqual(len(q.comments[17]), int(kind == 'result'))
                with self.assertRaises(Invalid): op()
                with self.assertRaises(Invalid): ctrl.begin_step('B')
                self.assertEqual(len(q.requests), before)
                print(f'EVIDENCE {kind.upper()}_EFFECT=1; ACK_LOST; HALT_RECONCILE_REQUIRED; RETRY_AND_B_NETWORK_DELTA=0', flush=True)

    def test_no_permit_no_socket(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key) as (q, port):
            wire = AdmittedLoopbackWire(port, self.cert)
            with fixture_transport(tmp, wire, activate=False) as (ctrl, watch, plan, store, j, ws):
                with self.assertRaises(Invalid): ctrl.begin_step('A')
                self.assertEqual(wire.attempts, 0)
                self.assertEqual(q.requests, [])
                self.assertFalse(any(j.status()['counts'].values()))

    def test_route_and_real_credential_rejected_before_socket(self):
        with tls_queue(self.cert, self.key) as (q, port):
            wire = LoopbackHTTPSWire(port, self.cert)
            for url, method, auth in [('https://example.invalid', 'GET', SYNTHETIC_PAT),
                                      (BASE+'/issues/16', 'GET', SYNTHETIC_PAT),
                                      (BASE, 'DELETE', SYNTHETIC_PAT),
                                      (BASE, 'GET', 'not-the-approved-synthetic-credential')]:
                with self.assertRaises(Invalid):
                    wire.exchange(Request(url, method=method, headers={'Authorization':'Bearer '+auth}))
            self.assertEqual(wire.attempts, 0)
            self.assertEqual(q.requests, [])

    def test_untrusted_certificate_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key) as (q, port):
            wire = AdmittedLoopbackWire(port, self.other_cert)
            with fixture_transport(tmp, wire) as (ctrl, watch, plan, store, j, ws):
                with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'): ctrl.begin_step('A')
                self.assertTrue(j.status()['halted'])
                self.assertEqual(j.status()['unsettled'], 1)
                self.assertEqual(q.requests, [])
                self.assertEqual(wire.attempts, 1)
                with self.assertRaises(Invalid): ctrl.begin_step('A')
                self.assertEqual(wire.attempts, 1)

    def check_bad_reply(self, action, timeout=2.0):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key, ('get', action)) as (q, port):
            wire = AdmittedLoopbackWire(port, self.cert, timeout=timeout)
            with fixture_transport(tmp, wire) as (ctrl, watch, plan, store, j, ws):
                with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'): ctrl.begin_step('A')
                self.assertTrue(j.status()['halted'])
                self.assertEqual(j.status()['unsettled'], 1)
                self.assertEqual(wire.attempts, 1)
                self.assertEqual(len(q.requests), 1)
                with self.assertRaises(Invalid): ctrl.begin_step('A')
                self.assertEqual(wire.attempts, 1)

    def test_redirect_no_follow(self): self.check_bad_reply('redirect')
    def test_oversized_response_rejected(self): self.check_bad_reply('oversize')
    def test_truncated_response_rejected(self): self.check_bad_reply('truncated')
    def test_socket_timeout_no_retry(self): self.check_bad_reply('delay', timeout=.2)

    def test_get_budget_blocks_before_socket(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key) as (q, port):
            wire = AdmittedLoopbackWire(port, self.cert)
            with fixture_transport(tmp, wire) as (ctrl, watch, plan, store, j, ws):
                for _ in range(CAPS['GET']):
                    ctrl.t.request('repo')
                self.assertEqual(len(q.requests), CAPS['GET'])
                self.assertEqual(j.status()['counts']['GET'], CAPS['GET'])
                with self.assertRaisesRegex(Invalid, 'HTTP_BUDGET'):
                    ctrl.t.request('repo')
                self.assertEqual(len(q.requests), CAPS['GET'])
                self.assertEqual(wire.attempts, CAPS['GET'])
                print('EVIDENCE GET_CAP=32; REQUEST_33_BLOCKED_BEFORE_SOCKET', flush=True)

    def test_revoke_after_durable_post_journal_before_socket(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key) as (q, port):
            wire = AdmittedLoopbackWire(port, self.cert)
            with fixture_transport(tmp, wire) as (ctrl, watch, plan, store, j, ws):
                reserve = j.reserve
                def revoke_after_reserve(key, kind, req, now):
                    seq = reserve(key, kind, req, now)
                    if kind == 'create':
                        store.revoke(now)
                    return seq
                with patch.object(j, 'reserve', side_effect=revoke_after_reserve):
                    with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                        ctrl.begin_step('A')
                self.assertEqual(store.snapshot()['status'], 'REVOKED')
                self.assertEqual(len(q.requests), 2)
                self.assertEqual(len(q.issues), 16)
                self.assertTrue(j.status()['halted'])
                self.assertEqual(j.status()['unsettled'], 1)
                self.assertTrue(store.snapshot()['active_reservation']['consumed'])
                with self.assertRaises(Invalid): ctrl.begin_step('A')
                self.assertEqual(wire.attempts, 2)
                print('EVIDENCE REVOKE_AFTER_RESERVATION; POST_SOCKET_DELTA=0; NO_RETRY', flush=True)

    def test_expiry_after_durable_post_journal_before_socket(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key) as (q, port):
            wire = AdmittedLoopbackWire(port, self.cert)
            with fixture_transport(tmp, wire) as (ctrl, watch, plan, store, j, ws):
                reserve = j.reserve
                def expire_after_reserve(key, kind, req, now):
                    seq = reserve(key, kind, req, now)
                    if kind == 'create':
                        ctrl.t.clock = lambda: plan['expires_at']
                    return seq
                with patch.object(j, 'reserve', side_effect=expire_after_reserve):
                    with self.assertRaisesRegex(Invalid, 'HTTP_UNCERTAIN_NO_RETRY'):
                        ctrl.begin_step('A')
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
                self.assertEqual(len(q.requests), 2)
                self.assertEqual(len(q.issues), 16)
                self.assertTrue(j.status()['halted'])

    def test_wrong_journal_request_and_replay_claim_across_wire_instances(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key) as (q, port):
            wire = AdmittedLoopbackWire(port, self.cert)
            with fixture_transport(tmp, wire) as (ctrl, watch, plan, store, j, ws):
                lease = ctrl.t.lease
                req = Request(BASE, method='GET', headers={'Authorization':'Bearer '+SYNTHETIC_PAT})
                seq = j.reserve('TEST:1:REPO','repo',req,T2)
                kwargs = dict(store=store,journal=j,lease=lease,seq=seq,kind='repo',issue=None,page=None,now=T2)
                bad_req = Request(route('inventory',page=1)[1],method='GET',headers={'Authorization':'Bearer '+SYNTHETIC_PAT})
                with self.assertRaisesRegex(Invalid,'WIRE_JOURNAL_ATTEMPT_MISMATCH'):
                    wire.exchange_reserved(bad_req, **dict(kwargs,kind='inventory',page=1))
                self.assertEqual(wire.attempts, 0)
                wire.exchange_reserved(req,**kwargs)
                self.assertEqual(wire.attempts, 1)
                # Simulate lost application control before journal settlement; new
                # wire cannot replay even though the exact attempt remains RESERVED.
                other = AdmittedLoopbackWire(port,self.cert)
                other.bind(store,j,lease,SYNTHETIC_PAT)
                with self.assertRaisesRegex(Invalid,'WIRE_ATTEMPT_ALREADY_USED'):
                    other.exchange_reserved(req,**kwargs)
                self.assertEqual(other.attempts,0)
                self.assertEqual(len(q.requests),1)
                self.assertEqual(j.status()['unsettled'],1)

    def test_unbound_and_wrong_credential_native(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert,self.key) as (q,port):
            wire = AdmittedLoopbackWire(port,self.cert)
            with fixture_transport(tmp,wire) as (ctrl,watch,plan,store,j,ws):
                other = AdmittedLoopbackWire(port,self.cert)
                with self.assertRaisesRegex(Invalid,'FIXTURE_CREDENTIAL_ONLY'):
                    other.bind(store,j,ctrl.t.lease,'github_pat_'+'B'*40)
                self.assertEqual(other.attempts,0)
                req = Request(BASE,method='GET',headers={'Authorization':'Bearer '+SYNTHETIC_PAT})
                with self.assertRaisesRegex(Invalid,'WIRE_BINDING_MISMATCH'):
                    other.exchange_reserved(req,store=store,journal=j,lease=ctrl.t.lease,seq=1,kind='repo',issue=None,page=None,now=T2)
                self.assertEqual(len(q.requests),0)

    def test_native_type_gate_still_rejects_loopback(self):
        with tempfile.TemporaryDirectory() as tmp, tls_queue(self.cert, self.key) as (q, port):
            ws, plan, manifest, store, _, _, _, _ = _setup_session(tmp, activate=True)
            j = AttemptJournal(Path(tmp) / 'http.db', digest(plan), plan['expires_at'], create=True)
            wire = LoopbackHTTPSWire(port, self.cert)
            with ulc.LiveRoleLease(ws / LOCKS[0], 'controller', manifest['session_id'], manifest['authority_db_uuid'], store=store) as cl:
                with self.assertRaisesRegex(Invalid, 'TEST_DOUBLE_WIRE_ONLY'):
                    ulc.UnifiedMeteredTransport(store, j, wire, SYNTHETIC_PAT, cl, clock=lambda:T2)
            self.assertEqual(wire.attempts, 0)
            self.assertEqual(q.requests, [])

if __name__ == '__main__':
    unittest.main()
