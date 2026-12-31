# G2_B1_ADAPTER_R02 — Rollback & Data Reconciliation Guide

Code rollback and data reconciliation are strictly separate. Never perform destructive sheet resets or delete `COMMIT_PENDING` rows to resume the queue.

## 1. Code Rollback (Zero Impact on Historical Core)
Because `baseline/BIntegrationSandbox.core.gs` is completely untouched and `src/G2B1Adapter.gs` is a standalone versioned file with no triggers or global side effects:
1. Stop invoking `daG2B1Step_` (no trigger should be bound in SANDBOX/offline anyway).
2. Remove `G2B1Adapter.gs` (and any thin SANDBOX wrapper calling it) from the Apps Script project.
3. Verify `BIntegrationSandbox.core.gs` SHA-256 remains `0fd9df013f6e8027be1af6851def334f3e38e91fdf6c071bc2767e24a82928ed`.
4. All historical entrypoints (`daB1Queue_`, `daB2Step_`, `daB21Apply_`, `daB4Documents_`, `daB2Allowed_`, `daB1SheetStore_`) remain intact.

## 2. Data Reconciliation (If `COMMIT_PENDING` or `RECOVERY_BLOCKED` Exists)
Before rolling back code or touching any row:
1. **Backup first**: Export read-only snapshots of `Market_Scan`, `Finance_Evidence`, and `Research_Status` with SHA-256 hashes.
2. **Inspect durable intent**: Read `details_json.commit` on the `COMMIT_PENDING` row (`job.id`, `job.leaseId`, `links`, `receipt`, `status`).
3. **Check downstream sheets by exact identity**:
   - In `Finance_Evidence`: verify each `item.evidence_id` / `(symbol, report_url)`. Never overwrite or downgrade `VERIFIED` rows.
   - In `Research_Status`: search by exact `type='B1_DISCOVERY_COMMIT'`, `version=1`, `jobId`, `leaseId`.
4. **Resolve conflict under Owner approval**:
   - If the failure was transient/operational (no data conflict), run `daG2B1Step_` once to let `daB21Apply_` complete idempotently (0 HTTP calls).
   - If `RECOVERY_BLOCKED` was caused by duplicate/corrupted rows, reconcile the specific conflicting row(s) with Owner approval, re-verify readback, and only then re-run recovery.
5. **Never** clear `details_json.commit` blindly or reset `Market_Scan` / `Finance_Evidence` / `Research_Status`.
