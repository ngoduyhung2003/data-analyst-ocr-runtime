"""Native non-LIVE transport candidate. No real host or PAT access.
The underlying TLS wire is restricted to loopback and synthetic credential.
Cooperative boundary, not protection against malicious same-process Python.
"""
from loopback_https_wire import LoopbackHTTPSWire, SYNTHETIC_PAT, logical_route
from plan_protocol import need, digest, timestamp
from live_boundary_contract import route, CAPS
from live_read_preflight import strict_json

class AdmittedLoopbackWire:
    def __init__(self, port, certificate, *, timeout=2.0):
        self._wire = LoopbackHTTPSWire(port, certificate, timeout=timeout)
        self._binding = None

    @property
    def attempts(self):
        return self._wire.attempts

    def bind(self, store, journal, lease, token):
        need(token == SYNTHETIC_PAT, 'FIXTURE_CREDENTIAL_ONLY')
        need(self._binding is None, 'WIRE_ALREADY_BOUND')
        self._binding = (store, journal, lease)

    def exchange_reserved(self, req, *, store, journal, lease, seq, kind, issue, page, now):
        need(self._binding is not None and all(a is b for a,b in zip(self._binding,(store,journal,lease))), 'WIRE_BINDING_MISMATCH')
        need(type(seq) is int and seq > 0, 'WIRE_ATTEMPT_INVALID')
        need((req.get_method(),req.full_url) == route(kind,issue,page), 'WIRE_ROUTE_MISMATCH')
        logical_route(req)
        need(req.get_header('Authorization') == 'Bearer ' + SYNTHETIC_PAT, 'FIXTURE_CREDENTIAL_ONLY')
        lease.verify(expected_role='controller', expected_store=store)
        # Recheck the active permit, clock and anchor AFTER durable journal reservation.
        with store.tx() as c:
            s = store._require_active(c, now)
            p = s['permit']
            need(p['mode'] == 'REHEARSAL_BOUNDED_ONLY' and p['live_authorized'] is False, 'NATIVE_LIVE_DISABLED')
            need(store.anchor is not None, 'FIXTURE_ANCHOR_REQUIRED')
            need(s['journal_path'] == str(journal.path.resolve()), 'WIRE_JOURNAL_MISMATCH')
            if req.get_method() == 'POST':
                res = s['active_reservation']
                phase = 'ISSUE_RESERVED' if kind == 'create' else 'RESULT_POST_RESERVED'
                bucket = 'ISSUE_POST' if kind == 'create' else 'COMMENT_POST'
                need(type(res) is dict and res.get('kind') == ('ISSUE_POST' if kind == 'create' else 'RESULT_POST') and res.get('consumed') is True and res.get('receipt_sha256') is None, 'WIRE_POST_RESERVATION')
                step = res.get('step')
                need(step in ('A','B') and s['steps']['AB'.index(step)]['phase'] == phase, 'WIRE_POST_PHASE')
                need(res.get('target_issue') == issue and res.get('body_sha256') == digest(strict_json(req.data)), 'WIRE_POST_BINDING')
                need(step != 'B' or s['steps'][0]['phase'] == 'RELEASED', 'STEP_A_NOT_RELEASED')
            else:
                bucket = 'GET'
            store._save(c,s)
        h = digest({'method':req.get_method(),'url':req.full_url,'body':req.data.hex() if req.data else None})
        with journal.tx() as c:
            _,_,halted,clock = journal._check(c)
            need(not halted and clock is not None and timestamp(now) >= timestamp(clock), 'WIRE_JOURNAL_HALTED_OR_CLOCK')
            pending = c.execute("SELECT seq,bucket,request_hash,state,response_hash FROM attempts WHERE state!='CONFIRMED'").fetchall()
            need(pending == [(seq,bucket,h,'RESERVED',None)], 'WIRE_JOURNAL_ATTEMPT_MISMATCH')
            need(c.execute('SELECT count(*) FROM attempts WHERE bucket=?',(bucket,)).fetchone()[0] <= CAPS[bucket], 'WIRE_BUDGET')
            # Durable, once-only socket admission. A crash after this commit
            # leaves the existing attempt RESERVED; never remove/reuse a claim.
            c.execute('CREATE TABLE IF NOT EXISTS native_wire_claims (seq INTEGER PRIMARY KEY)')
            need(c.execute('SELECT count(*) FROM native_wire_claims WHERE seq=?',(seq,)).fetchone()[0] == 0, 'WIRE_ATTEMPT_ALREADY_USED')
            c.execute('INSERT INTO native_wire_claims(seq) VALUES (?)',(seq,))
        return self._wire.exchange(req)
