# ROOT_CAUSE_ANALYSIS — PILOT-02 (`P02-E01`..`P02-E06`)

1. **Source-confirmed & reproduced:** `final_runtime_entrypoints.py` (`run_ready_only_watcher` in R02) lacked durable single-use admission and used `_atomic_write_json` (`os.replace`), allowing a second Watcher (`PID 11464`, `12:19:17Z`) to overwrite `watcher.ready.json` on `ready_r02_02` after `PID 45572` had exited (`12:14:43Z`, `HOLD_TIMEOUT_EXPIRED`). When `PID 11464` terminated abnormally before `finally`, `authority.db` retained `watcher.active = true, pid = 11464` while `watcher.exit.json` remained from `PID 45572`.
2. **Unverified external trigger:** The external cause of `PID 11464` launch remains `UNVERIFIED` (not assumed to be manual Owner action).
3. **Hardening invariants:**
   - Durable `ready_admissions(role TEXT PRIMARY KEY, ...)` in SQLite (`BEGIN IMMEDIATE`, `synchronous=FULL`) before lease/receipt mutation.
   - Crash-consistent no-overwrite receipt publication via `os.fsync` + `os.link` (NTFS atomic; non-NTFS limitation noted).
   - Explicit stale logical lease check (`STALE_AUTHORITY_LEASE_RECONCILE_REQUIRED`) independent of `finally`.
