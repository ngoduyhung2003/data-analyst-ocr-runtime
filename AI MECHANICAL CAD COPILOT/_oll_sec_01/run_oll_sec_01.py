#!/usr/bin/env python3
"""Controlled runtime verification for CAD-M1.3-OLL-SEC-01-RUNTIME."""
import hashlib
import json
import os
import pathlib
import subprocess
import time
import urllib.request
import zipfile
from datetime import datetime, timezone

EXPECTED_EXE = r"C:\Users\Asus-FPT\AppData\Local\Programs\Ollama\ollama.exe"
EXPECTED_VER = "0.40.19"
BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01")
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run_ps(cmd: str, timeout: int = 15):
    p = subprocess.run(
        ["powershell", "-NoProfile", "-Command", cmd],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
    )
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def get_ram_gpu():
    _, out, _ = run_ps(
        "$os=Get-CimInstance Win32_OperatingSystem;"
        "$m=Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory;"
        "$g=(nvidia-smi --query-gpu=name,memory.total,memory.free,memory.used --format=csv,noheader 2>&1) -join ';';"
        "[pscustomobject]@{"
        "ram_total_bytes=[int64]$os.TotalVisibleMemorySize*1024;"
        "ram_free_bytes=[int64]$os.FreePhysicalMemory*1024;"
        "ram_total_gb=[math]::Round($os.TotalVisibleMemorySize/1MB,2);"
        "ram_free_gb=[math]::Round($os.FreePhysicalMemory/1MB,2);"
        "committed_gb=[math]::Round($m.CommittedBytes/1GB,2);"
        "commit_limit_gb=[math]::Round($m.CommitLimit/1GB,2);"
        "gpu=$g"
        "} | ConvertTo-Json -Compress"
    )
    return json.loads(out)


def get_ollama_procs():
    _, out, _ = run_ps(
        "$p=Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'ollama|llama|gateway' } | "
        "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,CreationDate;"
        "if ($p) { @($p) | ConvertTo-Json -Compress } else { '[]' }"
    )
    data = json.loads(out) if out else []
    return data if isinstance(data, list) else [data]


def get_ports():
    _, out, _ = run_ps(
        "$c=Get-NetTCPConnection -LocalPort 11434,8791 -ErrorAction SilentlyContinue | "
        "Select-Object LocalAddress,LocalPort,RemoteAddress,RemotePort,State,OwningProcess;"
        "if ($c) { @($c) | ConvertTo-Json -Compress } else { '[]' }"
    )
    data = json.loads(out) if out else []
    return data if isinstance(data, list) else [data]


