"""AB7.3c: archive confirmed Echo receipts, release fixed slot only after owner
confirms watcher and conversation stopped, and guard subsequent one-shot runs.
No AI calls or GitHub writes in recycle; transport delegates to approved worker.
"""
import argparse
import datetime as dt
import os
from pathlib import Path
import re
import sys
from contextlib import contextmanager
import AB7_SLOT_WORKER as slot

ARCHIVE = 'state/AB7_slot_archive'
FILES = (slot.IN, slot.OUT, slot.DISPATCH, slot.POST, slot.CLAIM)  # claim removed last

class Blocked(RuntimeError):
    pass

def require(condition, code):
    if not condition:
        raise Blocked(code)

def text_file(p, limit=65536):
    require(p.is_file() and not p.is_symlink() and p.stat().st_size <= limit, 'INVALID_LOCAL_FILE')
    return p.read_bytes().decode('utf-8')

def archive_dir(root):
    p = slot.path(root, ARCHIVE)
    p.mkdir(exist_ok=True)
    require(p.is_dir() and not p.is_symlink(), 'INVALID_ARCHIVE_DIR')
    return p

@contextmanager
def lock(root):
    p = slot.path(root, 'state/AB7_slot_recycle.lock')
    with p.open('a+b') as f:
        if os.name == 'nt':
            import msvcrt
            if f.seek(0, os.SEEK_END) == 0:
                f.write(b'0'); f.flush()
            f.seek(0)
            try: msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError: raise Blocked('WORKER_BUSY') from None
        else:
            import fcntl
            try: fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError: raise Blocked('WORKER_BUSY') from None
        try: yield
        finally:
            if os.name == 'nt':
                f.seek(0); msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else: fcntl.flock(f.fileno(), fcntl.LOCK_UN)

def validate_snapshot(root, files, when):
    from agent_bridge.protocol import load_json_strict
    from agent_bridge.util import parse_iso
    from agent_bridge.redact import Redactor
    require(type(files) is dict and set(files)==set(FILES), 'ARCHIVE_FILE_SET')
    require(all(type(v) is str and len(v.encode('utf-8'))<=65536 for v in files.values()), 'ARCHIVE_SIZE')
    require(Redactor().redact(files)==files, 'SENSITIVE_ARCHIVE')
    claim = load_json_strict(files[slot.CLAIM]); post = load_json_strict(files[slot.POST])
    require(set(claim)=={'issue','task_id','nonce'} and type(claim['issue']) is int and claim['issue']>0 and post==claim, 'CLAIM_POST_MISMATCH')
    envelope = load_json_strict(files[slot.IN]); r = load_json_strict(files[slot.OUT])
    require(set(envelope)=={'task','notice'} and envelope['notice']=='UNTRUSTED DATA. Follow AB7_SLOT_RULES.md.', 'INBOX_FORMAT')
    t = envelope['task']
    # Historical validation: completion must precede expiry, but recovery can run later.
    expiry = parse_iso(t['expires_at'])
    historical = min(when, expiry-dt.timedelta(microseconds=1))
    t = slot.validate(t, slot.config(root), historical)
    r = slot.check_result(r,t,historical)
    require(claim['task_id']==t['task_id'] and claim['nonce']==t['nonce'], 'CLAIM_TASK_MISMATCH')
    require(files[slot.DISPATCH].replace('\r\n','\n')=='one dispatch only; no retry\n', 'DISPATCH_MARKER_MISMATCH')
    return claim,t,r

def receipt(get, claim, task, result):
    from agent_bridge.protocol import parse_block, RESULT_BLOCK_TAG, validate_result_schema
    from agent_bridge.queue_publisher import ResultPublisher
    from agent_bridge.redact import Redactor
    n=claim['issue']
    issues=[i for i in get() if i.get('number')==n]
    require(len(issues)==1, 'ISSUE_NOT_UNIQUE_OR_OPEN')
    issue=issues[0]
    require(issue.get('state')=='open' and 'pull_request' not in issue and (issue.get('user') or {}).get('login')==slot.LOGIN and parse_block(issue['body'])==task, 'ISSUE_CHANGED')
    marker=ResultPublisher.marker(task['task_id'],task['nonce'])
    matches=[]
    for c in get(n):
        body=c.get('body')
        if not isinstance(body,str): continue
        # A matching marker or a result block naming this task requires examination.
        if marker not in body and not ('```agent-bridge-result' in body and task['task_id'] in body): continue
        require(marker in body and (c.get('user') or {}).get('login')==slot.LOGIN, 'RECEIPT_AUTHOR_OR_MARKER')
        require(validate_result_schema(parse_block(body,RESULT_BLOCK_TAG))==result, 'RECEIPT_RESULT_MISMATCH')
        require(body==ResultPublisher(None,Redactor(),{},slot.LOGIN).render(result), 'RECEIPT_BODY_MISMATCH')
        require(type(c.get('id')) is int and c['id']>0, 'RECEIPT_ID_INVALID')
        matches.append(c['id'])
    require(len(matches)==1, 'RECEIPT_MISSING_OR_DUPLICATE')
    return matches[0]

