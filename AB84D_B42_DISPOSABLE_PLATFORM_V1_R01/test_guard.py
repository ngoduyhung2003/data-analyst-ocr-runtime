from contextlib import closing
import copy
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from plan_protocol import Invalid, timestamp
from test_decision import inputs, finished, NOW
from safety_guard import Guard, READ_CAP

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'guard.db'; self.p,self.r,self.s=inputs()
        self.g=Guard.initialize(self.path,self.p,self.r,NOW)
    def fresh(self,now=NOW,slot=True): return self.g.observe_inventory(now,True,slot)
    def reserve(self,step='A',action='issue',now=NOW): return self.g.reserve(step,action,now)
    def issue(self,step='A'):
        i='AB'.index(step);self.fresh();t=self.reserve(step);s=self.p['steps'][i]
        self.assertTrue(self.g.settle(t,NOW,'CONFIRMED',{'issue':101+i,'issue_id':501+i,'task_id':s['task_id'],'nonce':s['nonce']}))
        return t
    def dispatch(self,step='A'):
        i='AB'.index(step);s=self.p['steps'][i];t=self.reserve(step,'dispatch')
        self.assertTrue(self.g.settle(t,NOW,'CONFIRMED',{'mode':'MOCK_DISPATCH_ACK','task_id':s['task_id'],'nonce':s['nonce']}))
    def result(self,step='A'):
        i='AB'.index(step);finished(self.p,self.s,i,False);t=self.reserve(step,'result')
        self.assertTrue(self.g.settle(t,NOW,'CONFIRMED',self.s['steps'][i]['proof']))
    def release(self,step='A'):
        i='AB'.index(step);finished(self.p,self.s,i,True);self.assertTrue(self.g.release(step,NOW,self.s['steps'][i]['proof']['release']))
    def all_step(self,step='A'):
        self.issue(step);self.dispatch(step);self.result(step);self.release(step)
    def test_initial_no_authority(self): self.assertEqual(self.g.budget(),{'issue':0,'dispatch':0,'result':0,'tasks':0,'reads':0,'live_authorized':False})
    def test_no_overwrite(self):
        with self.assertRaises(FileExistsError): Guard.initialize(self.path,self.p,self.r,NOW)
    def test_missing_no_recreate(self):
        path=Path(self.tmp.name)/'missing.db'
        with self.assertRaises(sqlite3.Error): Guard(path).inspect()
        self.assertFalse(path.exists())
    def test_missing_inventory(self):
        with self.assertRaises(Invalid): self.reserve()
    def test_incomplete_inventory_latches(self):
        self.assertFalse(self.g.observe_inventory(NOW,False,True));self.assertEqual(self.g.inspect()['halt_reason'],'INVENTORY_INCOMPLETE')
    def test_bad_inventory_type(self):
        with self.assertRaises(Invalid): self.g.observe_inventory(NOW,1,True)
    def test_stale_inventory(self):
        self.fresh()
        with self.assertRaisesRegex(Invalid,'STALE_INVENTORY'): self.reserve(now=NOW+timedelta(seconds=31))
    def test_busy_slot(self):
        self.fresh(slot=False)
        with self.assertRaises(Invalid): self.reserve()
    def test_B_early(self):
        self.fresh()
        with self.assertRaisesRegex(Invalid,'NOT_NEXT_STEP'): self.reserve('B')
    def test_reservation_persisted(self):
        self.fresh();t=self.reserve();other=Guard(self.path);self.assertEqual(other.inspect()['pending'],t);self.assertEqual(other.budget()['issue'],1);self.assertFalse(other.budget()['live_authorized'])
    def test_second_reservation_blocked(self):
        self.fresh();self.reserve()
        with self.assertRaisesRegex(Invalid,'PENDING_RESERVATION'): self.reserve()
    def test_uncertain_retains_budget(self):
        self.fresh();t=self.reserve();self.assertFalse(self.g.settle(t,NOW,'UNCERTAIN'));self.assertEqual(self.g.budget()['issue'],1);self.assertEqual(self.g.inspect()['halt_reason'],'UNCERTAIN_NO_RETRY')
        with self.assertRaisesRegex(Invalid,'STOP_LATCHED'): self.reserve()
    def test_failed_retains_budget(self):
        self.fresh();t=self.reserve();self.assertFalse(self.g.settle(t,NOW,'FAILED'));self.assertEqual(self.g.budget()['issue'],1)
    def test_forged_ticket(self):
        self.fresh();t=self.reserve();t['sequence']+=1
        with self.assertRaisesRegex(Invalid,'TICKET_MISMATCH'):self.g.settle(t,NOW,'CONFIRMED',{})
        self.assertEqual(self.g.budget()['issue'],1)
    def test_bad_issue_evidence(self):
        self.fresh();t=self.reserve();self.assertFalse(self.g.settle(t,NOW,'CONFIRMED',{}));self.assertEqual(self.g.inspect()['halt_reason'],'INVALID_EVIDENCE_NO_RETRY')
    def test_ack_replay(self):
        t=self.issue()
        with self.assertRaisesRegex(Invalid,'TICKET_MISMATCH'):self.g.settle(t,NOW,'CONFIRMED',{})
    def test_duplicate_action(self):
        self.issue()
        with self.assertRaisesRegex(Invalid,'ATTEMPT_ALREADY_USED'):self.reserve()
    def test_result_before_dispatch(self):
        self.issue()
        with self.assertRaisesRegex(Invalid,'ACTION_ORDER'):self.reserve(action='result')
    def test_busy_dispatch(self):
        self.issue();self.fresh(slot=False)
        with self.assertRaisesRegex(Invalid,'SLOT_BUSY'): self.reserve(action='dispatch')
    def test_wrong_dispatch_ack(self):
        self.issue();t=self.reserve(action='dispatch');self.assertFalse(self.g.settle(t,NOW,'CONFIRMED',{'mode':'MOCK_DISPATCH_ACK','task_id':'wrong','nonce':'wrong'}))
    def test_wrong_immutable_issue_id(self):
        self.issue();self.dispatch();finished(self.p,self.s,0,False);q=self.s['steps'][0]['proof'];q['issue_id']=999;t=self.reserve(action='result');self.assertFalse(self.g.settle(t,NOW,'CONFIRMED',q))
    def test_wrong_result(self):
        self.issue();self.dispatch();finished(self.p,self.s,0,False);q=self.s['steps'][0]['proof'];q['result']['echo_nonce']='wrong';t=self.reserve(action='result');self.assertFalse(self.g.settle(t,NOW,'CONFIRMED',q))
    def test_B_before_release(self):
        self.issue();self.dispatch();self.result()
        with self.assertRaises(Invalid):self.reserve('B')
    def test_bad_release(self):
        self.issue();self.dispatch();self.result();self.assertFalse(self.g.release('A',NOW,{}));self.assertEqual(self.g.inspect()['halt_reason'],'INVALID_RELEASE')
    def test_complete_two_steps(self):
        from decision_engine import decision
        self.all_step('A');self.all_step('B');s=self.g.inspect();self.assertEqual(decision(s['plan'],s['receipt'],s['snapshot'],NOW)['action'],'COMPLETE');self.assertEqual(self.g.budget(),{'issue':2,'dispatch':2,'result':2,'tasks':2,'reads':2,'live_authorized':False})
        with self.assertRaises(Invalid):self.reserve('B')
    def test_restart_clean(self):
        self.issue();self.g=Guard(self.path);self.assertIsNone(self.g.recover(NOW));self.dispatch();self.assertEqual(self.g.budget()['dispatch'],1)
    def test_restart_pending(self):
        self.fresh();self.reserve();self.g=Guard(self.path);self.assertEqual(self.g.recover(NOW),'UNSETTLED_RESERVATION_NO_RETRY');self.assertEqual(self.g.budget()['issue'],1)
        with self.assertRaises(Invalid):self.reserve()
    def test_owner_stop(self):
        self.fresh();self.g.stop(NOW);self.assertTrue(self.g.inspect()['revoked'])
        with self.assertRaisesRegex(Invalid,'STOP_LATCHED'):self.reserve()
    def test_stop_pending_no_refund(self):
        self.fresh();self.reserve();self.g.stop(NOW);self.assertEqual(self.g.budget()['issue'],1)
    def test_expiry(self):
        end=timestamp(self.r['expires_at']);self.assertEqual(self.g.recover(end),'EXPIRED')
    def test_margin(self):
        near=timestamp(self.r['expires_at'])-timedelta(seconds=30);self.fresh(near)
        with self.assertRaisesRegex(Invalid,'TIME_MARGIN'):self.reserve(now=near)
    def test_clock_rollback(self):
        self.fresh(NOW+timedelta(seconds=1))
        with self.assertRaisesRegex(Invalid,'CLOCK_ROLLBACK'):self.reserve()
    def test_read_cap(self):
        for _ in range(READ_CAP):self.assertTrue(self.fresh())
        self.assertFalse(self.fresh());self.assertEqual(self.g.budget()['reads'],READ_CAP);self.assertEqual(self.g.inspect()['halt_reason'],'READ_BUDGET')
    def test_corruption(self):
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute("UPDATE journal SET event='tampered' WHERE seq=0")
        with self.assertRaisesRegex(Invalid,'JOURNAL_INTEGRITY'):self.g.inspect()
    def test_sql_rollback(self):
        self.fresh();before=self.g.inspect()
        def bad(s,seq):s['reads']=999;raise RuntimeError('injected')
        with self.assertRaises(RuntimeError): self.g._change('INJECT',NOW,bad)
        self.assertEqual(self.g.inspect(),before)
    def test_concurrent_reserve(self):
        self.fresh();barrier=threading.Barrier(2)
        def run():
            barrier.wait()
            try:Guard(self.path).reserve('A','issue',NOW);return 'reserved'
            except (Invalid,sqlite3.OperationalError):return 'blocked'
        with ThreadPoolExecutor(max_workers=2) as ex: results=list(ex.map(lambda _:run(),range(2)))
        self.assertCountEqual(results,['reserved','blocked']);self.assertEqual(self.g.budget()['issue'],1)
    def test_process_exit_after_commit(self):
        self.fresh();script="from safety_guard import Guard; from test_decision import NOW; import sys,os; Guard(sys.argv[1]).reserve('A','issue',NOW); os._exit(23)"
        cp=subprocess.run([sys.executable,'-B','-c',script,str(self.path)],cwd=Path(__file__).parent,timeout=5)
        self.assertEqual(cp.returncode,23);self.assertEqual(self.g.budget()['issue'],1);self.assertEqual(self.g.recover(NOW),'UNSETTLED_RESERVATION_NO_RETRY')
    def test_live_plan_rejected(self):
        p=copy.deepcopy(self.p);p['mode']='LIVE'
        with self.assertRaises(Invalid):Guard.initialize(Path(self.tmp.name)/'live.db',p,self.r,NOW)
    def test_live_receipt_rejected(self):
        r=copy.deepcopy(self.r);r['mode']='LIVE'
        with self.assertRaises(Invalid):Guard.initialize(Path(self.tmp.name)/'live.db',self.p,r,NOW)
    def test_bad_action(self):
        self.fresh()
        with self.assertRaisesRegex(Invalid,'UNKNOWN_ACTION'):self.reserve(action='delete')

if __name__=='__main__':unittest.main()
