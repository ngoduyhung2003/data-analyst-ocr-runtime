import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from plan_protocol import Invalid, digest, canonical
from owner_review import (make_plan, review, check_context, check_inventory, run_reads,
                          package_hash, local_slot, ACTIVE)
from live_boundary_contract import AttemptJournal
from test_https_rehearsal import FakeConnection, Response, TOKEN, REPO as REPO_DATA
from https_rehearsal import MeteredHTTPSRead
from live_read_preflight import BASE

NOW='2026-12-01T06:00:00Z'; HASH='a'*64

def rows():
    return [{'number':n,'id':6693800912 if n==16 else n,'state':'open','comments':1 if n==16 else 0,
             'user':{'login':'ngoduyhung2003'},'title':'task','body':'','repository_url':BASE,'url':BASE+'/issues/'+str(n)} for n in range(1,17)]

class OwnerReviewTests(unittest.TestCase):
    def setUp(self):
        self.p=make_plan(NOW,HASH);self.out=[]
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);self.root=Path(d.name)
        self.no_network=patch('http.client.HTTPSConnection',side_effect=AssertionError('network forbidden'));self.no_network.start();self.addCleanup(self.no_network.stop)
    def reply(self,_):return self.out[-1].split('TYPE EXACTLY: ')[-1]
    def approved(self,**kw):return review(self.p,HASH,clock=kw.pop('clock',lambda:NOW),ask=kw.pop('ask',self.reply),show=self.out.append,**kw)
    def test_review_exact(self):
        r=self.approved();self.assertEqual(r['plan_sha256'],digest(self.p));self.assertFalse(r['live_authorized']);self.assertEqual(r['mode'],'READ_REVIEW_ONLY');self.assertIn('0 POST',self.out[-1])
    def test_decline(self):
        with self.assertRaisesRegex(Invalid,'OWNER_DECLINED'):self.approved(ask=lambda _:'yes')
    def test_expired_while_reading(self):
        ts=iter([NOW,self.p['expires_at']]);
        with self.assertRaises(Invalid):self.approved(clock=lambda:next(ts))
    def test_clock_rollback(self):
        ts=iter([NOW,'2026-12-01T05:59:59Z']);
        with self.assertRaisesRegex(Invalid,'CLOCK_ROLLBACK'):self.approved(clock=lambda:next(ts))
    def test_mutation_after_prompt(self):
        def ask(s):self.p['steps'][0]['nonce']='f'*32;return self.reply(s)
        with self.assertRaisesRegex(Invalid,'PLAN_CHANGED'):self.approved(ask=ask)
    def test_wrong_context(self):
        for d in ({'same_account':False,'state':'Running','level':'Limited'},{'same_account':True,'state':'Ready','level':'Limited'},{'same_account':True,'state':'Running','level':'Highest'},{'same_account':1,'state':'Running','level':'Limited'}):
            with self.assertRaises(Invalid):check_context(d)
    def test_right_context(self):check_context({'same_account':True,'state':'Running','level':'Limited'})
    def test_inventory_ok(self):check_inventory(rows(),self.p)
    def test_inventory_changed(self):
        with self.assertRaises(Invalid):check_inventory(rows()[:-1],self.p)
    def test_old_probe(self):
        r=rows();r[0]['body']='AB84C-WRITE-PROBE-001'
        with self.assertRaises(Invalid):check_inventory(r,self.p)
    def test_new_identity_collision(self):
        r=rows();r[0]['body']=self.p['steps'][1]['nonce']
        with self.assertRaises(Invalid):check_inventory(r,self.p)
    def test_a_comment_changed(self):
        r=rows();r[-1]['comments']=2
        with self.assertRaises(Invalid):check_inventory(r,self.p)
    def wire(self):
        j=AttemptJournal(self.root/'http.db',digest(self.p),self.p['expires_at'],create=True)
        cons=[FakeConnection(Response(REPO_DATA)),FakeConnection(Response(rows()))]
        wire=MeteredHTTPSRead(j,TOKEN,connection_factory=lambda *a,**k:cons.pop(0),clock=lambda:NOW)
        return j,wire,cons
    def test_two_reads(self):
        j,w,c=self.wire();r=run_reads(self.p,self.approved(),j,w,clock=lambda:NOW)
        self.assertEqual(r['http_get'],2);self.assertEqual(c,[]);self.assertFalse(r['live_authorized'])
        with self.assertRaisesRegex(Invalid,'REVIEW_ALREADY_USED'):run_reads(self.p,self.approved(),j,w,clock=lambda:NOW)
    def test_invalid_receipt(self):
        j,w,c=self.wire();r=self.approved();r['live_authorized']=True
        with self.assertRaises(Invalid):run_reads(self.p,r,j,w,clock=lambda:NOW)
        self.assertEqual(len(c),2)
    def test_wrong_plan_binding(self):
        j,w,c=self.wire();r=self.approved();r['plan_sha256']='b'*64
        with self.assertRaises(Invalid):run_reads(self.p,r,j,w,clock=lambda:NOW)
        self.assertEqual(len(c),2)
    def fixture_manifest(self):
        names=['owner_review.py','test_owner_review.py','https_rehearsal.py','live_plan_proposal.py']
        for n in names:(self.root/n).write_bytes(b'fixture')
        (self.root/'SHA256SUMS.txt').write_text(''.join(hashlib.sha256(b'fixture').hexdigest()+'  '+n+'\n' for n in names),encoding='ascii')
    def test_manifest_valid(self):
        self.fixture_manifest();self.assertEqual(package_hash(self.root),hashlib.sha256((self.root/'SHA256SUMS.txt').read_bytes()).hexdigest())
    def test_manifest_changed(self):
        self.fixture_manifest();(self.root/'owner_review.py').write_bytes(b'changed')
        with self.assertRaises(Invalid):package_hash(self.root)
    def test_manifest_extra(self):
        self.fixture_manifest();(self.root/'other.py').write_bytes(b'changed')
        with self.assertRaises(Invalid):package_hash(self.root)
    def test_manifest_traversal(self):
        self.fixture_manifest();(self.root/'SHA256SUMS.txt').write_text('a'*64+'  ../outside\n')
        with self.assertRaises(Invalid):package_hash(self.root)
    def slot_fixture(self):
        ws=self.root/'AI_AGENT_BRIDGE_AB1_1A';s=ws/'state/AB84_loop_service';(s/'jobs/1').mkdir(parents=True);(ws/'inbox').mkdir();(ws/'outbox').mkdir()
        a={'issue':16,'task_id':'AB7-AB84-A','nonce':'538bba641670d2c3becfbcabf22d0e78'}
        for n in ('arm','released'):(s/f'jobs/1/{n}.json').write_bytes(canonical(a))
        (s/'permit.json').write_bytes(canonical({'version':1,'expires_at':'2026-11-30T10:00:00Z','max_jobs':2}));return ws,s
    def test_slot_safe(self):self.slot_fixture();local_slot(self.root,NOW)
    def test_slot_busy(self):
        ws,s=self.slot_fixture();(ws/ACTIVE[0]).touch()
        with self.assertRaisesRegex(Invalid,'SLOT_NOT_EMPTY'):local_slot(self.root,NOW)
    def test_slot_old_permit_active(self):
        ws,s=self.slot_fixture();(s/'permit.json').write_bytes(canonical({'version':1,'expires_at':'2026-12-01T06:30:00Z','max_jobs':2}))
        with self.assertRaisesRegex(Invalid,'OLD_PERMIT_ACTIVE'):local_slot(self.root,NOW)
    def test_slot_not_released(self):
        ws,s=self.slot_fixture();(s/'jobs/1/released.json').write_bytes(b'{}')
        with self.assertRaises(Invalid):local_slot(self.root,NOW)
if __name__=='__main__':unittest.main()
