# DA-B3-TC-E08-ANTIGRAVITY-R01 — Read-Only Runtime, Key & Evidence Custody Verification

- **PROJECT:** DATA ANALYST
- **TASK_ID:** `DA-B3-TC-E08-ANTIGRAVITY-R01`
- **VERIFICATION_TIMESTAMP:** `2026-12-30T11:42:57+07:00` (ICT)
- **AUTHORIZATION:** `READ-ONLY VERIFICATION` (Master Timeline V2.0, MASTER HANDOVER V1.3, Project Instructions V3.3)
- **OVERALL_VERDICT:** **`BLOCKED_TRUSTED_CAPTURE_AUTHORITY`**
- **REAL_ROOT:** `null`
- **PROVIDER:** `BLOCKED`
- **PRODUCTION:** `HOLD` (`PRODUCTION_MUTATIONS: 0`)
- **ADDITIONAL_COST:** `0 USD`

---

## 1. Pre-Execution & Input Artifact Verification (Directly Observed)

- **Workspace verified:** `DATA_ANALYST_Antigravity` (existing local DATA ANALYST workspace; no access outside authorized workspace, no AI AGENT BRIDGE / CAD COPILOT access).
- **Duplicate active TC-E08 task check:** `ACTIVE_TC_E08_PROCESSES=0` (checked active `node.exe`/`python.exe`/`python3.exe` processes via `Win32_Process`, plus `0` active background tasks/subagents).
- **Historical test suites rerun:** `0` (preserved historical checkpoints: R17 `63/63`, Exchange Document Authority R01 `46/46`, HTTP 206 Range `54/54`, Antigravity TC-E02/E06/E07 `30/30 PASS_ISOLATED`).
- **Input artifacts status:**

| Artifact | Availability in Local Workspace | Observed Metadata / SHA-256 |
|---|---|---|
| `DATA_ANALYST_B3_TC_E02_ANTIGRAVITY_R01_CANDIDATE.zip` | **ACCESSIBLE** | `112,277` bytes; SHA-256 `e366dc439ab422a1a7c1a0dd5f7d1ed2e0b2152629e9f8a055ed56f08981bb81` |
| `DATA_ANALYST_B3_TC_E02_ANTIGRAVITY_R01_TC_E06_E07_PATCH.zip` | **MISSING_IN_LOCAL_WORKSPACE** | Referenced in inline 2026-12-30 checkpoint (`30/30 PASS_ISOLATED`); not recreated or fabricated |
| `DA_B3_TC_E08_RUNTIME_CUSTODY_CHECKPOINT_20261230.md` | **PROVIDED_INLINE_IN_PROMPT** (no local `.md` file) | Read directly from prompt attachment (dated `2026-12-30 ICT`) |
| `DA_B3_TRUSTED_CAPTURE_RUNTIME_R01_EVIDENCE.zip` | **ZIP_NOT_IN_ROOT; EXTRACTED_COPY_ACCESSIBLE** | Local extracted copy at `B3_TC_E02_R01_WORK/inputs/trusted_capture/`; `REPORT.md` SHA-256 `32001371b1a81b4df0e0e404c2020ff64f62b1a7a261640e69b34773ba52d8e8` |

---

## 2. Gate Verification Matrix

