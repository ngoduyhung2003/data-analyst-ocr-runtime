# FINAL CUTOVER RUNBOOK — OPERATIONAL LAUNCH CLOSURE R01

**Status:** `OFFLINE_PREPARATION_ONLY` — `LIVE_AUTHORIZATION=DISABLED` until explicit Owner Cutover Approval & foreground Owner Permit issuance.

## 1. Prerequisites
1. Supervisor accepts `AB84D_D36C3B_OPERATIONAL_LAUNCH_CLOSURE_R01_CANDIDATE.zip`.
2. Owner verifies `5/5 Sidecars Paused`, Legacy Scheduler `Disabled`, Fixture/Legacy HALT preserved, physical locks `FREE`.
3. Antigravity lifecycle hooks (`post` + `stop` calling `legacy/AB74_LIFECYCLE_PROBE_V3_2.py`) are active for the pinned workspace so real `state/AB74V32_conversation.json` (`life.ID`) and `state/AB74V32_stop.json` (`life.STOP`) receipts are produced.
4. Owner supplies `AB84D_GITHUB_TOKEN` (fine-grained PAT scoped strictly to `ngoduyhung2003/ai-agent-bridge-queue` Issues read/write) in the foreground Controller shell only — NEVER passed to Sidecar or AgentAPI.

## 2. Step-by-Step Synchronized Operational Launch (1 Session, A → B, 0 Retry)
1. **Prepare Fresh Session:**
   ```powershell
   python -B prepare_operational_session.py <fresh_session_dir>
   ```
2. **Generate Pinned Wrapper:**
   ```powershell
   python -B make_operational_wrapper.py <fresh_session_dir> <cutover_evidence_json> <owner_account> <permit_id> START_OPERATIONAL_PILOT.cmd
   ```
3. **Update Disposable Sidecar (`ab84d-ready-probe-once/sidecar.json`):**
   - Keep `command` as string (`python.exe`), set `args` to:
     `["-B", "...\\launch_operational_watcher.py", "<fresh_session_dir>", "--allow-live-dispatch"]`
4. **Launch Controller & Activate Watcher:**
   - Owner sets `$env:AB84D_GITHUB_TOKEN` in local console and runs `START_OPERATIONAL_PILOT.cmd`.
   - Wait for `CONTROLLER_WAITING_FOR_READY_15S`.
   - Owner enables `AB84D Ready Probe Once` **once** on Dashboard.
   - Owner completes foreground Owner Permit consent prompt (`issue_independent_live_permit`).
   - Controller executes `echo_ping` Step A → Step B (`CONTROLLER_COMPLETE_CLOSED`, `status=COMPLETE`, `RC=0`).
5. **Pause, Evidence & Mandatory Rollback:**
   - Owner pauses `AB84D Ready Probe Once` immediately.
   - Restore `sidecar.json` from `sidecar.backup.json` and verify SHA-256 `fe1a501ede4edd740e91380f8253779fe21678e12f4630dc6606d608095fc80d`.
   - Clear `$env:AB84D_GITHUB_TOKEN`, verify both physical locks `FREE`, and package evidence ZIP.
