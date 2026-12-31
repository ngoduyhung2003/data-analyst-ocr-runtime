# AB8.4d D3.6c2 — Dynamic Runtime Protocol V1

Status: PASS_ISOLATED, historical protocol/intake preview only. Parent D3.6c1 ZIP SHA-256 b191450f8405a0e314ce494d17e7b724cee2ef004a3eacf71e623d94c7841f37. All 38 parent manifest entries unchanged. User's Windows D3.6c1 read-only preflight was PASS; not repeated here.

## What changed
- `dynamic_runtime_protocol.py`: exact Echo task-object preview derived from an approved-plan **fixture**, with original 1.0 fields and fixed scope. Historical expiry <= 2021-01-01T00:00:00Z; receipt may shorten expiry. No executable issue serialization or file staging. `approval_required=False` is the legacy Echo schema field, NOT approval from Owner or platform.
- `intake_preview`: pure recommendation, based on simulated confirmed Issue identity, complete inventory, slot state, archived identities and decision proof. No POST, dispatch, credentials, reservations or external effects. Rejects mismatched/duplicate tasks and early B, waits for readback and slot. Uses synthetic publisher payload, not actual task wire on GitHub.
- `test_dynamic_runtime_protocol.py`: 34 tests, including both new identities in UnifiedSandbox. Preview is tested at each intake gate; it does not replace UnifiedSandbox dispatch yet.
- `D36C2_TEST_REPORT.txt`: 369 unit tests (335 existing + 34 new) in Linux.
- `LEGACY_COMPATIBILITY_REPORT.txt`: additional 8 assertions against original AB7_SLOT_WORKER.validate and agent_bridge.protocol.parse_block, in isolated copy of reviewed baseline; two random fixture plans, both steps. Each valid in historical fixture clock, rejected as expired at 2026-12-01. No legacy worker execution or staging.

## Reproduce offline
`python -B -m unittest discover -q` in extracted directory. Do not invoke live_read_preflight.py unless separately requested; inherited file makes bounded real GET calls. The new module does not call it. No install/replacement of AB84 worker or watcher. Retain prior Windows package and evidence.

## Remaining gates
Not a dynamic LIVE runtime; no executable Issue publish, independent Owner authority on Windows, actual GitHub/slot evidence ingestion, shared interprocess safety gate, durable live budgets, or Worker/Watcher integration. Synthetic archive and state do not prove origin. D3.6c3 must implement an independently authorized, tightly scoped integration, not bypass platform approvals. D3.6d must validate remaining safety gates before D4. No retry of old B or old probe. No Work or additional API cost. Model preference is not evidence of actual model used. Master Timeline stays 7/10.
