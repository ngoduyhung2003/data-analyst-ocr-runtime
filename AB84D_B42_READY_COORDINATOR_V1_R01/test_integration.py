from contextlib import closing
import copy, tempfile, unittest, sqlite3
from datetime import timedelta
from pathlib import Path
from integration_core import IntegrationCore, MockBackend
from safety_guard import Guard
from plan_protocol import Invalid, timestamp
from test_decision import inputs, NOW

class IntegrationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.path=Path(t.name)/'ledger.db'
        self.p,self.r,_=inputs(); self.g=Guard.initialize(self.path,self.p,self.r,NOW)
        self.b=MockBackend(self.p);self.c=IntegrationCore(self.g,self.b);self.n=0
    def tick(self):
        self.n+=1; out=self.c.tick(NOW+timedelta(seconds=self.n));self.assertIs(out['live_authorized'],False);return out['action']
    def advance(self,n): return [self.tick() for _ in range(n)]
    def test_full_cycle(self):
        self.assertEqual(self.advance(9),['ISSUE','DISPATCH','RESULT','RELEASED']*2+['COMPLETE'])
        self.assertEqual(self.b.calls,[(s,a) for s in 'AB' for a in ('issue','dispatch','result','release')])
        self.assertEqual(self.g.budget(),{'issue':2,'dispatch':2,'result':2,'tasks':2,'reads':8,'live_authorized':False})
    def test_replay_complete(self):
        self.advance(9); before=self.g.budget();self.assertEqual(self.advance(3),['COMPLETE']*3);self.assertEqual(before,self.g.budget())
    def test_B_only_after_release(self):
        self.advance(3); self.b.busy=True;self.assertEqual(self.tick(),'WAIT');self.assertNotIn(('B','issue'),self.b.calls);self.b.busy=False;self.assertEqual(self.advance(2),['RELEASED','ISSUE'])
    def test_busy_start(self):
        self.b.busy=True;self.assertEqual(self.tick(),'WAIT');self.assertEqual(self.b.calls,[]);self.b.busy=False;self.assertEqual(self.tick(),'ISSUE')
    def test_busy_dispatch(self):
        self.tick();self.b.busy=True;self.assertEqual(self.tick(),'WAIT');self.assertEqual(self.b.calls,[('A','issue')])
    def test_wait_result(self):
        self.advance(2);self.b.ready=False;self.assertEqual(self.tick(),'WAIT');self.b.ready=True;self.assertEqual(self.tick(),'RESULT')
    def test_incomplete_inventory(self):
        self.b.complete_inventory=False;self.assertEqual(self.advance(2),['HALT']*2);self.assertEqual(self.b.calls,[])
    def test_owner_stop(self):
        self.g.stop(NOW);self.assertEqual(self.tick(),'HALT');self.assertEqual(self.b.calls,[])
    def test_expiry(self):
        self.assertEqual(self.c.tick(timestamp(self.r['expires_at']))['action'],'HALT');self.assertEqual(self.b.calls,[])
    def test_margin(self):
        self.assertEqual(self.c.tick(timestamp(self.r['expires_at'])-timedelta(seconds=30))['action'],'HALT');self.assertEqual(self.b.calls,[])
    def test_read_budget(self):
        self.b.busy=True;self.assertEqual(self.advance(12),['WAIT']*12);self.assertEqual(self.tick(),'HALT');self.assertEqual(self.g.budget()['reads'],12)
    def fault(self,action,kind,n):
        self.advance(n);self.b.fault=('A',action,kind);self.assertEqual(self.tick(),'HALT');before=list(self.b.calls);self.assertEqual(self.tick(),'HALT');self.assertEqual(before,self.b.calls)
    def test_issue_lost_before(self): self.fault('issue','before',0);self.assertEqual(self.g.budget()['issue'],1)
    def test_issue_lost_after(self): self.fault('issue','after',0);self.assertEqual(self.g.budget()['issue'],1)
    def test_dispatch_lost_after(self): self.fault('dispatch','after',1);self.assertEqual(self.g.budget()['dispatch'],1)
    def test_result_lost_after(self): self.fault('result','after',2);self.assertEqual(self.g.budget()['result'],1)
    def test_issue_bad_ack(self): self.fault('issue','bad_ack',0)
    def test_release_bad_ack(self): self.fault('release','bad_ack',3)
    def test_release_lost_after(self): self.fault('release','after',3)
    def test_reopen_existing_mock(self):
        self.advance(3);self.c=IntegrationCore(Guard(self.path),self.b);self.assertEqual(self.advance(6),['RELEASED','ISSUE','DISPATCH','RESULT','RELEASED','COMPLETE'])
    def test_restart_without_mock_state(self):
        self.tick();b=MockBackend(self.p);self.c=IntegrationCore(Guard(self.path),b);self.assertEqual(self.tick(),'HALT');self.assertEqual(b.calls,[])
    def test_pending_at_restart(self):
        self.g.observe_inventory(NOW,True,True);self.g.reserve('A','issue',NOW);self.assertEqual(self.tick(),'HALT');self.assertEqual(self.b.calls,[]);self.assertEqual(self.g.budget()['issue'],1)
    def test_wrong_backend_plan(self):
        p=copy.deepcopy(self.p);p['steps'][0]['nonce']='3'*32;self.c=IntegrationCore(self.g,MockBackend(p));self.assertEqual(self.tick(),'HALT')
    def test_arbitrary_backend_rejected(self):
        with self.assertRaises(Invalid):IntegrationCore(self.g,object())
    def test_clock_rollback(self):
        self.tick();before=list(self.b.calls);self.assertEqual(self.c.tick(NOW)['action'],'HALT');self.assertEqual(before,self.b.calls)
    def test_corrupt_ledger(self):
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute("UPDATE journal SET event='tamper' WHERE seq=0")
        self.assertEqual(self.tick(),'HALT');self.assertEqual(self.b.calls,[])
    def test_final_busy(self):
        self.advance(8);self.b.busy=True;self.assertEqual(self.tick(),'HALT');self.assertEqual(len(self.b.calls),8)

if __name__=='__main__': unittest.main()
