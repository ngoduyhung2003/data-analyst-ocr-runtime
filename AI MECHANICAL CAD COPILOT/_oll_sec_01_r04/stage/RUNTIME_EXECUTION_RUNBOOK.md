# OLL-SEC-01 Runtime Execution Runbook (`run_oll_sec_01_r04.py`)

## Preconditions (Owner Approval Required before LIVE run)
1. Available physical RAM >= `2,147,483,648` bytes (2 GiB exact).
2. No pre-existing `ollama`, `ollama app`, `llama`, or `local_gateway` processes.
3. Port `11434` and Port `8791` both classify as `READY` (valid `TIME_WAIT` `State=11, OwningProcess=0` permitted).
4. Executable `C:\Users\Asus-FPT\AppData\Local\Programs\Ollama\ollama.exe` version `0.40.19`.

## Execution Procedure (1x Controlled Start)
1. Run `python _oll_sec_01_r04/run_oll_sec_01_r04.py` (creates isolated `runs/run_<UTC>/` evidence directory).
2. Harness starts `ollama serve` with child-only env `OLLAMA_HOST=127.0.0.1:11434` and `OLLAMA_NO_CLOUD=1`.
3. Single monotonic 60s absolute deadline starts at process spawn (never reset across phases).
4. Periodic network observation checks root PID identity (`ExecutablePath`), descendant tree, and all TCP sockets (rejecting `0.0.0.0`/`::` listeners on any port and any non-loopback connection).
5. Readiness loop sends at most 6 `GET /api/version` probes (each <= 5s, unbuffered body deadline) requiring HTTP 200 + `version == "0.40.19"`.
6. Once `API_READY`, executes 1x `GET /api/tags` (verifies `qwen3:1.7b`), 1x `GET /api/ps` (verifies `models == []`), and post-API network observation.
7. `finally` block gracefully terminates `ollama serve` (no force kill), verifies `Ollama cloud disabled: true`, verifies process tree + ports `11434`/`8791`, writes `NOT_RUN` for unexecuted steps, and assigns final gate (`BLOCKED`, `FAIL`, `PARTIAL`, or `PASS_LIVE_APP_SCOPE`).

## Scope Limitation
- Application-level Cloud disable and loopback binding only. `OS_LEVEL_NETWORK_ISOLATION` remains `NOT_VERIFIED`.
