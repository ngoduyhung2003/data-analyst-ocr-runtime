"""D3.3 offline-only evidence adapter. No network, subprocess, filesystem access
or executable task serialization. All input receipts are synthetic, not authority.
The original AB84 runtime is not imported or modified.
"""
import json
import uuid
from plan_protocol import (need, fields, match, digest, timestamp, canonical,
                           check_fixture_receipt, REPO)
from decision_engine import positive, LOGIN, result_for, proof_check
from github_publisher import BASE, REPO_URL, payload
from safety_guard import clock_text

ACTIVE = ('inbox/AB7-SLOT.task.json','outbox/AB7-SLOT.result.json',
          'state/AB7_SLOT_DISPATCH.started','state/AB7_SLOT_POST.started',
          'state/AB7_SLOT_TRANSPORT.started','state/AB74V32_dispatch.json',
          'state/AB74V32_conversation.json','state/AB74V32_stop.json')

def binding(state, step, now, phase):
    clock_text(now)
    need(state['mode']=='FIXTURE_GUARD_ONLY' and step in ('A','B'),'FIXTURE_ONLY')
    p=state['plan']; h=check_fixture_receipt(p,state['receipt'],now)
    need(h==state['plan_sha256'] and now>=timestamp(state['clock']),'STATE_BINDING')
    need(not state['revoked'] and not state['halt_reason'],'STOP_LATCHED')
    i='AB'.index(step); row=state['snapshot']['steps'][i]; s=p['steps'][i]
    need(row['phase']==phase and row['task_id']==s['task_id'] and row['nonce']==s['nonce'],'ROW_BINDING')
    need(positive(row['issue']) and positive(state['issue_ids'][i]),'ISSUE_BINDING')
    if i: need(state['snapshot']['steps'][0]['phase']=='RELEASED','B_BEFORE_A_RELEASE')
    return p,s,row,state['issue_ids'][i]

def claim_for(row):
    return {k:row[k] for k in ('issue','task_id','nonce')}

def expected_wire(s,completed_at):
    return {'protocol_version':'1.0','project_id':'ai-agent-bridge','task_id':s['task_id'],
            'nonce':s['nonce'],'sender':'antigravity-orchestrator','receiver':'chatgpt-master-supervisor',
            'status':'completed','completed_at':completed_at,'model_actual':None,
            'result':{'echo_nonce':s['nonce']},'evidence':[],'blocker':None}

def result_body(r):
    # Exact original ResultPublisher.render formatting, evaluated on synthetic data only.
    return ('**Agent Bridge result** - `%s` for `%s`\n<!-- agent-bridge:result task_id=%s nonce=%s -->\n'
            '```agent-bridge-result\n%s\n```\n') % (r['status'],r['task_id'],r['task_id'],r['nonce'],json.dumps(r,sort_keys=True,indent=2,ensure_ascii=True))

