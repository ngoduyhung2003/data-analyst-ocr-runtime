# G2_B1_ADAPTER_R02 — Diff & Core Reuse Summary

## Classification
- Baseline file `baseline/BIntegrationSandbox.core.gs`: **0 bytes modified** (exact copy of pinned excerpt lines 1–246, SHA-256 `0fd9df013f6e8027be1af6851def334f3e38e91fdf6c071bc2767e24a82928ed`).
- New versioned candidate file `src/G2B1Adapter.gs`: **added** (no overwrite of any historical entrypoint).

## Function-level inventory

### Unchanged historical core (`baseline/BIntegrationSandbox.core.gs`)
| Function | Status | Role in R02 candidate |
|---|---|---|
| `daB2Step_` | UNCHANGED | Preserved verbatim for historical parity; **not** called by R02 adapter because it initializes `staged` before `verifiedSourceFor` and still journals `COMMIT_PENDING` on resolver throw (characterized in test `G05`). |
| `daB2Allowed_` | UNCHANGED, REUSED | Enforces HTTPS + domain allowlist on provider `FOUND` sources and discovery links. |
| `daB21Apply_` | UNCHANGED, REUSED | Executes durable `COMMIT_PENDING` apply & recovery under the shared lock with adapter-supplied `io` and `guarded` store. |
| `daB4Documents_` | UNCHANGED, REUSED | Bounded HTML discovery (directory + at most 1 same-domain article, `LINK_LABEL_ONLY` scope). |
| `daB1Queue_` | UNCHANGED, REUSED | Queue state machine (`claim`, `finish`, `step`, `deferAttempt`, lease/retry/exhaustion). |
| `daB1SheetStore_` | UNCHANGED | Preserved verbatim; replaced in R02 by `daG2B1ScanStore_` to provide fresh `scan_id` lookup, single `G:I` write with lossless `H` formula/value preservation, and readback verification. |

### New candidate functions (`src/G2B1Adapter.gs`)
- `daG2B1Step_`: Versioned step entrypoint (recovery-first -> provider readiness gate -> claim -> resolve outside lock -> pre-journal plan validation -> journal + `daB21Apply_`).
- `daG2B1ValidatePolicy_`, `daG2B1Readiness_`, `daG2B1ValidateOutcome_`: Fail-closed policy, lock-attestation, provider readiness, and typed outcome (`FOUND`/`NOT_FOUND`/`UNAVAILABLE`) validation.
- `daG2B1ScanStore_`, `daG2B1Admit_`, `daG2B1GuardedStore_`: Fresh `scan_id` lookup, producer-row contract validation without mutating malformed rows, bounded exhausted-row maintenance, lossless `H` formula/value preservation, readback check.
- `daG2B1EvidenceMap_`, `daG2B1StatusMap_`, `daG2B1EvidenceRows_`, `daG2B1EvidenceLookup_`: Header-by-name mapping, versioned `DISC1:<sha256>` identity, reuse/legacy-pattern/conflict rules.
- `daG2B1BuildPlan_`, `daG2B1ReceiptRow_`, `daG2B1ReceiptFind_`, `daG2B1Io_`: Pre-journal deterministic commit plan, canonical JSON `B1_DISCOVERY_COMMIT` v1 receipt envelope, Vietnam local calendar day captured once in intent, full 6-column lookup bound to durable intent.
- `daG2B1Sha256Hex_`, `daG2B1Canon_`, `daG2B1CanonUrl_`, `daG2B1VnDay_`, `daG2B1UnsafeCell_`: Pure-JS deterministic helpers (zero GAS globals, zero external dependencies).

## Minimal hook / behavior notes
- No modification to `BIntegrationSandbox.core.gs` was required.
- Pre-journal refusals are handled in `store.write` wrapper inside `daG2B1Step_`: when `daG2B1BuildPlan_` throws a deterministic refusal, the wrapper writes the existing transient status (`QUEUED` with `retryAt` or `FAILED` at `maxAttempts`) with `reason: COMMIT_PLAN_REFUSED:<code >`, writes zero journal/evidence/receipt, and `daG2B1Step_` reports the actual committed status (`actual.status`, distinct from `returnedByCore`).
- Provider `UNAVAILABLE` / throw clears `staged = null` before returning `{kind: 'transient'}` so `store.write` takes the direct non-journaled path (verified in `B03`–`B05` vs baseline `G05`).

## Targeted Correction R01 (`R02` → `R02_C01`, see `docs/r02_to_c01.patch`)
Three Supervisor-reproduced defects were fixed minimally in `src/G2B1Adapter.gs` without modifying `baseline/BIntegrationSandbox.core.gs`:
1. **DEFECT-01 (Recovery/Claim race)**: Added a recovery fence inside `store.rows()` during `daB1Queue_.claim()`'s critical section (`!claimedJob && !inFence`), before any mutation. If an interleaved `COMMIT_PENDING` row appears after the initial recovery check, `daB21Apply_` runs immediately under the already-held claim lock (0 nested locks, no new claim, pending intent never deleted).
2. **DEFECT-02 (Runtime budget enforcement)**: Captured `startedAt = deps.now()` and `deadline = startedAt + policy.runtimeBudgetMs` at step entry. Enforced `budgetExceeded()` before claim (after readiness and inside claim lock after recovery fence → `BUDGET_EXCEEDED`, 0 writes, 0 HTTP), before starting provider resolve, and before each HTTP `readPage` call (`RUNTIME_BUDGET_EXCEEDED` → clean transient finish, never abandoning `PROCESSING`). Commits already underway are never aborted mid-flight; lease validation and recovery remain intact.
3. **DEFECT-03 (IR provenance reference persistence)**: Bounded and sanitized `source.provenance.ref` (`1..160` chars, no control chars, no formula prefix), persisted it in `staged.provenanceRef`, `envelope.provenance`, and each `observations[*].provenanceRef` inside the durable canonical journal and `Research_Status.details` receipt for deterministic replay (no raw provider response or credentials logged).
