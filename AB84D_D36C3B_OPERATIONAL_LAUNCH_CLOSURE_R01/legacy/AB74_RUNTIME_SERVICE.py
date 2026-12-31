"""AB7.4c candidate: persistent Echo-only service, default read-only.
No retries of an uncertain dispatch or POST. A durable authorization permits at
most two new tasks total, expires after 24 hours, and cannot be reset here.
Worker and Watcher run separately; only Worker obtains the GitHub credential.
Do not run the old workers/Watcher alongside this service.
"""
import argparse
import datetime as dt
import os
import re
import sys
import time
from contextlib import contextmanager
import AB7_SLOT_WORKER as slot
import AB7_SLOT_RECYCLE as rec
import AB74_LIFECYCLE_PROBE_V3_2 as life
import AB74_LIFECYCLE_RELEASE as release
import AB74_RUNTIME_PILOT as pilot

DIR = 'state/AB74_runtime_service'
POLL = 60
MAX_JOBS = 2
ACTIVE = (*rec.FILES, *release.LIFE_FILES)

def require(ok, code):
    rec.require(ok, code)

def p(root, name):
    return slot.path(root, DIR+'/'+name)

def put(root, name, obj):
    from agent_bridge.util import dumps
    slot.new_file(p(root,name),dumps(obj))

def read(root, name):
    return slot.read_json(p(root,name))

def jobs(root):
    result=[]
    for d in p(root,'jobs').iterdir():
        require(d.is_dir() and not d.is_symlink() and re.fullmatch(r'[1-2]',d.name) is not None,'JOB_DIRECTORY_INVALID')
        result.append(int(d.name))
    result.sort()
    require(result==list(range(1,len(result)+1)) and len(result)<=MAX_JOBS,'JOB_SEQUENCE_INVALID')
    return result

def j(i,name): return f'jobs/{i}/{name}.json'

def claim(root,i):
    a=read(root,j(i,'arm'))
    require(type(a) is dict and set(a)=={'issue','task_id','nonce'} and type(a['issue']) is int and a['issue']>12 and isinstance(a['task_id'],str) and re.fullmatch(r'AB7-SERVICE-[A-Z0-9-]{1,24}',a['task_id']) and isinstance(a['nonce'],str) and re.fullmatch(r'[a-f0-9]{32}',a['nonce']),'ARM_INVALID')
    return a

def pending(root):
    js=jobs(root)
    pending=[]
    for i in js:
        a=claim(root,i)
        if p(root,j(i,'released')).exists():
            require(read(root,j(i,'released'))==a,'RELEASE_MISMATCH')
        else: pending.append(i)
    require(len(pending)<=1 and (not pending or pending[0]==js[-1]),'MULTIPLE_PENDING')
    return pending[0] if pending else None

def prepared(root):
    require(read(root,'prepared.json')=={'version':1,'mode':'echo_only','max_jobs':MAX_JOBS},'NOT_PREPARED')

def permit(root):
    from agent_bridge.util import parse_iso
    if not p(root,'permit.json').exists(): return False
    d=read(root,'permit.json')
    require(type(d) is dict and set(d)=={'version','expires_at','max_jobs'} and d['version']==1 and d['max_jobs']==MAX_JOBS,'PERMIT_INVALID')
    return slot.now()<parse_iso(d['expires_at']) and len(jobs(root))<MAX_JOBS

def prepare(root):
    with rec.lock(root):
        pilot.empty(root)
        rows=rec.inventory(root,slot.now())
        for n in (11,12):
            r=next((x for x in rows if x['issue']==n),None)
            require(r is not None,'PILOT_ARCHIVE_MISSING')
            e=slot.read_json(slot.path(root,f'{rec.ARCHIVE}/lifecycle-{n}.json'))
            require(e['issue']==n and e['comment_id']==r['comment_id'],'PILOT_ARCHIVE_MISMATCH')
            release.validate_evidence(root,r,e['evidence'],slot.now())
        require(not slot.path(root,DIR).exists(),'SERVICE_ALREADY_PREPARED')
        slot.path(root,DIR).mkdir()
        p(root,'jobs').mkdir()
        put(root,'prepared.json',{'version':1,'mode':'echo_only','max_jobs':MAX_JOBS})
    print('PILOT_ARCHIVES: PASS; SLOT_EMPTY; SERVICE_PREPARED; DISPATCH_DISABLED; NO_NETWORK; NO_AI',flush=True)

def authorize(root):
    with rec.lock(root):
        prepared(root); pilot.empty(root)
        require(not jobs(root) and not p(root,'halt.json').exists(),'SERVICE_NOT_CLEAN')
        from agent_bridge.util import to_iso
        put(root,'permit.json',{'version':1,'expires_at':to_iso(slot.now()+dt.timedelta(hours=24)),'max_jobs':MAX_JOBS})
    print('AUTHORIZED; MAX_NEW_TASKS: 2; EXPIRES_IN_HOURS: 24',flush=True)