def normalize_result(state,step,now,bundle):
    p,s,row,iid=binding(state,step,now,'IN_FLIGHT')
    need(row['attempts']=={'issue':1,'dispatch':1,'result':0},'ATTEMPTS')
    ticket=state['pending'];need(type(ticket) is dict and ticket['step']==step and ticket['action']=='result','RESULT_NOT_RESERVED')
    fields(bundle,'mode plan_sha256 inventory_complete claim post_claim dispatch_marker issue comments wire_result')
    need(bundle['mode']=='SYNTHETIC_RUNTIME_EVIDENCE' and bundle['plan_sha256']==digest(p) and bundle['inventory_complete'] is True,'FIXTURE_BINDING')
    claim=claim_for(row)
    need(canonical(bundle['claim'])==canonical(claim)==canonical(bundle['post_claim']),'CLAIM_MISMATCH')
    need(bundle['dispatch_marker']=='one dispatch only; no retry\n','DISPATCH_MARKER')
    issue=bundle['issue']; n=row['issue']
    need(type(issue) is dict and positive(issue.get('number')) and positive(issue.get('id')) and issue['number']==n and issue['id']==iid,'ISSUE_ID')
    need(issue.get('repository_url')==REPO_URL and issue.get('url')==BASE+'/'+str(n) and issue.get('state')=='open' and 'pull_request' not in issue,'ISSUE_SCOPE')
    need(type(issue.get('user')) is dict and issue['user'].get('login')==LOGIN,'ISSUE_AUTHOR')
    expected=payload(p,step)
    need(all(issue.get(k)==v for k,v in expected.items()),'ISSUE_CONTENT')
    need(type(issue.get('comments')) is int and issue['comments']==1,'COMMENT_COUNT')
    r=bundle['wire_result']; fields(r,'protocol_version project_id task_id nonce sender receiver status completed_at model_actual result evidence blocker')
    need(canonical(r)==canonical(expected_wire(s,r['completed_at'])),'WIRE_RESULT')
    comments=bundle['comments'];need(type(comments) is list and len(comments)==1,'COMMENT_COUNT')
    c=comments[0];need(type(c) is dict and positive(c.get('id')) and c.get('issue_url')==issue['url'],'COMMENT_ID')
    need(type(c.get('user')) is dict and c['user'].get('login')==LOGIN and c.get('body')==result_body(r),'COMMENT_BODY_OR_AUTHOR')
    need(c.get('updated_at')==c.get('created_at'),'COMMENT_EDITED')
    q={'repository':REPO,'issue':n,'issue_id':iid,'task_id':s['task_id'],'nonce':s['nonce'],'author':LOGIN,
       'comment_id':c['id'],'comment_count':1,'issue_created_at':issue['created_at'],'comment_created_at':c['created_at'],
       'result':result_for(s,r['completed_at']),'release':None}
    proof_check(p,s,{**row,'proof':q},now,False)
    if step=='B':
        need(timestamp(q['issue_created_at'])>=timestamp(state['snapshot']['steps'][0]['proof']['release']['released_at']),'B_BEFORE_A_RELEASE')
    return q

def normalize_release(state,step,now,bundle):
    p,s,row,iid=binding(state,step,now,'RESULT_CONFIRMED')
    need(state['pending'] is None,'PENDING_RESERVATION')
    q=row['proof'];proof_check(p,s,row,now,False)
    fields(bundle,'mode plan_sha256 archive lifecycle released_claim active_inventory released_at')
    need(bundle['mode']=='SYNTHETIC_RUNTIME_EVIDENCE' and bundle['plan_sha256']==digest(p),'FIXTURE_BINDING')
    claim=claim_for(row); a=bundle['archive']; l=bundle['lifecycle']
    fields(a,'version issue issue_id task_id nonce comment_id wire_result')
    wire=expected_wire(s,q['result']['completed_at'])
    need(canonical(a)==canonical({'version':1,**claim,'issue_id':iid,'comment_id':q['comment_id'],'wire_result':wire}),'ARCHIVE_BINDING')
    fields(l,'version issue comment_id marker conversation stop')
    need(type(l['version']) is int and l['version']==1 and positive(l['issue']) and l['issue']==row['issue'] and positive(l['comment_id']) and l['comment_id']==q['comment_id'],'LIFECYCLE_BINDING')
    m=l['marker'];fields(m,'issue task_id nonce marker');need(canonical({k:m[k] for k in claim})==canonical(claim) and match(m['marker'],r'[a-f0-9]{64}'),'MARKER_BINDING')
    c=l['conversation'];fields(c,'issue task_id nonce marker conversationId result_sha256')
    cid=c['conversationId'];need(match(cid,r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}') and uuid.UUID(cid).int!=0,'CONVERSATION_ID')
    # Original lifecycle hashes the FULL wire result, not the normalized decision proof.
    import hashlib
    full_hash=hashlib.sha256(json.dumps(wire,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
    expected={**m,'conversationId':cid,'result_sha256':full_hash}
    need(canonical(c)==canonical(expected),'CONVERSATION_BINDING')
    need(canonical(l['stop'])==canonical({**expected,'fullyIdle':True,'terminationReason':'NO_TOOL_CALL'}),'STOP_BINDING')
    need(canonical(bundle['released_claim'])==canonical(claim),'RELEASE_CLAIM')
    fields(bundle['active_inventory'],' '.join(ACTIVE))
    need(all(v is False for v in bundle['active_inventory'].values()),'SLOT_NOT_EMPTY')
    release={'issue':row['issue'],'issue_id':iid,'comment_id':q['comment_id'],'task_id':s['task_id'],'nonce':s['nonce'],
             'result_sha256':digest(q['result']),'stop_confirmed':True,'slot_released':True,'released_at':bundle['released_at']}
    proof_check(p,s,{**row,'proof':{**q,'release':release}},now,True)
    return release
