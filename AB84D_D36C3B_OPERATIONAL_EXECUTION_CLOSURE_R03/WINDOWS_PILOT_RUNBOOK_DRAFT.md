# WINDOWS_PILOT_RUNBOOK_DRAFT (DOUBLE-CLICK WRAPPER — NOT DEPLOYED)

1. After Owner approval of a fresh session path (not yet created):
   - Prepare session once: `python -B prepare_ready_session.py <approved_session_dir>`
   - Generate session-pinned double-click wrapper: `python -B make_session_wrapper.py <approved_session_dir> <output_cmd_path>`
2. Owner double-clicks `<output_cmd_path>` (invokes `run_controller_ready.cmd` → `launch_ready_controller.py`).
3. Wait for `CONTROLLER_WAITING_FOR_READY_15S` (emitted ONLY after Controller durable admission and `controller` lock acquisition).
4. Within 15s, Owner enables `AB84D Ready Probe Once` once on Automations Dashboard (`sidecar://dashboard`).
   - If Watcher starts prematurely before Controller is ready, `LH-E03` rejects it cleanly with `CONTROLLER_NOT_READY_FOR_WATCHER_ADMISSION` without consuming the Watcher admission slot.
5. Wait for `READY_ONLY_COMPLETE_CLOSED`, then Pause Sidecar immediately and verify OS PID exit + `ABANDONED` DB + both physical locks `FREE` + rollback `sidecar.json` (`fe1a501e...`).
