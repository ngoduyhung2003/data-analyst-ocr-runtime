# AB84D Supervisor Callback Integration R01.1 — CB-01 & CB-02 Remediation

- **Task ID**: `AB84D-SUPERVISOR-CALLBACK-INTEGRATION-R01.1`
- **Checkpoint**: `D3.6c3b` | **Milestone**: `8 — Autonomous Supervisor`
- **Status**: **`PASS_ISOLATED`** *(NOT `PASS_LIVE`)*
- **Runtime R04**: **`IMMUTABLE`** (`230/230` verified unchanged)
- **Original Callback R01 Workspace & Evidence ZIP**: **`IMMUTABLE`** (verified unchanged)

## 1. Finding Closure Matrix

| Finding | Root Cause in R01 | Closure in R01.1 | Verification |
|---|---|---|---|
| **CB-01** (Concurrent acknowledgment race) | `acknowledge()` split `CALLBACK_RECEIVED -> CALLBACK_VERIFIED` and `CALLBACK_VERIFIED -> ACKNOWLEDGED` across two transactions; concurrent callers raised `CALLBACK_ACK_ROWCOUNT_MISMATCH`. | Atomic single `BEGIN IMMEDIATE` transaction transitions `CALLBACK_RECEIVED -> CALLBACK_VERIFIED -> ACKNOWLEDGED` (with `WHERE state='CALLBACK_VERIFIED' AND ack_id IS NULL`), and concurrent/subsequent callers return the exact persisted `ack_id` idempotently with only one `CALLBACK_ACKNOWLEDGED` terminal journal event. | `test_cb01_01` (6 OS processes), `test_cb01_02` (4 restarted OS processes), `test_cb01_03` (journal consistency), `test_cb01_04` (crash + 4-process concurrent recovery). |
| **CB-02** (Incomplete binding verification inside `acknowledge()`) | `acknowledge()` checked only `session_id` and `result_sha256`, relying on callers to invoke `readback_and_verify()` first. | Shared `_verify_callback_bindings()` enforces all 8 bindings unconditionally inside `acknowledge()`: `task_id`, `session_id`, `plan_sha256`, canonical `result_sha256`, 4-archive `archive_bundle_sha256`, `handoff.status == 'COMPLETE_MOCKED'`, `live_authorized == 0`, `dispatch_authorized == 0`. | `test_cb02_01` (archive bundle tamper), `test_cb02_02` (plan tamper), `test_cb02_03` (handoff status mutation), `test_cb02_04` (authorization flags). |

## 2. Offline Test Results (`18 / 18 PASS`, Exit Code `0`)

- `test_supervisor_callback_r01`: `10/10 PASS` (`1.096s`, exit code `0`)
- `test_supervisor_callback_r01_1`: `8/8 PASS` (`1.853s`, exit code `0`)
- Executed under verified pinned `offline_test_guard/sitecustomize.py` (`7a1c2b28fc82a4847d9f3b7aacdd417220d8126c672dc37521347a8b203ecab7`).

## 3. Remaining Blockers

1. Live Windows foreground verification of R01.2 (separate Owner authorization required).
2. Live external transport wiring for Supervisor callback readback (`PASS_LIVE` not yet tested).
