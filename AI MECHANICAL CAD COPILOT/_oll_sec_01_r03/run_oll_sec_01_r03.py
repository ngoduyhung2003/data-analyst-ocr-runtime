#!/usr/bin/env python3
"""Hardened runtime verification R03 for CAD-M1.3-OLL-SEC-01-RUNTIME-R03."""
import hashlib
import json
import os
import pathlib
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone

EXPECTED_EXE = r"C:\Users\Asus-FPT\AppData\Local\Programs\Ollama\ollama.exe"
EXPECTED_VER = "0.40.19"
BASE_R02 = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r02")
BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r03")
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def run_ps(cmd: str, timeout: int = 15):
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )
        return p.returncode, p.stdout.strip(), p.stderr.strip(), None
    except subprocess.TimeoutExpired as e:
        return -1, "", "", f"PowerShell timeout: {e}"
    except OSError as e:
        return -1, "", "", f"PowerShell OS error: {e}"


def _parse_ps_json_list(rc: int, out: str, err: str, exc_msg: str | None):
    if exc_msg:
        return False, [], exc_msg
    if rc != 0:
        return False, [], f"PowerShell nonzero exit {rc}: {err}"
    if not out:
        return False, [], "PowerShell empty stdout"
    try:
        data = json.loads(out)
    except ValueError as e:
        return False, [], f"Invalid JSON: {e}"
    if not isinstance(data, list):
        return False, [], f"Unexpected top-level type: {type(data).__name__}"
    return True, data, None


