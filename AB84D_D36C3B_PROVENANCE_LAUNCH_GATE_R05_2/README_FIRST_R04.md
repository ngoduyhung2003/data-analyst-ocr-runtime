# AB84D D3.6c3b — TEMPORAL RECOVERY + INVENTORY 19 R04 (OFFLINE CANDIDATE)

Date: 2026-12-21. Checkpoint D3.6c3b / Master Timeline V1.0 preserved.
Status: `PASS_WINDOWS_TARGETED_OFFLINE` / `READY_FOR_OWNER_LIVE06_DECISION` / `LIVE_AUTHORIZATION=DISABLED`.
Read this file before any historical README or runbook.

## Base & Scope
- Built as an isolated copy of verified `AB84D_D36C3B_TEMPORAL_RECOVERY_R03_OFFLINE_CANDIDATE.zip` (SHA-256 `dab0d544ec7ea07b04f0f1c6978870c4fe6452c3be23eea021e5bf06178ec027`, manifest `227/227`).
- Preserves 100% of R03 temporal recovery fixes in `unified_live_candidate.py` (post-dispatch fresh UTC validation, single-sample `DISPATCH_CONFIRMED`/`RELEASED` timestamps, first `halt_reason` preservation), HTTP POST 201 `Link` recovery, Authority, Dispatch, AgentAPI, host pin, permissions, legacy source, and launchers unchanged.
- Production changes strictly limited to `operational_inventory_baseline.json` and `operational_inventory_baseline.py`:
  - `baseline_id`: `AB84D-D36C3B-OPERATIONAL-INVENTORY-V4`
  - `expected_issue_count`: `19`, `min_new_issue_exclusive`: `19`
  - Preserves `#17` and `#18` pins verbatim; pins reconciled Issue `#19` (`id=7155373302`, `task_id=AB7-AB84D-LIVE-D4A8E9F0DDE7C76A-A`, `body_sha256=38611be85e487dfc0c5732f47668958828a30a06c50d7c53e760a00366b2e0aa`, `canonical_title_body_digest=7baceae74b0d8c0a7138596e7319d037f9b9077087ea5ee34d07feceacaf3af2`, `classification=HISTORICAL_HALTED_ARTIFACT_LIVE_05_NON_DISPATCHABLE`) from raw GitHub REST GET readback (`HTTP 200`, `19/19`, `16/16` checks passed).

## Windows Targeted Verification (Offline Guard Active)
- Command:
  `python -B -m unittest -v test_temporal_recovery_r03 test_runtime_assembly_r01 test_post_link_full_path test_inventory_reconciliation_r01 test_inventory_reconciliation_r02 test_http_ack_recovery_r01 test_http_ack_recovery_r02 test_operational_execution_closure_r02 test_operational_final_wiring_r03`
- Result: **35/35 PASS** (`ACTUAL_EXIT_CODE=0`, `46.333s`), log in `evidence/r04_targeted_windows.log`.
- Verified: valid 19-issue inventory, missing/extra/duplicate rejected, tampered `#17`/`#18`/`#19` rejected, historical replay/reuse rejected, fresh synthetic A/B on `#20`/`#21`, advancing-clock A->B (single-process & 2-process), future evidence rejection, permit expiry during dispatch, first HALT reason preservation.
- No real GitHub calls, no AgentAPI dispatch, no session TTL created, zero cost.
