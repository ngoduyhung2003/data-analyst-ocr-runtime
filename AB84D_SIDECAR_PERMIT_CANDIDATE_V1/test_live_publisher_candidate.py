import copy, tempfile, unittest, uuid
from pathlib import Path
from unittest.mock import patch
from plan_protocol import digest, Invalid, timestamp
from live_boundary_contract import AttemptJournal
from live_publisher_candidate import ScopedPublisher, wire_task, slot, rec, release, dumps, ResultPublisher, Redactor
from test_live_plan_proposal import plan, NOW, HASH
from test_owner_review import rows
from test_https_rehearsal import Response, TOKEN, REPO
from live_read_preflight import BASE, LOGIN
from metered_legacy_slot import LEGACY
import AB74_LIFECYCLE_PROBE_V3_2 as life

class Conn:
    def __init__(self,resp,log): self.resp=resp; self.log=log
    def request(self,method,target,body=None,headers=None): self.log.append((method,target,body))
    def getresponse(self):
        if isinstance(self.resp,BaseException):raise self.resp
        return self.resp
    def close(self): pass

class LivePublisherTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);base=Path(tmp.name)
        self.root=base/'slot';self.root.mkdir()
        for k in ('state','inbox','outbox','config'):(self.root/k).mkdir()
        (self.root/'config/bridge.config.example.json').write_bytes((LEGACY/'config/bridge.config.example.json').read_bytes());slot.prepare(self.root)
        self.p=plan();self.j=AttemptJournal(base/'journal.db',digest(self.p),self.p['expires_at'],create=True)
        self.replies=[];self.calls=[];self.allowed=True;self.now=NOW
        self.no_network=patch('http.client.HTTPSConnection',side_effect=AssertionError('network forbidden'));self.no_network.start();self.addCleanup(self.no_network.stop)
        self.c=ScopedPublisher(self.p,HASH,self.j,TOKEN,lambda h:self.allowed and h==digest(self.p),self.root,clock=lambda:self.now,connection_factory=lambda *a,**k:Conn(self.replies.pop(0),self.calls))
    def fixture(self):
        t=wire_task(self.p,'A');i={'number':17,'id':917,'repository_url':BASE,'url':BASE+'/issues/17','state':'open','title':'[TASK] '+t['task_id'],'body':'```agent-bridge-task\n'+dumps(t)+'\n```','user':{'login':LOGIN},'comments':0,'created_at':NOW}
        r={'protocol_version':'1.0','project_id':t['project_id'],'task_id':t['task_id'],'nonce':t['nonce'],'sender':t['receiver'],'receiver':t['sender'],'status':'completed','completed_at':NOW,'model_actual':None,'result':{'echo_nonce':t['nonce']},'evidence':[],'blocker':None}
        c={'id':1017,'issue_url':BASE+'/issues/17','user':{'login':LOGIN},'body':ResultPublisher(None,Redactor(),{},LOGIN).render(r),'created_at':NOW,'updated_at':NOW}
        return t,i,r,c
    def script_issue(self):
        t,i,r,c=self.fixture();self.replies.extend([Response(REPO),Response(rows()),Response(i,status=201),Response(i)]);return t,i,r,c
    def stage(self):
        t,i,r,c=self.script_issue();self.c.publish_issue('A');slot.stage(self.root,17,t)
        slot.new_file(slot.path(self.root,slot.DISPATCH),'one dispatch only; no retry\n');slot.new_file(slot.path(self.root,slot.OUT),dumps(r))
        m={'issue':17,'task_id':t['task_id'],'nonce':t['nonce'],'marker':'c'*64};slot.new_file(slot.path(self.root,life.MARK),dumps(m))
        event={'workspacePaths':[str(self.root)],'lastUserInput':life.prompt(m['marker']),'conversationId':str(uuid.UUID(int=17)),'toolCall':{'name':'write_file','args':{'Path':str(self.root/slot.OUT),'Overwrite':False,'Content':dumps(r)}}}
        with patch.object(slot,'now',return_value=timestamp(NOW)):
            self.assertEqual(life.post(event,self.root),'POST_ACCEPTED');self.assertEqual(life.stop({**event,'fullyIdle':True,'terminationReason':life.DONE,'continuationActive':False},self.root),'STOP_ACCEPTED')
        return i,c
    def script_result(self):
        i,c=self.stage();self.replies.extend([Response(i),Response([]),Response(c,status=201),Response([c]),Response({**i,'comments':1})]);return i,c
    def test_issue_exact_and_readback(self):
        self.script_issue();a=self.c.publish_issue('A');self.assertEqual(a['issue'],17);self.assertEqual(self.j.status()['counts'],{'GET':3,'ISSUE_POST':1,'COMMENT_POST':0});self.assertEqual([x[0] for x in self.calls],['GET','GET','POST','GET']);self.assertEqual(self.c.phase,'ISSUE_CONFIRMED')
    def test_result_retained(self):
        self.script_result();p=self.c.publish_result();self.assertEqual(p['comment_id'],1017);self.assertTrue(p['slot_retained']);self.assertTrue(slot.path(self.root,slot.CLAIM).exists());self.assertEqual(self.j.status()['counts'],{'GET':7,'ISSUE_POST':1,'COMMENT_POST':1});self.assertEqual(self.c.phase,'RESULT_CONFIRMED_NOT_RELEASED')
        with self.assertRaises(Invalid):self.c.publish_issue('B')
        self.assertEqual(self.j.status()['counts']['ISSUE_POST'],1)
    def test_gate_denied(self):
        self.allowed=False
        with self.assertRaises(Invalid):self.c.publish_issue('A')
        self.assertFalse(self.calls)
    def test_B_first(self):
        with self.assertRaises(Invalid):self.c.publish_issue('B')
        self.assertFalse(self.calls)
    def test_checkpoint_changed(self):
        self.replies.extend([Response(REPO),Response(rows()[:-1])]);
        with self.assertRaises(Invalid):self.c.publish_issue('A')
        self.assertEqual(self.j.status()['counts']['ISSUE_POST'],0)
    def test_pagination(self):
        self.replies.extend([Response(REPO),Response(rows(),headers={'Link':'next'})]);
        with self.assertRaises(Invalid):self.c.publish_issue('A')
        self.assertEqual(self.j.status()['counts']['ISSUE_POST'],0)
    def test_uncertain_issue(self):
        self.script_issue();self.replies[2]=TimeoutError()
        for _ in range(2):
            with self.assertRaises(Invalid):self.c.publish_issue('A')
        self.assertEqual(self.j.status()['counts']['ISSUE_POST'],1);self.assertTrue(self.j.status()['halted'])
    def test_wrong_readback(self):
        self.script_issue();_,i,_,_=self.fixture();self.replies[3]=Response({**i,'id':999})
        with self.assertRaises(Invalid):self.c.publish_issue('A')
        self.assertTrue(self.j.status()['halted'])
    def test_missing_stop(self):
        self.stage();slot.path(self.root,life.STOP).unlink()
        with self.assertRaises(Exception):self.c.publish_result()
        self.assertEqual(self.j.status()['counts']['COMMENT_POST'],0)
    def test_result_uncertain(self):
        self.script_result();self.replies[2]=TimeoutError()
        for _ in range(2):
            with self.assertRaises(Invalid):self.c.publish_result()
        self.assertEqual(self.j.status()['counts']['COMMENT_POST'],1);self.assertTrue(slot.path(self.root,slot.CLAIM).exists())
    def test_comment_edited(self):
        i,c=self.script_result();self.replies[3]=Response([{**c,'updated_at':'2026-12-01T05:00:01Z'}])
        with self.assertRaises(Invalid):self.c.publish_result()
        self.assertTrue(slot.path(self.root,slot.CLAIM).exists())
    def test_reused_journal(self):
        self.script_issue();self.c.publish_issue('A')
        with self.assertRaises(Invalid):ScopedPublisher(self.p,HASH,self.j,TOKEN,lambda h:True,self.root,clock=lambda:NOW)
    def test_default_live_disabled(self):
        with self.assertRaisesRegex(Invalid,'LIVE_ENTRYPOINT_DISABLED'):
            ScopedPublisher(self.p,HASH,self.j,TOKEN,lambda h:True,self.root,clock=lambda:NOW)
    def test_expired(self):
        self.now=self.p['expires_at']
        with self.assertRaises(Invalid):self.c.publish_issue('A')
        self.assertFalse(self.calls)

if __name__=='__main__':unittest.main()
