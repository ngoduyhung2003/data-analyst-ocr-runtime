# RUNTIME CUTOVER & WINDOWS READY-ONLY RUNBOOK — FINAL_RUNTIME_V1_R02

**Task ID:** `AB84D-D36C3B-READY-ENTRYPOINT-CLOSURE-01`  
**Candidate Workspace:** `D:\AI-SYSTEM\AB84D_D36C3B_FINAL_RUNTIME_V1_R02`  
**Policy:** `OWNER_APPROVED_COOPERATIVE_OS_PILOT` (`LIVE_AUTHORIZATION=DISABLED`, Legacy HALT preserved)

---

## 1. Independently Pinned Prerequisites (Before Owner Approval)
1. **Antigravity Host Binary:** `C:\Users\Asus-FPT\AppData\Local\Programs\antigravity\resources\bin\language_server.exe` (`SHA-256: a8895eeba5c358b02ef369ce239e334aa4627b2a4e95763497b5242e098ebdee`).
2. **Python 3.15.2:** `C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe`.
3. **Source Hashes:** Pin directly against `SHA256SUMS.txt` of `AB84D_D36C3B_FINAL_RUNTIME_V1_R02.zip`.
4. **Quiescence:** 5/5 Sidecars `Paused`, Scheduler legacy `Disabled`, Legacy HALT preserved untouched.
5. **Fresh Session Preparation:** Create a new unused session directory (e.g. `D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\ready_r02_01`) with freshly initialized `AuthorityStore` and `IndependentAnchor`.

## 2. Exact Windows READY-Only Launch Procedure (Only After Separate Owner Approval)
*(Uses structurally isolated `run_ready_only_watcher` + `run_ready_only_controller`: NO permit issuance, NO HTTP transport, NO dispatch reservation, NO AgentAPI invocation.)*

1. **Watcher Process (Sidecar or approved separate process):**
   - Calls `final_runtime_entrypoints.run_ready_only_watcher(session_dir=..., manifest=..., plan=..., project_dir=..., anchor_path=..., hold_seconds=15.0)`.
   - Acquires physical `watch.lock` (`BUSY`), publishes atomic `watcher.ready.json`, awaits verified `watcher.stop` within `<= 15.0s`, releases `watch.lock`, and writes atomic `watcher.exit.json`.
2. **Controller Process (Windows foreground console):**
   - Calls `final_runtime_entrypoints.run_ready_only_controller(session_dir=..., manifest=..., plan=..., anchor_path=..., project_dir=..., platform_pins=..., ready_timeout_seconds=15.0, stop_timeout_seconds=15.0)`.
   - Verifies multi-process Watcher lease (`pid != os.getpid()`, DB `active=True`, OS process identity, physical `watch.lock == BUSY`).
   - Acquires ACTUAL observed OS/metadata/disk-hash evidence (`acquire_observed_platform_evidence`) and compares against `IndependentPlatformPins`.
   - Writes atomic session-bound `watcher.stop`, verifies `watcher.exit.json` + `stop_file_sha256`, verifies `watch.lock == FREE`, closes `AuthorityStore` as `ABANDONED` (`store.close_on_exit(now, abandoned=True)`), releases `controller` lock, and verifies both physical locks are `FREE`.

## 3. Expected Evidence & Rollback
- Controller output: `status == "READY_ONLY_COMPLETE_CLOSED"`, `authority_terminal_status == "ABANDONED"`, `permit_issued == False`, `both_locks_free == True`, `github_requests == 0`, `ai_dispatch == 0`, `live_authorization == "DISABLED"`.
- Watcher output (`watcher.exit.json`): `exit_reason == "STOP_FILE_CONSUMED"`, `stop_file_sha256` matches `watcher.stop`, `lease_released == True`.
- On any failure: `store.halt(...)` persists `HALT_RECONCILE_REQUIRED` with mandatory readback; preserve all evidence, do not auto-retry, keep Legacy HALT untouched.
