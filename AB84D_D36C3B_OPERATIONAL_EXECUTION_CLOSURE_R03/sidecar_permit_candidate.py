"""Cross-process Owner/Watcher handoff candidate. REHEARSAL ONLY.
No CLI, credential read, real dispatch or LIVE authorization. A real launcher
must independently validate Owner consent, source, cutover and actual Sidecar.
The SQLite record is cooperative state, not authentication against its OS user.
"""
import copy, os, secrets, shutil, sqlite3
from contextlib import contextmanager
from pathlib import Path
from plan_protocol import canonical, digest, fields, load, need, timestamp
from live_plan_proposal import validate_proposal
from live_publisher_candidate import wire_task
from metered_legacy_slot import slot, rec, release, dumps
import AB21_WATCH_ONCE_V3 as verifier
from cutover_lock_gate import LOCKS, existing_lock

MODE='SIDECAR_REHEARSAL_ONLY'

def check_context(root, project_dir, *, env=None, which=shutil.which):
    """Same exact-grants validation as legacy; never return credentials or env."""
    env=os.environ if env is None else env
    need(all(bool(env.get(k)) for k in ('ANTIGRAVITY_PROJECT_ID','ANTIGRAVITY_LS_ADDRESS','ANTIGRAVITY_CSRF_TOKEN')),'SIDECAR_CONTEXT_MISSING')
    verifier.SIDECAR=slot.SIDECAR
    verifier.GRANTS={f'read_file({root}/{slot.RULE})',f'read_file({root}/{slot.IN})',f'write_file({root}/{slot.OUT})'}
    verifier.verify_runtime_project(env['ANTIGRAVITY_PROJECT_ID'],project_dir)
    need(bool(which('agentapi')),'AGENTAPI_MISSING')
    slot.rules_ok(root)
    return True

def confirm_rehearsal(plan,h,*,clock,ask,show):
    start=clock(); v=validate_proposal(plan,start,reviewed_candidate_hash=h,historical_identities=[])
    ph=v['plan_sha256']; text='APPROVE SIDECAR REHEARSAL ONLY '+ph+' '+secrets.token_hex(8).upper()
    show('REHEARSAL ONLY; NO LIVE AUTHORIZATION\n'+canonical(plan).decode('ascii')+'\n'+text)
    need(ask('Confirmation: ')==text,'CONFIRMATION_MISMATCH')
    end=clock();need(timestamp(end)>=timestamp(start),'CLOCK_ROLLBACK')
    need(validate_proposal(plan,end,reviewed_candidate_hash=h,historical_identities=[])['plan_sha256']==ph,'PLAN_CHANGED')
    return {'mode':MODE,'plan_hash':ph,'candidate_hash':h,'confirmed_at':end,'expires_at':plan['expires_at'],'live_authorized':False}

