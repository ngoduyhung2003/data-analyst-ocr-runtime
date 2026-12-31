"""Recovered C3b bounded session: HISTORICAL FIXTURES ONLY.
No network, credential access, deployed workspace, or actual AI invocation.
Fresh scratch directory, original legacy stage/receipt/release, one metered
ScriptedWire, Guard/Authority reservations and child-process synthetic hooks.
Fail closed, no resume. This is a reconstruction, not the lost original ZIP.
"""
import copy
import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from unittest.mock import patch
from plan_protocol import canonical, digest, load, need, timestamp, Invalid, REPO
from dynamic_runtime_protocol import bind, wire_preview
from decision_engine import decision, result_for, LOGIN
from safety_guard import Guard, clock_text
from local_authorization import Authority, challenge, anchor
from live_boundary_contract import AttemptJournal, ScriptedWire
from metered_legacy_slot import HistoricalSlotController, slot, rec, release
from handoff_candidate import Files, marker, child_watcher
from runtime_adapter import expected_wire
from integration_core import IntegrationCore
from agent_bridge.util import dumps
import AB74_LIFECYCLE_PROBE_V3_2 as life

PREFIX='ab84d-recovered-fixture-'

def scratch(path):
    p=Path(path).absolute()
    need(p.name.startswith(PREFIX) and p.parent==Path(tempfile.gettempdir()).resolve() and p.resolve()==p and p.is_dir() and not p.is_symlink(),'SCRATCH_ONLY')
    return p

def child(root, data):
    """Child fixture writes full result and runs original hooks, never agentapi."""
    root=scratch(root); f=Files(root/'handoff'); workspace=root/'slot'
    p,r,step,when,env=(data[k] for k in ('plan','receipt','step','clock','envelope'))
    now=timestamp(when); h=bind(p,r,now); preview=wire_preview(p,r,step,now)
    need(env['plan_sha256']==h and env['preview']==preview and env['step']==step and env['live_authorized'] is False,'CHILD_BINDING')
    f.check(step,'arm',env);f.check(step,'ready',marker(env,'ready'));f.check(step,'dispatch',marker(env,'dispatch'))
    task=preview['task'];claim=slot.read_json(slot.path(workspace,slot.CLAIM))
    need(claim=={k:env['claim'][k] for k in ('issue','task_id','nonce')} and claim['task_id']==task['task_id'] and claim['nonce']==task['nonce'],'CHILD_CLAIM')
    need(slot.read_json(slot.path(workspace,slot.IN))['task']==task,'CHILD_INBOX')
    result=expected_wire(p['steps']['AB'.index(step)],when)
    with rec.lock(workspace):
        slot.new_file(slot.path(workspace,slot.DISPATCH),'one dispatch only; no retry\n')
        slot.new_file(slot.path(workspace,slot.OUT),dumps(result))
        m={**claim,'marker':digest(env)};slot.new_file(slot.path(workspace,life.MARK),dumps(m))
        event={'workspacePaths':[str(workspace)],'lastUserInput':life.prompt(m['marker']),'conversationId':str(uuid.uuid5(uuid.NAMESPACE_OID,digest(env))),'toolCall':{'name':'write_file','args':{'Path':str(workspace/slot.OUT),'Overwrite':False,'Content':dumps(result)}}}
        with patch.object(slot,'now',return_value=now):
            need(life.post(event,workspace)=='POST_ACCEPTED','CHILD_POST')
            need(life.stop({**event,'fullyIdle':True,'terminationReason':life.DONE,'continuationActive':False},workspace)=='STOP_ACCEPTED','CHILD_STOP')

def result_child(root,data):
    res=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'fixture-result',str(root)],input=canonical(data),capture_output=True,timeout=10,check=False)
    need(res.returncode==0 and res.stdout==b'FIXTURE_RESULT_STOP\n' and not res.stderr,'CHILD_RESULT_UNCERTAIN')

