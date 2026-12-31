"""D2.4 offline safety ledger; no transport, credentials, LIVE permit or AI.
All evidence and clock arguments are synthetic. A reservation is NOT authorization.
"""
import copy
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from plan_protocol import (Invalid, need, fields, digest, canonical, load,
                           timestamp, check_fixture_receipt, REPO)
from decision_engine import decision, positive

ACTIONS = {'issue':'max_issue_posts','dispatch':'max_dispatches','result':'max_result_posts'}
READ_CAP = 12
MARGIN = timedelta(seconds=30)


def clock_text(now):
    need(type(now) is datetime and now.tzinfo is not None and now.utcoffset()==timedelta(0)
         and now.microsecond==0, 'FIXTURE_UTC_CLOCK')
    return now.strftime('%Y-%m-%dT%H:%M:%SZ')


def clean_snapshot(p):
    return {'mode':'FIXTURE_ONLY','plan_sha256':digest(p),'repository':REPO,
            'inventory_complete':False,'slot_empty':True,'halted':False,
            'steps':[{**{k:s[k] for k in ('step','task_id','nonce')},'phase':'NEW',
                      'issue':None,'attempts':dict.fromkeys(ACTIONS,0),'proof':None} for s in p['steps']]}

class Guard:
    def __init__(self, path):
        self.path=Path(path).resolve()

    @classmethod
    def initialize(cls,path,plan,receipt,now):
        """Explicit creation only. Never silently recreate a missing ledger."""
        t=clock_text(now); h=check_fixture_receipt(plan,receipt,now)
        g=cls(path)
        fd=os.open(g.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600); os.close(fd)
        with g._tx() as c:
            c.execute('CREATE TABLE journal(seq INTEGER PRIMARY KEY, previous TEXT NOT NULL, event TEXT NOT NULL, payload BLOB NOT NULL, hash TEXT NOT NULL)')
            s={'mode':'FIXTURE_GUARD_ONLY','plan':plan,'receipt':receipt,'plan_sha256':h,
               'clock':t,'snapshot':clean_snapshot(plan),'pending':None,'halt_reason':None,
               'revoked':False,'reads':0,'issue_ids':[None,None],'inventory_at':None}
            g._append(c,0,'0'*64,'INIT',s)
        return g

    @contextmanager
    def _tx(self):
        # mode=rw prevents accidental reinitialization. No network or external effects.
        c=sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,timeout=1,isolation_level=None)
        try:
            c.execute('PRAGMA synchronous=FULL')
            c.execute('BEGIN IMMEDIATE')
            yield c
            c.commit()
        except BaseException:
            c.rollback(); raise
        finally: c.close()

    @staticmethod
    def _append(c,seq,prev,event,s):
        raw=canonical(s); need(len(raw)<=16384,'STATE_SIZE')
        h=digest({'seq':seq,'previous':prev,'event':event,'payload':s})
        c.execute('INSERT INTO journal VALUES(?,?,?,?,?)',(seq,prev,event,raw,h))

    @staticmethod
    def _read(c):
        prev='0'*64; last=None
        for i,(seq,link,event,raw,h) in enumerate(c.execute('SELECT * FROM journal ORDER BY seq')):
            s=load(raw)
            need(seq==i and link==prev and digest({'seq':seq,'previous':link,'event':event,'payload':s})==h,'JOURNAL_INTEGRITY')
            prev=h; last=(seq,h,s)
        need(last is not None,'JOURNAL_EMPTY')
        s=last[2]; need(s['mode']=='FIXTURE_GUARD_ONLY' and s['plan_sha256']==digest(s['plan'])==s['receipt']['plan_sha256'],'STATE_BINDING')
        return last

    def inspect(self):
        with self._tx() as c: return self._read(c)[2]

    def _change(self,event,now,fn,gate=True):
        t=clock_text(now)
        with self._tx() as c:
            seq,h,s=self._read(c)
            need(now>=timestamp(s['clock']),'CLOCK_ROLLBACK')
            if gate:
                need(not s['revoked'] and s['halt_reason'] is None,'STOP_LATCHED')
                check_fixture_receipt(s['plan'],s['receipt'],now)
            s['clock']=t
            result=fn(s,seq+1)
            self._append(c,seq+1,h,event,s)
            return result

    @staticmethod
    def _halt(s,reason):
        if s['halt_reason'] is None: s['halt_reason']=reason
        s['snapshot']['halted']=True

    def stop(self,now):
        def op(s,_): s['revoked']=True; self._halt(s,'OWNER_STOP_SIMULATED')
        self._change('STOP',now,op,False)

    def recover(self,now):
        """On restart with a reserved but unsettled operation, stop. No resend."""
        def op(s,_):
            if s['pending'] is not None: self._halt(s,'UNSETTLED_RESERVATION_NO_RETRY')
            elif now>=timestamp(s['receipt']['expires_at']): self._halt(s,'EXPIRED')
            return s['halt_reason']
        return self._change('RECOVER',now,op,False)

    def observe_inventory(self,now,complete,slot_empty):
        """Charge one simulated GET; real adapter must reserve before HTTP GET in D3."""
        def op(s,_):
            need(s['pending'] is None,'PENDING_RESERVATION')
            need(type(complete) is bool and type(slot_empty) is bool,'OBSERVATION_TYPE')
            if s['reads']>=READ_CAP:
                self._halt(s,'READ_BUDGET'); return False
            s['reads']+=1; s['inventory_at']=clock_text(now)
            s['snapshot']['inventory_complete']=complete;s['snapshot']['slot_empty']=slot_empty
            if not complete: self._halt(s,'INVENTORY_INCOMPLETE')
            return complete
        return self._change('INVENTORY_FIXTURE',now,op)

    def reserve(self,step,action,now):
        """Durably hold one attempt before any simulated effect. No execution here."""
        def op(s,seq):
            need(s['pending'] is None,'PENDING_RESERVATION')
            need(step in ('A','B') and action in ACTIONS,'UNKNOWN_ACTION')
            need(now+MARGIN<min(timestamp(s['plan']['expires_at']),timestamp(s['receipt']['expires_at'])),'TIME_MARGIN')
            need(s['inventory_at'] is not None and now-timestamp(s['inventory_at'])<=MARGIN,'STALE_INVENTORY')
            snap=s['snapshot']; p=s['plan']; r=snap['steps']['AB'.index(step)]; a=r['attempts']
            d=decision(p,s['receipt'],snap,now)
            need(d['action']!='HALT','DECISION_HALT:'+d['reason'])
            need(a[action]==0,'ATTEMPT_ALREADY_USED')
            need(sum(x['attempts'][action] for x in snap['steps'])<p['limits'][ACTIONS[action]],'ACTION_BUDGET')
            if action=='issue':
                need(d['action']=='PROPOSE_NEXT' and d['step']==step,'NOT_NEXT_STEP')
                need(sum(x['attempts']['issue'] for x in snap['steps'])<p['limits']['max_tasks'],'TASK_BUDGET')
            else:
                need(r['phase']=='IN_FLIGHT' and d['action']=='WAIT' and d['step']==step,'NOT_ACTIVE_STEP')
                need(a['issue']==1 and (action=='dispatch' or a['dispatch']==1),'ACTION_ORDER')
                if action=='dispatch': need(snap['slot_empty'],'SLOT_BUSY')
            ticket={'mode':'SIMULATED_RESERVATION_NOT_AUTHORIZATION','plan_sha256':s['plan_sha256'],
                    'sequence':seq,'step':step,'action':action}
            s['pending']=ticket
            return copy.deepcopy(ticket)
        return self._change('RESERVE_FIXTURE',now,op)

    def settle(self,ticket,now,outcome,evidence=None):
        """Unknown/failure retains reservation and latches stop. Never refund attempts."""
        def op(s,_):
            need(s['pending'] is not None and canonical(ticket)==canonical(s['pending']),'TICKET_MISMATCH')
            need(outcome in ('CONFIRMED','UNCERTAIN','FAILED'),'OUTCOME')
            if outcome!='CONFIRMED': self._halt(s,outcome+'_NO_RETRY'); return False
            i='AB'.index(ticket['step']); r=s['snapshot']['steps'][i]; action=ticket['action']
            # Validate on a copy: invalid evidence is preserved as a stopped reservation.
            candidate=copy.deepcopy(s); row=candidate['snapshot']['steps'][i]; a=row['attempts']
            try:
                a[action]=1
                if action=='issue':
                    fields(evidence,'issue issue_id task_id nonce')
                    need(positive(evidence['issue']) and positive(evidence['issue_id']) and evidence['task_id']==row['task_id'] and evidence['nonce']==row['nonce'],'ISSUE_EVIDENCE')
                    need(evidence['issue_id'] not in candidate['issue_ids'],'ISSUE_ID_DUPLICATE')
                    row.update(phase='IN_FLIGHT',issue=evidence['issue']); candidate['issue_ids'][i]=evidence['issue_id']
                elif action=='dispatch':
                    fields(evidence,'mode task_id nonce')
                    need(evidence=={'mode':'MOCK_DISPATCH_ACK','task_id':row['task_id'],'nonce':row['nonce']},'DISPATCH_EVIDENCE')
                    candidate['snapshot']['slot_empty']=False
                else:
                    need(type(evidence) is dict and positive(evidence.get('issue_id')) and evidence['issue_id']==candidate['issue_ids'][i],'ISSUE_ID_BINDING')
                    row.update(phase='RESULT_CONFIRMED',proof=copy.deepcopy(evidence))
                d=decision(candidate['plan'],candidate['receipt'],candidate['snapshot'],now)
                need(d['action']!='HALT','EVIDENCE:'+d['reason'])
            except (Invalid,KeyError,TypeError,ValueError,OverflowError,RecursionError):
                self._halt(s,'INVALID_EVIDENCE_NO_RETRY'); return False
            candidate['pending']=None;s.update(candidate);return True
        return self._change('SETTLE_FIXTURE',now,op)

    def release(self,step,now,proof):
        def op(s,_):
            need(s['pending'] is None,'PENDING_RESERVATION');need(step in ('A','B'),'STEP')
            i='AB'.index(step); candidate=copy.deepcopy(s); row=candidate['snapshot']['steps'][i]
            need(row['phase']=='RESULT_CONFIRMED','NOT_RESULT_CONFIRMED')
            row['phase']='RELEASED'; row['proof']['release']=copy.deepcopy(proof);candidate['snapshot']['slot_empty']=True
            d=decision(candidate['plan'],candidate['receipt'],candidate['snapshot'],now)
            if d['action']=='HALT': self._halt(s,'INVALID_RELEASE');return False
            s.update(candidate);return True
        return self._change('RELEASE_FIXTURE',now,op)

    def budget(self):
        s=self.inspect(); used={a:sum(r['attempts'][a] for r in s['snapshot']['steps']) for a in ACTIONS}
        if s['pending'] is not None: used[s['pending']['action']]+=1
        return {**used,'tasks':used['issue'],'reads':s['reads'],'live_authorized':False}
