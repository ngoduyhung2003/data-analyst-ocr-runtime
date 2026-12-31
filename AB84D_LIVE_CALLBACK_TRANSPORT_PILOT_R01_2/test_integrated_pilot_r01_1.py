"""Real Integrated Offline Verification for AB84D Live Callback Pilot R01.1.

Uses REAL unmodified SupervisorCallbackAdapter R01.1, ProposalHandoffAdapter,
ProposalAdmissionGate, ProposalRegistry, and verified offline_guard_verifier
(NO import-time stubs). Never accesses OneDrive or network.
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

import run_callback_transport_pilot_r01_1 as pilot_r01_1

READBACK_PATH = BASE_DIR / 'INTEGRATED_SHA256_READBACK.json'


class TestIntegratedPilotR01_1(unittest.TestCase):
    def test_01_full_integrated_dry_run_exact_owner_filenames_and_sha256_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = root / 'run_r01_1'
            outbox = root / 'mock_onedrive'
            task_id = 'SYNTH-LIVE-CBK-PILOT-R01-001'

            summary = pilot_r01_1.execute_pilot(
                run_dir=run_dir,
                transport_outbox_dir=outbox,
                task_id=task_id,
                fixed_now='2026-12-24T06:00:00Z',
            )
            env_file = Path(summary['envelope_path'])
            sha_file = Path(summary['sha256_path'])

            # Exact Owner-approved filenames
            self.assertEqual(env_file.name, 'SYNTH-LIVE-CBK-PILOT-R01-001.callback.json')
            self.assertEqual(sha_file.name, 'SYNTH-LIVE-CBK-PILOT-R01-001.sha256')
            self.assertEqual(sorted(p.name for p in outbox.iterdir()), [
                'SYNTH-LIVE-CBK-PILOT-R01-001.callback.json',
                'SYNTH-LIVE-CBK-PILOT-R01-001.sha256',
            ])

            env_bytes = env_file.read_bytes()
            sha_bytes = sha_file.read_bytes()
            actual_env_sha = hashlib.sha256(env_bytes).hexdigest()
            self.assertEqual(actual_env_sha, summary['envelope_sha256'])
            self.assertEqual(summary['worker_execution_count'], 1)
            self.assertTrue(summary['idempotent_ack_verified'])
            self.assertFalse(summary['live_authorized'])
            self.assertFalse(summary['dispatch_authorized'])

            # Strict R01.2 assertions: checksum sidecar MUST end with real LF (0x0A), NOT literal \n
            self.assertEqual(sha_bytes[-1:], b'\x0a')
            self.assertFalse(sha_bytes.endswith(b'\\n'))
            # Independent sha256sum -c equivalent parser verification
            parsed_lines = sha_bytes.decode('ascii').splitlines(keepends=True)
            self.assertEqual(len(parsed_lines), 1)
            self.assertTrue(parsed_lines[0].endswith('\n'))
            parsed_sha, parsed_name = parsed_lines[0][:-1].split('  ', 1)
            self.assertEqual(parsed_name, env_file.name)
            self.assertEqual(parsed_sha, hashlib.sha256((outbox / parsed_name).read_bytes()).hexdigest())

            # Record exact raw readback of both files (including trailing bytes audit)
            READBACK_PATH.write_text(json.dumps({
                'guard_proof': GUARD_PROOF,
                'task_id': task_id,
                'envelope_filename': env_file.name,
                'envelope_bytes': len(env_bytes),
                'envelope_sha256': actual_env_sha,
                'sha256_filename': sha_file.name,
                'sha256_file_bytes': len(sha_bytes),
                'sha256_file_sha256': hashlib.sha256(sha_bytes).hexdigest(),
                'sha256_file_text_repr': repr(sha_bytes.decode('ascii')),
                'sha256_last_byte_hex': f'0x{sha_bytes[-1]:02X}',
                'sha256_ends_with_real_lf': sha_bytes.endswith(b'\n'),
                'sha256_ends_with_literal_backslash_n': sha_bytes.endswith(b'\\n'),
                'independent_sha256sum_verify_ok': True,
                'summary': summary,
            }, indent=2, sort_keys=True) + '\n', encoding='utf-8')

            # Duplicate run into same outbox MUST fail without overwriting
            with self.assertRaises(FileExistsError):
                pilot_r01_1.execute_pilot(
                    run_dir=root / 'run_r01_1_dup',
                    transport_outbox_dir=outbox,
                    task_id=task_id,
                    fixed_now='2026-12-24T06:00:00Z',
                )
            self.assertEqual(env_file.read_bytes(), env_bytes)
            self.assertEqual(sha_file.read_bytes(), sha_bytes)

    def test_02_integrated_rollback_when_second_file_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outbox = root / 'mock_onedrive'
            outbox.mkdir()
            task_id = 'SYNTH-LIVE-CBK-PILOT-R01-001'
            existing_sha = outbox / f'{task_id}.sha256'
            existing_sha.write_bytes(b'preexisting-checksum')

            with self.assertRaises(FileExistsError):
                pilot_r01_1.execute_pilot(
                    run_dir=root / 'run_rb',
                    transport_outbox_dir=outbox,
                    task_id=task_id,
                    fixed_now='2026-12-24T06:00:00Z',
                )
            # Newly created JSON was rolled back; preexisting checksum untouched
            self.assertFalse((outbox / f'{task_id}.callback.json').exists())
            self.assertEqual(existing_sha.read_bytes(), b'preexisting-checksum')

    def test_03_publish_onedrive_blocked_without_owner_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc = pilot_r01_1.main([
                '--mode', 'publish-onedrive',
                '--run-dir', str(Path(tmp) / 'blocked'),
            ])
            self.assertEqual(rc, 2)
            self.assertFalse((Path(tmp) / 'blocked').exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
