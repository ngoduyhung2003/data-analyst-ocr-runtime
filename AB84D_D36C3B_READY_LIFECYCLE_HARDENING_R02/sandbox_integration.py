"""D3.5 unified fixture-only path. No network, executable task, PAT, or AI.
Preserves D3.1 mock path for regression; this path invokes D3.2 and D3.3
inside D3.4's durable reservation and shared authority transaction.
The synthetic remote is memory-only; losing it is a halt, never a reset.
"""
import copy
import hashlib
import json
import secrets
from datetime import timedelta
from plan_protocol import canonical, digest, need, timestamp, check_fixture_receipt, validate_plan
from safety_guard import Guard, clock_text, MARGIN
from decision_engine import decision, LOGIN
from integration_core import IntegrationCore
from github_publisher import Publisher, ScriptedTransport, Reply, BASE, REPO_URL, page_url, payload
from runtime_adapter import ACTIVE, expected_wire, result_body, normalize_result, normalize_release
from local_authorization import Authority, anchor


def fresh_fixture(plan, now):
    """New synthetic identities only, never a LIVE plan or permit."""
    p=copy.deepcopy(plan); tag=secrets.token_hex(6).upper()
    p.update(plan_id='AB84D-FIXTURE-'+tag,created_at=clock_text(now),expires_at=clock_text(now+timedelta(hours=2)))
    for s in p['steps']:
        s.update(task_id='AB7-AB84D-FIXTURE-'+tag+'-'+s['step'],nonce=secrets.token_hex(16))
    validate_plan(p,now)
    return p, {'mode':'SIMULATED_NOT_AUTHORIZATION','plan_id':p['plan_id'],'plan_sha256':digest(p),'expires_at':p['expires_at']}

