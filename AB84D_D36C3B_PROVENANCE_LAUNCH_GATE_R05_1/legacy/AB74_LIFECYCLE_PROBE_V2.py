"""Bounded lifecycle probe, based on AB7.3 tested worker. No recycle or PAT.
Hook observations are evidence, not a security boundary. Never requests continuation.
"""
import hashlib, json, os, re, secrets, subprocess, sys, time
from types import SimpleNamespace
import AB7_SLOT_WORKER as slot
import AB74_LIFECYCLE_PROBE as old

MARK = 'state/AB74_dispatch.json'
ID = old.ID_FILE
STOP = old.STOP_FILE

def put(root, rel, data):
    slot.new_file(slot.path(root,rel), json.dumps(data,sort_keys=True)+'\n')

def same_or_put(root, rel, data):
    p=slot.path(root,rel)
    if not p.exists():
        try: put(root,rel,data)
        except (FileExistsError,RuntimeError):
            if not p.exists(): raise
    if slot.read_json(p)!=data: raise ValueError('conflicting_receipt')

def prompt(marker):
    return slot.PROMPT+'\nLifecycle correlation marker (do not write into result): AB74-'+marker

def active(root):
    m=slot.read_json(slot.path(root,MARK))
    if set(m)!={'issue','task_id','nonce','marker'} or not isinstance(m['marker'],str) or not re.fullmatch('[0-9a-f]{64}',m['marker']): raise ValueError('marker_invalid')
    if {k:m[k] for k in ('issue','task_id','nonce')}!=old.identity(root): raise ValueError('marker_identity_mismatch')
    return m

def norm(p):
    return os.path.normcase(os.path.normpath(p))

def eligible(payload,root):
    if not isinstance(payload,dict) or payload.get('error') not in (None,''): return None
    paths=payload.get('workspacePaths')
    if not isinstance(paths,list) or len(paths)!=1 or not isinstance(paths[0],str) or norm(paths[0])!=norm(str(root)): return None
    inp=payload.get('lastUserInput')
    if not isinstance(inp,str) or not inp.startswith(slot.PROMPT+'\nLifecycle correlation marker (do not write into result): AB74-'): return None
    if not slot.path(root,MARK).is_file(): return None
    m=active(root)
    if inp!=prompt(m['marker']): return None
    try: cid=old.canonical_id(payload.get('conversationId'))
    except ValueError: return None
    return {**m,'conversationId':cid}

def result_digest(root):
    r=slot.read_json(slot.path(root,slot.OUT))
    t=slot.read_json(slot.path(root,slot.IN))['task']
    slot.check_result(r,t,slot.now())
    return r, hashlib.sha256(json.dumps(r,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

def post(payload,root):
    c=eligible(payload,root)
    if not c: return False
    tc=payload.get('toolCall')
    if not isinstance(tc,dict) or tc.get('name')!='write_file': return False
    a=tc.get('args')
    if not isinstance(a,dict) or not isinstance(a.get('Path'),str) or norm(a['Path'])!=norm(str(root/slot.OUT)) or (a.get('Overwrite') is not False and a.get('Overwrite')!='false'): return False
    content=a.get('Content')
    if not isinstance(content,str) or len(content.encode())>65536: return False
    from agent_bridge.protocol import load_json_strict
    r,digest=result_digest(root)
    if load_json_strict(content)!=r: return False
    same_or_put(root,ID,{**c,'result_sha256':digest})
    return True

def stop(payload,root):
    c=eligible(payload,root)
    if not c or payload.get('fullyIdle') is not True or payload.get('terminationReason')!='model_stop' or payload.get('continuationActive',False) is not False: return False
    p=slot.path(root,ID)
    if not p.is_file(): return False
    _,digest=result_digest(root)
    expected={**c,'result_sha256':digest}
    if slot.read_json(p)!=expected: return False
    same_or_put(root,STOP,{**expected,'fullyIdle':True,'terminationReason':'model_stop'})
    return True

def watch(root):
    for rel in (MARK,ID,STOP):
        if slot.path(root,rel).exists(): raise ValueError('previous_probe_state')
    original=slot.subprocess
    calls=0
    def run(args,**kwargs):
        nonlocal calls
        if calls or args[1:]!=['new-conversation','--model=flash','--title=AB7 fixed-slot Echo','--',slot.PROMPT]: raise ValueError('unexpected_dispatch')
        calls+=1
        m={**old.identity(root),'marker':secrets.token_hex(32)}
        put(root,MARK,m)
        # Only locally generated marker is appended. Task data is never command text.
        p=subprocess.run([*args[:-1],prompt(m['marker'])],**kwargs)
        if p.returncode: raise ValueError('dispatch_uncertain_no_retry')
        return p
    slot.subprocess=SimpleNamespace(run=run,DEVNULL=subprocess.DEVNULL)
    try: slot.watch(root)
    finally: slot.subprocess=original
    deadline=time.monotonic()+120
    while time.monotonic()<deadline:
        if slot.path(root,STOP).exists():
            c=slot.read_json(slot.path(root,ID)); s=slot.read_json(slot.path(root,STOP))
            _,digest=result_digest(root)
            if c!={**active(root),'conversationId':old.canonical_id(c.get('conversationId')),'result_sha256':digest} or s!={**c,'fullyIdle':True,'terminationReason':'model_stop'}: raise ValueError('receipt_mismatch')
            print('LIFECYCLE_PROBE_V2: PASS; NO_RECYCLE',flush=True); return
        time.sleep(1)
    raise ValueError('stop_receipt_missing_no_retry')

def main():
    mode=sys.argv[1] if len(sys.argv)==2 else ''
    if mode in ('post','stop'):
        try:
            if os.name=='nt':
                sys.path.insert(0,str(slot.ROOT))
                raw=sys.stdin.buffer.read(262145)
                if len(raw)<=262144: (post if mode=='post' else stop)(json.loads(raw),slot.ROOT)
        except Exception: pass # no payload, credentials or transcript in logs
        print('{}' if mode=='post' else '{"decision":"stop"}',flush=True); return 0
    try:
        if mode!='watch' or os.name!='nt' or not (slot.ROOT/'agent_bridge'/'protocol.py').is_file(): raise ValueError('wrong_environment')
        sys.path.insert(0,str(slot.ROOT)); watch(slot.ROOT); return 0
    except Exception as e:
        codes={'previous_probe_state','unexpected_dispatch','dispatch_uncertain_no_retry','receipt_mismatch','stop_receipt_missing_no_retry','wrong_environment'}
        print('LIFECYCLE_PROBE_V2: BLOCKED; '+(str(e) if type(e) is ValueError and str(e) in codes else type(e).__name__),flush=True); return 3

if __name__=='__main__': sys.exit(main())
