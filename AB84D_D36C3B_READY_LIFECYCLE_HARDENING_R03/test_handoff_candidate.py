import tempfile, unittest, shutil, sys, subprocess
from pathlib import Path
from datetime import timedelta
from plan_protocol import canonical, timestamp, Invalid
from safety_guard import Guard
from local_authorization import Authority,challenge
from sandbox_integration import FixtureWorld,fresh_fixture
from handoff_candidate import Files,HandoffCandidate,envelope,watcher_once
from test_decision import inputs,NOW

class HandoffTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name).resolve()
        p,r=fresh_fixture(inputs()[0],NOW);self.g=Guard.initialize(self.root/'guard.db',p,r,NOW);self.a=Authority.approve_fixture(self.root/'authority.db',self.g,challenge(self.g,NOW),NOW)
        self.w=FixtureWorld(p);d=self.root/'handoff';d.mkdir();self.f=Files(d);self.u=HandoffCandidate(self.g,self.a,self.w,self.f)
    def tick(self,act,now=NOW):
        q=self.u.tick(now);self.assertEqual(q['action'],act,q);self.assertIs(q['live_authorized'],False);return q
    def prefix(self,n):
        for act in (['ISSUE','DISPATCH','RESULT','RELEASED']*2)[:n]:self.tick(act)
    def stop(self):
        self.tick('HALT');calls=len(self.w.calls);self.tick('HALT');self.assertEqual(len(self.w.calls),calls)
    def test_full(self):
        self.prefix(8);self.tick('COMPLETE');self.assertEqual(self.a.inspect()['status'],'CONSUMED');self.assertEqual(len(self.f.names()),12);self.assertEqual(self.g.budget(),{'issue':2,'dispatch':2,'result':2,'tasks':2,'reads':10,'live_authorized':False});self.stop()
    def test_issue_tamper(self):
        self.prefix(1);self.f.path('A','issue').write_bytes(b'{}');self.stop();self.assertEqual(self.g.budget()['dispatch'],0)
    def test_extra_arm(self):
        self.prefix(1);self.f.path('A','arm').write_bytes(b'{}');self.stop();self.assertEqual(self.g.budget()['dispatch'],0)
    def test_missing_ready(self):
        self.prefix(2);self.f.path('A','ready').unlink();self.stop();self.assertEqual(self.g.budget()['result'],0)
    def test_release_tamper(self):
        self.prefix(4);self.f.path('A','release').write_bytes(b'{}');self.stop();self.assertEqual(self.g.budget()['issue'],1)
    def test_busy(self):
        self.prefix(1);self.w.busy=True;self.tick('WAIT');self.assertEqual(self.f.names(),{'A-issue.json'});self.w.busy=False;self.tick('DISPATCH')
    def test_revoked(self):
        self.prefix(1);self.a.revoke(NOW);self.stop();self.assertEqual(self.f.names(),{'A-issue.json'})
    def test_expiry(self):
        self.prefix(1);self.tick('HALT',NOW+timedelta(hours=2));self.assertEqual(self.g.budget()['dispatch'],0)
    def test_post_unknown(self):
        self.w.fault='post_unknown';self.stop();self.assertEqual(self.f.names(),set());self.assertEqual(self.g.budget()['issue'],1)
    def test_dispatch_unknown(self):
        self.prefix(1);self.w.fault='dispatch_unknown';self.stop();self.assertEqual(self.f.names(),{'A-issue.json','A-arm.json','A-ready.json'});self.assertEqual(self.g.budget()['dispatch'],1)
    def test_result_bad(self):
        self.prefix(2);self.w.fault='result_bad';self.stop();self.assertNotIn('A-result.json',self.f.names())
    def test_stop_bad(self):
        self.prefix(3);self.w.fault='stop_bad';self.stop();self.assertNotIn('A-release.json',self.f.names());self.assertEqual(self.g.budget()['issue'],1)
    def test_reopen(self):
        self.prefix(4);self.u=HandoffCandidate(Guard(self.g.path),Authority(self.a.path),self.w,Files(self.f.root));self.tick('ISSUE')
    def test_lost_world(self):
        self.prefix(1);self.u=HandoffCandidate(self.g,self.a,FixtureWorld(self.w.plan),self.f);self.stop();self.assertEqual(self.u.w.calls,[])
    def test_watcher_no_overwrite(self):
        self.prefix(2);env=envelope(self.g.inspect(),'A',NOW);before=self.f.path('A','ready').read_bytes();self.assertRaises(FileExistsError,watcher_once,self.f,env);self.assertEqual(self.f.path('A','ready').read_bytes(),before)
    def test_historical_only(self):
        p,r=fresh_fixture(inputs()[0],timestamp('2026-12-01T01:00:00Z'));g=Guard.initialize(self.root/'new.db',p,r,timestamp('2026-12-01T01:00:00Z'));a=Authority.approve_fixture(self.root/'new-authority.db',g,challenge(g,timestamp('2026-12-01T01:00:00Z')),timestamp('2026-12-01T01:00:00Z'));w=FixtureWorld(p);u=HandoffCandidate(g,a,w,self.f);self.assertEqual(u.tick(timestamp('2026-12-01T01:00:00Z'))['action'],'HALT');self.assertEqual(w.calls,[])
    def test_inventory_bad(self):
        self.prefix(1);self.w.remote[101]['body']='bad';self.stop();self.assertEqual(self.g.budget()['dispatch'],0)
    def test_child_cli_no_live(self):
        x=subprocess.run([sys.executable,'-B','handoff_candidate.py','live'],capture_output=True);self.assertEqual(x.returncode,3)
    def test_wait_stop(self):
        self.prefix(3);self.w.stop_ready=False;self.tick('WAIT');self.assertNotIn('A-release.json',self.f.names());self.w.stop_ready=True;self.tick('RELEASED')
    def test_stale_partial(self):
        self.prefix(1);self.f.path('A','arm').write_bytes(b'{');self.stop();self.assertEqual(self.g.budget()['dispatch'],0)
    def test_child_ack_missing(self):
        from unittest.mock import patch
        self.prefix(1)
        with patch('handoff_candidate.child_watcher',return_value=None):self.tick('HALT')
        self.assertEqual(self.g.budget()['dispatch'],1)
        self.assertNotIn('A-dispatch.json',self.f.names());self.stop()
    def test_process_crash_after_ready(self):
        code=('import os,sys;import handoff_candidate as h;from safety_guard import Guard;'
              'from local_authorization import Authority;from sandbox_integration import FixtureWorld;'
              'from plan_protocol import timestamp;g=Guard(sys.argv[1]);a=Authority(sys.argv[2]);'
              'w=FixtureWorld(g.inspect()["plan"]);u=h.HandoffCandidate(g,a,w,h.Files(sys.argv[3]));'
              'now=timestamp("2020-01-01T01:00:00Z");assert u.tick(now)["action"]=="ISSUE";'
              'real=h.child_watcher;h.child_watcher=lambda *x:(real(*x),os._exit(39));u.tick(now)')
        x=subprocess.run([sys.executable,'-B','-c',code,str(self.g.path),str(self.a.path),str(self.f.root)],capture_output=True,timeout=20)
        self.assertEqual(x.returncode,39,x.stderr);self.assertEqual(self.g.budget()['dispatch'],1)
        self.assertIsNotNone(self.a.inspect()['pending']);self.assertIn('A-ready.json',self.f.names())
        self.assertNotIn('A-dispatch.json',self.f.names());self.stop();self.assertEqual(self.w.calls,[])
