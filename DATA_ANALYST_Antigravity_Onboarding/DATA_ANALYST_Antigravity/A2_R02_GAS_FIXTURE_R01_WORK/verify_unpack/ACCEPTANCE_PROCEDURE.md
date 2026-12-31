# SANDBOX ACCEPTANCE & ROLLBACK PROCEDURE — DA-A2-R02-GAS-FIXTURE-R01

**Target executor:** Work A2 (on existing authorized A2 SANDBOX only, after Supervisor approval).
**Scope:** Real Google Apps Script V8 runtime + real Script Properties + real Google Sheets bounded scratch-range roundtrip with 100% synthetic transport (**0 SSI calls, 0 Gemini calls, 0 external network calls, 0 triggers, 0 new sheets/rows**).

---

## Phase 1 — Preflight (Read-Only)
1. Complete every item in `PREFLIGHT_CHECKLIST.md`.
2. Execute `daA2R02FixturePreflight(cfg)` where `cfg` pins `expectedSpreadsheetId` to the SANDBOX spreadsheet ID and points `scratchBinding` to the authorized empty scratch ranges.
3. Archive the verbatim GAS execution log showing `ok: true`, `blockers: []`, `writesPerformed: 0`, `networkCalls: 0`.

## Phase 2 — Invocation 1: `daA2R02FixturePersist(cfg)`
1. Invoke `daA2R02FixturePersist(cfg)` as a standalone GAS execution.
2. Verify in returned JSON and Apps Script execution log:
   - `ok === true`, `phase === "PERSIST"`
   - `directory.covered === 2269`, `directory.readbackRecords === 2269`, `directory.chunks === 5`, `directory.bytes === 29679`
   - `checkpoint.runs === 1`, `checkpoint.used === 2`, `checkpoint.finished === 1`, `checkpoint.planned === 8`, `checkpoint.stopReason === "HTTP_503"`
   - `transport.invocationDirCalls === 1`, `transport.invocationOhlcCalls === 2`, `transport.unexpectedNetworkCalls === 0`, `transport.blockedGeminiCalls === 0`
3. Independently inspect SANDBOX Script Properties and Sheets:
   - Confirm only `DA_A2_R02_FIXTURE_R01_*` keys were added; pre-existing keys (`DA5_SCAN_CHECKPOINT`, `DA5_SSI_SCAN_DAY`, etc.) are unchanged.
   - Confirm only cells inside `cacheRange` and `scanRange` were written; no new sheet tab was created; physical row count did not change.

## Phase 3 — Invocation 2 (Independent Execution): `daA2R02FixtureResume(cfg)`
1. Start a **separate, independent** GAS execution invoking `daA2R02FixtureResume(cfg)` (no shared in-memory state with Phase 2).
2. Verify in returned JSON and Apps Script execution log:
   - `ok === true`, `phase === "RESUME"`
   - `directory.restoredCount === 2269`, `directory.invocationDirCalls === 0`, `directory.cumulativeDirCalls === 1`
   - `checkpoint.runs === 2`, `checkpoint.used === 8`, `checkpoint.finished === 7`, `checkpoint.planned === 8`, `checkpoint.bytes <= 6000`
   - `receipts.ohlcRunRowCount === 2`, `receipts.summaryRowCount === 1`
   - `receipts.latestReceipt.fresh === 7`, `receipts.latestReceipt.requestAttempts === 8`, `receipts.latestReceipt.finished === 7`, `receipts.latestReceipt.dailyQuotaStatus === "DAILY_QUOTA_UNVERIFIED"`
   - `sheets.postResumeCreateFlag === false`
   - `transport.invocationOhlcCalls === 6`, `transport.cumulativeOhlcCalls === 8`, `transport.unexpectedNetworkCalls === 0`, `transport.blockedGeminiCalls === 0`
3. Inspect the actual Google Sheet cells in `cacheRange` and `scanRange` to confirm real Sheets Date/JSON serialization roundtrip matched R02 readback with zero mismatch.

## Phase 4 — Rollback with Ownership Guard & Readback: `daA2R02FixtureRollback(cfg)`
1. Invoke `daA2R02FixtureRollback(cfg)` as a standalone GAS execution.
2. Verify in returned JSON and Apps Script execution log:
   - `ok === true`, `phase === "ROLLBACK"`, `readbackConfirmed === true`
   - `remainingNamespaceKeys === 0`
   - `remainingNonEmptyScratchCells.cache === 0`, `remainingNonEmptyScratchCells.scan === 0`
   - `deletedPropertyKeys` ends with `DA_A2_R02_FIXTURE_R01_FIXTURE_OWNERSHIP` (deleted last).
3. Independently verify:
   - All pre-existing SANDBOX Script Properties keys/values are intact.
   - All cells outside `cacheRange` and `scanRange` are intact.
   - Remove `DA_A2_R02_GasFixture.gs` from the SANDBOX Apps Script project after archiving execution logs.

## Phase 5 — Stop Conditions & Failure Handling
- **STOP immediately** on any `DA_FIXTURE_*` error, `DA5_OHLC_READBACK_MISMATCH`, `DA5_OHLC_RUN_READBACK_MISMATCH`, unexpected `UrlFetchApp` attempt, or rollback readback error.
- If `persist` fails mid-execution after writing `FIXTURE_OWNERSHIP`, run `daA2R02FixtureRollback(cfg)` to clean up and confirm readback before reporting `BLOCKED`.
- Never rerun live SSI calls or touch production during fixture acceptance.

## Promotion Gate to `READY_FOR_APPROVAL` (G1 / G2 Closure)
This package achieves **PASS_ISOLATED** (offline Node V8) only. To promote SANDBOX fixture acceptance to `PASS_SANDBOX` / `READY_FOR_APPROVAL`:
1. Supervisor verifies package `SHA256SUMS.txt` and `MANIFEST.json`.
2. Work A2 verifies live SANDBOX `Mã.gs` / `SangLocThiTruong.gs` HEAD provenance (currently owner-supplied only, not independently matched to cloud HEAD).
3. Work A2 executes Phases 1–4 on real SANDBOX GAS runtime and archives real execution IDs, Properties capacity measurements, real Sheets Date/JSON readback evidence, and rollback readback receipt.
4. Only after `PASS_SANDBOX` on this zero-network fixture may Work A2 request separate approval for bounded live-SSI SANDBOX observation.
