import copy
import unittest
from plan_protocol import Invalid
from live_plan_proposal import *
NOW='2026-12-01T05:00:00Z'; HASH='b'*64

def plan():
    return {'version':1,'mode':'LIVE_PROPOSAL_NOT_AUTHORIZED','plan_id':'AB84D-LIVE-ABCDEFGHIJKL','repository':REPO,'repository_id':1476547815,'source_hashes':dict(SOURCE_HASHES),'candidate_sha256':HASH,'created_at':NOW,'expires_at':'2026-12-01T06:00:00Z','limits':dict(LIMITS),'steps':[{'step':c,'task_id':'AB7-AB84D-LIVE-ABCDEFGHIJKL-'+c,'nonce':('a' if c=='A' else 'b')*32,'task_type':'echo_ping','allowed_scope':['echo','write:bridge_outbox'],'model_preference':'Gemini Flash','after':'START' if c=='A' else 'A_VERIFIED_AND_RELEASED'} for c in 'AB']}
class ProposalTests(unittest.TestCase):
    def check(self,p,history=None,hash=HASH): return validate_proposal(p,NOW,reviewed_candidate_hash=hash,historical_identities=history if history is not None else [])
    def test_proposal_only(self):
        r=self.check(plan());self.assertFalse(r['live_authorized']);self.assertFalse(r['owner_verified']);self.assertEqual(r['plan_sha256'],digest(plan()))
    def test_permit_injection(self):
        p=plan();p['owner_approved']=True
        with self.assertRaises(Invalid): self.check(p)
    def test_fixture(self):
        p=plan();p['mode']='FIXTURE_ONLY'
        with self.assertRaises(Invalid): self.check(p)
    def test_source_change(self):
        p=plan();p['source_hashes']['AB7_SLOT_WORKER.py']='c'*64
        with self.assertRaises(Invalid): self.check(p)
    def test_candidate_change(self):
        with self.assertRaises(Invalid): self.check(plan(),hash='c'*64)
    def test_wrong_repository(self):
        p=plan();p['repository']='other/repo'
        with self.assertRaises(Invalid): self.check(p)
    def test_repo_id(self):
        p=plan();p['repository_id']=1
        with self.assertRaises(Invalid): self.check(p)
    def test_expiry(self):
        p=plan();p['expires_at']=NOW
        with self.assertRaises(Invalid): self.check(p)
    def test_long_window(self):
        p=plan();p['expires_at']='2026-12-01T08:00:00Z'
        with self.assertRaises(Invalid): self.check(p)
    def test_extra_budget(self):
        p=plan();p['limits']['http_get']=33
        with self.assertRaises(Invalid): self.check(p)
    def test_scope(self):
        p=plan();p['steps'][0]['allowed_scope'].append('shell')
        with self.assertRaises(Invalid): self.check(p)
    def test_order(self):
        p=plan();p['steps'][1]['after']='START'
        with self.assertRaises(Invalid): self.check(p)
    def test_duplicate_nonce(self):
        p=plan();p['steps'][1]['nonce']=p['steps'][0]['nonce']
        with self.assertRaises(Invalid): self.check(p)
    def test_old_nonce(self):
        p=plan();p['steps'][0]['nonce']=next(iter(OLD_NONCES))
        with self.assertRaises(Invalid): self.check(p)
    def test_archived_identity(self):
        p=plan();s=p['steps'][0]
        with self.assertRaises(Invalid): self.check(p,[{'task_id':s['task_id'],'nonce':'c'*32}])
if __name__=='__main__': unittest.main()
