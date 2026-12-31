#!/usr/bin/env python3
"""Controlled runtime verification R02 for CAD-M1.3-OLL-SEC-01-RUNTIME-R02 (Phases 3-5)."""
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
BASE_R01 = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01")
BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r02")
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
    rc, out, _ = run_ps(
        "$p=Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'ollama|llama|gateway' } | "
        "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,CreationDate;"
        "if ($p) { @($p) | ConvertTo-Json -Compress } else { '[]' }"
    )
    if rc != 0:
        return None
    data = json.loads(out) if out else []
    return data if isinstance(data, list) else [data]


def get_ports():
    rc, out, _ = run_ps(
        "$c=Get-NetTCPConnection -LocalPort 11434,8791 -ErrorAction SilentlyContinue | "
        "Select-Object LocalAddress,LocalPort,RemoteAddress,RemotePort,State,OwningProcess;"
        "if ($c) { @($c) | ConvertTo-Json -Compress } else { '[]' }"
    )
    if rc != 0:
        return False, []
    try:
        data = json.loads(out) if out else []
    except ValueError:
        return False, []
    return True, (data if isinstance(data, list) else [data])


def classify_port_11434_state(ports, query_ok=True) -> str:
    """Classify port 11434 readiness: READY or BLOCKED.

    - Query failure -> BLOCKED (never treat as empty)
    - Empty -> READY
    - TimeWait (State==11) with OwningProcess==0 -> ignored (not an active listener)
    - Listen (State==2), Established (State==5), Bound (State==1), or unknown/malformed State -> BLOCKED
    """
    if not query_ok or ports is None:
        return "BLOCKED"
    for p in ports:
        if not isinstance(p, dict):
            return "BLOCKED"
        if p.get("LocalPort") != 11434:
            continue
        state = p.get("State")
        pid = p.get("OwningProcess")
        if type(state) is not int or type(pid) is not int:
            return "BLOCKED"
        if state == 11 and pid == 0:
            continue
        return "BLOCKED"
    return "READY"


def http_get_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def main():
    manifest = {
        "task_id": "CAD-M1.3-OLL-SEC-01-RUNTIME-R02",
        "prior_phase_1_2_evidence": str(BASE_R01 / "evidence"),
        "start_utc": utc_now(),
    }

    # PHASE C: Resume safety preflight (no repeat of Phase 2 shutdown)
    res_before = get_ram_gpu()
    res_before["utc"] = utc_now()
    assert res_before["ram_free_bytes"] >= 2 * 1024 * 1024 * 1024, (
        f"RAM free {res_before['ram_free_bytes']} < 2 GiB"
    )

    ver_p = subprocess.run([EXPECTED_EXE, "--version"], capture_output=True, text=True, timeout=10)
    assert ver_p.returncode == 0 and EXPECTED_VER in ver_p.stdout, f"Unexpected version: {ver_p.stdout}"

    procs_now = get_ollama_procs()
    assert procs_now is not None and len(procs_now) == 0, f"Unexpected Ollama/Gateway processes: {procs_now}"

    ports_ok, ports_now = get_ports()
    port_11434_status = classify_port_11434_state(ports_now, query_ok=ports_ok)
    assert port_11434_status == "READY", f"Port 11434 not READY: {ports_now}"
    port_8791_free = not any(p.get("LocalPort") == 8791 for p in ports_now)
    assert port_8791_free, f"Port 8791 occupied: {ports_now}"

    (EV / "RESUME_PREFLIGHT.json").write_text(json.dumps({
        "utc": utc_now(),
        "ram_free_bytes": res_before["ram_free_bytes"],
        "ram_free_gb": res_before["ram_free_gb"],
        "gpu": res_before["gpu"],
        "executable": EXPECTED_EXE,
        "version_output": ver_p.stdout.strip(),
        "processes_count": len(procs_now),
        "port_11434_status": port_11434_status,
        "port_8791_free": port_8791_free,
        "ports_snapshot": ports_now,
    }, indent=2), encoding="utf-8", newline="\n")

    # PHASE 3: Isolated runtime start (exactly 1 start)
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
            ok_p, p_list = get_ports()
            if ok_p and any(p.get("LocalPort") == 11434 and p.get("State") == 2 and p.get("OwningProcess") == new_pid for p in p_list):
                ready = True
                break
            time.sleep(0.3)
        assert ready, "Startup readiness timeout (30s)"
        time.sleep(0.5)

        # PHASE 4: Runtime security verification
        ok_p, ports_live = get_ports()
        assert ok_p
        listeners_11434 = [p for p in ports_live if p.get("LocalPort") == 11434 and p.get("State") == 2]
        assert len(listeners_11434) == 1
        assert listeners_11434[0]["LocalAddress"] == "127.0.0.1"
        assert listeners_11434[0]["OwningProcess"] == new_pid
        (EV / "PORT_OWNERSHIP.json").write_text(json.dumps({
            "utc": utc_now(),
            "expected_pid": new_pid,
            "listeners_11434": listeners_11434,
            "port_8791": [p for p in ports_live if p.get("LocalPort") == 8791],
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
    ok_final, ports_final = get_ports()
    port_11434_final = classify_port_11434_state(ports_final, query_ok=ok_final)
    cleanup_clean = (procs_final is not None and len(procs_final) == 0 and port_11434_final == "READY")
    (EV / "CLEANUP_EVIDENCE.json").write_text(json.dumps({
        "utc": utc_now(),
        "stopped_pid": new_pid,
        "exit_code": proc.returncode,
        "remaining_processes": procs_final,
        "remaining_ports_11434_8791": ports_final,
        "port_11434_state_after_cleanup": port_11434_final,
        "cleanup_clean": cleanup_clean,
    }, indent=2), encoding="utf-8", newline="\n")

    res_after = get_ram_gpu()
    res_after["utc"] = utc_now()
    (EV / "RESOURCE_AFTER.json").write_text(json.dumps(res_after, indent=2), encoding="utf-8", newline="\n")

    manifest["end_utc"] = utc_now()
    manifest["new_pid"] = new_pid
    manifest["start_utc_child"] = start_utc
    manifest["cloud_disabled_verified"] = cloud_disabled_verified
    manifest["cleanup_clean"] = cleanup_clean
    manifest["final_gate"] = "PASS_LIVE_APP_SCOPE" if (cloud_disabled_verified and cleanup_clean) else "PARTIAL"
    (EV / "RUN_MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8", newline="\n")

    sums = []
    for p in sorted(EV.iterdir()):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            sums.append(f"{sha256_file(p)}  {p.name}")
    (EV / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")

    ev_zip = BASE / "CAD_M1.3_OLL_SEC_01_RUNTIME_R02_EVIDENCE.zip"
    with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(EV.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)

    print(json.dumps({
        "new_pid": new_pid,
        "cloud_disabled_verified": cloud_disabled_verified,
        "cloud_lines": cloud_lines,
        "cleanup_clean": cleanup_clean,
        "ram_before_bytes": res_before["ram_free_bytes"],
        "ram_after_bytes": res_after["ram_free_bytes"],
        "evidence_zip": str(ev_zip),
        "evidence_zip_size": ev_zip.stat().st_size,
        "evidence_zip_sha256": sha256_file(ev_zip),
        "final_gate": manifest["final_gate"],
    }, indent=2))


if __name__ == "__main__":
    main()
