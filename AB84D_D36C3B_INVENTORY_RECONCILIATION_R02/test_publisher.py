import copy, tempfile, unittest
from pathlib import Path
from datetime import timedelta
from github_publisher import Publisher, ScriptedTransport, Reply, BASE, REPO_URL, page_url, payload, MAX_PAGES
from plan_protocol import Invalid, timestamp
from safety_guard import Guard, READ_CAP, clock_text
from decision_engine import LOGIN
from test_decision import inputs, NOW
from integration_core import IntegrationCore, MockBackend

class PublisherTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup); self.path=Path(t.name)/'ledger.db'
        self.p,self.r,_=inputs(); self.g=Guard.initialize(self.path,self.p,self.r,NOW)
    def row(self,n=101,i=501,step='A',**kw):
        return {'number':n,'id':i,'repository_url':REPO_URL,'url':BASE+'/'+str(n),'state':'open',
                **payload(self.p,step),'user':{'login':LOGIN},'comments':0,'created_at':clock_text(NOW),**kw}
    def script(self,inventory=None,post=None,readback=None):
        return [('GET',page_url(1),Reply(200,[] if inventory is None else inventory)),
                ('POST',BASE,Reply(201,self.row()) if post is None else post),
                ('GET',BASE+'/101',Reply(200,self.row()) if readback is None else readback)]
    def run_pub(self,script,step='A',now=NOW,slot=True):
        self.t=ScriptedTransport(script); self.pub=Publisher(self.g,self.t)
        q=self.pub.publish(step,now,slot_empty=slot);self.assertIs(q['live_authorized'],False);return q
    def halted(self,script,posts=0,**kw):
        q=self.run_pub(script,**kw);self.assertEqual(q['status'],'HALT',q)
        self.assertEqual(sum(c[0]=='POST' for c in self.t.calls),posts)
        before=list(self.t.calls);self.assertEqual(self.pub.publish(kw.get('step','A'),kw.get('now',NOW),slot_empty=True)['status'],'HALT'); self.assertEqual(before,self.t.calls)
        self.assertEqual(self.g.budget()['issue'],posts)
        return q
    def test_happy(self):
        q=self.run_pub(self.script());self.assertEqual(q['status'],'CONFIRMED');self.assertEqual(q['proof']['issue_id'],501)
        self.assertEqual(self.g.budget()['reads'],2);self.assertEqual(self.g.budget()['issue'],1);self.assertIsNone(self.g.inspect()['pending'])
        self.assertEqual(self.g.inspect()['snapshot']['steps'][0]['phase'],'IN_FLIGHT')
        self.assertNotIn('```agent-bridge-task',self.t.calls[1][2]['body'])
    def test_page_two(self):
        old=self.row(10,50,title='old',body=None,state='closed')
        s=self.script();s[0]=('GET',page_url(1),Reply(200,[old],f'<{page_url(2)}>; rel="next", <{page_url(2)}>; rel="last"'))
        s.insert(1,('GET',page_url(2),Reply(200,[self.row(9,49,title='old2',body=None)],f'<{page_url(1)}>; rel="prev"')))
        self.assertEqual(self.run_pub(s)['status'],'CONFIRMED');self.assertEqual(self.g.budget()['reads'],3)
    def test_future_B_already_exists(self): self.halted(self.script([self.row(step='B')]))
    def test_truncated_continuation(self):
        self.halted([('GET',page_url(1),Reply(200,[self.row(10,50,title='old',body=None)],f'<{page_url(2)}>; rel="next", <{page_url(3)}>; rel="last"')),('GET',page_url(2),Reply(200,[self.row(9,49,title='old2',body=None)]))])
    def test_empty_continuation(self):
        self.halted([('GET',page_url(1),Reply(200,[self.row(10,50,title='old',body=None)],f'<{page_url(2)}>; rel="next"')),('GET',page_url(2),Reply(200,[]))])
    def test_duplicate_closed(self): self.halted(self.script([self.row(state='closed')]))
    def test_duplicate_nonce_only(self): self.halted(self.script([self.row(title='other',body=self.p['steps'][0]['nonce'])]))
    def test_duplicate_title_only(self): self.halted(self.script([self.row(body=None)]))
    def test_duplicate_pr(self): self.halted(self.script([self.row(pull_request={})]))
    def test_duplicate_later_page(self):
        s=[('GET',page_url(1),Reply(200,[self.row(10,50,title='old',body=None)],f'<{page_url(2)}>; rel="next"')),('GET',page_url(2),Reply(200,[self.row()]))];self.halted(s)
    def test_duplicate_inventory_id(self):
        row=self.row(title='old',body=None);self.halted(self.script([row,row]))
    def test_bad_inventory_repo(self): self.halted(self.script([self.row(repository_url='https://example.invalid')]))
    def test_bad_inventory_shape(self): self.halted([('GET',page_url(1),Reply(200,{}))])
    def test_get_403(self): self.halted([('GET',page_url(1),Reply(403,{}))]);self.assertEqual(self.g.budget()['reads'],1)
    def test_get_timeout(self): self.halted([('GET',page_url(1),TimeoutError())]);self.assertEqual(self.g.budget()['reads'],1)
    def test_external_link(self): self.halted([('GET',page_url(1),Reply(200,[], '<https://evil.invalid/>; rel="next"'))])
    def test_link_loop(self): self.halted([('GET',page_url(1),Reply(200,[self.row(title='old',body=None)],f'<{page_url(1)}>; rel="next"'))])
    def test_link_skips(self): self.halted([('GET',page_url(1),Reply(200,[self.row(title='old',body=None)],f'<{page_url(3)}>; rel="next"'))])
    def test_page_cap(self): self.halted([('GET',page_url(1),Reply(200,[],f'<{page_url(MAX_PAGES+1)}>; rel="last"'))])
    def test_incomplete_link(self): self.halted([('GET',page_url(1),Reply(200,[],f'<{page_url(2)}>; rel="last"'))])
    def test_malformed_link(self): self.halted([('GET',page_url(1),Reply(200,[], 'nonsense'))])
    def test_post_timeout(self): self.halted(self.script(post=TimeoutError()),1);self.assertIsNotNone(self.g.inspect()['pending'])
    def test_post_empty(self): self.halted(self.script(post=Reply(201,None)),1)
    def test_post_403(self): self.halted(self.script(post=Reply(403,{})),1)
    def test_post_429(self): self.halted(self.script(post=Reply(429,{})),1)
    def test_post_200(self): self.halted(self.script(post=Reply(200,self.row())),1)
    def test_wrong_ack_author(self): self.halted(self.script(post=Reply(201,self.row(user={'login':'other'}))),1)
    def test_wrong_ack_body(self): self.halted(self.script(post=Reply(201,self.row(body='other'))),1)
    def test_wrong_ack_pr(self): self.halted(self.script(post=Reply(201,self.row(pull_request={}))),1)
    def test_wrong_ack_timestamp(self): self.halted(self.script(post=Reply(201,self.row(created_at='2030-01-01T00:00:00Z'))),1)
    def test_existing_ack_id(self): self.halted(self.script([self.row(title='old',body=None)]),1)
    def test_readback_404(self): self.halted(self.script(readback=Reply(404,{})),1)
    def test_readback_mismatch(self): self.halted(self.script(readback=Reply(200,self.row(i=999))),1)
    def test_readback_timeout(self): self.halted(self.script(readback=TimeoutError()),1); self.assertEqual(self.g.budget()['reads'],2)
    def test_readback_changed_body(self): self.halted(self.script(readback=Reply(200,self.row(body='changed'))),1)
    def test_readback_budget(self):
        for _ in range(READ_CAP-1): self.g.observe_inventory(NOW,True,True)
        self.halted(self.script());self.assertEqual(self.g.budget()['reads'],READ_CAP)
    def test_busy(self): self.halted([],slot=False)
    def test_expired(self): self.halted([],now=timestamp(self.r['expires_at']))
    def test_margin(self): self.halted([],now=timestamp(self.r['expires_at'])-timedelta(seconds=30))
    def test_revoked(self): self.g.stop(NOW);self.halted([])
    def test_B_early(self): self.halted([],step='B')
    def test_B_after_release(self):
        b=MockBackend(self.p); c=IntegrationCore(self.g,b)
        for _ in range(4): c.tick(NOW)
        self.assertEqual(self.g.inspect()['snapshot']['steps'][0]['phase'],'RELEASED')
        s=[('GET',page_url(1),Reply(200,[self.row()])),('POST',BASE,Reply(201,self.row(102,502,'B'))),('GET',BASE+'/102',Reply(200,self.row(102,502,'B')))]
        self.assertEqual(self.run_pub(s,step='B')['status'],'CONFIRMED');self.assertEqual(self.g.budget()['issue'],2)
    def test_reopen_pending(self):
        self.g.observe_inventory(NOW,True,True);self.g.reserve('A','issue',NOW);self.g=Guard(self.path)
        q=self.run_pub([]);self.assertEqual(q['status'],'HALT');self.assertEqual(self.t.calls,[]);self.assertEqual(self.g.budget()['issue'],1)
    def test_transport_type(self):
        with self.assertRaises(Invalid): Publisher(self.g,object())
    def test_budget_reserved_before_mock_get_and_post(self):
        t=ScriptedTransport(self.script()); original=t.request
        def inspect(method,url,body=None):
            if method=='GET': self.assertGreater(self.g.budget()['reads'],0)
            if method=='POST': self.assertEqual(self.g.inspect()['pending']['action'],'issue');self.assertEqual(self.g.budget()['issue'],1)
            return original(method,url,body)
        t.request=inspect
        self.assertEqual(Publisher(self.g,t).publish('A',NOW,slot_empty=True)['status'],'CONFIRMED')

if __name__=='__main__': unittest.main()
