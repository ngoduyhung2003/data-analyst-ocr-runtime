"""AB84D D3.6c3b — Operational HTTPS Transport Integration.

Single operational HTTPS adapter for the pinned GitHub repository, integrated
exclusively through `UnifiedMeteredTransport`.
Reuses TLS validation, exact route allowlist (`live_boundary_contract.route`),
durable `AttemptJournal`, once-only POST reservation, mandatory receipt and
readback, `LiveRoleLease`, expiry/revocation/anchor, and HALT semantics.

Production activation remains DISABLED until:
1. Platform Host Attestation is verified.
2. Runtime Cutover is verified.
3. Independent Owner LIVE Approval is verified.
"""

from __future__ import annotations

import http.client
import re
import ssl
from dataclasses import dataclass
from urllib.parse import urlsplit

from live_boundary_contract import CAPS, route
from live_read_preflight import BASE, MAX_BYTES, strict_json
from loopback_https_wire import SYNTHETIC_PAT
from plan_protocol import Invalid, digest, need, timestamp

PINNED_HOST = 'api.github.com'
PINNED_PORT = 443
PINNED_SCHEME = 'https'
LIVE_BOUNDED_MODE = 'LIVE_BOUNDED'


@dataclass(frozen=True)
class ProductionActivationGate:
    """Explicit prerequisite gate for LIVE operational activation.
    All three prerequisites must be True; otherwise fail-closed with
    PRODUCTION_ACTIVATION_DISABLED.
    """
    platform_host_attestation_verified: bool = False
    runtime_cutover_verified: bool = False
    owner_live_approval_verified: bool = False

    def verify_all_satisfied(self) -> None:
        need(
            self.platform_host_attestation_verified is True,
            'PRODUCTION_ACTIVATION_DISABLED:PLATFORM_HOST_ATTESTATION_UNVERIFIED',
        )
        need(
            self.runtime_cutover_verified is True,
            'PRODUCTION_ACTIVATION_DISABLED:RUNTIME_CUTOVER_UNVERIFIED',
        )
        need(
            self.owner_live_approval_verified is True,
            'PRODUCTION_ACTIVATION_DISABLED:OWNER_LIVE_APPROVAL_REQUIRED',
        )


def validate_operational_route(req) -> tuple[str, str]:
    """Enforce pinned host, scheme, repository BASE, and exact route allowlist."""
    method, url = req.get_method(), req.full_url
    u = urlsplit(url)
    need(
        u.scheme == PINNED_SCHEME
        and u.netloc == PINNED_HOST
        and not u.fragment
        and url.startswith(BASE),
        'OPERATIONAL_ROUTE_OUT_OF_SCOPE',
    )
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
        raise Invalid('OPERATIONAL_ROUTE_OUT_OF_SCOPE')
    need((method, url) == expected, 'OPERATIONAL_ROUTE_MISMATCH')
    target = u.path + ('?' + u.query if u.query else '')
    return method, target