@contextmanager
def watcher_lock(root):
    path=p(root,'watch.lock')
    with path.open('a+b') as f:
        if os.name=='nt':
            import msvcrt
            if f.seek(0,os.SEEK_END)==0: f.write(b'0'); f.flush()
            f.seek(0)
            try: msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError: raise rec.Blocked('WATCHER_BUSY') from None
        else:
            import fcntl
            try: fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError: raise rec.Blocked('WATCHER_BUSY') from None
        try: yield
        finally:
            if os.name=='nt': f.seek(0); msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
            else: fcntl.flock(f.fileno(),fcntl.LOCK_UN)

def wait(root,name,seconds=300):
    until=time.monotonic()+seconds
    while not p(root,name).exists():
        require(not p(root,'halt.json').exists(),'SERVICE_HALTED')
        require(time.monotonic()<until,'HANDSHAKE_TIMEOUT')
        time.sleep(.5)
    return read(root,name)

def watch_cycle(root,i):
    a=claim(root,i)
    if p(root,j(i,'done')).exists(): return
    # Persist before waiting for Inbox; a restarted Watcher never launches again
    # if a previous Watcher claimed this cycle (even if no dispatch occurred).
    require(not p(root,j(i,'ready')).exists(),'WATCHER_PREVIOUS_ATTEMPT_UNCERTAIN')
    pilot.empty(root)
    put(root,j(i,'ready'),a)
    until=time.monotonic()+300
    while not slot.path(root,slot.IN).exists():
        require(not p(root,'halt.json').exists(),'SERVICE_HALTED')
        require(time.monotonic()<until,'INBOX_TIMEOUT')
        time.sleep(.5)
    require(slot.read_json(slot.path(root,slot.CLAIM))==a,'CLAIM_MISMATCH')
    t=slot.validate(slot.read_json(slot.path(root,slot.IN))['task'],slot.config(root),slot.now())
    require(t['task_id']==a['task_id'] and t['nonce']==a['nonce'],'TASK_MISMATCH')
    from agent_bridge.util import parse_iso
    require(not p(root,'halt.json').exists() and slot.now()<parse_iso(read(root,'permit.json')['expires_at']),'DISPATCH_NOT_AUTHORIZED')
    life.watch(root)
    s=slot.read_json(slot.path(root,life.STOP))
    require(all(s.get(k)==v for k,v in a.items()),'STOP_MISMATCH')
    put(root,j(i,'done'),{'claim':a,'stop':s})
    print('WATCH_DONE; ISSUE:',a['issue'],flush=True)
    # No active file access after DONE. Worker can safely release the slot.

def watch(root):
    prepared(root)
    with watcher_lock(root):
        print('SERVICE_WATCHER_READY',flush=True)
        while True:
            if p(root,'halt.json').exists(): time.sleep(POLL); continue
            i=pending(root)
            if i is not None:
                if not p(root,j(i,'done')).exists(): watch_cycle(root,i)
                # After DONE, wait for released ack; never touch active state.
            time.sleep(2)

def candidate(get,root,when):
    from agent_bridge.protocol import parse_block,ProtocolError
    def scoped(n=None):
        if n is not None: return get(n)
        out=[]
        for item in get():
            try: t=parse_block(item.get('body') or '')
            except (ProtocolError,ValueError,TypeError): continue
            if isinstance(t,dict) and isinstance(t.get('task_id'),str) and re.fullmatch(r'AB7-SERVICE-[A-Z0-9-]{1,24}',t['task_id']): out.append(item)
        return out
    item=slot.select(scoped,root,when)
    if item:
        n,t=item
        require(n>12,'OLD_ISSUE')
        require(not any(d['issue']==n or d['task_id']==t['task_id'] or d['nonce']==t['nonce'] for d in rec.inventory(root,when)),'ARCHIVED_IDENTITY_REPLAY')
    return item

def finish(root,i,get):
    a=claim(root,i)
    d=read(root,j(i,'done'))
    require(type(d) is dict and set(d)=={'claim','stop'} and d['claim']==a,'WATCH_DONE_MISMATCH')
    n=a['issue']; when=slot.now()
    ap=slot.path(root,f'{rec.ARCHIVE}/issue-{n}.json')
    lp=slot.path(root,f'{rec.ARCHIVE}/lifecycle-{n}.json')
    # Reconcile only an already posted remote result. Never post in recovery.
    if ap.exists(): record=rec.load_archive(root,ap,when)
    else: record=rec.reconcile(root,get,when,release=False)
    require(record is not None and all(record[k]==v for k,v in a.items()),'ARCHIVE_IDENTITY_MISMATCH')
    if lp.exists(): s=slot.read_json(lp)['evidence'][life.STOP]
    else: s=slot.read_json(slot.path(root,life.STOP))
    require(d['stop']==s,'WATCH_STOP_MISMATCH')
    release.release(root,get,when,n,record['comment_id'])
    pilot.empty(root)
    put(root,j(i,'released'),a)
    print('SERVICE_RELEASED; ISSUE:',n,flush=True)

