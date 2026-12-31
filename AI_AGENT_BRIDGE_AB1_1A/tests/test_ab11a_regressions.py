"""Regression checks for independent AB1.1a review (mock only)."""
import os
from unittest import mock
from types import SimpleNamespace
from tests.test_bridge import Base
from agent_bridge import agentapi_adapter as aa
from agent_bridge.audit import AuditLog
from agent_bridge.config import Config, live_gate
from agent_bridge.mocks import base_config_dict, make_task
from agent_bridge.state import StateLocked, StateStore
from agent_bridge.util import sha256_hex


class AB11aRegressions(Base):
    def test_recover_new_task_after_intake_crash(self):
        self.queue()
        original = self.env.state.transition
        with mock.patch.object(self.env.state, 'transition', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.env.bridge.run_once()
        self.env.rebuild()
        self.assertEqual(self.env.state.get('AB1-PING-001')['status'], 'new')
        self.env.bridge.run_once()
        self.assertEqual(self.env.state.get('AB1-PING-001')['status'], 'running')
        self.assertEqual(len(self.env.runner.calls), 1)

    def test_recovered_new_respects_approval(self):
        self.queue(approval_required=True)
        with mock.patch.object(self.env.state, 'transition', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.env.bridge.run_once()
        self.env.rebuild()
        self.env.bridge.run_once()
        self.assertEqual(self.env.state.get('AB1-PING-001')['status'], 'awaiting_approval')
        self.assertFalse(self.env.runner.calls)

    def test_lock_refresh_prevents_stale_writer(self):
        old = StateStore(self.env.cfg.paths['state_dir'], self.env.clock)
        task1 = make_task(now=self.env.clock.now())
        task2 = make_task(now=self.env.clock.now(), task_id='AB1-PING-002', nonce='OTHERnonce1234')
        with self.env.state.lock():
            self.env.state.create(task1, 1, False, sha256_hex('1'))
            with self.assertRaises(StateLocked):
                with old.lock(stale_seconds=-1):
                    pass
        with old.lock():
            self.assertIsNotNone(old.get(task1['task_id']))
            old.create(task2, 2, False, sha256_hex('2'))
        with self.env.state.lock():
            self.assertEqual(set(self.env.state.data['tasks']), {task1['task_id'], task2['task_id']})

    def test_expired_task_with_existing_result_cannot_complete(self):
        self.queue()
        self.env.bridge.run_once()
        self.assertTrue(self.env.bridge.collector.path_for('AB1-PING-001').exists())
        self.env.clock.advance(hours=2)
        self.env.bridge.run_once()
        self.assertEqual(self.env.state.get('AB1-PING-001')['status'], 'expired')
        self.assertFalse(self.env.bridge.collector.path_for('AB1-PING-001').exists())

    def test_missing_bridge_login_blocks_live_gate(self):
        d = base_config_dict()
        d['mode'] = 'live'; d['agentapi']['enabled'] = True
        d['bridge_github_login'] = None
        cfg = Config(d, self.env.dir)
        gates = live_gate(cfg, {'BRIDGE_ALLOW_LIVE':'1', cfg.token_env_var:'mock'})
        self.assertEqual(gates, ['bridge_github_login missing or invalid'])

    def test_subprocess_does_not_inherit_credentials(self):
        env = {'PATH':'mock-path', 'SYSTEMROOT':'mock-root', 'BRIDGE_GITHUB_TOKEN':'fake',
               'GITHUB_TOKEN':'fake', 'ANTIGRAVITY_CSRF_TOKEN':'fake', 'CUSTOM_SECRET':'fake'}
        with mock.patch.dict(os.environ, env, clear=True):
            with mock.patch.object(aa.subprocess, 'run', return_value=SimpleNamespace(returncode=0,stdout='',stderr='')) as run:
                aa.SubprocessRunner(allow_live=True).run(['agentapi','new-conversation','test'], 1)
                self.assertEqual(run.call_args.kwargs['env'], {'PATH':'mock-path','SYSTEMROOT':'mock-root'})
                self.assertFalse(run.call_args.kwargs['shell'])
        self.assertEqual(aa.restricted_child_env({'PATH':'mock'}, 'PATH'), {})

    def test_audit_refresh_under_lock(self):
        stale = AuditLog(self.env.cfg.paths['audit_log'], self.env.redactor, self.env.clock)
        self.queue()
        self.env.bridge.run_once()
        self.env.bridge.audit = stale
        self.env.bridge.run_once()
        self.assertEqual(stale.verify_chain(), (True, None))
