"""Synthetic regression of LIVE05's timing failure. No real network/AgentAPI."""
import datetime as dt
import json
import os
import subprocess
import tempfile
import unittest
import uuid
from unittest import mock

import unified_live_candidate as ulc
import operational_lifecycle_hooks as hooks
from operational_dispatch import AgentAPIDispatchAdapter
from final_runtime_entrypoints import _persist_halt_with_readback
import test_http_ack_recovery_r02 as harness_module
from test_http_ack_recovery_r02 import _FakeHTTPResponse, _ScriptedHTTPSConnectionFactory
from test_unified_live_candidate import _step_wire_replies
from test_ready_lifecycle_hardening_r01 import T1
from runtime_adapter import expected_wire
from metered_legacy_slot import slot, dumps
import AB74_LIFECYCLE_PROBE_V3_2 as life
from plan_protocol import Invalid


def shifted(value, seconds):
    return (ulc.timestamp(value) + dt.timedelta(seconds=seconds)).strftime('%Y-%m-%dT%H:%M:%SZ')


class Clock:
    def __init__(self):
        self.value = T1
        self.ticking = False
    def __call__(self):
        value = self.value
        if self.ticking:
            self.value = shifted(value, 1)
        return value


class TestTemporalRecoveryR03(unittest.TestCase):
    def _run_case(self, mode):
        with tempfile.TemporaryDirectory() as tmp:
            h = harness_module.TestHttpAckRecoveryR02()
            _, ws, plan, manifest, store, journal, wire, transport, ctrl, cl, wl, _, pdir, pins, env = h._make_active_controller_env(tmp)
            try:
                clock = Clock()
                ctrl.clock = transport.clock = clock
                completed_at = shifted(T1, 2)
                prior, bpath, pin, oib = h._make_prior_18_patch(tmp)
                replies, _ = _step_wire_replies(plan, 'A', 20, 900020, 990020, prior, T1, completed_at, shifted(T1, 5))
                if mode != 'success':
                    replies = replies[:5]
                responses = []
                for status, _, raw, _ in replies:
                    headers = {}
                    if status == 201:
                        obj = json.loads(raw)
                        headers['Location'] = ulc.BASE + ('/issues/'+str(obj['number']) if 'number' in obj else '/issues/comments/'+str(obj['id']))
                        headers['Link'] = '<https://example.invalid/never-follow>; rel="related"'
                    responses.append(_FakeHTTPResponse(status, raw, headers))
                factory = _ScriptedHTTPSConnectionFactory(responses)
                watcher = ulc.UnifiedWatcher(manifest, plan, pdir, store=store, lease=wl, clock=clock, env=env, which=lambda _: 'agentapi.exe', expected_sidecar_id=pins.expected_sidecar_id)
                adapter = AgentAPIDispatchAdapter(store=store, manifest=manifest, plan=plan, authority_bundle=wire._authority_bundle, allow_live_dispatch=True, which=lambda _: 'agentapi.exe')
                def fake_process(cmd, **kwargs):
                    result = expected_wire(plan['steps'][0], completed_at)
                    content = dumps(result)
                    slot.new_file(slot.path(ws, slot.OUT), content)
                    event = {'workspacePaths':[str(ws)], 'lastUserInput':cmd[-1],
                             'conversationId':str(uuid.uuid4()),
                             'toolCall':{'name':'write_file','args':{'Path':str(ws / slot.OUT), 'Overwrite':False,'Content':content}}}
                    with mock.patch.object(slot, 'now', return_value=ulc.timestamp(completed_at)):
                        self.assertEqual(hooks.post(event, ws), 'POST_ACCEPTED')
                        self.assertEqual(hooks.stop({**event,'fullyIdle':True,'terminationReason':life.DONE,'continuationActive':False}, ws), 'STOP_ACCEPTED')
                    if mode == 'success':
                        clock.value = shifted(T1, 3)
                        # Successive samples straddle seconds. The transition and its
                        # update MUST use the same sample, not two clock() calls.
                        clock.ticking = True
                    elif mode == 'expired':
                        clock.value = shifted(store.snapshot()['permit']['expires_at'], -20)
                    return subprocess.CompletedProcess(cmd, 0)
                with mock.patch.object(oib, 'OPERATIONAL_BASELINE_PATH', bpath), mock.patch.dict(oib.ISSUE_17_PIN, pin[0]), mock.patch.dict(oib.ISSUE_18_PIN, pin[1]), mock.patch.dict(oib.ISSUE_19_PIN, pin[2]), \
                     mock.patch('http.client.HTTPSConnection', side_effect=factory), \
                     mock.patch('socket.create_connection', side_effect=AssertionError('REAL_NETWORK_FORBIDDEN')), \
                     mock.patch.dict(os.environ, env, clear=True), \
                     mock.patch('operational_dispatch.subprocess.run', side_effect=fake_process), \
                     mock.patch.object(slot, 'now', side_effect=lambda: ulc.timestamp(max(clock.value, completed_at))):
                    ctrl.begin_step('A')
                    if mode == 'success':
                        watcher.dispatch_step('A', dispatch_adapter=adapter, operational_mode=True)
                        clock.ticking = False
                        self.assertEqual(store.snapshot()['steps'][0]['dispatch_confirmed_at'], shifted(T1, 4))
                        self.assertEqual(store.snapshot()['steps'][0]['phase'], 'STOP_VERIFIED')
                        def tick_at_release(label):
                            if label == 'AFTER_CLEANUP_BEFORE_RELEASE_COMMIT':
                                clock.ticking = True
                        release_sample = clock.value
                        ctrl.finish_step('A', fault_hook=tick_at_release)
                        self.assertEqual(store.snapshot()['steps'][0]['released_at'], release_sample)
                        self.assertEqual(store.snapshot()['steps'][0]['phase'], 'RELEASED')
                        self.assertEqual(journal.status()['counts'], {'GET':12, 'ISSUE_POST':1, 'COMMENT_POST':1})
                        self.assertEqual(len(factory.calls), 14)
                        self.assertTrue(ctrl._slot_empty())
                    else:
                        expected = 'invalid_result' if mode == 'future' else 'PERMIT_EXPIRED'
                        with self.assertRaisesRegex(RuntimeError if mode == 'future' else Invalid, expected):
                            watcher.dispatch_step('A', dispatch_adapter=adapter, operational_mode=True)
                        snap = store.snapshot()
                        self.assertEqual(snap['status'], 'HALT_RECONCILE_REQUIRED')
                        self.assertEqual(snap['steps'][0]['phase'], 'DISPATCH_RESERVED')
                        self.assertEqual(snap['halt_reason'], 'DISPATCH_UNCERTAIN_NO_RETRY')
                        _persist_halt_with_readback(store, 'WATCHER_OPERATIONAL_FAIL_CLOSED', clock())
                        self.assertEqual(store.snapshot()['halt_reason'], 'DISPATCH_UNCERTAIN_NO_RETRY')
                        with self.assertRaises(Invalid):
                            watcher.dispatch_step('A', dispatch_adapter=adapter, operational_mode=True)
                        with self.assertRaises(Invalid):
                            ctrl.finish_step('A')
                        self.assertEqual(len(factory.calls), 5)
                        self.assertEqual(journal.status()['counts'], {'GET':4, 'ISSUE_POST':1, 'COMMENT_POST':0})
                    self.assertEqual(adapter.dispatch_attempts, 1)
            finally:
                wl.release()
                cl.release()
    def test_real_adapter_advancing_ticks_and_release(self):
        self._run_case('success')
    def test_future_evidence_still_halts_and_first_reason_retained(self):
        self._run_case('future')
    def test_permit_expiring_during_dispatch_halts_no_retry(self):
        self._run_case('expired')
