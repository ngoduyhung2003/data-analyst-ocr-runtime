import copy,json,shutil,unittest
from unittest.mock import patch
from pathlib import Path
from test_decision import inputs,NOW
from test_metered_legacy_slot import response,CLOCK
from dynamic_runtime_protocol import wire_preview
from runtime_adapter import expected_wire
from live_boundary_contract import ScriptedWire
from live_read_preflight import BASE,LOGIN
from metered_legacy_slot import slot,rec,release
from plan_protocol import Invalid
from agent_bridge.util import dumps
from agent_bridge.queue_publisher import ResultPublisher
from agent_bridge.redact import Redactor
from bounded_session import Session


def script(p,r):
    rows=[]; replies=[response('repo',{'id':1476547815,'full_name':slot.REPO,'private':True})]
    for index,s in enumerate(p['steps']):
        n=17+index;t=wire_preview(p,r,s['step'],NOW)['task'];result=expected_wire(s,CLOCK)
        i={'number':n,'id':900+n,'repository_url':BASE,'url':BASE+'/issues/'+str(n),'state':'open','title':'[TASK] '+t['task_id'],'body':'```agent-bridge-task\n'+dumps(t)+'\n```','user':{'login':LOGIN},'comments':0,'created_at':CLOCK}
        c={'id':1000+n,'issue_url':i['url'],'user':{'login':LOGIN},'body':ResultPublisher(None,Redactor(),{},LOGIN).render(result),'created_at':CLOCK,'updated_at':CLOCK}
        replies.extend([response('inventory',rows,page=1),response('create',i),response('issue',i,issue=n),response('comments',[],issue=n,page=1)])
        replies.extend([response('inventory',rows+[i],page=1),response('comments',[],issue=n,page=1),response('result',c,issue=n)])
        rows=rows+[{**i,'comments':1}]
        for _ in range(3):replies.extend([response('inventory',rows,page=1),response('comments',[c],issue=n,page=1)])
    return replies