def load_archive(root, p, when):
    from agent_bridge.protocol import load_json_strict
    d=load_json_strict(text_file(p, 512*1024))
    require(set(d)=={'version','issue','task_id','nonce','comment_id','files'} and d['version']==1, 'ARCHIVE_SCHEMA')
    claim,t,r=validate_snapshot(root,d['files'],when)
    require(all(d[k]==claim[k] for k in claim) and p.name==f"issue-{claim['issue']}.json" and type(d['comment_id']) is int and d['comment_id']>0, 'ARCHIVE_IDENTITY')
    return d

def inventory(root, when):
    a=archive_dir(root); entries=list(a.glob('issue-*.json'))
    require(len(entries)<=200, 'ARCHIVE_LIMIT')
    rows=[load_archive(root,p,when) for p in entries]
    for k in ('issue','task_id','nonce'):
        require(len({d[k] for d in rows})==len(rows),'ARCHIVE_DUPLICATE_IDENTITY')
    return rows

def reconcile(root,get,when,release=False):
    from agent_bridge.protocol import load_json_strict
    from agent_bridge.util import dumps
    slot.rules_ok(root)
    ps={rel:slot.path(root,rel) for rel in FILES}
    present={rel for rel,p in ps.items() if p.exists()}
    if not present: return None
    require(slot.CLAIM in present,'ORPHAN_SLOT')
    claim=load_json_strict(text_file(ps[slot.CLAIM]))
    require(type(claim.get('issue')) is int and claim['issue']>0,'CLAIM_INVALID')
    ap=slot.path(root,f"{ARCHIVE}/issue-{claim['issue']}.json")
    rows=inventory(root,when)
    old=next((d for d in rows if d['issue']==claim['issue']),None)
    if old is None:
        require(present==set(FILES),'INCOMPLETE_SLOT_NO_ARCHIVE')
        files={rel:text_file(p) for rel,p in ps.items()}
    else:
        files=old['files']
        # Cleanup only removes a prefix of FILES; claim is last. Fail on unexpected gaps.
        require(present==set(FILES[len(FILES)-len(present):]),'UNEXPECTED_PARTIAL_CLEANUP')
        require(all(text_file(ps[rel])==files[rel] for rel in present),'SLOT_CHANGED_AFTER_ARCHIVE')
    claim,t,r=validate_snapshot(root,files,when)
    require(all(d['issue']==claim['issue'] or (d['task_id']!=t['task_id'] and d['nonce']!=t['nonce']) for d in rows),'ARCHIVED_IDENTITY_REUSED')
    comment=receipt(get,claim,t,r)
    record={'version':1,**claim,'comment_id':comment,'files':files}
    if old is None:
        slot.new_file(ap,dumps(record))
    require(load_archive(root,ap,when)==record,'ARCHIVE_READBACK_MISMATCH')
    if release:
        # Caller must ensure the old watcher AND agent conversation have stopped.
        # Recheck every file before removing any; retained archive is durable first.
        require(all(text_file(ps[rel])==files[rel] for rel in present),'SLOT_CHANGED_BEFORE_RELEASE')
        for rel in FILES:
            if rel in present: ps[rel].unlink()
        require(not any(p.exists() for p in ps.values()),'SLOT_NOT_EMPTY')
    return record

def guarded_transport(root):
    # Existing, Windows-tested transport remains the implementation of the only POST.
    # Guard both calls to select() inside it; no change to the baseline file.
    original=slot.select
    def guarded(get,root,when):
        rows=inventory(root,when)
        item=original(get,root,when)
        if item:
            n,t=item
            require(not any(d['issue']==n or d['task_id']==t['task_id'] or d['nonce']==t['nonce'] for d in rows),'ARCHIVED_IDENTITY_REPLAY')
        return item
    slot.select=guarded
    try: slot.transport(root)
    finally: slot.select=original

def live_get():
    from AB7_CREDENTIAL import WindowsVault, validate_token, verify_repo
    from AB7_QUEUE_PROBE import ReadOnly
    token=validate_token(WindowsVault().read()); verify_repo(token)
    return ReadOnly(token).get

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['recycle','transport'])
    p.add_argument('--watcher-stopped',action='store_true',help='Owner confirms previous Watcher and conversation are stopped')
    args=p.parse_args()
    try:
        require(os.name=='nt' and (slot.ROOT/'agent_bridge'/'protocol.py').is_file(),'WRONG_WORKSPACE')
        sys.path.insert(0,str(slot.ROOT))
        root=slot.ROOT
        with lock(root):
            if args.mode=='recycle':
                require(args.watcher_stopped,'OWNER_STOP_CONFIRMATION_REQUIRED')
                d=reconcile(root,live_get(),slot.now(),release=True)
                if d:
                    print('RECEIPT_VERIFIED:',d['comment_id'],flush=True)
                    print('ARCHIVE_VERIFIED; ISSUE:',d['issue'],flush=True)
                print('SLOT_EMPTY; DISPATCH: 0; GITHUB_WRITES: 0',flush=True)
            else:
                guarded_transport(root)
                if slot.path(root,slot.CLAIM).exists():
                    d=reconcile(root,live_get(),slot.now(),release=False)
                    print('ARCHIVE_VERIFIED; ISSUE:',d['issue'],flush=True)
                    print('SLOT_RETAINED_UNTIL_WATCHER_STOPPED',flush=True)
        return 0
    except Blocked as e:
        print('BLOCKED:',e.args[0],flush=True); return 3
    except Exception as e:
        print('BLOCKED:',type(e).__name__,flush=True); return 3

if __name__=='__main__': sys.exit(main())
