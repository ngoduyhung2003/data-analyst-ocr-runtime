"""Comprehensive Offline Regression & Adversarial Suite for AB84D Real Owner Permit Binding R01.

Covers:
- Happy-path verification-only challenge -> consume -> independent readback using real isolated
  ProposalRegistry and R04 AuthorityStore (READY_NO_DISPATCH, permit=None).
- All 18 required adversarial cases (Section 6 of AB84D-REAL-OWNER-PERMIT-BINDING-R01).
- Production mode injection guard & schema/meta tamper fail-closed checks.
- Zero real Owner interaction, zero GitHub requests, zero AgentAPI dispatch, zero Controller/Worker execution.
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import hashlib
import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
for _p in (str(BASE_DIR / 'offline_test_guard'), str(BASE_DIR), str(BASE_DIR / 'r04_runtime')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import sitecustomize  # noqa: F401 - activates offline network & agentapi guard

import owner_verification_adapter as ova
import proposal_registry as pr
import run_owner_foreground_verification as runner
import unified_live_candidate as ulc
from operational_authority import (
    OperationalAuthorityBundle,
    RuntimeCutoverEvidence,
    record_owner_console_consent_issuance,
    verify_operational_authority_bundle,
)
from plan_protocol import Invalid
from test_ready_lifecycle_hardening_r01 import _setup_ready_fixture

T0_DT = dt.datetime(2026, 12, 1, 10, 0, 0, tzinfo=dt.timezone.utc)
T0 = '2026-12-01T10:00:00Z'
T1 = '2026-12-01T10:01:00Z'
T_EXP = '2026-12-01T10:05:00Z'
PROP_EXP = '2026-12-01T10:30:00Z'


class MutableClock:
    def __init__(self, ts: str):
        self.ts = ts

    def now_utc(self) -> str:
        return self.ts


def _synthetic_fg_ok():
    return {
        'session_id': 2,
        'owner_account_id': 'SYNTHETIC_TEST_OWNER',
        'console_hwnd_verified': True,
        'foreground_verified': True,
        'same_account': True,
        'interactive': True,
    }


def _make_prop_bytes(task_id: str, expires_at: str = PROP_EXP, operation: str = 'echo_ping') -> bytes:
    return json.dumps({
        'task_id': task_id,
        'operation': operation,
        'synthetic': True,
        'live_authorized': False,
        'dispatch_authorized': False,
        'expires_at': expires_at,
    }, separators=(',', ':')).encode('utf-8')


def _setup_env(tmp: str, task_id: str = 'SYNTH-VERIFY-R01-001', issue_id: int = 990101, issue_number: int = 101):
    root = Path(tmp)
    reg_db = root / 'registry.db'
    ver_db = root / 'verify.db'
    reg = pr.ProposalRegistry(reg_db)
    reg.register(
        repository_id=pr.PROPOSAL_REPO_ID,
        issue_id=issue_id,
        issue_number=issue_number,
        body_bytes=_make_prop_bytes(task_id),
        now_utc=T0,
    )
    sess_root = root / 'r04_sess'
    sess_root.mkdir()
    _, ws, sdir, plan, manifest, store, anchor_path, _, pins, _, _ = _setup_ready_fixture(str(sess_root))
    auth_db = Path(manifest['authority_db_path'])
    clock = MutableClock(T1)
    source = ova.AuthoritativeBindingSource(reg_db, auth_db, task_id)
    vstore = ova.VerificationStore(ver_db, mode=ova.MODE_SYNTHETIC, clock=clock, foreground_checker=_synthetic_fg_ok)
    return {
        'root': root, 'reg_db': reg_db, 'ver_db': ver_db, 'auth_db': auth_db,
        'reg': reg, 'plan': plan, 'manifest': manifest, 'store': store,
        'anchor_path': anchor_path, 'pins': pins, 'clock': clock, 'source': source, 'vstore': vstore,
        'task_id': task_id,
    }


def _tamper_authority_field(auth_db: Path, field: str, value):
    c = sqlite3.connect(str(auth_db))
    try:
        raw = c.execute('SELECT record FROM meta WHERE id=1').fetchone()[0]
        rec = json.loads(raw.decode('utf-8') if isinstance(raw, (bytes, bytearray)) else raw)
        rec[field] = value
        c.execute('UPDATE meta SET record=? WHERE id=1', (json.dumps(rec).encode('utf-8'),))
        c.commit()
    finally:
        c.close()


def _tamper_proposal_field(reg_db: Path, task_id: str, field: str, value):
    c = sqlite3.connect(str(reg_db))
    try:
        c.execute(f'UPDATE proposals SET {field}=? WHERE task_id=?', (value, task_id))
        c.commit()
    finally:
        c.close()


class TestOwnerVerificationR01(unittest.TestCase):
    # --- Happy path & runner preparation ---
    def test_00_happy_path_authoritative_binding_and_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'], ttl_seconds=120)
            rec = env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            self.assertEqual(rec['consent_type'], ova.CONSENT_TYPE)
            self.assertEqual(rec['scope'], ova.SCOPE)
            self.assertFalse(rec['scope']['executable'])
            self.assertFalse(rec['scope']['live_authorized'])
            self.assertFalse(rec['scope']['dispatch_authorized'])
            self.assertFalse(rec['accepted_by_r04_as_authority'])
            self.assertFalse(rec['cryptographic_host_attestation'])

            rb = ova.independent_readback(
                env['ver_db'], ch['challenge_id'], env['source'],
                mode=ova.MODE_SYNTHETIC, clock=env['clock'], require_real_foreground=False,
            )
            self.assertTrue(rb['readback_ok'])
            self.assertEqual(rb['consent_id'], rec['consent_id'])
            # Confirm R04 AuthorityStore was NEVER modified or given a permit
            auth = env['source']._authority()
            self.assertEqual(auth['status'], 'READY_NO_DISPATCH')
            self.assertIsNone(auth['permit'])

    def test_00b_production_mode_rejects_injection_and_runner_artifact_prep(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'prod.db'
            with self.assertRaisesRegex(ova.VerificationError, 'PRODUCTION_INJECTION_FORBIDDEN'):
                ova.VerificationStore(p, mode=ova.MODE_PRODUCTION, expected_owner_account='Owner',
                                      clock=MutableClock(T1))
            with self.assertRaisesRegex(ova.VerificationError, 'PRODUCTION_INJECTION_FORBIDDEN'):
                ova.VerificationStore(p, mode=ova.MODE_PRODUCTION, expected_owner_account='Owner',
                                      foreground_checker=_synthetic_fg_ok)
            with self.assertRaisesRegex(ova.VerificationError, 'PINNED_OWNER_ACCOUNT_REQUIRED'):
                ova.VerificationStore(p, mode=ova.MODE_PRODUCTION, expected_owner_account='  ')

            run_dir = Path(tmp) / 'isolated_run'
            art = runner._prepare_isolated_artifacts(run_dir, 'SYNTH-PREP-01', T0_DT)
            src = ova.AuthoritativeBindingSource(art['registry_db'], art['authority_db'], 'SYNTH-PREP-01')
            b = src.build(T1)
            self.assertEqual(b['session_id'], art['session_id'])
            self.assertEqual(b['plan_sha256'], art['plan_sha256'])
            self.assertEqual(b['candidate_sha256'], art['candidate_sha256'])

    # --- Adversarial 1: Wrong proposal identity ---
    def test_01_adv_wrong_proposal_identity_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp, task_id='SYNTH-TASK-A')
            ch = env['vstore'].issue_challenge(env['source'])
            # Register a different proposal and point binding_source to it
            env['reg'].register(
                repository_id=pr.PROPOSAL_REPO_ID, issue_id=990102, issue_number=102,
                body_bytes=_make_prop_bytes('SYNTH-TASK-B'), now_utc=T0,
            )
            wrong_source = ova.AuthoritativeBindingSource(env['reg_db'], env['auth_db'], 'SYNTH-TASK-B')
            with self.assertRaisesRegex(ova.VerificationError, 'BINDING_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], wrong_source)
            self.assertEqual(env['vstore'].readback(ch['challenge_id'])['state'], 'REJECTED')

    # --- Adversarial 2: Modified raw payload digest ---
    def test_02_adv_modified_raw_payload_digest_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            _tamper_proposal_field(env['reg_db'], env['task_id'], 'payload_sha256', 'f' * 64)
            with self.assertRaisesRegex(ova.VerificationError, 'BINDING_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])

    # --- Adversarial 3: Modified canonical digest ---
    def test_03_adv_modified_canonical_digest_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            _tamper_proposal_field(env['reg_db'], env['task_id'], 'canonical_digest', 'e' * 64)
            with self.assertRaisesRegex(ova.VerificationError, 'BINDING_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])

    # --- Adversarial 4: Wrong repository or issue identity ---
    def test_04_adv_wrong_repository_or_issue_identity_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            _tamper_proposal_field(env['reg_db'], env['task_id'], 'issue_id', 999999)
            with self.assertRaisesRegex(ova.VerificationError, 'BINDING_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])

        # Direct binding validation rejects operational repo ID and ORCH07 historical IDs
        with self.assertRaisesRegex(ova.VerificationError, 'BINDING_REPOSITORY_INVALID'):
            ova.validate_binding({
                'proposal_repository_id': ova.OPERATIONAL_REPO_ID,
                'issue_id': 10, 'issue_number': 10, 'task_id': 'SYNTH-OK-01',
                'payload_sha256': 'a' * 64, 'canonical_digest': 'b' * 64,
                'proposal_expires_at': PROP_EXP, 'session_id': str(uuid.uuid4()),
                'plan_sha256': 'c' * 64, 'candidate_sha256': 'd' * 64,
                'authority_db_uuid': str(uuid.uuid4()),
            })
        with self.assertRaisesRegex(ova.VerificationError, 'BINDING_HISTORICAL_IDENTITY_FORBIDDEN'):
            ova.validate_binding({
                'proposal_repository_id': ova.PROPOSAL_REPO_ID,
                'issue_id': ova.ORCH07_ISSUE_ID, 'issue_number': 1, 'task_id': ova.ORCH07_TASK_ID,
                'payload_sha256': 'a' * 64, 'canonical_digest': 'b' * 64,
                'proposal_expires_at': PROP_EXP, 'session_id': str(uuid.uuid4()),
                'plan_sha256': 'c' * 64, 'candidate_sha256': 'd' * 64,
                'authority_db_uuid': str(uuid.uuid4()),
            })

    # --- Adversarial 5: Wrong Controller session ---
    def test_05_adv_wrong_controller_session_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            _tamper_authority_field(env['auth_db'], 'session_id', str(uuid.uuid4()))
            with self.assertRaisesRegex(ova.VerificationError, 'BINDING_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])

    # --- Adversarial 6: Wrong canonical plan ---
    def test_06_adv_wrong_canonical_plan_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            _tamper_authority_field(env['auth_db'], 'plan_sha256', '9' * 64)
            with self.assertRaisesRegex(ova.VerificationError, 'BINDING_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])

    # --- Adversarial 7: Wrong candidate identity ---
    def test_07_adv_wrong_candidate_identity_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            _tamper_authority_field(env['auth_db'], 'candidate_sha256', '8' * 64)
            with self.assertRaisesRegex(ova.VerificationError, 'BINDING_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])

    # --- Adversarial 8: Expired challenge ---
    def test_08_adv_expired_challenge_rejected_and_attempt_consumed(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'], ttl_seconds=60)
            env['clock'].ts = T_EXP
            with self.assertRaisesRegex(ova.VerificationError, 'CHALLENGE_EXPIRED'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            self.assertEqual(env['vstore'].readback(ch['challenge_id'])['state'], 'EXPIRED')
            # Regenerating challenge for the same task is forbidden (zero retry)
            with self.assertRaisesRegex(ova.VerificationError, 'ATTEMPT_ALREADY_CONSUMED_FOR_TASK'):
                env['vstore'].issue_challenge(env['source'], ttl_seconds=60)

    # --- Adversarial 9: Incorrect challenge response ---
    def test_09_adv_incorrect_challenge_response_rejected_no_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_RESPONSE_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'] + ' EXTRA', env['source'])
            self.assertEqual(env['vstore'].readback(ch['challenge_id'])['state'], 'REJECTED')
            # Subsequent retry with correct phrase MUST fail
            with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_REPLAY_OR_NOT_ISSUED:REJECTED'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])

    # --- Adversarial 10: Replayed consent ---
    def test_10_adv_replayed_consent_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_REPLAY_OR_NOT_ISSUED:CONSUMED'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])

    # --- Adversarial 11: Concurrent duplicate consumption ---
    def test_11_adv_concurrent_duplicate_consumption_exactly_one_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])

            def _attempt(_i):
                st = ova.VerificationStore(
                    env['ver_db'], mode=ova.MODE_SYNTHETIC, clock=env['clock'], foreground_checker=_synthetic_fg_ok
                )
                return st.consume(ch['challenge_id'], ch['phrase'], env['source'])

            ok, errs = [], []
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                futs = [ex.submit(_attempt, i) for i in range(6)]
                for f in futs:
                    try:
                        ok.append(f.result())
                    except Exception as exc:
                        errs.append(str(exc))
            self.assertEqual(len(ok), 1)
            self.assertEqual(len(errs), 5)

    # --- Adversarial 12: Synthetic mock presented as real foreground verification ---
    def test_12_adv_synthetic_mock_rejected_as_real_foreground(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            # Readback requiring real foreground MUST reject SYNTHETIC_TEST receipt
            with self.assertRaisesRegex(ova.VerificationError, 'RECEIPT_NOT_REAL_FOREGROUND'):
                ova.independent_readback(
                    env['ver_db'], ch['challenge_id'], env['source'],
                    mode=ova.MODE_SYNTHETIC, clock=env['clock'], require_real_foreground=True,
                )
            # Opening SYNTHETIC_TEST store in PRODUCTION_VERIFICATION mode MUST fail schema/meta check
            with self.assertRaisesRegex(ova.VerificationDatabaseError, 'META_MISMATCH'):
                ova.VerificationStore(env['ver_db'], mode=ova.MODE_PRODUCTION, expected_owner_account='Owner')

    # --- Adversarial 13: Fabricated caller authority ---
    def test_13_adv_fabricated_caller_authority_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            # Forge a fake receipt directly in SQLite or tamper stored receipt_json
            ch = env['vstore'].issue_challenge(env['source'])
            rec = env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            forged = dict(rec)
            forged['verification_source'] = ova.SRC_REAL
            c = sqlite3.connect(str(env['ver_db']))
            try:
                c.execute('UPDATE challenges SET receipt_json=? WHERE challenge_id=?',
                          (json.dumps(forged), ch['challenge_id']))
                c.commit()
            finally:
                c.close()
            with self.assertRaisesRegex(ova.VerificationError, 'RECEIPT_DIGEST_MISMATCH'):
                ova.independent_readback(
                    env['ver_db'], ch['challenge_id'], env['source'],
                    mode=ova.MODE_SYNTHETIC, clock=env['clock'], require_real_foreground=False,
                )

    # --- Adversarial 14: Crash after durable reservation ---
    def test_14_adv_crash_after_durable_reservation_fails_closed_no_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            crash_store = ova.VerificationStore(
                env['ver_db'], mode=ova.MODE_SYNTHETIC, clock=env['clock'],
                foreground_checker=_synthetic_fg_ok, _fault='CRASH_AFTER_RESERVE',
            )
            ch = crash_store.issue_challenge(env['source'])
            with self.assertRaisesRegex(RuntimeError, 'INJECTED_CRASH_AFTER_RESERVE'):
                crash_store.consume(ch['challenge_id'], ch['phrase'], env['source'])
            self.assertEqual(crash_store.readback(ch['challenge_id'])['state'], 'CONSUMING')
            # Re-consume after crash MUST fail (never retry)
            fresh_store = ova.VerificationStore(
                env['ver_db'], mode=ova.MODE_SYNTHETIC, clock=env['clock'], foreground_checker=_synthetic_fg_ok,
            )
            with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_REPLAY_OR_NOT_ISSUED:CONSUMING'):
                fresh_store.consume(ch['challenge_id'], ch['phrase'], env['source'])
            # Controlled recovery transitions CONSUMING -> UNCERTAIN with zero receipt
            self.assertEqual(fresh_store.reconcile_uncertain(ch['challenge_id']), 'UNCERTAIN')
            self.assertIsNone(fresh_store.readback(ch['challenge_id'])['receipt_json'])
            with self.assertRaisesRegex(ova.VerificationError, 'RECEIPT_NOT_CONSUMED'):
                ova.independent_readback(
                    env['ver_db'], ch['challenge_id'], env['source'],
                    mode=ova.MODE_SYNTHETIC, clock=env['clock'], require_real_foreground=False,
                )

    # --- Adversarial 15: Restart after consumed consent ---
    def test_15_adv_restart_after_consumed_consent_preserves_replay_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            rec = env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            # Simulate full process restart with fresh VerificationStore instance
            restarted = ova.VerificationStore(
                env['ver_db'], mode=ova.MODE_SYNTHETIC, clock=env['clock'], foreground_checker=_synthetic_fg_ok,
            )
            with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_REPLAY_OR_NOT_ISSUED:CONSUMED'):
                restarted.consume(ch['challenge_id'], ch['phrase'], env['source'])
            with self.assertRaisesRegex(ova.VerificationError, 'ATTEMPT_ALREADY_CONSUMED_FOR_TASK'):
                restarted.issue_challenge(env['source'])
            rb = ova.independent_readback(
                env['ver_db'], ch['challenge_id'], env['source'],
                mode=ova.MODE_SYNTHETIC, clock=env['clock'], require_real_foreground=False,
            )
            self.assertEqual(rb['consent_id'], rec['consent_id'])

    # --- Adversarial 16: Attempted promotion into LIVE_BOUNDED authority ---
    def test_16_adv_cannot_promote_receipt_to_live_bounded_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            rec = env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            # Even if an attacker substitutes mode='LIVE_BOUNDED' or passes receipt to R04 verify_live_bounded_consent:
            with self.assertRaises(Invalid):
                ulc.verify_live_bounded_consent(
                    challenge_obj=ch, response_text=ch['phrase'],
                    manifest=env['manifest'], plan=env['plan'], now=T1,
                    source_kind='WINDOWS_FOREGROUND_CONSOLE',
                    account_checker=_synthetic_fg_ok, allow_live_issuance=True,
                )
            # Passing receipt (or field-substituted copy) to AuthorityStore.activate_permit MUST fail
            forged_permit = {**rec, 'mode': 'LIVE_BOUNDED', 'live_authorized': True}
            with self.assertRaises(Invalid):
                env['store'].activate_permit(forged_permit, T1, allow_rehearsal=False, authority_bundle=None)
            self.assertEqual(env['source']._authority()['status'], 'READY_NO_DISPATCH')
            self.assertIsNone(env['source']._authority()['permit'])

    # --- Adversarial 17: Attempted construction of executable OperationalAuthorityBundle ---
    def test_17_adv_cannot_construct_valid_operational_authority_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp)
            ch = env['vstore'].issue_challenge(env['source'])
            rec = env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            anchor = ulc.IndependentAnchor(env['anchor_path'])
            # Cannot mint an OperationalAuthorityBundle consent seal without internal capability + LIVE_BOUNDED permit
            with self.assertRaises(Invalid):
                record_owner_console_consent_issuance(
                    _capability=object(),
                    anchor=anchor,
                    permit=rec,
                    owner_account_id='SYNTHETIC_TEST_OWNER',
                    console_session_id=2,
                    platform_evidence=None,
                    cutover_evidence=None,
                    watcher_lease_evidence_sha256='0' * 64,
                )
            # Fabricating an OperationalAuthorityBundle with the verification consent_id as seal MUST fail verification
            fake_cutover = RuntimeCutoverEvidence(
                session_id=env['manifest']['session_id'],
                candidate_sha256=env['manifest']['candidate_sha256'],
                legacy_halt_disposition='EXPLICIT_OWNER_CUTOVER_APPROVED',
                cutover_lock_gate_sha256='0' * 64,
                verified_at=T1,
            )
            fake_bundle = OperationalAuthorityBundle(
                session_id=env['manifest']['session_id'],
                authority_db_uuid=env['manifest']['authority_db_uuid'],
                plan_sha256=env['manifest']['plan_sha256'],
                candidate_sha256=env['manifest']['candidate_sha256'],
                platform_evidence=None,
                platform_pins=env['pins'],
                cutover_evidence=fake_cutover,
                consent_issuance_seal=rec['consent_id'],
            )
            # Even with field substitution onto the receipt, R04 MUST reject the fabricated bundle
            forged_permit = {
                **rec,
                'mode': 'LIVE_BOUNDED',
                'live_authorized': True,
                'session_id': env['manifest']['session_id'],
                'authority_db_uuid': env['manifest']['authority_db_uuid'],
                'plan_sha256': env['manifest']['plan_sha256'],
                'candidate_sha256': env['manifest']['candidate_sha256'],
            }
            with self.assertRaisesRegex(Invalid, 'OP_E01_UNSEALED_OR_SYNTHETIC_CONSENT_FORBIDDEN'):
                verify_operational_authority_bundle(
                    fake_bundle,
                    anchor=anchor,
                    manifest=env['manifest'],
                    plan=env['plan'],
                    permit=forged_permit,
                    now=T1,
                    allow_fixture_origin=False,
                )

    # --- Adversarial 18: Attempted real network, Controller execution or AgentAPI dispatch ---
    def test_18_adv_offline_guard_blocks_network_and_agentapi(self):
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_EXTERNAL_NETWORK'):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.connect(('api.github.com', 443))
            finally:
                s.close()
        with self.assertRaisesRegex(PermissionError, 'OFFLINE_GUARD_AGENTAPI'):
            subprocess.Popen(['agentapi_blocked_probe.exe', '--version'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
