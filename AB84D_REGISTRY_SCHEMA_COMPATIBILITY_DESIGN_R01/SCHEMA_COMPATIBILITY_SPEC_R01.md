# AB84D — REGISTRY SCHEMA COMPATIBILITY SPECIFICATION R01

**Project:** AI AGENT BRIDGE  
**Checkpoint:** Runtime R05.3 (`962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745`) / Registry revision 1 (`22db911137174123d455aefaf06fd216498d0951`)  
**Milestone:** 8 — PARTIAL  
**Mode:** ISOLATED DESIGN AND TESTING (No GitHub writes, no Registry publication, no Runtime R05.3 / Original Ledger / Operational Queue modification, no LIVE or dispatch)

---

## 1. Verified Historical Inputs & Cryptographic Provenance

All four input archives were verified read-only in place without modification:

| Input | Bytes | SHA-256 | Additional Verification |
|---|---:|---|---|
| `AB84D_REGISTRY_COMMIT_INPUTS_R01.zip` | 2,096 | `c0d5bf27d852c8a426b28ab053a9e4eb42da7f1c7c4d5b2ef676e47891a825e8` | Exact match to Owner-verified pin; CRC OK; `PROVENANCE_AND_HASH_MANIFEST.json` 2/2 exact match |
| `AB84D_PERSISTENT_REGISTRY_BRIDGE_R01.zip` | 6,721 | `aeada8dfe98dabc541889b32b19286aea992fbf9c9f500efc707385339c5f7ab` | CRC OK; `SHA256SUMS.txt` 4/4 match |
| `AB84D_PUBLICATION_RECOVERY_OVERLAY_R01.zip` | 6,762 | `8972de644751c94ee7c21df44ddf50ec5fec6da0739e88d983fd74e93108cc65` | CRC OK; `SHA256SUMS.txt` 8/8 match |
| `AB84D_RECOVERY_INSPECTOR_R01.zip` | 29,686 | `4cf9f400fa2911659031c8d6115af7eb07aa15a61040d88765e710ef07d44643` | CRC OK; `SHA256SUMS.txt` 10/11 match (`collect_evidence.py` absent; 3 inspector files unlisted — carried over from diagnostic patch manifest) |

### Historical Registry Snapshots (`ngoduyhung2003/ai-agent-bridge-proposals`, `recovery/registry-r01.json`)

| Snapshot | Git Commit SHA-1 | Raw Bytes | Line Ending | Recomputed Raw SHA-256 | Recomputed Git Blob SHA-1 | Manifest Match |
|---|---|---:|---|---|---|---|
| **Revision 0** | `412e8633fa1bf7ec12c0e0f1f907860333fb7c56` | 134 | LF (`\n`) | `da2c998f82a827f5d3df64738a9ebe78064d89b9318631302b6a0ef1baf3eefe` | `cfe192ebfbfcfc1469cdb493739bb88cd034a7ce` | **EXACT MATCH** |
| **Revision 1** | `22db911137174123d455aefaf06fd216498d0951` | 389 | LF (`\n`) | `c4a819762c46deac90a0b76b4673b0530e8cf47364f3ceea13c30672dce5d5f4` | `4a9b31dca3ac2bb9a4b55bf09740657e1607c995` | **EXACT MATCH** |

### Exact Revision 0 → Revision 1 Diff

- Top-level unchanged: `schema_version = 1`, `scope = "AB84D_RECOVERY_METADATA_ONLY"`, `hash_contract = "SHA256_UTF8_CANONICAL_JSON_V1"`.
- `revision`: `0` → `1`.
- `records`: `[]` → `[records[0]]` (+255 raw bytes):
  ```json
  {"classification":"SYNTHETIC_PERSISTENCE_TEST","dispatch_authorized":false,"live_authorized":false,"record_id":"AB84D-PERSISTENT-REGISTRY-AUTOMATION-R01","synthetic":true,"payload_sha256":"4f51a3f575ae7c076f21d0575ce0971844d2c8b364d7c27cc5cd387a1db0f611"}
  ```
