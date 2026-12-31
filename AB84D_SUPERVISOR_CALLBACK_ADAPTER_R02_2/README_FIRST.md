# AB84D Supervisor Callback Adapter R02.2 (Schema v2.2)

- **Task ID**: `AB84D-SUPERVISOR-CALLBACK-ADAPTER-R02.2`
- **Checkpoint**: `D3.6c3b`
- **Milestone**: `8 — Autonomous Supervisor`
- **Authorization**: `ISOLATED_OFFLINE_IMPLEMENTATION`
- **Status**: `PASS_ISOLATED` (Offline verified; `LIVE_AUTHORIZATION=DISABLED`; NOT `PASS_LIVE`)

## Scope & Closed Findings

1. **`CB-R02.02A` (Three-Way Permit ID Consistency)** — **CLOSED_ISOLATED**:
   - `verify_canonical_provenance_and_permit()` enforces non-empty constant-time (`hmac.compare_digest`) equality across all three authoritative sources:
     `r04_authority.permit_id == provenance.admissions.permit_id == provenance.handoff_sessions.permit_id`.
   - Rejects missing, empty, conflicting, or substituted Permit IDs on submit, readback, and ACK.
2. **`CB-R02.02B` (Provenance Database Source Authenticity)** — **CLOSED_ISOLATED**:
   - `SupervisorCallbackAdapter.for_r04_live()` pins `anchor_path`, externally pinned `expected_anchor_sha256`, and `expected_canonical_db_path` (defaulting to `D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\provenance.db` in production).
   - Reads Provenance Store V3 R01.1 strictly via `read_provenance_readonly()` (`mode=ro`, `PRAGMA query_only=ON`, single `BEGIN DEFERRED` snapshot, zero write PRAGMAs, WAL required, schema v3.0 DDL verification, `provenance_db_uuid` & `repository_id=1507366094` match, symlink/NTFS reparse-point/traversal rejection).
   - Never calls `ProvenanceStoreV3.recover_initialization()` from the Supervisor verification path.
3. **Persistent High-Water Mark (`provenance_high_water_mark`)**:
   - Single-row (`id = 1`) table in `callback.db` binding `provenance_db_uuid`, `anchor_sha256`, `max_handoff_seq`, and `last_handoff_digest`.
   - Atomically inserted/advanced inside `acknowledge()`'s `BEGIN IMMEDIATE` transaction.
   - Detects and rejects sequence rollback (`PROVENANCE_ROLLBACK_DETECTED`) and conflicting DB UUID / Anchor substitution (`PROVENANCE_HWM_UUID_MISMATCH` / `PROVENANCE_HWM_ANCHOR_MISMATCH`).
   - **Honest Security Boundary**: Protects against provenance-only rollback or DB replacement while `callback.db` is preserved; does **NOT** claim protection against coordinated local compromise or simultaneous rollback of all local databases by a same-user/Administrator attacker.

## Two-Mode Separation

| Property | `SANDBOX_MOCKED` | `R04_LIVE_BOUNDED` |
| --- | --- | --- |
| Terminal State | `COMPLETE_MOCKED` | `COMPLETE` |
| `live_authorized` / `dispatch_authorized` | `0` / `0` (enforced by CHECK) | `1` / `1` (derived from R04 `authority.db`) |
| Provenance Source | Local `handoff_sessions` (Bridge R02) | Canonical Provenance Store V3 R01.1 via pinned Anchor |
| Archive Verification | 4-hash bundle from `handoff_sessions` | Byte-level SHA-256 of 4 actual archive files on disk |
| High-Water Mark | Not used (`NULL`) | Enforced & atomically advanced with ACK |

## Offline Test Verification

All 3 suites executed offline under pinned `offline_test_guard/sitecustomize.py` (`PYTHONDONTWRITEBYTECODE=1`):
- `test_supervisor_callback_r01.py`: **10/10 PASS** (`EXIT_CODE=0`)
- `test_supervisor_callback_r01_1.py`: **8/8 PASS** (`EXIT_CODE=0`)
- `test_supervisor_callback_r02_2.py`: **11/11 PASS** (`EXIT_CODE=0`)
- **Total**: **29/29 PASS**, zero skipped.
