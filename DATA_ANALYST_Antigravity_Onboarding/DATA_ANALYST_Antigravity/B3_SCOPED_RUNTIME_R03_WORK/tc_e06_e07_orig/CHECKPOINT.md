# DA-B3-TC-E02-ANTIGRAVITY-R01 — TC-E06/E07 patch checkpoint
Date: 2026-12-30 ICT | Master Timeline V2.0 | B3 | Master Supervisor V1.3

**Outcome: PASS_ISOLATED for the targeted patch; TRUSTED_CAPTURE_AUTHORITY remains BLOCKED for real use.**

| Gate | Status | Evidence |
|---|---|---|
| TC-E06 persistent replay | PASS_ISOLATED | Full synthetic receipt denied after verifier recreation; SQLite unique receipt, nonce and row/snapshot binding; atomic commit/readback; 6 independent processes => one acceptance; 4 distinct receipts => 4 commitments; crash before commit rolled back; missing ledger fails closed. |
| TC-E07 reviewed runtime pin | PASS_ISOLATED (contract only) | Configuration required; no computed default; expected runtime ID; 22 source files in R02 pin; filesystem drift detected; no externally attested trusted deployment. |
| TC-E08 real custody & real verification | BLOCKED | Existing real verifier remains disabled; REAL_ROOT=null. No independent principal, independently controlled key/ledger, or LIVE attestation verified. |
| TC01/TC02 runtime | PARTIAL | Prior SANDBOX read-only report preserved; Windows runtime assertions not independently verified in this patch. |
| TC03 Trusted Capture Authority | BLOCKED | Independent trust boundary not established. |
| Provider / Queue Admission | BLOCKED | Unmodified fail-closed gates. |
| Production | HOLD | No production changes. |

## Evidence produced in this patch
- Original Antigravity archive SHA-256: e366dc439ab422a1a7c1a0dd5f7d1ed2e0b2152629e9f8a055ed56f08981bb81; original checksum list verified 33/33.
- Direct local execution: Node v24.24.0 and Python 3.12.16, Linux isolated workspace (not Windows).
- Affected candidate suite: 22/22, including inherited 16 assertions and 6 new tests. Replay primitive suite: 8/8 (30 total).
- HTTP 206 synthetic E2E: 16 parts, 7,868,701 bytes; strong ETag/If-Match and original signed Range-206 checks retained. Not a fresh official PDF.
- No historical R17/46/54 full regression rerun; byte-identical unaffected legacy and Exchange/Range sources checked via original archive.
- Zero LIVE / GAS / HNX / SSI requests; zero mutations to SANDBOX or production; zero real key generation, zero external service integrations or billing; existing isolated synthetic test signing only, never eligible for real root.
- No direct access to Windows Antigravity this turn: reused its existing candidate and historical evidence.

## Deployment contract (isolated only)
Verifier requires an exact operator-provided config containing expectedRuntimeCodePin, expectedRuntimeId, ledgerFile (absolute canonical path), ledgerId (64 lowercase hex). The runtime pin in evidence/reviewed_runtime_pin.json is an isolated Supervisor-generated review pin, NOT an independent trusted deployment attestation. Never derive the expected pin from the runtime under review during acceptance. The ledger must be provisioned explicitly once using initializeReplayLedger; opening cannot silently create/reset a missing file. A lifetime/retention or migration policy must not discard previously consumed entries. The caller must be controlled independently of the evidence bundle; the test config is not a deployment secret or trust root.

## Remaining limitations and next executable action
SQLite persistence protects process restarts and concurrent writers to the same DB, not malicious rollback or replacement by a principal with directory/DB write access. A copied older DB with identical ledger ID, multiple verifier DBs, mutable interpreter/PATH, in-process code substitution, executable/platform compromise, or mutable pin configuration are outside this isolated claim. Node/Python binary provenance, real trusted clock, Windows ACLs, ledger backup rollback resistance, durable independent receipt key custody, and versioned runtime have not been independently verified. SIGKILL probe is a Linux test; Windows compatibility is not claimed.

Use Antigravity's existing Windows workspace for a single read-only inventory of an already-authorized independent principal/runtime and separate storage/key custody; report concrete identities, versioned source/read-only config, ACL/ownership separation and existing signing capability without revealing keys. No new services, accounts, key generation, or permissions. If no qualifying runtime exists, record specific blocker and request a separate narrow policy/architecture decision; no LIVE before separately approved root provisioning and reviewed admission seam. Do not create a new Worker, R17 parser, or parallel project.

Historical R17 63/63, Exchange R01 46/46, RANGE 206 54/54 remain historical scoped PASS_ISOLATED, not new LIVE evidence. A2 and Master Timeline unchanged.
