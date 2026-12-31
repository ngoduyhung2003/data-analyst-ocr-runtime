# AUTHORITY_BOUNDARY

**TASK_ID:** `AB84D-REGISTRY-CAS-CONTRACT-DISCOVERY-R01`  
**CHECKPOINT:** D3.6c3b / M8 PARTIAL

## 1. Who May Call `PersistentRegistryV2.append_once()` (`VERIFIED` + `REPORTED`)

- **Recovery Projection Component R01 (`0.1.0-r01`):** **NO.** Strictly read-only, emits non-executable DTO envelope (`authority_flags` all `false`, AST-verified zero CAS writer or network imports) (`VERIFIED`).
- **Runtime R05.3 (Frozen):** **NO.** Operational launch gate and callback publisher are separate domains (`VERIFIED`).
- **Original Ledger / Overlay R01 / Inspector R01:** **NO.** Independent local evidence producers/auditors only (`VERIFIED`).
- **Designated Automation / Master Supervisor via GitHub Connector:** **YES, ONLY when separately authorized** per `AUTOMATION_CONNECTOR_PROTOCOL.md` ("Append path (only when separately authorized)"). Uses the connector's connected account — never PATs in Automation (`VERIFIED` from protocol text).

## 2. In-Code Authorization Checks (`VERIFIED`)

- **No cryptographic Owner Permit or caller-identity check exists inside `PersistentRegistryV2.append_once()`.** Authorization enforcement is **external** to `registry_schema_v2.py` (delegated to the caller/connector boundary and GitHub repository branch protection) (`VERIFIED`).
- **Mandatory non-authority flags inside every record:** `synthetic=false`, `executable=false`, `live_authorized=false`, `dispatch_authorized=false` (strict boolean equality). Writing a recovery record grants **zero** retry, POST, LIVE, or dispatch authority (`VERIFIED`).
- **Secret hygiene guard:** `_reject_forbidden_keys()` rejects `token`, `secret`, `nonce`, `permit`, `authorization`, `header`, `password`, `raw_response`, `raw_comment`, `raw_body`, `comment_body`, and standalone `pat`/`body` tokens (allowing only `attempt_body_sha256`) (`VERIFIED`).

## 3. Minimal Proposed Integration Boundary (Reuse Existing Writer — Not Implemented)

```
Recovery Projection CLI R01 (RO)
  -> emits envelope["dto"] (validated 20-key RECOVERY_METADATA_RECORD, exit code 0)
  -> [SEPARATE AUTHORIZATION GATE — Master Supervisor / Owner]
  -> PersistentRegistryV2(transport, location).append_once(
         record=envelope["dto"],
         v1_source_commit_sha="22db911137174123d455aefaf06fd216498d0951"  # only on first v1->v2 commit
     )
  -> [SEPARATE READ-ONLY READBACK RECONCILIATION RUN]
```

- **Zero changes** required to `registry_schema_v2.py`, `runtime_r053_projection_adapter.py`, or `recovery_projection_cli.py` for DTO compatibility (`VERIFIED`).

## 4. Missing Dependencies & Residual Blockers (`VERIFIED` / `UNVERIFIED`)

1. **No concrete live `GitHubFileTransport` implementation in Python (`VERIFIED`):** Both `registry_core.py` and `registry_schema_v2.py` define only an abstract `Protocol`. Actual GitHub writes currently depend on an external MCP connector (`mcp__GitHub__fetch_file` / `update_file`) or a future separately approved transport implementation.
2. **No built-in post-write readback verification inside `append_once()` (`VERIFIED`):** Readback reconciliation is specified only as a separate later run.
3. **No live GitHub Contents API CAS error-code verification (`UNVERIFIED`):** Conflict/timeout behavior is verified against in-memory mocks only.
4. **No in-code caller authorization gate or branch-protection verification (`VERIFIED` / `UNVERIFIED`):** Enforced externally via Owner authorization and GitHub repository settings.
5. **Legacy `registry_core.py` (Bridge R01) cannot read published Rev 1 or `comment_id=None` (`VERIFIED`):** Integration must reuse `PersistentRegistryV2` (`registry_schema_v2.py`), not `PersistentRegistry` (`registry_core.py`).
