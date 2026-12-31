"""D2.3 pure fixture-only decision policy. No I/O, dispatch or authority."""
from plan_protocol import (Invalid, need, fields, match, timestamp, digest,
                           check_fixture_receipt, REPO)
from datetime import datetime, timezone

PHASES = {'NEW','IN_FLIGHT','RESULT_CONFIRMED','RELEASED','UNCERTAIN','FAILED'}
ATTEMPTS = ('issue','dispatch','result')
LOGIN = 'ngoduyhung2003'

def positive(x): return type(x) is int and x > 0

def result_for(step, completed_at):
    # Normalized simulation only; the live adapter must check the complete wire schema.
    return {'task_id':step['task_id'], 'nonce':step['nonce'], 'status':'completed',
            'echo_nonce':step['nonce'], 'completed_at':completed_at, 'blocker':None,
            'evidence':[], 'model_actual':None}

def proof_check(p, step, row, now, released):
    q = row['proof']
    fields(q,'repository issue issue_id task_id nonce author comment_id comment_count issue_created_at comment_created_at result release')
    need(q['repository']==REPO and q['issue']==row['issue'] and positive(q['issue']) and positive(q['issue_id']), 'ISSUE_BINDING')
    need(q['task_id']==step['task_id'] and q['nonce']==step['nonce'], 'TASK_BINDING')
    need(q['author']==LOGIN and positive(q['comment_id']) and type(q['comment_count']) is int and q['comment_count']==1, 'COMMENT_IDENTITY')
    r=q['result']; fields(r,'task_id nonce status echo_nonce completed_at blocker evidence model_actual')
    need(r==result_for(step,r['completed_at']), 'RESULT_MISMATCH')
    created=timestamp(q['issue_created_at']); completed=timestamp(r['completed_at']); commented=timestamp(q['comment_created_at'])
    need(timestamp(p['created_at'])<=created<=completed<=commented<=now and commented<timestamp(p['expires_at']), 'RESULT_TIME')
    if released:
        s=q['release']; fields(s,'issue issue_id comment_id task_id nonce result_sha256 stop_confirmed slot_released released_at')
        expected={'issue':q['issue'],'issue_id':q['issue_id'],'comment_id':q['comment_id'],'task_id':step['task_id'],'nonce':step['nonce'],'result_sha256':digest(r),'stop_confirmed':True,'slot_released':True,'released_at':s['released_at']}
        need(s==expected and s['stop_confirmed'] is True and s['slot_released'] is True and all(positive(s[k]) for k in ('issue','issue_id','comment_id')), 'RELEASE_BINDING')
        release_time=timestamp(s['released_at']); need(commented<=release_time<=now and release_time<timestamp(p['expires_at']), 'RELEASE_TIME')
        return release_time
    need(q['release'] is None,'EARLY_RELEASE')
    return None

def decision(plan, receipt, snapshot, now):
    """Return simulation recommendation only. Never a write/dispatch permit."""
    def out(action, reason, step=None):
        return {'mode':'FIXTURE_DECISION_ONLY','action':action,'reason':reason,'step':step,'live_authorized':False}
    try:
        need(type(now) is datetime and now.tzinfo is not None and now.utcoffset()==timezone.utc.utcoffset(now),'CLOCK')
        h=check_fixture_receipt(plan,receipt,now)
        fields(snapshot,'mode plan_sha256 repository inventory_complete slot_empty halted steps')
        need(snapshot['mode']=='FIXTURE_ONLY' and snapshot['plan_sha256']==h and snapshot['repository']==REPO,'SNAPSHOT_BINDING')
        for k in ('inventory_complete','slot_empty','halted'): need(type(snapshot[k]) is bool,'SNAPSHOT_BOOLEAN')
        need(not snapshot['halted'],'HALT_LATCH')
        need(snapshot['inventory_complete'],'INVENTORY_INCOMPLETE')
        rows=snapshot['steps']; need(type(rows) is list and len(rows)==2,'SNAPSHOT_STEP_COUNT')
        totals={k:0 for k in ATTEMPTS}; ids=[]; comment_ids=[]; issue_ids=[]; previous_release=None
        for i,(s,row) in enumerate(zip(plan['steps'],rows)):
            fields(row,'step task_id nonce phase issue attempts proof')
            need(row['step']==s['step'] and row['task_id']==s['task_id'] and row['nonce']==s['nonce'],'ROW_BINDING')
            ph=row['phase']; need(type(ph) is str and ph in PHASES,'PHASE')
            a=row['attempts']; fields(a,'issue dispatch result')
            need(all(type(a[k]) is int and 0<=a[k]<=1 for k in ATTEMPTS),'ATTEMPT_LIMIT')
            need(a['result']<=a['dispatch']<=a['issue'],'ATTEMPT_ORDER')
            for k in ATTEMPTS: totals[k]+=a[k]
            if ph=='NEW':
                need(sum(a.values())==0 and row['issue'] is None and row['proof'] is None,'NEW_NOT_CLEAN')
            elif ph in ('UNCERTAIN','FAILED'):
                raise Invalid('UNCERTAIN_NO_RETRY' if ph=='UNCERTAIN' else 'FAILED_HOLD')
            else:
                need(positive(row['issue']) and a['issue']==1,'ACTIVE_ISSUE')
                ids.append(row['issue'])
                if ph=='IN_FLIGHT': need(row['proof'] is None,'UNEXPECTED_PROOF')
                else:
                    need(all(a[k]==1 for k in ATTEMPTS),'RESULT_ATTEMPTS')
                    rt=proof_check(plan,s,row,now,ph=='RELEASED')
                    q=row['proof']; comment_ids.append(q['comment_id']); issue_ids.append(q['issue_id'])
                    if i==1: need(previous_release is not None and timestamp(q['issue_created_at'])>=previous_release,'B_BEFORE_A_RELEASE')
                    if i==0: previous_release=rt
            if i==1 and ph!='NEW': need(rows[0]['phase']=='RELEASED','B_BEFORE_A_RELEASE')
        need(len(ids)==len(set(ids)) and len(comment_ids)==len(set(comment_ids)) and len(issue_ids)==len(set(issue_ids)),'DUPLICATE_IDENTITY')
        if len(ids)==2: need(ids[0]<ids[1],'ISSUE_ORDER')
        limits=plan['limits']; caps={'issue':limits['max_issue_posts'],'dispatch':limits['max_dispatches'],'result':limits['max_result_posts']}
        need(all(totals[k]<=caps[k] for k in ATTEMPTS) and totals['issue']<=limits['max_tasks'],'BUDGET')
        for row in rows:
            ph=row['phase']
            if ph=='RELEASED': continue
            if ph in ('IN_FLIGHT','RESULT_CONFIRMED'): return out('WAIT','AWAIT_RESULT_OR_RELEASE',row['step'])
            if not snapshot['slot_empty']: return out('WAIT','SLOT_BUSY',row['step'])
            need(all(totals[k]<caps[k] for k in ATTEMPTS) and totals['issue']<limits['max_tasks'],'BUDGET_EXHAUSTED')
            return out('PROPOSE_NEXT','PREAPPROVED_STEP_ONLY',row['step'])
        need(snapshot['slot_empty'],'FINAL_SLOT_NOT_EMPTY')
        return out('COMPLETE','BOTH_VERIFIED_RELEASED')
    except (Invalid, TypeError, ValueError, KeyError, OverflowError, RecursionError) as e:
        return out('HALT',str(e) if isinstance(e,Invalid) else 'INVALID_INPUT')
