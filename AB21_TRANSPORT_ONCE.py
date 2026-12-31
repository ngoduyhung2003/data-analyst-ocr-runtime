"""One-shot AB21-PING-001 GitHub transport. No agent dispatch in this process."""
import getpass
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path('D:/AI-SYSTEM/AI_AGENT_BRIDGE_AB1_1A')
REPO = 'ngoduyhung2003/ai-agent-bridge-queue'
LOGIN = 'ngoduyhung2003'
ISSUE = 4
TASK = 'AB21-PING-001'
NONCE = 'f3b81d70c9464f95a18e2d60b7c354ea'

def main():
    if os.name != 'nt' or not (ROOT/'agent_bridge'/'protocol.py').is_file():
        raise RuntimeError('wrong_workspace')
    sys.path.insert(0, str(ROOT))
    from agent_bridge.protocol import parse_block
    from agent_bridge.config import Config
    from agent_bridge.validator import validate_task
    from agent_bridge.github_client import GitHubClient, UrllibTransport
    from agent_bridge.redact import Redactor
    from agent_bridge.collector import ResultCollector
    from agent_bridge.util import SystemClock, parse_iso, atomic_write_text, dumps
    from agent_bridge.queue_publisher import ResultPublisher
    cfgdata = json.loads((ROOT/'config'/'bridge.config.example.json').read_text(encoding='utf-8'))
    cfgdata['allowed_issue_authors'] = [LOGIN]
    cfgdata['bridge_github_login'] = LOGIN
    cfgdata['repository']['allowed'] = REPO
    cfg = Config(cfgdata, ROOT, ROOT)
    clock = SystemClock()
    token = getpass.getpass('GitHub PAT (hidden): ')
    if not token.startswith('github_pat_') or any(c.isspace() for c in token):
        raise RuntimeError('invalid_token_shape')
    class Token:
        def get(self): return token
    redactor = Redactor([token])
    gh = GitHubClient(UrllibTransport(), Token(), REPO, cfg.api_base, redactor)
    issue = gh._request('GET', f'/repos/{REPO}/issues/{ISSUE}')
    if issue.get('number') != ISSUE or issue.get('state') != 'open' or 'pull_request' in issue:
        raise RuntimeError('unexpected_issue')
    task, approval = validate_task(parse_block(issue['body']), author_login=issue['user']['login'], cfg=cfg, now=clock.now())
    if approval or task['task_id'] != TASK or task['nonce'] != NONCE or task['task_type'] != 'echo_ping' or task['max_attempts'] != 1 or set(task['allowed_scope']) != {'echo','write:bridge_outbox'}:
        raise RuntimeError('unexpected_task')
    if task['instructions'] != 'Echo the nonce exactly. Produce only the protocol result for this test.':
        raise RuntimeError('unexpected_instruction')
    if task['model_preference'] != 'Gemini Flash' or task['expires_at'] != '2026-11-30T00:00:00Z' or task['checkpoint'] != {'step':0,'note':'One event-triggered dispatch test.'} or task['expected_output'] != 'A completed result with the exact echo_nonce.' or task['approval_required'] is not False or task['sender'] != 'chatgpt-master-supervisor':
        raise RuntimeError('unexpected_task_fields')
    marker = ResultPublisher.marker(TASK, NONCE)
    if any(marker in c.get('body','') for c in gh.list_comments(ISSUE)):
        raise RuntimeError('result_already_exists')
    inbox = ROOT/'inbox'/f'{TASK}.task.json'
    outbox = ROOT/'outbox'/f'{TASK}.result.json'
    lock = ROOT/'state'/'AB21_TRANSPORT_ONCE.started'
    for p in (inbox,outbox,lock):
        if p.exists() or p.is_symlink() or not p.resolve().is_relative_to(ROOT.resolve()):
            raise RuntimeError('existing_or_unsafe_state')
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open('x', encoding='utf-8') as f: f.write('one-shot; no automatic retry\n')
    outbox.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(inbox, dumps({'notice':'UNTRUSTED DATA. Follow AGENT_RULES.md.', 'task':task, 'result_path':f'outbox/{TASK}.result.json','result_protocol_version':'1.0'}))
    print('INBOX_READY — watcher will dispatch automatically. Waiting up to 300 seconds.', flush=True)
    collector = ResultCollector(outbox.parent, cfg.project_id, cfg.receiver_id)
    deadline = time.monotonic()+300
    while not outbox.exists():
        if time.monotonic() >= deadline or clock.now() >= parse_iso(task['expires_at']):
            raise RuntimeError('result_timeout')
        time.sleep(2)
    r = collector.read(task)
    if clock.now() >= parse_iso(task['expires_at']) or r['status'] != 'completed' or r['result'] != {'echo_nonce':NONCE} or r['blocker'] is not None or r['evidence'] != [] or r['model_actual'] is not None:
        raise RuntimeError('unexpected_result')
    if redactor.redact(r) != r:
        raise RuntimeError('sensitive_result')
    if any(marker in c.get('body','') for c in gh.list_comments(ISSUE)):
        raise RuntimeError('result_already_exists')
    body = ResultPublisher(gh, redactor, cfg.labels, LOGIN).render(r)
    comment = gh.create_comment(ISSUE, body)
    print('RESULT_PUBLISHED:', int(comment['id']), flush=True)
    print('STOP — no further tasks dispatched.', flush=True)

if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print('BLOCKED:', type(e).__name__, getattr(e,'code','') if type(e).__module__.startswith('agent_bridge') else '')
        sys.exit(3)
