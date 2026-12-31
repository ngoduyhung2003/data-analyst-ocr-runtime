# REGISTRY_WRITER_INVENTORY

**TASK_ID:** `AB84D-REGISTRY-CAS-CONTRACT-DISCOVERY-R01`  
**CHECKPOINT:** D3.6c3b / M8 PARTIAL  
**MODE:** STRICT READ-ONLY SOURCE INSPECTION

## 1. Verified Input Archives & Source Pins (`VERIFIED`)

| Input | Path | Bytes | SHA-256 |
|---|---|---:|---|
| Bridge R01 ZIP | `C:\Users\Asus-FPT\Downloads\AB84D_PERSISTENT_REGISTRY_BRIDGE_R01.zip` | 6,721 | `aeada8dfe98dabc541889b32b19286aea992fbf9c9f500efc707385339c5f7ab` |
| Schema Design R01 ZIP | `D:\AI-SYSTEM\AB84D_REGISTRY_SCHEMA_COMPATIBILITY_DESIGN_R01_EVIDENCE.zip` | 39,597 | `d2515bff3b87287e32c71f8b1fd0ab08703912f5047c36b2930467cdb69205e1` |
| Recovery Projection Component R01 ZIP | `D:\AI-SYSTEM\AB84D_RECOVERY_PROJECTION_COMPONENT_R01_REPRODUCIBILITY.zip` | 30,416 | `5f460542dd85588d8c85726facc2c4c3cafe405f31b751b19017ea27df94add5` |
| Commit Inputs R01 ZIP | `C:\Users\Asus-FPT\Downloads\AB84D_REGISTRY_COMMIT_INPUTS_R01.zip` | 2,096 | `c0d5bf27d852c8a426b28ab053a9e4eb42da7f1c7c4d5b2ef676e47891a825e8` |
| Runtime R05.3 `SHA256SUMS.txt` | `D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_3\SHA256SUMS.txt` | 24,672 | `962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745` |

## 2. Registry Source Files Inventory (`VERIFIED`)

| Source File | Archive | Bytes | SHA-256 | Role |
|---|---|---:|---|---|
| `registry_core.py` | Bridge R01 ZIP | 5,422 | `bdc0b2d33dc99e4d3b7fbe9ecacc7e1091c82450d9c9195a834252a256002fa4` | Legacy v1 CAS writer candidate (incompatible with published Rev 1 and `comment_id=None`) |
| `test_registry_core.py` | Bridge R01 ZIP | 4,584 | `5534d285c73a8901ced58f355da331d9777f6b6abb8a41beb4c61335cd6b5b81` | Unit tests for `PersistentRegistry` using `FakeGitHub` |
| `AUTOMATION_CONNECTOR_PROTOCOL.md` | Bridge R01 ZIP | 2,267 | `f5367b7dd7aee715833e9b3e52bc078b5514f2858ddab0607ea1aaa690de6ccf` | Protocol for Automation ↔ GitHub Connector (`mcp__GitHub__fetch_file` / `update_file`) |
| `registry_schema_v2.py` | Schema Design R01 ZIP / Component R01 ZIP | 35,055 | `18c3018e2dc1126454be81936244e02b999796629800a709e49baf4f2ca41c85` | Accepted Schema v1/v2 validation, hashing, byte-preserving serialization, and `PersistentRegistryV2` CAS writer reference |
| `registry-r01_at_22db911137174123d455aefaf06fd216498d0951.json` | Commit Inputs R01 ZIP | 389 | `c4a819762c46deac90a0b76b4673b0530e8cf47364f3ceea13c30672dce5d5f4` | Published Registry revision 1 snapshot (Git Blob SHA-1 `4a9b31dca3ac2bb9a4b55bf09740657e1607c995`) |
| `recovery_projection_cli.py` | Component R01 ZIP | 11,885 | `d62ca5f9e57e6c25f17e315a2beadb4850a5d0d8721a842f604b6084057e33c4` | Read-only CLI wrapper (`project` subcommand only; zero writer calls) |

## 3. Exact Writer Classes & Entrypoints (`VERIFIED`)

### A. Legacy v1 Writer Candidate — `registry_core.py` (Bridge R01)
- **Class:** `PersistentRegistry` (`L77`)
  - `__init__(self, transport: GitHubFileTransport, location: RegistryLocation)` (`L79`)
  - `read(self) -> tuple[dict[str, Any], str, str]` (`L82`)
  - `append_once(self, record: dict[str, Any]) -> dict[str, Any]` (`L92`)
- **Pure helpers:** `record_identity()` (`L30`), `validate_registry()` (`L41`), `append_record()` (`L56`), `empty_registry()` (`L37`).
- **Transport Protocol:** `GitHubFileTransport` (`L19`) — abstract `fetch_file(...)` and `update_file(...)` only. **No concrete HTTP/GitHub client implementation exists in the package (`VERIFIED`).**
- **Compatibility Blocker:** `validate_registry()` fails on published Rev 1 (`22db9111...`) and `record_identity()` fails on `comment_id=None` with `RECORD_IDENTITY_INCOMPLETE` (`VERIFIED`).

### B. Accepted Schema v2 Reference Writer — `registry_schema_v2.py`
- **Class:** `PersistentRegistryV2` (`L839`)
  - `__init__(self, transport: GitHubFileTransport, location: RegistryLocation, *, verify_git_blob_sha1: bool = True)` (`L846`)
  - `read(self) -> tuple[dict[str, Any], str, str, list[str]]` (`L857`)
  - `append_once(self, record: dict[str, Any], *, v1_source_commit_sha: str | None = None) -> dict[str, Any]` (`L881`)
- **Pure helpers:** `canonical_json()` (`L175`), `sha256_bytes()` (`L179`), `sha256_text()` (`L183`), `git_blob_sha1()` (`L187`), `compute_payload_sha256()` (`L238`), `compute_v2_recovery_record_id()` (`L254`), `make_v2_recovery_record()` (`L297`), `validate_v2_recovery_record()` (`L391`), `validate_registry()` (`L521`), `extract_raw_record_slices()` (`L601`), `serialize_registry_preserving_raw_records()` (`L667`), `append_v2_record()` (`L703`), `verify_append_only_transition()` (`L781`).
- **Transport Protocol:** `GitHubFileTransport` (`L161`) — abstract only. **No concrete live GitHub Contents API / MCP connector adapter exists in Python on this host (`VERIFIED`).**
