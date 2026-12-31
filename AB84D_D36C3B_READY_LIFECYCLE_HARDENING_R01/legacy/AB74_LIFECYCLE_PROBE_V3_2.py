"""AB74 V3.2 one-shot observer (single-line correlation fix). No PAT, no recycle, no retry.
V3.2 receipts are separate from all prior evidence. Hook logs contain fixed codes only.
Requires the unchanged AB7_SLOT_WORKER, AB74_LIFECYCLE_PROBE, and AB74_LIFECYCLE_PROBE_V2.
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace
import secrets
import re
import AB7_SLOT_WORKER as slot
import AB74_LIFECYCLE_PROBE as old
import AB74_LIFECYCLE_PROBE_V2 as v2

MARK='state/AB74V32_dispatch.json'
ID='state/AB74V32_conversation.json'
STOP='state/AB74V32_stop.json'
DONE='NO_TOOL_CALL'  # enum from local hooks.md as reported by Owner
CODES=frozenset('PAYLOAD_INVALID PAYLOAD_TOO_LARGE PAYLOAD_PARSE_FAILED TOOL_ERROR WORKSPACE_MISMATCH PROMPT_TYPE_INVALID NO_ACTIVE_MARKER MARKER_INVALID PROMPT_MISMATCH MARKER_PRESENT_PROMPT_MISMATCH ID_INVALID TOOL_MISMATCH ARGS_INVALID PATH_MISMATCH OVERWRITE_INVALID CONTENT_INVALID RESULT_MISMATCH RECEIPT_CONFLICT NOT_FULLY_IDLE TERMINATION_MISMATCH CONTINUATION_NOT_FALSE POST_RECEIPT_MISSING POST_RECEIPT_MISMATCH POST_ACCEPTED STOP_ACCEPTED HOOK_EXCEPTION'.split())

class Reject(ValueError):
    pass

def require(ok, code):
    if not ok: raise Reject(code)

def diag(root, mode, code):
    # No raw JSON, exception strings, path, transcript, marker, or IDs in diagnostics.
    if mode not in ('post','stop') or code not in CODES: raise ValueError('invalid_diagnostic')
    p=slot.path(root, 'state/AB74V32_'+mode+'_diag.log')
    if p.exists() and (not p.is_file() or p.stat().st_size>=16384): return
    line=dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')+' '+mode.upper()+' '+code+'\n'
    flags=os.O_WRONLY|os.O_CREAT|os.O_APPEND|getattr(os,'O_NOFOLLOW',0)
    fd=os.open(p,flags,0o600)
    try: os.write(fd,line.encode('ascii'))
    finally: os.close(fd)

def active(root):
    import re
    m=slot.read_json(slot.path(root,MARK))
    require(set(m)=={'issue','task_id','nonce','marker'} and isinstance(m['marker'],str) and re.fullmatch('[0-9a-f]{64}',m['marker']), 'MARKER_INVALID')
    require({k:m[k] for k in ('issue','task_id','nonce')}==old.identity(root),'MARKER_INVALID')
    return m

def prompt(marker):
    # Only locally generated hexadecimal text and the fixed pilot prompt.
    # Never send task fields, line breaks, or cmd metacharacters to the wrapper.
    if not isinstance(marker,str) or not re.fullmatch(r'[0-9a-f]{64}',marker):
        raise ValueError('invalid_dispatch_prompt')
    text = slot.PROMPT + ' Lifecycle correlation marker AB74-' + marker + '. Do not write the marker into the result.'
    if not re.fullmatch(r'[A-Za-z0-9 .,_;:/=\\-]+',text) or len(text)>2048:
        raise ValueError('invalid_dispatch_prompt')
    return text

def eligible(payload,root):
    require(isinstance(payload,dict),'PAYLOAD_INVALID')
    require(payload.get('error') in (None,''),'TOOL_ERROR')
    paths=payload.get('workspacePaths')
    require(isinstance(paths,list) and len(paths)==1 and isinstance(paths[0],str) and v2.norm(paths[0])==v2.norm(str(root)),'WORKSPACE_MISMATCH')
    inp=payload.get('lastUserInput')
    require(isinstance(inp,str),'PROMPT_TYPE_INVALID')
    require(slot.path(root,MARK).is_file(),'NO_ACTIVE_MARKER')
    m=active(root)
    require(inp==prompt(m['marker']),'MARKER_PRESENT_PROMPT_MISMATCH' if 'AB74-'+m['marker'] in inp else 'PROMPT_MISMATCH')
    try: cid=old.canonical_id(payload.get('conversationId'))
    except ValueError: raise Reject('ID_INVALID') from None
    return {**m,'conversationId':cid}

def post(payload,root):
    c=eligible(payload,root)
    tc=payload.get('toolCall')
    require(isinstance(tc,dict) and tc.get('name')=='write_file','TOOL_MISMATCH')
    a=tc.get('args')
    require(isinstance(a,dict),'ARGS_INVALID')
    require(isinstance(a.get('Path'),str) and v2.norm(a['Path'])==v2.norm(str(root/slot.OUT)),'PATH_MISMATCH')
    require(a.get('Overwrite') is False or a.get('Overwrite')=='false','OVERWRITE_INVALID')
    content=a.get('Content')
    require(isinstance(content,str) and len(content.encode())<=65536,'CONTENT_INVALID')
    from agent_bridge.protocol import load_json_strict
    try: parsed=load_json_strict(content)
    except Exception: raise Reject('CONTENT_INVALID') from None
    r,digest=v2.result_digest(root)
    require(parsed==r,'RESULT_MISMATCH')
    try: v2.same_or_put(root,ID,{**c,'result_sha256':digest})
    except Exception: raise Reject('RECEIPT_CONFLICT') from None
    return 'POST_ACCEPTED'

def stop(payload,root):
    c=eligible(payload,root)
    require(payload.get('fullyIdle') is True,'NOT_FULLY_IDLE')
    require(payload.get('terminationReason')==DONE,'TERMINATION_MISMATCH')
    require(payload.get('continuationActive') is False,'CONTINUATION_NOT_FALSE')
    p=slot.path(root,ID)
    require(p.is_file(),'POST_RECEIPT_MISSING')
    _,digest=v2.result_digest(root)
    expected={**c,'result_sha256':digest}
    require(slot.read_json(p)==expected,'POST_RECEIPT_MISMATCH')
    try: v2.same_or_put(root,STOP,{**expected,'fullyIdle':True,'terminationReason':DONE})
    except Exception: raise Reject('RECEIPT_CONFLICT') from None
    return 'STOP_ACCEPTED'

def handle(root,mode,raw):
    try:
        require(len(raw)<=262144,'PAYLOAD_TOO_LARGE')
        from agent_bridge.protocol import load_json_strict
        try: payload=load_json_strict(raw.decode('utf-8'))
        except Exception: raise Reject('PAYLOAD_PARSE_FAILED') from None
        code=(post if mode=='post' else stop)(payload,root)
    except Reject as e: code=e.args[0] if e.args and e.args[0] in CODES else 'HOOK_EXCEPTION'
    except Exception: code='HOOK_EXCEPTION'
    diag(root,mode,code)
    return code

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
        text=prompt(m['marker'])
        v2.put(root,MARK,m)
        p=subprocess.run([*args[:-1],text],**kwargs)
        if p.returncode: raise ValueError('dispatch_uncertain_no_retry')
        return p
    slot.subprocess=SimpleNamespace(run=run,DEVNULL=subprocess.DEVNULL)
    try: slot.watch(root)
    finally: slot.subprocess=original
    deadline=time.monotonic()+120
    while time.monotonic()<deadline:
        if slot.path(root,STOP).exists():
            c=slot.read_json(slot.path(root,ID)); s=slot.read_json(slot.path(root,STOP))
            _,digest=v2.result_digest(root)
            if c!={**active(root),'conversationId':old.canonical_id(c.get('conversationId')),'result_sha256':digest} or s!={**c,'fullyIdle':True,'terminationReason':DONE}: raise ValueError('receipt_mismatch')
            print('LIFECYCLE_PROBE_V3_2: PASS; NO_RECYCLE',flush=True); return
        time.sleep(1)
    raise ValueError('stop_receipt_missing_no_retry')

def main():
    mode=sys.argv[1] if len(sys.argv)==2 else ''
    if mode in ('post','stop'):
        try:
            if os.name!='nt': raise ValueError('wrong_environment')
            sys.path.insert(0,str(slot.ROOT))
            handle(slot.ROOT,mode,sys.stdin.buffer.read(262145))
        except Exception:
            # A fixed diagnostic on stderr if the status file itself cannot be written.
            print('AB74V32: HOOK_DIAGNOSTIC_FAILED',file=sys.stderr,flush=True)
        # PostToolUse expects an empty object; Stop requires a decision.
        # Explicit stop permits termination and never requests continuation.
        print('{}' if mode=='post' else '{"decision":"stop"}',flush=True); return 0
    try:
        if mode!='watch' or os.name!='nt' or not (slot.ROOT/'agent_bridge'/'protocol.py').is_file(): raise ValueError('wrong_environment')
        sys.path.insert(0,str(slot.ROOT)); watch(slot.ROOT); return 0
    except Exception as e:
        codes={'previous_probe_state','unexpected_dispatch','dispatch_uncertain_no_retry','receipt_mismatch','stop_receipt_missing_no_retry','wrong_environment','invalid_dispatch_prompt'}
        print('LIFECYCLE_PROBE_V3_2: BLOCKED; '+(str(e) if type(e) is ValueError and str(e) in codes else type(e).__name__),flush=True); return 3

if __name__=='__main__': sys.exit(main())