def recover(root,get):
    i=pending(root)
    if i is None:
        require(not p(root,'staging').exists(),'INTERRUPTED_ARM_PREPARATION')
        pilot.empty(root); return False
    require(p(root,j(i,'done')).exists(),'RECOVERY_UNCERTAIN_NO_RETRY')
    finish(root,i,get)
    print('RECOVERY: PASS; NO_REDISPATCH; NO_REPOST',flush=True)
    return True

def cycle(root,get,item):
    n,t=item; i=len(jobs(root))+1
    require(permit(root) and i<=MAX_JOBS,'DISPATCH_NOT_AUTHORIZED')
    pilot.empty(root)
    a={'issue':n,'task_id':t['task_id'],'nonce':t['nonce']}
    # Publish the arm and its directory together; Watcher cannot see a half-arm.
    stage=p(root,'staging')
    require(not stage.exists(),'INTERRUPTED_ARM_PREPARATION')
    stage.mkdir()
    put(root,'staging/arm.json',a)
    stage.rename(p(root,f'jobs/{i}'))
    require(wait(root,j(i,'ready'))==a,'WATCH_READY_MISMATCH')
    # The permit is consumed by creating the job directory. Do not recheck the
    # job count here: the second allowed job is now already reserved.
    from agent_bridge.util import parse_iso
    require(slot.now()<parse_iso(read(root,'permit.json')['expires_at']),'PERMIT_EXPIRED')
    original=slot.select
    def pinned(g,r,w):
        def targeted(k=None):
            return g(k) if k is not None else [x for x in g() if x.get('number')==n]
        got=original(targeted,r,w)
        require(got==(n,t),'TASK_CHANGED_OR_COMPLETED')
        return got
    slot.select=pinned
    try: slot.transport(root)
    finally: slot.select=original
    rec.reconcile(root,get,slot.now(),release=False)
    wait(root,j(i,'done'),180)
    finish(root,i,get)

def worker(root,once=False):
    prepared(root)
    with rec.lock(root):
        # A halt receipt persists across reboot. Never clear it automatically.
        require(not p(root,'halt.json').exists(),'SERVICE_HALTED')
        get=rec.live_get()
        try:
            recover(root,get)
            print('SERVICE_WORKER_READY; NO_PROMPT',flush=True)
            while True:
                item=candidate(get,root,slot.now())
                if item is None: print('QUEUE_IDLE; DISPATCH: 0',flush=True)
                elif not permit(root): print('QUEUE_PENDING; DISPATCH_DISABLED',flush=True)
                else: cycle(root,get,item)
                if once: return
                time.sleep(POLL)
        except Exception:
            # No raw exceptions/credentials. Persist the stop before leaving.
            if not p(root,'halt.json').exists(): put(root,'halt.json',{'reason':'REVIEW_REQUIRED_NO_RETRY'})
            raise

def status(root):
    prepared(root); i=pending(root)
    print('SERVICE_STATUS; JOBS:',len(jobs(root)), '; PENDING:',i if i else 0,'; HALTED:',p(root,'halt.json').exists(),'; AUTHORIZED:',bool(permit(root)),flush=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=['prepare','authorize','watch','worker','check','status'])
    args=parser.parse_args()
    try:
        require(os.name=='nt' and (slot.ROOT/'agent_bridge'/'protocol.py').is_file(),'WRONG_WORKSPACE')
        sys.path.insert(0,str(slot.ROOT)); root=slot.ROOT
        if args.mode=='prepare': prepare(root)
        elif args.mode=='authorize': authorize(root)
        elif args.mode=='watch': watch(root)
        elif args.mode=='worker': worker(root)
        elif args.mode=='check':
            # No dispatch even if authorized. Only read queue and verify local state.
            with rec.lock(root):
                prepared(root); pilot.empty(root); require(pending(root) is None,'PENDING_JOB')
                item=candidate(rec.live_get(),root,slot.now())
                print('SERVICE_CHECK: PASS; CANDIDATE:',int(item is not None),'; DISPATCH: 0; GITHUB_WRITES: 0',flush=True)
        else: status(root)
        return 0
    except rec.Blocked as e:
        code=e.args[0] if e.args and isinstance(e.args[0],str) and re.fullmatch(r'[A-Z0-9_]{1,80}',e.args[0]) else 'REVIEW_REQUIRED'
        print('SERVICE_BLOCKED;',code,flush=True); return 3
    except Exception as e:
        # Fixed messages; never include error text from GitHub or subprocesses.
        print('SERVICE_BLOCKED;',type(e).__name__,flush=True); return 3
if __name__=='__main__': sys.exit(main())
