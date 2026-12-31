import copy, tempfile, unittest
from pathlib import Path
from datetime import timedelta
from plan_protocol import digest, timestamp, Invalid
from safety_guard import Guard
from local_authorization import Authority, challenge
from sandbox_integration import FixtureWorld, UnifiedSandbox, fresh_fixture
from github_publisher import payload, BASE, REPO_URL
from decision_engine import LOGIN
from test_decision import inputs, NOW, active, finished
from dynamic_runtime_protocol import wire_preview, check_wire_preview, intake_preview

class DynamicTests(unittest.TestCase):
    def setUp(self):
        self.p,self.r,s=inputs();active(s,0);s['steps'][0]['attempts']['dispatch']=0;s['slot_empty']=True
        self.state={'mode':'FIXTURE_GUARD_ONLY','plan':self.p,'receipt':self.r,'plan_sha256':digest(self.p),'snapshot':s,'issue_ids':[501,None],'pending':None,'revoked':False,'halt_reason':None,'clock':'2020-01-01T01:00:00Z','inventory_at':'2020-01-01T01:00:00Z'}
        self.inv={'mode':'SYNTHETIC_INVENTORY_ONLY','repository':self.p['repository'],'plan_sha256':digest(self.p),'complete':True,'rows':[self.row('A')]};self.archive=[]
    def row(self,step):
        j='AB'.index(step);n=101+j
        return {'number':n,'id':501+j,'repository_url':REPO_URL,'url':BASE+'/'+str(n),'state':'open',**payload(self.p,step),'user':{'login':LOGIN},'comments':0,'created_at':'2020-01-01T01:00:00Z'}
    def check(self,action='HALT',now=NOW):
        before=copy.deepcopy((self.state,self.inv,self.archive));q=intake_preview(self.state,self.inv,self.archive,now);self.assertEqual(q['action'],action,q);self.assertIs(q['live_authorized'],False);self.assertEqual(before,(self.state,self.inv,self.archive));return q
    def test_A(self):
        q=self.check('PROPOSE_INTAKE');self.assertEqual(q['claim']['task_id'],self.p['steps'][0]['task_id']);self.assertTrue(check_wire_preview(self.p,self.r,'A',NOW,q['preview']))
    def test_new_plan(self):
        p,r=fresh_fixture(self.p,NOW);q=wire_preview(p,r,'A',NOW);self.assertNotEqual(q['task']['task_id'],self.p['steps'][0]['task_id']);self.assertEqual(q['task']['nonce'],p['steps'][0]['nonce'])
    def test_B(self):
        s=self.state['snapshot'];finished(self.p,s,0);active(s,1);s['steps'][1]['attempts']['dispatch']=0;s['slot_empty']=True;self.state['issue_ids'][1]=502
        self.inv['rows'][0].update(comments=1,created_at=s['steps'][0]['proof']['issue_created_at']);self.inv['rows'].append(self.row('B'))
        self.archive.append({'issue':101,'issue_id':501,'task_id':self.p['steps'][0]['task_id'],'nonce':self.p['steps'][0]['nonce']});self.assertEqual(self.check('PROPOSE_INTAKE')['step'],'B')
    def test_B_early(self):self.inv['rows'].append(self.row('B'));self.check()
    def test_missing(self):self.inv['rows']=[];self.check()
    def test_duplicate(self):self.inv['rows'].append(copy.deepcopy(self.inv['rows'][0]));self.check()
    def test_duplicate_nonce(self):
        row=self.row('A');row.update(number=199,id=999,url=BASE+'/199');self.inv['rows'].append(row);self.check()
    def test_wrong_author(self):self.inv['rows'][0]['user']['login']='other';self.check()
    def test_wrong_repo(self):self.inv['rows'][0]['repository_url']='https://api.github.com/repos/other/repo';self.check()
    def test_wrong_id(self):self.inv['rows'][0]['id']=999;self.check()
    def test_wrong_number(self):self.inv['rows'][0].update(number=199,url=BASE+'/199');self.check()
    def test_closed(self):self.inv['rows'][0]['state']='closed';self.check()
    def test_pr(self):self.inv['rows'][0]['pull_request']={};self.check()
    def test_modified_body(self):self.inv['rows'][0]['body']+=' extra';self.check()
    def test_comments(self):self.inv['rows'][0]['comments']=1;self.check()
    def test_boolean_comments(self):self.inv['rows'][0]['comments']=False;self.check()
    def test_incomplete(self):self.inv['complete']=False;self.check()
    def test_wrong_binding(self):self.inv['plan_sha256']='0'*64;self.check()
    def test_archive_replay(self):self.archive=[{'issue':101,'issue_id':501,'task_id':self.p['steps'][0]['task_id'],'nonce':self.p['steps'][0]['nonce']}];self.check()
    def test_archive_nonce(self):self.archive=[{'issue':99,'issue_id':499,'task_id':'OLD','nonce':self.p['steps'][0]['nonce']}];self.check()
    def test_pending(self):self.state['pending']={};self.check()
    def test_revoked(self):self.state['revoked']=True;self.check()
    def test_clock_rollback(self):self.check(now=NOW-timedelta(seconds=1))
    def test_expiry(self):self.check(now=NOW+timedelta(hours=1))
    def test_margin(self):self.check(now=NOW+timedelta(minutes=59,seconds=30))
    def test_live_mode(self):self.p['mode']='LIVE';self.check()
    def test_future_issue(self):self.inv['rows'][0]['created_at']='2020-01-01T01:01:00Z';self.check()
    def test_already_dispatched(self):self.state['snapshot']['steps'][0]['attempts']['dispatch']=1;self.check('WAIT')
    def test_busy(self):self.state['snapshot']['slot_empty']=False;self.check('WAIT')
    def test_no_readback(self):
        self.state['snapshot']=inputs()[2];self.state['issue_ids']=[None,None];self.inv['rows']=[];self.check('WAIT')
    def test_preview_tamper(self):
        q=wire_preview(self.p,self.r,'A',NOW);q['task']['instructions']='unexpected';self.assertRaises(Invalid,check_wire_preview,self.p,self.r,'A',NOW,q)
    def test_preview_nonlive(self):
        now=timestamp('2026-12-01T01:00:00Z');p,r=fresh_fixture(self.p,now);self.assertRaises(Invalid,wire_preview,p,r,'A',now)
    def test_receipt_bound(self):
        self.r['expires_at']='2020-01-01T01:30:00Z';self.assertEqual(wire_preview(self.p,self.r,'B',NOW)['task']['expires_at'],self.r['expires_at'])
    def test_unified_two_new_identities(self):
        with tempfile.TemporaryDirectory() as t:
            p,r=fresh_fixture(self.p,NOW);g=Guard.initialize(Path(t)/'guard.db',p,r,NOW);a=Authority.approve_fixture(Path(t)/'authority.db',g,challenge(g,NOW),NOW);w=FixtureWorld(p);u=UnifiedSandbox(g,a,w)
            for step in 'AB':
                self.assertEqual(u.tick(NOW)['action'],'ISSUE');st=g.inspect();inv={'mode':'SYNTHETIC_INVENTORY_ONLY','repository':p['repository'],'plan_sha256':digest(p),'complete':True,'rows':list(w.remote.values())};q=intake_preview(st,inv,[],NOW);self.assertEqual(q['action'],'PROPOSE_INTAKE',q);self.assertEqual(q['step'],step)
                for action in ('DISPATCH','RESULT','RELEASED'):self.assertEqual(u.tick(NOW)['action'],action)
            self.assertEqual(u.tick(NOW)['action'],'COMPLETE')

if __name__=='__main__':unittest.main()
