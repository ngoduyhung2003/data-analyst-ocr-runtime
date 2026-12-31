# PREFLIGHT CHECKLIST — DA-A2-R02-GAS-FIXTURE-R01

**Scope:** Read-only verification by Work A2 on the existing authorized A2 SANDBOX **before** executing `daA2R02FixturePersist`.
**Hard limit:** Zero writes, zero SSI calls, zero Gemini calls, zero network calls, zero triggers, zero new sheets/rows.

## Gate P0 — Package & Source Provenance
1. Verify `SHA256SUMS.txt` against every file unpacked from `DATA_ANALYST_A2_R02_GAS_FIXTURE_R01_CANDIDATE.zip`.
2. Confirm `MANIFEST.json` provenance matches Supervisor-approved hashes:
   - Baseline `Mã.gs` (raw): `3ec177bb1db430fd26a9bde68282d8cf11909cf8d145d4e542222a506c1c71cb`
   - Baseline `SangLocThiTruong.gs` (raw): `7749592aa7b79c5b439e6ca0f59d30274e127a81046189bb4a358c8c0c6052d9`
   - `PATCH_FROM_OWNER_SOURCE.patch`: `22b59d9a4e34d5fc34676bc05b43ac313f2bd4fc48d5659828973048a4f02c2b`
   - Normalized R02 `SangLocThiTruong.gs`: `08477bffaa47ba5d4cd0580140436a1539306076dfe7765d06087725bb8fb6ba`
   - Normalized `Ma.gs` (unchanged): `0d6bcf7abe307c264634bc4e6163918a502e728c36ebcd2f5c968cfeef6425f0`
3. Confirm target Apps Script project is **SANDBOX only** (NOT production spreadsheet ID).

## Gate P1 — Scratch Binding Authorization (B03)
1. Confirm an **already-existing** scratch sheet exists in the SANDBOX spreadsheet (default name `A2_R02_FIXTURE_SCRATCH`, or explicitly passed via `configOverride.scratchBinding`).
2. Confirm **no new sheet creation** is needed (`insertSheet` is forbidden and hard-blocked).
3. Confirm physical sheet capacity covers both non-overlapping scratch ranges without inserting rows/columns:
   - `cache`: default `R1C1:R30C6` (`A1:F30`, 30 rows x 6 cols = `DA5_PRICE_COLUMNS`)
   - `scan`: default `R1C8:R60C16` (`H1:P60`, 60 rows x 9 cols = `DA5.columns`)
   - Physical sheet requires `getMaxRows() >= 60` and `getMaxColumns() >= 16`.
4. Confirm both `cache` and `scan` rectangles are **100% empty** before running `persist`.

## Gate P2 — Properties Namespace & Capacity Check (B01)
1. Confirm fixture namespace matches `/^DA_A2_R02_FIXTURE_[A-Z0-9_]{1,32}_$/` (default `DA_A2_R02_FIXTURE_R01_`).
2. Confirm **0 existing Script Properties keys** start with the target namespace.
3. Confirm Script Properties store has sufficient remaining capacity:
   - `existingBytes + projectedFixtureBytes (48,000) <= maxStoreBytes (500,000) - safetyMarginBytes (32,000)`.
4. Record a read-only backup list (key names + byte lengths, **never** secret values) of existing SANDBOX Script Properties prior to execution.

## Gate P3 — Automated Read-Only Preflight Execution
1. Add `DA_A2_R02_GasFixture.gs` as a separate script file in the existing SANDBOX Apps Script project (do **not** edit `Mã.gs` or `SangLocThiTruong.gs`).
2. Run `daA2R02FixturePreflight(configOverride)` with `expectedSpreadsheetId` set to the SANDBOX spreadsheet ID.
3. Require ALL of the following in the returned JSON / execution log:
   - `ok === true`
   - `blockers.length === 0`
   - `properties.capacityOk === true`
   - `properties.collidingNamespaceKeys.length === 0`
   - `sheets.cacheNonEmptyCells === 0`
   - `sheets.scanNonEmptyCells === 0`
   - `writesPerformed === 0`
   - `networkCalls === 0`
4. **STOP IMMEDIATELY** if any check returns `false` or throws. Do NOT proceed to `persist` until resolved.
