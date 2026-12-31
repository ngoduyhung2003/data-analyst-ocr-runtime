"""D3.4 fixture-only local authorization/independent anchor contract.
No LIVE permit, real Owner authentication, transport, or OS credential access.
The separate authority database is a trusted fixture store, not a security boundary
against its own OS user. Never auto-initialize, repair, or retry an interrupted tick.
"""
import sqlite3
import os
import secrets
from pathlib import Path
from contextlib import contextmanager
from datetime import timedelta
from plan_protocol import canonical, load, need, digest, timestamp, check_fixture_receipt
from safety_guard import Guard, clock_text, MARGIN
from integration_core import IntegrationCore, MockBackend

MODE = 'FIXTURE_OWNER_APPROVAL_NOT_LIVE'

def anchor(guard):
    need(type(guard) is Guard, 'FIXTURE_GUARD_ONLY')
    with guard._tx() as c:
        seq, h, state = guard._read(c)
        return {'seq':seq,'hash':h}, state

def challenge(guard, now):
    a,s=anchor(guard); h=check_fixture_receipt(s['plan'],s['receipt'],now)
    need(a['seq']==0 and s['pending'] is None and not s['revoked'] and not s['halt_reason'], 'NOT_PRISTINE')
    need(now>=timestamp(s['clock']), 'CLOCK_ROLLBACK')
    need(now+MARGIN<timestamp(s['receipt']['expires_at']), 'TIME_MARGIN')
    return 'APPROVE FIXTURE ONLY '+s['plan']['plan_id']+' '+h+' '+s['receipt']['expires_at']+' '+a['hash']

