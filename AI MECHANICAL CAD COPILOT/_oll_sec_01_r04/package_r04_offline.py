#!/usr/bin/env python3
"""Package CAD_M1.3_OLL_SEC_01_R04_OFFLINE_CANDIDATE.zip with all required offline audit artifacts."""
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
R02_SCRIPT = ROOT / "_oll_sec_01_r02" / "run_oll_sec_01_r02.py"
R03_SCRIPT = ROOT / "_oll_sec_01_r03" / "run_oll_sec_01_r03.py"
R03_TEST = ROOT / "_oll_sec_01_r03" / "test_r03.py"
R03_EV_ZIP = ROOT / "_oll_sec_01_r03" / "CAD_M1.3_OLL_SEC_01_RUNTIME_R03_EVIDENCE.zip"

BASE = ROOT / "_oll_sec_01_r04"
R04_SCRIPT = BASE / "run_oll_sec_01_r04.py"
R04_TEST = BASE / "test_r04.py"
STAGE = BASE / "stage"
if STAGE.exists():
    shutil.rmtree(STAGE)
STAGE.mkdir(parents=True, exist_ok=True)


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    # Verify R03 evidence unchanged
    r03_sha = sha256_file(R03_EV_ZIP)
    assert r03_sha == "fa47e507709fe7034ecef00b258ed488f816eb9b15cb66a909fcc34d110de7cb", f"R03 evidence changed: {r03_sha}"

    # Run offline regression under python -X dev and capture raw output
    t0 = datetime.now(timezone.utc).isoformat()
    proc = subprocess.run(
        [sys.executable, "-X", "dev", str(R04_TEST)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
    )
    t1 = datetime.now(timezone.utc).isoformat()
    assert proc.returncode == 0, f"test_r04.py failed: {proc.stderr}"
    assert proc.stderr.count("ResourceWarning") == 0, f"ResourceWarning found: {proc.stderr}"
    reg_data = json.loads(proc.stdout)
    reg_data["start_utc"] = t0
    reg_data["end_utc"] = t1
    reg_data["exit_code"] = proc.returncode
    reg_data["resource_warnings"] = proc.stderr.count("ResourceWarning")

    # Copy all required scripts and test sources
    shutil.copy2(R02_SCRIPT, STAGE / "run_oll_sec_01_r02.py")
    shutil.copy2(R03_SCRIPT, STAGE / "run_oll_sec_01_r03.py")
    shutil.copy2(R04_SCRIPT, STAGE / "run_oll_sec_01_r04.py")
    shutil.copy2(R03_TEST, STAGE / "test_r03.py")
    shutil.copy2(R04_TEST, STAGE / "test_r04.py")

    # Source diff (R03 -> R04)
    diff_txt = "".join(difflib.unified_diff(
        R03_SCRIPT.read_text(encoding="utf-8").splitlines(keepends=True),
        R04_SCRIPT.read_text(encoding="utf-8").splitlines(keepends=True),
        fromfile="run_oll_sec_01_r03.py",
        tofile="run_oll_sec_01_r04.py",
    ))
    (STAGE / "R04_DIFF.diff").write_text(diff_txt, encoding="utf-8", newline="\n")

    # Detailed regression results
    (STAGE / "REGRESSION_RESULTS_DETAILED.json").write_text(json.dumps(reg_data, indent=2), encoding="utf-8", newline="\n")

    # Error Registry
    error_registry = [
        {"id": "OLL-SEC-ERR-01", "status": "FIXED_R02", "summary": "False-positive port 11434 conflict on TIME_WAIT (State=11, OwningProcess=0)."},
        {"id": "OLL-SEC-ERR-02", "status": "FIXED_R03_HARDENED_R04", "summary": "Readiness probe loop bound to single monotonic 60s absolute deadline from startup; unbuffered HTTP body deadline; rejects HTTP 200 after deadline."},
        {"id": "OLL-SEC-ERR-03", "status": "FIXED_R03_HARDENED_R04", "summary": "Fail-closed port & network schema validator; rejects wildcard 0.0.0.0/:: on all ports and unexpected descendant connections."},
        {"id": "OLL-SEC-ERR-04", "status": "FIXED_R03_HARDENED_R04", "summary": "Removed SilentlyContinue; non-empty stderr (even rc=0, stdout=[]), nonzero rc, timeout, invalid JSON, malformed schema all fail closed."},
        {"id": "OLL-SEC-ERR-05", "status": "FIXED_R03_HARDENED_R04", "summary": "Per-run isolated evidence directory, explicit NOT_RUN placeholders, distinct BLOCKED/PARTIAL/FAIL/PASS_LIVE_APP_SCOPE, port 8791 & process tree cleanup verification."},
    ]
    (STAGE / "ERROR_REGISTRY.json").write_text(json.dumps(error_registry, indent=2), encoding="utf-8", newline="\n")

    # Acceptance Matrix
    matrix = {
        "task_id": "CAD-M1.3-OLL-SEC-01-R04-OFFLINE",
        "real_ollama_starts": 0,
        "total_tests": reg_data["total"],
        "passed_tests": reg_data["passed"],
        "fixes": [
            {"id": "F01", "title": "Query fail-closed", "tests": ["test_t17", "test_t22", "test_t23", "test_t35"], "status": "PASS"},
            {"id": "F02", "title": "Listener and network validation (root + descendants + PID identity)", "tests": ["test_t01..t16", "test_t24", "test_t27", "test_t34", "test_t35"], "status": "PASS"},
            {"id": "F03", "title": "Absolute 60s startup deadline + body read deadline", "tests": ["test_t18", "test_t19", "test_t20", "test_t25", "test_t26", "test_t33"], "status": "PASS"},
            {"id": "F04", "title": "Periodic network observation", "tests": ["test_t23", "test_t27", "test_t28"], "status": "PASS"},
            {"id": "F05", "title": "Cleanup (11434 + 8791 + tree), final gate, evidence isolation", "tests": ["test_t21", "test_t29", "test_t30", "test_t31", "test_t32"], "status": "PASS"},
            {"id": "F06", "title": "Evidence completeness & NOT_RUN placeholders", "tests": ["test_t31", "test_t32"], "status": "PASS"},
        ],
    }
    (STAGE / "ACCEPTANCE_MATRIX.json").write_text(json.dumps(matrix, indent=2), encoding="utf-8", newline="\n")

    # Runtime Execution Runbook
    runbook = """# OLL-SEC-01 Runtime Execution Runbook (`run_oll_sec_01_r04.py`)

## Preconditions (Owner Approval Required before LIVE run)
1. Available physical RAM >= `2,147,483,648` bytes (2 GiB exact).
2. No pre-existing `ollama`, `ollama app`, `llama`, or `local_gateway` processes.
3. Port `11434` and Port `8791` both classify as `READY` (valid `TIME_WAIT` `State=11, OwningProcess=0` permitted).
4. Executable `C:\\Users\\Asus-FPT\\AppData\\Local\\Programs\\Ollama\\ollama.exe` version `0.40.19`.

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
"""
    (STAGE / "RUNTIME_EXECUTION_RUNBOOK.md").write_text(runbook, encoding="utf-8", newline="\n")

    # SHA256SUMS.txt
    sums = [f"{sha256_file(p)}  {p.name}" for p in sorted(STAGE.iterdir()) if p.is_file() and p.name != "SHA256SUMS.txt"]
    (STAGE / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")

    # Package ZIP
    out_zip = BASE / "CAD_M1.3_OLL_SEC_01_R04_OFFLINE_CANDIDATE.zip"
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(STAGE.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)

    print(json.dumps({
        "total_tests": reg_data["total"],
        "passed_tests": reg_data["passed"],
        "resource_warnings": reg_data["resource_warnings"],
        "real_ollama_starts": 0,
        "r03_evidence_unchanged": True,
        "zip_path": str(out_zip),
        "zip_size": out_zip.stat().st_size,
        "zip_sha256": sha256_file(out_zip),
        "files_in_zip": len(sums) + 1,
    }, indent=2))


if __name__ == "__main__":
    main()
