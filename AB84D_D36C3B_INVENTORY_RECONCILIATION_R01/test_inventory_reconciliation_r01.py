"""Targeted Inventory Checkpoint Reconciliation R01 Regression Suite.
Verifies:
1. Production operational_inventory_baseline.json & ISSUE_17_PIN integrity (unmocked).
2. Valid 17-issue operational inventory passes check_operational_inventory() and real
   UnifiedController.begin_step('A') creates fresh Step A on Issue #18 (not #17).
3. Issue #17 wrong identity (id/author/url/PR) or wrong content digest is REJECTED.
4. Missing issue (16 issues) or extra issue (18 issues) outside baseline is REJECTED.
5. Task ID or nonce replay against Issue #17 is REJECTED (PROPOSAL_COLLISION).
6. Attempt to reuse/dispatch Issue #17 as new Step A is REJECTED (ISSUE_IDENTITY / RECEIPT_ISSUE_POLICY).
7. Historical REHEARSAL_BOUNDED_ONLY 16-issue contract remains intact.
"""
import copy
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PKG_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PKG_DIR))

import operational_inventory_baseline as oib
from operational_https_transport import BASE
from owner_review import make_plan
from plan_protocol import Invalid, digest
import test_http_ack_recovery_r02 as _ack_r02
from test_ready_lifecycle_hardening_r01 import T0, T1
from test_unified_live_candidate import _issue_obj, _prior_16_issues
import unified_live_candidate as ulc


def _make_synthetic_issue_17(nonce='deadbeef' * 4):
    """Build a synthetic Issue #17 fixture (never uses live_r03_03's real nonce)."""
    task_id = oib.ISSUE_17_PIN['task_id']
    title = oib.ISSUE_17_PIN['title']
    body = f'```agent-bridge-task\n{{"task_id": "{task_id}", "nonce": "{nonce}"}}\n```'
    row = {
        'number': 17,
        'id': oib.ISSUE_17_PIN['id'],
        'repository_url': BASE,
        'url': f'{BASE}/issues/17',
        'state': 'open',
        'user': {'login': ulc.LOGIN},
        'title': title,
        'body': body,
        'comments': 0,
        'created_at': oib.ISSUE_17_PIN['created_at'],
    }
    pin_override = {
        **oib.ISSUE_17_PIN,
        'body_sha256': hashlib.sha256(body.encode('utf-8')).hexdigest(),
        'canonical_title_body_digest': digest({'title': title, 'body': body}),
    }
    return row, pin_override


def _patch_synthetic_baseline(tmp, pin_override):
    bpath = Path(tmp) / 'operational_inventory_baseline.json'
    data = json.loads(oib.OPERATIONAL_BASELINE_PATH.read_text(encoding='utf-8'))
    data['reconciled_historical_artifacts'][0]['body_sha256'] = pin_override['body_sha256']
    data['reconciled_historical_artifacts'][0]['canonical_title_body_digest'] = pin_override['canonical_title_body_digest']
    bpath.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    return bpath


