# AB84D — RUNTIME R05.3 ADAPTER INTERFACE PROPOSAL R01

**Status:** DESIGN PROPOSAL ONLY (Not implemented in Runtime R05.3; Runtime R05.3 remains frozen and unchanged at `SHA256SUMS.txt` = `962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745`)

---

## 1. Exact Missing Adapter Boundary

Inspection of frozen Runtime R05.3 (`D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_3`) confirms clean separation across three domains:

1. **Operational Runtime R05.3 (Frozen):**
   - `provenance_store_v3.py` (`read_provenance_readonly()`)
   - `r05_provenance_launch_gate.py` (`enforce_r05_provenance_launch_gate()`)
   - `supervisor_callback_adapter.py` & `publish_r04_session_callback.py` (OneDrive callback outbox)
   - `github_publisher.py` / `live_publisher_candidate.py` (pinned strictly to Operational Queue `ai-agent-bridge-queue`)
2. **Standalone Non-Operational Publisher & Local Recovery Tools (Outside R05.3):**
   - `standalone_result_publisher.py` + Original Ledger (`attempts.db`) + `diagnostic_journal.py` (`publisher-diagnostics-v1.db`)
   - `recovery_overlay.py` (`recovery-overlay.db`)
   - `recovery_inspector.py`
3. **Cross-Session Persistent Recovery Registry (GitHub `ai-agent-bridge-proposals`):**
   - `recovery/registry-r01.json` (Schema v1 Rev 1 → Schema v2)

**The exact missing boundary** is a **strictly read-only, out-of-band Projection Adapter** sitting **outside Runtime R05.3** that:
- Reads immutable local evidence (`attempts.db`, `publisher-diagnostics-v1.db`, `recovery-overlay.db`, `recovery_inspector.py` output, and optionally `provenance_store_v3.read_provenance_readonly()` for operational-task correlation) strictly in read-only mode,
- Projects that evidence into a validated, secret-free **Schema v2 `RECOVERY_METADATA_RECORD`** DTO,
- Hands that DTO to the Automation / `PersistentRegistryV2` one-shot CAS writer when separately authorized,
- **NEVER** imports or invokes R05.3 launchers, Operational Queue publishers, Owner Permit issuers, or AgentAPI dispatchers.

---

## 2. Proposed Interface Contract (Out-of-Band Read-Only Adapter)

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class LocalRecoveryEvidenceInputs:
    """Strictly read-only local evidence paths / snapshots (zero write authority)."""
    original_ledger_db: Path | None          # Opened ONLY via SQLite ?mode=ro + PRAGMA query_only=ON
    diagnostic_journal_db: Path | None       # Opened ONLY via diagnostic_journal.read_events() (?mode=ro)
    overlay_db: Path | None                  # Opened ONLY via SQLite ?mode=ro + PRAGMA query_only=ON
    inspector_report_json: Path | None       # Read-only JSON artifact from recovery_inspector.py
    github_readback_snapshot_json: Path      # Connector-supplied read-only snapshot (no live HTTP)
    canonical_provenance_db: Path | None = None  # Optional R05.3 read_provenance_readonly() correlation


@dataclass(frozen=True)
class RecoveryRecordProjectionResult:
    """Non-executable output passed to PersistentRegistryV2.append_once()."""
    record: dict[str, Any]                   # Validated v2 RECOVERY_METADATA_RECORD
    record_id: str                           # 64-hex deterministic identity
    payload_sha256: str                      # 64-hex canonical payload digest
    source_digests: dict[str, str | None]    # Verified SHA-256 of each local input file
    authority_granted: bool = False          # MUST ALWAYS BE False


class RuntimeR053RecoveryProjectionAdapter(Protocol):
    """Read-only boundary between local evidence / frozen R05.3 and Registry Schema v2."""

    def verify_r053_manifest_pin(self, r053_root: Path, expected_manifest_sha256: str) -> bool:
        """Read-only check confirming frozen R05.3 SHA256SUMS.txt matches expected pin."""
        ...

    def project_recovery_record(
        self,
        *,
        inputs: LocalRecoveryEvidenceInputs,
        observed_at_utc: str,
        supersedes_record_id: str | None = None,
    ) -> RecoveryRecordProjectionResult:
        """Build and validate one v2 RECOVERY_METADATA_RECORD without mutating any local DB."""
        ...
```

---

## 3. Mandatory Boundary Invariants

1. **Zero Runtime R05.3 Modification:** The adapter lives in its own isolated package outside `AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_3`. R05.3's 262-entry manifest (`962bad09...`) remains untouched.
2. **Strict Read-Only Local Access:**
   - Every SQLite connection (`attempts.db`, `publisher-diagnostics-v1.db`, `recovery-overlay.db`, `provenance.db`) MUST use URI `?mode=ro` AND `PRAGMA query_only=ON`.
   - Before/after file bytes of `attempts.db` MUST remain identical.
3. **One-Way Non-Authority Flow:**
   - Direction is strictly `Local Evidence (RO) → Projection Adapter → v2 RECOVERY_METADATA_RECORD → Automation CAS Writer`.
   - Registry v2 records MUST NEVER feed back into `r05_provenance_launch_gate.py`, `operational_authority.py`, or `standalone_result_publisher.py` as execution, retry, or LIVE/dispatch authorization.
   - `synthetic=False`, `executable=False`, `live_authorized=False`, `dispatch_authorized=False` are unconditionally enforced.
4. **Fail-Closed on Ambiguity:**
   - Missing or conflicting issue/repo/task identity between Ledger, GitHub snapshot, and Overlay → emit `REMOTE_IDENTITY_MISMATCH` (`QUARANTINE_IDENTITY_MISMATCH`) or raise fail-closed error; never guess or synthesize a `comment_id`.
   - Zero visible comments on a `POST_RESERVED` ledger row → MUST emit `POST_OUTCOME_UNRESOLVED` (`comment_id=None`, `HOLD_NO_POST`).
5. **No Secret / Raw-Body Leakage:**
   - Adapter extracts only `body_hash` (SHA-256 digest), `task`, `issue_id`, `state`, `comment_id`, and `request_id`/`run` metadata — never raw comment bodies, PATs, headers, or permits.
   - Note: Requires fixing `recovery_inspector.py`'s `body_hash` over-redaction (or reading `attempts.body_hash` directly via read-only SQLite column allowlist) so `attempt_body_sha256` is preserved without exposing raw bodies.
