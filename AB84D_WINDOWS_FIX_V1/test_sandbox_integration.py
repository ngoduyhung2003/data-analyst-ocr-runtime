import copy, shutil, tempfile, unittest, subprocess, sys
from pathlib import Path
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from plan_protocol import digest, Invalid
from safety_guard import Guard
from local_authorization import Authority,challenge
from sandbox_integration import UnifiedSandbox,FixtureWorld,fresh_fixture
from test_decision import inputs,NOW

class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.p,self.r=fresh_fixture(inputs()[0],NOW)
        self.g=Guard.initialize(self.root/'guard.db',self.p,self.r,NOW);self.a=Authority.approve_fixture(self.root/'authority.db',self.g,challenge(self.g,NOW),NOW)
        self.w=FixtureWorld(self.p);self.u=UnifiedSandbox(self.g,self.a,self.w)
    def tick(self,action,now=NOW):
        out=self.u.tick(now);self.assertEqual(out['action'],action,out);self.assertIs(out['live_authorized'],False);return out
    def prefix(self,n):
        for act in (['ISSUE','DISPATCH','RESULT','RELEASED']*2)[:n]:self.tick(act)
    def posts(self):return sum(c[1]=='POST' for c in self.w.calls)
    def stop(self):
        self.tick('HALT');n=len(self.w.calls);self.tick('HALT');self.assertEqual(len(self.w.calls),n)
    def test_full(self):
        self.prefix(8);self.tick('COMPLETE');self.assertEqual(self.a.inspect()['status'],'CONSUMED');self.assertEqual(self.g.budget(),{'issue':2,'dispatch':2,'result':2,'tasks':2,'reads':10,'live_authorized':False});self.assertEqual(self.posts(),2);self.stop()
    def test_new_id(self):
        p,r=fresh_fixture(self.p,NOW);self.assertNotEqual(p['plan_id'],self.p['plan_id']);self.assertTrue(set(s['nonce'] for s in p['steps']).isdisjoint(s['nonce'] for s in self.p['steps']));self.assertEqual(r['plan_sha256'],digest(p))
    def test_wait_slot(self):self.w.busy=True;self.tick('WAIT');self.assertEqual(self.posts(),0);self.w.busy=False;self.tick('ISSUE')
    def test_wait_result(self):self.prefix(2);self.w.ready=False;self.tick('WAIT');self.w.ready=True;self.tick('RESULT')
    def test_wait_stop(self):self.prefix(3);self.w.stop_ready=False;self.tick('WAIT');self.assertEqual(self.posts(),1);self.w.stop_ready=True;self.tick('RELEASED');self.tick('ISSUE')
    def test_bad_stop(self):self.prefix(3);self.w.fault='stop_bad';self.stop();self.assertEqual(self.posts(),1)
    def test_incomplete_inventory(self):self.w.complete_inventory=False;self.stop();self.assertEqual(self.posts(),0)
    def test_get_failure(self):self.w.fault='inventory';self.stop();self.assertEqual(self.posts(),0)
    def test_post_uncertain(self):self.w.fault='post_unknown';self.stop();self.assertEqual(self.posts(),1);self.assertEqual(self.g.budget()['issue'],1);self.assertIsNotNone(self.g.inspect()['pending'])
    def test_readback_mismatch(self):self.w.fault='readback';self.stop();self.assertEqual(self.posts(),1)
    def test_dispatch_uncertain(self):self.prefix(1);self.w.fault='dispatch_unknown';self.stop();self.assertEqual(self.g.budget()['dispatch'],1)
    def test_result_bad(self):self.prefix(2);self.w.fault='result_bad';self.stop();self.assertEqual(self.g.budget()['result'],1);self.assertEqual(self.posts(),1)
    def test_revoke(self):self.prefix(1);self.a.revoke(NOW);self.stop();self.assertEqual(self.posts(),1)
    def test_time_margin(self):self.tick('HALT',NOW+timedelta(hours=2));self.assertEqual(self.posts(),0)
    def test_clock_rollback(self):self.tick('HALT',NOW-timedelta(seconds=1));self.assertEqual(self.posts(),0)
    def test_missing_world(self):self.prefix(1);self.u=UnifiedSandbox(self.g,self.a,FixtureWorld(self.p));self.stop();self.assertEqual(self.u.w.calls,[])
    def test_remote_mutation(self):self.prefix(1);self.w.remote[101]['body']='corrupt';self.stop();self.assertEqual(self.posts(),1)
    def test_guard_rollback(self):
        backup=self.root/'backup.db';shutil.copyfile(self.g.path,backup);self.prefix(1);shutil.copyfile(backup,self.g.path);self.stop();self.assertEqual(self.posts(),1)
    def test_unsettled_tick(self):self.a.begin(self.g,NOW);self.stop();self.assertEqual(self.posts(),0);self.assertEqual(self.a.recover(self.g,NOW),'HALTED')
    def test_process_crash(self):
        code='from local_authorization import Authority;from safety_guard import Guard;from plan_protocol import timestamp;import os,sys;Authority(sys.argv[1]).begin(Guard(sys.argv[2]),timestamp(sys.argv[3]));os._exit(37)'
        x=subprocess.run([sys.executable,'-B','-c',code,str(self.a.path),str(self.g.path),'2020-01-01T01:00:00Z']);self.assertEqual(x.returncode,37);self.stop();self.assertEqual(self.posts(),0)
    def test_concurrent_begin(self):
        def begin(_):
            try:self.a.begin(self.g,NOW);return True
            except Exception:return False
        with ThreadPoolExecutor(2) as ex:self.assertEqual(sorted(ex.map(begin,range(2))),[False,True])
        self.stop();self.assertEqual(self.posts(),0)
    def test_reads_exhausted(self):
        self.w.busy=True
        for _ in range(12):self.tick('WAIT')
        self.stop();self.assertEqual(self.posts(),0)
    def test_final_not_empty(self):self.prefix(8);self.w.busy=True;self.stop();self.assertEqual(self.posts(),2)
    def test_missing_authority(self):self.a.path.unlink();self.stop();self.assertEqual(self.posts(),0);self.assertFalse(self.a.path.exists())
    def test_reopen_clean_same_world(self):self.prefix(4);self.u=UnifiedSandbox(Guard(self.g.path),Authority(self.a.path),self.w);self.tick('ISSUE');self.assertEqual(self.posts(),2)
    def test_crash_after_effect_before_finish(self):
        code = ("from local_authorization import Authority;from safety_guard import Guard;"
                "from sandbox_integration import FixtureWorld,UnifiedSandbox;from plan_protocol import timestamp;import os,sys;"
                "g=Guard(sys.argv[2]);a=Authority(sys.argv[1]);w=FixtureWorld(g.inspect()['plan']);"
                "a.finish=lambda *args:os._exit(38);UnifiedSandbox(g,a,w).tick(timestamp(sys.argv[3]))")
        x=subprocess.run([sys.executable,'-B','-c',code,str(self.a.path),str(self.g.path),'2020-01-01T01:00:00Z'])
        self.assertEqual(x.returncode,38);self.assertEqual(self.g.budget()['issue'],1);self.assertIsNotNone(self.a.inspect()['pending']);self.stop();self.assertEqual(self.posts(),0)
    def test_two_ticks_no_duplicate_post(self):
        with ThreadPoolExecutor(2) as ex: out=list(ex.map(lambda _:self.u.tick(NOW),range(2)))
        self.assertEqual(self.posts(),1);self.assertEqual(sum(o['action']=='ISSUE' for o in out),1)
        self.assertLessEqual(self.g.budget()['dispatch'],1)
    def test_distinct_step_timestamps(self):
        self.prefix(4);self.tick('ISSUE',NOW+timedelta(seconds=1));self.tick('DISPATCH',NOW+timedelta(seconds=2));self.tick('RESULT',NOW+timedelta(seconds=3));self.tick('RELEASED',NOW+timedelta(seconds=4));self.tick('COMPLETE',NOW+timedelta(seconds=5))
    def test_authority_missing_after_first(self):
        self.prefix(1);self.a.path.unlink();self.stop();self.assertEqual(self.posts(),1)
    def test_revoked_guard(self):self.g.stop(NOW);self.stop();self.assertEqual(self.posts(),0)
    def test_duplicate_inventory(self):
        from github_publisher import payload,BASE,REPO_URL
        self.w.remote[88]={'number':88,'id':88,'repository_url':REPO_URL,'url':BASE+'/88','state':'closed',**payload(self.p,'A')}
        self.stop();self.assertEqual(self.posts(),0)
    def test_fixture_type_boundary(self):self.assertRaises(Invalid,UnifiedSandbox,self.g,self.a,object())

if __name__=='__main__':unittest.main()
