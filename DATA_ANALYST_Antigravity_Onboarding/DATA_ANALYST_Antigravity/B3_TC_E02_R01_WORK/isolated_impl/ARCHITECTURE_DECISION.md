# Architecture Decision — DA-B3-TC-E02-ANTIGRAVITY-R01

## Selected Option (Implemented in Isolated Workspace)

**Self-Observing Capture-and-Sign Authority Boundary (Additive Sibling Modules, Synthetic Lane Only, `REAL_ROOT = null`)**

Reuses **100% byte-identical** modules from `DA_B3_EXCHANGE_DOCUMENT_AUTHORITY_R01_RANGE_206_ISOLATED.zip`:
- `src/exchange_document_authority.js`, `src/range_pdf_transport.js`, `src/compare_exchange_directories.py`
- `legacy/gate/proof_store.js`, `legacy/gate/real_archive.js`, `legacy/gate/real_authority_gate.js`, `legacy/gate/provider.js`
- `legacy/queue/queue_admission.js`
- `legacy/hnx/{IRRegistryProvider,HnxProfileReader,HnxDisclosureChain,HnxChainR02}.gs`
- `legacy/acq/{AcquisitionCoreR01,RangeCoreR01}.gs`

Adds 3 strictly additive modules (zero changes to existing files, zero new Workers, zero edits to R17):
1. `src/gas_handoff_boundary.js` — Strictly limits Apps Script -> Capture Runtime messages to fresh unbound queue job descriptors (`DA_GAS_CAPTURE_JOB_REQUEST_R01`); rejects all caller-supplied bytes/hashes/receipts/roots; projects verified results to read-only non-promoting summaries (`DA_GAS_CAPTURE_SUMMARY_R01`).
2. `src/trusted_capture_runtime.js` — Sealed Ed25519 runtime closure with NO blind-signing API. Self-executes policy-checked HNX/VSDC/profile/(302)/article/PDF (HTTP 200 or HTTP 206 Range 524,288B strong ETag + `If-Match`) capture, runs pinned directory/chain/range/future-publication checks before writing immutable SQLite Proof Store, reads back `snapshotPin`, and signs canonical R01 receipt + `DA_TRUSTED_CAPTURE_ENVELOPE_R01` (binding `runtimeCodePin`, `custodyClass`, `captureNonce`).
3. `src/trusted_capture_verifier.js` — Keeps `REAL_ROOT = null`, enforces `evaluateRealRootCustodyPolicy` (explicitly rejecting Windows same-user DPAPI/CNG/TPM, mutable GAS HEAD, Owner-asserted keys, blind signers, and synthetic keys), validates `runtimeCodePin`, enforces single-use anti-replay ledger, and delegates full verification to unmodified `exchange_document_authority.js`.

## Rejected Alternatives & Reasons

| Alternative | Decision | Evidence-Based Reason for Rejection |
|---|---|---|
| **A1: Sign inside SANDBOX Apps Script (Script Properties / HEAD)** | REJECTED | SANDBOX Apps Script is mutable `HEAD` (`0` deployments, `0` versions) controlled by the exact same Owner principal who owns Sheets/Drive/Queue. Zero trust separation. |
| **A2: Local Blind Signing Oracle (Apps Script sends bytes/hashes to Windows signer)** | REJECTED | Violates core boundary: an untrusted collector could fabricate HTML/PDF/hashes and obtain a valid signature without independent origin/TLS verification. |
| **A3: Promote Windows DPAPI / CNG / TPM 2.0 on current single-user laptop to `REAL_ROOT`** | REJECTED | Host runs under a single standard user (`laptop-tc7cenai\asus-fpt`, `IsAdmin=False`). Same-user processes share signing access and file edit rights. Key store/TPM protects export, not same-user signing oracle or collector/verifier tampering. |
| **A4: Paid Cloud KMS / New Cloud Worker / New GCP Deployment** | REJECTED | Explicitly prohibited by task restrictions (`Không bật Billing hoặc mua Cloud KMS`, `Không tạo Worker, trigger hoặc spreadsheet mới`, `0 USD`). |
| **A5: Modify R01 verifier to weaken HTTP 200/206 or accept self-signed roots** | REJECTED | Forbidden; all historical R01 & Range-206 gates remain byte-identical and fail-closed. |
