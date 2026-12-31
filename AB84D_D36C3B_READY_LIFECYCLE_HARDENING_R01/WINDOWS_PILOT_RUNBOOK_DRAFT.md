# WINDOWS_PILOT_RUNBOOK_DRAFT (PROPOSED PILOT-03 — NOT DEPLOYED)

1. Owner approves a fresh session path (not yet created) and temporary Sidecar update for `ab84d-ready-probe-once`.
2. Prepare fresh session once with `prepare_ready_session.py <approved_session_dir>`.
3. Owner double-clicks or runs `run_controller_ready.cmd <approved_session_dir>`.
4. Owner waits until console prints `CONTROLLER_WAITING_FOR_READY_15S` (emitted ONLY after Controller durable admission and `controller` lease acquisition).
5. Owner clicks Enable/Run on `AB84D Ready Probe Once` once within 15s, waits for `READY_ONLY_COMPLETE_CLOSED`, then Pauses Sidecar immediately.
6. Verify OS PID termination (`Get-CimInstance Win32_Process`), `ABANDONED` DB readback, both physical locks `FREE`, and rollback `sidecar.json` (`fe1a501e...`).