- **Verified `payload_sha256` formula:**
  ```
  SHA-256(UTF-8(canonical_json({
    "classification": "SYNTHETIC_PERSISTENCE_TEST",
    "dispatch_authorized": false,
    "live_authorized": false,
    "record_id": "AB84D-PERSISTENT-REGISTRY-AUTOMATION-R01",
    "synthetic": true
  }))) == "4f51a3f575ae7c076f21d0575ce0971844d2c8b364d7c27cc5cd387a1db0f611"
  ```
- **Critical Byte-Order Finding:** Inside published `records[0]`, `"payload_sha256"` appears **last** (after `"synthetic"`), NOT in alphabetical order (`p < r < s`). Any naive `json.dumps(doc, sort_keys=True)` mutates `records[0]`'s raw bytes and alters Revision 1's SHA-256 from `c4a81976...` to `3d9e41f1...`.

---

## 2. Three-Way Schema Conflict Analysis

| Aspect | Published Revision 1 (`22db9111...`) | Bridge R01 (`registry_core.py`) | Real Unresolved-POST Evidence (Overlay + Inspector R01) |
|---|---|---|---|
| **Top-level keys** | `hash_contract`, `records`, `revision`, `schema_version=1`, `scope` | Same 5 keys (`schema_version=1`) | Local SQLite (`recovery-overlay.db`) / read-only JSON (`recovery_inspector.py`) |
| **`record_id`** | Symbolic string `"AB84D-PERSISTENT-REGISTRY-AUTOMATION-R01"` | Mandatory 64-hex `SHA-256(canon({source_repo_id, issue_number, comment_id, task_id}))` | `decision_id` (64-hex) + `snapshot_id` (`SOURCE:<sha256>`) |
| **Source identity fields** | Absent (synthetic test has no GitHub issue/comment) | All 4 required AND truthy (`all(identity.values())`) | `repository_id=1507366094`, `issue_number=6`, `issue_id=7331443270`, `task="AB84D-R053-MANIFEST-INTEGRITY-R01"`, `body_sha256="d1199bbc..."`, **`comment_id=null`** |
| **Discriminator / flags** | `synthetic: true`, `classification: "SYNTHETIC_PERSISTENCE_TEST"`, `live_authorized: false`, `dispatch_authorized: false`, `payload_sha256` | None validated | `classification: "POST_OUTCOME_UNRESOLVED"`, `recovery_decision: "HOLD_NO_POST"`, `original_ledger_mutated: false`, `github_write: false`, `worker_dispatch: false`, `live: false` |
| **Observed behavior in `registry_core.py`** | **FAILS** `validate_registry()` → `RegistryError("RECORD_IDENTITY_INCOMPLETE")` | Passes Rev 0 only; cannot read its own Rev 1 | **FAILS** `record_identity()` → `RegistryError("RECORD_IDENTITY_INCOMPLETE")` because `comment_id` is `None` |

---

## 3. Versioning Decision: Why Schema v2 Is Required (v1 Cannot Safely Discriminate)

**Decision:** **Introduce backward-compatible Schema v2 (`schema_version = 2`)** while keeping **Revision 0 and Revision 1 valid and byte-for-byte unchanged under Schema v1 (`schema_version = 1`)**.

**Why overloading Schema v1 with discriminated record types is unsafe:**
1. **Un-upgraded v1 readers fail ambiguously instead of cleanly:** `registry_core.py` accepts `schema_version == 1` at header check and then crashes mid-record with `RECORD_IDENTITY_INCOMPLETE` on both published Rev 1 and any real `comment_id=null` record. Bumping to `schema_version = 2` guarantees every un-upgraded v1 reader fails closed immediately at header validation (`SCHEMA_VERSION_MISMATCH`).
2. **Published Revision 1 lacks a `record_type` discriminator:** Adding `record_type` to `records[0]` would mutate historical Revision 1 bytes (forbidden). Leaving `record_type` optional under `schema_version == 1` forces heuristic type inference, creating a synthetic/real confusion surface.
3. **Incompatible v1 identity contracts already exist:** Published Rev 1 uses symbolic `record_id` + `payload_sha256`; Bridge R01 expects 4-tuple non-null `comment_id` SHA-256 `record_id`. Freezing `schema_version == 1` exclusively to the published historical Rev 0/Rev 1 contract and introducing explicit, closed, discriminated record types under `schema_version == 2` eliminates all ambiguity.

