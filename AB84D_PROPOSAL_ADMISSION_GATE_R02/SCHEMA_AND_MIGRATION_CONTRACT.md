# DATABASE SCHEMA & MIGRATION CONTRACT — ADMISSION GATE R02

**TASK_ID**: `AB84D-PROPOSAL-ADMISSION-GATE-R02` | **CHECKPOINT**: `D3.6c3b`

## 1. Schema (`ADMISSION_SCHEMA_VERSION = "2.0"`)
- `registry_meta(id PRIMARY KEY CHECK(id=1), schema_version='1.0', repository_id=1507366094)`
- `admission_meta(id PRIMARY KEY CHECK(id=1), admission_schema_version='2.0', repository_id=1507366094)`
- `proposals(...)` (unchanged from Registry R02.1)
- `admissions(...)`:
  - Exact required 15 columns
  - `UNIQUE(task_id)` and `UNIQUE(permit_id)`
  - `FOREIGN KEY (task_id) REFERENCES proposals(task_id)`
  - `CHECK (status IN ('ADMITTED_NON_EXECUTABLE_CANDIDATE', 'ADMISSION_UNCERTAIN_HALTED'))`
  - `CHECK (live_authorized = 0)` and `CHECK (dispatch_authorized = 0)`
- `admission_journal(task_id PRIMARY KEY, permit_id UNIQUE, authorization_origin, binding_digest, state CHECK(IN ('PENDING_ADMISSION', 'COMMITTED', 'UNCERTAIN_HALTED')), recorded_at, FOREIGN KEY(task_id) REFERENCES proposals(task_id))`

## 2. Migration & Fail-Closed Compatibility Policy
- No silent in-place migration from R01 (`1.0` without `admission_meta` / `admission_journal`) to R02 (`2.0`). Opening an R01 or tampered DB fails closed with `ADMISSION_META_MISSING` / `ADMISSION_META_MISMATCH` / `ADMISSION_SCHEMA_TAMPERED`.
- Schema integrity is verified inside `BEGIN IMMEDIATE`/`BEGIN` on every initialization, `admit()`, `get_admission()`, and `recover_uncertain_admission()`.

## 3. Controlled Uncertain-State Recovery (`REG-06`)
- Unrestricted `mark_uncertain_halted()` is removed.
- `admit()` records durable `PENDING_ADMISSION` in `admission_journal` before finalizing `admissions`.
- If a crash occurs between Phase 1 and Phase 2, any retry of `admit()` fails closed (`ADMISSION_UNCERTAIN_NO_RETRY`).
- `recover_uncertain_admission(task_id)` requires a genuine `PENDING_ADMISSION` journal row with no `admissions` row; it atomically transitions the task to `ADMISSION_UNCERTAIN_HALTED` (`live_authorized=False`, `dispatch_authorized=False`, `executable=False`) for manual Operator/Supervisor reconciliation.
