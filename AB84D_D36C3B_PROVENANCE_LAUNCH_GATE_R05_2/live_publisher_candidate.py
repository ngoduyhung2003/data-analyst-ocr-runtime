"""Bounded HTTPS publisher implementation (candidate, NOT a LIVE entry point).
No CLI, credential acquisition, permit issuance or agent dispatch. A future
Windows controller must supply its in-process Owner permit and held cutover
lease. Tests use injected fake TLS connections; never call real GitHub here.
"""
import copy
import datetime as dt
import http.client
import re
import ssl
from urllib.parse import urlsplit
from urllib.request import Request
from plan_protocol import need, Invalid, digest, canonical, timestamp
from live_plan_proposal import validate_proposal
from live_boundary_contract import AttemptJournal, route, CAPS
from live_read_preflight import BASE, LOGIN, MAX_BYTES, strict_json
from github_publisher import Publisher
from owner_review import check_inventory
from https_rehearsal import utc_text
from metered_legacy_slot import slot, rec, release, dumps, ResultPublisher, Redactor


def wire_task(plan, step):
    need(step in ('A','B'),'STEP')
    s=plan['steps']['AB'.index(step)]
    return {'protocol_version':'1.0','project_id':'ai-agent-bridge',
            'task_id':s['task_id'],'nonce':s['nonce'],
            'sender':'chatgpt-master-supervisor','receiver':'antigravity-orchestrator',
            'task_type':'echo_ping','instructions':'Echo the nonce exactly. Produce only the protocol result for this test.',
            'allowed_scope':['echo','write:bridge_outbox'],'model_preference':'Gemini Flash',
            'expected_output':'A completed result with the exact echo_nonce.',
            'approval_required':False,'max_attempts':1,'expires_at':plan['expires_at'],'status':'queued',
            'checkpoint':{'step':0,'note':'AB7 fixed-slot Echo pilot.'}}


