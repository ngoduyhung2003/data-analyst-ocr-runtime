# G2_B1_ADAPTER_R02 — Limitations & Unsupported Cases

## 1. Fake-store atomicity & runtime limitations
- `FakeSheet` / `FakeBook` in `test/fakes.js` apply `setValues` synchronously in memory and emulate `THROW_BEFORE`, `THROW_AFTER`, `DROP`, `PARTIAL`, and `flush` faults. They are **not** real Google Sheets / Apps Script RPCs and do **not** prove Google Sheets cell-level atomicity, formula coercion edge cases, or real `LockService` contention across concurrent executions.
- Offline lock attestation (`lockParticipation.source = 'SYNTHETIC_OFFLINE'`) only tests the preflight gate; it is **not** proof of real shared lock participation among production writers.
- `PARTIAL` (torn 1x3 `G:I` write where `G` updates to `PROCESSING` while `I` fails to update) leaves the row masked (`PROCESSING_STATE_INVALID`) so it is never blindly claimed; recovery from a torn row requires manual reconciliation.
- **Adapter runtime budget vs transport timeout**: `policy.runtimeBudgetMs` in `G2B1Adapter.gs` enforces cooperative deadline admission before claim, before provider resolve, and before each HTTP call. It **cannot** interrupt a blocking in-flight `UrlFetchApp.fetch` socket/transport call or a slow `SpreadsheetApp` RPC; real Apps Script transport timeout and execution time bounds must be verified in SANDBOX (Work B3).

## 2. Out-of-scope / unsupported in this candidate
- **No LIVE/SANDBOX wiring**: No `SpreadsheetApp`, `LockService`, `UrlFetchApp`, `ScriptApp`, triggers, scheduled entrypoints, or workbook IDs are included.
- **No IR provider implementation**: Only the typed provider interface (`readiness()`, `resolve(symbol)`) is implemented; production IR registry construction and coverage verification remain separate gates.
- **No B.5 / OCR / financial verification**: Discovery writes `PENDING` only with `scopeBasis: 'LINK_LABEL_ONLY'`. Reusing a `VERIFIED` evidence row never promotes a job to `DONE` or verifies financial numbers.
- **No document-content deduplication**: Identity is strictly `(symbol, canonical report_url)` (`DISC1:<sha256>`). Content-hash / period / scope document identity is a separate future task.
- **No automatic reconciliation of `RECOVERY_BLOCKED`**: When a durable `COMMIT_PENDING` intent encounters corruption/conflict (`COMMIT_EVIDENCE_MISMATCH`, `RECEIPT_DUPLICATE`, `RECEIPT_MISMATCH`, `COMMIT_JOB_KEY_CONFLICT`), the adapter fails closed and blocks further claims until an approved runbook resolves it.
- **Formula-like literals in `H`**: A plain string starting with `=` (empty formula, `=` literal) cannot be written losslessly via standard `setValues([[...]])` without Sheets interpreting it as a formula, so it is refused before mutation.
- **Node.js `SHASUMS256.txt.asc` PGP signature**: Downloaded from `nodejs.org` but not cryptographically verified because fetching the release signing keys would require a non-`nodejs.org` keyserver (outside owner-approved sole source); integrity of the portable test runtime rests on HTTPS `SHASUMS256.txt` SHA-256 verification.
