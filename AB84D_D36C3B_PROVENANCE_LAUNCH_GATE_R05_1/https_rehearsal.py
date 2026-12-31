"""Metered HTTPS read-only rehearsal. No live POST, no Agent invocation.
A later independently authorized controller must own any write integration.
Not an executable CLI; tests inject a fake connection, never read credentials.
"""
import datetime as dt
import http.client
import re
import ssl
from urllib.parse import urlsplit
from urllib.request import Request
from plan_protocol import Invalid, need, digest, timestamp
from live_boundary_contract import AttemptJournal, route
from live_read_preflight import BASE, strict_json, MAX_BYTES
from github_publisher import Publisher


def utc_text():
    return dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


class MeteredHTTPSRead:
    """A real TLS transport through the existing attempt journal.
    Read only by construction. No redirects, proxies, retries or token output.
    Authorization is limited to the caller's separately approved read preflight.
    Does not issue/validate an Owner LIVE permit or enable the historical runner.
    """
    def __init__(self, journal, token, *, connection_factory=None, clock=None):
        need(type(journal) is AttemptJournal, 'JOURNAL_TYPE')
        need(type(token) is str and re.fullmatch(r'github_pat_[A-Za-z0-9_]{20,500}', token) is not None, 'TOKEN_FORMAT')
        self._j = journal
        self._token = token
        self._factory = connection_factory or http.client.HTTPSConnection
        self._clock = clock or utc_text

    def read(self, key, kind, *, issue=None, page=None):
        method, url = route(kind, issue, page)
        need(method == 'GET', 'LIVE_WRITE_DISABLED')
        # route() itself fixes scheme, authority, repository and issue/page ranges.
        u = urlsplit(url)
        need(u.scheme == 'https' and u.netloc == 'api.github.com' and not u.fragment, 'HTTPS_SCOPE')
        req = Request(url, method='GET')
        seq = self._j.reserve(key, kind, req, self._clock())
        conn = None
        try:
            # Reserve before opening a socket. Recheck expiry after commit.
            need(timestamp(self._clock()) + dt.timedelta(seconds=30) < timestamp(self._j.expiry), 'TIME_MARGIN')
            conn = self._factory('api.github.com', port=443, timeout=12, context=ssl.create_default_context())
            target = u.path + ('?' + u.query if u.query else '')
            conn.request('GET', target, headers={
                'Authorization': 'Bearer ' + self._token,
                'Accept': 'application/vnd.github+json',
                'X-GitHub-Api-Version': '2022-11-28',
                'User-Agent': 'ab84d-metered-https-rehearsal/1.0',
                'Connection': 'close',
                'Accept-Encoding': 'identity',
            })
            res = conn.getresponse()
            # http.client does not follow redirects, retry requests, or use proxies.
            need(type(res.status) is int and res.status == 200, 'HTTP_STATUS')
            need(not res.getheader('Link'), 'PAGINATION_REQUIRES_REVIEW')
            need((res.getheader('Content-Encoding') or 'identity').lower() == 'identity', 'HTTP_ENCODING')
            raw = res.read(MAX_BYTES+1)
            data = strict_json(raw)
            if kind == 'repo':
                need(type(data) is dict and data.get('id') == 1476547815 and data.get('full_name') == BASE.split('/repos/',1)[1] and data.get('private') is True, 'REPO_IDENTITY')
            elif kind == 'inventory':
                need(type(data) is list and len(data) <= 100, 'INVENTORY_SIZE')
                ids = [Publisher._identity(x) for x in data]
                need(len({x[0] for x in ids}) == len(ids) and len({x[1] for x in ids}) == len(ids), 'DUPLICATE_ISSUE')
            elif kind == 'issue':
                n, _ = Publisher._identity(data)
                need(n == issue, 'ISSUE_SCOPE')
            elif kind == 'comments':
                need(type(data) is list and len(data) <= 100, 'COMMENT_SIZE')
                ids = []
                for c in data:
                    need(type(c) is dict and type(c.get('id')) is int and c['id'] > 0 and c.get('issue_url') == BASE+'/issues/'+str(issue) and type(c.get('body')) is str, 'COMMENT_IDENTITY')
                    ids.append(c['id'])
                need(len(set(ids)) == len(ids), 'DUPLICATE_COMMENT')
            else:
                raise Invalid('READ_ROUTE')
            conn.close()
            conn = None
            self._j.settle(seq, digest({'status':200,'data':data,'link':''}))
            return data
        except BaseException:
            # Any reserved request without complete validation remains consumed.
            try:
                self._j.settle(seq)
            except Exception:
                pass
            raise Invalid('HTTPS_UNCERTAIN_NO_RETRY') from None
        finally:
            if conn is not None:
                try: conn.close()
                except Exception: pass
