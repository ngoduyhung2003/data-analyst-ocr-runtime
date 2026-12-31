# AB84D D3.6c3b — INVENTORY RECONCILIATION R02
Date: 2026-12-21. Master Timeline V1.0 preserved.
Status: PASS_ISOLATED_SCOPED / READY_FOR_WINDOWS_PREFLIGHT / LIVE_AUTHORIZATION=DISABLED.
Read this file before any historical README or runbook. All older source, reports and evidence remain historical; they do not authorize execution.

## What changed
- POST 201 singleton responses may carry a Link header; never follow it. GET still rejects any Link (no pagination). POST receipt digest uses the existing canonical ACK hash with empty Link; strict status, URL, Location, JSON, ACK, journal, reservation and no-retry gates unchanged.
- Inventory strictly requires 18 existing issues for a new LIVE session; #17/#18 are historical halted artifacts, not completed or reusable tasks. New issue numbers must exceed 18; rehearsal threshold unchanged. #18 pinned from normalized connector readback and matching reported reservation digest. Raw REST repository_url/url/PR-marker fields were not captured; the values remain strict expectations for a fresh operational inventory check, not raw evidence.
- R01 historical inventory and assembly tests adapted to current 18-issue baseline with synthetic bodies only. Two-process test uses real SQLite, physical locks and OS PIDs with test-only /proc observer and Windows-style fixture metadata on Linux, synthetic parent/consent and scripted transport. No production attestation change.

## Evidence
- R01: 648 tests, 635 pass, 13 errors (exit 1). R02: 653 tests, 641 pass, 12 errors (exit 1), zero new error cases; one existing two-process case now passes with fixture adaptation. See evidence/R02_REGRESSION_COMPARISON.md.
- Critical-path targeted 28/28 pass, two-process suite 3/3 pass. Full-path offline controller/watcher with actual AgentAPI adapter, hooks and HTTPS code tested using intercepted external boundaries: A/B RELEASED; COMPLETE; 24 simulated GET, 2 issue POST, 2 comment POST, 2 simulated dispatch; two archives, slot empty. No real GitHub calls, AI dispatch, or additional cost in this build. Not a live Worker result.
- On receipt failure authority HALTs, consumed POST cannot retry. GET pagination still fails closed. #17/#18 replay and collisions rejected.
- Runtime source changes limited to unified_live_candidate.py and operational_inventory_baseline.py plus pinned inventory JSON; no change to timeouts, permissions, host pin, legacy source, safety gate, scheduler or Owner Permit. Original R01 archive unchanged.

## Next local action (no LIVE)
1. Extract into a new isolated directory; validate ZIP SHA, CRC and complete SHA256SUMS.txt. Do not use old runbook hardcoded R03 paths. Keep all old archives and session dirs.
2. On Windows, run scoped tests (commands below). No token needed. Confirm fresh local HALT, locks, scheduler Disabled, 5/5 Paused, no competing Controller/Watcher, archive inventory clean, original sidecar SHA, hook rollback state. Actual OS and local fixture verification still required. Do not create a session or start TTL during preflight.
3. Validate all launcher args before session creation including PRM-[A-Z0-9]{12,32}, candidate/manifest pin, resolved launcher/hook paths, project/sidecar/host binding and backup/rollback. Check command string and args list; confirmed .agents/hooks.json location from LIVE_03. No configuration edit or activation in this preflight.
4. Only after Supervisor accepts current candidate and Owner explicitly approves a new bounded session, use fresh session, exact foreground Owner Permit, one activation, zero retry. Fresh operational inventory must match #1–#18 exactly; discrepancy halts before POST. Prior sessions/permits never reused. Preserve historical issues unchanged. Retain max 32 GET, 2 Issue POST, 2 Result Comment POST, 2 AgentAPI dispatch and zero additional cost. Stop on uncertainty, then reconcile read-only under approved scope. Rollback sidecar/hooks, clear credential locally, verify OS exit and free locks. Do not auto-retry.
5. E2E acceptance requires actual Worker results A/B, exact nonce/digest consistency, both released, authority COMPLETE, journal/locks/rollback/OS readback; automatic ChatGPT receipt separately unverified.

Scoped tests from extracted directory:
python -B -m unittest -v test_inventory_reconciliation_r01 test_inventory_reconciliation_r02 test_http_ack_recovery_r01 test_http_ack_recovery_r02 test_post_link_full_path test_operational_final_wiring_r03 test_runtime_assembly_r01

Evidence logs in evidence/. Optional offline_test_guard/sitecustomize.py blocks external network and AgentAPI subprocess via Python auditing (defense-in-depth for tests; not a production security boundary).