def http_get_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def main():
    manifest = {"task_id": "CAD-M1.3-OLL-SEC-01-RUNTIME", "start_utc": utc_now(), "steps": []}

    # PHASE 1: Immediate safety preflight
    res_before = get_ram_gpu()
    res_before["utc"] = utc_now()
    (EV / "RESOURCE_BEFORE.json").write_text(json.dumps(res_before, indent=2), encoding="utf-8", newline="\n")
    assert res_before["ram_free_bytes"] >= 2 * 1024 * 1024 * 1024, (
        f"RAM free {res_before['ram_free_bytes']} bytes ({res_before['ram_free_gb']} GB) < 2 GiB ({2*1024**3} bytes)"
    )

    ver_p = subprocess.run([EXPECTED_EXE, "--version"], capture_output=True, text=True, timeout=10)
    assert ver_p.returncode == 0 and EXPECTED_VER in ver_p.stdout, f"Unexpected version: {ver_p.stdout}"

    procs_before = get_ollama_procs()
    ports_before = get_ports()
    (EV / "PROCESS_INVENTORY.json").write_text(json.dumps({"utc": utc_now(), "processes": procs_before, "ports": ports_before}, indent=2), encoding="utf-8", newline="\n")

    ps_before = None
    if any(p["LocalPort"] == 11434 and p["State"] == 2 for p in ports_before):  # 2 == Listen
        st, ps_before = http_get_json("http://127.0.0.1:11434/api/ps")
        assert ps_before.get("models") == [], f"Model already loaded: {ps_before}"

    (EV / "PRECHECK.json").write_text(json.dumps({
        "utc": utc_now(),
        "executable": EXPECTED_EXE,
        "version_output": ver_p.stdout.strip(),
        "ram_free_gb": res_before["ram_free_gb"],
        "api_ps_before": ps_before,
        "port_8791_free": not any(p["LocalPort"] == 8791 for p in ports_before),
    }, indent=2), encoding="utf-8", newline="\n")

    # PHASE 2: Controlled shutdown (app first, then server, graceful taskkill without /F)
    shutdown_log = []
    app_pids = [p["ProcessId"] for p in procs_before if "app" in p["Name"].lower()]
    srv_pids = [p["ProcessId"] for p in procs_before if p["Name"].lower() == "ollama.exe"]
    for pid in app_pids + srv_pids:
        r = subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, text=True, timeout=10)
        shutdown_log.append({"pid": pid, "cmd": f"taskkill /PID {pid}", "rc": r.returncode, "out": r.stdout.strip(), "err": r.stderr.strip()})

    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if not get_ollama_procs() and not any(p["LocalPort"] == 11434 for p in get_ports()):
            break
        time.sleep(0.3)

    procs_after_stop = get_ollama_procs()
    ports_after_stop = get_ports()
    (EV / "SHUTDOWN_EVIDENCE.json").write_text(json.dumps({
        "utc": utc_now(),
        "actions": shutdown_log,
        "remaining_processes": procs_after_stop,
        "remaining_ports_11434": [p for p in ports_after_stop if p["LocalPort"] == 11434],
    }, indent=2), encoding="utf-8", newline="\n")
    assert not procs_after_stop and not any(p["LocalPort"] == 11434 for p in ports_after_stop), "Failed to stop existing Ollama cleanly"

    # PHASE 3: Isolated runtime start
    child_env = os.environ.copy()
    child_env["OLLAMA_HOST"] = "127.0.0.1:11434"
    child_env["OLLAMA_NO_CLOUD"] = "1"

    stdout_path = EV / "RUNTIME_STARTUP_STDOUT.log"
    stderr_path = EV / "RUNTIME_STARTUP_STDERR.log"
    start_utc = utc_now()
    f_out = open(stdout_path, "wb")
    f_err = open(stderr_path, "wb")
    proc = subprocess.Popen(
        [EXPECTED_EXE, "serve"],
        env=child_env,
        stdout=f_out,
        stderr=f_err,
    )
    new_pid = proc.pid

    try:
        ready = False
        t_dead = time.monotonic() + 30.0
        while time.monotonic() < t_dead:
            if proc.poll() is not None:
                raise RuntimeError(f"ollama serve exited early with rc={proc.returncode}")
            ports_now = get_ports()
            if any(p["LocalPort"] == 11434 and p["OwningProcess"] == new_pid for p in ports_now):
                ready = True
                break
            time.sleep(0.3)
        assert ready, "Startup readiness timeout (30s)"
        time.sleep(0.5)

        # PHASE 4: Runtime security verification
        ports_live = get_ports()
        listeners_11434 = [p for p in ports_live if p["LocalPort"] == 11434 and p["State"] == 2]
        assert len(listeners_11434) == 1
        assert listeners_11434[0]["LocalAddress"] == "127.0.0.1"
        assert listeners_11434[0]["OwningProcess"] == new_pid
        (EV / "PORT_OWNERSHIP.json").write_text(json.dumps({
            "utc": utc_now(),
            "expected_pid": new_pid,
            "listeners_11434": listeners_11434,
            "port_8791": [p for p in ports_live if p["LocalPort"] == 8791],
        }, indent=2), encoding="utf-8", newline="\n")

        st_ver, data_ver = http_get_json("http://127.0.0.1:11434/api/version")
        st_tags, data_tags = http_get_json("http://127.0.0.1:11434/api/tags")
        st_ps, data_ps = http_get_json("http://127.0.0.1:11434/api/ps")
        qwen = [m for m in data_tags.get("models", []) if m.get("name") == "qwen3:1.7b"]
        assert len(qwen) == 1, "qwen3:1.7b not found in local /api/tags"
        assert data_ps.get("models") == [], f"Unexpected loaded model: {data_ps}"

        (EV / "LOCAL_API_READBACK.json").write_text(json.dumps({
            "utc": utc_now(),
            "version": {"status": st_ver, "data": data_ver},
            "tags": {"status": st_tags, "model_count": len(data_tags.get("models", [])), "qwen3_1_7b": qwen[0]},
            "ps": {"status": st_ps, "data": data_ps},
        }, indent=2), encoding="utf-8", newline="\n")

        # Network observation for new_pid
        _, net_out, _ = run_ps(
            f"$c=Get-NetTCPConnection -OwningProcess {new_pid} -ErrorAction SilentlyContinue | "
            "Select-Object LocalAddress,LocalPort,RemoteAddress,RemotePort,State;"
            "if ($c) { @($c) | ConvertTo-Json -Compress } else { '[]' }"
        )
        net_conns = json.loads(net_out) if net_out else []
        if isinstance(net_conns, dict):
            net_conns = [net_conns]
        non_loopback = [
            c for c in net_conns
            if c.get("RemoteAddress") not in ("0.0.0.0", "::", "127.0.0.1", "::1")
        ]
        (EV / "NETWORK_OBSERVATION.json").write_text(json.dumps({
            "utc": utc_now(),
            "pid": new_pid,
            "connections": net_conns,
            "non_loopback_remote_count": len(non_loopback),
        }, indent=2), encoding="utf-8", newline="\n")
        assert len(non_loopback) == 0, f"Unexpected non-loopback connection: {non_loopback}"

    finally:
        # PHASE 5: Safe cleanup
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        f_out.close()
        f_err.close()

    # Check Cloud disabled evidence in startup logs
    out_txt = stdout_path.read_text(encoding="utf-8", errors="replace")
    err_txt = stderr_path.read_text(encoding="utf-8", errors="replace")
    combined = out_txt + "\n" + err_txt
    cloud_lines = [line.strip() for line in combined.splitlines() if "cloud" in line.lower() or "127.0.0.1:11434" in line.lower()]
    cloud_disabled_verified = any("cloud" in l.lower() and ("disabl" in l.lower() or "false" in l.lower() or "off" in l.lower() or "no_cloud" in l.lower()) for l in cloud_lines)
    (EV / "CLOUD_DISABLED_EVIDENCE.json").write_text(json.dumps({
        "utc": utc_now(),
        "child_env_passed": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1"},
        "startup_log_matches": cloud_lines,
        "cloud_disabled_verified": cloud_disabled_verified,
    }, indent=2), encoding="utf-8", newline="\n")

    time.sleep(0.5)
    procs_final = get_ollama_procs()
    ports_final = get_ports()
    (EV / "CLEANUP_EVIDENCE.json").write_text(json.dumps({
        "utc": utc_now(),
        "stopped_pid": new_pid,
        "exit_code": proc.returncode,
        "remaining_processes": procs_final,
        "remaining_ports_11434_8791": ports_final,
    }, indent=2), encoding="utf-8", newline="\n")

    res_after = get_ram_gpu()
    res_after["utc"] = utc_now()
    (EV / "RESOURCE_AFTER.json").write_text(json.dumps(res_after, indent=2), encoding="utf-8", newline="\n")

    manifest["end_utc"] = utc_now()
    manifest["new_pid"] = new_pid
    manifest["start_utc_child"] = start_utc
    manifest["cloud_disabled_verified"] = cloud_disabled_verified
    manifest["cleanup_clean"] = (len(procs_final) == 0 and len(ports_final) == 0)
    manifest["final_gate"] = "PASS_LIVE_APP_SCOPE" if (cloud_disabled_verified and manifest["cleanup_clean"]) else "PARTIAL"
    (EV / "RUN_MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8", newline="\n")

    sums = []
    for p in sorted(EV.iterdir()):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            sums.append(f"{sha256_file(p)}  {p.name}")
    (EV / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")

    ev_zip = BASE / "CAD_M1.3_OLL_SEC_01_RUNTIME_EVIDENCE.zip"
    with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(EV.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)

    print(json.dumps({
        "new_pid": new_pid,
        "cloud_disabled_verified": cloud_disabled_verified,
        "cloud_lines": cloud_lines,
        "cleanup_clean": manifest["cleanup_clean"],
        "ram_before_gb": res_before["ram_free_gb"],
        "ram_after_gb": res_after["ram_free_gb"],
        "evidence_zip": str(ev_zip),
        "evidence_zip_size": ev_zip.stat().st_size,
        "evidence_zip_sha256": sha256_file(ev_zip),
        "final_gate": manifest["final_gate"],
    }, indent=2))


if __name__ == "__main__":
    main()
