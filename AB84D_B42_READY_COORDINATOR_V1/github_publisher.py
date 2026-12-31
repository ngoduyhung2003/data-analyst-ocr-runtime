"""D3.2 simulated GitHub publisher contract. No HTTP client, credentials or LIVE mode.
The only transport is a finite script of synthetic replies; no external effects.
"""
import copy
from dataclasses import dataclass
from plan_protocol import REPO, Invalid, need, digest, canonical, timestamp, check_fixture_receipt
from safety_guard import Guard, READ_CAP, MARGIN, clock_text
from decision_engine import positive, LOGIN

BASE = 'https://api.github.com/repos/' + REPO + '/issues'
REPO_URL = BASE.rsplit('/issues',1)[0]
MAX_PAGES = 4

def page_url(n):
    return BASE + f'?state=all&sort=created&direction=desc&per_page=100&page={n}'

def payload(plan, step):
    # Deliberately not executable Agent Bridge wire format. Never publish this fixture.
    s = plan['steps']['AB'.index(step)]
    return {'title':'[FIXTURE ONLY] '+s['task_id'], 'body': 'NON-EXECUTABLE FIXTURE\n'+canonical({'plan_sha256':digest(plan),'task_id':s['task_id'],'nonce':s['nonce']}).decode('ascii')}

@dataclass(frozen=True)
class Reply:
    status: int
    data: object
    link: str = ''

class ScriptedTransport:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []
    def request(self, method, url, body=None):
        self.calls.append((method,url,copy.deepcopy(body)))
        need(bool(self.script),'FIXTURE_SCRIPT_EXHAUSTED')
        m,u,r = self.script.pop(0)
        need((m,u)==(method,url),'FIXTURE_REQUEST_MISMATCH')
        if isinstance(r,Exception): raise r
        need(type(r) is Reply,'FIXTURE_REPLY_TYPE')
        return copy.deepcopy(r)

