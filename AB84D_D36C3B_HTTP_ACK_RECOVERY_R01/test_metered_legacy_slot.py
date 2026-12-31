import copy, json, tempfile, unittest, uuid
from pathlib import Path
from unittest.mock import patch
from test_decision import inputs, NOW
from plan_protocol import digest, canonical, Invalid
from decision_engine import result_for
from live_boundary_contract import AttemptJournal, ScriptedWire, route
from metered_legacy_slot import HistoricalSlotController, slot, rec, release, LEGACY
from agent_bridge.util import dumps
from agent_bridge.queue_publisher import ResultPublisher
from agent_bridge.redact import Redactor
from dynamic_runtime_protocol import wire_preview
from live_read_preflight import BASE, LOGIN
import AB74_LIFECYCLE_PROBE_V3_2 as life

CLOCK='2020-01-01T01:00:00Z'
def response(k,data,issue=None,page=None,link='',status=None):
    method,url=route(k,issue,page)
    return (status if status is not None else (200 if method=='GET' else 201),url,canonical(data),link)

class MeteredLegacyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)/'slot';self.root.mkdir()
        self.p,self.r,_=inputs();self.j=AttemptJournal(Path(self.tmp.name)/'http.db',digest(self.p),self.r['expires_at'],create=True)
        self.w=ScriptedWire([response('repo',{'id':1476547815,'full_name':slot.REPO,'private':True})]);self.c=HistoricalSlotController(self.root,self.p,self.r,self.j,self.w,CLOCK)
        self.addCleanup(self.no_leaks)
    def no_leaks(self):
        self.assertEqual(sum(self.j.status()['counts'].values()),len(self.w.calls))
    def data(self,step,n):
        t=wire_preview(self.p,self.r,step,NOW)['task'];r={'protocol_version':'1.0','project_id':t['project_id'],'task_id':t['task_id'],'nonce':t['nonce'],'sender':t['receiver'],'receiver':t['sender'],'status':'completed','completed_at':CLOCK,'model_actual':None,'result':{'echo_nonce':t['nonce']},'evidence':[],'blocker':None}
        issue={'number':n,'id':900+n,'repository_url':BASE,'url':BASE+'/issues/'+str(n),'state':'open','title':'[TASK] '+t['task_id'],'body':'```agent-bridge-task\n'+dumps(t)+'\n```','user':{'login':LOGIN},'comments':0,'created_at':CLOCK}
        c={'id':1000+n,'issue_url':BASE+'/issues/'+str(n),'user':{'login':LOGIN},'body':ResultPublisher(None,Redactor(),{},LOGIN).render(r)}
        return t,r,issue,c
    def stage_script(self,step='A',n=17,prior=None):
        t,r,i,c=self.data(step,n);self.w.replies.extend([response('inventory',prior or [],page=1),response('create',i),response('issue',i,issue=n),response('comments',[],issue=n,page=1)]);return t,r,i,c
    def lifecycle(self,t,r,n):
        # No Agent invocation: feed synthetic result and lifecycle event to ORIGINAL hooks.
        root=self.root;slot.new_file(slot.path(root,slot.DISPATCH),'one dispatch only; no retry\n');slot.new_file(slot.path(root,slot.OUT),dumps(r))
        claim={'issue':n,'task_id':t['task_id'],'nonce':t['nonce'],'marker':'c'*64};slot.new_file(slot.path(root,life.MARK),dumps(claim))
        payload={'workspacePaths':[str(root)],'lastUserInput':life.prompt(claim['marker']),'conversationId':str(uuid.UUID(int=n)),'toolCall':{'name':'write_file','args':{'Path':str(root/slot.OUT),'Overwrite':False,'Content':dumps(r)}}}
        with patch.object(slot,'now',return_value=NOW):
            self.assertEqual(life.post(payload,root),'POST_ACCEPTED');self.assertEqual(life.stop({**payload,'fullyIdle':True,'terminationReason':life.DONE,'continuationActive':False},root),'STOP_ACCEPTED')
    def result_script(self,i,c,prior=None):
        n=i['number'];rows=(prior or [])+[i];after=copy.deepcopy(i);after['comments']=1;newrows=(prior or [])+[after]
        self.w.replies.extend([response('inventory',rows,page=1),response('comments',[],issue=n,page=1),response('result',c,issue=n)])
        # Three independent legacy receipt checks: reconcile, release, reconcile+cleanup.
        for _ in range(3):self.w.replies.extend([response('inventory',newrows,page=1),response('comments',[c],issue=n,page=1)])
        return after
    def complete_A(self):
        t,r,i,c=self.stage_script();self.assertEqual(self.c.begin('A'),17);self.lifecycle(t,r,17);a=self.result_script(i,c);self.assertEqual(self.c.finish()['comment_id'],c['id']);return a
    def test_AB_real_legacy_stage_hooks_release(self):
        # Prohibit direct legacy network / Agent API even if a future refactor accidentally invokes it.
        with patch.object(slot,'transport',side_effect=AssertionError('legacy transport forbidden')),patch.object(slot,'watch',side_effect=AssertionError('agent forbidden')),patch('urllib.request.OpenerDirector.open',side_effect=AssertionError('network forbidden')):
            a=self.complete_A();t,r,i,c=self.stage_script('B',18,[a]);self.assertEqual(self.c.begin('B'),18);self.lifecycle(t,r,18);self.result_script(i,c,[a]);self.c.finish()
        self.assertEqual(self.j.status()['counts'],{'GET':23,'ISSUE_POST':2,'COMMENT_POST':2});self.assertTrue(self.j.status()['halted']);self.assertEqual(len(rec.inventory(self.root,NOW)),2);self.assertFalse(self.w.replies)
        self.assertFalse(any(slot.path(self.root,k).exists() for k in (*rec.FILES,*release.LIFE_FILES)))
    def test_B_before_A(self):
        with self.assertRaises(Invalid):self.c.begin('B')
        self.assertTrue(self.j.status()['halted']);self.assertEqual(self.j.status()['counts']['ISSUE_POST'],0)
    def test_duplicate_inventory(self):
        t,r,i,c=self.data('A',17);self.w.replies.append(response('inventory',[i],page=1))
        with self.assertRaises(Invalid):self.c.begin('A')
        self.assertEqual(self.j.status()['counts']['ISSUE_POST'],0)
    def test_pagination_fail_closed(self):
        self.w.replies.append(response('inventory',[],page=1,link='next'))
        with self.assertRaises(Invalid):self.c.begin('A')
        self.assertEqual(self.j.status()['counts']['ISSUE_POST'],0)
    def test_create_ack_mismatch(self):
        self.stage_script();bad=self.w.replies[1];data=json.loads(bad[2]);data['title']='wrong';self.w.replies[1]=response('create',data)
        with self.assertRaises(Invalid):self.c.begin('A')
        self.assertTrue(self.j.status()['halted']);self.assertEqual(self.j.status()['unsettled'],1)
    def test_readback_mismatch(self):
        self.stage_script();bad=json.loads(self.w.replies[2][2]);bad['id']+=1;self.w.replies[2]=response('issue',bad,issue=17)
        with self.assertRaises(Invalid):self.c.begin('A')
        self.assertFalse(slot.path(self.root,slot.IN).exists())
    def test_missing_stop_no_comment(self):
        t,r,i,c=self.stage_script();self.c.begin('A');self.lifecycle(t,r,17);slot.path(self.root,life.STOP).unlink()
        with self.assertRaises(Exception):self.c.finish()
        self.assertEqual(self.j.status()['counts']['COMMENT_POST'],0)
    def test_tampered_result_no_comment(self):
        t,r,i,c=self.stage_script();self.c.begin('A');self.lifecycle(t,r,17);r['result']['echo_nonce']='wrong';slot.path(self.root,slot.OUT).write_text(dumps(r),encoding='utf-8')
        with self.assertRaises(Exception):self.c.finish()
        self.assertEqual(self.j.status()['counts']['COMMENT_POST'],0)
    def test_existing_comment_no_post(self):
        t,r,i,c=self.stage_script();self.c.begin('A');self.lifecycle(t,r,17);self.w.replies.extend([response('inventory',[i],page=1),response('comments',[c],issue=17,page=1)])
        with self.assertRaises(Invalid):self.c.finish()
        self.assertEqual(self.j.status()['counts']['COMMENT_POST'],0)
    def test_lost_post_ack_no_retry(self):
        t,r,i,c=self.stage_script();self.c.begin('A');self.lifecycle(t,r,17);self.w.replies.extend([response('inventory',[i],page=1),response('comments',[],issue=17,page=1),TimeoutError()])
        with self.assertRaises(Invalid):self.c.finish()
        with self.assertRaises(Invalid):self.c.finish()
        self.assertEqual(self.j.status()['counts']['COMMENT_POST'],1);self.assertTrue(slot.path(self.root,slot.CLAIM).exists())
    def test_release_receipt_mismatch(self):
        t,r,i,c=self.stage_script();self.c.begin('A');self.lifecycle(t,r,17);self.result_script(i,c);bad=copy.deepcopy(c);bad['body']+='tampered';self.w.replies[6]=response('comments',[bad],issue=17,page=1)
        with self.assertRaises(Exception):self.c.finish()
        self.assertTrue(slot.path(self.root,slot.CLAIM).exists());self.assertEqual(self.j.status()['counts']['COMMENT_POST'],1)
    def test_nonempty_journal_no_restart(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(Invalid):HistoricalSlotController(Path(d),self.p,self.r,self.j,self.w,CLOCK)
    def test_no_network_adapter(self):
        from metered_legacy_slot import Metered
        with self.assertRaises(Invalid):Metered(self.j,object(),CLOCK)

if __name__=='__main__':unittest.main()