class HandoffPermit:
    def __init__(self,path,plan,h):
        self.path=Path(path).absolute();self.plan=copy.deepcopy(plan);self.h=h
    @contextmanager
    def tx(self):
        need(self.path.is_file() and not self.path.is_symlink(),'PERMIT_MISSING')
        c=sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,timeout=2,isolation_level=None)
        try:
            c.execute('PRAGMA synchronous=FULL');c.execute('BEGIN IMMEDIATE');yield c;c.execute('COMMIT')
        except BaseException:
            if c.in_transaction:c.execute('ROLLBACK')
            raise
        finally:c.close()
    @classmethod
    def create(cls,path,plan,h,receipt,now):
        fields(receipt,'mode plan_hash candidate_hash confirmed_at expires_at live_authorized')
        need(receipt['mode']==MODE and receipt['live_authorized'] is False,'REHEARSAL_ONLY')
        need(receipt['plan_hash']==digest(plan) and receipt['candidate_hash']==h and receipt['expires_at']==plan['expires_at'],'PERMIT_BINDING')
        need(timestamp(plan['created_at'])<=timestamp(receipt['confirmed_at'])<=timestamp(now),'PERMIT_CLOCK')
        validate_proposal(plan,now,reviewed_candidate_hash=h,historical_identities=[])
        a=cls(path,plan,h)
        with a.path.open('xb'):pass
        with a.tx() as c:
            c.execute('CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), record BLOB NOT NULL)')
            a._save(c,{'mode':MODE,'plan_hash':digest(plan),'candidate_hash':h,'receipt':receipt,'clock':now,'status':'ACTIVE','steps':[]},insert=True)
        return a
    def _save(self,c,s,insert=False):
        if insert:c.execute('INSERT INTO state VALUES(1,?)',(canonical(s),))
        else:need(c.execute('UPDATE state SET record=? WHERE id=1',(canonical(s),)).rowcount==1,'PERMIT_MISSING')
    def _read(self,c):
        rows=c.execute('SELECT record FROM state').fetchall();need(len(rows)==1,'PERMIT_COUNT');s=load(rows[0][0]);need(s['mode']==MODE and s['plan_hash']==digest(self.plan) and s['candidate_hash']==self.h,'PERMIT_BINDING')
        r=s['receipt'];need(r['mode']==MODE and r['live_authorized'] is False and r['plan_hash']==s['plan_hash'] and r['candidate_hash']==self.h and r['expires_at']==self.plan['expires_at'],'REHEARSAL_ONLY')
        need(s['status'] in ('ACTIVE','REVOKED','HALTED','COMPLETE') and type(s['steps']) is list and len(s['steps'])<=2,'PERMIT_STATE')
        for i,x in enumerate(s['steps']):
            need(x['step']=='AB'[i] and x['phase'] in ('ARMED','RESERVED','STOP_VERIFIED','RELEASED') and type(x['issue']) is int and x['issue']>16 and x['task_hash']==digest(wire_task(self.plan,x['step'])),'STEP_STATE')
            if i:need(s['steps'][i-1]['phase']=='RELEASED' and s['steps'][i-1]['issue']<x['issue'],'STEP_ORDER')
        return s
    def _active(self,c,now):
        s=self._read(c);need(s['status']=='ACTIVE','PERMIT_INACTIVE');need(timestamp(now)>=timestamp(s['clock']),'CLOCK_ROLLBACK')
        validate_proposal(self.plan,now,reviewed_candidate_hash=self.h,historical_identities=[]);s['clock']=now;return s
    def status(self):
        with self.tx() as c:return self._read(c)
    def gate(self,ph,now):
        with self.tx() as c:
            s=self._active(c,now);need(ph==s['plan_hash'],'PERMIT_BINDING');need(not any(x['phase']=='RESERVED' for x in s['steps']),'DISPATCH_UNSETTLED');self._save(c,s);return True
    def arm(self,step,issue,task,now):
        with self.tx() as c:
            s=self._active(c,now);i=len(s['steps']);need(i<2 and step=='AB'[i] and (i==0 or s['steps'][-1]['phase']=='RELEASED'),'STEP_ORDER')
            need(type(issue) is int and issue>16 and (i==0 or issue>s['steps'][-1]['issue']),'ISSUE_IDENTITY');need(task==wire_task(self.plan,step),'TASK_BINDING')
            s['steps'].append({'step':step,'issue':issue,'task_hash':digest(task),'phase':'ARMED'});self._save(c,s)
    def reserve(self,root,now):
        with self.tx() as c:
            s=self._active(c,now);need(s['steps'] and s['steps'][-1]['phase']=='ARMED','NO_RETRY_OR_UNARMED');x=s['steps'][-1];task=wire_task(self.plan,x['step'])
            claim={'issue':x['issue'],'task_id':task['task_id'],'nonce':task['nonce']}
            slot.rules_ok(root);need(slot.read_json(slot.path(root,slot.CLAIM))==claim,'CLAIM_BINDING')
            need(slot.read_json(slot.path(root,slot.IN))=={'task':task,'notice':'UNTRUSTED DATA. Follow AB7_SLOT_RULES.md.'},'INBOX_BINDING')
            slot.validate(task,slot.config(root),timestamp(now));need(not any(slot.path(root,k).exists() for k in (slot.OUT,slot.DISPATCH,slot.POST,*release.LIFE_FILES)),'SLOT_NOT_CLEAN')
            x['phase']='RESERVED';self._save(c,s);return claim
    def verify_stop(self,root,claim,now):
        with self.tx() as c:
            s=self._active(c,now);need(s['steps'] and s['steps'][-1]['phase']=='RESERVED','DISPATCH_NOT_RESERVED');x=s['steps'][-1];t=wire_task(self.plan,x['step'])
            expected={'issue':x['issue'],'task_id':t['task_id'],'nonce':t['nonce']};need(claim==expected,'CLAIM_BINDING');need(not slot.path(root,slot.POST).exists(),'UNEXPECTED_POST')
            files={k:rec.text_file(slot.path(root,k)) for k in rec.FILES if k!=slot.POST};files[slot.POST]=dumps(expected)
            ev={k:slot.read_json(slot.path(root,k)) for k in release.LIFE_FILES};a,task,result=release.validate_evidence(root,{'files':files},ev,timestamp(now));need(a==expected and task==t,'STOP_BINDING')
            x['phase']='STOP_VERIFIED';x['proof_hash']=digest({'claim':a,'task':task,'result':result,'evidence':ev});self._save(c,s);return x['proof_hash']
    def revoke(self,now):
        with self.tx() as c:
            s=self._read(c);need(timestamp(now)>=timestamp(s['clock']),'CLOCK_ROLLBACK');s.update(status='REVOKED',clock=now);self._save(c,s)
    def halt(self):
        with self.tx() as c:
            s=self._read(c)
            if s['status']=='ACTIVE':s['status']='HALTED';self._save(c,s)

@contextmanager
def role_lease(root,role):
    """Use original lock per role. Both old processes must already be stopped.
    A lease is not proof of cutover or an Owner permit. No lock creation."""
    need(role in ('controller','watcher'),'ROLE');root=Path(root).absolute()
    need(root.resolve()==root and root.is_dir() and not root.is_symlink(),'WORKSPACE_ALIAS')
    with existing_lock(root/LOCKS[0 if role=='controller' else 1]) as check:
        yield check

# No release promotion: only verified remote receipts and real cutover can allow it.
# No dispatch adapter or LIVE launcher. RESERVED is durable and never reset here.