class OperationalHTTPSWire:
    """Operational HTTPS adapter for api.github.com (pinned repository only).
    Cannot change host, port, repository, or endpoint.
    Cannot accept synthetic rehearsal PAT or rehearsal permit.
    Cannot open any network socket unless ProductionActivationGate is satisfied.
    """

    def __init__(
        self,
        *,
        timeout: float = 10.0,
        activation_gate: ProductionActivationGate | None = None,
        cafile: str | None = None,
    ):
        need(type(timeout) in (int, float) and 0 < timeout <= 30.0, 'OPERATIONAL_TIMEOUT_INVALID')
        if activation_gate is not None:
            need(isinstance(activation_gate, ProductionActivationGate), 'ACTIVATION_GATE_INVALID')
        self._timeout = float(timeout)
        self._activation_gate = activation_gate or ProductionActivationGate()
        self._context = ssl.create_default_context(cafile=cafile)
        self._context.minimum_version = ssl.TLSVersion.TLSv1_2
        self._context.verify_mode = ssl.CERT_REQUIRED
        self._context.check_hostname = True
        self._binding = None
        self._token = None
        self.attempts = 0

    def bind(self, store, journal, lease, token: str) -> None:
        need(type(token) is str and re.fullmatch(r'github_pat_[A-Za-z0-9_]{20,500}', token), 'TOKEN_FORMAT')
        need(token != SYNTHETIC_PAT, 'SYNTHETIC_CREDENTIAL_FORBIDDEN_IN_OPERATIONAL')
        need(self._binding is None, 'WIRE_ALREADY_BOUND')
        self._binding = (store, journal, lease)
        self._token = token

    def exchange_reserved(self, req, *, store, journal, lease, seq, kind, issue, page, now):
        need(
            self._binding is not None
            and all(a is b for a, b in zip(self._binding, (store, journal, lease))),
            'WIRE_BINDING_MISMATCH',
        )
        need(type(seq) is int and seq > 0, 'WIRE_ATTEMPT_INVALID')
        need((req.get_method(), req.full_url) == route(kind, issue, page), 'WIRE_ROUTE_MISMATCH')
        method, target = validate_operational_route(req)
        need(self._token is not None and self._token != SYNTHETIC_PAT, 'SYNTHETIC_CREDENTIAL_FORBIDDEN_IN_OPERATIONAL')
        need(req.get_header('Authorization') == 'Bearer ' + self._token, 'OPERATIONAL_CREDENTIAL_MISMATCH')
        lease.verify(expected_role='controller', expected_store=store)

        # Recheck active LIVE permit, clock, independent anchor, and consumed POST reservation.
        with store.tx() as c:
            s = store._require_active(c, now)
            p = s['permit']
            need(
                p['mode'] == LIVE_BOUNDED_MODE and p['live_authorized'] is True,
                'REHEARSAL_PERMIT_FORBIDDEN_IN_OPERATIONAL',
            )
            need(store.anchor is not None, 'LIVE_ANCHOR_REQUIRED')
            need(s['journal_path'] == str(journal.path.resolve()), 'WIRE_JOURNAL_MISMATCH')
            if method == 'POST':
                res = s['active_reservation']
                phase = 'ISSUE_RESERVED' if kind == 'create' else 'RESULT_POST_RESERVED'
                bucket = 'ISSUE_POST' if kind == 'create' else 'COMMENT_POST'
                need(
                    type(res) is dict
                    and res.get('kind') == ('ISSUE_POST' if kind == 'create' else 'RESULT_POST')
                    and res.get('consumed') is True
                    and res.get('receipt_sha256') is None,
                    'WIRE_POST_RESERVATION',
                )
                step = res.get('step')
                need(step in ('A', 'B') and s['steps']['AB'.index(step)]['phase'] == phase, 'WIRE_POST_PHASE')
                need(
                    res.get('target_issue') == issue
                    and res.get('body_sha256') == digest(strict_json(req.data)),
                    'WIRE_POST_BINDING',
                )
                need(step != 'B' or s['steps'][0]['phase'] == 'RELEASED', 'STEP_A_NOT_RELEASED')
            else:
                bucket = 'GET'
            store._save(c, s)

        # Verify durable AttemptJournal state, budget, and activation gate BEFORE socket send.
        h = digest({'method': method, 'url': req.full_url, 'body': req.data.hex() if req.data else None})
        with journal.tx() as c:
            _, _, halted, clock = journal._check(c)
            need(not halted and clock is not None and timestamp(now) >= timestamp(clock), 'WIRE_JOURNAL_HALTED_OR_CLOCK')
            pending = c.execute(
                "SELECT seq,bucket,request_hash,state,response_hash FROM attempts WHERE state!='CONFIRMED'"
            ).fetchall()
            need(pending == [(seq, bucket, h, 'RESERVED', None)], 'WIRE_JOURNAL_ATTEMPT_MISMATCH')
            need(c.execute('SELECT count(*) FROM attempts WHERE bucket=?', (bucket,)).fetchone()[0] <= CAPS[bucket], 'WIRE_BUDGET')

            # Production activation gate MUST be satisfied before durable socket claim or connect.
            self._activation_gate.verify_all_satisfied()

            c.execute('CREATE TABLE IF NOT EXISTS operational_wire_claims (seq INTEGER PRIMARY KEY)')
            need(
                c.execute('SELECT count(*) FROM operational_wire_claims WHERE seq=?', (seq,)).fetchone()[0] == 0,
                'WIRE_ATTEMPT_ALREADY_USED',
            )
            c.execute('INSERT INTO operational_wire_claims(seq) VALUES (?)', (seq,))

        return self._send_https(method, target, req)

    def _send_https(self, method: str, target: str, req):
        """Real TLS 1.2+ HTTPS exchange to pinned api.github.com:443.
        Never follows redirects; enforces strict response size and status bounds.
        """
        data = req.data
        need(
            (method == 'GET' and data is None)
            or (method == 'POST' and type(data) is bytes and len(data) <= 16384),
            'OPERATIONAL_BODY_SCOPE',
        )
        headers = {
            'Authorization': 'Bearer ' + self._token,
            'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28',
            'User-Agent': 'ab84d-unified-candidate/1.0',
            'Accept-Encoding': 'identity',
            'Connection': 'close',
        }
        if method == 'POST':
            headers['Content-Type'] = 'application/json'

        conn = http.client.HTTPSConnection(
            PINNED_HOST,
            PINNED_PORT,
            timeout=self._timeout,
            context=self._context,
        )
        try:
            self.attempts += 1
            conn.request(method, target, body=data, headers=headers)
            with conn.getresponse() as response:
                need(not response.getheader('Location'), 'OPERATIONAL_REDIRECT_FORBIDDEN')
                need(response.status == (200 if method == 'GET' else 201), 'OPERATIONAL_HTTP_STATUS')
                need((response.getheader('Content-Encoding') or 'identity').lower() == 'identity', 'OPERATIONAL_ENCODING')
                raw = response.read(MAX_BYTES + 1)
                need(len(raw) <= MAX_BYTES, 'OPERATIONAL_RESPONSE_LIMIT')
                return response.status, req.full_url, raw, response.getheader('Link') or ''
        finally:
            conn.close()