class Authority:
    def __init__(self,path): self.path=Path(path).resolve()

    @contextmanager
    def _tx(self):
        c=sqlite3.connect(self.path.as_uri()+'?mode=rw',uri=True,timeout=2,isolation_level=None)
        try:
            c.execute('PRAGMA synchronous=FULL'); c.execute('BEGIN IMMEDIATE')
            yield c; c.commit()
        except BaseException:
            c.rollback(); raise
        finally: c.close()

    @staticmethod
    def _read(c):
        rows=c.execute('SELECT record FROM authority').fetchall()
        need(len(rows)==1, 'AUTHORITY_RECORD_COUNT')
        s=load(rows[0][0]); need(s['mode']==MODE and s['live_authorized'] is False,'FIXTURE_ONLY')
        return s

    @staticmethod
    def _save(c,s):
        need(c.execute('UPDATE authority SET record=? WHERE id=1',(canonical(s),)).rowcount==1,'AUTHORITY_RECORD_MISSING')

    @classmethod
    def approve_fixture(cls,path,guard,confirmation,now):
        t=clock_text(now); a,s=anchor(guard)
        need(type(confirmation) is str and confirmation==challenge(guard,now), 'EXPLICIT_FIXTURE_CONFIRMATION_REQUIRED')
        need(a['seq']==0 and a==anchor(guard)[0],'NOT_PRISTINE')
        auth=cls(path); need(auth.path!=guard.path,'STORE_ALIAS')
        fd=os.open(auth.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
        with auth._tx() as c:
            c.execute('CREATE TABLE authority(id INTEGER PRIMARY KEY CHECK(id=1), record BLOB NOT NULL)')
            record={'mode':MODE,'live_authorized':False,'permit_id':secrets.token_hex(16),
                    'guard_path':str(guard.path),'plan_sha256':digest(s['plan']),
                    'receipt_sha256':digest(s['receipt']),'approval_sha256':digest(confirmation),
                    'expires_at':s['receipt']['expires_at'],'clock':t,'anchor':a,
                    'pending':None,'status':'ACTIVE','reason':None,'ticks':0}
            c.execute('INSERT INTO authority VALUES(1,?)',(canonical(record),))
        return auth

    def inspect(self):
        with self._tx() as c: return self._read(c)

    @staticmethod
    def _check(s,guard,now):
        need(s['status']=='ACTIVE','AUTHORITY_NOT_ACTIVE')
        need(s['pending'] is None,'INTERRUPTED_TICK_NO_RETRY')
        need(now>=timestamp(s['clock']),'AUTHORITY_CLOCK_ROLLBACK')
        need(now+MARGIN<timestamp(s['expires_at']),'AUTHORITY_EXPIRED_OR_MARGIN')
        need(str(guard.path)==s['guard_path'],'GUARD_PATH_BINDING')
        a,g=anchor(guard)
        need(a==s['anchor'],'INDEPENDENT_ANCHOR_MISMATCH')
        need(digest(g['plan'])==s['plan_sha256'] and digest(g['receipt'])==s['receipt_sha256'],'PERMIT_BINDING')
        check_fixture_receipt(g['plan'],g['receipt'],now)
        need(now>=timestamp(g['clock']),'GUARD_CLOCK_ROLLBACK')
        need(not g['revoked'] and not g['halt_reason'] and g['pending'] is None,'GUARD_NOT_READY')
        return a

    def begin(self,guard,now):
        """Durable one-tick reservation; not permission for an external action."""
        t=clock_text(now)
        with self._tx() as c:
            s=self._read(c); a=self._check(s,guard,now)
            ticket={'permit_id':s['permit_id'],'tick':s['ticks']+1,'before':a}
            s.update(pending=ticket,clock=t,ticks=ticket['tick']); self._save(c,s)
            return ticket

    def finish(self,guard,ticket,now,outcome):
        t=clock_text(now)
        with self._tx() as c:
            s=self._read(c)
            need(s['status']=='ACTIVE','AUTHORITY_NOT_ACTIVE')
            need(s['pending'] is not None and canonical(s['pending'])==canonical(ticket),'AUTHORITY_TICKET_MISMATCH')
            need(now>=timestamp(s['clock']),'AUTHORITY_CLOCK_ROLLBACK')
            need(str(guard.path)==s['guard_path'],'GUARD_PATH_BINDING')
            a,g=anchor(guard)
            need(digest(g['plan'])==s['plan_sha256'] and digest(g['receipt'])==s['receipt_sha256'],'PERMIT_BINDING')
            need(a['seq']>=ticket['before']['seq'],'ANCHOR_ROLLBACK')
            # Verify ancestor still exists; detect a divergent replacement ledger.
            with guard._tx() as gc:
                ancestor=gc.execute('SELECT hash FROM journal WHERE seq=?',(ticket['before']['seq'],)).fetchone()
                need(ancestor==(ticket['before']['hash'],),'ANCHOR_ANCESTRY')
                need(guard._read(gc)[:2]==(a['seq'],a['hash']),'ANCHOR_CHANGED_DURING_FINISH')
            need(type(outcome) is dict and outcome.get('mode')=='FIXTURE_INTEGRATION_ONLY' and outcome.get('live_authorized') is False,'FIXTURE_OUTCOME_ONLY')
            action=outcome.get('action'); need(action in ('ISSUE','DISPATCH','RESULT','RELEASED','WAIT','HALT','COMPLETE'),'OUTCOME_ACTION')
            if action=='COMPLETE': need(all(r['phase']=='RELEASED' for r in g['snapshot']['steps']) and g['pending'] is None and not g['halt_reason'] and not g['revoked'],'INCOMPLETE_GUARD')
            stopped=action=='HALT' or g['halt_reason'] or g['revoked'] or g['pending'] is not None or now>=timestamp(s['expires_at'])
            s.update(anchor=a,clock=t,pending=None,status='HALTED' if stopped else 'CONSUMED' if action=='COMPLETE' else 'ACTIVE',reason='FIXTURE_STOP' if stopped else 'FIXTURE_COMPLETE' if action=='COMPLETE' else None)
            self._save(c,s); return s['status']

    def revoke(self,now):
        t=clock_text(now)
        with self._tx() as c:
            s=self._read(c); need(now>=timestamp(s['clock']),'AUTHORITY_CLOCK_ROLLBACK')
            # Independent revocation persists even if the Guard is missing.
            s.update(status='REVOKED',reason='FIXTURE_OWNER_REVOKED',clock=t); self._save(c,s)

    def recover(self,guard,now):
        t=clock_text(now)
        with self._tx() as c:
            s=self._read(c)
            if s['status']!='ACTIVE': return s['status']
            try: self._check(s,guard,now)
            except Exception:
                s.update(status='HALTED',reason='RECOVERY_GATE_NO_RETRY');self._save(c,s)
            return s['status']

    def tick_fixture(self,core,now):
        need(type(core) is IntegrationCore and type(core.backend) is MockBackend,'FIXTURE_CORE_ONLY')
        try: ticket=self.begin(core.guard,now)
        except Exception as e: return core.out('HALT','AUTHORIZATION_GATE:'+type(e).__name__)
        try:
            out=core.tick(now)
            status=self.finish(core.guard,ticket,now,out)
            if status=='HALTED': return core.out('HALT','AUTHORITY_HALTED')
            return out
        except Exception:
            # Unsettled authority reservation remains; no re-entry or implicit repair.
            return core.out('HALT','AUTHORITY_UNSETTLED_NO_RETRY')
