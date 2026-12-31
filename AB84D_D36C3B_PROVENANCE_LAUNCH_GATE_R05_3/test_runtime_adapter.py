import copy, hashlib, json, tempfile, unittest
from pathlib import Path
from datetime import timedelta
from plan_protocol import Invalid,digest
from safety_guard import Guard,clock_text
from decision_engine import LOGIN,decision
from github_publisher import Publisher,ScriptedTransport,Reply,BASE,REPO_URL,page_url,payload
from runtime_adapter import normalize_result,normalize_release,expected_wire,result_body,ACTIVE
from test_decision import inputs,NOW

class AdapterTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.p,self.r,_=inputs();self.g=Guard.initialize(Path(t.name)/'db',self.p,self.r,NOW)
    def start(self,step='A'):
        i='AB'.index(step);n=101+i; iid=501+i
        row={'number':n,'id':iid,'repository_url':REPO_URL,'url':BASE+'/'+str(n),'state':'open',**payload(self.p,step),'user':{'login':LOGIN},'comments':0,'created_at':clock_text(NOW)}
        script=[('GET',page_url(1),Reply(200,[])),('POST',BASE,Reply(201,row)),('GET',row['url'],Reply(200,row))]
        self.assertEqual(Publisher(self.g,ScriptedTransport(script)).publish(step,NOW,slot_empty=True)['status'],'CONFIRMED')
        t=self.g.reserve(step,'dispatch',NOW);s=self.p['steps'][i];self.assertTrue(self.g.settle(t,NOW,'CONFIRMED',{'mode':'MOCK_DISPATCH_ACK','task_id':s['task_id'],'nonce':s['nonce']}))
        self.ticket=self.g.reserve(step,'result',NOW)
        claim={'issue':n,'task_id':s['task_id'],'nonce':s['nonce']};wire=expected_wire(s,clock_text(NOW));row['comments']=1
        self.b={'mode':'SYNTHETIC_RUNTIME_EVIDENCE','plan_sha256':digest(self.p),'inventory_complete':True,'claim':claim,'post_claim':copy.deepcopy(claim),'dispatch_marker':'one dispatch only; no retry\n','issue':row,'comments':[{'id':601+i,'issue_url':row['url'],'user':{'login':LOGIN},'body':result_body(wire),'created_at':clock_text(NOW),'updated_at':clock_text(NOW)}],'wire_result':wire}
    def finish_result(self,step='A'):
        q=normalize_result(self.g.inspect(),step,NOW,self.b);self.assertTrue(self.g.settle(self.ticket,NOW,'CONFIRMED',q));return q
    def release_bundle(self,step='A'):
        q=self.finish_result(step);claim=self.b['claim'];wire=self.b['wire_result'];m={**claim,'marker':'a'*64};c={**m,'conversationId':'12345678-1234-1234-1234-123456789abc','result_sha256':hashlib.sha256(json.dumps(wire,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()}
        self.l={'mode':'SYNTHETIC_RUNTIME_EVIDENCE','plan_sha256':digest(self.p),'archive':{'version':1,**claim,'issue_id':q['issue_id'],'comment_id':q['comment_id'],'wire_result':wire},'lifecycle':{'version':1,'issue':q['issue'],'comment_id':q['comment_id'],'marker':m,'conversation':c,'stop':{**c,'fullyIdle':True,'terminationReason':'NO_TOOL_CALL'}},'released_claim':copy.deepcopy(claim),'active_inventory':dict.fromkeys(ACTIVE,False),'released_at':clock_text(NOW)}
    def reject_result(self,path,value):
        self.start();b=self.b
        for k in path[:-1]:b=b[k]
        b[path[-1]]=value
        with self.assertRaises((Invalid,KeyError,TypeError)):normalize_result(self.g.inspect(),'A',NOW,self.b)
        self.assertIsNotNone(self.g.inspect()['pending'])
    def reject_release(self,path,value):
        self.start();self.release_bundle();b=self.l
        for k in path[:-1]:b=b[k]
        b[path[-1]]=value
        with self.assertRaises((Invalid,KeyError,TypeError)):normalize_release(self.g.inspect(),'A',NOW,self.l)
        self.assertEqual(self.g.inspect()['snapshot']['steps'][0]['phase'],'RESULT_CONFIRMED')
    def test_full_cycle(self):
        for step in 'AB':
            self.start(step);self.release_bundle(step);p=normalize_release(self.g.inspect(),step,NOW,self.l);self.assertTrue(self.g.release(step,NOW,p))
        s=self.g.inspect();self.assertEqual(decision(self.p,self.r,s['snapshot'],NOW)['action'],'COMPLETE');self.assertEqual(self.g.budget(),{'issue':2,'dispatch':2,'result':2,'tasks':2,'reads':4,'live_authorized':False})
    def test_pure(self):
        self.start();s=self.g.inspect();before=copy.deepcopy((s,self.b));normalize_result(s,'A',NOW,self.b);self.assertEqual((s,self.b),before)
    def test_replay_result(self):
        self.start();self.finish_result();self.assertRaises(Invalid,normalize_result,self.g.inspect(),'A',NOW,self.b)
    def test_replay_release(self):
        self.start();self.release_bundle();self.g.release('A',NOW,normalize_release(self.g.inspect(),'A',NOW,self.l));self.assertRaises(Invalid,normalize_release,self.g.inspect(),'A',NOW,self.l)
    def test_recovery_after_invalid_result(self):
        self.start();self.b['wire_result']['nonce']='f'*32;self.assertRaises(Invalid,normalize_result,self.g.inspect(),'A',NOW,self.b);self.assertEqual(self.g.recover(NOW),'UNSETTLED_RESERVATION_NO_RETRY');self.assertEqual(self.g.budget()['result'],1)
    def test_expired(self):
        self.start();self.assertRaises(Invalid,normalize_result,self.g.inspect(),'A',NOW+timedelta(hours=1),self.b)
    def test_revoked(self):
        self.start();self.g.stop(NOW);self.assertRaises(Invalid,normalize_result,self.g.inspect(),'A',NOW,self.b)
    def test_wrong_step(self):
        self.start();self.assertRaises(Invalid,normalize_result,self.g.inspect(),'B',NOW,self.b)
    def test_missing_reservation(self):
        self.start();s=self.g.inspect();s['pending']=None;self.assertRaises(Invalid,normalize_result,s,'A',NOW,self.b)

RESULT_CASES=[(('mode',),'LIVE'),(('plan_sha256',),'x'),(('inventory_complete',),False),(('claim','issue'),True),(('post_claim','nonce'),'x'),(('dispatch_marker',),'wrong'),(('issue','id'),999),(('issue','number'),102),(('issue','repository_url'),'other'),(('issue','state'),'closed'),(('issue','pull_request'),{}),(('issue','user','login'),'other'),(('issue','body'),'changed'),(('issue','comments'),2),(('wire_result','sender'),'other'),(('wire_result','project_id'),'other'),(('wire_result','result','echo_nonce'),'wrong'),(('wire_result','model_actual'),'Gemini Flash'),(('wire_result','evidence'),['x']),(('wire_result','blocker'),'blocked'),(('wire_result','completed_at'),'2030-01-01T00:00:00Z'),(('comments',),[]),(('comments',0,'id'),False),(('comments',0,'issue_url'),'other'),(('comments',0,'user','login'),'other'),(('comments',0,'body'),'changed'),(('comments',0,'updated_at'),'2020-01-01T01:01:00Z')]
RELEASE_CASES=[(('mode',),'LIVE'),(('plan_sha256',),'wrong'),(('archive','comment_id'),1),(('archive','issue_id'),999),(('archive','wire_result','nonce'),'x'),(('lifecycle','version'),True),(('lifecycle','issue'),102),(('lifecycle','comment_id'),9),(('lifecycle','marker','marker'),'short'),(('lifecycle','marker','nonce'),'x'),(('lifecycle','conversation','conversationId'),'00000000-0000-0000-0000-000000000000'),(('lifecycle','conversation','result_sha256'),'x'),(('lifecycle','stop','fullyIdle'),1),(('lifecycle','stop','terminationReason'),'OTHER'),(('lifecycle','stop','marker'),'x'),(('released_claim','nonce'),'x'),(('active_inventory',ACTIVE[0]),True),(('active_inventory',ACTIVE[-1]),None),(('released_at',),'2019-01-01T00:00:00Z'),(('released_at',),'2030-01-01T00:00:00Z')]
def build(case,fn):
    def test(self):getattr(self,fn)(*case)
    return test
for i,case in enumerate(RESULT_CASES):setattr(AdapterTests,'test_result_reject_%02d'%i,build(case,'reject_result'))
for i,case in enumerate(RELEASE_CASES):setattr(AdapterTests,'test_release_reject_%02d'%i,build(case,'reject_release'))
if __name__=='__main__':unittest.main()