| Gate | Status | Direct Evidence | Remaining Gap |
|---|---|---|---|
| **G1 — Runtime Identity** | **`BLOCKED_RUNTIME_IDENTITY`** | Local Windows audit (`2026-12-30T11:42:57+07:00`): `ENABLED_LOCAL_USERS_COUNT=3`, `DATA_ANALYST_OR_SERVICE_MATCHES=0`; current interactive user is a member of local `Administrators` (`CURRENT_USER_IN_ADMINS=True`, `ADMIN_GROUP_MEMBERS_COUNT=2`, non-elevated split token at check time); `MATCHING_WINDOWS_SERVICES=0` (only built-in OS `VaultSvc` / screen `CaptureService_*`); `MATCHING_SCHEDULED_TASKS=0`; WSL has `0` distributions installed; Docker `MISSING`; Antigravity plugin accounts `0`; `gh auth status` shows active keyring session under Owner account with `repo` scope (write/push capability from same Windows session; token redacted, 0 API calls made). Historical direct UI evidence confirms SANDBOX Apps Script is mutable Editor `HEAD` (`0` deployments, `0` archived versions, `0` triggers, Owner-only). Historical GitHub read confirms existing OCR repo workflow has `contents:read` only for OCR tests, no capture authority identity. | No authorized, non-mutable runtime principal separated from collector, code editor, local Administrator, and queue Owner. |
| **G2 — Key Custody** | **`BLOCKED_KEY_CUSTODY`** | Direct read-only `ncrypt.dll` `NCryptEnumAlgorithms(..., NCRYPT_SIGNATURE_OPERATION)` on Windows 11 Build `10.0.22000`: `Microsoft Software Key Storage Provider` supports only `RSA, DSA, ECDSA, ECDSA_P256, ECDSA_P384, ECDSA_P521` (**0 Ed25519**); `Microsoft Platform Crypto Provider` (TPM 2.0) supports only `RSA, ECDSA, ECDSA_P256, ECDSA_P384, HMAC-SHA256` (**0 Ed25519**). Certificate stores: `CurrentUser\My` has `12` RSA/ECC certs (`0` Ed25519, `0` DATA ANALYST signing certs); `LocalMachine\My` has `0` certs. Only Node `v24.24.0` software `node:crypto` supports Ed25519 locally, with zero OS/hardware principal isolation. No external KMS/HSM/Vault provisioned or authorized. `0` keys created, `0` secrets read, `0` signing performed. | Neither Windows CNG Software KSP nor local TPM 2.0 supports Ed25519, and no independently governed Ed25519 signing custody exists separated from the code editor/Owner principal. |
| **G3 — Evidence Custody** | **`BLOCKED_EVIDENCE_CUSTODY`** | Direct `Get-Acl` inspection on workspace root `.`, `B3_TC_E02_R01_WORK/isolated_impl`, `B3_TC_E02_R01_WORK/isolated_impl/src`, and `DATA_ANALYST_B3_TC_E02_ANTIGRAVITY_R01_CANDIDATE.zip`: `OwnerRoleMatchesCurrentUser=True`; inherited ACEs grant `BUILTIN\Users: Allow FullControl` and `NT AUTHORITY\SYSTEM: Allow FullControl`. Current user is both file owner and member of local `Administrators`. Any process under the current user (or any local user via `BUILTIN\Users: FullControl`) can read, modify, delete, or overwrite SQLite proof stores and Persistent Replay Ledger files with older backups. Historical UI evidence confirms SANDBOX workbook and sample Drive archive share the same Owner-only plane. | No WORM/append-only or separately governed evidence/ledger storage; no anti-rollback boundary preventing file deletion or replay-ledger replacement with an older snapshot. |
| **G4 — Compatibility** | **`BLOCKED_INTEGRATION_CONTRACT`** (Prerequisite G1–G3 unmet) | Unmodified `src/exchange_document_authority.js:48,54` requires detached 64-byte **Ed25519** signature over canonical receipt bytes and out-of-band `REAL_ROOT`. Direct G2 check proved Windows CNG KSP and local TPM 2.0 (`Windows 11 Build 10.0.22000`) do **not** support Ed25519, creating a direct algorithm mismatch in addition to the missing G1–G3 custody boundaries. | Cannot integrate or promote `REAL_ROOT` until an authorized independent runtime plane satisfying G1–G3 with Ed25519 custody is selected and approved. |

---

## 3. Epistemic Classification (Strict Separation of Evidence)

