# AB84D Real Owner Permit Binding R01 — Preflight Evidence Package

- **Task ID**: `AB84D-REAL-OWNER-PERMIT-BINDING-R01`
- **Checkpoint**: `D3.6c3b`
- **Milestone**: `8 — Autonomous Supervisor`
- **Preflight Status**: **`READY_FOR_OWNER_FOREGROUND_VERIFICATION`**
- **Real Foreground Attempt Consumed**: **`0 / 1`** (not yet executed; awaiting Supervisor preflight review)
- **Runtime R04**: **`IMMUTABLE`** (`230/230` manifest verified unchanged; isolated `r04_runtime/` copy used read-only)
- **Operational Authority / Execution**: **`DISABLED`** (`LIVE_AUTHORIZATION=DISABLED`, `executable=False`, `live_authorized=False`, `dispatch_authorized=False`)

---

## 1. R04 Contract Compatibility Inspection (Phase A)

| R04 Symbol | File | Reused? | Assessment |
|---|---|---|---|
| `verify_windows_foreground_owner_console()` | `r04_runtime/owner_permit_issuer.py:209` | **YES (read-only)** | Checks forbidden consent env vars, Windows TTY (`stdin`/`stdout`), Win32 `GetConsoleMode`, `ProcessIdToSessionId > 0`, `GetConsoleWindow() == GetForegroundWindow()`, and `GetUserNameW` case-insensitive match against pinned `expected_owner_account`. Issues no permit and writes no DB state. |
| `issue_independent_live_permit()` | `r04_runtime/owner_permit_issuer.py:276` | **NO (FORBIDDEN)** | Mints `LIVE_BOUNDED` permit, seals into `IndependentAnchor`, activates `AuthorityStore`. Never imported or called. |
| `OperationalAuthorityBundle` / `record_owner_console_consent_issuance()` | `r04_runtime/operational_authority.py` | **NO (tested as negative gate)** | Protected by internal `_OWNER_CONSOLE_CAPABILITY` and `anchor.consent_issuances` seal lookup. Adversarial tests `test_16` and `test_17` prove verification-only receipts cannot be promoted even with field substitution. |
| `IndependentAnchor` | `r04_runtime/unified_live_candidate.py:522` | **NO (isolated)** | Operational anchor is never opened or written; verification receipts live exclusively in a dedicated `owner_verification.db` (`VerificationStore`). |
| `build_live_bounded_challenge()` / `verify_live_bounded_consent()` | `r04_runtime/unified_live_candidate.py:654,716` | **NO (domain-separated)** | Replaced by dedicated `OWNER_FOREGROUND_VERIFICATION_ONLY` challenge/response contract so no challenge or receipt is accepted by R04 as `LIVE_BOUNDED` authority. |

---

## 2. Trust Boundary, Domain Separation & Authoritative Binding

- **Consent Type**: `OWNER_FOREGROUND_VERIFICATION_ONLY`
- **Domain Separator**: `AB84D/OWNER_FOREGROUND_VERIFICATION_ONLY/v1`
- **Authoritative Binding Source (`AuthoritativeBindingSource`)**:
  - Reads proposal fields (`proposal_repository_id=1507366094`, `issue_id`, `issue_number`, `task_id`, `payload_sha256`, `canonical_digest`, `proposal_expires_at`) directly from `ProposalRegistry.get_by_task_id()` (REG-04 validated transactional read path). Rejects historical `RES-AB-DOT-ORCH07` / Issue `7189786023` and operational repo `1476547815`.
  - Reads Controller session fields (`session_id`, `plan_sha256`, `candidate_sha256`, `authority_db_uuid`) directly from R04 `authority.db` (`meta.record`) in read-only SQLite URI mode (`file:...?mode=ro`), requiring `status == 'READY_NO_DISPATCH'`, `permit is None`, `active_reservation is None`.
  - **Never trusts caller-supplied identity fields, booleans, or permit strings.**
- **Mode Separation (`VerificationStore`)**:
  - `PRODUCTION_VERIFICATION`: Rejects injected `clock`, `foreground_checker`, or `_fault` (`PRODUCTION_INJECTION_FORBIDDEN`), enforces `SystemUtcClock` + pinned `expected_owner_account` + real `verify_windows_foreground_owner_console()`, stamps `verification_source = 'WINDOWS_FOREGROUND_CONSOLE'`.
  - `SYNTHETIC_TEST`: Used only in offline tests; stamps `verification_source = 'SYNTHETIC_TEST_FOREGROUND'` and is rejected by `independent_readback(..., require_real_foreground=True)` (`RECEIPT_NOT_REAL_FOREGROUND`) and by `VerificationStore(mode=PRODUCTION_VERIFICATION)` (`META_MISMATCH`).
- **Non-Executable Scope (Immutable on Every Receipt)**:
  `executable=False`, `live_authorized=False`, `dispatch_authorized=False`, `operational_authority=False`, `controller_execution=False`, `worker_execution=False`, `accepted_by_r04_as_authority=False`, `cryptographic_host_attestation=False`.
