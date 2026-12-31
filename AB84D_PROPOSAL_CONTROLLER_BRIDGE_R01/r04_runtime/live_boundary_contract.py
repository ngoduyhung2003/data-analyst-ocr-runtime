"""C3b boundary candidate: real HTTP request construction, simulated transport only.
No credential read, network client, runtime dispatch, or owner permit issuance.
The journal accounts every attempted HTTP request, not logical poll ticks.
"""
import datetime as dt
import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from urllib.request import Request
from plan_protocol import REPO, Invalid, need, digest, canonical, timestamp, match
from live_read_preflight import BASE, strict_json, MAX_BYTES

CAPS = {'GET': 32, 'ISSUE_POST': 2, 'COMMENT_POST': 2}
# Provisional ceiling, not measured live quota; no retry after uncertainty.
ROUTES = {'repo': ('GET', ''), 'inventory': ('GET', '/issues?state=all&sort=created&direction=desc&per_page=100&page={page}'),
          'issue': ('GET', '/issues/{issue}'), 'comments': ('GET', '/issues/{issue}/comments?per_page=100&page={page}'),
          'create': ('POST', '/issues'), 'result': ('POST', '/issues/{issue}/comments')}


def route(kind, issue=None, page=None):
    need(kind in ROUTES, 'ROUTE')
    method, suffix = ROUTES[kind]
    need((type(issue) is int and 17<=issue<=2147483647) if '{issue}' in suffix else issue is None, 'ISSUE_SCOPE')
    need((type(page) is int and 1<=page<=4) if '{page}' in suffix else page is None, 'PAGE_SCOPE')
    return method, BASE+suffix.format(issue=issue,page=page)


