# AB84D OWNER VERIFICATION INPUT REMEDIATION R01.2

PROJECT: AI AGENT BRIDGE
TASK_ID: AB84D-OWNER-VERIFICATION-INPUT-REMEDIATION-R01.2
CHECKPOINT: D3.6c3b
AUTHORIZATION: ISOLATED_OFFLINE_REMEDIATION
STATUS: PASS_ISOLATED_SCOPED

## Scope

R01.2 is a copy-based, offline-only remediation derived from the supplied
R01.1 Evidence ZIP. It changes only:
- run_owner_foreground_verification.py
- owner_verification_adapter.py

It adds one focused regression test file and preserves all other R01.1
files as baseline inputs. Original R01.1 evidence is not modified.

## Changes

1. The CLI reads the full input line and removes only leading/trailing ASCII
   space, tab, CR and LF before the existing adapter comparison.
2. Case, internal whitespace, punctuation and Unicode characters are not
   normalized. The adapter's SHA-256 + hmac.compare_digest check is unchanged.
3. On CONSENT_RESPONSE_MISMATCH, sanitized diagnostics are written to
   VERIFICATION_RESULT.json and the challenge journal:
   - expected_len
   - received_len (excluding normal CR/LF line terminator)
   - has_leading_or_trailing_whitespace (ASCII space/tab only)
   - is_ascii
   - trimmed_match_would_succeed
4. Raw Owner input is never included in diagnostics or journal detail.
5. The adapter allowlists diagnostic keys before persistence.

## Validation

- Focused R01.2 regression tests: 8/8 PASS, exit code 0.
- Python syntax compilation: 3/3 files PASS.
- Historical R01.1 regression re-run was attempted but blocked by this host's
  preloaded conflicting sitecustomize; a Python -S attempt resulted in 12/13
  with the same environment conflict. No guard bypass was attempted.
- No Windows foreground execution.
- No challenge creation or consumption.
- No GlobalAttemptRegistry access or mutation.
- No GitHub requests, AgentAPI dispatch, Controller/Worker execution.
- Runtime R04 and original R01/R01.1 source artifacts are unchanged in this
  extracted candidate workspace.

## Evidence Boundary

This is PASS_ISOLATED for the scoped input remediation only. It is not
Windows-verified, not production-approved, and does not authorize another
Owner verification attempt. Any future attempt requires separate Supervisor
review and explicit Owner authorization, with a fresh TASK_ID and run directory.

## Files

- SOURCE_DIFF_R01_1_TO_R01_2.patch: exact two-file source diff.
- BASELINE_SHA256SUMS_R01_1.txt: original R01.1 manifest preserved byte-for-byte.
- SHA256SUMS.txt: R01.2 package manifest.
- test_owner_verification_input_remediation_r01_2.py/.log: focused tests and log.