---

## 4. Exact Field Definitions (Schema v1 Legacy + Schema v2)

### 4.1 Top-Level Envelopes
- **Schema v1 (Historical Read-Only Compatible):**
  Closed keyset: `{hash_contract, records, revision, schema_version, scope}`
  - `schema_version`: strict int `1`
  - `scope`: `"AB84D_RECOVERY_METADATA_ONLY"`
  - `hash_contract`: `"SHA256_UTF8_CANONICAL_JSON_V1"`
  - `revision`: strict int `>= 0`
  - `records`: list of **Historical v1 Synthetic Records** only.

- **Schema v2 (Backward-Compatible Discriminated Registry):**
  Closed keyset: `{hash_contract, migration, records, revision, schema_version, scope}`
  - `schema_version`: strict int `2`
  - `scope`: `"AB84D_RECOVERY_METADATA_ONLY"`
  - `hash_contract`: `"SHA256_UTF8_CANONICAL_JSON_V1"`
  - `revision`: strict int `>= 0` (if `migration != null`, `revision >= migration.from_revision`)
  - `migration`: `null` (fresh v2 registry) OR exact 6-key immutable pin when migrated from v1:
    - `from_schema_version`: strict int `1`
    - `from_revision`: strict int `>= 0` (for Rev 1: `1`)
    - `from_commit_sha`: 40-hex lowercase Git commit SHA-1 (`22db911137174123d455aefaf06fd216498d0951`)
    - `from_git_blob_sha1`: 40-hex lowercase Git blob SHA-1 (`4a9b31dca3ac2bb9a4b55bf09740657e1607c995`)
    - `from_raw_sha256`: 64-hex lowercase raw UTF-8 SHA-256 (`c4a819762c46deac90a0b76b4673b0530e8cf47364f3ceea13c30672dce5d5f4`)
    - `preserved_v1_record_count`: strict int `>= 0`, `<= len(records)` (for Rev 1: `1`)
  - `records`: append-only array where:
    - Indices `[0, preserved_v1_record_count)` contain **frozen historical v1 records** preserved verbatim byte-for-byte.
    - Indices `[preserved_v1_record_count, len(records))` contain **v2 discriminated records** (`SYNTHETIC_PERSISTENCE_RECORD` or `RECOVERY_METADATA_RECORD`).

### 4.2 Historical v1 Synthetic Record (Frozen Legacy — Never Newly Minted in v2)
Allowed ONLY in `schema_version == 1` OR at `index < migration.preserved_v1_record_count` in `schema_version == 2`.  
Closed keyset (6 keys):
- `record_id`: non-empty ID string (`^[A-Za-z0-9._:-]{3,128}$`)
- `classification`: `"SYNTHETIC_PERSISTENCE_TEST"`
- `synthetic`: strict boolean `true`
- `live_authorized`: strict boolean `false`
- `dispatch_authorized`: strict boolean `false`
- `payload_sha256`: 64-hex lowercase SHA-256 of `canonical_json(record without payload_sha256)`

### 4.3 v2 Synthetic Persistence Record (`record_type == "SYNTHETIC_PERSISTENCE_RECORD"`)
Closed keyset (10 keys):
- `record_type`: `"SYNTHETIC_PERSISTENCE_RECORD"`
- `record_id`: 64-hex lowercase `SHA-256(canonical_json({"record_type":"SYNTHETIC_PERSISTENCE_RECORD","synthetic_test_id":...}))`
- `synthetic_test_id`: string (`^[A-Za-z0-9._:-]{3,128}$`)
- `classification`: `"SYNTHETIC_PERSISTENCE_TEST"`
- `synthetic`: strict boolean `true`
- `executable`: strict boolean `false`
- `live_authorized`: strict boolean `false`
- `dispatch_authorized`: strict boolean `false`
- `observed_at`: UTC ISO-8601 `YYYY-MM-DDTHH:MM:SSZ`
- `payload_sha256`: 64-hex lowercase `SHA-256(canonical_json(record without payload_sha256))`