def make_request(kind, issue=None, page=None, body=None):
    method,url=route(kind,issue,page)
    if method=='GET': need(body is None,'GET_BODY')
    else:
        keys={'title','body'} if kind=='create' else {'body'}
        need(type(body) is dict and set(body)==keys and all(type(v) is str for v in body.values()),'POST_BODY')
        # Hard non-executable fixture namespace. This candidate cannot send an agent task/result.
        need(body['body'].startswith('NON-EXECUTABLE HTTP CONTRACT FIXTURE\n') and '```agent-bridge-' not in body['body'],'FIXTURE_BODY_ONLY')
        if kind=='create': need(body['title'].startswith('[HTTP CONTRACT FIXTURE] '),'FIXTURE_TITLE_ONLY')
        need(len(canonical(body))<=16384,'POST_SIZE')
    headers={'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'ab84d-boundary-contract/1.0'}
    if method=='POST': headers['Content-Type']='application/json'
    return Request(url,data=canonical(body) if body is not None else None,method=method,headers=headers)


class AttemptJournal:
    """One database per simulated plan. All mutation is transactional. No reset API.
    A pending attempt blocks all subsequent requests until settled. No automatic
    reconciliation or retry. This is not protection against database rollback.
    """
    def __init__(self,path,plan_hash,expiry,*,create=False):
        need(match(plan_hash,r'[a-f0-9]{64}'),'PLAN_HASH')
        timestamp(expiry)
        self.path=Path(path);self.plan_hash=plan_hash;self.expiry=expiry
        if create:
            # Reserve name exclusively, never replace another journal.
            with self.path.open('xb'): pass
            with self.tx() as c:
                c.execute('CREATE TABLE meta (plan TEXT, expiry TEXT, halted INTEGER, clock TEXT)')
                c.execute('INSERT INTO meta VALUES (?, ?, 0, NULL)',(plan_hash,expiry))
                c.execute('CREATE TABLE attempts (seq INTEGER PRIMARY KEY, key TEXT UNIQUE NOT NULL, bucket TEXT NOT NULL, request_hash TEXT NOT NULL, state TEXT NOT NULL, response_hash TEXT)')
        with self.tx() as c: self._check(c)
    @contextmanager
    def tx(self):
        need(self.path.is_file() and not self.path.is_symlink(),'JOURNAL_MISSING')
        c=sqlite3.connect(str(self.path),timeout=2,isolation_level=None)
        try:
            c.execute('PRAGMA synchronous=FULL');c.execute('BEGIN IMMEDIATE')
            yield c;c.execute('COMMIT')
        except BaseException:
            if c.in_transaction: c.execute('ROLLBACK')
            raise
        finally: c.close()
    def _check(self,c):
        rows=c.execute('SELECT plan,expiry,halted,clock FROM meta').fetchall()
        need(len(rows)==1 and rows[0][:2]==(self.plan_hash,self.expiry) and rows[0][2] in (0,1),'JOURNAL_BINDING')
        return rows[0]
    def reserve(self,key,kind,req,now):
        t=timestamp(now)
        need(t+dt.timedelta(seconds=30)<timestamp(self.expiry),'TIME_MARGIN')
        need(match(key,r'[A-Z0-9:_-]{1,80}'),'ATTEMPT_KEY')
        bucket='ISSUE_POST' if kind=='create' else 'COMMENT_POST' if kind=='result' else 'GET'
        h=digest({'method':req.get_method(),'url':req.full_url,'body':req.data.hex() if req.data else None})
        with self.tx() as c:
            _,_,halted,clock=self._check(c)
            need(not halted and (clock is None or t>=timestamp(clock)),'HALTED_OR_CLOCK_ROLLBACK')
            need(c.execute("SELECT count(*) FROM attempts WHERE state!='CONFIRMED'").fetchone()[0]==0,'UNSETTLED_NO_RETRY')
            need(c.execute('SELECT count(*) FROM attempts WHERE bucket=?',(bucket,)).fetchone()[0]<CAPS[bucket],'HTTP_BUDGET')
            need(c.execute('SELECT count(*) FROM attempts WHERE key=?',(key,)).fetchone()[0]==0,'DUPLICATE_ATTEMPT')
            seq=c.execute('INSERT INTO attempts(key,bucket,request_hash,state) VALUES (?,?,?,?)',(key,bucket,h,'RESERVED')).lastrowid
            c.execute('UPDATE meta SET clock=?',(now,))
            return seq
    def settle(self,seq,response_hash=None):
        with self.tx() as c:
            self._check(c)
            need(type(seq) is int and c.execute('SELECT state FROM attempts WHERE seq=?',(seq,)).fetchone()==('RESERVED',),'ATTEMPT_STATE')
            if response_hash is None:
                c.execute("UPDATE attempts SET state='UNCERTAIN' WHERE seq=?",(seq,));c.execute('UPDATE meta SET halted=1')
            else:
                need(match(response_hash,r'[a-f0-9]{64}'),'RESPONSE_HASH')
                c.execute("UPDATE attempts SET state='CONFIRMED',response_hash=? WHERE seq=?",(response_hash,seq))
    def status(self):
        with self.tx() as c:
            _,_,halted,_=self._check(c)
            rows=c.execute('SELECT bucket,state FROM attempts ORDER BY seq').fetchall()
            return {'counts':{b:sum(x[0]==b for x in rows) for b in CAPS},'halted':bool(halted),'unsettled':sum(x[1]!='CONFIRMED' for x in rows),'live_authorized':False}


class ScriptedWire:
    """Finite response script. No urllib opener or socket. No credentials."""
    def __init__(self,replies): self.replies=list(replies);self.calls=[]
    def exchange(self,req):
        self.calls.append((req.get_method(),req.full_url,req.data))
        need(bool(self.replies),'SCRIPT_EXHAUSTED')
        reply=self.replies.pop(0)
        if isinstance(reply,Exception): raise reply
        return reply


class Boundary:
    def __init__(self,journal,wire):
        need(type(journal) is AttemptJournal and type(wire) is ScriptedWire,'SIMULATION_ONLY')
        self.journal=journal;self.wire=wire
    def request(self,key,kind,now,*,issue=None,page=None,body=None):
        req=make_request(kind,issue,page,body)
        seq=self.journal.reserve(key,kind,req,now)
        try:
            status,url,raw,link=self.wire.exchange(req)
            need(type(status) is int and status==(200 if req.get_method()=='GET' else 201),'HTTP_STATUS')
            need(url==req.full_url,'HTTP_URL')
            need(type(link) is str and (not link or kind in ('inventory','comments')),'LINK_SCOPE')
            data=strict_json(raw)
            need(type(data) is (list if kind in ('inventory','comments') else dict),'RESPONSE_SHAPE')
            self.journal.settle(seq,digest({'status':status,'data':data,'link':link}))
            return data,link
        except BaseException:
            try: self.journal.settle(seq)
            except Exception: pass
            raise Invalid('HTTP_ATTEMPT_UNCERTAIN_NO_RETRY') from None


def live_entrypoint():
    # Deliberately no fallback to the legacy PAT transport or ChatGPT approval path.
    raise Invalid('LIVE_DISABLED_OWNER_AND_CUTOVER_NOT_IMPLEMENTED')
