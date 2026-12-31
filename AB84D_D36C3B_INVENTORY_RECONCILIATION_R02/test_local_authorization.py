from contextlib import closing
import copy
import shutil
import subprocess
import sys
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from plan_protocol import Invalid
from safety_guard import Guard
from integration_core import IntegrationCore, MockBackend
from local_authorization import Authority, challenge
from test_decision import inputs, NOW

class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name); self.p,self.r,_=inputs()
        self.g=Guard.initialize(self.root/'guard.db',self.p,self.r,NOW)
        self.path=self.root/'authority.db';self.b=MockBackend(self.p);self.core=IntegrationCore(self.g,self.b)
    def approve(self): return Authority.approve_fixture(self.path,self.g,challenge(self.g,NOW),NOW)
    def test_approval(self):
        a=self.approve().inspect();self.assertEqual(a['status'],'ACTIVE');self.assertIs(a['live_authorized'],False)
    def test_no_confirmation(self):
        with self.assertRaises(Invalid): Authority.approve_fixture(self.path,self.g,'',NOW)
        self.assertFalse(self.path.exists())
    def test_generic_yes_rejected(self):
        with self.assertRaises(Invalid): Authority.approve_fixture(self.path,self.g,'yes',NOW)
    def test_wrong_hash(self):
        with self.assertRaises(Invalid): Authority.approve_fixture(self.path,self.g,challenge(self.g,NOW).replace(self.r['plan_sha256'],'0'*64),NOW)
    def test_challenge_binds_receipt(self): self.assertIn(self.r['expires_at'],challenge(self.g,NOW))
    def test_missing_authority(self):
        self.assertEqual(Authority(self.path).tick_fixture(self.core,NOW)['action'],'HALT');self.assertFalse(self.path.exists());self.assertEqual(self.b.calls,[])
    def test_overwrite_denied(self):
        a=self.approve();before=a.inspect()
        with self.assertRaises(FileExistsError):self.approve()
        self.assertEqual(a.inspect(),before)
    def test_nonpristine_guard(self):
        self.g.observe_inventory(NOW,True,True)
        with self.assertRaises(Invalid):challenge(self.g,NOW)
    def test_store_alias(self):
        with self.assertRaises(Invalid): Authority.approve_fixture(self.g.path,self.g,challenge(self.g,NOW),NOW)
    def test_expired_challenge(self):
        with self.assertRaises(Invalid):challenge(self.g,NOW+timedelta(hours=3))
    def test_begin_persists(self):
        a=self.approve();t=a.begin(self.g,NOW);self.assertEqual(Authority(self.path).inspect()['pending'],t)
    def test_reentry_denied(self):
        a=self.approve();a.begin(self.g,NOW)
        with self.assertRaisesRegex(Invalid,'INTERRUPTED_TICK'):a.begin(self.g,NOW)
    def test_concurrent_begin(self):
        a=self.approve()
        def f(_):
            try:a.begin(self.g,NOW);return True
            except Invalid:return False
        with ThreadPoolExecutor(2) as ex:self.assertEqual(sorted(ex.map(f,range(2))),[False,True])
    def test_recover_interrupted(self):
        a=self.approve();a.begin(self.g,NOW);self.assertEqual(a.recover(self.g,NOW),'HALTED');self.assertIsNotNone(a.inspect()['pending']);self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'HALT');self.assertEqual(self.b.calls,[])
    def test_recover_clean(self): self.assertEqual(self.approve().recover(self.g,NOW),'ACTIVE')
    def test_revoke(self):
        a=self.approve();a.revoke(NOW);self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'HALT');self.assertEqual(self.b.calls,[])
    def test_revoke_guard_missing(self):
        a=self.approve();self.g.path.unlink();a.revoke(NOW);self.assertEqual(a.inspect()['status'],'REVOKED')
    def test_revoke_inflight_finish_denied(self):
        a=self.approve();t=a.begin(self.g,NOW);a.revoke(NOW)
        with self.assertRaises(Invalid):a.finish(self.g,t,NOW,self.core.out('WAIT','fixture'))
        self.assertEqual(a.inspect()['status'],'REVOKED');self.assertEqual(a.inspect()['pending'],t)
    def test_wrong_ticket(self):
        a=self.approve();t=a.begin(self.g,NOW);t['tick']+=1
        with self.assertRaisesRegex(Invalid,'TICKET_MISMATCH'):a.finish(self.g,t,NOW,self.core.out('WAIT','fixture'))
    def test_live_outcome_denied(self):
        a=self.approve();t=a.begin(self.g,NOW);q=self.core.out('WAIT','fixture');q['live_authorized']=True
        with self.assertRaises(Invalid):a.finish(self.g,t,NOW,q)
    def test_forged_complete(self):
        a=self.approve();t=a.begin(self.g,NOW)
        with self.assertRaisesRegex(Invalid,'INCOMPLETE_GUARD'):a.finish(self.g,t,NOW,self.core.out('COMPLETE','fixture'))
    def test_expiry(self):
        a=self.approve();self.assertEqual(a.tick_fixture(self.core,NOW+timedelta(hours=3))['action'],'HALT');self.assertEqual(self.b.calls,[])
    def test_clock_rollback(self):
        a=self.approve();self.assertEqual(a.tick_fixture(self.core,NOW-timedelta(seconds=1))['action'],'HALT')
    def test_guard_path_binding(self):
        a=self.approve();other=self.root/'copy.db';shutil.copyfile(self.g.path,other)
        with self.assertRaisesRegex(Invalid,'GUARD_PATH_BINDING'):a.begin(Guard(other),NOW)
    def test_guard_rollback(self):
        a=self.approve();backup=self.root/'backup.db';shutil.copyfile(self.g.path,backup)
        self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'ISSUE');shutil.copyfile(backup,self.g.path)
        self.assertEqual(a.recover(self.g,NOW),'HALTED');self.assertEqual(len(self.b.calls),1)
    def test_out_of_band_guard_change(self):
        a=self.approve();self.g.observe_inventory(NOW,True,True)
        self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'HALT');self.assertEqual(self.b.calls,[])
    def test_uncertain_halts(self):
        a=self.approve();self.b.fault=('A','issue','after');self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'HALT');self.assertEqual(a.inspect()['status'],'HALTED');self.assertEqual(self.g.budget()['issue'],1)
        a.tick_fixture(self.core,NOW);self.assertEqual(len(self.b.calls),1)
    def test_full_loop_and_consumption(self):
        a=self.approve();out=[a.tick_fixture(self.core,NOW)['action'] for _ in range(9)]
        self.assertEqual(out,['ISSUE','DISPATCH','RESULT','RELEASED']*2+['COMPLETE']);self.assertEqual(a.inspect()['status'],'CONSUMED')
        self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'HALT');self.assertEqual(len(self.b.calls),8)
    def test_no_real_core(self):
        a=self.approve()
        with self.assertRaises(Invalid):a.tick_fixture(object(),NOW)
    def test_process_restart_reopen(self):
        a=self.approve();self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'ISSUE');a=Authority(self.path)
        self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'DISPATCH')
    def test_authority_corruption(self):
        a=self.approve()
        with closing(sqlite3.connect(self.path)) as c, c:
            c.execute("UPDATE authority SET record=x'00'")
        self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'HALT');self.assertEqual(self.b.calls,[])
    def test_missing_guard(self):
        a=self.approve();self.g.path.unlink();self.assertEqual(a.recover(self.g,NOW),'HALTED');self.assertFalse(self.g.path.exists())
    def test_abrupt_exit_after_reservation(self):
        a=self.approve()
        script="from local_authorization import Authority; from safety_guard import Guard; from plan_protocol import timestamp; import os,sys; Authority(sys.argv[1]).begin(Guard(sys.argv[2]),timestamp(sys.argv[3])); os._exit(71)"
        proc=subprocess.run([sys.executable,'-B','-c',script,str(self.path),str(self.g.path),NOW.strftime('%Y-%m-%dT%H:%M:%SZ')],cwd=Path(__file__).parent,capture_output=True,timeout=15)
        self.assertEqual(proc.returncode,71,proc.stderr.decode())
        self.assertIsNotNone(a.inspect()['pending']);self.assertEqual(a.recover(self.g,NOW),'HALTED')
        self.assertEqual(a.tick_fixture(self.core,NOW)['action'],'HALT');self.assertEqual(self.b.calls,[])
    def test_revocation_persisted(self):
        a=self.approve();a.revoke(NOW);reopened=Authority(self.path)
        self.assertEqual(reopened.recover(self.g,NOW),'REVOKED');self.assertEqual(reopened.tick_fixture(self.core,NOW)['action'],'HALT')
    def test_replay_finish(self):
        a=self.approve();t=a.begin(self.g,NOW);a.finish(self.g,t,NOW,self.core.out('WAIT','fixture'))
        with self.assertRaises(Invalid):a.finish(self.g,t,NOW,self.core.out('WAIT','fixture'))

if __name__=='__main__':unittest.main()