class Session:
    def __init__(self,plan,receipt,wire,now):
        need(type(wire) is ScriptedWire,'SCRIPTED_ONLY');bind(plan,receipt,now)
        self.p=copy.deepcopy(plan);self.r=copy.deepcopy(receipt);self.w=wire;self.clock=now
        self.root=scratch(tempfile.mkdtemp(prefix=PREFIX)); (self.root/'slot').mkdir();(self.root/'handoff').mkdir()
        self.f=Files(self.root/'handoff');self.g=Guard.initialize(self.root/'guard.db',self.p,self.r,now)
        self.j=AttemptJournal(self.root/'http.db',digest(self.p),receipt['expires_at'],create=True)
        self.a=None; self.c=None;self.sealed=[];self.events=[];self.observed=[];self.released_issues=[]
        self.http_anchor=self.http_digest()
    def approval_phrase(self):return challenge(self.g,self.clock)
    def approve(self,phrase):
        need(self.a is None,'ALREADY_APPROVED');self.a=Authority.approve_fixture(self.root/'authority.db',self.g,phrase,self.clock)
    def slot_empty(self):
        return not any(slot.path(self.root/'slot',k).exists() for k in (*rec.FILES,*release.LIFE_FILES))
    def http_digest(self):
        with self.j.tx() as c:
            meta=self.j._check(c); rows=c.execute("SELECT seq,key,bucket,request_hash,state,response_hash FROM attempts ORDER BY seq").fetchall()
            return digest({"meta":meta,"attempts":rows})
    def check_seals(self):
        for p,h in self.sealed:
            need(p.is_file() and not p.is_symlink() and digest(p.read_bytes().hex())==h,'EVIDENCE_CHANGED')
        # Unsettled metered attempts cannot authorize a later phase.
        status=self.j.status();need(not status['unsettled'],'HTTP_UNSETTLED')
        need(self.http_digest()==self.http_anchor,"HTTP_JOURNAL_CHANGED")
        need(self.f.names()=={p.name for p,_ in self.sealed if p.parent==self.f.root},"UNEXPECTED_HANDOFF")
    def seal(self,path):
        self.sealed.append((path,digest(path.read_bytes().hex())))
    def put(self,step,kind,obj):
        self.f.put(step,kind,obj);self.seal(self.f.path(step,kind))
    def tick(self,action,fn):
        need(self.a is not None,'FIXTURE_APPROVAL_REQUIRED');now=self.clock
        ticket=self.a.begin(self.g,now)
        try:
            # Same cooperative authority interlock as UnifiedSandbox. A concurrent
            # revocation can block a later tick, not interrupt an in-flight effect.
            with self.a._tx() as conn:
                a=self.a._read(conn);before,g=anchor(self.g)
                need(a['status']=='ACTIVE' and a['pending']==ticket and before==ticket['before'],'AUTHORITY_TICKET')
                bind(g['plan'],g['receipt'],now);self.check_seals()
                fn();self.http_anchor=self.http_digest()
            out=IntegrationCore.out(action,'RECOVERED_HISTORICAL_SESSION')
            status=self.a.finish(self.g,ticket,now,out)
            need(status==('CONSUMED' if action=='COMPLETE' else 'ACTIVE'),'AUTHORITY_STATUS')
            self.events.append(action)
        except BaseException:
            # Authority pending or HALTED, and metered journal latched. No resend.
            try:self.g.stop(now)
            except Exception:pass
            try:
                with self.j.tx() as c:self.j._check(c);c.execute('UPDATE meta SET halted=1')
            except Exception:pass
            raise
    def observe(self,empty):
        need(self.g.observe_inventory(self.clock,True,empty),'OBSERVATION_GATE')
    def start(self,step):
        def work():
            need(self.slot_empty(),'SLOT_BUSY');self.observe(True)
            t=self.g.reserve(step,'issue',self.clock)
            if self.c is None:
                self.c=HistoricalSlotController(self.root/'slot',self.p,self.r,self.j,self.w,clock_text(self.clock))
                request=self.c.t.request
                def observed(kind,**kw):
                    result=request(kind,**kw)
                    if kind=="inventory":
                        for old in self.released_issues:
                            need([i for i in result if i["number"]==old["number"]]==[old],"RELEASED_ISSUE_CHANGED")
                    self.observed.append((kind,copy.deepcopy(result)));return result
                self.c.t.request=observed
            n=self.c.begin(step);task,ack,_=self.c.active
            claim={'issue':n,'issue_id':ack['id'],'task_id':task['task_id'],'nonce':task['nonce']}
            need(self.g.settle(t,self.clock,'CONFIRMED',claim),'ISSUE_SETTLE')
            env={'mode':'HISTORICAL_FILE_HANDOFF_ONLY','plan_sha256':digest(self.p),'step':step,'claim':claim,'preview':wire_preview(self.p,self.r,step,self.clock),'live_authorized':False}
            self.put(step,'issue',marker(env,'issue'));self.env=env
        self.tick('ISSUE',work)
    def dispatch(self,step):
        def work():
            env=self.env;need(env['step']==step,'DISPATCH_STEP');self.observe(True)
            t=self.g.reserve(step,'dispatch',self.clock)
            self.put(step,'arm',env);child_watcher(self.f,env)
            self.f.check(step,'ready',marker(env,'ready'));self.seal(self.f.path(step,'ready'))
            self.put(step,'dispatch',marker(env,'dispatch')) # durable intent before child
            result_child(self.root,{'plan':self.p,'receipt':self.r,'step':step,'clock':clock_text(self.clock),'envelope':env})
            need(self.g.settle(t,self.clock,'CONFIRMED',{'mode':'MOCK_DISPATCH_ACK','task_id':env['claim']['task_id'],'nonce':env['claim']['nonce']}),'DISPATCH_SETTLE')
        self.tick('DISPATCH',work)
    def finish_step(self,step):
        def work():
            env=self.env;need(env['step']==step,'RESULT_STEP');self.observe(False)
            t=self.g.reserve(step,'result',self.clock);task,ack,_=self.c.active;n=ack['number'];start=len(self.observed)
            done=self.c.finish();need(self.slot_empty(),'SLOT_NOT_EMPTY')
            # Derive proof from confirmed wire observations + original archive,
            # not by re-creating a successful result based on a desired outcome.
            rows=self.observed[start:];comments=[d for k,d in rows if k=='result'];need(len(comments)==1,'RESULT_ACK_COUNT');comment=comments[0]
            inventories=[d for k,d in rows if k=='inventory'];last=[i for i in inventories[-1] if i['number']==n];need(len(last)==1,'FINAL_ISSUE');last=last[0]
            need(last=={**ack,'comments':1},'FINAL_ISSUE_BINDING')
            need(all([i for i in inv if i['number']==n]==[{**ack,'comments':1}] for inv in inventories[1:]),'ISSUE_RECEIPT_CHANGED')
            rereads=[d for k,d in rows if k=='comments'];need(len(rereads)==4 and rereads[0]==[] and all(x==[comment] for x in rereads[1:]),'COMMENT_READBACK')
            need(comment['created_at']==comment['updated_at'],'COMMENT_EDITED')
            root=self.root/'slot';ap=slot.path(root,f'{rec.ARCHIVE}/issue-{n}.json');lp=slot.path(root,f'{rec.ARCHIVE}/lifecycle-{n}.json')
            a=rec.load_archive(root,ap,self.clock);l=slot.read_json(lp)
            claim,task,result=release.validate_evidence(root,a,l['evidence'],self.clock)
            need(a['comment_id']==l['comment_id']==done['comment_id']==comment['id'],'RECEIPT_BINDING')
            s=self.p['steps']['AB'.index(step)];need(result==expected_wire(s,result['completed_at']),'WIRE_RESULT')
            q={'repository':REPO,'issue':n,'issue_id':ack['id'],'task_id':claim['task_id'],'nonce':claim['nonce'],'author':LOGIN,'comment_id':comment['id'],'comment_count':1,'issue_created_at':ack['created_at'],'comment_created_at':comment['created_at'],'result':result_for(s,result['completed_at']),'release':None}
            need(self.g.settle(t,self.clock,'CONFIRMED',q),'RESULT_SETTLE')
            proof={**{k:q[k] for k in ('issue','issue_id','comment_id','task_id','nonce')},'result_sha256':digest(q['result']),'stop_confirmed':True,'slot_released':True,'released_at':clock_text(self.clock)}
            need(self.g.release(step,self.clock,proof),'RELEASE_SETTLE');self.seal(ap);self.seal(lp)
            self.put(step,'result',marker(env,'result',wire=result,comment_id=comment['id']))
            self.put(step,'release',marker(env,'release',proof=proof));self.released_issues.append(copy.deepcopy(last))
        self.tick('RELEASED',work)
    def run(self):
        need(self.a is not None,'FIXTURE_APPROVAL_REQUIRED')
        for step in ('A','B'):
            self.start(step);self.dispatch(step);self.finish_step(step)
        def complete():
            g=self.g.inspect();need(decision(self.p,self.r,g['snapshot'],self.clock)['action']=='COMPLETE' and self.slot_empty(),'FINAL_GATE')
            need(self.j.status()['halted'] and not self.w.replies,'TERMINAL_HTTP')
        self.tick('COMPLETE',complete)
        return {'mode':'HISTORICAL_FIXTURE_ONLY','events':self.events[:],'http':self.j.status(),'logical_budget':self.g.budget(),'authority':self.a.inspect()['status'],'live_authorized':False,'real_ai_dispatch':0}

if __name__=='__main__':
    try:
        need(len(sys.argv)==3 and sys.argv[1]=='fixture-result','FIXTURE_CLI_ONLY')
        child(sys.argv[2],load(sys.stdin.buffer.read(16385)));sys.stdout.buffer.write(b'FIXTURE_RESULT_STOP\n')
    except Exception:sys.exit(3)
