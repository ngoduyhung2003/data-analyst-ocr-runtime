import os,subprocess,sys,tempfile,unittest
from pathlib import Path
from cutover_lock_gate import dual_lease,existing_lock,LOCKS,windows_cutover_lease
from plan_protocol import Invalid
from metered_legacy_slot import rec
import AB84_LOOP_SERVICE as old

class CutoverTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name).resolve()
        for rel in LOCKS:
            p=self.root/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'0')
    def test_both_original_locks(self):
        with dual_lease(self.root,lambda:None) as check:
            check()
            with self.assertRaises(rec.Blocked):
                with rec.lock(self.root):pass
            with self.assertRaises(rec.Blocked):
                with old.watcher_lock(self.root):pass
        with rec.lock(self.root),old.watcher_lock(self.root):pass
    def test_worker_busy(self):
        with rec.lock(self.root):
            with self.assertRaises(Invalid):
                with dual_lease(self.root,lambda:None):pass
    def test_watcher_busy_releases_worker(self):
        with old.watcher_lock(self.root):
            with self.assertRaises(Invalid):
                with dual_lease(self.root,lambda:None):pass
            with rec.lock(self.root):pass
    def test_missing_lock_not_created(self):
        p=self.root/LOCKS[1];p.unlink()
        with self.assertRaises(Invalid):
            with dual_lease(self.root,lambda:None):pass
        self.assertFalse(p.exists())
        with rec.lock(self.root):pass
    def test_checkpoint_failure_releases_locks(self):
        def bad():raise Invalid('CHANGED')
        with self.assertRaises(Invalid):
            with dual_lease(self.root,bad):pass
        with rec.lock(self.root),old.watcher_lock(self.root):pass
    def test_checkpoint_rechecked(self):
        calls=[]
        with dual_lease(self.root,lambda:calls.append(1)) as check:check();check()
        self.assertEqual(len(calls),3)
        self.assertEqual([(self.root/x).read_bytes() for x in LOCKS],[b'0',b'0'])
    def test_child_process_excluded(self):
        cmd=[sys.executable,'-B','-c',"from cutover_lock_gate import dual_lease; from pathlib import Path; import sys\ntry:\n with dual_lease(Path(sys.argv[1]),lambda:None): pass\nexcept Exception: sys.exit(3)",str(self.root)]
        with dual_lease(self.root,lambda:None):
            r=subprocess.run(cmd,capture_output=True,timeout=10)
            self.assertEqual(r.returncode,3)
        self.assertEqual(subprocess.run(cmd,capture_output=True,timeout=10).returncode,0)
    @unittest.skipIf(os.name=='nt','Linux rejection only')
    def test_non_windows_live_entry_rejected(self):
        with self.assertRaises(Invalid):
            with windows_cutover_lease(self.root,verify_quiescence=lambda:None):pass
