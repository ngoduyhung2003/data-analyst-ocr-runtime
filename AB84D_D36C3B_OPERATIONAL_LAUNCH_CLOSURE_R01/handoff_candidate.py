"""D3.6c3a: offline file/child-process handoff on UnifiedSandbox.
No LIVE issue wire, credential access, real worker, watcher, or agent invocation.
Only historical fixture plans, scratch directory, immutable journal records.
"""
import os
import subprocess
import sys
from pathlib import Path
from plan_protocol import canonical, digest, load, need, timestamp, REPO
from dynamic_runtime_protocol import bind, wire_preview, intake_preview, CUTOFF
from sandbox_integration import UnifiedSandbox
from runtime_adapter import expected_wire

MARKERS=('issue','arm','ready','dispatch','result','release')

class Files:
    def __init__(self,root):
        self.root=Path(root).absolute()
        need(self.root.is_dir() and not self.root.is_symlink() and self.root.resolve()==self.root,'SCRATCH_ROOT')
    def path(self,step,kind):
        need(step in ('A','B') and kind in MARKERS,'MARKER_NAME')
        p=self.root/(step+'-'+kind+'.json')
        need(not p.is_symlink(),'MARKER_LINK')
        return p
    def put(self,step,kind,obj):
        p=self.path(step,kind); raw=canonical(obj)
        need(len(raw)<=16384,'MARKER_SIZE')
        # Exclusive creation, fsync. Interrupted partial file causes fail-closed.
        with p.open('xb') as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
    def get(self,step,kind):
        p=self.path(step,kind);need(p.is_file() and p.stat().st_size<=16384,'MARKER_MISSING_OR_SIZE')
        return load(p.read_bytes())
    def check(self,step,kind,obj):
        need(canonical(self.get(step,kind))==canonical(obj),'MARKER_MISMATCH')
    def names(self):return {p.name for p in self.root.iterdir()}

def envelope(state,step,now):
    j='AB'.index(step); row=state['snapshot']['steps'][j]
    p=state['plan'];r=state['receipt'];h=bind(p,r,now)
    return {'mode':'HISTORICAL_FILE_HANDOFF_ONLY','plan_sha256':h,'step':step,
            'claim':{'issue':row['issue'],'issue_id':state['issue_ids'][j], 'task_id':row['task_id'],'nonce':row['nonce']},
            'preview':wire_preview(p,r,step,now),'live_authorized':False}

def marker(env,kind,**kwargs):
    return {'mode':'HISTORICAL_FILE_RECEIPT_ONLY','kind':kind,'envelope_sha256':digest(env),**kwargs,'live_authorized':False}

def watcher_once(files,env):
    # Child is a test fixture, not Antigravity. No real workspace or input file name.
    step=env['step'];need(step in ('A','B') and env['mode']=='HISTORICAL_FILE_HANDOFF_ONLY' and env['live_authorized'] is False,'FIXTURE_ONLY')
    task=env['preview']['task'];need(env['preview']['live_authorized'] is False and timestamp(task['expires_at'])<=CUTOFF,'HISTORICAL_ONLY')
    need(task['task_id']==env['claim']['task_id'] and task['nonce']==env['claim']['nonce'],'CLAIM_BINDING')
    need(task['task_type']=='echo_ping' and task['allowed_scope']==['echo','write:bridge_outbox'],'SCOPE')
    files.check(step,'issue',marker(env,'issue'))
    files.check(step,'arm',env)
    files.put(step,'ready',marker(env,'ready'))

def child_watcher(files,env):
    r=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'fixture-watch',str(files.root)],input=canonical(env),capture_output=True,timeout=10,check=False)
    need(r.returncode==0 and r.stdout==b'FIXTURE_READY\n' and not r.stderr,'FIXTURE_WATCHER_FAILED')

