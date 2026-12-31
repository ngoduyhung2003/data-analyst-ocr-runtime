import unittest, tempfile, pathlib, sqlite3, subprocess, sys, os
from concurrent.futures import ThreadPoolExecutor
class ProcessGate(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup); self.db=pathlib.Path(self.tmp.name)/'permit.db'
  with sqlite3.connect(self.db) as c:
   c.execute('CREATE TABLE permit(id INTEGER PRIMARY KEY CHECK(id=1), consumed INTEGER NOT NULL CHECK(consumed IN (0,1)))'); c.execute('INSERT INTO permit VALUES(1,0)')
 def run_worker(self,mode='success',credential='MOCK_REGISTRY_ONLY'):
  return subprocess.run([sys.executable,'-B',str(pathlib.Path(__file__).with_name('process_gate.py')),str(self.db),mode],input=credential,text=True,capture_output=True,env={'PATH':os.defpath},timeout=15)
 def test_success_restart(self):
  self.assertEqual(self.run_worker().returncode,0); self.assertEqual(self.run_worker().returncode,2)
 def test_crash_restart(self):
  self.assertEqual(self.run_worker('crash').returncode,77); self.assertEqual(self.run_worker().returncode,2)
 def test_lost_ack_restart(self):
  self.assertEqual(self.run_worker('lost_ack').returncode,3); self.assertEqual(self.run_worker().returncode,2)
 def test_concurrent(self):
  with ThreadPoolExecutor(2) as e: results=list(e.map(lambda _:self.run_worker().returncode,range(2)))
  self.assertEqual(sorted(results),[0,2])
 def test_wrong_credential(self):
  self.assertEqual(self.run_worker(credential='QUEUE_FIXTURE').returncode,2); self.assertEqual(self.run_worker().returncode,0)
 def test_missing_db(self):
  self.db.unlink(); self.assertEqual(self.run_worker().returncode,2); self.assertFalse(self.db.exists())
 def test_invalid_mode(self):
  self.assertEqual(self.run_worker('live').returncode,2); self.assertEqual(self.run_worker().returncode,0)
