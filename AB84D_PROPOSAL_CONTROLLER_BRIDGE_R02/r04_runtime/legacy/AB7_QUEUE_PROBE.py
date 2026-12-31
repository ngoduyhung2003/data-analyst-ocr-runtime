"""AB7.3a: read-only queue inventory. No writes to GitHub, no agent dispatch."""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
import urllib.parse
import urllib.request
from collections import Counter
from AB7_CREDENTIAL import WindowsVault, validate_token, verify_repo, NoRedirect, Blocked, REPO

ROOT = Path('D:/AI-SYSTEM/AI_AGENT_BRIDGE_AB1_1A')
LOGIN = 'ngoduyhung2003'
BASE = 'https://api.github.com/repos/' + REPO
LIMIT = 30
MAX_BYTES = 2 * 1024 * 1024

class ReadOnly:
    def __init__(self, token):
        self.token = validate_token(token)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    def get(self, number=None):
        if number is None:
            route = '/issues'
            params = {'state':'open','per_page':LIMIT,'page':1,'sort':'created','direction':'asc'}
        else:
            if type(number) is not int or number <= 0:
                raise Blocked('INVALID_ISSUE_NUMBER')
            route = f'/issues/{number}/comments'
            params = {'per_page':LIMIT,'page':1}
        req = urllib.request.Request(BASE+route+'?'+urllib.parse.urlencode(params), method='GET', headers={
            'Authorization':'Bearer '+self.token, 'Accept':'application/vnd.github+json',
            'X-GitHub-Api-Version':'2022-11-28','User-Agent':'agent-bridge-ab7-queue-probe/1.0'})
        with self.opener.open(req, timeout=15) as res:
            if res.status != 200:
                raise Blocked('UNEXPECTED_HTTP_STATUS')
            body = res.read(MAX_BYTES+1)
        if len(body)>MAX_BYTES:
            raise Blocked('RESPONSE_LIMIT')
        items = json.loads(body)
        if not isinstance(items,list) or len(items)>=LIMIT or not all(isinstance(i,dict) for i in items):
            raise Blocked('PAGE_LIMIT_OR_INVALID_RESPONSE')
        return items


def inspect(get, root, now):
    from agent_bridge.config import Config
    from agent_bridge.protocol import parse_block, validate_task_schema, validate_result_schema, ProtocolError, RESULT_BLOCK_TAG
    from agent_bridge.validator import validate_task
    from agent_bridge.queue_publisher import ResultPublisher
    from agent_bridge.util import parse_iso
    data=json.loads((root/'config'/'bridge.config.example.json').read_text(encoding='utf-8'))
    data['allowed_issue_authors']=[LOGIN]
    data['bridge_github_login']=LOGIN
    data['repository']['allowed']=REPO
    cfg=Config(data,root,root)
    records=[]
    seen=set()
    for issue in get():
        number=issue.get('number')
        if type(number) is not int or number<=0 or number in seen:
            raise Blocked('INVALID_OR_DUPLICATE_ISSUE')
        seen.add(number)
        status='IGNORED'
        body=issue.get('body')
        author=(issue.get('user') or {}).get('login')
        if 'pull_request' in issue or issue.get('state')!='open' or not isinstance(body,str) or '```agent-bridge-task' not in body:
            records.append((number,status)); continue
        if author!=LOGIN:
            records.append((number,'REJECTED')); continue
        try:
            t=validate_task_schema(parse_block(body))
            # Inspect completed history before rejecting expiration, but require the same parties/project.
            if (t['protocol_version']!='1.0' or t['project_id']!=cfg.project_id or t['sender'] not in cfg.allowed_senders or t['receiver']!=cfg.receiver_id):
                raise ProtocolError('identity_mismatch')
        except ProtocolError:
            records.append((number,'REJECTED')); continue
        marker=ResultPublisher.marker(t['task_id'],t['nonce'])
        matching=[]
        suspicious=False
        for c in get(number):
            cb=c.get('body')
            if not isinstance(cb,str) or marker not in cb:
                continue
            try:
                if (c.get('user') or {}).get('login')!=LOGIN:
                    raise ProtocolError('author_mismatch')
                r=validate_result_schema(parse_block(cb,tag=RESULT_BLOCK_TAG))
                if (r['project_id'],r['task_id'],r['nonce'],r['sender'],r['receiver'])!=(t['project_id'],t['task_id'],t['nonce'],t['receiver'],t['sender']):
                    raise ProtocolError('result_mismatch')
                if parse_iso(r['completed_at'])>=parse_iso(t['expires_at']) or parse_iso(r['completed_at'])>now:
                    raise ProtocolError('result_time')
                if t['task_type']=='echo_ping' and r['status']=='completed' and r['result']!={'echo_nonce':t['nonce']}:
                    raise ProtocolError('echo_mismatch')
                matching.append(r)
            except (ProtocolError,ValueError,TypeError):
                suspicious=True
        if suspicious or len(matching)>1:
            status='REVIEW_REQUIRED'
        elif matching:
            status='RESULT_ALREADY_PRESENT'  # receipt, not independent agent authentication
        else:
            try:
                t,approval=validate_task(t,author_login=author,cfg=cfg,now=now)
                status='AWAITING_APPROVAL' if approval else 'CANDIDATE_READ_ONLY'
            except ProtocolError as e:
                status='EXPIRED' if e.code=='expired' else 'REJECTED'
        records.append((number,status))
    return records


def main():
    try:
        if os.name!='nt' or not (ROOT/'agent_bridge'/'protocol.py').is_file():
            raise Blocked('WRONG_WORKSPACE')
        sys.path.insert(0,str(ROOT))
        token=WindowsVault().read()
        if token is None:
            raise Blocked('VAULT_ENTRY_MISSING')
        verify_repo(token)
        records=inspect(ReadOnly(token).get,ROOT,datetime.now(timezone.utc))
        for number,status in records:
            print(f'ISSUE #{number}: {status}')
        counts=Counter(status for _,status in records)
        print('RESULT_ALREADY_PRESENT:',counts['RESULT_ALREADY_PRESENT'])
        print('CANDIDATE_READ_ONLY:',counts['CANDIDATE_READ_ONLY'])
        print('DISPATCH: 0\nGITHUB_WRITES: 0\nQUEUE_PROBE: PASS',flush=True)
        return 0
    except Exception:
        print('QUEUE_PROBE: BLOCKED (credential, API limit, metadata or local error)',flush=True)
        return 3

if __name__=='__main__':
    sys.exit(main())
