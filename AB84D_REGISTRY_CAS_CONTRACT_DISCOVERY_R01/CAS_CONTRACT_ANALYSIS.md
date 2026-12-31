# CAS_CONTRACT_ANALYSIS

**TASK_ID:** `AB84D-REGISTRY-CAS-CONTRACT-DISCOVERY-R01`  
**CHECKPOINT:** D3.6c3b / M8 PARTIAL

## 1. Exact Compare-And-Swap (CAS) Flow (`VERIFIED` from `registry_schema_v2.py` & `AUTOMATION_CONNECTOR_PROTOCOL.md`)

| Step | Exact Mechanism | Classification |
|---|---|---|
| **1. Current revision read** | `PersistentRegistryV2.read()` calls `transport.fetch_file(repository, path, branch)` expecting `{"content": str, "sha": str}`. Parses JSON, calls `validate_registry(doc)`, and extracts verbatim raw JSON slices via `extract_raw_record_slices(content)`. | `VERIFIED` |
| **2. Git Blob SHA-1 verification** | When `verify_git_blob_sha1=True` (default), computes `SHA1("blob " + decimal_byte_len + "\0" + utf8_bytes)` and requires exact equality with `raw["sha"]`; raises `RegistryError("GIT_BLOB_SHA1_MISMATCH")` on mismatch. | `VERIFIED` |
| **3. Expected revision comparison** | Optimistic CAS token is the **Git Blob SHA-1 (`raw["sha"]`)**, NOT `doc["revision"]`. On write, `append_once()` passes `sha=blob_sha` into `transport.update_file(...)`. | `VERIFIED` |
| **4. Pre-write append-only self-check** | `append_v2_record()` increments `revision` by `+1` and appends only. `serialize_registry_preserving_raw_records()` preserves every historical record slice verbatim byte-for-byte. `verify_append_only_transition(before_raw, payload)` validates schema monotonicity, `+1` revision increment, exact historical slice equality, and immutable `migration` metadata BEFORE `update_file()` is called. | `VERIFIED` |
| **5. Stale-SHA conflict handling** | If `transport.update_file(...)` raises `RegistryConflict`, `append_once()` re-raises immediately with **zero automatic retry** (`REGISTRY_CONFLICT_NO_RETRY`). | `VERIFIED` |
| **6. Uncertain write outcome** | Any other exception during `update_file(...)` raises `RegistryUncertain("WRITE_OUTCOME_UNCERTAIN_NO_RETRY")`. Missing `commit_sha` or `content_sha` in response raises `RegistryUncertain("WRITE_RESPONSE_INCOMPLETE_NO_RETRY")`. **Zero automatic retry.** | `VERIFIED` |
| **7. Readback verification** | **NOT automatically executed inside `append_once()`!** `append_once()` trusts the returned `{"commit_sha", "content_sha"}` receipt. `AUTOMATION_CONNECTOR_PROTOCOL.md` specifies readback/reconciliation as a **separate later read-only run**. | `VERIFIED` (gap noted) |

## 2. Real GitHub Contents API Behavior (`UNVERIFIED`)

- All CAS tests in `test_registry_core.py` and `test_registry_schema_compatibility_r01.py` use in-memory mock transports (`FakeGitHub` / `FakeGitHubCAS`).
- Exact live GitHub Contents API HTTP status codes for stale blob SHA (`409` vs `422`), rate limits, and mid-response TLS drops against `ngoduyhung2003/ai-agent-bridge-proposals` are **`UNVERIFIED`** in Python on this host.

## 3. v1 Compatibility & Schema v2 Migration Boundary (`VERIFIED`)

- **Published Rev 1 (`22db911137174123d455aefaf06fd216498d0951`):** `schema_version=1`, `revision=1`, 389 bytes, LF, SHA-256 `c4a819762c46deac90a0b76b4673b0530e8cf47364f3ceea13c30672dce5d5f4`, Git Blob SHA-1 `4a9b31dca3ac2bb9a4b55bf09740657e1607c995`.
- **`records[0]` byte preservation:** In Rev 1, `"payload_sha256"` appears **last** (not alphabetically sorted). `PersistentRegistryV2` preserves `records[0]`'s exact 255 bytes verbatim across migration and later appends.
- **Migration trigger:** When `doc["schema_version"] == 1` and incoming record is a v2 discriminated record (`"record_type" in record`), `append_once()` requires an explicit 40-hex `v1_source_commit_sha` pin (`V1_TO_V2_MIGRATION_COMMIT_SHA_REQUIRED`). Creates immutable `migration` block pinning `from_schema_version=1`, `from_revision=1`, `from_commit_sha`, `from_git_blob_sha1`, `from_raw_sha256`, and `preserved_v1_record_count=1`.
- **Downgrade & mutation guards:** Schema downgrade (`2 -> 1`) and `migration` edits are rejected by `verify_append_only_transition()`.

## 4. Append-Only, Duplicate, Identity Conflict & Supersedes Behavior (`VERIFIED`)

| Scenario | Return / Exception | Writes |
|---|---|---:|
| Exact duplicate (`record_id` & full dict equal) | `{"outcome": "DUPLICATE", "writes": 0}` | `0` |
| Same `record_id`, any differing field | `{"outcome": "DUPLICATE_IDENTITY_CONFLICT", "writes": 0}` | `0` |
| Same attempt, second `POST_OUTCOME_CONFIRMED_READBACK` with different `comment_id` | `{"outcome": "SEMANTIC_CONFLICT_MULTIPLE_COMMENTS", "writes": 0}` | `0` |
| Valid `supersedes_record_id` pointing to earlier `RECOVERY_METADATA_RECORD` with same `(source_repo_id, issue_number, issue_id, task_id, attempt_body_sha256)` | Appends new record, `revision += 1`, historical record untouched | `1` |
| Missing/mismatched/self `supersedes_record_id` | Raises `RegistryError` (`SUPERSEDES_TARGET_NOT_FOUND` / `SUPERSEDES_ATTEMPT_MISMATCH` / `SUPERSEDES_SELF_FORBIDDEN`) | `0` |