### A. Directly Observed This Turn (`2026-12-30T11:42:57+07:00` ICT)
- Zero active duplicate TC-E08 `node`/`python` processes or background tasks.
- Local presence and SHA-256 of `DATA_ANALYST_B3_TC_E02_ANTIGRAVITY_R01_CANDIDATE.zip`; absence of `DATA_ANALYST_B3_TC_E02_ANTIGRAVITY_R01_TC_E06_E07_PATCH.zip` in local workspace.
- Windows local accounts (`3` enabled, `0` matching DATA ANALYST/service/capture naming), current user membership in local `Administrators` (`CURRENT_USER_IN_ADMINS=True`), `0` matching Windows Services, `0` matching Scheduled Tasks, `0` WSL distros installed, `0` Antigravity plugin accounts.
- `gh auth status`: active local keyring auth with `gist, read:org, repo` scopes (no network calls or workflow dispatch executed; personal account handle and token redacted).
- Windows `ncrypt.dll` `NCryptEnumAlgorithms` direct read-only output proving `0` Ed25519 support in both `Microsoft Software Key Storage Provider` and `Microsoft Platform Crypto Provider` (TPM 2.0) on Windows Build `10.0.22000`; `CurrentUser\My` (`12` RSA/ECC certs) and `LocalMachine\My` (`0` certs).
- Workspace NTFS ACLs via `Get-Acl`: current user is owner AND `BUILTIN\Users` has inherited `Allow FullControl` across workspace root, isolated implementation, and candidate zip.

### B. Historical Reports (Not Re-Executed This Turn)
- `DA_B3_TRUSTED_CAPTURE_RUNTIME_R01_EVIDENCE.zip` (`2026-12-29` direct UI observation): SANDBOX Apps Script `1kX633dtTQOEwzwTE1nvrCFZD49u1x0N14sXjyDFBdBgoYy4dCHmrH4PP` bound to `1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24`, mutable Editor `HEAD`, `0` deployments, `0` versions, `0` triggers, Owner-only workbook and sample Drive ACL.
- Inline `DA_B3_TC_E08_RUNTIME_CUSTODY_CHECKPOINT_20261230.md`: GitHub OCR runtime repo (`README` blob `9a942863...`, `.github/workflows/ocr-runtime-ci.yml` blob `76f09328...`) is OCR testing only (`contents:read`, 1-day artifact retention, no signing/attestation/anti-rollback storage).
- Historical `PASS_ISOLATED` checkpoints: R17 `63/63`, R01 `46/46`, Range 206 `54/54`, TC-E02/E06/E07 `30/30`.

### C. Unverified Items (Explicitly Not Claimed as Absent or Present)
- Contents of SANDBOX Script Properties (not opened; may contain secrets).
- Whether any non-local cloud account/KMS/service outside the current Windows host and inspected GitHub OCR repo exists in Owner's private infrastructure (not visible or authorized in current read-only scope).
- Exact internal diff inside `DATA_ANALYST_B3_TC_E02_ANTIGRAVITY_R01_TC_E06_E07_PATCH.zip` (file not present in local workspace; relied solely on checkpoint summary without speculating on code details).

### D. Hypotheses / Integration Analysis (Only Applicable After G1–G3 Approval)
- **Self-critique of local Windows alternatives:** Creating a second local Windows user or restricting NTFS ACLs on this laptop **cannot** close TC-E08 because `CURRENT_USER_IN_ADMINS=True` (the Owner/Editor principal can elevate to local `Administrators` and override any local user/ACL/service boundary) AND Windows CNG/TPM 2.0 on Build `10.0.22000` lacks Ed25519 support anyway.
- **Self-critique of existing GitHub OCR repo:** Reusing the Owner's personal GitHub repo without independent governance cannot by itself establish separation while the current Windows session holds a `repo`-scoped `gh` token for the same account, and the repo has no signing custody or anti-rollback ledger storage.
- **Minimal viable integration shape (when Master Supervisor & Owner authorize an external/independent custody plane):** Preserve unmodified `exchange_document_authority.js`, `range_pdf_transport.js`, `proof_store.js`, `real_archive.js`, `gas_handoff_boundary.js`, TC-E06 Persistent Replay Ledger, and TC-E07 Runtime Code Pin; only bind (1) an independently governed Ed25519 signing runtime (no blind-signing API) running a pinned immutable commit, (2) out-of-band provisioned `REAL_ROOT` public key, and (3) separately governed append-only/anti-rollback storage for Proof Store + Replay Ledger.

