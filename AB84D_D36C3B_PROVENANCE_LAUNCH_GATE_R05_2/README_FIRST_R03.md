# AB84D — TEMPORAL RECOVERY R03 (OFFLINE CANDIDATE)
Checkpoint D3.6c3b / Master Timeline V1.0 unchanged. Read this file first; all old README files, runbooks, tests and evidence are historical, not launch authority.

## Status
PASS_ISOLATED_SCOPED / READY_FOR_WINDOWS_TEMPORAL_ACCEPTANCE_ONLY / BLOCKED_LIVE.
LIVE_AUTHORIZATION=DISABLED. This is a full-source offline candidate based on the exact R02 ZIP (595619 bytes, SHA256 0a451692f23248d3f1e4de02da7046f21ba591f72d13827f855022abd6cbe3f3; original manifest 219/219, SHA256 6c8c90e66db8a37a1a707739f688c2f314c2e2636a5a29236c7d97a471542bc5).
Historical LIVE05: reported Issue #19 created, real Worker A and native post/stop hooks completed, then local stale pre-dispatch timestamp caused invalid_result and HALT; no Result POST or B. Prior session and its evidence must be preserved. Not a completed task. No retry of historical issue or dispatch.

## Minimal source changes
- Watcher validates produced evidence against fresh post-dispatch UTC, not the pre-dispatch reservation timestamp. Keep all future-time, expiry, authority, lease, receipt, and replay checks.
- DISPATCH_CONFIRMED and RELEASED use a single timestamp sample for transition and stored edge timestamp. Avoid second-boundary mismatch. No added grace period.
- AuthorityStore.halt retains first recorded nonempty halt_reason in a halted session instead of overwriting it during outer cleanup; status, reservation and anchor operations remain unchanged. This is first recorded stable reason, not a guarantee of full causal diagnostics.
- No production changes outside unified_live_candidate.py. Legacy source, launchers, inventory baseline, permission/attestation policies, TTL, budgets and all prior archives unchanged. The two test files add regression coverage. New manifest pins all files.

## Evidence gates
- Before patch, new advancing-clock test using actual Controller and Watcher entrypoints in separate OS processes reproduced invalid_result, then SESSION_HALTED_DURING_STEP. After patch, two-process suite 4/4 passes: A/B RELEASED, COMPLETE, 24 simulated GET, 2 simulated issue POST, 2 simulated result POST, 2 fixture dispatches, 2 archives, empty slot, FREE locks and zero unsettled. Real 1.1 s blocking wait per dispatch with a deterministic virtual UTC clock shared across processes (+2 s per step); not a native Antigravity or real GitHub test.
- Three targeted tests pass using real AgentAPIDispatchAdapter/lifecycle code and intercepted process and HTTPS boundaries: advancing tick across dispatch/release; future completion rejected; Permit entering expiry safety margin during dispatch rejected. No repeat dispatch or result POST in negatives. A separately reverted duplicate timestamp sample reproduced DISPATCH_TIME_INVALID.
- Linux full discovery: 657 ran, 645 passed, 12 errors, exit 1. Exact 12 error identities match R02 (653 ran, 641 passed, 12 errors); 4 additional tests pass, no new failure identity. Historical 5 obsolete V1 failures and 7 platform/path failures are not counted as pass. Windows R03 remains unverified. Logs under evidence/r03_temporal_*.log. Running tests used Python audit guard against non-loopback socket and agentapi subprocess calls. No real GitHub requests, AI dispatch, or incremental paid API usage in this build.
- Do not infer PASS_LIVE, native host cryptographic proof or automatic ChatGPT readback from offline results.

## Windows acceptance only
Use a new isolated folder. Verify ZIP hash and every SHA256SUMS entry, no missing/extra bytes. Run only the new and relevant targeted suite with existing Python and offline guard enabled (no credentials):
  $env:PYTHONPATH = "$PWD\offline_test_guard;$PWD"
  python -B -m unittest -v test_temporal_recovery_r03 test_runtime_assembly_r01 test_post_link_full_path test_inventory_reconciliation_r01 test_inventory_reconciliation_r02 test_http_ack_recovery_r01 test_http_ack_recovery_r02 test_operational_final_wiring_r03
Record actual return code and logs, compare existing Windows R02 acceptance. No need to repeat already-certified native pilots or unrelated full tests unless findings require it. Verify manifest after tests.
Read-only recover LIVE05 terminal DB/journal/slot/lock/OS consistency (including duplicate watcher rejection and contradictory process count if present). Confirm dashboard Paused, scheduler Disabled, HALTs and original sidecar hash; check actual operating fixture occupied by LIVE05 evidence. Do not delete, move or mutate any historical artifact in this task. Propose a reversible, hash-checked isolation of occupied fixture state or a separately validated clean fixture preserving attestation/grants, and report exact evidence needed.
 
## Remaining LIVE blockers
1. Operational baseline still pins exactly 18 historical issues; Issue #19 was created by LIVE05 and must be reconciled with independent read-only remote response + local reservation/ACK evidence before new 19-issue inventory pin and threshold >19. Do not fabricate pin/digests or dispatch #19. No GET is authorized by this file. Do not alter #19 or prior sessions. Production inventory intentionally fails closed if there are 19 issues.
2. Repair readiness of occupied fixture through explicit evidence preservation plan, confirmed free locks, no competing OS process, HALT/scheduler/sidecar/hooks integrity. Current fixture and native Windows state not directly accessible to this offline build.
3. Only after separate inventory+fixture closure, Windows acceptance, and fresh per-session Owner scope and foreground Owner Permit, may a later LIVE session be prepared. No TTL, PAT, sidecar edit/enable, hook registration, GitHub write, or AgentAPI invocation in Windows acceptance. Keep zero retry and original bounded budgets.
