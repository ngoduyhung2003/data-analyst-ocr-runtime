import copy,json,shutil,unittest
from unittest.mock import patch
from test_decision import inputs,NOW
from test_bounded_session import script
from test_metered_legacy_slot import response
from live_boundary_contract import ScriptedWire
from metered_legacy_slot import slot,rec,release
from unified_release_gate import UnifiedSession
from plan_protocol import Invalid

class UnifiedGateTests(unittest.TestCase):
    def setUp(self):
        p,r,_=inputs(); self.w=ScriptedWire(script(p,r));self.s=UnifiedSession(p,r,self.w,NOW)
        self.addCleanup(shutil.rmtree,self.s.root);self.s.approve(self.s.approval_phrase())
    def stage(self):self.s.start('A');self.s.dispatch('A')
    def retained(self):
        self.assertFalse(self.s.slot_empty());self.assertTrue(slot.path(self.s.root/'slot',slot.CLAIM).exists())
        self.assertEqual(self.s.j.status()['counts']['ISSUE_POST'],1);self.assertTrue(self.s.j.status()['halted'])
        with self.assertRaises(Invalid):self.s.start('B')
    def test_full(self):
        orig=release.release; observed=[]
        def checked(*a,**kw):
            rows=self.s.g.inspect()['snapshot']['steps'];phase=rows[len(observed)]['phase'];observed.append(phase)
            self.assertFalse(self.s.slot_empty());return orig(*a,**kw)
        with patch.object(release,'release',side_effect=checked):out=self.s.run()
        self.assertEqual(observed,['RESULT_CONFIRMED']*2);self.assertEqual(out['authority'],'CONSUMED');self.assertTrue(self.s.slot_empty());self.assertEqual(out['http']['counts'],{'GET':23,'ISSUE_POST':2,'COMMENT_POST':2})
    def test_settle_refused(self):
        self.stage()
        with patch.object(self.s.g,'settle',return_value=False),patch.object(release,'release') as f:
            with self.assertRaises(Invalid):self.s.finish_step('A')
            f.assert_not_called()
        self.retained()
    def test_comment_edited_at_ack(self):
        self.stage();c=json.loads(self.w.replies[2][2]);c['updated_at']='2020-01-01T01:00:01Z';self.w.replies[2]=response('result',c,issue=17)
        with self.assertRaises(Invalid):self.s.finish_step('A')
        self.retained()
    def test_comment_edited_at_first_readback(self):
        self.stage();c=json.loads(self.w.replies[4][2]);c[0]['updated_at']='2020-01-01T01:00:01Z';self.w.replies[4]=response('comments',c,issue=17,page=1)
        with self.assertRaises(Invalid):self.s.finish_step('A')
        self.retained()
    def test_comment_edited_at_last_readback(self):
        self.stage();c=json.loads(self.w.replies[8][2]);c[0]['updated_at']='2020-01-01T01:00:01Z';self.w.replies[8]=response('comments',c,issue=17,page=1)
        with self.assertRaises(Invalid):self.s.finish_step('A')
        self.retained()
    def test_issue_changed_at_last_readback(self):
        self.stage();c=json.loads(self.w.replies[7][2]);c[0]['id']+=1;self.w.replies[7]=response('inventory',c,page=1)
        with self.assertRaises(Invalid):self.s.finish_step('A')
        self.retained()
    def test_handoff_write_failure_before_release(self):
        self.stage()
        with patch.object(self.s,'put',side_effect=OSError('fixture')) ,patch.object(release,'release') as f:
            with self.assertRaises(OSError):self.s.finish_step('A')
            f.assert_not_called()
        self.retained()
    def test_late_release_error_no_retry(self):
        self.stage()
        with patch.object(release,'release',side_effect=OSError('fixture')):
            with self.assertRaises(OSError):self.s.finish_step('A')
        self.retained()
    def test_result_changed_after_settlement(self):
        self.stage();orig=self.s.put
        def changed(*a,**kw):
            orig(*a,**kw);slot.path(self.s.root/'slot',slot.OUT).write_text('{}')
        with patch.object(self.s,'put',side_effect=changed),patch.object(release,'release') as f:
            with self.assertRaises(Invalid):self.s.finish_step('A')
            f.assert_not_called()
        self.retained()
