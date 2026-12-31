"""Offline Dry-Run Verification for AB84D Live Callback Transport Pilot R01.

Verifies the bounded pilot script in `--mode dry-run` (zero OneDrive writes, zero network,
zero AgentAPI dispatch) and confirms `--mode publish-onedrive` fails closed without
`--confirm-owner-approved`.
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
for _p in (str(BASE_DIR / 'offline_test_guard'), str(BASE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(BASE_DIR)

import run_callback_transport_pilot_r01 as pilot


class TestLiveCallbackPilotDryRunR01(unittest.TestCase):
    def test_01_dry_run_end_to_end_and_duplicate_publish_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / 'pilot_run_01'
            outbox = root / 'mock_onedrive_outbox'
            summary = pilot.execute_pilot(
                run_dir=run_dir,
                transport_outbox_dir=outbox,
                task_id='SYNTH-DRYRUN-PILOT-001',
                fixed_now='2026-12-24T05:30:00Z',
            )
            self.assertEqual(summary['worker_execution_count'], 1)
            self.assertTrue(summary['idempotent_ack_verified'])
            self.assertFalse(summary['live_authorized'])
            self.assertFalse(summary['dispatch_authorized'])

            env_file = Path(summary['envelope_path'])
            self.assertTrue(env_file.is_file())
            self.assertEqual(hashlib.sha256(env_file.read_bytes()).hexdigest(), summary['envelope_sha256'])
            env_obj = json.loads(env_file.read_text(encoding='utf-8'))
            self.assertEqual(env_obj['task_id'], 'SYNTH-DRYRUN-PILOT-001')
            self.assertEqual(env_obj['ack_id'], summary['ack_id'])

            # Duplicate publish into same outbox fails closed (FileExistsError via 'xb')
            with self.assertRaises(FileExistsError):
                pilot.execute_pilot(
                    run_dir=root / 'pilot_run_02',
                    transport_outbox_dir=outbox,
                    task_id='SYNTH-DRYRUN-PILOT-001',
                    fixed_now='2026-12-24T05:30:00Z',
                )

    def test_02_publish_onedrive_blocked_without_explicit_owner_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = pilot.main([
                '--mode', 'publish-onedrive',
                '--run-dir', str(Path(tmp) / 'blocked_run'),
            ])
            self.assertEqual(rc, 2)
            self.assertFalse((Path(tmp) / 'blocked_run').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