### 4.4 v2 Real Recovery Metadata Record (`record_type == "RECOVERY_METADATA_RECORD"`)
Closed keyset (20 keys):
- `record_type`: `"RECOVERY_METADATA_RECORD"`
- `record_id`: 64-hex lowercase `SHA-256(canonical_json({"attempt_body_sha256":..., "classification":..., "comment_id":..., "issue_id":..., "issue_number":..., "record_type":"RECOVERY_METADATA_RECORD", "source_repo_id":..., "task_id":...}))`
- `source_repo`: `"owner/repo"` string
- `source_repo_id`: strict positive int (`> 0`)
- `issue_number`: strict positive int (`> 0`)
- `issue_id`: strict positive int (`> 0`)
- `task_id`: string (`^[A-Za-z0-9._:-]{3,128}$`)
- `attempt_body_sha256`: 64-hex lowercase SHA-256 (binds reserved attempt body without storing raw body)
- `comment_id`: `null` OR strict positive int (`> 0`)
- `ledger_state`: `"POST_RESERVED"` | `"READBACK_VERIFIED"`
- `classification`:
  - `"POST_OUTCOME_UNRESOLVED"` → requires `comment_id is None`, `ledger_state == "POST_RESERVED"`, `recovery_decision == "HOLD_NO_POST"`
  - `"COMMENT_PRESENT_REQUIRES_CONTENT_AND_AUTHOR_MATCH"` → requires `comment_id > 0`, `ledger_state == "POST_RESERVED"`, `recovery_decision == "HOLD_NO_POST"`
  - `"POST_OUTCOME_CONFIRMED_READBACK"` → requires `comment_id > 0`, `recovery_decision == "RECONCILED_NO_RETRY"`
  - `"REMOTE_IDENTITY_MISMATCH"` → requires `comment_id is None`, `recovery_decision == "QUARANTINE_IDENTITY_MISMATCH"`
- `recovery_decision`: `"HOLD_NO_POST"` | `"RECONCILED_NO_RETRY"` | `"QUARANTINE_IDENTITY_MISMATCH"`
- `evidence_refs`: closed 5-key object (`ledger_snapshot_sha256`, `github_snapshot_sha256`, `overlay_decision_id`, `inspector_report_sha256` as 64-hex or `null`; `diagnostic_run_id` as 32-hex or `null`; at least one of the four 64-hex digests MUST be non-null)
- `supersedes_record_id`: `null` OR 64-hex `record_id` of an earlier `RECOVERY_METADATA_RECORD` in the same document sharing identical `(source_repo_id, issue_number, issue_id, task_id, attempt_body_sha256)`
- `observed_at`: UTC ISO-8601 `YYYY-MM-DDTHH:MM:SSZ`
- `synthetic`: strict boolean `false`
- `executable`: strict boolean `false`
- `live_authorized`: strict boolean `false`
- `dispatch_authorized`: strict boolean `false`
- `payload_sha256`: 64-hex lowercase `SHA-256(canonical_json(record without payload_sha256))`

### 4.5 Security & Secret-Hygiene Guard
All records reject any key containing `body` (except exact `attempt_body_sha256`), `token`, `pat`, `secret`, `nonce`, `permit`, `authorization`, `header`, `password`, `raw_response`, `raw_comment`, `raw_body`, `comment_body`. Raw comment bodies, PATs, nonces, and Owner permits are strictly forbidden.

---

## 5. Read Compatibility, Append-Only, CAS, Identity & Conflict Rules

1. **Read Compatibility (v1 + v2):**
   - `PersistentRegistryV2.read()` validates both `schema_version == 1` (Rev 0 & Rev 1) and `schema_version == 2` (Rev 2+), verifies Git Blob SHA-1 (`SHA1("blob " + len + NUL + utf8_bytes)`) against `fetch_file().sha`, and extracts verbatim raw JSON slices for every existing element in `records`.
2. **Byte-Preserving Append-Only Serialization:**
   - Existing records at indices `0 .. len(before_records) - 1` are re-emitted using their **exact verbatim raw JSON slices** (`extract_raw_record_slices`), ensuring `records[0]`'s exact 255 bytes (including trailing `"payload_sha256"`) never change across Revision 2, 3, ...
   - Every transition is self-checked via `verify_append_only_transition(before_raw, after_raw)` before `update_file` is invoked.
