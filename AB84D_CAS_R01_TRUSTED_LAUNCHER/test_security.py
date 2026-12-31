import unittest, json
from unittest.mock import patch
import registry_schema_v2 as r
from cas_binding import SyntheticWire, MockAdmission, admitted_mock_binding
class Security(unittest.TestCase):
 def setUp(self):
  self.w=SyntheticWire(r.canonical_json(r.empty_registry_v2())+'\n'); self.a=MockAdmission(authorized=True,credential='MOCK_REGISTRY_ONLY'); self.b=admitted_mock_binding(self.w,self.a); self.c=r.PersistentRegistryV2(self.b,r.RegistryLocation('fixture/registry','sandbox','recovery/registry.json')); self.rec=r.make_v2_synthetic_record(synthetic_test_id='security',observed_at='2026-12-30T00:00:00Z')
 def test_denied_authority(self):
  with self.assertRaises(r.RegistryError): MockAdmission(authorized=False,credential='MOCK_REGISTRY_ONLY')
 def test_wrong_credential(self):
  with self.assertRaises(r.RegistryError): MockAdmission(authorized=True,credential='QUEUE_FIXTURE')
 def test_wrong_wire(self):
  with self.assertRaises(r.RegistryError): admitted_mock_binding(object(),self.a)
 def test_closed(self):
  self.a.close()
  with self.assertRaises(r.RegistryError): self.c.read()
  self.assertEqual(self.w.calls,[])
 def test_success(self): self.b.verify_readback(self.c.append_once(self.rec)); self.assertTrue(self.a.put_consumed)
 def test_budget(self):
  self.c.append_once(self.rec)
  with self.assertRaises(r.RegistryUncertain): self.c.append_once(r.make_v2_synthetic_record(synthetic_test_id='other',observed_at='2026-12-30T00:00:00Z'))
  self.assertEqual(sum(x[0]=='PUT' for x in self.w.calls),1)
 def test_lost_ack(self):
  self.w.mode='lost_ack'
  with self.assertRaises(r.RegistryUncertain): self.c.append_once(self.rec)
  self.assertTrue(self.a.put_consumed)
 def test_endpoint(self):
  with self.assertRaises(r.RegistryError): self.b._client.transport.request('POST','https://api.github.com/repos/fixture/registry/issues',{'Authorization':'Bearer MOCK_REGISTRY_ONLY'},b'{}')
  self.assertEqual(self.w.calls,[])
 def test_header(self):
  with self.assertRaises(r.RegistryError): self.b._client.transport.request('GET','https://api.github.com/repos/fixture/registry/contents/recovery/registry.json?ref=sandbox',{},None)
 def test_no_env(self):
  with patch.dict('os.environ',{'GITHUB_TOKEN':'QUEUE_FIXTURE'}): self.b.verify_readback(self.c.append_once(self.rec))
