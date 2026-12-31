"""Validate unapproved plan proposals. Never issue or accept LIVE permits.
A proposal binds to the exact source inventory and a fresh two-Echo plan.
No owner identity is inferred from this hash or from a field in the proposal.
"""
from datetime import timedelta
from plan_protocol import (REPO, BASELINE, OLD_TASKS, OLD_NONCES, need, fields,
                           match, timestamp, digest)
from live_boundary_contract import CAPS

SOURCE_HASHES = {
 'AB84_LOOP_SERVICE.py': BASELINE,
 'AB7_SLOT_WORKER.py':'c9e158cdac6494d67f4683a97ac0473a2e3f0d83728273283d280e6cfdb2dd85',
 'AB7_SLOT_RECYCLE.py':'f51a3bb159e7157c34b1a1945797132852669906a6aeb5664b833ef20f2571e6',
 'AB74_LIFECYCLE_PROBE_V3_2.py':'ffeda678f9867d821d2d13a5186a99e52fd8611e8f549666dc521bcedb956a50',
 'AB74_LIFECYCLE_RELEASE.py':'a7c033ac32bd4b06818bacf5e137b15d7576442556941f76e31b749ef83ba07c',
 'AB74_RUNTIME_PILOT.py':'a430b366a173de813ee43257841d39b7ec213d11d71400098b1d8224013d348a',
 'AB74_RUNTIME_SERVICE.py':'5cc704774bcde4ef1050b1f49d53e77fc557c74be2da8438a32045e403ab2372',
 'AB7_CREDENTIAL.py':'cd5817d569fd442eaa5e1faf3bf6d9ae615216b95fbcab667c8e840bdcfb3e7f',
}
LIMITS={'max_tasks':2,'max_dispatches':2,'max_attempts_per_action':1,'http_get':CAPS['GET'], 'http_issue_post':CAPS['ISSUE_POST'], 'http_comment_post':CAPS['COMMENT_POST']}


def validate_proposal(p, now, *, reviewed_candidate_hash, historical_identities):
    fields(p,'version mode plan_id repository repository_id source_hashes candidate_sha256 created_at expires_at limits steps')
    need(type(p['version']) is int and p['version']==1 and p['mode']=='LIVE_PROPOSAL_NOT_AUTHORIZED','PROPOSAL_ONLY')
    need(match(p['plan_id'],r'AB84D-LIVE-[A-Z0-9]{12,24}'),'PLAN_ID')
    need(p['repository']==REPO and type(p['repository_id']) is int and p['repository_id']==1476547815,'REPOSITORY')
    need(type(p['source_hashes']) is dict and p['source_hashes']==SOURCE_HASHES,'SOURCE_HASHES')
    need(match(reviewed_candidate_hash,r'[a-f0-9]{64}') and p['candidate_sha256']==reviewed_candidate_hash,'CANDIDATE_BINDING')
    start,end,current=timestamp(p['created_at']),timestamp(p['expires_at']),timestamp(now)
    need(start<=current and current+timedelta(seconds=30)<end and timedelta(0)<end-start<=timedelta(hours=2),'PLAN_TIME')
    fields(p['limits'],' '.join(LIMITS));need(all(type(p['limits'][k]) is int and p['limits'][k]==v for k,v in LIMITS.items()),'LIMITS')
    # Caller inventory is an untrusted proposal check input, not authoritative remote proof.
    need(type(historical_identities) is list and len(historical_identities)<=400,'HISTORY_SHAPE')
    ids=set(OLD_TASKS);nonces=set(OLD_NONCES)
    for row in historical_identities:
        fields(row,'task_id nonce');need(type(row['task_id']) is str and match(row['nonce'],r'[a-f0-9]{32}'),'HISTORY_IDENTITY')
        ids.add(row['task_id']);nonces.add(row['nonce'])
    steps=p['steps'];need(type(steps) is list and len(steps)==2,'STEP_COUNT')
    for i,s in enumerate(steps):
        fields(s,'step task_id nonce task_type allowed_scope model_preference after')
        letter='AB'[i]
        need(s['step']==letter and s['after']==('START' if i==0 else 'A_VERIFIED_AND_RELEASED'),'ORDER')
        need(match(s['task_id'],r'AB7-AB84D-LIVE-[A-Z0-9]{12,24}-[AB]') and s['task_id'].endswith('-'+letter) and s['task_id'] not in ids,'TASK_ID')
        need(match(s['nonce'],r'[a-f0-9]{32}') and s['nonce'] not in nonces,'NONCE')
        need(s['task_type']=='echo_ping' and s['allowed_scope']==['echo','write:bridge_outbox'] and s['model_preference']=='Gemini Flash','SCOPE')
        ids.add(s['task_id']);nonces.add(s['nonce'])
    return {'mode':'UNAPPROVED_PLAN_PROPOSAL','plan_sha256':digest(p),'live_authorized':False,'owner_verified':False}
