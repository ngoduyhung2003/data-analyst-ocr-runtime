# DA-B3-TC-E02-ANTIGRAVITY-R01 — Isolated Trusted Capture Authority Closure

- **Date:** 2026-12-29 (ICT) | Master Timeline V2.0 / B3
- **Scope Status:**
  - Isolated Capture-Sign-Verify Runtime, Custody Policy Gate, Anti-Replay & GAS Handoff Contract: **`PASS_ISOLATED` (16/16)**
  - Historical R17 (`63/63`), Exchange Document Authority R01 (`46/46`), Range 206 (`54/54`): **Preserved unchanged (not re-run; byte-identical pins verified)**
  - TC01–TC02: **`PARTIAL`** (unchanged; no live SANDBOX execution)
  - TC03 / `TC-E02` Real Custody Independence (`REAL_ROOT`): **`BLOCKED`** (`REAL_ROOT = null`, Production: **`HOLD`**)

## Replay Command (Offline, Node.js v24 + Python 3 stdlib)
From the extracted archive root:
```bash
sha256sum -c SHA256SUMS.txt
node test/trusted_capture_authority.test.js
```

## Minimum Missing Conditions to Accept One Real BCTC
1. **Independent Capture Runtime Principal & Immutable Version Pin:** Provision an authorized runtime isolated from SANDBOX Apps Script mutable `HEAD`, workbook/queue Owner mutability, and local single-user Windows edits (e.g., an Owner-authorized immutable CI/OIDC or separate service-account runtime executing a reviewed, SHA-256-pinned commit of `src/trusted_capture_runtime.js` + pinned HNX/Range/Proof-Store modules — zero blind-signing API).
2. **Out-of-Band `REAL_ROOT` Provisioning & Owner Approval:** Generate the real Ed25519 keypair strictly inside that independent custody boundary (never synthetic, never single-user DPAPI/CNG/TPM, never caller-supplied), review and pin the public key out-of-band into `REAL_ROOT` with explicit Owner sign-off.
3. **One Bounded Fresh Official Capture (<= 24h):** Run one authorized capture against live official `hnx.vn`, `vsdc.vn`, `www.hnx.vn`, and `owa.hnx.vn` (honest HTTP 200 or HTTP 206 Range 524,288B with strong ETag + `If-Match`), verifying `compare_exchange_directories.py`, `HnxChainR02.gs`, immutable SQLite readback, and 24h freshness.
4. **Reviewed Scoped Admission Seam (Separate Gate):** Only after real Exchange Document Authority PASS, implement and approve a scoped admission bridge preserving existing Worker lease, row identity, and R17 binding without bypassing `provider.js` or conflating Exchange Document Authority with Issuer Authority / financial verification.

## 2026-12-30 — TC-E06/E07 isolated patch (current)
This section and CHECKPOINT.md supersede the historical 2026-12-29 replay and code-pin claims above and in the original Architecture/Threat Model. The original Antigravity candidate remains intact; this copy has the scoped patch only.
```bash
sha256sum -c SHA256SUMS.txt
node test/trusted_capture_authority.test.js
node test/persistent_replay_ledger.test.js
```
Current direct evidence: verifier suite 22/22; targeted ledger suite 8/8. Mandatory external configuration, persistent transaction replay ledger and expanded 22-file pin are implemented in isolated code. Real trust root remains null; no Windows, LIVE, or production acceptance. See CHECKPOINT.md for limitations, real gates, and next actions. The original Windows inventory and test log are historical Antigravity reports, not independently reproduced Windows evidence.
