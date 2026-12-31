# Schema v2.2 & Migration Contract — SupervisorCallbackAdapter R02.2

## 1. Schema Identity

- `schema_version`: `2.2`
- `domain`: `AB84D/SUPERVISOR_RESULT_CALLBACK/v2.2`
- Every connection verifies exact canonical DDL SHA-256 for all four tables:
  1. `callback_meta`
  2. `supervisor_callbacks`
  3. `callback_journal`
  4. `provenance_high_water_mark`

## 2. Changes from Schema v2.1 to v2.2

- **`supervisor_callbacks`** adds 4 canonical provenance columns (enforced non-null in `R04_LIVE_BOUNDED` via SQLite `CHECK` constraints):
  - `provenance_anchor_path TEXT`
  - `provenance_anchor_sha256 TEXT` (`length = 64`)
  - `provenance_db_uuid TEXT`
  - `handoff_seq INTEGER` (`handoff_seq > 0`)
- **`provenance_high_water_mark`** (new single-row table `id INTEGER PRIMARY KEY CHECK (id = 1)`):
  - `provenance_db_uuid TEXT NOT NULL`
  - `anchor_sha256 TEXT NOT NULL`
  - `max_handoff_seq INTEGER NOT NULL CHECK (max_handoff_seq > 0)`
  - `last_handoff_digest TEXT NOT NULL`
  - `updated_at TEXT NOT NULL`

## 3. Migration Policy (Fail-Closed)

- Silent or automatic in-place migration from schema `1.0`, `2.0`, or `2.1` is **explicitly forbidden**.
- Opening any existing database with `callback_meta.schema_version IN ('1.0', '2.0', '2.1')` immediately raises `CallbackDatabaseError('CALLBACK_SILENT_MIGRATION_FORBIDDEN')` without mutating the database.
- Schema v2.2 databases must be initialized fresh in an isolated database path.

## 4. Transaction & Crash-Recovery Guarantees

- `submit_r04_live_callback()`: single `BEGIN IMMEDIATE` transaction after read-only verification of `authority.db`, 4 archive files, and `provenance.db` (via pinned Anchor) + HWM pre-check.
- `acknowledge()`: single `BEGIN IMMEDIATE` transaction performing full re-verification of `authority.db`, 4 archives, `provenance.db`, 3-way Permit ID consistency, HWM check, state transition to `ACKNOWLEDGED`, and atomic `provenance_high_water_mark` advancement.
- Concurrent callers racing on `acknowledge()` serialize via SQLite `BEGIN IMMEDIATE` and return the exact same `ack_id` with exactly 1 `CALLBACK_ACKNOWLEDGED` and 1 `PROVENANCE_HWM_ADVANCED` journal event.
- Crash before persist, during persist, after persist, or before ACK never duplicates `ack_id`, never advances HWM prematurely, and never re-executes any Worker.
