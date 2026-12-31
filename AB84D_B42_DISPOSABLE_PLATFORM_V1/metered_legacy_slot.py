"""C3b continuation: wire the original fixed-slot stage/reconcile/release to ONE
metered HTTP request interface. Historical fixtures only; no network, PAT,
agentapi, Windows cutover, or actual authority. No legacy transport() invocation.
"""
import copy
import datetime as dt
import hashlib
import re
import sys
from pathlib import Path
from urllib.request import Request
from plan_protocol import need, Invalid, digest, canonical, timestamp
from dynamic_runtime_protocol import wire_preview, bind
from live_boundary_contract import AttemptJournal, ScriptedWire, route, CAPS
from live_read_preflight import strict_json, BASE, LOGIN
from github_publisher import Publisher

LEGACY=Path(__file__).resolve().parent/'legacy'
# This package bundles exact reviewed reference modules for offline tests only.
sys.path.insert(0,str(LEGACY))
import AB7_SLOT_WORKER as slot
import AB7_SLOT_RECYCLE as rec
import AB74_LIFECYCLE_RELEASE as release
from agent_bridge.protocol import parse_block
from agent_bridge.queue_publisher import ResultPublisher
from agent_bridge.redact import Redactor
from agent_bridge.util import dumps

class Metered:
    def __init__(self,journal,wire,now):
        need(type(journal) is AttemptJournal and type(wire) is ScriptedWire,'OFFLINE_WIRE_ONLY')
        need(timestamp(now)<timestamp('2021-01-01T00:00:00Z'),'HISTORICAL_ONLY')
        self.j=journal;self.w=wire;self.now=now;self.seq=0
    def halt(self):
        with self.j.tx() as c:
            self.j._check(c);c.execute('UPDATE meta SET halted=1')
    def request(self,kind,*,issue=None,page=None,body=None,validate=None):
        method,url=route(kind,issue,page)
        need((method=='GET' and body is None) or (method=='POST' and type(body) is dict),'REQUEST_BODY')
        # The only callers of POST are the controller's bounded historical task/result paths.
        req=Request(url,data=canonical(body) if body is not None else None,method=method,headers={'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','Content-Type':'application/json'})
        self.seq+=1
        seq=self.j.reserve('LEGACY:'+str(self.seq),kind,req,self.now)
        try:
            status,final,raw,link=self.w.exchange(req)
            need(type(status) is int and status==(200 if method=='GET' else 201) and final==url,'HTTP_STATUS_OR_URL')
            # Fixed checkpoint is small. Do not silently consume truncated inventories.
            need(link=='','PAGINATION_NOT_SUPPORTED_IN_THIS_PILOT')
            data=strict_json(raw)
            need(type(data) is (list if kind in ('inventory','comments') else dict),'HTTP_SHAPE')
            if validate is not None: validate(data)
            self.j.settle(seq,digest({'status':status,'data':data,'link':link}))
            return data
        except BaseException:
            try:self.j.settle(seq)
            except Exception:pass
            raise Invalid('HTTP_UNCERTAIN_NO_RETRY') from None
    def get(self,n=None):
        if n is None:
            def check(rows):
                need(len(rows)<=100,'INVENTORY_SIZE')
                keys=[Publisher._identity(row) for row in rows]
                need(len({k[0] for k in keys})==len(keys) and len({k[1] for k in keys})==len(keys),'DUPLICATE_ISSUE')
            return self.request('inventory',page=1,validate=check)
        def check(rows):
            need(len(rows)<=100,'COMMENT_SIZE')
            ids=[]
            for c in rows:
                need(type(c) is dict and type(c.get('id')) is int and c['id']>0 and c.get('issue_url')==BASE+'/issues/'+str(n) and type(c.get('body')) is str,'COMMENT_IDENTITY')
                ids.append(c['id'])
            need(len(set(ids))==len(ids),'DUPLICATE_COMMENT')
        return self.request('comments',issue=n,page=1,validate=check)

