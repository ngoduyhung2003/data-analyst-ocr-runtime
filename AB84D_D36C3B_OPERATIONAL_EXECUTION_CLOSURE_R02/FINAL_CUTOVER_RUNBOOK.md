# FINAL CUTOVER RUNBOOK — OPERATIONAL EXECUTION CLOSURE R02

**Status:** `READY_FOR_INDEPENDENT_REVIEW` — `LIVE_AUTHORIZATION=DISABLED` until explicit Owner Cutover Approval & foreground Owner Permit issuance.

## 1. Cutover Evidence JSON Preparation
Prepare `cutover_evidence.json` bound to the exact session and accepted candidate:
```json
{
  "session_id": "<exact_session_id_from_session_bundle_meta.json>",
  "candidate_sha256": "<exact_manifest_sha256_of_accepted_candidate>",
  "legacy_halt_disposition": "EXPLICIT_OWNER_CUTOVER_APPROVED",
  "cutover_lock_gate_sha256": "63570d3950dbd2a98033be48fef983f6e66b6e0776e631ac37afe197880e576d",
  "verified_at": "<UTC_ISO_TIMESTAMP>"
}
```

## 2. Fixture Lifecycle Hook Registration (OC-R01-E01)
Configure Antigravity workspace hooks for the authorized fixture workspace (`D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A`) to invoke:
- Post-tool hook: `python -B <R02_DIR>\operational_lifecycle_hooks.py post <fixture_workspace>`
- Stop hook: `python -B <R02_DIR>\operational_lifecycle_hooks.py stop <fixture_workspace>`

Legacy `AB74_LIFECYCLE_PROBE_V3_2.py` remains completely unmodified.

## 3. Local Credential Handling Procedure
- Use a fine-grained GitHub PAT scoped **strictly** to `ngoduyhung2003/ai-agent-bridge-queue` (Issues: Read & Write only).
- Set `$env:AB84D_GITHUB_TOKEN` **only** inside the foreground PowerShell/CMD window running `START_OPERATIONAL_PILOT.cmd`.
- Never write the PAT to disk, never pass it in CLI args, never include it in `sidecar.json` or `AgentAPI` environment (`sanitize_agentapi_env` strips all non-allowlisted variables).
- Clear `$env:AB84D_GITHUB_TOKEN` immediately upon exit.

## 4. Synchronized Operational Launch (1 Session, echo_ping A → B, 0 Retry)
1. `python -B prepare_operational_session.py <fresh_session_dir>`
2. `python -B make_operational_wrapper.py <fresh_session_dir> cutover_evidence.json <WindowsUserName> <PRM-XXXXXXXXXXXX> START_OPERATIONAL_PILOT.cmd`
3. Update `ab84d-ready-probe-once/sidecar.json` (`command` string, `args`: `["-B", "<R02_DIR>\\launch_operational_watcher.py", "<fresh_session_dir>", "--allow-live-dispatch"]`).
4. Owner runs `START_OPERATIONAL_PILOT.cmd` → observes `CONTROLLER_WAITING_FOR_READY_15S` → enables `AB84D Ready Probe Once` once on Dashboard → clicks/focuses the Controller console window (15s bounded focus wait) and types the exact foreground approval phrase.
5. Controller refreshes live OS/lock/DB evidence after consent, before `begin_step`, and after `STOP_VERIFIED` before `finish_step` (`OC-R01-E03` / `OC-R01-E04`).
6. Immediately upon terminal status (`COMPLETE` or `HALT_RECONCILE_REQUIRED`), Owner pauses `AB84D Ready Probe Once`, restores `sidecar.json` from `sidecar.backup.json` (`fe1a501ede4edd740e91380f8253779fe21678e12f4630dc6606d608095fc80d`), verifies physical locks `FREE`, and packages evidence.
