# DTO_REGISTRY_MAPPING

**TASK_ID:** `AB84D-REGISTRY-CAS-CONTRACT-DISCOVERY-R01`  
**CHECKPOINT:** D3.6c3b / M8 PARTIAL

## 1. Recovery Projection R01 CLI Envelope vs `PersistentRegistryV2.append_once(record)` (`VERIFIED`)

**Critical distinction:** `recovery_projection_cli.py project` emits a **14-key wrapper envelope** (`stdout`). The object accepted by `PersistentRegistryV2.append_once(record)` is **`envelope["dto"]`** (the unmodified 20-key Schema v2 `RECOVERY_METADATA_RECORD`) — **NOT** the outer CLI envelope.

### Exact Field-by-Field Mapping (`envelope["dto"]` → `PersistentRegistryV2.append_once(record)`)

| Field | In `envelope["dto"]` | Required by `validate_v2_recovery_record()` | Match |
|---|---|---|---|
| `record_type` | `"RECOVERY_METADATA_RECORD"` | Exact constant | **EXACT MATCH (`VERIFIED`)** |
| `record_id` | 64-hex SHA-256 | Recomputed via `compute_v2_recovery_record_id()` | **EXACT MATCH (`VERIFIED`)** |
| `source_repo` | `"owner/repo"` | Regex `REPO_RE` | **EXACT MATCH (`VERIFIED`)** |
| `source_repo_id` | strict positive int | strict int `> 0` | **EXACT MATCH (`VERIFIED`)** |
| `issue_number` | strict positive int | strict int `> 0` | **EXACT MATCH (`VERIFIED`)** |
| `issue_id` | strict positive int | strict int `> 0` | **EXACT MATCH (`VERIFIED`)** |
| `task_id` | string | Regex `ID_TOKEN_RE` | **EXACT MATCH (`VERIFIED`)** |
| `attempt_body_sha256` | 64-hex SHA-256 | 64-hex lowercase | **EXACT MATCH (`VERIFIED`)** |
| `comment_id` | `null` or positive int | Cross-checked against `classification` | **EXACT MATCH (`VERIFIED`)** |
| `ledger_state` | `"POST_RESERVED"` \| `"READBACK_VERIFIED"` | Enum check | **EXACT MATCH (`VERIFIED`)** |
| `classification` | 4-value recovery enum | Enum + cross-field invariants | **EXACT MATCH (`VERIFIED`)** |
| `recovery_decision` | 3-value decision enum | Enum + cross-field invariants | **EXACT MATCH (`VERIFIED`)** |
| `evidence_refs` | 5-key dict (`>=1` non-null 64-hex digest) | Closed 5-key set | **EXACT MATCH (`VERIFIED`)** |
| `supersedes_record_id` | `null` or 64-hex | Must exist & match attempt key | **EXACT MATCH (`VERIFIED`)** |
| `observed_at` | `YYYY-MM-DDTHH:MM:SSZ` | Strict UTC ISO-8601 | **EXACT MATCH (`VERIFIED`)** |
| `synthetic` | `false` | strict bool `False` | **EXACT MATCH (`VERIFIED`)** |
| `executable` | `false` | strict bool `False` | **EXACT MATCH (`VERIFIED`)** |
| `live_authorized` | `false` | strict bool `False` | **EXACT MATCH (`VERIFIED`)** |
| `dispatch_authorized` | `false` | strict bool `False` | **EXACT MATCH (`VERIFIED`)** |
| `payload_sha256` | 64-hex SHA-256 | Recomputed via `compute_payload_sha256()` | **EXACT MATCH (`VERIFIED`)** |

## 2. Envelope-Only Metadata (MUST NOT Be Passed Inside `record`) (`VERIFIED`)

The following outer-envelope fields from `recovery_projection_cli.py` MUST remain outside `PersistentRegistryV2.append_once(record)` (closed 20-key contract rejects unknown keys):
- `component_name`, `component_version`, `schema_version`, `execution_status`
- `comment_id_status` (`MISSING_OR_NOT_ESTABLISHED` / `ESTABLISHED`)
- `source_integrity`, `missing_sources`, `reconciliation_report`, `authority_flags`
