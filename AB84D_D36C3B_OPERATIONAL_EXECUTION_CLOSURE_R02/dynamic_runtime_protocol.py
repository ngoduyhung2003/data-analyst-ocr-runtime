"""D3.6c2: historical fixture-only Echo intake. No network, I/O or authority.
Wire previews are expired in the real world. Never publish or dispatch them.
"""
from plan_protocol import (Invalid, need, fields, digest, canonical, timestamp,
                           check_fixture_receipt, OLD_TASKS, OLD_NONCES, REPO)
from safety_guard import clock_text, MARGIN
from decision_engine import decision, LOGIN, positive
from github_publisher import Publisher, payload

CUTOFF = timestamp('2021-01-01T00:00:00Z')

def bind(plan, receipt, now):
    clock_text(now)
    h = check_fixture_receipt(plan, receipt, now)
    need(timestamp(plan['expires_at']) <= CUTOFF, 'HISTORICAL_FIXTURE_ONLY')
    need(now + MARGIN < min(timestamp(plan['expires_at']), timestamp(receipt['expires_at'])), 'TIME_MARGIN')
    return h


def wire_preview(plan, receipt, step, now):
    h = bind(plan, receipt, now)
    need(step in ('A', 'B'), 'STEP')
    s = plan['steps']['AB'.index(step)]
    task = {'protocol_version':'1.0','project_id':'ai-agent-bridge',
            'task_id':s['task_id'],'nonce':s['nonce'],
            'sender':'chatgpt-master-supervisor','receiver':'antigravity-orchestrator',
            'task_type':'echo_ping','instructions':'Echo the nonce exactly. Produce only the protocol result for this test.',
            'allowed_scope':['echo','write:bridge_outbox'],'model_preference':'Gemini Flash',
            'expected_output':'A completed result with the exact echo_nonce.',
            'approval_required':False,'max_attempts':1,'expires_at':min(plan['expires_at'], receipt['expires_at']),'status':'queued',
            'checkpoint':{'step':0,'note':'AB7 fixed-slot Echo pilot.'}}
    return {'mode':'HISTORICAL_WIRE_PREVIEW_ONLY','plan_sha256':h,'step':step,
            'task':task,'live_authorized':False}


def check_wire_preview(plan, receipt, step, now, preview):
    need(canonical(preview)==canonical(wire_preview(plan,receipt,step,now)), 'WIRE_PREVIEW_MISMATCH')
    return True