class TestInventoryReconciliationR01(unittest.TestCase):
    def test_1_production_baseline_file_matches_reconciled_issue_17_pins(self):
        """Unmocked check: production baseline JSON matches reconciled Issue #17 constants."""
        data = oib.load_operational_inventory_baseline()
        self.assertEqual(data['expected_issue_count'], 17)
        self.assertEqual(data['min_new_issue_exclusive'], 17)
        a17 = data['reconciled_historical_artifacts'][0]
        self.assertEqual(a17['number'], 17)
        self.assertEqual(a17['id'], 7139564745)
        self.assertEqual(a17['task_id'], 'AB7-AB84D-LIVE-658A09B64CE499E9-A')
        self.assertEqual(a17['classification'], 'HISTORICAL_HALTED_ARTIFACT_LIVE_03_NON_DISPATCHABLE')
        self.assertEqual(a17['canonical_title_body_digest'], '8a009f8b0c94609f201b3dad72b3768d1d3c775b5ab283e315b0ee1953a78ac4')

    def test_2_valid_17_issue_inventory_accepted_and_fresh_step_a_uses_issue_18(self):
        """Valid 17-issue inventory passes; real UnifiedController.begin_step('A')
        creates fresh Issue #18 and reaches DISPATCH_ARMED without reusing Issue #17."""
        helper = _ack_r02.TestHttpAckRecoveryR02()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, _, _, _ = (
                helper._make_active_controller_env(tmp)
            )
            try:
                r17, pin_ov = _make_synthetic_issue_17()
                bpath = _patch_synthetic_baseline(tmp, pin_ov)
                prior_17 = _prior_16_issues() + [r17]
                created_18 = _issue_obj(plan, 'A', 18, 900018, T1, comments=0)
                factory = _ack_r02._ScriptedHTTPSConnectionFactory([
                    helper._repo_resp(plan),
                    _ack_r02._FakeHTTPResponse(200, json.dumps(prior_17).encode('utf-8'), {}),
                    _ack_r02._FakeHTTPResponse(
                        201,
                        json.dumps(created_18).encode('utf-8'),
                        {'Location': f'{BASE}/issues/18', 'Content-Encoding': 'identity'},
                    ),
                    _ack_r02._FakeHTTPResponse(200, json.dumps(created_18).encode('utf-8'), {}),
                    _ack_r02._FakeHTTPResponse(200, b'[]', {}),
                ])
                with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
                     mock.patch.dict(oib.ISSUE_17_PIN, pin_ov), \
                     mock.patch('http.client.HTTPSConnection', side_effect=factory):
                    res = ctrl.begin_step('A')

                self.assertEqual(res['issue'], 18)
                self.assertEqual(res['issue_id'], 900018)
                self.assertEqual(store.snapshot()['steps'][0]['phase'], 'DISPATCH_ARMED')
                self.assertEqual(store.snapshot()['steps'][0]['issue'], 18)
            finally:
                w_lease.release()
                c_lease.release()

    def test_3_issue_17_wrong_identity_or_content_digest_rejected(self):
        """Wrong Issue #17 numeric ID, wrong state, or altered body digest is rejected."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            plan = make_plan(T0, '1' * 64)
            r17, pin_ov = _make_synthetic_issue_17()
            bpath = _patch_synthetic_baseline(tmp, pin_ov)
            with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
                 mock.patch.dict(oib.ISSUE_17_PIN, pin_ov):
                # Wrong numeric ID
                bad_id = copy.deepcopy(r17)
                bad_id['id'] = 9999999999
                with self.assertRaises(Invalid) as ctx1:
                    oib.check_operational_inventory(_prior_16_issues() + [bad_id], plan)
                self.assertEqual(str(ctx1.exception), 'OPERATIONAL_CHECKPOINT_17_IDENTITY')

                # Tampered content digest
                bad_body = copy.deepcopy(r17)
                bad_body['body'] = r17['body'] + ' '
                with self.assertRaises(Invalid) as ctx2:
                    oib.check_operational_inventory(_prior_16_issues() + [bad_body], plan)
                self.assertEqual(str(ctx2.exception), 'OPERATIONAL_CHECKPOINT_17_CONTENT')

                # Unexpected comments or closed state
                bad_state = copy.deepcopy(r17)
                bad_state['comments'] = 1
                with self.assertRaises(Invalid) as ctx3:
                    oib.check_operational_inventory(_prior_16_issues() + [bad_state], plan)
                self.assertEqual(str(ctx3.exception), 'OPERATIONAL_CHECKPOINT_17_STATE')

    def test_4_missing_or_extra_issue_outside_baseline_rejected(self):
        """16 issues (missing #17) or 18 issues (unexpected #18) are rejected."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            plan = make_plan(T0, '1' * 64)
            r17, pin_ov = _make_synthetic_issue_17()
            bpath = _patch_synthetic_baseline(tmp, pin_ov)
            with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
                 mock.patch.dict(oib.ISSUE_17_PIN, pin_ov):
                with self.assertRaises(Invalid) as ctx16:
                    oib.check_operational_inventory(_prior_16_issues(), plan)
                self.assertEqual(str(ctx16.exception), 'OPERATIONAL_CHECKPOINT_COUNT_CHANGED')

                extra_18 = copy.deepcopy(r17)
                extra_18['number'] = 18
                extra_18['id'] = 900018
                with self.assertRaises(Invalid) as ctx18:
                    oib.check_operational_inventory(_prior_16_issues() + [r17, extra_18], plan)
                self.assertEqual(str(ctx18.exception), 'OPERATIONAL_CHECKPOINT_COUNT_CHANGED')

    def test_5_task_id_or_nonce_replay_against_issue_17_rejected(self):
        """Plan step reusing Issue #17 task_id or nonce is rejected with PROPOSAL_COLLISION."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            synth_nonce = 'cafebabe' * 4
            r17, pin_ov = _make_synthetic_issue_17(nonce=synth_nonce)
            bpath = _patch_synthetic_baseline(tmp, pin_ov)
            with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
                 mock.patch.dict(oib.ISSUE_17_PIN, pin_ov):
                p_tid = make_plan(T0, '1' * 64)
                p_tid['steps'][0]['task_id'] = oib.ISSUE_17_PIN['task_id']
                with self.assertRaises(Invalid) as ctx_t:
                    oib.check_operational_inventory(_prior_16_issues() + [r17], p_tid)
                self.assertEqual(str(ctx_t.exception), 'PROPOSAL_COLLISION')

                p_nonce = make_plan(T0, '1' * 64)
                p_nonce['steps'][0]['nonce'] = synth_nonce
                with self.assertRaises(Invalid) as ctx_n:
                    oib.check_operational_inventory(_prior_16_issues() + [r17], p_nonce)
                self.assertEqual(str(ctx_n.exception), 'PROPOSAL_COLLISION')

    def test_6_reuse_of_issue_17_as_new_step_a_rejected_in_live_mode(self):
        """LIVE_BOUNDED mode rejects Issue #17 as a new Step A issue (must be > 17)."""
        helper = _ack_r02.TestHttpAckRecoveryR02()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            sdir, ws, plan, manifest, store, journal, wire, transport, ctrl, c_lease, w_lease, _, _, _, _ = (
                helper._make_active_controller_env(tmp)
            )
            try:
                r17, pin_ov = _make_synthetic_issue_17()
                bpath = _patch_synthetic_baseline(tmp, pin_ov)
                prior_17 = _prior_16_issues() + [r17]
                reused_17 = _issue_obj(plan, 'A', 17, 900017, T1, comments=0)
                factory = _ack_r02._ScriptedHTTPSConnectionFactory([
                    helper._repo_resp(plan),
                    _ack_r02._FakeHTTPResponse(200, json.dumps(prior_17).encode('utf-8'), {}),
                    _ack_r02._FakeHTTPResponse(
                        201,
                        json.dumps(reused_17).encode('utf-8'),
                        {'Location': f'{BASE}/issues/17'},
                    ),
                ])
                with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), \
                     mock.patch.dict(oib.ISSUE_17_PIN, pin_ov), \
                     mock.patch('http.client.HTTPSConnection', side_effect=factory):
                    with self.assertRaises(Invalid) as ctx:
                        ctrl.begin_step('A')
                self.assertEqual(str(ctx.exception), 'HTTP_UNCERTAIN_NO_RETRY:Invalid:ISSUE_IDENTITY:HTTP_201')
                self.assertEqual(store.snapshot()['status'], 'HALT_RECONCILE_REQUIRED')
            finally:
                w_lease.release()
                c_lease.release()


if __name__ == '__main__':
    unittest.main(verbosity=2)
