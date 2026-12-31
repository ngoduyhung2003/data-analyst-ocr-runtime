# AB84D — TRUSTED LAUNCHER REPORT (R01)

**PROJECT:** AI AGENT BRIDGE  
**TASK_ID:** `AB84D-CAS-R01-TRUSTED-LAUNCHER`  
**CHECKPOINT:** D3.6c3b / M8 PARTIAL / LIVE DISABLED  
**BASELINE:** `AB84D_CAS_R01_PROCESS_AUDIT_EVIDENCE.zip` (`011e95181048c0c5d900634419f12790cdb839deecee0fc3e88ab6098edaf5bd`, `29/29` verified, `64/64` historical evidence preserved)

---

## 1. Status Classification (Distinguished Strictly)

| Scope | Status | Evidence Basis |
|---|---|---|
| Isolated Permit Binding, Durable Journal & Mock Launcher (TL01–TL09, TL12) | **`PASS_ISOLATED`** | `12/12` TL01–TL12 PASS (`EXIT_CODE=0`), `10/10` baseline `test_security.py` PASS (`EXIT_CODE=0`), `64/64` historical logs preserved untouched. |
| Same-Host Windows Process Identity & NTFS DACL Enforcement (TL10, TL11 same-account) | **`PASS_WINDOWS_SCOPED`** | Real Win32 `OpenProcessToken` / `GetTokenInformation` (`S-1-5-21-4289134530-110986745-2926543397-1001`, Medium IL, non-elevated) + real NTFS `icacls` read-only & `DENY` ACE enforcement (`WinError 5`). |
| Cross-Account OS Identity Isolation (TL11 independent second OS user) | **`BLOCKED` (`BLOCKED_OS_IDENTITY_ISOLATION`)** | No independent second Windows OS user credential/session is provisioned; creating accounts or elevating privileges is prohibited. Never faked as PASS. |
| Same-User Local Rollback Without Independent Anchor (TL08 unanchored mode) | **`UNVERIFIED` / Honest Limitation** | Rollback IS detected when an independent monotonic anchor exists (`JOURNAL_ROLLBACK_DETECTED`); without a separately protected anchor, explicitly reported as `ROLLBACK_UNPROTECTED_NO_INDEPENDENT_ANCHOR`. |
| **Overall Task Status** | **`PARTIAL`** | All isolated & same-host Windows gates PASS; cross-account OS identity isolation remains `BLOCKED_OS_IDENTITY_ISOLATION`; live GitHub credentials & LIVE remain DISABLED. |

---

## 2. Architecture & Unmodified Baselines

- **Unmodified Core Baseline Files (byte-exact pins enforced by `TrustedRegistryLauncher`):**
  - `registry_schema_v2.py`: `18c3018e2dc1126454be81936244e02b999796629800a709e49baf4f2ca41c85`
  - `github_client.py`: `5daaf9bc54124052a8a692f0f53f4dde4de363f9624eded56e37045cad6feec7`
  - `cas_binding.py`: `a21fb6f8b0bd40d9d2ecb44239bbfb3c928828948179b8cdadd8cfd8c8c0c196`
  - `process_gate.py`: `891393426f9dd5568f92d157671a8d54ace341e3d70b977301cd39d8038fb818`
  - Frozen Runtime R05.3 `SHA256SUMS.txt`: `962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745`
- **New Isolated Modules (No rewrite of CAS Binding, GitHub Client, or Registry Core):**
  1. `windows_security_gate.py` — Real Win32 token inspection (`TokenUser`, `TokenElevation`, `TokenIntegrityLevel`), NTFS owner SID & `icacls` DACL checks, reparse-point blocking, Queue-isolated environment builder & leak guard, and workspace-scoped real NTFS access-denied probe.
  2. `durable_permit_journal.py` — HMAC-SHA256 + canonical SHA-256 sealed permit contract (binding `permit_id`, `repository`, `branch`, `path`, `expected_blob_sha`, `payload_sha256`, `operation_type`, `issued_at`, `expires_at`, `max_writes=1`, `live_authorized=False`, `dispatch_authorized=False`), SQLite `BEGIN IMMEDIATE` + `PRAGMA synchronous=FULL` atomic consumption, hash-chained `journal_events` tamper detection, independent monotonic anchor rollback detection, and `HOLD_UNCERTAIN` / `RESERVED_IN_FLIGHT` no-retry persistence.
  3. `trusted_worker.py` — Subprocess mock worker receiving sealed permit + mock credential via anonymous stdin pipe only, re-verifying Windows context, Queue env isolation, permit binding, and atomic journal consumption BEFORE invoking unchanged `admitted_mock_binding` + `PersistentRegistryV2.append_once` + `verify_readback` under active socket/opener blocks.
  4. `trusted_launcher.py` — Parent launcher enforcing immutable source SHA-256 pins, Windows process identity, NTFS ACL checks, pre-launch journal & permit validation, Queue-isolated env construction, and stdin-pipe subprocess invocation.
  5. `test_trusted_launcher.py` — 12 acceptance tests covering TL01–TL12 (`EXIT_CODE=0`).

---

## 3. Acceptance Criteria Matrix (TL01–TL12)

| Criterion | Test Method | Result | Scope |
|---|---|---|---|
| **TL01** Valid permit accepted | `test_tl01_valid_permit_accepted` | **PASS** | `PASS_ISOLATED` |
| **TL02** Tampered payload/permit rejected before PUT | `test_tl02_tampered_payload_or_permit_rejected_before_put` | **PASS** | `PASS_ISOLATED` |
| **TL03** Wrong repository/branch/path rejected | `test_tl03_wrong_repository_branch_or_path_rejected` | **PASS** | `PASS_ISOLATED` |
| **TL04** Wrong expected Blob SHA rejected | `test_tl04_wrong_expected_blob_sha_rejected` | **PASS** | `PASS_ISOLATED` |
| **TL05** Expired / future permit rejected | `test_tl05_expired_permit_rejected` | **PASS** | `PASS_ISOLATED` |
| **TL06** Consumed permit not reused (success/lost ACK/crash/concurrent) | `test_tl06_consumed_permit_reused_lost_ack_crash_and_concurrent` | **PASS** | `PASS_ISOLATED` |
| **TL07** Missing/tampered journal fails closed (no recreate) | `test_tl07_missing_or_tampered_journal_fails_closed` | **PASS** | `PASS_ISOLATED` |
| **TL08** Rollback detected w/ anchor & honest limitation w/o anchor | `test_tl08_journal_rollback_detection_and_honest_limitation` | **PASS** | `PASS_ISOLATED` |
| **TL09** Queue credentials not inherited | `test_tl09_queue_credentials_not_inherited` | **PASS** | `PASS_ISOLATED` |
| **TL10** Windows process identity verified & bad context denied | `test_tl10_windows_process_identity_verified_and_invalid_rejected` | **PASS** | `PASS_WINDOWS_SCOPED` |
| **TL11** Real NTFS ACL access test + honest OS isolation status | `test_tl11_real_windows_ntfs_acl_enforcement_and_os_isolation_status` | **PASS (same-account) / BLOCKED (cross-account)** | `PASS_WINDOWS_SCOPED` + `BLOCKED_OS_IDENTITY_ISOLATION` |
| **TL12** Zero real network requests & immutable pins | `test_tl12_zero_real_network_and_immutable_pins` | **PASS** | `PASS_ISOLATED` |