- **Durability & Crash Recovery**:
  - Strict canonical DDL + `verify_meta` verification on every transaction and readback.
  - `ISSUED -> CONSUMING` (`cur.rowcount == 1`, journal `CONSUME_RESERVED`) -> `CONSUMED` (`cur.rowcount == 1`).
  - Crash after reservation leaves `CONSUMING`; `reconcile_uncertain()` transitions `CONSUMING -> UNCERTAIN` with zero receipt and zero retry.

---

## 3. Offline Test Results (All Offline Guard Enforced)

| Suite | Tests | Result | Exit Code | Raw Log |
|---|---|---|---|---|
| Preserved Admission Gate R03 + Registry R02 (`test_admission_gate_r03`) | `37/37` | **PASS** (`1.683s`) | `0` | `test_admission_gate_r03.log` |
| Owner Verification R01 + 18 Adversarial Cases (`test_owner_verification_r01`) | `20/20` | **PASS** (`1.466s`) | `0` | `test_owner_verification_r01.log` |

All 18 required adversarial cases (`test_01`–`test_18`) plus happy path (`test_00`) and production injection + runner artifact preparation (`test_00b`) passed with `0` real Owner interactions, `0` GitHub calls, `0` AgentAPI dispatches, and `0` Controller/Worker executions.

---

## 4. Exact Windows Foreground Verification Command (Phase E — DO NOT RUN UNTIL SUPERVISOR APPROVES)

Run **once** in a native interactive foreground Windows PowerShell window (not an Agent-controlled non-TTY terminal):

```powershell
$env:PYTHONDONTWRITEBYTECODE="1"
python -B "D:\AI-SYSTEM\AB84D_REAL_OWNER_PERMIT_BINDING_R01\run_owner_foreground_verification.py" `
  --expected-owner-account "Asus-FPT" `
  --run-dir "D:\AI-SYSTEM\AB84D_REAL_OWNER_PERMIT_BINDING_R01_RUN01" `
  --task-id "SYNTH-OWNER-VERIFY-R01-001" `
  --challenge-ttl-seconds 120
```

- **No PAT, password, or administrator privileges** are requested or accepted.
- **Expected Owner Interaction**:
  1. Keep the PowerShell window focused (foreground).
  2. Inspect the displayed `Consent Type`, `Scope`, `Task ID`, `Payload SHA-256`, `Canonical Digest`, `Session ID`, `Plan SHA-256`, `Candidate SHA-256`, and `Binding SHA-256`.
  3. Type the exact printed phrase (`I CONFIRM VERIFICATION ONLY SYNTH-OWNER-VERIFY-R01-001 CHALLENGE <12-HEX> NO EXECUTION`) and press Enter within 120 seconds.
- **Expected Durable Receipt Fields (`VERIFICATION_RESULT.json`)**:
  `receipt_schema_version`, `consent_type`, `domain`, `consent_id`, `challenge_id`, `binding` (all 11 bound fields), `binding_sha256`, `verification_source` (`WINDOWS_FOREGROUND_CONSOLE`), `owner_account_sha256`, `console_session_id`, `verified_at`, `receipt_expires_at`, `scope` (all 6 flags `false`), `cryptographic_host_attestation: false`, `accepted_by_r04_as_authority: false`, `receipt_sha256`, plus `independent_readback.readback_ok: true` and `authority_store_post_check: {status: "READY_NO_DISPATCH", permit: null, active_reservation: null}`.

---

## 5. Attempt-Consumption Boundary & Stop Conditions

- **Pre-attempt check**: `foreground_precheck()` runs *before* `--run-dir` is created or `issue_challenge()` commits. Non-TTY, unfocused window (after 15s grace), or wrong Windows account exits non-zero without consuming the attempt.
- **Consumption boundary**: Once `issue_challenge()` commits the `UNIQUE(task_id)` row in `owner_verification.db`, the single authorized attempt is **permanently consumed**.
- **Stop conditions (Zero Retry)**: If the response mismatches, the challenge expires, foreground re-verification fails, console session changes, binding drifts, or a crash occurs after reservation, preserve `--run-dir` evidence and **STOP**. Never delete `--run-dir`, never regenerate the challenge, and never retry.

---

## 6. Residual Limitations

1. **Not an Executable Permit**: This verification-only receipt does **not** constitute a real executable `LIVE_BOUNDED` Owner Permit and cannot authorize Controller or Worker execution.
2. **No Cryptographic Host Attestation**: Foreground verification relies on cooperative Win32 APIs (`GetConsoleWindow`, `GetForegroundWindow`, `ProcessIdToSessionId`, `GetUserNameW`) and local SQLite (`same-user OS code` / raw DB tampering is out of scope, matching R04's documented cooperative boundary).
3. **Not Yet Executed**: The single authorized Windows foreground verification attempt has **not** been consumed yet; awaiting Master Supervisor preflight sign-off.
4. **Supervisor Callback**: Not implemented in this milestone.
