"""Windows foreground review rehearsal: explicit local consent for TWO GET only.
No LIVE permit, POST, agentapi, configuration change, or persistent capability.
The account/console check is a cooperative same-user gate, not authentication
against another process running as that user. Run from a human-owned console.
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import subprocess
import sys
from plan_protocol import need, Invalid, digest, canonical, timestamp, REPO, load
from live_plan_proposal import SOURCE_HASHES, LIMITS, validate_proposal
from live_boundary_contract import AttemptJournal
from https_rehearsal import MeteredHTTPSRead, utc_text
from live_read_preflight import read_vault, ROOT

PACKAGE = Path(__file__).resolve().parent
ACTIVE = ('inbox/AB7-SLOT.task.json','outbox/AB7-SLOT.result.json',
          'state/AB7_SLOT_TRANSPORT.started','state/AB7_SLOT_DISPATCH.started',
          'state/AB7_SLOT_POST.started','state/AB74V32_dispatch.json',
          'state/AB74V32_conversation.json','state/AB74V32_stop.json')
PS_CHECK = r"""
$ErrorActionPreference='Stop'
$t=Get-ScheduledTask -TaskName 'AI_AGENT_BRIDGE_RUNTIME_SERVICE'
$me=[System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
try {$s=([System.Security.Principal.NTAccount]::new($t.Principal.UserId)).Translate([System.Security.Principal.SecurityIdentifier]).Value} catch {$s=''}
[ordered]@{same_account=($me -eq $s);state=[string]$t.State;level=[string]$t.Principal.RunLevel} | ConvertTo-Json -Compress
"""

def sha(path):
    need(path.is_file() and not path.is_symlink(),'SOURCE_MISSING')
    return hashlib.sha256(path.read_bytes()).hexdigest()

def package_hash(root):
    mf=root/'SHA256SUMS.txt'; rows=mf.read_text(encoding='ascii').splitlines(); seen=set()
    for line in rows:
        m=re.fullmatch(r'([a-f0-9]{64})  ([A-Za-z0-9_.\-/]+)',line)
        need(m is not None,'MANIFEST_SYNTAX')
        rel=m[2]; p=PurePosixPath(rel)
        need(not p.is_absolute() and str(p)==rel and '..' not in p.parts and rel not in seen and rel!='SHA256SUMS.txt','MANIFEST_PATH')
        seen.add(rel)
        path=root.joinpath(*p.parts)
        need(path.resolve().is_relative_to(root.resolve()) and sha(path)==m[1],'MANIFEST_HASH')
    actual={p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file()}
    need(actual==seen|{'SHA256SUMS.txt'},'PACKAGE_INVENTORY')
    need({'owner_review.py','test_owner_review.py','https_rehearsal.py','live_plan_proposal.py'}<=seen,'MANIFEST_REQUIRED')
    return sha(mf)

def local_sources(root):
    for name,h in SOURCE_HASHES.items(): need(sha(root/name)==h,'INSTALLED_RUNTIME_HASH')
    return True

def local_slot(root,now):
    ws=root/'AI_AGENT_BRIDGE_AB1_1A'; state=ws/'state/AB84_loop_service'
    need(ws.is_dir() and state.is_dir(),'RUNTIME_STATE_MISSING')
    need(not any((ws/x).exists() for x in ACTIVE),'SLOT_NOT_EMPTY')
    need(not (state/'halt.json').exists() and not (state/'staging').exists(),'RUNTIME_HALTED_OR_STAGING')
    need(sorted(p.name for p in (state/'jobs').iterdir())==['1'],'JOB_CHECKPOINT_CHANGED')
    a=load((state/'jobs/1/arm.json').read_bytes())
    need(a=={'issue':16,'task_id':'AB7-AB84-A','nonce':'538bba641670d2c3becfbcabf22d0e78'},'OLD_JOB_IDENTITY')
    need(load((state/'jobs/1/released.json').read_bytes())==a,'OLD_JOB_NOT_RELEASED')
    permit=state/'permit.json'
    if permit.exists():
        p=load(permit.read_bytes()); need(set(p)=={'version','expires_at','max_jobs'} and p['version']==1 and p['max_jobs']==2,'OLD_PERMIT_SHAPE')
        need(timestamp(p['expires_at'])<=timestamp(now),'OLD_PERMIT_ACTIVE')

def windows_context():
    need(os.name=='nt' and sys.stdin.isatty() and sys.stdout.isatty(),'LOCAL_INTERACTIVE_WINDOWS_REQUIRED')
    import ctypes as c
    from ctypes import wintypes as w
    k=c.WinDLL('kernel32',use_last_error=True)
    k.GetStdHandle.argtypes=[w.DWORD]; k.GetStdHandle.restype=w.HANDLE
    k.GetConsoleMode.argtypes=[w.HANDLE,c.POINTER(w.DWORD)];k.GetConsoleMode.restype=w.BOOL
    for n in (-10,-11):
        mode=w.DWORD();need(bool(k.GetConsoleMode(k.GetStdHandle(n & 0xffffffff),c.byref(mode))),'WINDOWS_CONSOLE_REQUIRED')
    session=w.DWORD();k.ProcessIdToSessionId.argtypes=[w.DWORD,c.POINTER(w.DWORD)];k.ProcessIdToSessionId.restype=w.BOOL
    need(bool(k.ProcessIdToSessionId(os.getpid(),c.byref(session))) and session.value>0,'INTERACTIVE_SESSION_REQUIRED')
    exe=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
    r=subprocess.run([str(exe),'-NoProfile','-NonInteractive','-Command',PS_CHECK],capture_output=True,timeout=15,check=True)
    check_context(json.loads(r.stdout.decode('utf-8-sig')))

def check_context(x):
    need(type(x) is dict and x=={'same_account':True,'state':'Running','level':'Limited'} and x['same_account'] is True,'TASK_ACCOUNT_OR_STATE')

def make_plan(now,h):
    start=timestamp(now); end=(start+dt.timedelta(minutes=10)).strftime('%Y-%m-%dT%H:%M:%SZ'); tag=secrets.token_hex(8).upper()
    return {'version':1,'mode':'LIVE_PROPOSAL_NOT_AUTHORIZED','plan_id':'AB84D-LIVE-'+tag,
            'repository':REPO,'repository_id':1476547815,'source_hashes':dict(SOURCE_HASHES),'candidate_sha256':h,
            'created_at':now,'expires_at':end,'limits':dict(LIMITS),
            'steps':[{'step':c,'task_id':'AB7-AB84D-LIVE-'+tag+'-'+c,'nonce':secrets.token_hex(16),
                      'task_type':'echo_ping','allowed_scope':['echo','write:bridge_outbox'],'model_preference':'Gemini Flash',
                      'after':'START' if c=='A' else 'A_VERIFIED_AND_RELEASED'} for c in 'AB']}

def review(p,h,*,clock=utc_text,ask=input,show=print):
    start=clock(); out=validate_proposal(p,start,reviewed_candidate_hash=h,historical_identities=[])
    ph=out['plan_sha256']; challenge='REVIEW READ ONLY '+ph[:12].upper()+' '+secrets.token_hex(4).upper()
    show('DRAFT PLAN (NOT AUTHORIZED):\n'+json.dumps(p,indent=2,sort_keys=True))
    show('PLAN_SHA256: '+ph+'\nTHIS SESSION: MAX 2 GET, 0 POST, 0 AI. NO LIVE PERMIT.\nTYPE EXACTLY: '+challenge)
    need(ask('Confirmation: ') == challenge,'OWNER_DECLINED_OR_MISMATCH')
    now=clock(); need(timestamp(now)>=timestamp(start),'CLOCK_ROLLBACK')
    need(validate_proposal(p,now,reviewed_candidate_hash=h,historical_identities=[])['plan_sha256']==ph,'PLAN_CHANGED')
    return {'mode':'READ_REVIEW_ONLY','plan_sha256':ph,'confirmed_at':now,'live_authorized':False}

def check_inventory(rows,p):
    need(type(rows) is list and len(rows)==16,'CHECKPOINT_COUNT_CHANGED')
    need({x['number'] for x in rows}==set(range(1,17)),'CHECKPOINT_SEQUENCE_CHANGED')
    a=next(x for x in rows if x['number']==16)
    need(a['id']==6693800912 and a['state']=='open' and a['comments']==1 and a['user']['login']=='ngoduyhung2003' and 'pull_request' not in a,'CHECKPOINT_A_CHANGED')
    for row in rows:
        text=row['title']+'\n'+(row['body'] or '')
        need(not any(x in text for x in ('AB7-AB84-B','AB84C-WRITE-PROBE-001')),'OLD_WRITE_APPEARED')
        for s in p['steps']: need(s['task_id'] not in text and s['nonce'] not in text,'PROPOSAL_COLLISION')

def run_reads(p,receipt,j,wire,*,clock=utc_text):
    need(receipt['mode']=='READ_REVIEW_ONLY' and receipt['live_authorized'] is False and receipt['plan_sha256']==digest(p)==j.plan_hash and j.expiry==p['expires_at'],'REVIEW_BINDING')
    need(sum(j.status()['counts'].values())==0,'REVIEW_ALREADY_USED')
    need(timestamp(receipt['confirmed_at'])<=timestamp(clock()),'CLOCK_ROLLBACK')
    wire.read('OWNER_REVIEW:REPO','repo')
    rows=wire.read('OWNER_REVIEW:INVENTORY','inventory',page=1)
    check_inventory(rows,p)
    need(j.status()['counts']=={'GET':2,'ISSUE_POST':0,'COMMENT_POST':0} and j.status()['unsettled']==0,'READ_BUDGET')
    return {'mode':'READ_REVIEW_ONLY','plan_sha256':digest(p),'confirmed_at':receipt['confirmed_at'],'issue_count':16,'http_get':2,'github_writes':0,'ai_dispatch':0,'live_authorized':False}

def main():
    j=None
    try:
        need(len(sys.argv)==1,'NO_ARGUMENTS_SUPPORTED')
        windows_context(); h=package_hash(PACKAGE);local_sources(ROOT);local_slot(ROOT,utc_text())
        p=make_plan(utc_text(),h)
        receipt=review(p,h)
        # Never persist a reusable permit. One run directory reserved exclusively.
        output=PACKAGE.parent/(PACKAGE.name+'_READ_REVIEW_EVIDENCE')
        output.mkdir(exist_ok=False)
        local_sources(ROOT); local_slot(ROOT,utc_text())
        j=AttemptJournal(output/'http_journal.db',digest(p),p['expires_at'],create=True)
        wire=MeteredHTTPSRead(j,read_vault())
        result=run_reads(p,receipt,j,wire)
        with (output/'review_result.json').open('xb') as f: f.write(canonical(result))
        print('OWNER_CONSOLE_REVIEW: PASS\nMETERED_HTTPS_READ: PASS\nHTTP_GET: 2\nISSUES: 16')
        return 0
    except (Exception,KeyboardInterrupt) as e:
        code=str(e) if type(e) is Invalid and re.fullmatch(r'[A-Z0-9_]{1,80}',str(e)) else type(e).__name__
        print('OWNER_REVIEW: BLOCKED; '+code)
        if j is not None:
            try: print('HTTP_GET_RESERVED:',j.status()['counts']['GET'])
            except Exception: print('HTTP_JOURNAL: UNVERIFIED')
        return 3
    finally:
        print('GITHUB_WRITES: 0\nAI_DISPATCH: 0\nLIVE_AUTHORIZATION: DISABLED')

if __name__=='__main__': sys.exit(main())
