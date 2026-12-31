# AB84D — Read-Only Runtime R05.3 Projection Adapter Prototype R01

**TASK_ID:** `AB84D-R053-READONLY-PROJECTION-ADAPTER-R01`  
**CHECKPOINT:** Runtime R05.3 (`962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745`) / Registry revision 1 (`22db911137174123d455aefaf06fd216498d0951`) / Schema v2 Design Baseline  
**MODE:** `ISOLATED IMPLEMENTATION + PYTHON TESTING` (`READ_ONLY EVIDENCE ACCESS`, `LIVE_AUTHORIZATION: DISABLED`)

---

## 1. Architecture & Isolation Boundary

```
[Read-Only Local Evidence]                 [Out-of-Band Isolated Prototype]          [Output DTO ONLY]
  - Original Ledger (attempts.db, RO)  \
  - Diagnostic Journal (RO, optional)   \
  - Overlay DB (recovery-overlay.db, RO)  --> RuntimeR053RecoveryProjectionAdapter --> RecoveryRecordProjectionResult
  - Inspector JSON (RO, optional)       /       (uses registry_schema_v2.py             (validated Schema v2
  - GitHub Readback Snapshot JSON (RO) /         validation & hashing ONLY;              RECOVERY_METADATA_RECORD;
  - Canonical Provenance V3 (RO, opt.)/          ZERO CAS writer / network)              authority_granted=False)
```

### Mandatory Non-Goals & Safety Boundaries
- Lives strictly **outside** frozen Runtime R05.3 (`D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_3`).
- Does **NOT** import or invoke `PersistentRegistryV2`, `append_v2_record`, `GitHubFileTransport`, GitHub HTTP/HTTPS APIs, Runtime R05.3 operational launchers, Operational Queue publishers, AgentAPI, or Owner Permit issuance.
- Enforces `sys.dont_write_bytecode = True` around dynamic read-only loads so `__pycache__` is never created inside frozen R05.3 or Schema Design R01 directories.
- Every SQLite database is opened strictly via `sqlite3.connect("file:<path>?mode=ro", uri=True)` followed immediately by `PRAGMA query_only = ON;` and `PRAGMA integrity_check;`, queried exclusively through **explicit column allowlists** (never `SELECT *`), and closed in a `finally:` block.

---

## 2. Public Interface Summary (`runtime_r053_projection_adapter.py`)

### Dataclasses
- **`LocalRecoveryEvidenceInputs`**: Frozen container of local read-only file paths (`github_readback_snapshot_json`, optional `original_ledger_db`, `diagnostic_journal_db`, `overlay_db`, `inspector_report_json`, optional `provenance_anchor_json` + `expected_provenance_anchor_sha256` + `expected_canonical_provenance_db`, optional `expected_comment_author_id`).
- **`RecoveryRecordProjectionResult`**: Frozen non-executable output carrying `record` (validated Schema v2 `RECOVERY_METADATA_RECORD`), `record_id`, `payload_sha256`, `source_digests`, `reconciliation_report`, `duplicate_status`, and `authority_granted = False`.

### Methods on `RuntimeR053RecoveryProjectionAdapter`
1. `verify_r053_manifest_pin()` — Read-only SHA-256 verification of frozen Runtime R05.3 `SHA256SUMS.txt`.
2. `read_original_ledger(db_path)` — Strict allowlist read (`task, issue_id, body_hash, state, comment_id`) preserving 64-hex `body_hash`.
3. `read_diagnostic_journal(db_path)` — Strict allowlist read of `events` validating 32-hex `run`, GitHub `request_id` pattern, and identity consistency.
4. `read_overlay_db(db_path)` — Strict allowlist read of `snapshots` & `decisions` with SHA-256 payload verification.
5. `read_inspector_report(json_path)` — Strict allowlist extraction of Inspector JSON metadata.
6. `read_github_readback_snapshot(json_path, expected_body_hash, expected_author_id)` — Supports both Inspector readback format and Overlay snapshot format; hashes raw comment body in memory only for equality checking and **never** exports raw bodies.
7. `read_canonical_provenance_readonly(...)` — Optional read-only correlation invoking frozen R05.3 `provenance_store_v3.read_provenance_readonly()`.
8. `project_recovery_record(...)` — Reconciles all supplied evidence identities, applies conservative fail-closed classification (`POST_OUTCOME_UNRESOLVED`, `COMMENT_PRESENT_REQUIRES_CONTENT_AND_AUTHOR_MATCH`, `POST_OUTCOME_CONFIRMED_READBACK`, or `REMOTE_IDENTITY_MISMATCH` / `QUARANTINE_IDENTITY_MISMATCH`), checks optional read-only `existing_records` for duplicates/conflicts/`supersedes_record_id`, validates through `registry_schema_v2.py`, and verifies output secret hygiene and `authority_granted=False`.

