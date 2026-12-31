# WINDOWS ENVIRONMENT READBACK (READ-ONLY INSPECTION)

- **Captured UTC**: `2026-12-21T11:31:05Z`
- **OS**: `Windows-11-10.0.22000-SP0`
- **Python Runtime**: `3.15.2` (`C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe`) — matches `PY_EXE` in `run_controller_operational.cmd`.
- **AgentAPI CLI**: Present at `C:\Users\Asus-FPT\.gemini\antigravity\bin\agentapi.bat` (never invoked during acceptance).
- **Antigravity Host Binary**: `language_server.exe` (PID `43892`) at `C:\Users\Asus-FPT\AppData\Local\Programs\antigravity\resources\bin\language_server.exe`
  - Observed SHA-256: `a8895eeba5c358b02ef369ce239e334aa4627b2a4e95763497b5242e098ebdee`
  - Pinned `PINNED_ANTIGRAVITY_HOST_SHA256`: `a8895eeba5c358b02ef369ce239e334aa4627b2a4e95763497b5242e098ebdee` (**EXACT MATCH**)
- **Scheduled Tasks**:
  - `AI_AGENT_BRIDGE_RUNTIME_SERVICE`: **Disabled** (`Enabled=False`) — runtime loop service is off.
  - `AI_AGENT_BRIDGE_AB7`: `Ready` (`Enabled=True`) — logon health probe (`AB7_STARTUP_PROBE.py`, bounded read-only probe, no dispatch).
- **Competing Controller/Watcher Processes**: `0` running Python processes.
- **Candidate Workspace Integrity (Post-Test)**: `219/219` manifest entries verified, `0` missing, `0` failed, `0` extra files (`python -B` prevented `__pycache__` writes).
