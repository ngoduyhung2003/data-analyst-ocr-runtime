import copy, json, unittest
from pathlib import Path
from datetime import datetime, timezone
from plan_protocol import digest, timestamp
from decision_engine import decision, result_for, LOGIN

NOW=timestamp('2020-01-01T01:00:00Z')
P=json.loads(Path(__file__).with_name('plan.fixture.json').read_text())
def inputs():
    p=copy.deepcopy(P)
    r={'mode':'SIMULATED_NOT_AUTHORIZATION','plan_id':p['plan_id'],'plan_sha256':digest(p),'expires_at':'2020-01-01T02:00:00Z'}
    s={'mode':'FIXTURE_ONLY','plan_sha256':digest(p),'repository':p['repository'],'inventory_complete':True,'slot_empty':True,'halted':False,'steps':[{**{k:x[k] for k in ('step','task_id','nonce')},'phase':'NEW','issue':None,'attempts':{'issue':0,'dispatch':0,'result':0},'proof':None} for x in p['steps']]}
    return p,r,s

def active(s,i):
    row=s['steps'][i]; row.update(phase='IN_FLIGHT',issue=101+i,attempts={'issue':1,'dispatch':1,'result':0});s['slot_empty']=False

def finished(p,s,i,released=True):
    active(s,i); row=s['steps'][i]; r=result_for(p['steps'][i],f'2020-01-01T00:{10+i*20:02}:00Z');q={'repository':p['repository'],'issue':row['issue'],'issue_id':501+i,'task_id':row['task_id'],'nonce':row['nonce'],'author':LOGIN,'comment_id':601+i,'comment_count':1,'issue_created_at':f'2020-01-01T00:{5+i*20:02}:00Z','comment_created_at':f'2020-01-01T00:{11+i*20:02}:00Z','result':r,'release':None}
    if released: q['release']={**{k:q[k] for k in ('issue','issue_id','comment_id','task_id','nonce')},'result_sha256':digest(r),'stop_confirmed':True,'slot_released':True,'released_at':f'2020-01-01T00:{12+i*20:02}:00Z'}
    row.update(phase='RELEASED' if released else 'RESULT_CONFIRMED',attempts={'issue':1,'dispatch':1,'result':1},proof=q);s['slot_empty']=released