3. **Identity, Duplicate & Conflict Rules:**
   - Domain-separated `record_id` guarantees synthetic and real recovery IDs can never collide.
   - Same `record_id` + byte/value-identical record → `DUPLICATE`, **0 writes**, `revision` unchanged.
   - Same `record_id` + any differing field → `DUPLICATE_IDENTITY_CONFLICT`, **0 writes**, quarantine for human review, never overwrite.
   - Two different confirmed `comment_id` values under `POST_OUTCOME_CONFIRMED_READBACK` for the same `(source_repo_id, issue_number, issue_id, task_id, attempt_body_sha256)` → `SEMANTIC_CONFLICT_MULTIPLE_COMMENTS`, **0 writes**, quarantine.
   - Lifecycle progression (e.g., `POST_OUTCOME_UNRESOLVED` with `comment_id=null` → later `POST_OUTCOME_CONFIRMED_READBACK` with `comment_id>0` and `supersedes_record_id`) appends a **new** record with a distinct `record_id` while preserving the historical unresolved record intact.
4. **Optimistic Compare-And-Swap (CAS) & Uncertain Write Semantics:**
   - `append_once()` invokes `update_file(..., sha=fetched_blob_sha)` **at most once**.
   - Stale blob SHA (`RegistryConflict`) → stops immediately with `REGISTRY_CONFLICT_NO_RETRY` (0 retries).
   - Timeout, transport exception, or missing `commit_sha`/`content_sha` → stops immediately with `RegistryUncertain` (`WRITE_OUTCOME_UNCERTAIN_NO_RETRY` / `WRITE_RESPONSE_INCOMPLETE_NO_RETRY`, 0 retries). A separate read-only reconciliation determines whether the commit landed.

---

## 6. Migration & Rollback Requirements

### Migration (Revision 1 v1 → Revision 2 v2)
- **Trigger:** Occurs lazily on the **first separately authorized v2 record append** (or an explicit authorized migration commit) — never silently and never without an explicit 40-hex `v1_source_commit_sha` pin (`22db911137174123d455aefaf06fd216498d0951`).
- **Pre-conditions:**
  1. Read-only fetch of `recovery/registry-r01.json` matches pinned `from_git_blob_sha1 = 4a9b31dca3ac2bb9a4b55bf09740657e1607c995` and `from_raw_sha256 = c4a819762c46deac90a0b76b4673b0530e8cf47364f3ceea13c30672dce5d5f4`.
  2. All downstream readers upgraded to v2 reader (un-upgraded v1 readers will fail closed with `SCHEMA_VERSION_MISMATCH`).
  3. `migration` block records `from_schema_version=1`, `from_revision=1`, `from_commit_sha`, `from_git_blob_sha1`, `from_raw_sha256`, `preserved_v1_record_count=1`.
  4. `records[0]` raw 255 bytes are verified identical before and after serialization.
- **Immutability after migration:** `schema_version` downgrade (`2 → 1`) and `migration` block edits are rejected by `verify_append_only_transition()`.

### Rollback
- Because Git history is immutable and Revision 1 commit `22db911137174123d455aefaf06fd216498d0951` is never force-pushed or rewritten:
  - **Clean Git rollback:** Create a new revert commit restoring exact blob `4a9b31dca3ac2bb9a4b55bf09740657e1607c995` (389 bytes, SHA-256 `c4a81976...`) OR abandon the v2 branch and point consumers back to commit `22db9111...`.
  - **Critical Rollback Constraint:** Rollback is ONLY valid before any real recovery decision depends on Rev 2+ records; if Rev 2+ records already exist, rolling back to v1 hides newer recovery evidence and MUST be accompanied by an explicit Owner reconciliation receipt (never silent).

---

## 7. Assessment of Overlay R01 & Inspector R01 as Independent Recovery Components

