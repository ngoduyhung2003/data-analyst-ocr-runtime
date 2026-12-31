# Provenance Store V3 — Schema, Transaction & State Transition Contract

## 1. Schema v3.0 (`provenance.db`)
- `provenance_meta`: `id=1`, `schema_version='3.0'`, `domain='AB84D/CANONICAL_PROVENANCE_STORE/v3'`, `provenance_db_uuid`, `canonical_db_path`, `repository_id=1507366094`, `initialized_at`.
- `proposals`: `id` (PK), `task_id` (`UNIQUE`), `repository_id=1507366094`, `(repository_id, issue_id)` (`UNIQUE`), `state IN ('RESERVED','ADMITTED','HALTED')`.
- `admissions`: `id` (PK), `proposal_id` (`UNIQUE`, FK `proposals(id)`), `task_id` (`UNIQUE`), `permit_id` (`UNIQUE`), `state IN ('ADMITTED','HANDOFF_RESERVED','HALTED','UNCERTAIN')`.
- `handoff_sessions`: `id` (PK, monotonic `handoff_seq`), `admission_id` (`UNIQUE`, FK `admissions(id)`), `task_id` (`UNIQUE`), `session_id` (`UNIQUE`), `permit_id` (`UNIQUE`), `execution_mode IN ('SANDBOX_MOCKED','R04_LIVE_BOUNDED')`, `plan_sha256`, `candidate_sha256`, `authority_db_uuid`, `state IN ('HANDOFF_RESERVED','EXECUTING','COMPLETE','HALTED','UNCERTAIN')`.
- `provenance_journal`: append-only audit trail.

## 2. Transaction Boundaries (No False Distributed-Transaction Claims)
- **T1 (`register_proposal`)**: `BEGIN IMMEDIATE` → `INSERT proposals ('RESERVED')` → `COMMIT`.
- **T2 (`record_admission`)**: `BEGIN IMMEDIATE` → verify proposal + `INSERT admissions ('ADMITTED')` + `UPDATE proposals ('ADMITTED')` → `COMMIT`.
- **T3 (`reserve_handoff`)**: `BEGIN IMMEDIATE` → verify admission + `permit_id` equality + `INSERT handoff_sessions ('HANDOFF_RESERVED')` + `UPDATE admissions ('HANDOFF_RESERVED')` → `COMMIT`.
- **T4 (`mark_executing`)**: `BEGIN IMMEDIATE` → `UPDATE handoff_sessions ('EXECUTING')` → `COMMIT`.
- **T6 (`reconcile_from_r04_authority`)**: Read-only `mode=ro` + `query_only=ON` read of R04 `authority.db` → `BEGIN IMMEDIATE` on `provenance.db` → idempotent `COMPLETE` or terminal `HALTED`/`UNCERTAIN` (zero Worker re-execution).
- **Read-Only Supervisor (`read_provenance_readonly`)**: `mode=ro` + `PRAGMA query_only=ON` + single `BEGIN DEFERRED` snapshot + verify `PRAGMA journal_mode == 'wal'` + verify `provenance_meta` & DDL SHA-256 + verify Permit equality.

## 3. State Transition Matrix
| Entity | From | To | Terminal? |
|---|---|---|---|
| `proposals` | `RESERVED` | `ADMITTED`, `HALTED` | `HALTED` |
| `admissions` | `ADMITTED` | `HANDOFF_RESERVED`, `HALTED`, `UNCERTAIN` | `HALTED`, `UNCERTAIN` |
| `handoff_sessions` | `HANDOFF_RESERVED` | `EXECUTING`, `COMPLETE` (reconcile), `HALTED`, `UNCERTAIN` | `COMPLETE`, `HALTED`, `UNCERTAIN` |
| `handoff_sessions` | `EXECUTING` | `COMPLETE`, `HALTED`, `UNCERTAIN` | `COMPLETE`, `HALTED`, `UNCERTAIN` |
