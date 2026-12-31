# AB84D Real Owner Permit Binding R01.1 — Remediation Evidence Package

- **Task ID**: `AB84D-REAL-OWNER-PERMIT-BINDING-R01-REMEDIATION-01`
- **Checkpoint**: `D3.6c3b`
- **Milestone**: `8 — Autonomous Supervisor`
- **Status**: **`PASS_ISOLATED`** (`ISOLATED_OFFLINE_REMEDIATION_ONLY`)
- **Real Foreground Verification Attempt Consumed**: **`0 / 1`** (not executed; stopped after isolated offline remediation)
- **Runtime R04**: **`IMMUTABLE`** (`230/230` manifest verified unchanged)
- **Original R01 Workspace & Evidence ZIP**: **`IMMUTABLE`** (`75/75` manifest and ZIP SHA-256 verified unchanged)

---

## 1. Remediated Findings

### FINDING 01 — Global Single-Use Enforcement (`GlobalAttemptRegistry`)
- **Root Cause in R01**: `owner_verification.db` was stored inside each `--run-dir`, so `UNIQUE(task_id)` only protected a single run directory.
- **R01.1 Contract** (`owner_verification_adapter.py`, `run_owner_foreground_verification.py`):
  - Dedicated host-local SQLite store `GlobalAttemptRegistry` (`--global-registry-db`, defaulting to `global_state/owner_verification_global_attempts.db` outside any `--run-dir`; runner rejects any `--global-registry-db` residing inside `--run-dir`).
  - Canonical DDL (`global_meta`, `global_attempts`, `global_journal`) verified on every transaction and readback; rejects schema/meta tampering and cross-mode (`SYNTHETIC_TEST` vs `PRODUCTION_VERIFICATION`) opening fail-closed.
  - `reserve_task()` executes `INSERT INTO global_attempts ...` inside `BEGIN IMMEDIATE` with `PRIMARY KEY (task_id)` and `PRAGMA synchronous=FULL` — guaranteeing at most one process across all run directories, concurrent OS processes, and restarts can ever reserve `task_id`.
  - State machine: `RESERVED -> ISSUED -> CONSUMED | REJECTED | EXPIRED | UNCERTAIN`. No delete or reset API exists.
  - Crash after global reservation leaves `RESERVED` (blocks any retry fail-closed); controlled `reconcile_uncertain()` transitions `RESERVED/ISSUED -> UNCERTAIN` permanently with zero retry and preserved journal/evidence.
  - **Scope Limitation**: Enforcement is host-local SQLite on a single Windows machine (cooperative OS boundary). Multi-machine protection is **not** claimed.

### FINDING 02 — Offline Guard Identity Verification (`offline_guard_verifier.py`)
- **Root Cause in R01**: `import sitecustomize` could silently accept a conflicting preloaded `sitecustomize` or missing/modified guard.
- **R01.1 Contract** (`offline_guard_verifier.py`, enforced at startup and `main()` of `run_owner_foreground_verification.py`):
  - Pins exact guard path (`offline_test_guard/sitecustomize.py`) and SHA-256 (`7a1c2b28fc82a4847d9f3b7aacdd417220d8126c672dc37521347a8b203ecab7`).
  - Rejects missing/symlink guard (`OFFLINE_GUARD_MISSING`) and hash mismatch (`OFFLINE_GUARD_HASH_MISMATCH`).
  - Rejects any conflicting preloaded `sys.modules['sitecustomize']` (`CONFLICTING_PRELOADED_SITECUSTOMIZE`).
  - Explicitly loads the pinned file via `importlib.util.spec_from_file_location` if not yet loaded.
  - Actively proves blocking before any side-effecting work:
    - External socket connect to RFC 5737 `203.0.113.1:443` raises `PermissionError('OFFLINE_GUARD_EXTERNAL_NETWORK')` inside Python's audit hook before any OS syscall.
    - `subprocess.Popen(['agentapi_guard_selfcheck.exe', '--version'])` raises `PermissionError('OFFLINE_GUARD_AGENTAPI')` before OS spawn.

---

## 2. Offline Test Results (70 / 70 PASS, 0 Skipped)

| Suite | Tests | Result | Exit Code | Raw Log |
|---|---|---|---|---|
| Admission Gate R03 + Registry R02 (`test_admission_gate_r03`) | `37/37` | **PASS** (`1.741s`) | `0` | `test_admission_gate_r03.log` |
| Owner Verification R01 (`test_owner_verification_r01`) | `20/20` | **PASS** (`1.497s`) | `0` | `test_owner_verification_r01.log` |
| R01.1 Adversarial Suite (`test_owner_verification_r01_1`) | `13/13` | **PASS** (`1.122s`) | `0` | `test_owner_verification_r01_1.log` |

- Finding 01 adversarial tests (`test_f01_01`–`test_f01_08`): same `run_dir`, different `run_dir`, 6 concurrent OS processes (`1` winner / `5` rejected), process restart, crash after global reservation, tampered `global_meta` / mode mismatch, permanent `UNCERTAIN` recovery, and runner rejection of `--global-registry-db` inside `--run-dir`.
- Finding 02 adversarial tests (`test_f02_01`–`test_f02_05`): pinned guard verification, missing guard, tampered guard hash, conflicting preloaded `sitecustomize`, and guard lacking active blocking.

---

## 3. Residual Limitations

1. **Single-Host Scope**: `GlobalAttemptRegistry` protects one machine via local SQLite; multi-machine coordination is not implemented or claimed.
2. **Non-Executable Only**: `OWNER_FOREGROUND_VERIFICATION_ONLY` receipts cannot authorize Controller/Worker execution or `LIVE_BOUNDED` permits.
3. **Cooperative OS Boundary**: No cryptographic host attestation; local SQLite and Win32 console checks operate within the cooperative same-user boundary.
4. **Foreground Verification Not Executed**: Stopped at `PASS_ISOLATED` after offline remediation; awaiting Master Supervisor audit.
