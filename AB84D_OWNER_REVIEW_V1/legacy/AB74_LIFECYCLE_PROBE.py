"""AB7.4b one-shot lifecycle probe. No GitHub PAT, no queue writes/recycle.
Uses the existing verified Sidecar permissions; observes only the dispatched ID.
Never authorizes reuse of a slot. Run via Sidecar or workspace Stop hook only.
"""
import json, os, re, shutil, subprocess, sys, time, uuid
from pathlib import Path
import AB7_SLOT_WORKER as slot

ID_FILE = 'state/AB74_conversation.json'
STOP_FILE = 'state/AB74_stop.json'
UUID = r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'

def canonical_id(x):
    if not isinstance(x,str) or not re.fullmatch(UUID,x): raise ValueError('invalid_id')
    v=uuid.UUID(x)
    if not v.int: raise ValueError('invalid_id')
    return str(v)

def parse_id(raw):
    if not isinstance(raw,bytes) or len(raw)>65536: raise ValueError('unsupported_cli_output')
    s=raw.decode('utf-8').strip()
    try: d=json.loads(s)
    except ValueError: d=None
    if isinstance(d,dict):
        ids=[d[k] for k in ('id','conversationId','conversation_id') if k in d]
        if isinstance(d.get('conversation'),dict) and 'id' in d['conversation']: ids.append(d['conversation']['id'])
        if len(ids)==1: return canonical_id(ids[0])
        raise ValueError('unsupported_cli_output')
    m=re.fullmatch(r'(?:(?:Created conversation(?: with ID)?|Conversation ID|conversationId)\s*[:=]?\s*)?('+UUID+r')',s,re.IGNORECASE)
    if not m: raise ValueError('unsupported_cli_output')
    return canonical_id(m[1])

def identity(root):
    claim=slot.read_json(slot.path(root,slot.CLAIM))
    if set(claim)!={'issue','task_id','nonce'} or type(claim['issue']) is not int or claim['issue']<=0 or not re.fullmatch(r'AB7-[A-Z0-9-]{3,40}',claim['task_id']) or not re.fullmatch(r'[a-f0-9]{32}',claim['nonce']): raise ValueError('claim_invalid')
    t=slot.read_json(slot.path(root,slot.IN))['task']
    if (t['task_id'],t['nonce'])!=(claim['task_id'],claim['nonce']): raise ValueError('claim_mismatch')
    if slot.path(root,slot.DISPATCH).read_text(encoding='utf-8')!='one dispatch only; no retry\n': raise ValueError('dispatch_invalid')
    return claim

def watch(root):
    # The existing Windows-tested watch function performs every pre-dispatch gate.
    # Only the subprocess adapter is replaced; exactly one command, no retry.
    for f in (ID_FILE,STOP_FILE):
        if slot.path(root,f).exists(): raise ValueError('previous_probe_state')
    original=slot.subprocess
    from types import SimpleNamespace
    calls=0
    def run(args,**kwargs):
        nonlocal calls
        if calls or args[1:]!=['new-conversation','--model=flash','--title=AB7 fixed-slot Echo','--',slot.PROMPT]: raise ValueError('unexpected_dispatch')
        calls+=1
        claim=identity(root)
        kwargs['stdout']=subprocess.PIPE
        kwargs['stderr']=subprocess.DEVNULL
        p=subprocess.run(args,**kwargs)
        if p.returncode: raise ValueError('dispatch_uncertain_no_retry')
        try: cid=parse_id(p.stdout)
        except (ValueError,UnicodeError): raise ValueError('conversation_id_unverified_no_retry') from None
        slot.new_file(slot.path(root,ID_FILE),json.dumps({**claim,'conversationId':cid},sort_keys=True)+'\n')
        print('CONVERSATION_ID_CAPTURED',flush=True)
        return p
    slot.subprocess=SimpleNamespace(run=run,DEVNULL=subprocess.DEVNULL)
    try: slot.watch(root)
    finally: slot.subprocess=original
    # Probe does not clear state, post comments, or launch further agents.
    deadline=time.monotonic()+120
    while time.monotonic()<deadline:
        if slot.path(root,STOP_FILE).exists():
            d=slot.read_json(slot.path(root,STOP_FILE)); c=slot.read_json(slot.path(root,ID_FILE))
            if d=={**c,'fullyIdle':True,'terminationReason':'model_stop'}:
                print('LIFECYCLE_PROBE: PASS; NO_RECYCLE',flush=True); return
            raise ValueError('stop_receipt_mismatch')
        time.sleep(1)
    raise ValueError('stop_receipt_missing_no_retry')

def eligible(payload,root):
    if not isinstance(payload,dict) or payload.get('fullyIdle') is not True or payload.get('terminationReason')!='model_stop' or payload.get('error') not in (None,'') or payload.get('continuationActive',False) is not False: return None
    paths=payload.get('workspacePaths')
    if not isinstance(paths,list) or len(paths)!=1 or not isinstance(paths[0],str): return None
    if os.path.normcase(os.path.normpath(paths[0]))!=os.path.normcase(os.path.normpath(str(root))): return None
    try: return canonical_id(payload.get('conversationId'))
    except ValueError: return None

def observe(payload,root,wait=5):
    cid=eligible(payload,root)
    if not cid: return False
    # No logging unrelated conversations or payloads. A brief bounded wait for
    # CLI stdout handles a hook arriving just before the dispatch receipt.
    if not slot.path(root,slot.DISPATCH).is_file(): return False
    deadline=time.monotonic()+wait
    p=slot.path(root,ID_FILE)
    while not p.exists() and time.monotonic()<deadline: time.sleep(.1)
    if not p.exists(): return False
    c=slot.read_json(p)
    if c!={**identity(root),'conversationId':cid}: return False
    result={**c,'fullyIdle':True,'terminationReason':'model_stop'}
    out=slot.path(root,STOP_FILE)
    if out.exists(): return slot.read_json(out)==result
    try: slot.new_file(out,json.dumps(result,sort_keys=True)+'\n')
    except FileExistsError: return slot.read_json(out)==result
    return True

def main():
    mode=sys.argv[1] if len(sys.argv)==2 else ''
    if mode=='hook':
        # Never request continuation or override permissions, even on error.
        try:
            if os.name=='nt':
                sys.path.insert(0,str(slot.ROOT)); raw=sys.stdin.buffer.read(262145)
                if len(raw)<=262144: observe(json.loads(raw),slot.ROOT)
        except Exception: pass
        print('{"decision":"stop"}',flush=True); return 0
    try:
        if mode!='watch' or os.name!='nt' or not (slot.ROOT/'agent_bridge'/'protocol.py').is_file(): raise ValueError('wrong_environment')
        sys.path.insert(0,str(slot.ROOT)); watch(slot.ROOT); return 0
    except Exception as e:
        print('LIFECYCLE_PROBE: BLOCKED; '+(str(e) if type(e) is ValueError and str(e) in {'previous_probe_state','unexpected_dispatch','dispatch_uncertain_no_retry','conversation_id_unverified_no_retry','stop_receipt_mismatch','stop_receipt_missing_no_retry','wrong_environment'} else type(e).__name__),flush=True); return 3

if __name__=='__main__': sys.exit(main())
