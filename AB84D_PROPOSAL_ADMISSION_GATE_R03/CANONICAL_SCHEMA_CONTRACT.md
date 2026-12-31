# CANONICAL SCHEMA CONTRACT — ADMISSION GATE R03 (`REG-07` CLOSURE)

**TASK_ID**: `AB84D-PROPOSAL-ADMISSION-GATE-R03` | **CHECKPOINT**: `D3.6c3b`

## 1. Two-Layer Structural Verification
Every `init`, `admit()`, `get_admission()`, and `recover_uncertain_admission()` verifies:
1. **Exact `PRAGMA table_info` Contract**: Exact ordered `(name, type, notnull, pk)` list for `admission_meta`, `admissions`, and `admission_journal` — rejecting missing or extra columns.
2. **Exact `PRAGMA index_list` & `PRAGMA foreign_key_list`**:
   - `admissions`: `UNIQUE(task_id)`, `UNIQUE(permit_id)`, `FOREIGN KEY (task_id) REFERENCES proposals(task_id)`.
   - `admission_journal`: `PRIMARY KEY(task_id)`, `UNIQUE(permit_id)`, `FOREIGN KEY (task_id) REFERENCES proposals(task_id)`.
3. **Canonical DDL SHA-256 Fingerprint**: Strips SQL comments (`--`, `/* */`), normalizes whitespace & `CREATE TABLE IF NOT EXISTS` -> `CREATE TABLE`, and compares `sha256` against pinned `EXPECTED_DDL_SHA256` for all 3 tables.
