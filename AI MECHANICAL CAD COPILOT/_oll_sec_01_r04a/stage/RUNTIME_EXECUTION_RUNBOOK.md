# OLL-SEC-01 Runtime Execution Runbook (`run_oll_sec_01_r04a.py`)

## Preconditions (Owner Approval Required before LIVE run)
1. Windows graceful shutdown support verified (`subprocess.CREATE_NEW_PROCESS_GROUP` + `signal.CTRL_BREAK_EVENT`).
2. Available physical RAM >= `2,147,483,648` bytes (2 GiB exact) AND valid `nvidia-smi` GPU CSV (`gpu_rc == 0`).
3. Full process inventory clean (0 `ollama`/`llama`/`gateway` processes; no duplicate PIDs or parent cycles).
4. Ports `11434` and `8791` both `READY` (valid `TIME_WAIT` `State=11, OwningProcess=0` permitted).
5. Executable `C:\Users\Asus-FPT\AppData\Local\Programs\Ollama\ollama.exe` version `0.40.19`.

## Execution Procedure (1x Controlled Start)
1. Run `python _oll_sec_01_r04a/run_oll_sec_01_r04a.py` (creates isolated `runs/run_<UTC>/` directory).
2. Spawns `ollama serve` with `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP` and child-only env `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`.
3. Single monotonic 60s absolute deadline starts at spawn and bounds BOTH readiness HTTP probes AND observer process/network queries.
4. Observer validates root + descendants (`ProcessId`, `CreationDate`, `ExecutablePath`, no PID reuse drift) and TCP states (`1..12` only; rejects `0.0.0.0`/`::` listeners on any port and any non-loopback connection).
5. After `API_READY`, runs 1x `GET /api/tags` (requires valid `qwen3:1.7b` `digest` and positive `size`) and 1x `GET /api/ps` (`models == []`).
6. `finally` uses separate cleanup budget (`10s`) to send `signal.CTRL_BREAK_EVENT` (NEVER `terminate()`/`kill()`/`taskkill /F`), verifies full process inventory for ALL observed root/descendant identities + ports `11434`/`8791`, writes `NOT_RUN` for unexecuted steps, evaluates strict `MANDATORY_GATE_KEYS`, and packages evidence ZIP with `SHA256SUMS.txt`.

## Scope Limitation
- Application-level Cloud disable and loopback binding only. `OS_LEVEL_NETWORK_ISOLATION` remains `NOT_VERIFIED`.
