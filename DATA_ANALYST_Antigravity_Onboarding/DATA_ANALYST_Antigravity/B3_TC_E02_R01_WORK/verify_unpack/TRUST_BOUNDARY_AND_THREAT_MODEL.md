# Trust Boundary & Threat Model — DA-B3-TC-E02-ANTIGRAVITY-R01

Date: 2026-12-29 (ICT) | Task: `DA-B3-TC-E02-ANTIGRAVITY-R01` | `REAL_ROOT = null`

## 1. Observed Resource & Identity Inventory (Factual Evidence)

| Dimension | Observed Reality | Evidence Source |
|---|---|---|
| OS / Host | Windows 11 (`Windows-11-10.0.22000-SP0`, `AMD64`) | `platform.platform()` |
| Windows Principal | Single standard user `laptop-tc7cenai\asus-fpt`, SID `S-1-5-21-4289134530-110986745-2926543397-1001`, `IsAdmin=False`, only `SeChangeNotifyPrivilege` enabled | `whoami /user /priv`, `WindowsPrincipal` |
| Python | `3.15.2` (`python` & `python3` both callable via `spawnSync`), stdlib only (`ssl`, `hmac`, `hashlib`, `sqlite3`, `ctypes`, `urllib`); no `cryptography`/`nacl` | Local discovery |
| Node.js | Portable workspace `v24.24.0` (`TOOLS/node-v24.24.0-win-x64/node.exe`), `node:crypto` Ed25519 + SHA-256 + WebCrypto + `node:sqlite` verified | `node:crypto` roundtrip |
| OS Key Storage / Hardware | `DPAPI` (`System.Security.Cryptography.ProtectedData`) loaded; `CNG` `Microsoft Software Key Storage Provider` present; hardware **TPM 2.0** (`AMD`, v3.47.0.5, `Is Initialized: True`) present via `tpmtool getdeviceinformation`; `Get-Tpm` unavailable without Admin; `docker` missing; `wsl` present | PowerShell / `tpmtool.exe` |
| SANDBOX Apps Script | Script `1kX633dtTQOEwzwTE1nvrCFZD49u1x0N14sXjyDFBdBgoYy4dCHmrH4PP` bound to Spreadsheet `1awaIB8ksA-qCaTaMO3zOoFFoSlmSLnl23peRPLsdZ24`, Editor mutable `HEAD`, `0` deployments, `0` archived versions, `0` triggers, Owner-only role; Drive sample file `Restricted` Owner-only | `DA_B3_TRUSTED_CAPTURE_RUNTIME_R01_EVIDENCE.zip` (`DIRECT_UI_OBSERVATIONS.json`, `REPORT.md`) |
| Workspace Input Integrity | `DA_B3_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206_ISOLATED.zip` (`36/36` SHA-256 match); `DA_B3_TRUSTED_CAPTURE_RUNTIME_R01_EVIDENCE.zip` (`5/5` SHA-256 match); `MASTER HANDOVER V1.3` and `DATA_ANALYST_CAPABILITY_REGISTRY_V1.3.md` not present in local workspace | Local SHA-256 verification |

## 2. Six Trust Boundary Questions (With Observed Evidence)

1. **Who can modify the collector?**
   - In SANDBOX GAS: The Owner account edits mutable `HEAD` directly (`deployments_active: 0`, `deployments_archived_visible: 0`).
   - On local Windows: Any process under standard user `laptop-tc7cenai\asus-fpt` can modify workspace source files.
2. **Who can modify the receipt / evidence store?**
   - In SANDBOX Drive/Sheets: The same Owner account owns the bound spreadsheet and restricted Drive files.
   - On local Windows: Any process under the same user SID can write files unless cryptographically authenticated against an out-of-band root.
3. **Who can sign?**
   - Currently **no independent signer exists** (`REAL_ROOT = null`).
   - While Windows has DPAPI, CNG Software KSP, and AMD TPM 2.0, **every process running under the single standard user `asus-fpt` shares the same user security boundary**. DPAPI/CNG/TPM under one user prevents key export to another machine/user, **not** signing-oracle misuse or collector tampering by another process under `asus-fpt`.
4. **Who can replace the trust root?**
   - `REAL_ROOT` lives in `src/exchange_document_authority.js:45` (`null`). On this single-user host, the same principal can edit both collector and verifier code; therefore local custody alone cannot establish an independent `REAL_ROOT`.