| Component | Verified Role & Strengths | Confirmed Limitations / Gaps | Relationship to Registry v2 |
|---|---|---|---|
| **Publication Recovery Overlay R01** (`recovery_overlay.py`, `recovery-overlay.db`) | Separate append-only SQLite (`snapshots`, `decisions`); strictly offline; never opens `attempts.db`; idempotent `reconcile()`; deterministic SHA-256 IDs (`ORIGINAL_LEDGER:2a355...`, `GITHUB:a821e...`, `decision_id=f616b8...`); holds conservative `POST_OUTCOME_UNRESOLVED`; `inspect()` uses `?mode=ro`. | Hardcoded single-case constants (`TASK`, `ISSUE=7331443270`, `BODY`, `comments_count==0`); manual JSON transcription; local-only SQLite (no cross-session durability); `inspect()` omits `PRAGMA query_only=ON` and `PRAGMA integrity_check`. | **Upstream independent local evidence producer.** Its `ledger_snapshot_sha256`, `github_snapshot_sha256`, and `overlay_decision_id` populate `evidence_refs` in v2 `RECOVERY_METADATA_RECORD`. Never writes to GitHub or Original Ledger. |
| **Recovery Inspector R01** (`recovery_inspector.py`, `diagnostic_journal.py`) | Opens Original Ledger strictly read-only (`?mode=ro`) with `PRAGMA integrity_check`; byte-unchanged DB verified by test; redacts sensitive columns; conservative 3-state GitHub classifier (`HOLD_NO_POST`); `diagnostic_journal.py` uses separate `publisher-diagnostics-v1.db` (`synchronous=FULL`, `query_only=ON` on read, strict GitHub `request_id` regex). | 1) `AB84D_RECOVERY_INSPECTOR_R01.zip` manifest drift (`SHA256SUMS.txt` lists missing `collect_evidence.py` and omits the 3 inspector files); 2) Hardcoded Issue #6 constants and substring `EXPECTED_TASK in issue.body` check; 3) `read_db()` redacts `body_hash` because `"body"` matches `"body_hash"` — masking the non-secret SHA-256 digest needed for `attempt_body_sha256` binding; 4) `read_db()` omits `PRAGMA query_only=ON`. | **Upstream read-only diagnostic & ledger auditor.** Its `inspector_report_sha256` and `diagnostic_run_id` populate `evidence_refs` in v2 `RECOVERY_METADATA_RECORD`. Fixing the `body_hash` over-redaction and manifest drift is recommended before operational reuse. |

**Conclusion:** Both Overlay R01 and Inspector R01 are sound, fail-closed **independent local evidence components**. Neither should acquire GitHub write authority or mutate Original Ledger. They feed cryptographic digests into the Registry v2 adapter boundary.

---

## 8. Explicit Unresolved Risks (No Integration or Production Readiness Claimed)

1. **No Live GitHub CAS Integration Tested:** All CAS conflict and uncertain-write tests run against an offline `FakeGitHubCAS` mock; real GitHub Contents API error codes (`409 Conflict`, `422 Unprocessable Entity`, secondary rate limits, mid-response TLS drops) remain unverified in this design package.
2. **Single-File Scalability & Contention:** GitHub Contents API operates on one JSON file (`recovery/registry-r01.json`) per commit. High concurrent writer frequency will increase `REGISTRY_CONFLICT_NO_RETRY` aborts, and file size grows monotonically without an approved archival/compaction strategy.
3. **Inspector `body_hash` Redaction & Manifest Drift:** `recovery_inspector.py` currently redacts `attempts.body_hash` (matching substring `"body"`), and `AB84D_RECOVERY_INSPECTOR_R01.zip`'s `SHA256SUMS.txt` is out of sync with its 3 inspector files.
4. **Manual Transcription Trust Gap in Overlay R01:** `original_ledger_snapshot.json` and `github_issue6_snapshot.json` were manually transcribed rather than cryptographically signed by the source SQLite reader / GitHub connector response.
5. **No Automatic Retry / No Authority Escalation:** A `POST_OUTCOME_UNRESOLVED` record in Registry v2 does NOT authorize re-posting a GitHub comment, clearing Original Ledger `POST_RESERVED`, or invoking Runtime R05.3 / LIVE / dispatch.
6. **External Host / Branch Protection Enforcement:** Protecting `sandbox/persistent-recovery-overlay-r01` against force-push or direct non-CAS edits depends on GitHub repository branch-protection settings outside this Python specification.