class DecisionTests(unittest.TestCase):
    def setUp(self): self.p,self.r,self.s=inputs()
    def d(self,action,step=None,reason=None,now=NOW):
        before=copy.deepcopy((self.p,self.r,self.s)); out=decision(self.p,self.r,self.s,now); self.assertEqual(out['action'],action);self.assertEqual(out['step'],step);self.assertIs(out['live_authorized'],False);self.assertEqual(before,(self.p,self.r,self.s));
        if reason: self.assertEqual(out['reason'],reason)
    def a(self): finished(self.p,self.s,0)
    def b(self): self.a();finished(self.p,self.s,1)
    def test_start(self): self.d('PROPOSE_NEXT','A')
    def test_busy_start(self): self.s['slot_empty']=False;self.d('WAIT','A')
    def test_active_A(self): active(self.s,0);self.d('WAIT','A')
    def test_result_A_wait_release(self): finished(self.p,self.s,0,False);self.d('WAIT','A')
    def test_A_released(self): self.a();self.d('PROPOSE_NEXT','B')
    def test_A_released_slot_busy(self): self.a();self.s['slot_empty']=False;self.d('WAIT','B')
    def test_active_B(self): self.a();active(self.s,1);self.d('WAIT','B')
    def test_result_B_wait_release(self): self.a();finished(self.p,self.s,1,False);self.d('WAIT','B')
    def test_complete(self): self.b();self.d('COMPLETE')
    def test_complete_busy(self): self.b();self.s['slot_empty']=False;self.d('HALT',reason='FINAL_SLOT_NOT_EMPTY')
    def test_uncertain(self): self.s['steps'][0]['phase']='UNCERTAIN';self.d('HALT',reason='UNCERTAIN_NO_RETRY')
    def test_failed(self): self.s['steps'][0]['phase']='FAILED';self.d('HALT',reason='FAILED_HOLD')
    def test_latched(self): self.s['halted']=True;self.d('HALT',reason='HALT_LATCH')
    def test_incomplete_inventory(self): self.s['inventory_complete']=False;self.d('HALT')
    def test_expiry(self): self.d('HALT',now=timestamp('2020-01-01T02:00:00Z'))
    def test_receipt_expiry(self): self.r['expires_at']='2020-01-01T00:59:00Z';self.d('HALT')
    def test_receipt_hash(self): self.r['plan_sha256']='0'*64;self.d('HALT')
    def test_plan_tamper(self): self.p['steps'][0]['nonce']='3'*32;self.d('HALT')
    def test_snapshot_hash(self): self.s['plan_sha256']='0'*64;self.d('HALT')
    def test_snapshot_repo(self): self.s['repository']='other/repo';self.d('HALT')
    def test_live_mode(self): self.s['mode']='LIVE';self.d('HALT')
    def test_bad_bool(self): self.s['slot_empty']=1;self.d('HALT')
    def test_extra_field(self): self.s['permit']=True;self.d('HALT')
    def test_row_nonce(self): self.s['steps'][0]['nonce']='0'*32;self.d('HALT')
    def test_attempt_limit(self): self.s['steps'][0]['attempts']['issue']=2;self.d('HALT')
    def test_attempt_bool(self): self.s['steps'][0]['attempts']['issue']=False;self.d('HALT')
    def test_attempt_order(self): self.s['steps'][0]['attempts']['dispatch']=1;self.d('HALT')
    def test_new_dirty(self): self.s['steps'][0]['issue']=1;self.d('HALT')
    def test_B_early(self): active(self.s,1);self.d('HALT',reason='B_BEFORE_A_RELEASE')
    def test_wrong_echo(self): self.a();self.s['steps'][0]['proof']['result']['echo_nonce']='wrong';self.d('HALT')
    def test_wrong_author(self): self.a();self.s['steps'][0]['proof']['author']='other';self.d('HALT')
    def test_duplicate_comment(self): self.a();self.s['steps'][0]['proof']['comment_count']=2;self.d('HALT')
    def test_missing_release(self): self.a();self.s['steps'][0]['proof']['release']=None;self.d('HALT')
    def test_wrong_release_hash(self): self.a();self.s['steps'][0]['proof']['release']['result_sha256']='0'*64;self.d('HALT')
    def test_stop_missing(self): self.a();self.s['steps'][0]['proof']['release']['stop_confirmed']=False;self.d('HALT')
    def test_release_wrong_issue(self): self.a();self.s['steps'][0]['proof']['release']['issue']=99;self.d('HALT')
    def test_result_future(self): self.a();self.s['steps'][0]['proof']['result']['completed_at']='2020-01-01T01:01:00Z';self.d('HALT')
    def test_comment_before_completion(self): self.a();self.s['steps'][0]['proof']['comment_created_at']='2020-01-01T00:09:00Z';self.d('HALT')
    def test_release_before_comment(self): self.a();self.s['steps'][0]['proof']['release']['released_at']='2020-01-01T00:10:00Z';self.d('HALT')
    def test_duplicate_issue(self): self.b();b=self.s['steps'][1];b['issue']=101;b['proof']['issue']=101;b['proof']['release']['issue']=101;self.d('HALT',reason='DUPLICATE_IDENTITY')
    def test_duplicate_comment_id(self): self.b();q=self.s['steps'][1]['proof'];q['comment_id']=601;q['release']['comment_id']=601;self.d('HALT',reason='DUPLICATE_IDENTITY')
    def test_duplicate_immutable_id(self): self.b();q=self.s['steps'][1]['proof'];q['issue_id']=501;q['release']['issue_id']=501;self.d('HALT',reason='DUPLICATE_IDENTITY')
    def test_B_time_early(self): self.b();self.s['steps'][1]['proof']['issue_created_at']='2020-01-01T00:11:00Z';self.d('HALT',reason='B_BEFORE_A_RELEASE')
    def test_pending_replay(self): self.a();active(self.s,1);self.d('WAIT','B');self.d('WAIT','B')
    def test_naive_clock(self): self.d('HALT',now=datetime(2020,1,1,1))
    def test_replay_proposal_not_permit(self): self.d('PROPOSE_NEXT','A');self.d('PROPOSE_NEXT','A')
    def test_unknown_phase(self): self.s['steps'][0]['phase']='PASS';self.d('HALT')
    def test_wrong_result_status(self): self.a();self.s['steps'][0]['proof']['result']['status']='partial';self.d('HALT')
    def test_result_attempt_missing(self): self.a();self.s['steps'][0]['attempts']['result']=0;self.d('HALT')
    def test_result_scope(self): self.a();self.s['steps'][0]['proof']['result']['evidence']=['unexpected'];self.d('HALT')
