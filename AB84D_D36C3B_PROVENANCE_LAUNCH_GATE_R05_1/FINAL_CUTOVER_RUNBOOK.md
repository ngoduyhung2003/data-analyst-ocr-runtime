# FINAL CUTOVER RUNBOOK — OPERATIONAL EXECUTION CLOSURE R03

**Status:** `READY_FOR_INDEPENDENT_REVIEW` — `LIVE_AUTHORIZATION=DISABLED` until explicit Owner Cutover Approval & foreground Owner Permit issuance.

## 1. Cutover Evidence JSON Preparation
> **IMPORTANT:** The `PILOT-07` evidence ZIP hash (`63570d3950dbd2a98033be48fef983f6e66b6e0776e631ac37afe197880e576d`) is **historical evidence only** and is **NOT** a substitute for a fresh cutover lock-gate readback. Always run a fresh read-only lock-gate check immediately before cutover and record its fresh hash in `cutover_evidence.json`:
```json
{
  "session_id": "<exact_session_id_from_session_bundle_meta.json>",
  "candidate_sha256": "<exact_manifest_sha256_of_accepted_R03_candidate>",
  "legacy_halt_disposition": "EXPLICIT_OWNER_CUTOVER_APPROVED",
  "cutover_lock_gate_sha256": "<fresh_cutover_lock_gate_readback_sha256>",
  "verified_at": "<fresh_UTC_ISO_TIMESTAMP>"
}
```

## 2. Authorized Fixture Hook Registration, Backup & Rollback
Scope: **authorized fixture workspace only** (`D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A`).
1. **Backup:** Before editing any workspace hook config (e.g. `.gemini/hooks.json` inside the fixture), copy the original file to `hooks.backup.json` and record its SHA-256.
2. **Register:** Configure post-tool (`write_file`) and stop hooks to invoke:
   - `python -B <R03_DIR>\operational_lifecycle_hooks.py post D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A` (stdout: `{}`)
   - `python -B <R03_DIR>\operational_lifecycle_hooks.py stop D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A` (stdout: `{"decision":"stop"}`)
3. **Rollback:** Immediately after the bounded pilot, restore the fixture hook config from `hooks.backup.json` (or remove it if absent originally) and verify SHA-256.

## 3. Local Credential Handling & Synchronized Launch
1. Set `$env:AB84D_GITHUB_TOKEN` (fine-grained PAT scoped strictly to `ngoduyhung2003/ai-agent-bridge-queue` Issues Read/Write) in the foreground Controller shell only.
2. Run `START_OPERATIONAL_PILOT.cmd` → wait for `CONTROLLER_WAITING_FOR_READY_15S` → enable `AB84D Ready Probe Once` once on Dashboard → focus Controller console and type the exact approval phrase.
3. Upon terminal status (`COMPLETE` or `HALT_RECONCILE_REQUIRED`), pause `AB84D Ready Probe Once`, restore `sidecar.json` (`fe1a501ede4edd740e91380f8253779fe21678e12f4630dc6606d608095fc80d`), clear `$env:AB84D_GITHUB_TOKEN`, verify both locks `FREE`, and package evidence.
