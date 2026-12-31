# AB84D SupervisorCallbackAdapter R02.1 (Schema v2.1)

- **Task ID**: `AB84D-SUPERVISOR-CALLBACK-ADAPTER-R02.1`
- **Checkpoint**: `D3.6c3b` | **Milestone**: `8 — Autonomous Supervisor`
- **CB-R02-01 Status**: **`CLOSED_VERIFIED`**
- **CB-R02-02 Status**: **`CLOSED_VERIFIED`** *(adapter enforcement fail-closed; historical pre-bridge `LIVE06` explicitly returns `TASK_SESSION_PROVENANCE_UNAVAILABLE` and remains blocked)*
- **Classification**: **`PASS_ISOLATED`** *(NOT `PASS_LIVE`)*

## 1. Archive Verification Contract (CB-R02-01)

`_verify_four_archive_files_on_disk(workspace_path, steps)` resolves all 4 R04 archive files strictly from authoritative `authority.db` (`workspace_path` + `steps[*].issue`):
- `state/AB7_slot_archive/issue-<issue_a>.json`
- `state/AB7_slot_archive/lifecycle-<issue_a>.json`
- `state/AB7_slot_archive/issue-<issue_b>.json`
- `state/AB7_slot_archive/lifecycle-<issue_b>.json`

Enforces:
- Strict positive integer `issue_a != issue_b` (blocks traversal strings like `../evil` and colliding issue numbers).
- Non-symlink `workspace_path`, `archive_dir`, and files; resolved path must remain strictly inside `archive_dir`.
- Independent byte-level SHA-256 comparison (`hmac.compare_digest`) against `authority.db` hashes.
- Rejects empty files, missing files, modified files (both pre-submit and post-submit before `acknowledge()`), and substituted duplicate files (`R04_ARCHIVE_SUBSTITUTION_DETECTED`).
- Independently verified 4/4 actual archive files on disk for historical `LIVE06` (`issue-20.json`, `lifecycle-20.json`, `issue-21.json`, `lifecycle-21.json`).

## 2. TASK_ID Provenance Contract (CB-R02-02)

`verify_task_session_provenance(provenance_db_path, task_id, session_id, plan_sha256)` opens the durable Proposal→Admission→Handoff SQLite store in read-only mode (`mode=ro`) and requires:
- Valid `proposals`, `admissions`, and `handoff_sessions` tables.
- Exact 1:1 binding `proposals.task_id == admissions.task_id == handoff_sessions.task_id == task_id`, `handoff_sessions.session_id == session_id`, and `handoff_sessions.plan_sha256 == plan_sha256`.
- Missing provenance DB or missing binding fails closed with **`TASK_SESSION_PROVENANCE_UNAVAILABLE`**.
- Caller-injected `task_id`, wrong `session_id`, duplicate mapping, or conflicting mapping (`task A -> session 1`, `task B -> session 2`) are rejected fail-closed.
- **Historical `LIVE06` Honesty**: Because `LIVE06` (`70c60df8-f5b3-4208-9944-88dbee4b6fb5`) executed directly through `final_runtime_entrypoints.py` prior to Proposal→Admission→Handoff integration, it has no Proposal→Admission→Session provenance record; `submit_r04_live_callback()` keeps historical `LIVE06` fail-closed (`TASK_SESSION_PROVENANCE_UNAVAILABLE`) rather than inventing a mapping.

## 3. Offline Test Results (`28 / 28 PASS`, Exit Code `0`)

- `test_supervisor_callback_r01`: `10/10 PASS` (`1.221s`, exit code `0`)
- `test_supervisor_callback_r01_1`: `8/8 PASS` (`2.182s`, exit code `0`)
- `test_supervisor_callback_r02_1`: `10/10 PASS` (`1.121s`, exit code `0`)
