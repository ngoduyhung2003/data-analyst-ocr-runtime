# AB84D Provenance Store V3 R01.1 — V3-01 & V3-02 Remediation

- **Task ID**: `AB84D-PROVENANCE-STORE-V3-R01.1`
- **Checkpoint**: `D3.6c3b` | **Milestone**: `8 — Autonomous Supervisor`
- **Status**: **`PASS_ISOLATED`** *(zero production DB/Anchor created; all 8 historical baselines immutable)*

## 1. Finding Closure Matrix
- **V3-01 (R04 4-Archive Verification)**: **`CLOSED_VERIFIED`** — `reconcile_from_r04_authority()` now independently verifies all 4 actual archive files on disk (`issue-<A>.json`, `lifecycle-<A>.json`, `issue-<B>.json`, `lifecycle-<B>.json`) via canonical path + NTFS reparse-point check + byte-level SHA-256 + duplicate/substitution detection before allowing `COMPLETE`; any mismatch fails closed as `UNCERTAIN` while keeping R04 `authority.db` strictly `mode=ro`.
- **V3-02 (Crash-Safe Initialization)**: **`CLOSED_VERIFIED` (with documented 2-file NTFS non-atomicity limitation)** — tested all 6 crash points in `initialize()` + `write_anchor_exclusive()`. Implemented `ProvenanceStoreV3.recover_initialization()`: preserves ambiguous partial DB/Anchor without auto-deletion, recovers missing Anchor from a valid committed WAL DB using its **existing `provenance_db_uuid`** (never generates a replacement UUID), and idempotently verifies already-initialized pairs.

## 2. Offline Test Results (`13 / 13 PASS`, Exit Code `0`)
- `test_provenance_store_v3`: `7/7 PASS` (`0.853s`, exit code `0`)
- `test_provenance_store_v3_1`: `6/6 PASS` (`0.927s`, exit code `0`)