class FixtureWorld:
    def __init__(self,plan):
        self.plan=copy.deepcopy(plan);self.remote={};self.phases=['NEW','NEW'];self.bundles={};self.calls=[]
        self.busy=False;self.ready=True;self.stop_ready=True;self.complete_inventory=True;self.fault=None
    def slot_empty(self):
        return not self.busy and not any(x in ('DISPATCHED','RESULT_CONFIRMED') for x in self.phases)
    def consistent(self,state):
        if canonical(self.plan)!=canonical(state['plan']):return False
        for i,r in enumerate(state['snapshot']['steps']):
            expected='DISPATCHED' if r['phase']=='IN_FLIGHT' and r['attempts']['dispatch'] else r['phase']
            if self.phases[i]!=expected:return False
            if expected!='NEW':
                remote=self.remote.get(r['issue'])
                if not remote or remote['id']!=state['issue_ids'][i] or any(remote[k]!=v for k,v in payload(self.plan,'AB'[i]).items()):return False
                if expected in ('RESULT_CONFIRMED','RELEASED'):
                    b=self.bundles.get(i)
                    if not b or canonical(remote)!=canonical(b['issue']) or b['comments'][0]['id']!=r['proof']['comment_id'] or b['comments'][0]['body']!=result_body(b['wire_result']):return False
        return True
    def publish(self,g,step,now):
        i='AB'.index(step);n=max([100,*self.remote])+1
        row={'number':n,'id':n+400,'repository_url':REPO_URL,'url':BASE+'/'+str(n),'state':'open',**payload(self.plan,step),'user':{'login':LOGIN},'comments':0,'created_at':clock_text(now)}
        prior=sorted(self.remote.values(),key=lambda x:x['number'],reverse=True)
        script=[('GET',page_url(1),Reply(200,prior)),('POST',BASE,Reply(201,row)),('GET',row['url'],Reply(200,row))]
        if self.fault=='inventory':script[0]=('GET',page_url(1),Reply(429,{}))
        if self.fault=='post_unknown':script[1]=('POST',BASE,RuntimeError('SYNTHETIC_ACK_LOST'))
        if self.fault=='readback':script[2]=('GET',row['url'],Reply(200,{**row,'body':'corrupt'}))
        t=ScriptedTransport(script);out=Publisher(g,t).publish(step,now,slot_empty=self.slot_empty())
        self.calls.extend((step,m,u) for m,u,_ in t.calls)
        if any(m=='POST' for m,_,_ in t.calls):
            self.remote[n]=copy.deepcopy(row);self.phases[i]='IN_FLIGHT'
        return out
    def dispatch(self,step):
        i='AB'.index(step);s=self.plan['steps'][i]
        need(self.slot_empty() and self.phases[i]=='IN_FLIGHT','WORLD_DISPATCH_GATE')
        self.calls.append((step,'DISPATCH_FIXTURE',''));self.phases[i]='DISPATCHED'
        if self.fault=='dispatch_unknown':raise RuntimeError('SYNTHETIC_DISPATCH_ACK_LOST')
        return {'mode':'MOCK_DISPATCH_ACK','task_id':s['task_id'],'nonce':s['nonce']}
    def result(self,step,state,now):
        i='AB'.index(step);s=self.plan['steps'][i];r=state['snapshot']['steps'][i];n=r['issue'];row=self.remote[n];t=clock_text(now)
        need(self.phases[i]=='DISPATCHED' and self.ready,'WORLD_RESULT_GATE')
        self.calls.append((step,'RESULT_FIXTURE',''));row['comments']=1;self.phases[i]='RESULT_CONFIRMED'
        claim={'issue':n,'task_id':s['task_id'],'nonce':s['nonce']};wire=expected_wire(s,t)
        b={'mode':'SYNTHETIC_RUNTIME_EVIDENCE','plan_sha256':digest(self.plan),'inventory_complete':True,'claim':claim,'post_claim':copy.deepcopy(claim),'dispatch_marker':'one dispatch only; no retry\n','issue':copy.deepcopy(row),'comments':[{'id':n+500,'issue_url':row['url'],'user':{'login':LOGIN},'body':result_body(wire),'created_at':t,'updated_at':t}],'wire_result':wire}
        self.bundles[i]=copy.deepcopy(b)
        if self.fault=='result_bad':b['comments'][0]['body']='corrupt'
        return b
    def release(self,step,state,now):
        i='AB'.index(step);r=state['snapshot']['steps'][i];q=r['proof'];b=self.bundles[i];claim=b['claim'];wire=b['wire_result']
        need(self.phases[i]=='RESULT_CONFIRMED' and self.stop_ready and not self.busy,'WORLD_RELEASE_GATE')
        self.calls.append((step,'RELEASE_OBSERVATION_FIXTURE',''))
        m={**claim,'marker':digest(claim)};c={**m,'conversationId':'12345678-1234-1234-1234-123456789abc','result_sha256':hashlib.sha256(json.dumps(wire,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()}
        l={'mode':'SYNTHETIC_RUNTIME_EVIDENCE','plan_sha256':digest(self.plan),'archive':{'version':1,**claim,'issue_id':q['issue_id'],'comment_id':q['comment_id'],'wire_result':wire},'lifecycle':{'version':1,'issue':q['issue'],'comment_id':q['comment_id'],'marker':m,'conversation':c,'stop':{**c,'fullyIdle':True,'terminationReason':'NO_TOOL_CALL'}},'released_claim':copy.deepcopy(claim),'active_inventory':dict.fromkeys(ACTIVE,False),'released_at':clock_text(now)}
        if self.fault=='stop_bad':l['lifecycle']['stop']['fullyIdle']=False
        return l

class UnifiedSandbox:
    def __init__(self,guard,authority,world):
        need(type(guard) is Guard and type(authority) is Authority and type(world) is FixtureWorld,'FIXTURE_TYPES_ONLY')
        self.g=guard;self.a=authority;self.w=world
    def out(self,action,reason,step=None):return IntegrationCore.out(action,reason,step)
    def _halt(self,now,reason):
        try:self.g._change('UNIFIED_HALT_FIXTURE',now,lambda s,_:self.g._halt(s,reason),False)
        except Exception:pass
        return self.out('HALT',reason)
    def _effect_tick(self,now):
        s=self.g.inspect();need(self.w.consistent(s),'WORLD_STATE_MISMATCH_NO_RETRY')
        need(now+MARGIN<timestamp(s['receipt']['expires_at']),'TIME_MARGIN')
        rows=s['snapshot']['steps'];r=next((r for r in rows if r['phase']!='RELEASED'),None)
        if r is None:
            need(self.w.slot_empty() and self.w.complete_inventory,'FINAL_SLOT_OR_INVENTORY')
            need(decision(s['plan'],s['receipt'],s['snapshot'],now)['action']=='COMPLETE','FINAL_DECISION')
            return self.out('COMPLETE','BOTH_FIXTURE_STEPS_VERIFIED')
        step=r['step'];i='AB'.index(step)
        # Publisher accounts for each synthetic GET. Other actions charge one logical observation.
        if r['phase']=='NEW' and self.w.slot_empty() and self.w.complete_inventory:
            p=self.w.publish(self.g,step,now)
            need(p['status']=='CONFIRMED','PUBLISHER:'+p.get('reason','UNKNOWN'))
            return self.out('ISSUE','PUBLISHER_CONFIRMED_FIXTURE',step)
        need(self.g.observe_inventory(now,self.w.complete_inventory,self.w.slot_empty()),'OBSERVATION_GATE')
        s=self.g.inspect();d=decision(s['plan'],s['receipt'],s['snapshot'],now);need(d['action']!='HALT',d['reason'])
        if r['phase']=='NEW':return self.out('WAIT','SLOT_BUSY',step)
        if r['phase']=='IN_FLIGHT':
            act='dispatch' if not r['attempts']['dispatch'] else 'result'
            if act=='dispatch' and not self.w.slot_empty():return self.out('WAIT','SLOT_BUSY',step)
            if act=='result' and not self.w.ready:return self.out('WAIT','RESULT_NOT_READY',step)
            ticket=self.g.reserve(step,act,now)
            try:
                proof=self.w.dispatch(step) if act=='dispatch' else normalize_result(self.g.inspect(),step,now,self.w.result(step,self.g.inspect(),now))
                need(self.g.settle(ticket,now,'CONFIRMED',proof),'SETTLE_FAILED')
            except Exception:
                try:self.g.settle(ticket,now,'UNCERTAIN')
                except Exception:pass
                raise
            return self.out(act.upper(),'ADAPTER_OR_DISPATCH_FIXTURE',step)
        need(r['phase']=='RESULT_CONFIRMED','PHASE')
        if self.w.busy or not self.w.stop_ready:return self.out('WAIT','STOP_OR_SLOT_NOT_READY',step)
        proof=normalize_release(s,step,now,self.w.release(step,s,now))
        need(self.g.release(step,now,proof),'RELEASE_REJECTED');self.w.phases[i]='RELEASED'
        return self.out('RELEASED','ADAPTER_RELEASE_VERIFIED_FIXTURE',step)
    def tick(self,now):
        try:ticket=self.a.begin(self.g,now)
        except Exception as e:return self.out('HALT','AUTHORITY_GATE:'+type(e).__name__)
        try:
            # Shared cooperative SQLite interlock: revoke/begin cannot interleave this
            # bounded synthetic tick. Not an interrupt for effects already in flight.
            with self.a._tx() as c:
                a=self.a._read(c); before,s=anchor(self.g)
                need(a['status']=='ACTIVE' and canonical(a['pending'])==canonical(ticket),'AUTHORITY_TICKET')
                need(before==ticket['before']==a['anchor'] and digest(s['plan'])==a['plan_sha256'] and digest(s['receipt'])==a['receipt_sha256'],'ANCHOR_GATE')
                check_fixture_receipt(s['plan'],s['receipt'],now)
                need(now>=timestamp(a['clock']) and now+MARGIN<timestamp(a['expires_at']),'AUTHORITY_TIME_GATE')
                try:out=self._effect_tick(now)
                except Exception as e:out=self._halt(now,str(e))
            status=self.a.finish(self.g,ticket,now,out)
            return self.out('HALT',out['reason']) if status=='HALTED' else out
        except Exception as e:
            # Durable pending ticket stays in place. No auto-retry or repair.
            return self.out('HALT','UNSETTLED_TICK_NO_RETRY:'+type(e).__name__)
