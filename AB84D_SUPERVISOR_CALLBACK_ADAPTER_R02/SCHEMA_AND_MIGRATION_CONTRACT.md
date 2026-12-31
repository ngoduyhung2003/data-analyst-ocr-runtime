# Schema v2.0 & Migration Contract — SupervisorCallbackAdapter R02

## 1. Schema v2.0 Identity
- `callback_meta`: `id=1`, `schema_version='2.0'`, `domain='AB84D/SUPERVISOR_RESULT_CALLBACK/v2'`.
- Canonical DDL SHA-256 verified on every transaction and every read-only `mode=ro` readback for all three tables (`callback_meta`, `supervisor_callbacks`, `callback_journal`).

## 2. Mode-Separated SQLite Constraints (`supervisor_callbacks`)
- `task_id TEXT NOT NULL UNIQUE`, `session_id TEXT NOT NULL UNIQUE` (global uniqueness prevents both same-mode duplicates and cross-mode replay).
- `execution_mode IN ('SANDBOX_MOCKED', 'R04_LIVE_BOUNDED')`.
- `terminal_state`:
  - `execution_mode = 'SANDBOX_MOCKED'` → `terminal_state = 'COMPLETE_MOCKED'`, `live_authorized = 0`, `dispatch_authorized = 0`.
  - `execution_mode = 'R04_LIVE_BOUNDED'` → `terminal_state = 'COMPLETE'`, `candidate_sha256` non-null 64-hex, `live_authorized IN (0, 1)`, `dispatch_authorized IN (0, 1)` (runtime verification requires exact equality with authoritative `authority.db` read-only readback).

## 3. Migration Contract (Zero Silent Migration)
1. **Never modify existing R01.1 (v1.0) databases**: If `SupervisorCallbackAdapter` R02 opens a database where `callback_meta.schema_version = '1.0'`, it fails closed immediately with `CallbackDatabaseError('CALLBACK_V1_SILENT_MIGRATION_FORBIDDEN')`.
2. **Historical Retention**: All existing R01.1 databases and Evidence ZIPs remain immutable in their original v1.0 format.
3. **Fresh v2.0 Databases Only**: New `SANDBOX_MOCKED` and `R04_LIVE_BOUNDED` runs initialize fresh v2.0 SQLite files. Historical v1.0 records are never mutated or promoted to `R04_LIVE_BOUNDED`.