def intake_preview(state, inventory, archive, now):
    """Pure recommendation after synthetic publisher readback. No reservations.
    All state, inventory and archive inputs are fixtures, not trusted LIVE proof.
    """
    def out(action,reason,**extra):
        return {'mode':'HISTORICAL_INTAKE_PREVIEW_ONLY','action':action,'reason':reason,
                'live_authorized':False,**extra}
    try:
        need(state['mode']=='FIXTURE_GUARD_ONLY' and state['revoked'] is False and state['halt_reason'] is None,'STATE_GATE')
        p,r,s=state['plan'],state['receipt'],state['snapshot'];h=bind(p,r,now)
        need(h==state['plan_sha256'] and now>=timestamp(state['clock']),'STATE_BINDING')
        need(state['pending'] is None,'UNSETTLED_RESERVATION')
        need(state['inventory_at'] is not None and timestamp(state['inventory_at'])<=now,'INVENTORY_TIME')
        d=decision(p,r,s,now);need(d['action']!='HALT','DECISION_HALT')
        fields(inventory,'mode repository plan_sha256 complete rows')
        need(inventory['mode']=='SYNTHETIC_INVENTORY_ONLY' and inventory['repository']==REPO and inventory['plan_sha256']==h and inventory['complete'] is True,'INVENTORY_BINDING')
        rows=inventory['rows'];need(type(rows) is list and len(rows)<=400,'INVENTORY_SIZE')
        ids=state['issue_ids'];need(type(ids) is list and len(ids)==2,'ISSUE_IDS')
        for i,row in enumerate(s['steps']):
            need((ids[i] is None if row['phase']=='NEW' else positive(ids[i])),'ISSUE_ID_BINDING')
            if row['proof'] is not None: need(ids[i]==row['proof']['issue_id'],'PROOF_ISSUE_ID')
        need(ids[0] is None or ids[1] is None or ids[0]!=ids[1],'DUPLICATE_ISSUE_ID')
        need(type(archive) is list and len(archive)<=400,'ARCHIVE_SHAPE')
        old_nums=set();old_ids=set();old_tasks=set(OLD_TASKS);old_nonces=set(OLD_NONCES)
        for a in archive:
            fields(a,'issue issue_id task_id nonce')
            need(positive(a['issue']) and positive(a['issue_id']) and type(a['task_id']) is str and type(a['nonce']) is str,'ARCHIVE_IDENTITY')
            need(a['issue'] not in old_nums and a['issue_id'] not in old_ids,'ARCHIVE_DUPLICATE')
            old_nums.add(a['issue']);old_ids.add(a['issue_id']);old_tasks.add(a['task_id']);old_nonces.add(a['nonce'])
        seen_n=set();seen_i=set();matched=[[],[]]
        for issue in rows:
            n,i=Publisher._identity(issue)
            need(n not in seen_n and i not in seen_i,'INVENTORY_DUPLICATE')
            seen_n.add(n);seen_i.add(i)
            content=issue['title']+'\n'+(issue['body'] or '')
            hits=[j for j,st in enumerate(p['steps']) if st['task_id'] in content or st['nonce'] in content or n==s['steps'][j]['issue'] or i==ids[j]]
            need(len(hits)<=1,'CROSS_STEP_COLLISION')
            if hits: matched[hits[0]].append(issue)
        for j,row in enumerate(s['steps']):
            found=matched[j];st=p['steps'][j]
            if row['phase']=='NEW':
                need(not found,'UNEXPECTED_FUTURE_ISSUE');continue
            need(len(found)==1,'MISSING_OR_DUPLICATE_STEP')
            item=found[0];n,i=Publisher._identity(item)
            need(n>16 and n==row['issue'] and i==ids[j],'ISSUE_READBACK_BINDING')
            need('pull_request' not in item and item['state']=='open' and type(item.get('user')) is dict and item['user'].get('login')==LOGIN,'ISSUE_POLICY')
            need(all(item[k]==v for k,v in payload(p,'AB'[j]).items()),'ISSUE_CONTENT')
            created=timestamp(item.get('created_at'))
            need(timestamp(p['created_at'])<=created<=now,'ISSUE_TIME')
            if j: need(created>=timestamp(s['steps'][0]['proof']['release']['released_at']),'B_BEFORE_A_RELEASE')
            count=0 if row['phase']=='IN_FLIGHT' else 1
            need(type(item.get('comments')) is int and item['comments']==count,'COMMENT_COUNT')
            if row['proof'] is not None: need(item['created_at']==row['proof']['issue_created_at'],'PROOF_TIME')
            if row['phase']!='RELEASED':
                need(n not in old_nums and i not in old_ids and st['task_id'] not in old_tasks and st['nonce'] not in old_nonces,'ARCHIVED_IDENTITY_REPLAY')
        if d['action']=='COMPLETE': return out('COMPLETE','BOTH_FIXTURE_STEPS_RELEASED')
        if d['action']=='PROPOSE_NEXT': return out('WAIT','AWAIT_PUBLISHER_READBACK')
        step=d['step'];row=s['steps']['AB'.index(step)]
        if row['phase']!='IN_FLIGHT' or row['attempts']['dispatch']!=0 or not s['slot_empty']:
            return out('WAIT','AWAIT_SLOT_OR_RESULT')
        return out('PROPOSE_INTAKE','FIXTURE_READBACK_MATCH',step=step,
                   claim={'issue':row['issue'],'issue_id':ids['AB'.index(step)],'task_id':row['task_id'],'nonce':row['nonce']},
                   preview=wire_preview(p,r,step,now))
    except (Invalid,KeyError,TypeError,ValueError,IndexError,AttributeError,OverflowError,RecursionError) as e:
        return out('HALT',str(e) if isinstance(e,Invalid) else 'INVALID_INPUT')
