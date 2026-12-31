"""D3.6c1: explicitly invoked, fixed-repository read-only Windows preflight.
No task publication, agent dispatch, permit creation, or runtime changes.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import ssl
import sys
import types
import urllib.request
import urllib.error
from plan_protocol import REPO, need, Invalid, pairs

BASE = 'https://api.github.com/repos/' + REPO
ROUTES = (BASE, BASE+'/issues?state=all&sort=created&direction=desc&per_page=100&page=1', BASE+'/issues/16/comments?per_page=100&page=1')
MAX_BYTES = 2*1024*1024
CRED_HASH = 'cd5817d569fd442eaa5e1faf3bf6d9ae615216b95fbcab667c8e840bdcfb3e7f'
RUNTIME_HASH = '8055025fd22e45367b9a5b9d188c4c8609399ffddfa10993811cd598c5413d26'
ROOT = Path('D:/AI-SYSTEM')
LOGIN = 'ngoduyhung2003'

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def strict_json(raw):
    need(type(raw) is bytes and len(raw)<=MAX_BYTES,'RESPONSE_LIMIT')
    return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(Invalid('NONFINITE')))

def read_vault():
    need(os.name=='nt','WINDOWS_ONLY')
    need(hashlib.sha256((ROOT/'AB84_LOOP_SERVICE.py').read_bytes()).hexdigest()==RUNTIME_HASH,'RUNTIME_HASH')
    source=(ROOT/'AB7_CREDENTIAL.py').read_bytes()
    need(hashlib.sha256(source).hexdigest()==CRED_HASH,'CREDENTIAL_SOURCE_HASH')
    module=types.ModuleType('_ab84d_verified_credential')
    exec(compile(source,'AB7_CREDENTIAL.py','exec'),module.__dict__)
    return module.validate_token(module.WindowsVault().read())

class ReadOnly:
    def __init__(self,token,opener=None):
        need(type(token) is str and re.fullmatch(r'github_pat_[A-Za-z0-9_]{20,500}',token) is not None,'PAT_FORMAT')
        self._token=token
        self._opener=opener if opener is not None else urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect(),urllib.request.HTTPSHandler(context=ssl.create_default_context()))
        self.attempts=0
    def get(self,url):
        need(self.attempts<len(ROUTES) and url==ROUTES[self.attempts],'READ_ROUTE_OR_BUDGET')
        self.attempts+=1
        req=urllib.request.Request(url,method='GET',headers={'Authorization':'Bearer '+self._token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'ab84d-read-preflight/1.0'})
        try:
            with self._opener.open(req,timeout=12) as res:
                need(res.status==200 and res.geturl()==url,'HTTP_STATUS_OR_URL')
                need(not res.headers.get('Link'),'PAGINATION_REQUIRES_REVIEW')
                return strict_json(res.read(MAX_BYTES+1))
        except urllib.error.HTTPError as e:
            code=int(e.code);e.close();raise Invalid('HTTP_'+str(code)) from None
        except (OSError,TimeoutError,ValueError,UnicodeError) as e:
            if isinstance(e,Invalid): raise
            raise Invalid('READ_OR_JSON_ERROR') from None

def checkpoint(get):
    repo=get(ROUTES[0]);need(type(repo) is dict and repo.get('id')==1476547815 and repo.get('full_name')==REPO and repo.get('private') is True,'REPO_IDENTITY')
    rows=get(ROUTES[1]);need(type(rows) is list and len(rows)==16,'CHECKPOINT_COUNT_CHANGED')
    ids=set(); nums=set(); a=None
    for row in rows:
        need(type(row) is dict,'ISSUE_SHAPE')
        n,i=row.get('number'),row.get('id');need(type(n) is int and n>0 and type(i) is int and i>0 and n not in nums and i not in ids,'ISSUE_IDENTITY')
        nums.add(n);ids.add(i)
        need(row.get('repository_url')==BASE and row.get('url')==BASE+'/issues/'+str(n) and row.get('state') in ('open','closed'),'ISSUE_SCOPE')
        title,body=row.get('title'),row.get('body');need(type(title) is str and (body is None or type(body) is str),'ISSUE_CONTENT')
        need(not any(x in title+'\n'+(body or '') for x in ('AB7-AB84-B','AB84C-WRITE-PROBE-001')),'OLD_WRITE_APPEARED')
        if n==16: a=row
    need(nums==set(range(1,17)) and a is not None,'CHECKPOINT_SEQUENCE')
    need(a['id']==6693800912 and a['title']=='[TASK] AB7-AB84-A — bounded autonomous loop' and a['state']=='open' and a.get('comments')==1 and 'pull_request' not in a,'A_CHECKPOINT')
    need(type(a.get('user')) is dict and a['user'].get('login')==LOGIN and 'AB7-AB84-A' in (a['body'] or '') and '538bba641670d2c3becfbcabf22d0e78' in a['body'],'A_IDENTITY')
    comments=get(ROUTES[2]);need(type(comments) is list and len(comments)==1,'COMMENT_COUNT')
    c=comments[0];need(type(c) is dict and c.get('id')==7275214119 and c.get('issue_url')==BASE+'/issues/16' and type(c.get('user')) is dict and c['user'].get('login')==LOGIN,'COMMENT_IDENTITY')
    need(type(c.get('body')) is str and 'AB7-AB84-A' in c['body'] and '538bba641670d2c3becfbcabf22d0e78' in c['body'],'COMMENT_MARKER')
    return {'issue_count':len(rows),'latest_issue':16,'comment_id':c['id']}

def main():
    t=None
    try:
        t=ReadOnly(read_vault()); out=checkpoint(t.get)
        print('LOCAL_SOURCE_HASHES: PASS\nPAT_READ: PASS\nPRIVATE_REPO: PASS\nISSUES: '+str(out['issue_count'])+'\nCHECKPOINT_16_RECEIPT: PRESENT\nHTTP_GET_ATTEMPTS: '+str(t.attempts)+'\nREAD_PREFLIGHT: PASS')
        return 0
    except Exception:
        # Do not echo exceptions, headers, raw response or token. Detailed diagnosis via offline tests.
        print('READ_PREFLIGHT: BLOCKED\nHTTP_GET_ATTEMPTS: '+str(t.attempts if t else 0))
        return 3
    finally:
        print('GITHUB_WRITES: 0\nAI_DISPATCH: 0\nLIVE_AUTHORIZATION: DISABLED')

if __name__=='__main__': sys.exit(main())