5. **Can the signing runtime independently verify data origin?**
   - **NO** if designed as a blind signing oracle receiving bytes/hashes from Apps Script.
   - **YES (at architecture/protocol layer)** when designed as a **self-observing capture-and-sign runtime** (`src/trusted_capture_runtime.js`) that performs its own TLS-verified, non-redirecting fetches against hard-pinned official origins (`hnx.vn`, `vsdc.vn`, `www.hnx.vn`, `owa.hnx.vn`), runs `compare_exchange_directories.py`, `HnxChainR02.gs`, `RangeCoreR01.gs`, `AcquisitionCoreR01.gs`, writes and reads back the immutable SQLite Proof Store, and seals its Ed25519 key inside the runtime closure with zero blind-signing API.
6. **Can an untrusted process fabricate evidence and ask for a signature?**
   - **Blocked in isolated implementation:** `src/gas_handoff_boundary.js` and `src/trusted_capture_runtime.js` hard-reject any caller-supplied bytes, hashes, headers, receipts, signatures, trust roots, or authority overrides (`BLIND_SIGNING_FORBIDDEN`).
   - **Still blocked at real-custody layer (`TC03`):** Until the capture runtime executes under an OS/cloud principal separated from Editor/Queue/Verifier mutability and its public key is provisioned out-of-band, `REAL_ROOT` MUST stay `null`.

## 3. Adversarial Threat Matrix (Verified 16/16 Offline)

| # | Threat | Enforcement Mechanism | Verified Error / Invariant |
|---|---|---|---|
| 1 | Forged receipt | Ed25519 detached sig on canonical bytes (`exchange_document_authority.js` + `trusted_capture_verifier.js`) | `ATTESTATION_SIGNATURE_INVALID`, `CUSTODY_SIGNATURE_INVALID`, `CUSTODY_ENVELOPE_NON_CANONICAL` |
| 2 | Collector self-authorization / blind signing | Sealed key closure (no `sign()`/`signHash()`), strict `validateGasCaptureJobRequest` allowlist + TLS/redirect policy | `BLIND_SIGNING_FORBIDDEN`, `GAS_HANDOFF_ROW_NOT_FRESH_UNBOUND`, `CAPTURE_TLS_OR_REDIRECT_POLICY` |
| 3 | Trust root substitution & Windows/Owner/Synthetic promotion | `REAL_ROOT === null`, forbidden root keys in bundle/input, `evaluateRealRootCustodyPolicy` | `TRUST_ROOT_NOT_CONFIGURED`, `TRUST_ROOT_SUBSTITUTION_BLOCKED`, `CUSTODY_INDEPENDENCE_UNVERIFIED`, `SYNTHETIC_KEY_CANNOT_PROMOTE_TO_REAL_ROOT` |
| 4 | Post-signing data tamper | Cross-bound `receiptSha256`, SQLite `readSnapshot` manifest pin + object digest checks + non-quiescent `-wal` check | `CUSTODY_RECEIPT_BINDING_MISMATCH`, `OBJECT_SET_OR_MANIFEST_MISMATCH`, `DB_NOT_QUIESCENT` |
| 5 | Replay & staleness | Single-use `replayLedger` (`receiptSha256`, `captureNonce`, `rowHash:snapshotPin`), 24h strict horizon, future-publication check | `RECEIPT_REPLAY_DETECTED`, `CUSTODY_ROW_HASH_MISMATCH`, `CUSTODY_ENVELOPE_STALE_OR_FUTURE`, `CAPTURE_PUBLICATION_IN_FUTURE` |
| 6 | Runtime confusion | `runtimeCodePin` SHA-256 over 13 reviewed files, `custodyClass` check, lane match across both envelope & R01 receipt | `RUNTIME_IDENTITY_MISMATCH`, `CUSTODY_CLASS_MISMATCH`, `ATTESTATION_SCOPE_OR_PIN` |
| 7 | Exchange Document Authority -> Issuer Authority escalation | Hard-pinned `scope === 'EXCHANGE_DOCUMENT_ONLY'`, locked output `issuer_authority: 'UNVERIFIED'` | `CUSTODY_SCOPE_INVALID`, `issuer_authority === 'UNVERIFIED'` |
| 8 | Provider or Queue Admission bypass | Unmodified `provider.js` & `queue_admission.js` remain fail-closed even on valid synthetic capture | `provider_ready === false`, `openProvider().ok === false`, `previewAdmission().status === 'BLOCKED'` |