class Publisher:
    def __init__(self,guard,transport):
        need(type(guard) is Guard and type(transport) is ScriptedTransport,'FIXTURE_TYPES_ONLY')
        self.g=guard; self.t=transport

    def _halt(self,now,reason):
        try: self.g._change('PUBLISHER_HALT_FIXTURE',now,lambda s,_: self.g._halt(s,reason),False)
        except Exception: reason='JOURNAL_UNAVAILABLE:'+reason
        return {'mode':'FIXTURE_PUBLISHER_ONLY','status':'HALT','reason':reason,'live_authorized':False}

    def _get(self,url,now):
        # Reserve each individual simulated GET before transport, even readback while a write is pending.
        def charge(s,_):
            need(now+MARGIN<min(timestamp(s['plan']['expires_at']),timestamp(s['receipt']['expires_at'])),'TIME_MARGIN')
            need(s['reads']<READ_CAP,'READ_BUDGET')
            s['reads']+=1
        self.g._change('PUBLISHER_GET_RESERVED_FIXTURE',now,charge)
        r=self.t.request('GET',url)
        need(type(r.status) is int and r.status==200,'GET_NOT_200')
        return r

    @staticmethod
    def _identity(row):
        need(type(row) is dict and positive(row.get('number')) and positive(row.get('id')),'ISSUE_IDENTITY')
        need(row.get('repository_url')==REPO_URL and row.get('url')==BASE+'/'+str(row['number']),'ISSUE_REPOSITORY')
        need(row.get('state') in ('open','closed') and type(row.get('title')) is str and (row.get('body') is None or type(row.get('body')) is str),'ISSUE_FIELDS')
        return row['number'],row['id']

    def _inventory(self,plan,step,now):
        remaining=plan['steps']['AB'.index(step):]; numbers=set(); ids=set(); declared_last=None
        for page in range(1,MAX_PAGES+1):
            r=self._get(page_url(page),now)
            need(type(r.data) is list and len(r.data)<=100,'INVENTORY_SHAPE')
            need(page==1 or bool(r.data),'EMPTY_CONTINUATION_PAGE')
            for row in r.data:
                n,i=self._identity(row)
                need(n not in numbers and i not in ids,'INVENTORY_DUPLICATE_ID')
                numbers.add(n); ids.add(i)
                # Conservative collision check includes closed Issues and PRs.
                content=row['title']+'\n'+(row['body'] or '')
                need(all(s['task_id'] not in content and s['nonce'] not in content for s in remaining),'EXISTING_TASK_OR_NONCE')
            need(type(r.link) is str,'LINK_TYPE')
            if not r.link:
                need(declared_last is None or declared_last==page,'LINK_INCOMPLETE')
                return numbers,ids
            # Intentionally strict subset of RFC Link syntax; unknown forms stop.
            # Only next and last, prev and first, with exact generated same-repo URL.
            links={}
            import re
            for part in r.link.split(','):
                m=re.fullmatch(r'\s*<([^<>]+)>;\s*rel="(next|last|prev|first)"\s*',part)
                need(m is not None and m[2] not in links,'LINK_INVALID')
                target=m[1]; rel=m[2]
                mt=re.fullmatch(re.escape(page_url(1)[:-1])+r'([1-9][0-9]{0,2})',target)
                need(mt is not None,'LINK_SCOPE'); links[rel]=int(mt[1])
            need('first' not in links or links['first']==1,'LINK_FIRST')
            need('prev' not in links or links['prev']==page-1,'LINK_PREV')
            need('last' not in links or page<=links['last']<=MAX_PAGES,'PAGE_CAP')
            if 'last' in links:
                need(declared_last is None or declared_last==links['last'],'LINK_LAST_CHANGED')
                declared_last=links['last']
            if 'next' not in links:
                need(declared_last is None or declared_last==page,'LINK_INCOMPLETE')
                return numbers,ids
            need(bool(r.data) and links['next']==page+1 and page<MAX_PAGES and (declared_last is None or declared_last>=page+1),'LINK_NEXT')
        raise Invalid('PAGE_CAP')

    def _ack(self,row,expected,plan,now,prior):
        n,i=self._identity(row)
        need(n not in prior[0] and i not in prior[1],'ACK_EXISTING_ID')
        need('pull_request' not in row and row['state']=='open' and row['title']==expected['title'] and row['body']==expected['body'],'ACK_CONTENT')
        need(type(row.get('user')) is dict and row['user'].get('login')==LOGIN,'ACK_AUTHOR')
        need(type(row.get('comments')) is int and row['comments']==0,'ACK_COMMENTS')
        need(timestamp(plan['created_at'])<=timestamp(row.get('created_at'))<=now,'ACK_TIME')
        return n,i,row['created_at']

    def publish(self,step,now,*,slot_empty):
        ticket=None
        try:
            clock_text(now); state=self.g.inspect(); plan=state['plan']
            need(step in ('A','B') and slot_empty is True,'FIXTURE_SLOT_OR_STEP')
            need(not state['revoked'] and not state['halt_reason'],'STOP_LATCHED')
            if state['pending'] is not None:
                self.g.recover(now); return self._halt(now,'UNSETTLED_RESERVATION_NO_RETRY')
            need(now>=timestamp(state['clock']),'CLOCK_ROLLBACK')
            check_fixture_receipt(plan,state['receipt'],now)
            need(state['snapshot']['steps']['AB'.index(step)]['phase']=='NEW','STEP_ALREADY_USED')
            need(step=='A' or state['snapshot']['steps'][0]['phase']=='RELEASED','NOT_NEXT_STEP')
            prior=self._inventory(plan,step,now)
            # One read budget entry must remain for mandatory readback.
            def observed(s,_):
                need(s['pending'] is None and s['reads']<READ_CAP,'READBACK_BUDGET')
                s['inventory_at']=clock_text(now);s['snapshot']['inventory_complete']=True;s['snapshot']['slot_empty']=True
            self.g._change('PUBLISHER_INVENTORY_FIXTURE',now,observed)
            ticket=self.g.reserve(step,'issue',now)
            expected=payload(plan,step)
            r=self.t.request('POST',BASE,expected)
            need(type(r.status) is int and r.status==201,'POST_NOT_201')
            ack=self._ack(r.data,expected,plan,now,prior)
            rb=self._get(BASE+'/'+str(ack[0]),now)
            need(not rb.link and self._ack(rb.data,expected,plan,now,prior)==ack,'READBACK_MISMATCH')
            s=plan['steps']['AB'.index(step)]
            proof={'issue':ack[0],'issue_id':ack[1],'task_id':s['task_id'],'nonce':s['nonce']}
            need(self.g.settle(ticket,now,'CONFIRMED',proof),'SETTLE_FAILED')
            return {'mode':'FIXTURE_PUBLISHER_ONLY','status':'CONFIRMED','proof':proof,'live_authorized':False}
        except Exception as e:
            reason=str(e) if isinstance(e,Invalid) else type(e).__name__
            if ticket is not None:
                try: self.g.settle(ticket,now,'UNCERTAIN')
                except Exception: pass
                reason='UNCERTAIN_NO_RETRY:'+reason
            return self._halt(now,reason)
