# PROPOSAL CONTROLLER BRIDGE R01 — ISOLATED OFFLINE SANDBOX

- **Project**: AI AGENT BRIDGE | **Checkpoint**: `D3.6c3b` | **Task ID**: `AB84D-PROPOSAL-CONTROLLER-BRIDGE-R01`
- **Final Status**: **`PASS_SANDBOX_SCOPED`**
- **LIVE_AUTHORIZATION**: `DISABLED` (Zero real GitHub requests, zero real AgentAPI dispatches, zero real Owner Permit issuance, Runtime R04 immutable `230/230`).

## 1. Architecture & Trust Boundary
Pipeline exercised end-to-end inside an isolated offline sandbox:
`Synthetic Proposal Ingress` → `ProposalRegistry (R02.1)` → `ProposalAdmissionGate (R03)` → `ProposalHandoffAdapter (handoff_sessions)` → `Isolated Copy of R04 UnifiedController / AuthorityStore / AttemptJournal / UnifiedWatcher / AgentAPIDispatchAdapter / operational_lifecycle_hooks` (mocked HTTPS & subprocess boundaries) → `Verified Result & Lifecycle Archives`.

- **Authority Boundary**: Uses `SyntheticMockOwnerVerifier` (`OFFLINE_SYNTHETIC_MOCK_NOT_REAL_OWNER`) exclusively in sandbox mode; `production_mode=True` explicitly rejects synthetic mock authority (`SYNTHETIC_MOCK_AUTHORITY_FORBIDDEN_IN_PRODUCTION`). All bridge records enforce `CHECK (live_authorized = 0)` and `CHECK (dispatch_authorized = 0)`.
- **Why R04 Two-Step A/B Semantics Are Used**: Unmodified R04 `owner_review.make_plan()` and `UnifiedController` strictly require a 2-step `('A', 'B')` synthetic `echo_ping` plan. In this offline integration sandbox, both fixture steps belong strictly to **one synthetic integration test** verifying R04's unmodified causal A → B ordering (`A=RELEASED` before `B` starts → `COMPLETE`) without modifying R04 or creating an R05 derivative. Never generalize one real task into two real executions in production.

## 2. Proposal-to-Session Binding & State Transition Contract
- `handoff_sessions` (validated via canonical DDL SHA-256 + PRAGMA):
  - `UNIQUE(task_id)`, `UNIQUE(session_id)`, `UNIQUE(permit_id)`, `FOREIGN KEY(task_id) REFERENCES admissions(task_id)`.
  - `proposal_binding_sha256 = sha256(canonical_json({repository_id, issue_id, task_id, payload_sha256, canonical_digest, expires_at, permit_id, session_id, plan_sha256}))`.
- **Transitions**:
  - `ADMITTED_NON_EXECUTABLE_CANDIDATE` → `HANDOFF_RESERVED` → `COMPLETE_MOCKED` (only after Controller `COMPLETE` + verified archive SHA-256s).
  - Crash after `HANDOFF_RESERVED`, Controller HALT/mismatch, archive integrity failure, or readback failure → `HALT_UNCERTAIN_NO_RETRY` (permanent fail-closed, `0` retries, `0` re-execution).

## 3. Dependency Manifest
- `proposal_registry.py`, `admission_gate.py`, `test_admission_gate_r03.py` from Admission Gate R03 (`74e7a977843217341a5811d75acb293f2c3ac2a0cc9b58022fc5d2fd0dd3c7c7`).
- `test_admission_gate_r02.py` recovered from Admission Gate R02 (`535dba0f89cd6db5beb62508d64940b4706ef59bc34557f9166fbf1f7433345a`).
- `r04_runtime/` isolated read-only copy of required modules from Runtime R04 (`19480fa6039fcb0ede16ece4bfe3d142a3738a085fcd0066912375a37835b926`, original R04 untouched `230/230`).
- `offline_test_guard/sitecustomize.py`: Hardened on Windows to inspect both `args[0]` (`executable`) and `args[1]` (`cmd` list) on `subprocess.Popen` audit events so `agentapi` invocations are blocked reliably on Windows Python 3.15.

## 4. Test Results (Offline Guard Active)
- Preserved Admission Gate R03 suite (`test_admission_gate_r03`): **37/37 PASS** (`ACTUAL_EXIT_CODE=0`, `test_admission_gate_r03_in_bridge.log`).
- Proposal Controller Bridge R01 suite (`test_proposal_controller_bridge_r01`): **16/16 PASS** (`ACTUAL_EXIT_CODE=0`, `test_proposal_controller_bridge_r01.log`).
- Combined: **53/53 PASS**, `0` real GitHub requests, `0` real AgentAPI dispatches, `0` retries.

## 5. Residual Limitations
- Mocked external boundaries only (`SyntheticMockOwnerVerifier`, `_ScriptedHTTPSConnectionFactory`, mocked `subprocess.run`).
- Real foreground Owner Permit integration and automated Supervisor callback remain `NOT_TESTED` / `NOT_IMPLEMENTED`.
- `test_admission_gate_r03.py:test_28_r02_evidence_unchanged` checks the local Windows R02 evidence ZIP path (preserved verbatim from Gate R03); all 16 new bridge tests in `test_proposal_controller_bridge_r01.py` are 100% portable with zero hardcoded Windows paths.
