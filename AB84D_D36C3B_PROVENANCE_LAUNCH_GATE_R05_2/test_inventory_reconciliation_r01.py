"""Migrated R01 regression: preserve prior 17 pins and full historical checks,
but exercise current exact 18-issue operational baseline. Original suite
remains byte-identical inside pinned R01 archive. No external effects.
"""
import copy
import json
import tempfile
import unittest
from unittest import mock
from contextlib import contextmanager
import operational_inventory_baseline as oib
from operational_https_transport import BASE
from owner_review import make_plan
from plan_protocol import Invalid
import test_http_ack_recovery_r02 as harness
from test_ready_lifecycle_hardening_r01 import T0,T1
from test_unified_live_candidate import _issue_obj
import unified_live_candidate as ulc

@contextmanager
def synthetic_inventory(tmp):
    rows, path, pins, _ = harness.TestHttpAckRecoveryR02()._make_prior_18_patch(tmp)
    with mock.patch.object(oib,'OPERATIONAL_BASELINE_PATH',path), \
         mock.patch.dict(oib.ISSUE_17_PIN,pins[0]), mock.patch.dict(oib.ISSUE_18_PIN,pins[1]), mock.patch.dict(oib.ISSUE_19_PIN,pins[2]):
        yield rows

class TestInventoryReconciliationR01(unittest.TestCase):
    def test_1_production_baseline_preserves_17_and_binds_18(self):
        data=oib.load_operational_inventory_baseline()
        self.assertEqual(data['expected_issue_count'],19)
        self.assertEqual(data['min_new_issue_exclusive'],19)
        a,b,c=data['reconciled_historical_artifacts']
        self.assertEqual((c['number'],c['id'],c['task_id']), (19,7155373302,'AB7-AB84D-LIVE-D4A8E9F0DDE7C76A-A'))
        self.assertEqual(c['classification'],'HISTORICAL_HALTED_ARTIFACT_LIVE_05_NON_DISPATCHABLE')
        self.assertEqual(c['canonical_title_body_digest'],'7baceae74b0d8c0a7138596e7319d037f9b9077087ea5ee34d07feceacaf3af2')
        self.assertEqual((a['number'],a['id'],a['task_id']), (17,7139564745,'AB7-AB84D-LIVE-658A09B64CE499E9-A'))
        self.assertEqual(a['classification'],'HISTORICAL_HALTED_ARTIFACT_LIVE_03_NON_DISPATCHABLE')
        self.assertEqual(a['canonical_title_body_digest'],'8a009f8b0c94609f201b3dad72b3768d1d3c775b5ab283e315b0ee1953a78ac4')
        self.assertEqual((b['number'],b['id'],b['task_id']), (18,7147732332,'AB7-AB84D-LIVE-7555A2FB91581287-A'))
        self.assertEqual(b['classification'],'HISTORICAL_HALTED_ARTIFACT_LIVE_04C_NON_DISPATCHABLE')
        self.assertEqual(b['canonical_title_body_digest'],'839c926cee9e3f416f818f2b64b9064247838ab44cd0232bf5784d26c06409b3')

    def test_2_valid_18_inventory_creates_19(self):
        helper=harness.TestHttpAckRecoveryR02()
        with tempfile.TemporaryDirectory() as tmp:
            _,_,plan,_,store,journal,_,_,ctrl,cl,wl,*_=helper._make_active_controller_env(tmp)
            try:
                with synthetic_inventory(tmp) as rows:
                    issue=_issue_obj(plan,'A',20,900020,T1,comments=0)
                    factory=harness._ScriptedHTTPSConnectionFactory([
                        helper._repo_resp(plan),
                        harness._FakeHTTPResponse(200,json.dumps(rows).encode(),{}),
                        harness._FakeHTTPResponse(201,json.dumps(issue).encode(),{'Location':f'{BASE}/issues/20'}),
                        harness._FakeHTTPResponse(200,json.dumps(issue).encode(),{}),
                        harness._FakeHTTPResponse(200,b'[]',{}),
                    ])
                    with mock.patch('http.client.HTTPSConnection',side_effect=factory):
                        res=ctrl.begin_step('A')
                    self.assertEqual(res['issue'],20)
                    self.assertEqual(res['issue_id'],900020)
                    self.assertEqual(store.snapshot()['steps'][0]['phase'],'DISPATCH_ARMED')
            finally:
                wl.release();cl.release()

    def test_3_each_historical_artifact_tamper_rejected(self):
        cases=[('id',1,'IDENTITY'),('user',{'login':'other'},'IDENTITY'),
               ('url',BASE+'/issues/99','IDENTITY'),('repository_url','https://example.invalid','IDENTITY'),
               ('pull_request',{},'IDENTITY'),('comments',1,'STATE'),('state','closed','STATE'),
               ('created_at',T1,'STATE'),('body','tampered','CONTENT'),('title','tampered','CONTENT')]
        with tempfile.TemporaryDirectory() as tmp, synthetic_inventory(tmp) as rows:
            plan=make_plan(T0,'1'*64)
            for num in (17,18,19):
                for key,val,code in cases:
                    with self.subTest(issue=num,field=key):
                        tampered=copy.deepcopy(rows)
                        row=next(r for r in tampered if r['number']==num);row[key]=val
                        with self.assertRaisesRegex(Invalid,f'OPERATIONAL_CHECKPOINT_{num}_{code}'):
                            oib.check_operational_inventory(tampered,plan)

    def test_4_missing_extra_duplicate_inventory_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, synthetic_inventory(tmp) as rows:
            plan=make_plan(T0,'1'*64)
            for bad in (rows[:-2],rows[:-1],rows+[dict(rows[-1],number=20,id=900020)]):
                with self.assertRaisesRegex(Invalid,'OPERATIONAL_CHECKPOINT_COUNT_CHANGED'):
                    oib.check_operational_inventory(bad,plan)
            with self.assertRaisesRegex(Invalid,'OPERATIONAL_CHECKPOINT_SEQUENCE_CHANGED'):
                oib.check_operational_inventory(rows[:-1]+[rows[-2]],plan)

    def test_5_each_historical_task_and_nonce_replay_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, synthetic_inventory(tmp) as rows:
            for n,nonce in [(17,'deadbeef'*4),(18,'cafebabe'*4),(19,'feedface'*4)]:
                pin={17:oib.ISSUE_17_PIN,18:oib.ISSUE_18_PIN,19:oib.ISSUE_19_PIN}[n]
                for key,val in [('task_id',pin['task_id']),('nonce',nonce)]:
                    with self.subTest(issue=n,field=key):
                        plan=make_plan(T0,'1'*64);plan['steps'][0][key]=val
                        with self.assertRaisesRegex(Invalid,'PROPOSAL_COLLISION'):
                            oib.check_operational_inventory(rows,plan)

    def test_6_each_historical_issue_reuse_rejected_before_dispatch(self):
        helper=harness.TestHttpAckRecoveryR02()
        for n in (17,18,19):
            with self.subTest(issue=n), tempfile.TemporaryDirectory() as tmp:
                _,_,plan,_,store,journal,_,_,ctrl,cl,wl,*_=helper._make_active_controller_env(tmp)
                try:
                    with synthetic_inventory(tmp) as rows:
                        reused=_issue_obj(plan,'A',n,900000+n,T1,comments=0)
                        factory=harness._ScriptedHTTPSConnectionFactory([
                            helper._repo_resp(plan),
                            harness._FakeHTTPResponse(200,json.dumps(rows).encode(),{}),
                            harness._FakeHTTPResponse(201,json.dumps(reused).encode(),{'Location':f'{BASE}/issues/{n}'}),
                        ])
                        with mock.patch('http.client.HTTPSConnection',side_effect=factory):
                            with self.assertRaisesRegex(Invalid,'HTTP_UNCERTAIN_NO_RETRY:Invalid:ISSUE_IDENTITY:HTTP_201'):
                                ctrl.begin_step('A')
                        self.assertEqual(store.snapshot()['status'],'HALT_RECONCILE_REQUIRED')
                        self.assertEqual(len(factory.calls),3)
                        self.assertTrue(ctrl._slot_empty())
                finally:
                    wl.release();cl.release()
