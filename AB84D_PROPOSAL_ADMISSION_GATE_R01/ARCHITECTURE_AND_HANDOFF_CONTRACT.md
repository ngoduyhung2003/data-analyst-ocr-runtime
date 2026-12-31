# PROPOSAL ADMISSION GATE R01 — ARCHITECTURE & CONTROLLER HANDOFF CONTRACT

**TASK_ID**: `AB84D-PROPOSAL-ADMISSION-GATE-R01` | **CHECKPOINT**: `D3.6c3b`  
**AUTHORIZATION**: `ISOLATED_OFFLINE_DEVELOPMENT` (Not integrated with Runtime R04)

## 1. Architecture & Trust Boundary
- **Registry Derivative (`proposal_registry.py`)**: Closes `REG-04` by executing `_verify_registry_meta(conn)` inside a `BEGIN` transaction in `get_by_task_id()`, preventing any readback on tampered `registry_meta`.
- **Admission Gate (`admission_gate.py`)**:
  - **Trusted Clock (`TrustedClock`)**: Production defaults to `SystemUtcClock` (`datetime.now(timezone.utc)`); callers cannot pass arbitrary timestamps into `admit()`.
  - **Independent Owner Verifier (`OwnerAuthorityVerifier`)**: Rejects `None`, booleans, raw strings, or regex-only permit IDs (`UNVERIFIED_PERMIT_AUTHORITY`). Offline testing uses `SyntheticMockOwnerVerifier` (HMAC-SHA256) explicitly tagged `OFFLINE_SYNTHETIC_MOCK_NOT_REAL_OWNER`.
  - **Atomic Single-Use Reservation**: Proposal readback, `registry_meta` check, historical ORCH07 exclusion, expiry check, independent permit verification, and `admissions` row insert all run inside a single `BEGIN IMMEDIATE` SQLite transaction (`WAL`, `synchronous=FULL`, `UNIQUE(task_id)`, `UNIQUE(permit_id)`).

## 2. SQLite Schema & State Transition Contract
- `registry_meta(id PRIMARY KEY CHECK(id=1), schema_version, repository_id)`
- `proposals(...)`: `status IN ('UNAPPROVED_PROPOSAL', 'HISTORICAL_TRANSPORT_EVIDENCE_ONLY')`
- `admissions(id, admission_schema_version, repository_id, issue_id, issue_number, task_id UNIQUE FK->proposals, payload_sha256, canonical_digest, permit_id UNIQUE, authorization_origin, binding_digest, status CHECK(IN ('ADMITTED_NON_EXECUTABLE_CANDIDATE', 'ADMISSION_UNCERTAIN_HALTED')), live_authorized CHECK(=0), dispatch_authorized CHECK(=0), admitted_at)`
- **Transitions**:
  - `UNAPPROVED_PROPOSAL` + valid independent permit -> `ADMITTED_NON_EXECUTABLE_CANDIDATE` (`live_authorized=False`, `dispatch_authorized=False`, `executable=False`).
  - `HISTORICAL_TRANSPORT_EVIDENCE_ONLY` -> permanently non-admittable (`HISTORICAL_EVIDENCE_NOT_ADMITTABLE`).
  - Any second admission attempt -> `DUPLICATE_ADMISSION_REJECTED` or `PERMIT_REPLAY_REJECTED`.
  - Crash/uncertain boundary (`ADMISSION_UNCERTAIN_HALTED`) -> permanently fail-closed (`ADMISSION_UNCERTAIN_NO_RETRY`); **never auto-retry**.

## 3. Future Controller Handoff Contract (Documentation Only — Not Implemented)
1. Controller receives `AdmissionCandidate` (`status == 'ADMITTED_NON_EXECUTABLE_CANDIDATE'`, `executable == False`).
2. Controller MUST reject any candidate whose `authorization_origin == 'OFFLINE_SYNTHETIC_MOCK_NOT_REAL_OWNER'` in production.
3. Controller independently issues/verifies a real foreground `OWNER_FOREGROUND_CONSOLE` `LIVE_BOUNDED` permit in `IndependentAnchor`, verifies `AuthorityStore`, and executes its own bounded `OperationalHTTPSWire` + `AgentAPIDispatchAdapter` lifecycle.
4. Admission Gate never touches `AuthorityStore`, `AttemptJournal`, GitHub, or AgentAPI.

## 4. Residual Limitations
- Only `SyntheticMockOwnerVerifier` is implemented in this offline package; real foreground Owner Permit verification remains inside Runtime R04 (`owner_permit_issuer.py`), which is untouched.
- Not integrated with Runtime R04 or any live polling loop.