class HandoffCandidate(UnifiedSandbox):
    def __init__(self,guard,authority,world,files):
        super().__init__(guard,authority,world);need(type(files) is Files,'FILES_TYPE');self.f=files
    def _verify_files(self,s,now):
        bind(s['plan'],s['receipt'],now); expected=set()
        for j,r in enumerate(s['snapshot']['steps']):
            step='AB'[j]; phase=r['phase']
            if phase=='NEW':continue
            env=envelope(s,step,now)
            records={'issue':marker(env,'issue')}
            if r['attempts']['dispatch']:
                records.update(arm=env,ready=marker(env,'ready'),dispatch=marker(env,'dispatch'))
            if phase in ('RESULT_CONFIRMED','RELEASED'):
                q=r['proof'];records['result']=marker(env,'result',wire=expected_wire(s['plan']['steps'][j],q['result']['completed_at']),comment_id=q['comment_id'])
            if phase=='RELEASED':records['release']=marker(env,'release',proof=r['proof']['release'])
            for kind,obj in records.items():
                self.f.check(step,kind,obj);expected.add(step+'-'+kind+'.json')
        need(self.f.names()==expected,'UNEXPECTED_OR_INCOMPLETE_HANDOFF')
    def _effect_tick(self,now):
        s=self.g.inspect();self._verify_files(s,now)
        need(self.w.consistent(s),'WORLD_STATE_MISMATCH_NO_RETRY')
        row=next((r for r in s['snapshot']['steps'] if r['phase']!='RELEASED'),None)
        if row and row['phase']=='IN_FLIGHT' and not row['attempts']['dispatch'] and self.w.slot_empty() and self.w.complete_inventory:
            need(self.g.observe_inventory(now,True,True),'OBSERVATION_GATE')
            s=self.g.inspect()
            inv={'mode':'SYNTHETIC_INVENTORY_ONLY','repository':REPO,'plan_sha256':digest(s['plan']),'complete':True,'rows':list(self.w.remote.values())}
            # D3.6c2 gate runs inside the same authority tick, not as an external recommendation.
            q=intake_preview(s,inv,[],now);need(q['action']=='PROPOSE_INTAKE' and q['step']==row['step'],'DYNAMIC_INTAKE_GATE')
            env=envelope(s,row['step'],now);need(canonical(q['preview'])==canonical(env['preview']),'PREVIEW_BINDING')
            step=row['step']; ticket=self.g.reserve(step,'dispatch',now)
            try:
                self.f.put(step,'arm',env);child_watcher(self.f,env)
                self.f.check(step,'ready',marker(env,'ready'))
                proof=self.w.dispatch(step)
                need(self.g.settle(ticket,now,'CONFIRMED',proof),'SETTLE_FAILED')
                self.f.put(step,'dispatch',marker(env,'dispatch'))
                self._verify_files(self.g.inspect(),now)
            except Exception:
                try:self.g.settle(ticket,now,'UNCERTAIN')
                except Exception:pass
                raise
            return self.out('DISPATCH','HANDOFF_FIXTURE_CONFIRMED',step)
        out=super()._effect_tick(now);act=out['action'];step=out.get('step')
        if act in ('ISSUE','DISPATCH','RESULT','RELEASED'):
            n=self.g.inspect();env=envelope(n,step,now);r=n['snapshot']['steps']['AB'.index(step)]
            if act=='ISSUE':self.f.put(step,'issue',marker(env,'issue'))
            elif act=='DISPATCH':
                need(False,'UNARMED_DISPATCH')
            elif act=='RESULT':
                q=r['proof'];self.f.put(step,'result',marker(env,'result',wire=expected_wire(n['plan']['steps']['AB'.index(step)],q['result']['completed_at']),comment_id=q['comment_id']))
            else:self.f.put(step,'release',marker(env,'release',proof=r['proof']['release']))
            self._verify_files(n,now)
        return out

if __name__=='__main__':
    # No CLI for live actions. Child handles an expired fixture only.
    try:
        need(len(sys.argv)==3 and sys.argv[1]=='fixture-watch','FIXTURE_CLI_ONLY')
        watcher_once(Files(sys.argv[2]),load(sys.stdin.buffer.read(16385)))
        sys.stdout.buffer.write(b'FIXTURE_READY\n')
    except Exception:sys.exit(3)