class BoundedSessionTests(unittest.TestCase):
    def setUp(self):
        p,r,_=inputs();self.w=ScriptedWire(script(p,r));self.s=Session(p,r,self.w,NOW);self.addCleanup(shutil.rmtree,self.s.root)
    def approve(self):self.s.approve(self.s.approval_phrase())
    def a(self):self.s.start('A');self.s.dispatch('A');self.s.finish_step('A')
    def test_complete(self):
        self.approve()
        with patch.object(slot,'transport',side_effect=AssertionError('network')),patch.object(slot,'watch',side_effect=AssertionError('agent')),patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('network')):
            out=self.s.run()
        self.assertEqual(out['authority'],'CONSUMED');self.assertEqual(out['http']['counts'],{'GET':23,'ISSUE_POST':2,'COMMENT_POST':2});self.assertEqual(out['logical_budget']['dispatch'],2);self.assertEqual(len(self.w.calls),27);self.assertEqual(len(self.s.f.names()),12);self.assertEqual(len(rec.inventory(self.s.root/'slot',NOW)),2);self.assertTrue(self.s.slot_empty());self.assertFalse(out['live_authorized'])
    def test_no_approval(self):
        with self.assertRaises(Invalid):self.s.run()
        self.assertEqual(len(self.w.calls),0)
    def test_wrong_phrase(self):
        with self.assertRaises(Invalid):self.s.approve('APPROVE LIVE')
        self.assertEqual(len(self.w.calls),0)
    def test_b_early(self):
        self.approve()
        with self.assertRaises(Invalid):self.s.start('B')
        self.assertEqual(len(self.w.calls),0)
    def test_revoke_before_B(self):
        self.approve();self.a();self.s.a.revoke(NOW)
        with self.assertRaises(Invalid):self.s.start('B')
        self.assertEqual(self.s.j.status()['counts']['ISSUE_POST'],1)
    def test_lost_create_ack(self):
        self.approve();self.w.replies[2]=TimeoutError()
        with self.assertRaises(Invalid):self.s.run()
        before=len(self.w.calls)
        with self.assertRaises(Invalid):self.s.run()
        self.assertEqual(len(self.w.calls),before);self.assertEqual(self.s.j.status()['counts']['ISSUE_POST'],1)
    def test_child_failure(self):
        self.approve();self.s.start('A')
        with patch('bounded_session.result_child',side_effect=TimeoutError()):
            with self.assertRaises(TimeoutError):self.s.dispatch('A')
        self.assertEqual(self.s.g.budget()['dispatch'],1);self.assertEqual(self.s.j.status()['counts']['COMMENT_POST'],0)
        with self.assertRaises(Invalid):self.s.dispatch('A')
    def test_missing_stop(self):
        self.approve();self.s.start('A');self.s.dispatch('A');slot.path(self.s.root/'slot',release.LIFE_FILES[-1]).unlink()
        with self.assertRaises(Exception):self.s.finish_step('A')
        self.assertEqual(self.s.j.status()['counts']['COMMENT_POST'],0)
    def test_tampered_handoff(self):
        self.approve();self.s.start('A');self.s.f.path('A','issue').write_text('{}')
        with self.assertRaises(Invalid):self.s.dispatch('A')
        self.assertEqual(self.s.g.budget()['dispatch'],0)
    def test_tampered_archive(self):
        self.approve();self.a();(self.s.root/'slot'/rec.ARCHIVE/'issue-17.json').write_text('{}')
        with self.assertRaises(Invalid):self.s.start('B')
        self.assertEqual(self.s.j.status()['counts']['ISSUE_POST'],1)
    def test_no_retry_after_completed(self):
        self.approve();self.s.run();before=len(self.w.calls)
        with self.assertRaises(Invalid):self.s.run()
        self.assertEqual(len(self.w.calls),before)
    def test_lost_comment_ack(self):
        self.approve();self.s.start('A');self.s.dispatch('A');self.w.replies[2]=TimeoutError()
        with self.assertRaises(Invalid):self.s.finish_step('A')
        self.assertEqual(self.s.j.status()['counts']['COMMENT_POST'],1)
        with self.assertRaises(Invalid):self.s.start('B')
    def test_edited_comment(self):
        self.approve();self.s.start('A');self.s.dispatch('A');c=json.loads(self.w.replies[4][2])[0];c['updated_at']='2020-01-01T01:00:01Z';self.w.replies[4]=response('comments',[c],issue=17,page=1)
        with self.assertRaises(Invalid):self.s.finish_step('A')
        self.assertEqual(self.s.j.status()['counts']['ISSUE_POST'],1)
    def test_live_mode_rejected(self):
        p,r,_=inputs();p['mode']='LIVE'
        with self.assertRaises(Invalid):Session(p,r,ScriptedWire([]),NOW)
    def test_expiry_before_B(self):
        from plan_protocol import timestamp
        self.approve();self.a();self.s.clock=timestamp('2020-01-01T02:00:00Z')
        with self.assertRaises(Invalid):self.s.start('B')
        self.assertEqual(self.s.j.status()['counts']['ISSUE_POST'],1)
    def test_pagination(self):
        self.approve();self.w.replies[1]=response('inventory',[],page=1,link='next')
        with self.assertRaises(Invalid):self.s.run()
        self.assertEqual(self.s.j.status()['counts']['ISSUE_POST'],0)
    def test_unsettled_authority(self):
        self.approve();self.s.a.begin(self.s.g,NOW)
        with self.assertRaises(Invalid):self.s.run()
        self.assertEqual(len(self.w.calls),0)
    def test_http_journal_changed(self):
        self.approve();self.s.start('A')
        with self.s.j.tx() as c:c.execute("UPDATE attempts SET response_hash=? WHERE seq=1",('0'*64,))
        with self.assertRaises(Invalid):self.s.dispatch('A')
        self.assertEqual(self.s.g.budget()['dispatch'],0)
    def test_extra_handoff(self):
        self.approve();self.s.start('A');(self.s.f.root/'extra').write_text('unexpected')
        with self.assertRaises(Invalid):self.s.dispatch('A')
        self.assertEqual(self.s.g.budget()['dispatch'],0)
    def test_prior_issue_changed_before_B(self):
        self.approve();self.a();rows=json.loads(self.w.replies[0][2]);rows[0]['body']+='changed';self.w.replies[0]=response('inventory',rows,page=1)
        with self.assertRaises(Invalid):self.s.start('B')
        self.assertEqual(self.s.j.status()['counts']['ISSUE_POST'],1)
