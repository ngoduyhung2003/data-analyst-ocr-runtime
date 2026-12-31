# AB84D Supervisor Callback Adapter R02.2.1 — HWM Targeted Remediation (`CB-R02.2-HWM-01`)

- **Task ID**: `AB84D-CALLBACK-R02.2-HWM-REMEDIATION-01`
- **Checkpoint**: `D3.6c3b`
- **Milestone**: `8 — Autonomous Supervisor`
- **Authorization**: `ISOLATED_OFFLINE_REMEDIATION` (`LIVE_AUTHORIZATION=DISABLED`)
- **Classification**: `PASS_ISOLATED`

## Root Cause (`CB-R02.2-HWM-01`)

In R02.2, `_advance_high_water_mark()` persisted `(max_handoff_seq = prov['max_handoff_seq'], last_handoff_digest = prov['handoff_digest'])`. When an older callback (e.g., sequence 5) arrived while a newer handoff (e.g., sequence 8) already existed in `provenance.db`, HWM stored `max_handoff_seq = 8` paired with the digest of sequence 5. When the valid callback for sequence 8 arrived later, `_check_high_water_mark()` saw `handoff_seq == 8 == hwm.max_handoff_seq` with `digest(row_8) != digest(row_5)` and falsely rejected it with `PROVENANCE_ROLLBACK_DIGEST_CONFLICT`.

## Remediated HWM Contract

1. **Single Authoritative Tip Pair**: `_read_provenance_tip_readonly()` reads the tip row (`SELECT ... FROM handoff_sessions ORDER BY id DESC LIMIT 1;`) in a single strict read-only `BEGIN DEFERRED` snapshot (`mode=ro`, `PRAGMA query_only=ON`, WAL + schema v3.0 + UUID verified). Both `max_handoff_seq` and `tip_handoff_digest` ALWAYS identify the **exact same authoritative tip handoff record**.
2. **Lifecycle-Invariant Tip Digest**: `compute_handoff_digest()` hashes only immutable identity fields (`id`, `task_id`, `session_id`, `permit_id`, `plan_sha256`, `candidate_sha256`, `authority_db_uuid`), so a tip row transitioning from `HANDOFF_RESERVED` → `EXECUTING` → `COMPLETE` preserves its exact digest, while rollback+replacement or tampering at `id == max_handoff_seq` immediately fails closed.
3. **Out-of-Order Delivery Safe**: Both `(5 then 8)` and `(8 then 5)` observe the same authoritative tip `(8, digest(row_8))` and succeed cleanly.
4. **Fail-Closed Rollback & Atomicity**:
   - `tip_seq < hwm.max_handoff_seq` → `PROVENANCE_ROLLBACK_DETECTED`.
   - `tip_seq == hwm.max_handoff_seq` and `tip_digest != hwm.last_handoff_digest` → `PROVENANCE_ROLLBACK_DIGEST_CONFLICT` (enforced on submit, readback, and ACK).
   - `provenance_db_uuid` or `anchor_sha256` mismatch → `PROVENANCE_HWM_UUID_MISMATCH` / `PROVENANCE_HWM_ANCHOR_MISMATCH`.
   - HWM updates only when `tip_seq > hwm.max_handoff_seq` (or on initial insert), atomically inside `acknowledge()`'s `BEGIN IMMEDIATE` transaction, and rolls back atomically on any failure before `COMMIT`.

## Test Results (36/36 PASS, Offline Under Pinned Guard)

- `test_supervisor_callback_r01`: **10/10 PASS**, `EXIT_CODE=0`
- `test_supervisor_callback_r01_1`: **8/8 PASS**, `EXIT_CODE=0`
- `test_supervisor_callback_r02_2`: **11/11 PASS**, `EXIT_CODE=0`
- `test_hwm_remediation_r02_2_1`: **7/7 test methods (all 8 adversarial HWM scenarios) PASS**, `EXIT_CODE=0`
