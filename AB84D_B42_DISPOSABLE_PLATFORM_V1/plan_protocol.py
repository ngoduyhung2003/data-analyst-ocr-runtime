"""AB8.4d D2.2 offline-only protocol reference. No I/O, network, AI or permits issued."""
import hashlib
import json
import re
from datetime import datetime, timezone, timedelta

REPO = 'ngoduyhung2003/ai-agent-bridge-queue'
BASELINE = '8055025fd22e45367b9a5b9d188c4c8609399ffddfa10993811cd598c5413d26'
LIMITS = {'max_tasks': 2, 'max_issue_posts': 2, 'max_result_posts': 2, 'max_dispatches': 2, 'max_attempts_per_action': 1}
OLD_TASKS = {'AB7-AB84-A', 'AB7-AB84-B', 'AB7-SERVICE-001', 'AB7-SERVICE-002'}
OLD_NONCES = {'538bba641670d2c3becfbcabf22d0e78', 'b3ab550b9c66fb8920ccd3063f29f8a2', 'af39d2b04f874ea59c8f1d6e3720b541', 'c4f8a2d7e0914b36a59c0e72f183bd64'}
class Invalid(ValueError): pass

def need(ok, code):
    if not ok: raise Invalid(code)

def pairs(items):
    obj = {}
    for k,v in items:
        need(k not in obj, 'DUPLICATE_KEY')
        obj[k]=v
    return obj

def load(raw):
    need(type(raw) is bytes and len(raw)<=16384, 'SIZE_OR_TYPE')
    try: return json.loads(raw.decode('utf-8'),object_pairs_hook=pairs,parse_constant=lambda _: (_ for _ in ()).throw(Invalid('NONFINITE')))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as e: raise Invalid('INVALID_JSON') from e

def fields(d, keys):
    need(type(d) is dict and set(d)==set(keys.split()), 'FIELD_SET')

def match(x, pattern): return type(x) is str and re.fullmatch(pattern,x) is not None

def timestamp(x):
    need(match(x,r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z'), 'TIMESTAMP_FORMAT')
    try: return datetime.strptime(x,'%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    except ValueError as e: raise Invalid('TIMESTAMP_INVALID') from e

def canonical(d):
    return json.dumps(d,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')

def digest(d): return hashlib.sha256(canonical(d)).hexdigest()

def validate_plan(p, now):
    fields(p,'version mode plan_id repository runtime_sha256 created_at expires_at limits steps')
    need(type(p['version']) is int and p['version']==1,'VERSION')
    need(p['mode']=='FIXTURE_ONLY','NOT_FIXTURE_ONLY')
    need(match(p['plan_id'],r'AB84D-FIXTURE-[A-Z0-9]{8,24}'),'PLAN_ID')
    need(p['repository']==REPO,'REPOSITORY')
    need(p['runtime_sha256']==BASELINE,'BASELINE_HASH')
    start,end=timestamp(p['created_at']),timestamp(p['expires_at'])
    need(start<=now<end and timedelta(0)<end-start<=timedelta(hours=2),'PLAN_TIME')
    fields(p['limits'],' '.join(LIMITS))
    need(all(type(p['limits'][k]) is int and p['limits'][k]==v for k,v in LIMITS.items()),'LIMITS')
    steps=p['steps']
    need(type(steps) is list and len(steps)==2,'STEP_COUNT')
    ids=set(OLD_TASKS); nonces=set(OLD_NONCES)
    for i,s in enumerate(steps):
        fields(s,'step task_id nonce task_type allowed_scope model_preference after')
        need(s['step']=='AB'[i] and s['after']==('START' if i==0 else 'A_VERIFIED_AND_RELEASED'),'ORDER')
        need(match(s['task_id'],r'AB7-AB84D-FIXTURE-[A-Z0-9]{8,16}-[AB]') and s['task_id'].endswith('-'+'AB'[i]) and s['task_id'] not in ids,'TASK_ID')
        need(match(s['nonce'],r'[a-f0-9]{32}') and s['nonce'] not in nonces,'NONCE')
        ids.add(s['task_id']); nonces.add(s['nonce'])
        need(s['task_type']=='echo_ping' and s['allowed_scope']==['echo','write:bridge_outbox'] and s['model_preference']=='Gemini Flash','SCOPE')
    return digest(p)

def check_fixture_receipt(p,r,now):
    """Pure simulation of hash/time binding. NOT proof of owner identity or consent."""
    h=validate_plan(p,now)
    fields(r,'mode plan_id plan_sha256 expires_at')
    need(r['mode']=='SIMULATED_NOT_AUTHORIZATION','NOT_FIXTURE_RECEIPT')
    need(r['plan_id']==p['plan_id'] and r['plan_sha256']==h,'RECEIPT_BINDING')
    need(now<timestamp(r['expires_at'])<=timestamp(p['expires_at']),'RECEIPT_TIME')
    return h
