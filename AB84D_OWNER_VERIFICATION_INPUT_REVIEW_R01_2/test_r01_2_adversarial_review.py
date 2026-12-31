"""Independent Adversarial Review & SQLite Persistence Suite for AB84D R01.2.

Exercises all 10 required tests against the UNMODIFIED R01.2 candidate in
D:\AI-SYSTEM\AB84D_OWNER_VERIFICATION_INPUT_REVIEW_R01_2\candidate:
1. Isolated temporary SQLite verification DB using actual R01.2 VerificationStore.
2. Synthetic challenge creation (no GlobalAttemptRegistry access or mutation).
3. Intentionally mismatched input with leading/trailing ASCII whitespace.
4. SQLite read-only (mode=ro) readback of challenges and journal.
5. Verification of all 5 persisted diagnostics.
6. Verification that no raw input, full consent phrase, or unapproved fields are persisted.
7. Normal matching input (including leading/trailing ASCII whitespace) follows success path.
8. Case changes, internal whitespace changes, and Unicode lookalikes remain rejected.
9. Attempt consumption and zero-retry behavior remain unchanged.
10. Existing SHA-256 + hmac.compare_digest security checks remain intact.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REVIEW_DIR = Path(__file__).resolve().parent
CAND_DIR = REVIEW_DIR / 'candidate'

for _p in (str(CAND_DIR / 'offline_test_guard'), str(CAND_DIR), str(CAND_DIR / 'r04_runtime')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from offline_guard_verifier import verify_and_activate_offline_guard

GUARD_PROOF = verify_and_activate_offline_guard(CAND_DIR)

import owner_verification_adapter as ova
import run_owner_foreground_verification as runner
from test_owner_verification_r01 import _setup_env

READBACK_DUMP_PATH = REVIEW_DIR / 'SQLITE_READONLY_READBACK.json'


def _ro_query(db_path: Path, sql: str) -> list[dict]:
    uri = f'file:{db_path.as_posix()}?mode=ro'
    c = sqlite3.connect(uri, uri=True, timeout=5.0)
    try:
        c.row_factory = sqlite3.Row
        return [dict(r) for r in c.execute(sql).fetchall()]
    finally:
        c.close()


class TestR01_2AdversarialReview(unittest.TestCase):
    # Tests 1, 2, 3, 4, 5, 6, 9: SQLite persistence, read-only readback, sanitization, zero-retry
    def test_01_sqlite_mismatch_diagnostics_persistence_readback_and_sanitization(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp, task_id='SYNTH-R012-REV-001')
            # Confirm GlobalAttemptRegistry is NOT attached or touched
            self.assertIsNone(env['vstore'].global_registry)

            ch = env['vstore'].issue_challenge(env['source'], ttl_seconds=120)
            secret_marker = 'RAW_SECRET_USER_INPUT_NEVER_PERSIST'
            raw_bad_input = f"  \t{ch['phrase']} {secret_marker} \t\r\n"
            normalized = runner.normalize_consent_response(raw_bad_input)
            diags = runner.consent_input_diagnostics(raw_bad_input, ch['phrase'])

            # Inject unapproved fields + raw input into input_diagnostics to test adapter allowlist
            poisoned_diags = {
                **diags,
                'raw_input': raw_bad_input,
                'full_phrase': ch['phrase'],
                'unapproved_int': 42,
                'unapproved_bool': True,
            }

            with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_RESPONSE_MISMATCH'):
                env['vstore'].consume(
                    ch['challenge_id'], normalized, env['source'], input_diagnostics=poisoned_diags
                )

            # Read back via SQLite mode=ro
            challenges = _ro_query(env['ver_db'], 'SELECT * FROM challenges')
            journal = _ro_query(env['ver_db'], 'SELECT * FROM journal ORDER BY seq')

            self.assertEqual(len(challenges), 1)
            row = challenges[0]
            self.assertEqual(row['state'], 'REJECTED')
            self.assertEqual(row['reason'], 'CONSENT_RESPONSE_MISMATCH')
            self.assertIsNone(row['consent_id'])
            self.assertIsNone(row['receipt_json'])

            self.assertEqual(len(journal), 2)
            self.assertEqual(journal[0]['event'], 'CHALLENGE_ISSUED')
            self.assertEqual(journal[1]['event'], 'CONSUME_REJECTED')

            detail_raw = journal[1]['detail']
            detail = json.loads(detail_raw)
            self.assertEqual(detail['error'], 'CONSENT_RESPONSE_MISMATCH')
            persisted = detail['input_diagnostics']

            # Requirement 5: Verify all 5 diagnostics persisted accurately
            expected_keys = {
                'expected_len',
                'received_len',
                'has_leading_or_trailing_whitespace',
                'is_ascii',
                'trimmed_match_would_succeed',
            }
            self.assertEqual(set(persisted.keys()), expected_keys)
            self.assertEqual(persisted['expected_len'], len(ch['phrase'].encode('utf-8')))
            self.assertEqual(persisted['received_len'], len(raw_bad_input.rstrip('\r\n').encode('utf-8')))
            self.assertTrue(persisted['has_leading_or_trailing_whitespace'])
            self.assertTrue(persisted['is_ascii'])
            self.assertFalse(persisted['trimmed_match_would_succeed'])

            # Requirement 6: Verify no raw input, full consent phrase, or unapproved keys anywhere in DB
            full_db_text = json.dumps({'challenges': challenges, 'journal': journal})
            self.assertNotIn(secret_marker, full_db_text)
            self.assertNotIn(ch['phrase'], full_db_text)
            self.assertNotIn('raw_input', detail_raw)
            self.assertNotIn('full_phrase', detail_raw)
            self.assertNotIn('unapproved_int', detail_raw)
            self.assertNotIn('unapproved_bool', detail_raw)

            # Requirement 9: Attempt consumed & zero-retry preserved
            with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_REPLAY_OR_NOT_ISSUED:REJECTED'):
                env['vstore'].consume(ch['challenge_id'], ch['phrase'], env['source'])
            with self.assertRaisesRegex(ova.VerificationError, 'ATTEMPT_ALREADY_CONSUMED_FOR_TASK'):
                env['vstore'].issue_challenge(env['source'])

            # Persist sanitized read-only readback artifact for evidence report
            READBACK_DUMP_PATH.write_text(json.dumps({
                'guard_proof': GUARD_PROOF,
                'challenge_state': {
                    'challenge_id': row['challenge_id'],
                    'task_id': row['task_id'],
                    'state': row['state'],
                    'reason': row['reason'],
                    'consent_id': row['consent_id'],
                    'receipt_json': row['receipt_json'],
                    'phrase_sha256': row['phrase_sha256'],
                },
                'journal': journal,
                'parsed_reject_detail': detail,
                'sanitization_checks': {
                    'raw_input_absent': secret_marker not in full_db_text,
                    'full_phrase_absent': ch['phrase'] not in full_db_text,
                    'exact_5_keys_only': set(persisted.keys()) == expected_keys,
                },
            }, indent=2, sort_keys=True) + '\n', encoding='utf-8')

    # Requirement 7: Normal matching input (exact & with leading/trailing ASCII whitespace) succeeds
    def test_02_normal_matching_and_trimmed_ascii_whitespace_succeed(self):
        for suffix, raw_wrap in [('EXACT', lambda p: f'{p}\r\n'), ('WS', lambda p: f'  \t{p} \t\r\n')]:
            with self.subTest(case=suffix), tempfile.TemporaryDirectory() as tmp:
                env = _setup_env(tmp, task_id=f'SYNTH-R012-OK-{suffix}')
                ch = env['vstore'].issue_challenge(env['source'])
                raw = raw_wrap(ch['phrase'])
                norm = runner.normalize_consent_response(raw)
                diags = runner.consent_input_diagnostics(raw, ch['phrase'])
                self.assertTrue(diags['trimmed_match_would_succeed'])
                rec = env['vstore'].consume(ch['challenge_id'], norm, env['source'], input_diagnostics=diags)
                self.assertEqual(rec['consent_type'], ova.CONSENT_TYPE)
                self.assertFalse(rec['scope']['executable'])
                self.assertFalse(rec['scope']['live_authorized'])
                self.assertFalse(rec['scope']['dispatch_authorized'])
                rb = ova.independent_readback(
                    env['ver_db'], ch['challenge_id'], env['source'],
                    mode=ova.MODE_SYNTHETIC, clock=env['clock'], require_real_foreground=False,
                )
                self.assertTrue(rb['readback_ok'])

    # Requirement 8: Case changes, internal whitespace, NBSP, and Unicode lookalikes remain rejected
    def test_03_case_internal_whitespace_and_unicode_lookalikes_rejected(self):
        cases = [
            ('case_lower', lambda p: p.lower() + '\r\n', True),
            ('internal_double_space', lambda p: p.replace(' ', '  ', 1) + '\r\n', True),
            ('internal_tab', lambda p: p.replace(' ', '\t', 1) + '\r\n', True),
            ('unicode_nbsp_trailing', lambda p: p + '\u00a0\r\n', False),
            ('unicode_cyrillic_A', lambda p: p.replace('A', '\u0410', 1) + '\r\n', False),
            ('unicode_zero_width_space', lambda p: p + '\u200b\r\n', False),
        ]
        for name, fn, expect_ascii in cases:
            with self.subTest(case=name), tempfile.TemporaryDirectory() as tmp:
                env = _setup_env(tmp, task_id=f'SYNTH-R012-REJ-{name[:12]}')
                ch = env['vstore'].issue_challenge(env['source'])
                raw = fn(ch['phrase'])
                norm = runner.normalize_consent_response(raw)
                diags = runner.consent_input_diagnostics(raw, ch['phrase'])
                self.assertEqual(diags['is_ascii'], expect_ascii)
                self.assertFalse(diags['trimmed_match_would_succeed'])
                with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_RESPONSE_MISMATCH'):
                    env['vstore'].consume(ch['challenge_id'], norm, env['source'], input_diagnostics=diags)
                journal = _ro_query(env['ver_db'], 'SELECT * FROM journal ORDER BY seq')
                detail = json.loads(journal[-1]['detail'])
                self.assertEqual(detail['input_diagnostics']['is_ascii'], expect_ascii)
                self.assertFalse(detail['input_diagnostics']['trimmed_match_would_succeed'])

    # Requirement 6 (extra adversarial): String value stuffed into an allowed diagnostic key is stripped
    def test_04_string_value_in_allowed_key_stripped_by_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = _setup_env(tmp, task_id='SYNTH-R012-TYPE-01')
            ch = env['vstore'].issue_challenge(env['source'])
            evil_diags = {
                'expected_len': 'LEAKED_STRING_IN_ALLOWED_KEY',
                'received_len': 10,
                'has_leading_or_trailing_whitespace': False,
                'is_ascii': True,
                'trimmed_match_would_succeed': False,
            }
            with self.assertRaisesRegex(ova.VerificationError, 'CONSENT_RESPONSE_MISMATCH'):
                env['vstore'].consume(ch['challenge_id'], 'WRONG', env['source'], input_diagnostics=evil_diags)
            journal = _ro_query(env['ver_db'], 'SELECT * FROM journal ORDER BY seq')
            detail_raw = journal[-1]['detail']
            self.assertNotIn('LEAKED_STRING_IN_ALLOWED_KEY', detail_raw)
            detail = json.loads(detail_raw)
            self.assertNotIn('expected_len', detail['input_diagnostics'])

    # Requirement 10: Existing SHA-256 + hmac.compare_digest comparison intact
    def test_05_sha256_and_hmac_compare_digest_intact(self):
        src = inspect.getsource(ova.VerificationStore.consume)
        self.assertIn('hmac.compare_digest(', src)
        self.assertIn("sha256_hex(response_text.encode('utf-8', 'replace')), psha", src)


if __name__ == '__main__':
    unittest.main(verbosity=2)
