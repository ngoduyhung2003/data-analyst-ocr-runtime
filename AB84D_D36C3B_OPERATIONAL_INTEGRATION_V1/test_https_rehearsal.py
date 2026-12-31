import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from live_boundary_contract import AttemptJournal
from https_rehearsal import MeteredHTTPSRead
from plan_protocol import Invalid
from live_read_preflight import BASE, MAX_BYTES

NOW='2020-01-01T00:00:00Z'
END='2020-01-01T01:00:00Z'
TOKEN='github_pat_'+'X'*30 # deliberately fake
REPO={'id':1476547815,'full_name':BASE.split('/repos/',1)[1],'private':True}

class Response:
    def __init__(self,data=REPO,status=200,headers=None,raw=None):
        self.status=status; self.headers=headers or {}; self.raw=raw if raw is not None else json.dumps(data).encode()
    def getheader(self,k):return self.headers.get(k)
    def read(self,n):return self.raw[:n]

class FakeConnection:
    def __init__(self, response): self.response=response; self.calls=[]; self.closed=False
    def request(self,method,target,headers):self.calls.append((method,target,headers))
    def getresponse(self):
        if isinstance(self.response,BaseException):raise self.response
        return self.response
    def close(self):self.closed=True

class HTTPSRehearsalTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup)
        self.j=AttemptJournal(Path(d.name)/'journal.db','a'*64,END,create=True)
        self.no_network=patch('http.client.HTTPSConnection',side_effect=AssertionError('network forbidden'))
        self.no_network.start();self.addCleanup(self.no_network.stop)
    def wire(self,response,clock=lambda:NOW):
        self.conn=FakeConnection(response);self.factory_calls=[]
        def factory(host,**kw):
            self.factory_calls.append((host,kw));return self.conn
        return MeteredHTTPSRead(self.j,TOKEN,connection_factory=factory,clock=clock)
    def rejected(self,res,kind='repo',**kw):
        w=self.wire(res)
        with self.assertRaisesRegex(Invalid,'HTTPS_UNCERTAIN_NO_RETRY'):w.read('R:1',kind,**kw)
        self.assertTrue(self.conn.closed);self.assertTrue(self.j.status()['halted']);self.assertEqual(self.j.status()['unsettled'],1)
        with self.assertRaises(Invalid):w.read('R:2',kind,**kw)
        self.assertEqual(len(self.conn.calls),1)
    def test_real_connection_contract(self):
        w=self.wire(Response());self.assertEqual(w.read('R:1','repo'),REPO)
        host,kw=self.factory_calls[0];self.assertEqual((host,kw['port'],kw['timeout']),('api.github.com',443,12));self.assertTrue(kw['context'].check_hostname)
        self.assertEqual(self.conn.calls[0][0:2],('GET','/repos/'+REPO['full_name']));self.assertTrue(self.conn.closed)
        self.assertEqual(self.j.status()['counts']['GET'],1)
    def test_write_disabled(self):
        w=self.wire(Response())
        for k,kw in [('create',{}),('result',{'issue':17})]:
            with self.assertRaisesRegex(Invalid,'LIVE_WRITE_DISABLED'):w.read('R:1',k,**kw)
        self.assertEqual(self.factory_calls,[]);self.assertEqual(sum(self.j.status()['counts'].values()),0)
    def test_redirect(self):self.rejected(Response(status=302))
    def test_rate_limit(self):self.rejected(Response(status=429))
    def test_timeout(self):self.rejected(TimeoutError())
    def test_invalid_json(self):self.rejected(Response(raw=b'{'))
    def test_duplicate_json_key(self):self.rejected(Response(raw=b'{"id":1,"id":2}'))
    def test_oversize(self):self.rejected(Response(raw=b'x'*(MAX_BYTES+1)))
    def test_wrong_repo(self):self.rejected(Response(data={**REPO,'private':False}))
    def test_pagination(self):self.rejected(Response(headers={'Link':'next'}))
    def test_encoding(self):self.rejected(Response(headers={'Content-Encoding':'gzip'}))
    def test_bad_comment(self):self.rejected(Response(data=[{'id':1,'issue_url':'wrong','body':'x'}]),'comments',issue=17,page=1)
    def test_expired_before_socket(self):
        times=iter([NOW,'2020-01-01T00:59:50Z']);w=self.wire(Response(),lambda:next(times))
        with self.assertRaisesRegex(Invalid,'HTTPS_UNCERTAIN_NO_RETRY'):w.read('R:1','repo')
        self.assertEqual(self.factory_calls,[]);self.assertEqual(self.j.status()['counts']['GET'],1)
    def test_reserved_request_prevents_other_socket(self):
        from urllib.request import Request
        self.j.reserve('R:0','repo',Request(BASE),NOW);w=self.wire(Response())
        with self.assertRaises(Invalid):w.read('R:1','repo')
        self.assertEqual(self.factory_calls,[])
if __name__=='__main__':unittest.main()