---

## 3. Secret Hygiene Strategy
- **Explicit SQLite column allowlists** replace broad substring redaction (fixing `recovery_inspector.py`'s over-redaction of `attempts.body_hash` while still never selecting raw body or credential columns).
- **Recursive secret scanner** rejects PAT tokens (`github_pat_*`, `ghp_*`), `Bearer` tokens, private key headers, and forbidden key tokens (`pat`, `token`, `secret`, `nonce`, `permit`, `authorization`, `password`, `credential`) across both inputs and emitted DTOs/reports.
- **Raw GitHub comment bodies** are hashed in memory only for authoritative readback comparison and immediately discarded; only 64-hex `attempt_body_sha256` enters the DTO.

---

## 4. Synthetic vs Real Evidence Classification (Host Preflight Truth)

| Evidence Source | Real Host Availability | Status in R01 Prototype Verification |
|---|---|---|
| Original Ledger (`C:\Users\Asus-FPT\AppData\Local\AB84D\standalone-result-publisher-r01\attempts.db`) | **PRESENT** (`12,288` bytes, `d487f42d...`) | Verified **REAL read-only readback** (byte-unchanged before/after) |
| Canonical Provenance V3 (`D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\provenance.db` + Anchor) | **PRESENT** (`65,536` bytes, `7c6c6d45...`, Anchor `4cbbcf36...`) | Verified **REAL read-only correlation** via R05.3 `read_provenance_readonly()` |
| Overlay DB (`recovery-overlay.db`) & GitHub Issue #6 Readback (`github_issue6_readback_2026-12-29.json`) | **PRESENT inside immutable ZIPs** (`AB84D_PUBLICATION_RECOVERY_OVERLAY_R01.zip`, `AB84D_RECOVERY_INSPECTOR_R01.zip`) | Verified **REAL evidence readback** via read-only temp extraction (original ZIPs untouched) |
| Publisher Diagnostic Journal (`publisher-diagnostics-v1.db`) | **ABSENT on host** (Issue #6 attempt predated diagnostic journal patch) | Tested via **SYNTHETIC fixture only** |
| Pre-generated Recovery Inspector JSON output | **ABSENT on host** | Tested via **SYNTHETIC fixture only** |
| Confirmed Comment Readback (`POST_OUTCOME_CONFIRMED_READBACK`) | **NOT APPLICABLE to Issue #6** (0 visible comments) | Tested via **SYNTHETIC fixture only** |

---

## 5. Known Limitations & Unresolved Blockers
1. Real `publisher-diagnostics-v1.db` and real pre-generated Inspector JSON output do not exist on disk for the historical Issue #6 attempt; those reader paths are verified via isolated synthetic fixtures only (**status: PARTIAL**).
2. Prototype emits validated DTOs in memory only; no Registry CAS transport, GitHub connector integration, or persistent publication is wired (by design).
3. Does not resolve the historical Issue #6 `POST_OUTCOME_UNRESOLVED` state; `HOLD_NO_POST` does **not** prove the historical POST never occurred.
4. Runtime R05.3 integration, Owner approval for Schema v2 migration, and production readiness are **not** claimed.
