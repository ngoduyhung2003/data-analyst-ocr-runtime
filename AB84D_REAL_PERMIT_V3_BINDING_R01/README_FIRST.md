# AB84D-REAL-PERMIT-V3-BINDING-R01

- **Checkpoint**: `D3.6c3b` (`MILESTONE: 8 — Autonomous Supervisor`)
- **Authorization**: `ISOLATED_OFFLINE_DEVELOPMENT` (`LIVE_AUTHORIZATION=DISABLED`)
- **Classification**: `PASS_ISOLATED`

## Phase A — R04 Authority Contract & Non-Circular Pre-Execution Ordering
Runtime R04 (`unified_live_candidate.py:166-170`, `owner_permit_issuer.py:383-417`) activates a `LIVE_BOUNDED` Permit on an initialized `READY_NO_DISPATCH` session BEFORE any Controller dispatch:
1. `ProvenanceStoreV3.register_proposal()` (`proposals.state = 'RESERVED'`).
2. R04 `AuthorityStore.initialize()` (`status = 'READY_NO_DISPATCH'`, zero execution).
3. R04 foreground Owner consent → `AuthorityStore.activate_permit()` (`status = 'LIVE_PERMIT_ACTIVE'`, steps `A`/`B` = `'NEW'`, `active_reservation = None`, zero execution).
4. `R04LivePermitVerifier.verify_activated_permit()` (`mode=ro`, `PRAGMA query_only=ON`) verifies all 16 `PERMIT_REQUIRED_FIELDS` (zero invented fields), rejects verification-only receipts (`VERIFICATION_ONLY_RECEIPT_FORBIDDEN`), rejects expired/consumed/forged permits, and persists `admissions` (`R04_AUTHORITY_DB_LIVE_BOUNDED`) + `handoff_sessions` (`HANDOFF_RESERVED`) in `ProvenanceStoreV3` BEFORE Controller dispatch.
5. Execution → V3 reconcile → `Publisher R01` → Transport → `Ingress R01` → `Callback Adapter R02.2.1` → Verified ACK.

## Phase D — Transport Readiness (`offline_only=False` Analysis)
- `publish_r04_session_callback(..., offline_only=False)` and `CallbackIngressReceiver(..., offline_only=False)` bypass only the `'onedrive'` substring guard while retaining canonical non-symlink/non-reparse path validation (`verify_canonical_path`), exclusive `'xb' + fsync` creation, `SAFE_TASK_ID_FILENAME_RE` (`<task_id>.callback.json` + `<task_id>.sha256` LF `0x0A`), duplicate/partial blockers, and rollback on second-file failure.
- **Five Distinct Trust States**:
  1. **Windows local publication**: exclusive write to `C:\Users\Asus-FPT\OneDrive\<pilot_folder>` (proves local disk write only).
  2. **OneDrive cloud commit**: remote upload by `OneDrive.exe` (NOT provable from local filesystem alone).
  3. **Supervisor cloud readback**: ChatGPT Master Supervisor / browser reads `<task_id>.callback.json` + `.sha256` from OneDrive Web Cloud and verifies SHA-256.
  4. **Local Python ACK**: `CallbackIngressReceiver` + `SupervisorCallbackAdapter R02.2.1` persists `INGESTED_ACKED` + `ACKNOWLEDGED` + HWM locally.
  5. **Actual ChatGPT receipt**: Supervisor confirms receipt & verified SHA-256 directly from Cloud without manual Evidence ZIP upload.
- **Remaining Blocker for Zero-Manual-ZIP Supervisor Receipt**: Requires explicit Owner approval for one bounded live OneDrive transport pilot (`offline_only=False`) + Supervisor Cloud-side readback.
