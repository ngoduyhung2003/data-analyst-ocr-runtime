import copy, json, unittest
from datetime import datetime, timezone
from pathlib import Path
from plan_protocol import *
NOW=datetime(2020,1,1,0,10,tzinfo=timezone.utc)
P=Path(__file__).with_name('plan.fixture.json')
class Tests(unittest.TestCase):
    def setUp(self): self.p=load(P.read_bytes())
    def reject(self,change):
        change(self.p)
        with self.assertRaises(Invalid): validate_plan(self.p,NOW)
    def test_valid(self): self.assertEqual(len(validate_plan(self.p,NOW)),64)
    def test_canonical(self): self.assertEqual(digest(self.p),digest(dict(reversed(list(self.p.items())))))
    def test_duplicate_key(self):
        with self.assertRaises(Invalid): load(b'{"x":1,"x":2}')
    def test_nonfinite(self):
        with self.assertRaises(Invalid): load(b'{"x":NaN}')
    def test_oversize(self):
        with self.assertRaises(Invalid): load(b' '*16385)
    def test_repo(self): self.reject(lambda p:p.update(repository='other/repo'))
    def test_live_mode(self): self.reject(lambda p:p.update(mode='LIVE'))
    def test_baseline(self): self.reject(lambda p:p.update(runtime_sha256='0'*64))
    def test_unknown_field(self): self.reject(lambda p:p.update(owner_approved=True))
    def test_bool_version(self): self.reject(lambda p:p.update(version=True))
    def test_expired(self): self.reject(lambda p:p.update(expires_at='2020-01-01T00:10:00Z'))
    def test_future(self): self.reject(lambda p:p.update(created_at='2020-01-01T00:11:00Z'))
    def test_long_permit(self): self.reject(lambda p:p.update(expires_at='2020-01-01T02:00:01Z'))
    def test_bad_date(self): self.reject(lambda p:p.update(expires_at='2020-02-31T00:00:00Z'))
    def test_budget(self): self.reject(lambda p:p['limits'].update(max_tasks=3))
    def test_bool_attempts(self): self.reject(lambda p:p['limits'].update(max_attempts_per_action=True))
    def test_scope(self): self.reject(lambda p:p['steps'][0]['allowed_scope'].append('shell'))
    def test_model(self): self.reject(lambda p:p['steps'][0].update(model_preference='Other'))
    def test_type(self): self.reject(lambda p:p['steps'][0].update(task_type='execute'))
    def test_old_task(self): self.reject(lambda p:p['steps'][0].update(task_id='AB7-AB84-A'))
    def test_old_nonce(self): self.reject(lambda p:p['steps'][0].update(nonce='538bba641670d2c3becfbcabf22d0e78'))
    def test_dup_nonce(self): self.reject(lambda p:p['steps'][1].update(nonce=p['steps'][0]['nonce']))
    def test_order(self): self.reject(lambda p:p['steps'].reverse())
    def test_dependency(self): self.reject(lambda p:p['steps'][1].update(after='START'))
    def test_extra_step(self): self.reject(lambda p:p['steps'].append(copy.deepcopy(p['steps'][1])))
    def test_receipt_binding(self):
        r={'mode':'SIMULATED_NOT_AUTHORIZATION','plan_id':self.p['plan_id'],'plan_sha256':digest(self.p),'expires_at':self.p['expires_at']}
        self.assertEqual(check_fixture_receipt(self.p,r,NOW),digest(self.p))
        self.p['steps'][0]['nonce']='a'*32
        with self.assertRaises(Invalid): check_fixture_receipt(self.p,r,NOW)
    def test_receipt_expired(self):
        r={'mode':'SIMULATED_NOT_AUTHORIZATION','plan_id':self.p['plan_id'],'plan_sha256':digest(self.p),'expires_at':'2020-01-01T00:10:00Z'}
        with self.assertRaises(Invalid): check_fixture_receipt(self.p,r,NOW)
    def test_fake_live_approval(self):
        r={'mode':'LIVE','plan_id':self.p['plan_id'],'plan_sha256':digest(self.p),'expires_at':self.p['expires_at']}
        with self.assertRaises(Invalid): check_fixture_receipt(self.p,r,NOW)
if __name__=='__main__': unittest.main(verbosity=2)