class HistoricalSlotController:
    """Fresh temporary workspace only. Uses real legacy file and receipt logic.
    State of this pilot is intentionally not resumable; any error is fail-closed.
    No real authority is issued. Do not use with a running workspace.
    """
    def __init__(self,root,plan,receipt,journal,wire,now):
        self.root=Path(root).resolve(); self.p=copy.deepcopy(plan);self.r=copy.deepcopy(receipt);self.now=timestamp(now)
        h=bind(self.p,self.r,self.now)
        need(journal.plan_hash==h and journal.expiry==min(plan['expires_at'],receipt['expires_at']),'JOURNAL_BINDING')
        need(not any(journal.status()['counts'].values()) and not journal.status()['halted'],'FRESH_JOURNAL_ONLY')
        need(self.root.is_dir() and not list(self.root.iterdir()),'EMPTY_FIXTURE_WORKSPACE')
        self.t=Metered(journal,wire,now);self.done=[];self.active=None
        for d in ('state','inbox','outbox','config'): (self.root/d).mkdir()
        (self.root/'config/bridge.config.example.json').write_bytes((LEGACY/'config/bridge.config.example.json').read_bytes())
        slot.prepare(self.root)
        self.t.request('repo',validate=lambda r:need(r.get('id')==1476547815 and r.get('full_name')==slot.REPO and r.get('private') is True,'REPO_IDENTITY'))
    def guard(self):
        bind(self.p,self.r,self.now);need(not self.t.j.status()['halted'] and not self.t.j.status()['unsettled'],'HALTED')
    def begin(self,step):
        try:
            self.guard();need(self.active is None and len(self.done)<2 and step=='AB'[len(self.done)],'ORDER_OR_ACTIVE')
            task=wire_preview(self.p,self.r,step,self.now)['task'];slot.validate(task,slot.config(self.root),self.now)
            prior=self.t.get(); prior_ids={(x['number'],x['id']) for x in prior}
            for row in prior:
                text=row['title']+'\n'+(row['body'] or '')
                for s in self.p['steps'][len(self.done):]: need(s['task_id'] not in text and s['nonce'] not in text,'IDENTITY_COLLISION')
            for row in rec.inventory(self.root,self.now): need(row['task_id']!=task['task_id'] and row['nonce']!=task['nonce'],'ARCHIVE_REPLAY')
            expected={'title':'[TASK] '+task['task_id'],'body':'```agent-bridge-task\n'+dumps(task)+'\n```'}
            def verify(row):
                n,i=Publisher._identity(row)
                need(n>16 and all(n!=a and i!=b for a,b in prior_ids),'NEW_ISSUE_ID')
                need(row.get('state')=='open' and 'pull_request' not in row and row.get('user',{}).get('login')==LOGIN and type(row.get('comments')) is int and row['comments']==0,'ISSUE_POLICY')
                need(all(row[k]==v for k,v in expected.items()) and parse_block(row['body'])==task,'ISSUE_BODY')
                need(timestamp(self.p['created_at'])<=timestamp(row['created_at'])<=self.now,'ISSUE_TIME')
            ack=self.t.request('create',body=expected,validate=verify);n=ack['number']
            def readback(row):
                verify(row);need((row['id'],row['number'],row['created_at'])==(ack['id'],n,ack['created_at']),'ISSUE_READBACK')
            self.t.request('issue',issue=n,validate=readback)
            need(self.t.get(n)==[],'UNEXPECTED_COMMENT')
            # Original slot stage and lock, on a new temporary workspace only.
            with rec.lock(self.root): slot.stage(self.root,n,task)
            self.active=(task,ack,expected);return n
        except BaseException:
            self.t.halt();raise
    def finish(self):
        try:
            self.guard();need(self.active is not None,'NO_ACTIVE_SLOT')
            task,ack,expected=self.active;n=ack['number'];root=self.root
            with rec.lock(root):
                # Validate actual original snapshot and lifecycle evidence BEFORE a comment.
                claim={'issue':n,'task_id':task['task_id'],'nonce':task['nonce']}
                files={k:rec.text_file(slot.path(root,k)) for k in rec.FILES if k!=slot.POST}
                files[slot.POST]=dumps(claim)
                evidence={k:slot.read_json(slot.path(root,k)) for k in release.LIFE_FILES}
                c,t,r=release.validate_evidence(root,{'files':files},evidence,self.now)
                need(c==claim and t==task,'SLOT_IDENTITY')
                body=ResultPublisher(None,Redactor(),{},LOGIN).render(r)
                rows=[x for x in self.t.get() if x['number']==n]
                need(len(rows)==1 and rows[0]['id']==ack['id'] and rows[0]['state']=='open' and 'pull_request' not in rows[0] and rows[0].get('user',{}).get('login')==LOGIN and all(rows[0][k]==v for k,v in expected.items()),'ISSUE_CHANGED')
                need(self.t.get(n)==[],'EXISTING_RESULT')
                slot.new_file(slot.path(root,slot.POST),dumps(claim))
                def verify(c):
                    need(type(c.get('id')) is int and c['id']>0 and c.get('issue_url')==BASE+'/issues/'+str(n) and c.get('user',{}).get('login')==LOGIN and c.get('body')==body,'COMMENT_ACK')
                comment=self.t.request('result',issue=n,body={'body':body},validate=verify)
                # Actual legacy receipt/readback and release, all via the same metered get.
                record=rec.reconcile(root,self.t.get,self.now,release=False)
                need(record is not None and record['comment_id']==comment['id'],'ARCHIVE_COMMENT_MISMATCH')
                release.release(root,self.t.get,self.now,n,comment['id'])
                need(not any(slot.path(root,k).exists() for k in (*rec.FILES,*release.LIFE_FILES)),'SLOT_NOT_EMPTY')
            self.done.append({'issue':n,'comment_id':comment['id'],'task_id':task['task_id']});self.active=None
            if len(self.done)==2:self.t.halt() # terminal, no more requests even through transport
            return self.done[-1]
        except BaseException:
            self.t.halt();raise
