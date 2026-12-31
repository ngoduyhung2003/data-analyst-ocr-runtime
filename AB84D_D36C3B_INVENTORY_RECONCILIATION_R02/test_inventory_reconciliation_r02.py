import copy,json,tempfile,unittest
from unittest import mock
import operational_inventory_baseline as o
import test_http_ack_recovery_r02 as harness
from owner_review import make_plan
from test_ready_lifecycle_hardening_r01 import T0
from plan_protocol import Invalid
class TestInventoryR02(unittest.TestCase):
 def test_pins(self):
  self.assertEqual(o.load_operational_inventory_baseline()['expected_issue_count'],18)
  self.assertEqual(o.ISSUE_18_PIN['canonical_title_body_digest'],'839c926cee9e3f416f818f2b64b9064247838ab44cd0232bf5784d26c06409b3')
 def test_inventory(self):
  with tempfile.TemporaryDirectory() as tmp:
   rows,path,pins,_=harness.TestHttpAckRecoveryR02()._make_prior_18_patch(tmp)
   plan=make_plan(T0,'1'*64)
   with mock.patch.object(o,'OPERATIONAL_BASELINE_PATH',path),mock.patch.dict(o.ISSUE_17_PIN,pins[0]),mock.patch.dict(o.ISSUE_18_PIN,pins[1]):
    self.assertEqual(o.check_operational_inventory(rows,plan)['issue_count'],18)
    for bad in (rows[:-1],rows+[rows[-1]]):
     with self.assertRaisesRegex(Invalid,'OPERATIONAL_CHECKPOINT_COUNT_CHANGED'): o.check_operational_inventory(bad,plan)
    for n in (17,18):
     for key,val,err in [('id',1,'IDENTITY'),('comments',1,'STATE'),('body','tampered','CONTENT')]:
      bad=copy.deepcopy(rows); bad[n-1][key]=val
      with self.assertRaisesRegex(Invalid,f'OPERATIONAL_CHECKPOINT_{n}_{err}'): o.check_operational_inventory(bad,plan)
     p=copy.deepcopy(plan);p['steps'][0]['task_id']=rows[n-1]['title'][7:]
     with self.assertRaisesRegex(Invalid,'PROPOSAL_COLLISION'): o.check_operational_inventory(rows,p)
