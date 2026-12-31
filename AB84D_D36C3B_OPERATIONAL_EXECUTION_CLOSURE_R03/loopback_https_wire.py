"""Test-only TLS wire for R03 rehearsal. NO production entrypoint.

Logical GitHub URLs are checked against R03 routes but are NEVER connected to.
The only socket destination is numeric IPv4 loopback. No real credential is
accepted or forwarded. The returned logical URL is a fixture mapping, not
proof of a remote server identity. This module is not a LIVE adapter.
"""
import hashlib
import http.client
import re
import ssl
from pathlib import Path
from urllib.parse import urlsplit

from live_boundary_contract import route
from live_read_preflight import BASE, MAX_BYTES
from plan_protocol import need

# Same literal synthetic credential used by the existing R03 tests.
SYNTHETIC_PAT = 'github_pat_' + 'A' * 40
FIXTURE_HEADER = 'ab84d-loopback-rehearsal-only'


def logical_route(req):
    method, url = req.get_method(), req.full_url
    need(url.startswith(BASE), 'LOOPBACK_LOGICAL_SCOPE')
    suffix = url[len(BASE):]
    if suffix == '':
        expected = route('repo')
    elif suffix == '/issues':
        expected = route('create')
    elif (m := re.fullmatch(r'/issues\?state=all&sort=created&direction=desc&per_page=100&page=([1-4])', suffix)):
        expected = route('inventory', page=int(m[1]))
    elif (m := re.fullmatch(r'/issues/([0-9]{1,10})', suffix)):
        expected = route('issue', issue=int(m[1]))
    elif (m := re.fullmatch(r'/issues/([0-9]{1,10})/comments', suffix)):
        expected = route('result', issue=int(m[1]))
    elif (m := re.fullmatch(r'/issues/([0-9]{1,10})/comments\?per_page=100&page=([1-4])', suffix)):
        expected = route('comments', issue=int(m[1]), page=int(m[2]))
    else:
        need(False, 'LOOPBACK_LOGICAL_SCOPE')
    need((method, url) == expected, 'LOOPBACK_LOGICAL_SCOPE')
    return urlsplit(url)


class LoopbackHTTPSWire:
    def __init__(self, port, certificate, *, timeout=2.0):
        need(type(port) is int and 1 <= port <= 65535, 'LOOPBACK_PORT')
        need(type(timeout) in (int, float) and 0 < timeout <= 5, 'LOOPBACK_TIMEOUT')
        pem = Path(certificate).read_text(encoding='ascii')
        self._fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).digest()
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self._context.minimum_version = ssl.TLSVersion.TLSv1_2
        self._context.load_verify_locations(cadata=pem)
        self._port = port
        self._timeout = timeout
        self.attempts = 0

    def exchange(self, req):
        u = logical_route(req)
        method = req.get_method()
        need(req.get_header('Authorization') == 'Bearer ' + SYNTHETIC_PAT, 'FIXTURE_CREDENTIAL_ONLY')
        data = req.data
        need((method == 'GET' and data is None) or
             (method == 'POST' and type(data) is bytes and len(data) <= 16384), 'LOOPBACK_BODY_SCOPE')
        # Never forward the request's Authorization or any caller-controlled header.
        headers = {'X-AB84D-Fixture': FIXTURE_HEADER, 'Accept-Encoding': 'identity',
                   'Connection': 'close', 'Accept': 'application/json'}
        if method == 'POST':
            headers['Content-Type'] = 'application/json'
        conn = http.client.HTTPSConnection('127.0.0.1', self._port,
                                           timeout=self._timeout, context=self._context)
        try:
            self.attempts += 1
            conn.connect()
            need(conn.sock.getpeername()[0] == '127.0.0.1', 'LOOPBACK_PEER')
            need(hashlib.sha256(conn.sock.getpeercert(binary_form=True)).digest() == self._fingerprint,
                 'LOOPBACK_CERT_PIN')
            target = u.path + ('?' + u.query if u.query else '')
            conn.request(method, target, body=data, headers=headers)
            with conn.getresponse() as response:
                need(response.status == (200 if method == 'GET' else 201), 'LOOPBACK_HTTP_STATUS')
                need(not response.getheader('Location'), 'LOOPBACK_REDIRECT')
                need(not response.getheader('Transfer-Encoding'), 'LOOPBACK_TRANSFER_ENCODING')
                need((response.getheader('Content-Encoding') or 'identity').lower() == 'identity', 'LOOPBACK_ENCODING')
                lengths = response.headers.get_all('Content-Length') or []
                need(len(lengths) == 1 and re.fullmatch(r'[0-9]{1,10}', lengths[0]) is not None, 'LOOPBACK_LENGTH')
                size = int(lengths[0])
                need(size <= MAX_BYTES, 'LOOPBACK_RESPONSE_LIMIT')
                raw = response.read(size + 1)
                need(len(raw) == size, 'LOOPBACK_TRUNCATED')
                return response.status, req.full_url, raw, response.getheader('Link') or ''
        finally:
            conn.close()