---

## 4. Mandatory Structured Conclusion

- **STATUS:** `BLOCKED_TRUSTED_CAPTURE_AUTHORITY`
- **CURRENT_CHECKPOINT:** `DA-B3-TC-E08-ANTIGRAVITY-R01` read-only verification complete (`2026-12-30T11:42:57+07:00` ICT). `G1=BLOCKED_RUNTIME_IDENTITY`, `G2=BLOCKED_KEY_CUSTODY`, `G3=BLOCKED_EVIDENCE_CUSTODY`, `G4=BLOCKED_INTEGRATION_CONTRACT`. Historical isolated gates (`R17 63/63`, `R01 46/46`, `Range-206 54/54`, `TC-E02/E06/E07 30/30`) preserved untouched; `REAL_ROOT=null`; `Provider=BLOCKED`; `Production=HOLD`.
- **NEW_EVIDENCE:**
  1. Direct Windows principal audit: `0` DATA ANALYST/service local accounts, `0` matching Windows Services/Scheduled Tasks, `0` WSL distros, `0` Antigravity plugin accounts, and **current interactive user is in local `Administrators` (`CURRENT_USER_IN_ADMINS=True`)** (defeating any local-only separation on this machine).
  2. Direct `ncrypt.dll` `NCryptEnumAlgorithms` audit on Windows 11 Build `10.0.22000`: **0 Ed25519 support** in both `Microsoft Software Key Storage Provider` and `Microsoft Platform Crypto Provider` (AMD TPM 2.0), plus `0` Ed25519 / DATA ANALYST signing certificates in `CurrentUser\My` (`12`) and `LocalMachine\My` (`0`).
  3. Direct NTFS ACL audit (`Get-Acl`): current user is file owner and `BUILTIN\Users` has inherited `Allow FullControl` on workspace, isolated code, and candidate artifacts (zero anti-rollback or custodian separation).
  4. Direct `gh auth status`: active local keyring session with `repo` scope on this exact Windows session (proving same-principal write reach over Owner repos unless independently governed).
- **ROOT_CAUSE:** The existing DATA ANALYST environment has **no execution plane, Ed25519 key custody, or evidence/replay-ledger storage independent of the Owner/Editor/local-Administrator principal**, and local Windows CNG/TPM 2.0 additionally lacks Ed25519 support required by the Authority Verifier.
- **REMAINING_BLOCKER:** `BLOCKED_RUNTIME_IDENTITY` (G1), `BLOCKED_KEY_CUSTODY` (G2), `BLOCKED_EVIDENCE_CUSTODY` (G3), and `BLOCKED_INTEGRATION_CONTRACT` (G4).
- **MINIMUM_INTEGRATION_CHANGE:** Zero code changes authorized now. Once an independent custody plane is approved by Master Supervisor & Owner, minimal integration keeps all existing R01/Range-206/R17/TC-E06/TC-E07 contracts intact and adds only: (a) non-blind Ed25519 signer binding inside the independent pinned runtime, (b) out-of-band `REAL_ROOT` public key pin, and (c) separately governed anti-rollback storage for Proof Store + Persistent Replay Ledger.
- **NEXT_EXECUTABLE_ACTION:** Escalate to **Master Supervisor & Owner** for a governance decision between:
  1. Provisioning/authorizing a distinct, independently governed runtime + Ed25519 custody + append-only evidence/ledger store (outside this single-Admin Windows host and mutable GAS HEAD, within approved cost/policy); **or**
  2. Formally defining an Owner-accepted bounded SANDBOX policy scope if zero-cost single-Owner infrastructure cannot supply cryptographic multi-party custody (without falsely promoting non-independent keys to `REAL_ROOT`).
- **ADDITIONAL_COST:** `0 USD`
- **PRODUCTION_MUTATIONS:** `0`