class ScopedPublisher:
    """Real HTTPS operations, tied to exact plan and local slot evidence.
    `gate` is a cooperative integration dependency, not a security boundary or
    proof of Owner consent. No supplied executable creates it for LIVE. This
    class is deliberately not a standalone command. A new session must have a
    fresh journal. No restart/resume. Do not integrate until gate is verified.
    """
    def __init__(self, plan, candidate_hash, journal, token, gate, root, *, clock=utc_text, connection_factory=None):
        need(type(journal) is AttemptJournal,'JOURNAL_TYPE')
        need(type(token) is str and re.fullmatch(r'github_pat_[A-Za-z0-9_]{20,500}',token),'TOKEN_FORMAT')
        need(callable(gate),'OWNER_AND_LEASE_GATE_REQUIRED')
        # This build has no trusted LIVE permit/cutover controller. No default
        # real connection; future integrated caller must explicitly provide one.
        need(connection_factory is not None and connection_factory is not http.client.HTTPSConnection,'LIVE_ENTRYPOINT_DISABLED')
        self.p=copy.deepcopy(plan); self.h=candidate_hash; self.j=journal;self._token=token;self._gate=gate;self.root=root
        self.clock=clock;self.factory=connection_factory
        self.seq=0;self.phase='NEW';self.active=None;self.done=[]
        self._check()
        need(journal.plan_hash==digest(self.p) and journal.expiry==self.p['expires_at'],'JOURNAL_BINDING')
        need(not any(journal.status()['counts'].values()) and not journal.status()['halted'],'FRESH_JOURNAL_ONLY')

    def _check(self):
        # Gate must raise on revoked/expired permit, mismatched plan or lost lease.
        need(self._gate(digest(self.p)) is True,'OWNER_AND_LEASE_GATE_REQUIRED')
        now=self.clock();validate_proposal(self.p,now,reviewed_candidate_hash=self.h,historical_identities=[])
        need(not self.j.status()['halted'] and not self.j.status()['unsettled'],'HTTP_HALTED')
        return now

    def halt(self):
        self.phase='HALTED'
        with self.j.tx() as c:
            self.j._check(c);c.execute('UPDATE meta SET halted=1')

    def _exchange(self,kind,validate,*,issue=None,page=None,body=None):
        now=self._check();method,url=route(kind,issue,page);u=urlsplit(url)
        need(u.scheme=='https' and u.netloc=='api.github.com' and not u.fragment,'HTTP_SCOPE')
        need((method=='GET' and body is None) or (method=='POST' and type(body) is dict and len(canonical(body))<=16384),'BODY_SCOPE')
        data=canonical(body) if body is not None else None
        req=Request(url,data=data,method=method)
        self.seq+=1;seq=self.j.reserve('LIVE:'+str(self.seq),kind,req,now)
        conn=None
        try:
            # Recheck gate after reservation without calling _check (which rejects pending).
            need(self._gate(digest(self.p)) is True,'OWNER_AND_LEASE_GATE_REQUIRED')
            after=self.clock();need(timestamp(after)>=timestamp(now),'CLOCK_ROLLBACK')
            validate_proposal(self.p,after,reviewed_candidate_hash=self.h,historical_identities=[])
            conn=self.factory('api.github.com',port=443,timeout=12,context=ssl.create_default_context())
            headers={'Authorization':'Bearer '+self._token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'ab84d-bounded-publisher/1.0','Connection':'close','Accept-Encoding':'identity'}
            if method=='POST':headers['Content-Type']='application/json'
            conn.request(method,u.path+('?' + u.query if u.query else ''),body=data,headers=headers)
            res=conn.getresponse();need(type(res.status) is int and res.status==(200 if method=='GET' else 201),'HTTP_STATUS')
            need(not res.getheader('Link'),'PAGINATION_REQUIRES_REVIEW')
            need((res.getheader('Content-Encoding') or 'identity').lower()=='identity','HTTP_ENCODING')
            obj=strict_json(res.read(MAX_BYTES+1));validate(obj)
            conn.close();conn=None
            self.j.settle(seq,digest({'status':res.status,'data':obj,'link':''}))
            return obj
        except BaseException:
            try:self.j.settle(seq)
            except Exception:pass
            self.phase='HALTED'
            raise Invalid('HTTPS_UNCERTAIN_NO_RETRY') from None
        finally:
            if conn is not None:
                try:conn.close()
                except Exception:pass

    def _inventory(self):
        def validate(rows):
            need(type(rows) is list and len(rows)<100,'INVENTORY_SIZE_OR_PAGE')
            ids=[Publisher._identity(r) for r in rows]
            need(len({n for n,i in ids})==len(ids)==len({i for n,i in ids}),'INVENTORY_DUPLICATE')
        return self._exchange('inventory',validate,page=1)

    def _issue_check(self,row,task,*,n=None,issue_id=None,count=0):
        a,b=Publisher._identity(row)
        need(a>16 and (n is None or a==n) and (issue_id is None or b==issue_id),'ISSUE_IDENTITY')
        need('pull_request' not in row and row['state']=='open' and row.get('user',{}).get('login')==LOGIN,'ISSUE_AUTHOR_STATE')
        need(row['title']=='[TASK] '+task['task_id'] and row['body']=='```agent-bridge-task\n'+dumps(task)+'\n```','ISSUE_CONTENT')
        need(type(row.get('comments')) is int and row['comments']==count,'ISSUE_COMMENTS')
        need(timestamp(self.p['created_at'])<=timestamp(row['created_at'])<=timestamp(self.clock()),'ISSUE_TIME')
        return a,b,row['created_at']

    def _comments(self,n):
        def validate(rows):
            need(type(rows) is list and len(rows)<100,'COMMENT_SIZE_OR_PAGE')
            ids=[]
            for c in rows:
                need(type(c) is dict and type(c.get('id')) is int and c['id']>0 and c.get('issue_url')==BASE+'/issues/'+str(n) and type(c.get('body')) is str,'COMMENT_IDENTITY');ids.append(c['id'])
            need(len(set(ids))==len(ids),'DUPLICATE_COMMENT')
        return self._exchange('comments',validate,issue=n,page=1)

    def _read_issue(self,task,n,i,count):
        return self._exchange('issue',lambda r:self._issue_check(r,task,n=n,issue_id=i,count=count),issue=n)

    def publish_issue(self,step):
        """Publish only exact approved Echo. B is blocked until release is sealed."""
        try:
            self._check();need(self.phase=='NEW' and step=='A','STEP_ORDER')
            need(not any(slot.path(self.root,k).exists() for k in (*rec.FILES,*release.LIFE_FILES)),'SLOT_BUSY')
            task=wire_task(self.p,step);slot.validate(task,slot.config(self.root),timestamp(self.clock()))
            repo=self._exchange('repo',lambda r:need(type(r) is dict and r.get('id')==1476547815 and r.get('full_name')==self.p['repository'] and r.get('private') is True,'REPO_IDENTITY'))
            prior=self._inventory();
            if step=='A':check_inventory(prior,self.p)
            prior_ids=[Publisher._identity(x) for x in prior]
            for row in prior:
                txt=row['title']+'\n'+(row['body'] or '')
                need(all(s['task_id'] not in txt and s['nonce'] not in txt for s in self.p['steps'][len(self.done):]),'IDENTITY_COLLISION')
            for a in rec.inventory(self.root,timestamp(self.clock())):
                need(a['task_id']!=task['task_id'] and a['nonce']!=task['nonce'],'ARCHIVE_REPLAY')
            need(self.j.status()['counts']['GET']+1<=CAPS['GET'],'READBACK_BUDGET')
            body={'title':'[TASK] '+task['task_id'],'body':'```agent-bridge-task\n'+dumps(task)+'\n```'}
            def ack(r):
                n,i,_=self._issue_check(r,task);need(all(n!=x and i!=y for x,y in prior_ids),'ISSUE_REPLAY')
            a=self._exchange('create',ack,body=body);n,i,created=self._issue_check(a,task)
            b=self._read_issue(task,n,i,0);need(self._issue_check(b,task)==(n,i,created),'ISSUE_READBACK')
            self.active={'step':step,'task':task,'issue':n,'issue_id':i,'created_at':created};self.phase='ISSUE_CONFIRMED'
            return copy.deepcopy(self.active)
        except BaseException:
            self.halt();raise

    def publish_result(self):
        """Check original real-file lifecycle evidence before the only result POST.
        Does not dispatch, delete files, or advance to B. Controller must implement
        durable logical commit and independently verified release before B.
        """
        try:
            self._check();need(self.phase=='ISSUE_CONFIRMED','RESULT_ORDER');a=self.active;n,i,t=a['issue'],a['issue_id'],a['task']
            claim={'issue':n,'task_id':t['task_id'],'nonce':t['nonce']}
            need(not slot.path(self.root,slot.POST).exists(),'PREVIOUS_POST_NO_RETRY')
            files={k:rec.text_file(slot.path(self.root,k)) for k in rec.FILES if k!=slot.POST}
            files[slot.POST]=dumps(claim);ev={k:slot.read_json(slot.path(self.root,k)) for k in release.LIFE_FILES}
            c,task,r=release.validate_evidence(self.root,{'files':files},ev,timestamp(self.clock()));need(c==claim and task==t,'RESULT_SLOT_IDENTITY')
            need(timestamp(a['created_at'])<=timestamp(r['completed_at']),'RESULT_TIME')
            need(Redactor([self._token]).redact(r)==r,'SENSITIVE_RESULT')
            body=ResultPublisher(None,Redactor([self._token]),{},LOGIN).render(r)
            need(self._read_issue(t,n,i,0)['created_at']==a['created_at'],'ISSUE_CHANGED');need(self._comments(n)==[],'RESULT_EXISTS')
            need(self.j.status()['counts']['GET']+2<=CAPS['GET'],'READBACK_BUDGET')
            need(all(rec.text_file(slot.path(self.root,k))==v for k,v in files.items() if k!=slot.POST) and all(slot.read_json(slot.path(self.root,k))==v for k,v in ev.items()),'EVIDENCE_CHANGED')
            self._check();slot.new_file(slot.path(self.root,slot.POST),files[slot.POST])
            def ack(c):
                need(type(c) is dict and type(c.get('id')) is int and c['id']>0 and c.get('issue_url')==BASE+'/issues/'+str(n) and c.get('user',{}).get('login')==LOGIN and c.get('body')==body,'COMMENT_ACK')
                need(c.get('created_at')==c.get('updated_at') and timestamp(r['completed_at'])<=timestamp(c['created_at'])<=timestamp(self.clock()),'COMMENT_TIME')
            comment=self._exchange('result',ack,issue=n,body={'body':body});rows=self._comments(n);need(len(rows)==1,'COMMENT_READBACK_COUNT');ack(rows[0]);need(rows[0]['id']==comment['id'] and rows[0]['created_at']==comment['created_at'],'COMMENT_READBACK')
            need(self._read_issue(t,n,i,1)['created_at']==a['created_at'],'ISSUE_CHANGED')
            self.phase='RESULT_CONFIRMED_NOT_RELEASED'
            return {'issue':n,'issue_id':i,'comment_id':comment['id'],'result_sha256':digest(r),'slot_retained':True}
        except BaseException:
            self.halt();raise

# No release promotion or LIVE launcher in this version. B is intentionally
# inaccessible until an integrated authority/controller can seal release.
