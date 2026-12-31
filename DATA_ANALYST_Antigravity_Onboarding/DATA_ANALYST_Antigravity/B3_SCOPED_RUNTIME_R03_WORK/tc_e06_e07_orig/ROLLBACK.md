# Rollback & Scope Boundary — DA-B3-TC-E02-ANTIGRAVITY-R01

- **Live / SANDBOX / Production impact:** **NONE (0 mutations)**.
  - 0 SANDBOX Apps Script edits, 0 GAS executions, 0 live network calls, 0 keys created in Windows key store/TPM/Cloud, 0 Provider/Queue/Sheets/Drive/Production changes, 0 R17 parser edits.
- **Historical baseline preservation:**
  - All files copied from `DA_B3_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206_ISOLATED.zip` remain **100% byte-identical** (verified by SHA-256 pin assertions in `test/trusted_capture_authority.test.js` and `MANIFEST.json`).
  - Original uploaded input ZIPs are untouched.
- **Rollback procedure:**
  1. Delete the isolated candidate package `DATA_ANALYST_B3_TC_E02_ANTIGRAVITY_R01_CANDIDATE.zip` and working directory `B3_TC_E02_R01_WORK/`.
  2. Retain `DA_B3_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206_ISOLATED.zip` and `DA_B3_TRUSTED_CAPTURE_RUNTIME_R01_EVIDENCE.zip` untouched.
  3. Confirm `REAL_ROOT === null` and production remains on `HOLD`.

## Patch rollback (2026-12-30)
Do not delete the original Antigravity archive. If discarding this isolated patch, discard only the hardened copy and its disposable synthetic test work directory; keep all input archives and historical evidence. Never reset, delete, or overwrite an actual deployed replay ledger as rollback. No deployment has occurred. Restoring the historical in-memory verifier is not an approved real-use rollback.
