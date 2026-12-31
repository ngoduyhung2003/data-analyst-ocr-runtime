# G2_B1_ADAPTER_R02 — SANDBOX Integration Preflight (Work B3 Handoff)

This candidate is **PASS_ISOLATED (offline only)**. Before Work B3 integrates it into SANDBOX (and strictly before any production consideration), every gate below must be verified with real evidence:

## 1. Source & Schema Re-pin (Section 9)
- [ ] Re-pin exact current SANDBOX and LIVE Apps Script sources (confirming `BIntegrationSandbox.core.gs` parity with lines 1–246 and locating/deciding the single owner script project without creating a new project).
- [ ] Re-pin live `Market_Scan` 9-column header order (`A:I`), `Finance_Evidence` unique header names, and `Research_Status` 6-column schema + compatibility with any existing readers of `Research_Status.details`.
- [ ] Re-pin actual live G2 producer row contract (`SangLocThiTruong.gs`), including optionality of `medianVolume`, `run`, `asOf`, `url`, and exact `scan_id` format.

## 2. Shared Lock Discipline
- [ ] Prove that all participating writers to `Market_Scan` (G2 producer, B.1 consumer, replay/recovery, any manual/maintenance script) acquire the **same** `LockService.getScriptLock()` in the same script project.
- [ ] Populate `policy.lockParticipation` with real attested evidence (never `'SYNTHETIC_OFFLINE'`).

## 3. Provider & Operational Policy
- [ ] Provide a versioned, trusted SANDBOX IR registry snapshot with explicit `readiness()` (`SYMBOL_SET` or `AUTHORITATIVE_LOOKUP`) and HTTPS domain allowlist.
- [ ] Confirm operational parameters: `leaseMs > runtimeBudgetMs`, `retryMs`, `maxAttempts`, `maxExhaustedWrites`, `maxHttpCalls` (1 or 2), `mode` (`'SANDBOX'`), and explicit `excludeTestRows` rule before any `'PRODUCTION'` mode.
- [ ] Wrap `UrlFetchApp.fetch` with an explicit attempt counter (`http.readPage` + optional `http.getAttemptCount()`), enforcing `followRedirects: false`, HTML-only, `maxBytes: 500000`, outside lock.

## 4. Scoped SANDBOX Verification & Approval
- [ ] Execute scoped SANDBOX test against synthetic rows only (no real production queue drain, no trigger activation).
- [ ] Verify readback on `Market_Scan` (including `H` formula preservation), `Finance_Evidence`, and `Research_Status`.
- [ ] Document bounded recovery runbook for `RECOVERY_BLOCKED` (`COMMIT_PENDING`) with backup, readback verification, and Owner approval.
- [ ] Obtain Supervisor & Owner approval before any production mutation.