def get_ram_gpu():
    rc, out, err, exc = run_ps(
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
    if exc or rc != 0 or not out:
        raise RuntimeError(f"RAM/GPU query failed: rc={rc} err={err} exc={exc}")
    return json.loads(out)


def get_ollama_procs():
    rc, out, err, exc = run_ps(
        "$p=@(Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'ollama|llama|gateway' } | "
        "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,CreationDate);"
        "ConvertTo-Json -InputObject $p -Compress"
    )
    return _parse_ps_json_list(rc, out, err, exc)


def get_ports():
    rc, out, err, exc = run_ps(
        "$c=@(Get-NetTCPConnection -ErrorAction Stop | "
        "Select-Object LocalAddress,LocalPort,RemoteAddress,RemotePort,State,OwningProcess);"
        "ConvertTo-Json -InputObject $c -Compress"
    )
    ok, data, reason = _parse_ps_json_list(rc, out, err, exc)
    if not ok:
        return False, [], reason
    return True, data, None


def classify_port_11434_state(ports, query_ok=True) -> str:
    """Fail-closed port 11434 classifier (OLL-SEC-ERR-03)."""
    if not query_ok or not isinstance(ports, list):
        return "BLOCKED"
    for p in ports:
        if not isinstance(p, dict):
            return "BLOCKED"
        lp = p.get("LocalPort")
        st = p.get("State")
        pid = p.get("OwningProcess")
        la = p.get("LocalAddress")
        if type(lp) is not int or type(st) is not int or type(pid) is not int or not isinstance(la, str) or not la:
            return "BLOCKED"
        if lp == 11434:
            if st == 11 and pid == 0:
                continue
            return "BLOCKED"
    return "READY"


def http_get_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


def wait_for_api_ready(proc, *, total_deadline_s=60.0, max_probes=6, probe_timeout_s=5.0, min_interval_s=3.0):
    """Monotonic readiness probe loop for GET /api/version (OLL-SEC-ERR-02)."""
    t_start = time.monotonic()
    deadline = t_start + total_deadline_s
    timeline = []
    for idx in range(1, max_probes + 1):
        if proc.poll() is not None:
            timeline.append({"probe": idx, "utc": utc_now(), "result": "PROCESS_EXITED", "returncode": proc.returncode})
            return False, "PROCESS_EXITED", timeline
        rem = deadline - time.monotonic()
        if rem <= 0:
            timeline.append({"probe": idx, "utc": utc_now(), "result": "DEADLINE_EXCEEDED"})
            return False, "DEADLINE_EXCEEDED", timeline
        p_to = min(probe_timeout_s, rem)
        p_t0 = time.monotonic()
        entry = {"probe": idx, "utc": utc_now(), "timeout_s": round(p_to, 3)}
        try:
            st, data = http_get_json("http://127.0.0.1:11434/api/version", timeout=p_to)
            entry["duration_s"] = round(time.monotonic() - p_t0, 3)
            entry["http_status"] = st
            if st == 200 and isinstance(data, dict) and data.get("version") == EXPECTED_VER:
                entry["result"] = "API_READY"
                entry["data"] = data
                timeline.append(entry)
                return True, "API_READY", timeline
            entry["result"] = "INVALID_VERSION_RESPONSE"
            entry["data"] = data
            timeline.append(entry)
            return False, "INVALID_VERSION_RESPONSE", timeline
        except urllib.error.HTTPError as e:
            entry["duration_s"] = round(time.monotonic() - p_t0, 3)
            entry["http_status"] = e.code
            entry["exception"] = f"HTTPError:{e.code}"
            entry["result"] = "HTTP_ERROR_NO_RETRY"
            timeline.append(entry)
            return False, "HTTP_ERROR_NO_RETRY", timeline
        except (TimeoutError, urllib.error.URLError, OSError) as e:
            entry["duration_s"] = round(time.monotonic() - p_t0, 3)
            entry["exception"] = f"{type(e).__name__}: {e}"
            entry["result"] = "TRANSIENT_RETRYABLE"
            timeline.append(entry)
        except ValueError as e:
            entry["duration_s"] = round(time.monotonic() - p_t0, 3)
            entry["exception"] = f"ValueError: {e}"
            entry["result"] = "INVALID_JSON_NO_RETRY"
            timeline.append(entry)
            return False, "INVALID_JSON_NO_RETRY", timeline

        if idx < max_probes:
            rem_after = deadline - time.monotonic()
            if rem_after <= 0:
                return False, "DEADLINE_EXCEEDED", timeline
            time.sleep(min(min_interval_s, rem_after))
    return False, "PROBE_LIMIT_EXCEEDED", timeline


def observe_network(pid: int):
    rc, out, err, exc = run_ps(
        f"$c=@(Get-NetTCPConnection -OwningProcess {pid} -ErrorAction SilentlyContinue | "
        "Select-Object LocalAddress,LocalPort,RemoteAddress,RemotePort,State,OwningProcess);"
        "ConvertTo-Json -InputObject $c -Compress"
    )
    ok, data, reason = _parse_ps_json_list(rc, out, err, exc)
    if not ok:
        return False, [], [], reason
    non_loop = [c for c in data if c.get("RemoteAddress") not in ("0.0.0.0", "::", "127.0.0.1", "::1")]
    return True, data, non_loop, None


def evaluate_acceptance_gates(
    *,
    preflight_ok: bool,
    cloud_disabled_verified: bool,
    loopback_verified: bool,
    api_ready: bool,
    model_inventory_verified: bool,
    network_ok: bool,
    cleanup_clean: bool,
    primary_error: str | None,
):
    gates = {
        "preflight_ok": preflight_ok,
        "cloud_disabled_verified": cloud_disabled_verified,
        "loopback_verified": loopback_verified,
        "api_ready": api_ready,
        "model_inventory_verified": model_inventory_verified,
        "network_ok": network_ok,
        "cleanup_clean": cleanup_clean,
    }
    all_pass = all(gates.values()) and primary_error is None
    final_gate = "PASS_LIVE_APP_SCOPE" if all_pass else "PARTIAL"
    return gates, final_gate


def main():
    manifest = {"task_id": "CAD-M1.3-OLL-SEC-01-RUNTIME-R03", "start_utc": utc_now()}
    primary_error = None
    cleanup_error = None
    proc = None
    new_pid = None
    f_out = f_err = None

    preflight_ok = False
    cloud_disabled_verified = False
    loopback_verified = False
    api_ready = False
    model_inventory_verified = False
    network_ok = False
    cleanup_clean = False
    net_observations = []
    probe_timeline = []

    try:
        # PHASE C: Immediate safety preflight
        res_before = get_ram_gpu()
        res_before["utc"] = utc_now()
        (EV / "RESOURCE_BEFORE.json").write_text(json.dumps(res_before, indent=2), encoding="utf-8", newline="\n")
        if res_before["ram_free_bytes"] < 2 * 1024 * 1024 * 1024:
            raise RuntimeError(f"RAM free {res_before['ram_free_bytes']} < 2 GiB")

        ver_p = subprocess.run([EXPECTED_EXE, "--version"], capture_output=True, text=True, timeout=10)
        if ver_p.returncode != 0 or EXPECTED_VER not in ver_p.stdout:
            raise RuntimeError(f"Unexpected version: {ver_p.stdout}")

        p_ok, procs_now, p_err = get_ollama_procs()
        if not p_ok or len(procs_now) != 0:
            raise RuntimeError(f"Unexpected Ollama/Gateway processes: ok={p_ok} procs={procs_now} err={p_err}")

        ports_ok, ports_now, ports_err = get_ports()
        port_11434_status = classify_port_11434_state(ports_now, query_ok=ports_ok)
        if port_11434_status != "READY":
            raise RuntimeError(f"Port 11434 not READY: err={ports_err}")
        port_8791_free = not any(p.get("LocalPort") == 8791 for p in ports_now)
        if not port_8791_free:
            raise RuntimeError("Port 8791 occupied")

        preflight_ok = True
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
        }, indent=2), encoding="utf-8", newline="\n")

        # PHASE D: One controlled runtime start
        child_env = os.environ.copy()
        child_env["OLLAMA_HOST"] = "127.0.0.1:11434"
        child_env["OLLAMA_NO_CLOUD"] = "1"

        stdout_path = EV / "RUNTIME_STARTUP_STDOUT.log"
        stderr_path = EV / "RUNTIME_STARTUP_STDERR.log"
        f_out = open(stdout_path, "wb")
        f_err = open(stderr_path, "wb")
        start_child_utc = utc_now()
        proc = subprocess.Popen([EXPECTED_EXE, "serve"], env=child_env, stdout=f_out, stderr=f_err)
        new_pid = proc.pid

        (EV / "PROCESS_IDENTITY.json").write_text(json.dumps({
            "pid": new_pid,
            "executable": EXPECTED_EXE,
            "command_line": f'"{EXPECTED_EXE}" serve',
            "start_utc": start_child_utc,
        }, indent=2), encoding="utf-8", newline="\n")

        # Start network observation during startup
        net_ok_0, conns_0, non_loop_0, net_err_0 = observe_network(new_pid)
        net_observations.append({"phase": "startup", "utc": utc_now(), "ok": net_ok_0, "conns": conns_0, "non_loopback": non_loop_0, "err": net_err_0})
        if not net_ok_0 or non_loop_0:
            raise RuntimeError(f"Network observation failed at startup: ok={net_ok_0} non_loop={non_loop_0} err={net_err_0}")

        # Wait for HTTP API_READY (max 60s, max 6 probes)
        api_ready, ready_reason, probe_timeline = wait_for_api_ready(proc)
        (EV / "READINESS_TIMELINE.json").write_text(json.dumps({
            "api_ready": api_ready,
            "reason": ready_reason,
            "probes": probe_timeline,
        }, indent=2), encoding="utf-8", newline="\n")
        if not api_ready:
            raise RuntimeError(f"API readiness failed: {ready_reason}")

        # Verify loopback listener (IPv4 & IPv6 check)
        ok_p, ports_live, p_err_live = get_ports()
        if not ok_p:
            raise RuntimeError(f"Port query failed: {p_err_live}")
        listeners_11434 = [p for p in ports_live if p.get("LocalPort") == 11434 and p.get("State") == 2]
        if len(listeners_11434) != 1 or listeners_11434[0].get("LocalAddress") != "127.0.0.1" or listeners_11434[0].get("OwningProcess") != new_pid:
            raise RuntimeError(f"Invalid listener on 11434: {listeners_11434}")
        loopback_verified = True
        (EV / "PORT_OWNERSHIP.json").write_text(json.dumps({
            "utc": utc_now(),
            "expected_pid": new_pid,
            "listeners_11434": listeners_11434,
            "port_8791": [p for p in ports_live if p.get("LocalPort") == 8791],
        }, indent=2), encoding="utf-8", newline="\n")

        # 1x GET /api/tags and 1x GET /api/ps
        st_tags, data_tags = http_get_json("http://127.0.0.1:11434/api/tags")
        st_ps, data_ps = http_get_json("http://127.0.0.1:11434/api/ps")
        qwen = [m for m in data_tags.get("models", []) if m.get("name") == "qwen3:1.7b"]
        if len(qwen) != 1 or data_ps.get("models") != []:
            raise RuntimeError(f"Model inventory/ps check failed: qwen={len(qwen)} ps={data_ps}")
        model_inventory_verified = True
        (EV / "LOCAL_API_READBACK.json").write_text(json.dumps({
            "utc": utc_now(),
            "tags_status": st_tags,
            "ps_status": st_ps,
            "ps_data": data_ps,
        }, indent=2), encoding="utf-8", newline="\n")
        (EV / "LOCAL_MODEL_INVENTORY.json").write_text(json.dumps({
            "utc": utc_now(),
            "model_count": len(data_tags.get("models", [])),
            "qwen3_1_7b": qwen[0],
        }, indent=2), encoding="utf-8", newline="\n")

        # Network observation after API calls
        net_ok_1, conns_1, non_loop_1, net_err_1 = observe_network(new_pid)
        net_observations.append({"phase": "post_api", "utc": utc_now(), "ok": net_ok_1, "conns": conns_1, "non_loopback": non_loop_1, "err": net_err_1})
        if not net_ok_1 or non_loop_1:
            raise RuntimeError(f"Network observation failed post-API: ok={net_ok_1} non_loop={non_loop_1} err={net_err_1}")
        network_ok = True

    except Exception as e:
        primary_error = f"{type(e).__name__}: {e}"
    finally:
        # PHASE E: Safe cleanup & evidence finalization (OLL-SEC-ERR-05)
        try:
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    cleanup_error = "Graceful terminate timed out (10s); no force kill used"
            if f_out is not None:
                f_out.close()
            if f_err is not None:
                f_err.close()

            if (EV / "RUNTIME_STARTUP_STDERR.log").exists():
                err_txt = (EV / "RUNTIME_STARTUP_STDERR.log").read_text(encoding="utf-8", errors="replace")
                out_txt = (EV / "RUNTIME_STARTUP_STDOUT.log").read_text(encoding="utf-8", errors="replace")
                cloud_lines = [l.strip() for l in (out_txt + "\n" + err_txt).splitlines() if "cloud" in l.lower() or "127.0.0.1:11434" in l.lower()]
                cloud_disabled_verified = any("ollama cloud disabled: true" in l.lower() for l in cloud_lines)
                (EV / "CLOUD_DISABLED_EVIDENCE.json").write_text(json.dumps({
                    "utc": utc_now(),
                    "child_env_passed": {"OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1"},
                    "startup_log_matches": cloud_lines,
                    "cloud_disabled_verified": cloud_disabled_verified,
                }, indent=2), encoding="utf-8", newline="\n")

            (EV / "NETWORK_OBSERVATION.json").write_text(json.dumps({
                "utc": utc_now(),
                "observations": net_observations,
                "network_ok": network_ok,
            }, indent=2), encoding="utf-8", newline="\n")

            time.sleep(0.5)
            p_ok_f, procs_f, p_err_f = get_ollama_procs()
            ports_ok_f, ports_f, ports_err_f = get_ports()
            port_11434_f = classify_port_11434_state(ports_f, query_ok=ports_ok_f)
            cleanup_clean = (p_ok_f and len(procs_f) == 0 and port_11434_f == "READY" and cleanup_error is None)
            (EV / "CLEANUP_EVIDENCE.json").write_text(json.dumps({
                "utc": utc_now(),
                "stopped_pid": new_pid,
                "proc_query_ok": p_ok_f,
                "remaining_processes": procs_f,
                "port_query_ok": ports_ok_f,
                "port_11434_state": port_11434_f,
                "cleanup_error": cleanup_error,
                "cleanup_clean": cleanup_clean,
            }, indent=2), encoding="utf-8", newline="\n")

            res_after = get_ram_gpu()
            res_after["utc"] = utc_now()
            (EV / "RESOURCE_AFTER.json").write_text(json.dumps(res_after, indent=2), encoding="utf-8", newline="\n")
        except Exception as ce:
            cleanup_error = f"{type(ce).__name__}: {ce}"
            cleanup_clean = False

        gates, final_gate = evaluate_acceptance_gates(
            preflight_ok=preflight_ok,
            cloud_disabled_verified=cloud_disabled_verified,
            loopback_verified=loopback_verified,
            api_ready=api_ready,
            model_inventory_verified=model_inventory_verified,
            network_ok=network_ok,
            cleanup_clean=cleanup_clean,
            primary_error=primary_error,
        )
        manifest["end_utc"] = utc_now()
        manifest["new_pid"] = new_pid
        manifest["primary_error"] = primary_error
        manifest["cleanup_error"] = cleanup_error
        manifest["acceptance_gates"] = gates
        manifest["final_gate"] = final_gate
        manifest["os_level_network_isolation"] = "NOT_VERIFIED"
        (EV / "RUN_MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8", newline="\n")

        sums = [f"{sha256_file(p)}  {p.name}" for p in sorted(EV.iterdir()) if p.is_file() and p.name != "SHA256SUMS.txt"]
        (EV / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")

        ev_zip = BASE / "CAD_M1.3_OLL_SEC_01_RUNTIME_R03_EVIDENCE.zip"
        with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(EV.iterdir()):
                if p.is_file():
                    zf.write(p, arcname=p.name)

        print(json.dumps({
            "new_pid": new_pid,
            "primary_error": primary_error,
            "cleanup_error": cleanup_error,
            "acceptance_gates": gates,
            "final_gate": final_gate,
            "evidence_zip": str(ev_zip),
            "evidence_zip_size": ev_zip.stat().st_size,
            "evidence_zip_sha256": sha256_file(ev_zip),
        }, indent=2))


if __name__ == "__main__":
    main()
