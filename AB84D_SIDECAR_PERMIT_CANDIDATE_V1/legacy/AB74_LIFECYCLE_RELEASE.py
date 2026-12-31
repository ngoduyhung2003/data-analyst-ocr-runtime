"""AB7.4b bounded lifecycle-gated release. No agent invocation, no GitHub writes.
Requires owner-confirmed paused watcher for this pilot. Not an unattended daemon.
Preserves the original result archive and a separate immutable lifecycle archive.
"""
import argparse
import hashlib
import json
import re
import os
import sys
import AB7_SLOT_WORKER as slot
import AB7_SLOT_RECYCLE as rec
import AB74_LIFECYCLE_PROBE_V3_2 as life
import AB74_LIFECYCLE_PROBE as old

LIFE_FILES=(life.MARK,life.ID,life.STOP)

def validate_evidence(root, record, evidence, when):
    claim,t,r=rec.validate_snapshot(root,record['files'],when)
    rec.require(type(evidence) is dict and set(evidence)==set(LIFE_FILES),'LIFECYCLE_FILE_SET')
    m,c,s=(evidence[k] for k in LIFE_FILES)
    rec.require(type(m) is dict and set(m)==set(claim)|{'marker'} and all(m[k]==v for k,v in claim.items()) and isinstance(m['marker'],str) and re.fullmatch('[0-9a-f]{64}',m['marker']) is not None,'DISPATCH_CORRELATION_INVALID')
    rec.require(type(c) is dict,'POST_RECEIPT_INVALID')
    try: cid=old.canonical_id(c.get('conversationId'))
    except ValueError: raise rec.Blocked('CONVERSATION_ID_INVALID') from None
    digest=hashlib.sha256(json.dumps(r,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
    expected={**m,'conversationId':cid,'result_sha256':digest}
    rec.require(c==expected,'POST_RECEIPT_MISMATCH')
    rec.require(type(s) is dict and s.get('fullyIdle') is True and s=={**expected,'fullyIdle':True,'terminationReason':life.DONE},'STOP_RECEIPT_MISMATCH')
    return claim,t,r

def release(root,get,when,issue,comment):
    """Call under the existing recycle lock, with prior watcher paused and no new dispatch."""
    from agent_bridge.protocol import load_json_strict
    from agent_bridge.util import dumps
    rec.require(type(issue) is int and issue>0 and type(comment) is int and comment>0,'BAD_EXPECTED_ID')
    slot.rules_ok(root)
    rec.inventory(root,when)
    p=slot.path(root,f'{rec.ARCHIVE}/issue-{issue}.json')
    record=rec.load_archive(root,p,when)
    rec.require(record['issue']==issue and record['comment_id']==comment,'EXPECTED_RECEIPT_MISMATCH')
    lp=slot.path(root,f'{rec.ARCHIVE}/lifecycle-{issue}.json')
    ps={k:slot.path(root,k) for k in LIFE_FILES}
    current={k:slot.read_json(v) for k,v in ps.items() if v.exists()}
    active=any(slot.path(root,k).exists() for k in rec.FILES)
    if active:
        # A partial normal recycle keeps the claim until last. Never act on another task.
        claim=slot.read_json(slot.path(root,slot.CLAIM))
        rec.require(claim=={k:record[k] for k in ('issue','task_id','nonce')},'ACTIVE_SLOT_MISMATCH')
        rec.require(set(current)==set(LIFE_FILES),'LIFECYCLE_EVIDENCE_MISSING')
    if lp.exists():
        stored=load_json_strict(rec.text_file(lp,512*1024))
        rec.require(type(stored) is dict and set(stored)=={'version','issue','comment_id','evidence'} and type(stored['version']) is int and stored['version']==1 and stored['issue']==issue and stored['comment_id']==comment,'LIFECYCLE_ARCHIVE_MISMATCH')
        evidence=stored['evidence']
        rec.require(type(evidence) is dict and all(evidence.get(k)==v for k,v in current.items()),'LIFECYCLE_STATE_CHANGED')
    else:
        rec.require(active and set(current)==set(LIFE_FILES),'LIFECYCLE_EVIDENCE_MISSING')
        evidence=current
        stored={'version':1,'issue':issue,'comment_id':comment,'evidence':evidence}
    claim,t,r=validate_evidence(root,record,evidence,when)
    # Live confirmation: read only, no re-post even after an uncertain previous response.
    rec.require(rec.receipt(get,claim,t,r)==comment,'GITHUB_RECEIPT_CHANGED')
    if not lp.exists(): slot.new_file(lp,dumps(stored))
    rec.require(load_json_strict(rec.text_file(lp,512*1024))==stored,'LIFECYCLE_ARCHIVE_READBACK_MISMATCH')
    # Keep lifecycle receipts until the original slot is fully released. Original
    # reconcile validates its archive and remote receipt again before unlinking.
    if active:
        rec.require(all(slot.read_json(ps[k])==evidence[k] for k in LIFE_FILES),'LIFECYCLE_STATE_CHANGED')
        out=rec.reconcile(root,get,when,release=True)
        rec.require(out==record,'SLOT_ARCHIVE_MISMATCH')
    rec.require(not any(slot.path(root,k).exists() for k in rec.FILES),'SLOT_NOT_EMPTY')
    # Recover from interruption while removing archived lifecycle receipts.
    for k,p in ps.items():
        if p.exists():
            rec.require(slot.read_json(p)==evidence[k],'LIFECYCLE_STATE_CHANGED')
    for k,p in ps.items():
        if p.exists(): p.unlink()
    rec.require(not any(p.exists() for p in ps.values()),'LIFECYCLE_STATE_NOT_EMPTY')
    return stored

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--issue',required=True,type=int)
    p.add_argument('--comment',required=True,type=int)
    p.add_argument('--watcher-paused',action='store_true',help='Owner confirms Watcher paused; no other writer running')
    a=p.parse_args()
    try:
        rec.require(a.watcher_paused,'OWNER_PAUSE_CONFIRMATION_REQUIRED')
        rec.require(os.name=='nt' and (slot.ROOT/'agent_bridge'/'protocol.py').is_file(),'WRONG_WORKSPACE')
        sys.path.insert(0,str(slot.ROOT))
        with rec.lock(slot.ROOT):
            release(slot.ROOT,rec.live_get(),slot.now(),a.issue,a.comment)
        print('LIFECYCLE_RECEIPTS: PASS',flush=True)
        print('LIFECYCLE_ARCHIVE_VERIFIED; ISSUE:',a.issue,flush=True)
        print('GITHUB_RECEIPT_VERIFIED:',a.comment,flush=True)
        print('SLOT_EMPTY; DISPATCH: 0; GITHUB_WRITES: 0',flush=True)
        return 0
    except rec.Blocked as e:
        print('BLOCKED:',e.args[0],flush=True); return 3
    except Exception as e:
        print('BLOCKED:',type(e).__name__,flush=True); return 3

if __name__=='__main__': sys.exit(main())
