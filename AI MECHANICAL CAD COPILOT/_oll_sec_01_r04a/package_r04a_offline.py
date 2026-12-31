#!/usr/bin/env python3
"""Package CAD_M1.3_OLL_SEC_01_R04A_OFFLINE_CANDIDATE.zip with full R04a audit evidence."""
import difflib
import hashlib
import json
import pathlib
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone

ROOT = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT")
R04_CAND_ZIP = ROOT / "_oll_sec_01_r04" / "CAD_M1.3_OLL_SEC_01_R04_OFFLINE_CANDIDATE.zip"
R04_SCRIPT = ROOT / "_oll_sec_01_r04" / "run_oll_sec_01_r04.py"
R04_TEST = ROOT / "_oll_sec_01_r04" / "test_r04.py"

BASE = ROOT / "_oll_sec_01_r04a"
R04A_SCRIPT = BASE / "run_oll_sec_01_r04a.py"
R04A_TEST = BASE / "test_r04a.py"
STAGE = BASE / "stage"
if STAGE.exists():
    shutil.rmtree(STAGE)
STAGE.mkdir(parents=True, exist_ok=True)


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    r04_sha = sha256_file(R04_CAND_ZIP)
    assert r04_sha == "d6782beecaf5e4689dddf4cfdcedcfa17abcc0c5770564fde6d6987dcdb4a59d", f"R04 changed: {r04_sha}"

    t0 = datetime.now(timezone.utc).isoformat()
    proc = subprocess.run(
        [sys.executable, "-X", "dev", str(R04A_TEST)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
    )
    t1 = datetime.now(timezone.utc).isoformat()
    assert proc.returncode == 0, f"test_r04a.py failed: {proc.stderr}"
    assert proc.stderr.count("ResourceWarning") == 0, f"ResourceWarning: {proc.stderr}"
    reg_data = json.loads(proc.stdout)
    reg_data["start_utc"] = t0
    reg_data["end_utc"] = t1
    reg_data["exit_code"] = proc.returncode
    reg_data["resource_warnings"] = proc.stderr.count("ResourceWarning")

    shutil.copy2(R04_SCRIPT, STAGE / "run_oll_sec_01_r04.py")
    shutil.copy2(R04A_SCRIPT, STAGE / "run_oll_sec_01_r04a.py")
    shutil.copy2(R04_TEST, STAGE / "test_r04.py")
    shutil.copy2(R04A_TEST, STAGE / "test_r04a.py")

    diff_txt = "".join(difflib.unified_diff(
        R04_SCRIPT.read_text(encoding="utf-8").splitlines(keepends=True),
        R04A_SCRIPT.read_text(encoding="utf-8").splitlines(keepends=True),
        fromfile="run_oll_sec_01_r04.py",
        tofile="run_oll_sec_01_r04a.py",
    ))
    (STAGE / "R04A_DIFF.diff").write_text(diff_txt, encoding="utf-8", newline="\n")
    (STAGE / "REGRESSION_RESULTS_DETAILED.json").write_text(json.dumps(reg_data, indent=2), encoding="utf-8", newline="\n")

    error_registry = [
        {"id": "OLL-SEC-ERR-06", "status": "FIXED_R04A", "summary": "Replaced Popen.terminate() with Windows CREATE_NEW_PROCESS_GROUP + signal.CTRL_BREAK_EVENT; preflight checks signal support; never calls terminate/kill/taskkill /F."},
        {"id": "OLL-SEC-ERR-07", "status": "FIXED_R04A", "summary": "Full-inventory descendant cleanup tracking (PID + CreationDate + ExecutablePath); catches any lingering helper.exe after root exits."},
        {"id": "OLL-SEC-ERR-08", "status": "FIXED_R04A", "summary": "PASS_LIVE_APP_SCOPE strictly requires preflight_ok=True, runtime_started=True, all mandatory boolean True gates, no primary/cleanup errors or security violations."},
        {"id": "OLL-SEC-ERR-09", "status": "FIXED_R04A", "summary": "Rejects duplicate PIDs, parent cycles/self-parent, missing CreationDate, PID reuse drift, and TCP States outside verified Windows range 1..12 (e.g. State=99)."},
        {"id": "OLL-SEC-ERR-10", "status": "FIXED_R04A", "summary": "Passes remaining absolute startup deadline into observer process/network queries; separates cleanup timeout budget."},
        {"id": "OLL-SEC-ERR-11", "status": "FIXED_R04A", "summary": "Validates GPU nvidia-smi exit code & CSV format, requires qwen3:1.7b digest & positive size metadata, packages runtime evidence ZIP with SHA256SUMS.txt."},
    ]
    (STAGE / "ERROR_REGISTRY.json").write_text(json.dumps(error_registry, indent=2), encoding="utf-8", newline="\n")

    matrix = {
        "task_id": "CAD-M1.3-OLL-SEC-01-R04A-OFFLINE",
        "real_ollama_starts": 0,
        "total_tests": reg_data["total"],
        "passed_tests": reg_data["passed"],
        "r04_candidate_unchanged": True,
        "r04_candidate_sha256": r04_sha,
        "targeted_fixes": [
            {"id": "ERR-06", "tests": ["test_t36", "test_t37", "test_t47"], "status": "PASS"},
            {"id": "ERR-07", "tests": ["test_t38", "test_t48"], "status": "PASS"},
            {"id": "ERR-08", "tests": ["test_t21", "test_t40", "test_t41"], "status": "PASS"},
            {"id": "ERR-09", "tests": ["test_t39", "test_t42", "test_t43"], "status": "PASS"},
            {"id": "ERR-10", "tests": ["test_t25", "test_t26", "test_t33", "test_t44"], "status": "PASS"},
            {"id": "ERR-11", "tests": ["test_t45", "test_t46", "test_t47", "test_t49"], "status": "PASS"},
        ],
    }
    (STAGE / "ACCEPTANCE_MATRIX.json").write_text(json.dumps(matrix, indent=2), encoding="utf-8", newline="\n")

    runbook = """# OLL-SEC-01 Runtime Execution Runbook (`run_oll_sec_01_r04a.py`)

## Preconditions (Owner Approval Required before LIVE run)
1. Windows graceful shutdown support verified (`subprocess.CREATE_NEW_PROCESS_GROUP` + `signal.CTRL_BREAK_EVENT`).
2. Available physical RAM >= `2,147,483,648` bytes (2 GiB exact) AND valid `nvidia-smi` GPU CSV (`gpu_rc == 0`).
3. Full process inventory clean (0 `ollama`/`llama`/`gateway` processes; no duplicate PIDs or parent cycles).
4. Ports `11434` and `8791` both `READY` (valid `TIME_WAIT` `State=11, OwningProcess=0` permitted).
5. Executable `C:\\Users\\Asus-FPT\\AppData\\Local\\Programs\\Ollama\\ollama.exe` version `0.40.19`.

## Execution Procedure (1x Controlled Start)
1. Run `python _oll_sec_01_r04a/run_oll_sec_01_r04a.py` (creates isolated `runs/run_<UTC>/` directory).
2. Spawns `ollama serve` with `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP` and child-only env `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`.
3. Single monotonic 60s absolute deadline starts at spawn and bounds BOTH readiness HTTP probes AND observer process/network queries.
4. Observer validates root + descendants (`ProcessId`, `CreationDate`, `ExecutablePath`, no PID reuse drift) and TCP states (`1..12` only; rejects `0.0.0.0`/`::` listeners on any port and any non-loopback connection).
5. After `API_READY`, runs 1x `GET /api/tags` (requires valid `qwen3:1.7b` `digest` and positive `size`) and 1x `GET /api/ps` (`models == []`).
6. `finally` uses separate cleanup budget (`10s`) to send `signal.CTRL_BREAK_EVENT` (NEVER `terminate()`/`kill()`/`taskkill /F`), verifies full process inventory for ALL observed root/descendant identities + ports `11434`/`8791`, writes `NOT_RUN` for unexecuted steps, evaluates strict `MANDATORY_GATE_KEYS`, and packages evidence ZIP with `SHA256SUMS.txt`.

## Scope Limitation
- Application-level Cloud disable and loopback binding only. `OS_LEVEL_NETWORK_ISOLATION` remains `NOT_VERIFIED`.
"""
    (STAGE / "RUNTIME_EXECUTION_RUNBOOK.md").write_text(runbook, encoding="utf-8", newline="\n")

    sums = [f"{sha256_file(p)}  {p.name}" for p in sorted(STAGE.iterdir()) if p.is_file() and p.name != "SHA256SUMS.txt"]
    (STAGE / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")

    out_zip = BASE / "CAD_M1.3_OLL_SEC_01_R04A_OFFLINE_CANDIDATE.zip"
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(STAGE.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)

    print(json.dumps({
        "total_tests": reg_data["total"],
        "passed_tests": reg_data["passed"],
        "resource_warnings": reg_data["resource_warnings"],
        "real_ollama_starts": 0,
        "r04_candidate_unchanged": True,
        "zip_path": str(out_zip),
        "zip_size": out_zip.stat().st_size,
        "zip_sha256": sha256_file(out_zip),
        "files_in_zip": len(sums) + 1,
    }, indent=2))


if __name__ == "__main__":
    main()
