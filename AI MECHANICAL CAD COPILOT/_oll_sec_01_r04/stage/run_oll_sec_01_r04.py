#!/usr/bin/env python3
"""Hardened offline-audited runtime verification harness R04 (CAD-M1.3-OLL-SEC-01-R04-OFFLINE).

Fixes F01-F06:
- F01: Fail-closed PowerShell queries (no SilentlyContinue, non-empty stderr fails closed, full schema checks).
- F02: Full socket & process-tree validation (root + descendants, wildcard 0.0.0.0/:: rejected on all ports, PID identity check).
- F03: Single monotonic 60s absolute deadline from startup through readiness + unbuffered socket HTTP read deadline.
- F04: Periodic deterministic network observation from startup through post-API (query failure never treated as empty).
- F05: Strict cleanup verification (process tree, port 11434, port 8791), distinct BLOCKED/PARTIAL/FAIL/PASS_LIVE_APP_SCOPE, per-run isolated evidence dir.
- F06: Complete evidence finalization on every branch; unexecuted steps explicitly recorded as NOT_RUN.
"""
import hashlib
import json
import os
import pathlib
import socket
import subprocess
import time
import zipfile
from datetime import datetime, timezone
from urllib.parse import urlsplit

EXPECTED_EXE = r"C:\Users\Asus-FPT\AppData\Local\Programs\Ollama\ollama.exe"
EXPECTED_VER = "0.40.19"
MIN_RAM_BYTES = 2 * 1024 * 1024 * 1024  # 2,147,483,648 bytes
DEFAULT_BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r04")

LOOPBACK_ADDRS = frozenset({"127.0.0.1", "::1"})
PLACEHOLDER_ADDRS = frozenset({"0.0.0.0", "::"})
ALLOWED_PORT_11434 = 11434
GATEWAY_PORT = 8791


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def make_run_evidence_dir(base_dir: pathlib.Path, run_id: str | None = None) -> tuple[str, pathlib.Path]:
    """Create a unique per-run evidence directory; never reuse an existing run directory (F05)."""
    if not run_id:
        run_id = datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%S_%fZ")
    ev_dir = base_dir / "runs" / run_id
    if ev_dir.exists():
        raise FileExistsError(f"Evidence directory already exists (isolation violation): {ev_dir}")
    ev_dir.mkdir(parents=True, exist_ok=False)
    return run_id, ev_dir


def run_ps(cmd: str, timeout: int = 15):
    try:
        p = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return p.returncode, p.stdout.strip(), p.stderr.strip(), None
    except subprocess.TimeoutExpired as e:
        return -1, "", "", f"PowerShell timeout: {e}"
    except OSError as e:
        return -1, "", "", f"PowerShell OS error: {e}"


def _parse_ps_json_list(rc: int, out: str, err: str, exc_msg: str | None):
    """Fail-closed parser for PowerShell JSON list queries (F01).

    Rejects timeout, nonzero rc, non-empty stderr (even if rc=0 and stdout='[]'),
    empty stdout, invalid JSON, and non-list top-level types.
    """
    if exc_msg:
        return False, [], exc_msg
    if rc != 0:
        return False, [], f"PowerShell nonzero exit {rc}: {err}"
    if err:
        return False, [], f"PowerShell non-empty stderr: {err}"
    if not out:
        return False, [], "PowerShell empty stdout"
    try:
        data = json.loads(out)
    except ValueError as e:
        return False, [], f"Invalid JSON: {e}"
    if not isinstance(data, list):
        return False, [], f"Unexpected top-level type: {type(data).__name__}"
    return True, data, None


def validate_process_records(procs) -> tuple[bool, str | None]:
    if not isinstance(procs, list):
        return False, f"Process inventory must be list, got {type(procs).__name__}"
    for idx, p in enumerate(procs):
        if not isinstance(p, dict):
            return False, f"Process record[{idx}] is not dict"
        if type(p.get("ProcessId")) is not int or p["ProcessId"] < 0:
            return False, f"Process record[{idx}] invalid ProcessId"
        if type(p.get("ParentProcessId")) is not int or p["ParentProcessId"] < 0:
            return False, f"Process record[{idx}] invalid ParentProcessId"
        if not isinstance(p.get("Name"), str) or not p["Name"]:
            return False, f"Process record[{idx}] invalid Name"
        exe = p.get("ExecutablePath")
        if exe is not None and not isinstance(exe, str):
            return False, f"Process record[{idx}] invalid ExecutablePath"
    return True, None


def validate_network_records(sockets) -> tuple[bool, str | None]:
    if not isinstance(sockets, list):
        return False, f"Network inventory must be list, got {type(sockets).__name__}"
    for idx, s in enumerate(sockets):
        if not isinstance(s, dict):
            return False, f"Socket record[{idx}] is not dict"
        la = s.get("LocalAddress")
        lp = s.get("LocalPort")
        ra = s.get("RemoteAddress")
        rp = s.get("RemotePort")
        st = s.get("State")
        pid = s.get("OwningProcess")
        if not isinstance(la, str) or not la:
            return False, f"Socket record[{idx}] invalid LocalAddress"
        if type(lp) is not int or not (0 <= lp <= 65535):
            return False, f"Socket record[{idx}] invalid LocalPort"
        if not isinstance(ra, str) or not ra:
            return False, f"Socket record[{idx}] invalid RemoteAddress"
        if type(rp) is not int or not (0 <= rp <= 65535):
            return False, f"Socket record[{idx}] invalid RemotePort"
        if type(st) is not int:
            return False, f"Socket record[{idx}] invalid State"
        if type(pid) is not int or pid < 0:
            return False, f"Socket record[{idx}] invalid OwningProcess"
    return True, None


def get_ram_gpu():
    rc, out, err, exc = run_ps(
        "$ErrorActionPreference='Stop';"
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
    if exc or rc != 0 or err or not out:
        raise RuntimeError(f"RAM/GPU query failed: rc={rc} err={err} exc={exc}")
    return json.loads(out)


def get_all_procs():
    """Full process inventory without SilentlyContinue (F01)."""
    rc, out, err, exc = run_ps(
        "$ErrorActionPreference='Stop';"
        "$p=@(Get-CimInstance Win32_Process | "
        "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,CreationDate);"
        "ConvertTo-Json -InputObject $p -Compress"
    )
    ok, data, reason = _parse_ps_json_list(rc, out, err, exc)
    if not ok:
        return False, [], reason
    valid, v_err = validate_process_records(data)
    if not valid:
        return False, [], v_err
    return True, data, None


def get_ollama_procs():
    """Filter Ollama/llama/gateway processes from full validated inventory (F01)."""
    ok, all_procs, reason = get_all_procs()
    if not ok:
        return False, [], reason
    matched = [
        p for p in all_procs
        if any(k in p["Name"].lower() for k in ("ollama", "llama", "gateway"))
    ]
    return True, matched, None


def get_ports():
    """Full TCP socket inventory without SilentlyContinue (F01)."""
    rc, out, err, exc = run_ps(
        "$ErrorActionPreference='Stop';"
        "$c=@(Get-NetTCPConnection | "
        "Select-Object LocalAddress,LocalPort,RemoteAddress,RemotePort,State,OwningProcess);"
        "ConvertTo-Json -InputObject $c -Compress"
    )
    ok, data, reason = _parse_ps_json_list(rc, out, err, exc)
    if not ok:
        return False, [], reason
    valid, v_err = validate_network_records(data)
    if not valid:
        return False, [], v_err
    return True, data, None


def classify_port_state(ports, target_port: int, query_ok: bool = True) -> str:
    """Fail-closed classifier for target_port (11434 or 8791) across IPv4 & IPv6 (F01/F02/F05)."""
    if not query_ok or not isinstance(ports, list):
        return "BLOCKED"
    for p in ports:
        if not isinstance(p, dict):
            return "BLOCKED"
        lp = p.get("LocalPort")
        st = p.get("State")
        pid = p.get("OwningProcess")
        la = p.get("LocalAddress")
        if (
            type(lp) is not int
            or not (0 <= lp <= 65535)
            or type(st) is not int
            or type(pid) is not int
            or pid < 0
            or not isinstance(la, str)
            or not la
        ):
            return "BLOCKED"
        if "RemoteAddress" in p and (not isinstance(p["RemoteAddress"], str) or not p["RemoteAddress"]):
            return "BLOCKED"
        if "RemotePort" in p and (type(p["RemotePort"]) is not int or not (0 <= p["RemotePort"] <= 65535)):
            return "BLOCKED"
        if lp == target_port:
            if st == 11 and pid == 0:
                continue
            return "BLOCKED"
    return "READY"


def classify_port_11434_state(ports, query_ok: bool = True) -> str:
    return classify_port_state(ports, ALLOWED_PORT_11434, query_ok=query_ok)


def classify_port_8791_state(ports, query_ok: bool = True) -> str:
    return classify_port_state(ports, GATEWAY_PORT, query_ok=query_ok)


def get_process_tree_pids(root_pid: int, all_procs: list[dict], *, expected_exe: str | None = EXPECTED_EXE):
    """Verify root PID identity and resolve all descendant PIDs (F02)."""
    valid, v_err = validate_process_records(all_procs)
    if not valid:
        return False, set(), f"Malformed process inventory: {v_err}"
    by_pid = {p["ProcessId"]: p for p in all_procs}
    root = by_pid.get(root_pid)
    if root is None:
        return False, set(), f"PID_IDENTITY_MISMATCH: root PID {root_pid} not found"
    if expected_exe is not None:
        actual_exe = root.get("ExecutablePath") or ""
        if os.path.normcase(os.path.normpath(actual_exe)) != os.path.normcase(os.path.normpath(expected_exe)):
            return False, set(), f"PID_IDENTITY_MISMATCH: expected {expected_exe}, got {actual_exe}"
    children_map: dict[int, list[int]] = {}
    for p in all_procs:
        children_map.setdefault(p["ParentProcessId"], []).append(p["ProcessId"])
    tree = {root_pid}
    queue = [root_pid]
    while queue:
        cur = queue.pop(0)
        for child in children_map.get(cur, []):
            if child not in tree:
                tree.add(child)
                queue.append(child)
    return True, tree, None


def validate_runtime_network(sockets: list[dict], tree_pids: set[int], *, root_pid: int, allowed_port: int = ALLOWED_PORT_11434):
    """Validate all listeners & connections for root PID and all descendants (F02)."""
    valid, v_err = validate_network_records(sockets)
    if not valid:
        return False, [{"type": "MALFORMED_SOCKET_INVENTORY", "detail": v_err}]
    violations = []
    for s in sockets:
        pid = s["OwningProcess"]
        la = s["LocalAddress"]
        lp = s["LocalPort"]
        ra = s["RemoteAddress"]
        st = s["State"]

        # Unauthorized listener on 11434 by another PID
        if st == 2 and lp == allowed_port and pid != root_pid:
            violations.append({"type": "FOREIGN_LISTENER_ON_11434", "socket": s})

        if pid not in tree_pids:
            continue

        if st == 2:  # Listen
            if la not in LOOPBACK_ADDRS:
                violations.append({"type": "NON_LOOPBACK_OR_WILDCARD_LISTENER", "socket": s})
            elif lp != allowed_port or pid != root_pid:
                violations.append({"type": "UNEXPECTED_LISTENER_PORT_OR_PID", "socket": s})
        elif st == 11:  # TimeWait
            if la not in LOOPBACK_ADDRS or ra not in (LOOPBACK_ADDRS | PLACEHOLDER_ADDRS):
                violations.append({"type": "NON_LOOPBACK_TIME_WAIT", "socket": s})
        elif st == 1:  # Bound
            if la not in LOOPBACK_ADDRS:
                violations.append({"type": "NON_LOOPBACK_BOUND_SOCKET", "socket": s})
        else:  # Active connection (Established=5, SynSent=3, etc.)
            if la not in LOOPBACK_ADDRS or ra not in LOOPBACK_ADDRS:
                violations.append({"type": "UNEXPECTED_NON_LOOPBACK_CONNECTION", "socket": s})

    return len(violations) == 0, violations


def http_get_json_deadline(url: str, *, absolute_deadline: float, max_probe_timeout_s: float = 5.0):
    """Unbuffered loopback HTTP/1.1 GET enforcing BOTH per-probe timeout AND absolute deadline across headers & body (F03)."""
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Only loopback HTTP allowed")
    host = parsed.hostname
    port = parsed.port or 80
    path = parsed.path or "/"

    now = time.monotonic()
    rem_abs = absolute_deadline - now
    if rem_abs <= 0:
        raise TimeoutError("Absolute deadline already exceeded before probe")
    eff_deadline = min(now + max_probe_timeout_s, absolute_deadline)

    def _rem():
        r = eff_deadline - time.monotonic()
        if r <= 0:
            raise TimeoutError("HTTP probe or absolute deadline exceeded")
        return r

    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=_rem())
        req = f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nConnection: close\r\n\r\n".encode("ascii")
        sock.settimeout(_rem())
        sock.sendall(req)

        buf = bytearray()
        hdr_end = -1
        while hdr_end == -1:
            sock.settimeout(_rem())
            chunk = sock.recv(4096)
            if not chunk:
                raise OSError("EOF before HTTP headers")
            buf.extend(chunk)
            hdr_end = buf.find(b"\r\n\r\n")
            if len(buf) > 65536 and hdr_end == -1:
                raise ValueError("HTTP headers too large")

        raw_hdr = bytes(buf[:hdr_end]).decode("iso-8859-1")
        body = bytearray(buf[hdr_end + 4:])
        lines = raw_hdr.split("\r\n")
        parts = lines[0].split(" ", 2)
        if len(parts) < 2 or not parts[1].isdigit():
            raise ValueError("Malformed HTTP status line")
        status_code = int(parts[1])
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if "content-length" in headers:
            cl = int(headers["content-length"])
            while len(body) < cl:
                sock.settimeout(_rem())
                chunk = sock.recv(min(4096, cl - len(body)))
                if not chunk:
                    raise OSError("Truncated HTTP body")
                body.extend(chunk)
            body_bytes = bytes(body[:cl])
        else:
            while True:
                sock.settimeout(_rem())
                chunk = sock.recv(4096)
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > 2 * 1024 * 1024:
                    raise ValueError("HTTP body too large")
            body_bytes = bytes(body)

        # Reject HTTP success if completed AFTER absolute deadline (F03)
        if time.monotonic() > absolute_deadline:
            raise TimeoutError("HTTP response completed after absolute deadline")

        data = json.loads(body_bytes.decode("utf-8"))
        return status_code, data
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def observe_runtime_network_snapshot(
    root_pid: int,
    *,
    phase: str,
    expected_exe: str | None = EXPECTED_EXE,
    get_all_procs_fn=None,
    get_ports_fn=None,
):
    """Single deterministic network observation snapshot for root + descendants (F02/F04)."""
    get_all_procs_fn = get_all_procs_fn or get_all_procs
    get_ports_fn = get_ports_fn or get_ports
    snap = {"phase": phase, "utc": utc_now(), "ok": False, "error": None, "tree_pids": [], "violations": []}

    p_ok, all_procs, p_err = get_all_procs_fn()
    if not p_ok:
        snap["error"] = f"Process inventory query failed: {p_err}"
        return False, snap

    id_ok, tree_pids, id_err = get_process_tree_pids(root_pid, all_procs, expected_exe=expected_exe)
    if not id_ok:
        snap["error"] = id_err
        return False, snap
    snap["tree_pids"] = sorted(tree_pids)

    n_ok, sockets, n_err = get_ports_fn()
    if not n_ok:
        snap["error"] = f"Network inventory query failed: {n_err}"
        return False, snap

    v_ok, violations = validate_runtime_network(sockets, tree_pids, root_pid=root_pid)
    snap["violations"] = violations
    snap["socket_count_total"] = len(sockets)
    snap["socket_count_tree"] = sum(1 for s in sockets if s.get("OwningProcess") in tree_pids)
    if not v_ok:
        snap["error"] = f"Network security violation: {violations[0]['type']}"
        return False, snap

    snap["ok"] = True
    return True, snap


def wait_for_api_ready(
    proc,
    *,
    absolute_deadline: float,
    max_probes: int = 6,
    probe_timeout_s: float = 5.0,
    min_interval_s: float = 3.0,
    observer_cb=None,
    http_get_fn=None,
):
    """Monotonic readiness probe loop bound to absolute startup deadline (F03/F04)."""
    http_get_fn = http_get_fn or http_get_json_deadline
    timeline = []
    for idx in range(1, max_probes + 1):
        if proc.poll() is not None:
            timeline.append({"probe": idx, "utc": utc_now(), "result": "PROCESS_EXITED", "returncode": proc.returncode})
            return False, "PROCESS_EXITED", timeline
        rem = absolute_deadline - time.monotonic()
        if rem <= 0:
            timeline.append({"probe": idx, "utc": utc_now(), "result": "DEADLINE_EXCEEDED"})
            return False, "DEADLINE_EXCEEDED", timeline

        if observer_cb is not None:
            obs_ok, obs_err = observer_cb(f"readiness_probe_{idx}")
            if not obs_ok:
                timeline.append({"probe": idx, "utc": utc_now(), "result": "NETWORK_OBSERVATION_FAILED", "error": obs_err})
                return False, "NETWORK_OBSERVATION_FAILED", timeline

        rem = absolute_deadline - time.monotonic()
        if rem <= 0:
            timeline.append({"probe": idx, "utc": utc_now(), "result": "DEADLINE_EXCEEDED"})
            return False, "DEADLINE_EXCEEDED", timeline

        p_to = min(probe_timeout_s, rem)
        p_t0 = time.monotonic()
        entry = {"probe": idx, "utc": utc_now(), "timeout_s": round(p_to, 3)}
        try:
            st, data = http_get_fn(
                "http://127.0.0.1:11434/api/version",
                absolute_deadline=absolute_deadline,
                max_probe_timeout_s=p_to,
            )
            entry["duration_s"] = round(time.monotonic() - p_t0, 3)
            entry["http_status"] = st
            if time.monotonic() > absolute_deadline:
                entry["result"] = "DEADLINE_EXCEEDED_POST_HTTP"
                timeline.append(entry)
                return False, "DEADLINE_EXCEEDED", timeline
            if st == 200 and isinstance(data, dict) and data.get("version") == EXPECTED_VER:
                entry["result"] = "API_READY"
                entry["data"] = data
                timeline.append(entry)
                return True, "API_READY", timeline
            entry["result"] = "INVALID_VERSION_RESPONSE"
            entry["data"] = data
            timeline.append(entry)
            return False, "INVALID_VERSION_RESPONSE", timeline
        except (TimeoutError, OSError) as e:
            entry["duration_s"] = round(time.monotonic() - p_t0, 3)
            entry["exception"] = f"{type(e).__name__}: {e}"
            entry["result"] = "TRANSIENT_RETRYABLE"
            timeline.append(entry)
        except ValueError as e:
            entry["duration_s"] = round(time.monotonic() - p_t0, 3)
            entry["exception"] = f"ValueError: {e}"
            entry["result"] = "INVALID_RESPONSE_NO_RETRY"
            timeline.append(entry)
            return False, "INVALID_RESPONSE_NO_RETRY", timeline

        if idx < max_probes:
            rem_after = absolute_deadline - time.monotonic()
            if rem_after <= 0:
                return False, "DEADLINE_EXCEEDED", timeline
            time.sleep(min(min_interval_s, rem_after))
    return False, "PROBE_LIMIT_EXCEEDED", timeline


def verify_cleanup(*, stopped_pid, cleanup_error=None, get_ollama_procs_fn=None, get_ports_fn=None):
    """Verify process tree, port 11434, and port 8791 after shutdown (F05)."""
    get_ollama_procs_fn = get_ollama_procs_fn or get_ollama_procs
    get_ports_fn = get_ports_fn or get_ports
    p_ok, procs_f, p_err = get_ollama_procs_fn()
    ports_ok, ports_f, ports_err = get_ports_fn()
    p11434 = classify_port_11434_state(ports_f, query_ok=ports_ok)
    p8791 = classify_port_8791_state(ports_f, query_ok=ports_ok)
    clean = (
        cleanup_error is None
        and p_ok
        and len(procs_f) == 0
        and ports_ok
        and p11434 == "READY"
        and p8791 == "READY"
    )
    return clean, {
        "utc": utc_now(),
        "stopped_pid": stopped_pid,
        "proc_query_ok": p_ok,
        "proc_query_error": p_err,
        "remaining_processes": procs_f,
        "port_query_ok": ports_ok,
        "port_query_error": ports_err,
        "port_11434_state": p11434,
        "port_8791_state": p8791,
        "cleanup_error": cleanup_error,
        "cleanup_clean": clean,
    }


def determine_final_gate(
    *,
    preflight_ok: bool,
    runtime_started: bool,
    gates: dict,
    primary_error: str | None,
    cleanup_error: str | None,
    security_violation: bool = False,
) -> str:
    """Distinguish BLOCKED, FAIL, PARTIAL, and PASS_LIVE_APP_SCOPE (F05)."""
    if not preflight_ok and not runtime_started:
        return "BLOCKED"
    if security_violation or not gates.get("cleanup_clean", False) or cleanup_error is not None:
        return "FAIL"
    if all(gates.values()) and primary_error is None:
        return "PASS_LIVE_APP_SCOPE"
    return "PARTIAL"


def execute_verification(
    *,
    base_dir: pathlib.Path = DEFAULT_BASE,
    run_id: str | None = None,
    get_ram_gpu_fn=None,
    get_ollama_procs_fn=None,
    get_all_procs_fn=None,
    get_ports_fn=None,
    popen_fn=None,
    version_fn=None,
    http_get_fn=None,
    startup_deadline_s: float = 60.0,
):
    """Execute Phases C-E with isolated per-run evidence directory and complete finalization (F01-F06)."""
    get_ram_gpu_fn = get_ram_gpu_fn or get_ram_gpu
    get_ollama_procs_fn = get_ollama_procs_fn or get_ollama_procs
    get_all_procs_fn = get_all_procs_fn or get_all_procs
    get_ports_fn = get_ports_fn or get_ports
    popen_fn = popen_fn or subprocess.Popen
    http_get_fn = http_get_fn or http_get_json_deadline

    run_id, ev_dir = make_run_evidence_dir(base_dir, run_id=run_id)
    manifest = {"task_id": "CAD-M1.3-OLL-SEC-01-RUNTIME-R04", "run_id": run_id, "start_utc": utc_now()}

    primary_error = None
    cleanup_error = None
    security_violation = False
    runtime_started = False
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

    try:
        # Phase C: Immediate safety preflight
        res_before = get_ram_gpu_fn()
        res_before["utc"] = utc_now()
        (ev_dir / "RESOURCE_BEFORE.json").write_text(json.dumps(res_before, indent=2), encoding="utf-8", newline="\n")
        if res_before["ram_free_bytes"] < MIN_RAM_BYTES:
            raise RuntimeError(f"PREFLIGHT_LOW_RAM: {res_before['ram_free_bytes']} < {MIN_RAM_BYTES}")

        if version_fn is not None:
            ver_rc, ver_out = version_fn()
        else:
            vp = subprocess.run([EXPECTED_EXE, "--version"], capture_output=True, text=True, timeout=10)
            ver_rc, ver_out = vp.returncode, vp.stdout.strip()
        if ver_rc != 0 or EXPECTED_VER not in ver_out:
            raise RuntimeError(f"PREFLIGHT_VERSION_MISMATCH: rc={ver_rc} out={ver_out}")

        p_ok, procs_now, p_err = get_ollama_procs_fn()
        if not p_ok or len(procs_now) != 0:
            raise RuntimeError(f"PREFLIGHT_PROCESS_CONFLICT: ok={p_ok} count={len(procs_now)} err={p_err}")

        ports_ok, ports_now, ports_err = get_ports_fn()
        p11434 = classify_port_11434_state(ports_now, query_ok=ports_ok)
        p8791 = classify_port_8791_state(ports_now, query_ok=ports_ok)
        if p11434 != "READY" or p8791 != "READY":
            raise RuntimeError(f"PREFLIGHT_PORT_CONFLICT: 11434={p11434} 8791={p8791} err={ports_err}")

        preflight_ok = True
        (ev_dir / "RESUME_PREFLIGHT.json").write_text(json.dumps({
            "utc": utc_now(),
            "ram_free_bytes": res_before["ram_free_bytes"],
            "executable": EXPECTED_EXE,
            "version_output": ver_out,
            "port_11434_status": p11434,
            "port_8791_status": p8791,
        }, indent=2), encoding="utf-8", newline="\n")

        # Phase D: Exactly 1 controlled runtime start + single absolute deadline (F03)
        child_env = os.environ.copy()
        child_env["OLLAMA_HOST"] = "127.0.0.1:11434"
        child_env["OLLAMA_NO_CLOUD"] = "1"
        stdout_path = ev_dir / "RUNTIME_STARTUP_STDOUT.log"
        stderr_path = ev_dir / "RUNTIME_STARTUP_STDERR.log"
        f_out = open(stdout_path, "wb")
        f_err = open(stderr_path, "wb")

        startup_t0 = time.monotonic()
        absolute_deadline = startup_t0 + startup_deadline_s
        start_child_utc = utc_now()
        proc = popen_fn([EXPECTED_EXE, "serve"], env=child_env, stdout=f_out, stderr=f_err)
        runtime_started = True
        new_pid = proc.pid
        (ev_dir / "PROCESS_IDENTITY.json").write_text(json.dumps({
            "pid": new_pid,
            "executable": EXPECTED_EXE,
            "start_utc": start_child_utc,
        }, indent=2), encoding="utf-8", newline="\n")

        def _obs_cb(phase_name: str):
            ok_o, snap = observe_runtime_network_snapshot(
                new_pid,
                phase=phase_name,
                expected_exe=EXPECTED_EXE,
                get_all_procs_fn=get_all_procs_fn,
                get_ports_fn=get_ports_fn,
            )
            net_observations.append(snap)
            if not ok_o:
                return False, snap.get("error")
            return True, None

        # Initial network observation at startup (F04)
        obs0_ok, obs0_err = _obs_cb("startup")
        if not obs0_ok:
            security_violation = True
            raise RuntimeError(f"SECURITY_NETWORK_VIOLATION: {obs0_err}")

        # Readiness loop sharing the SAME absolute_deadline (F03)
        api_ready, ready_reason, probe_timeline = wait_for_api_ready(
            proc,
            absolute_deadline=absolute_deadline,
            observer_cb=_obs_cb,
            http_get_fn=http_get_fn,
        )
        (ev_dir / "READINESS_TIMELINE.json").write_text(json.dumps({
            "api_ready": api_ready,
            "reason": ready_reason,
            "probes": probe_timeline,
        }, indent=2), encoding="utf-8", newline="\n")
        if not api_ready:
            if ready_reason == "NETWORK_OBSERVATION_FAILED":
                security_violation = True
            raise RuntimeError(f"API_READINESS_FAILED: {ready_reason}")

        # Loopback listener verification
        ports_ok_l, ports_live, ports_err_l = get_ports_fn()
        if not ports_ok_l:
            raise RuntimeError(f"PORT_QUERY_FAILED: {ports_err_l}")
        listeners_11434 = [p for p in ports_live if p["LocalPort"] == ALLOWED_PORT_11434 and p["State"] == 2]
        if len(listeners_11434) != 1 or listeners_11434[0]["LocalAddress"] != "127.0.0.1" or listeners_11434[0]["OwningProcess"] != new_pid:
            security_violation = True
            raise RuntimeError(f"LOOPBACK_BINDING_VIOLATION: {listeners_11434}")
        loopback_verified = True
        (ev_dir / "PORT_OWNERSHIP.json").write_text(json.dumps({
            "utc": utc_now(),
            "expected_pid": new_pid,
            "listeners_11434": listeners_11434,
        }, indent=2), encoding="utf-8", newline="\n")

        # 1x GET /api/tags and 1x GET /api/ps
        api_deadline = time.monotonic() + 15.0
        st_tags, data_tags = http_get_fn("http://127.0.0.1:11434/api/tags", absolute_deadline=api_deadline, max_probe_timeout_s=5.0)
        st_ps, data_ps = http_get_fn("http://127.0.0.1:11434/api/ps", absolute_deadline=api_deadline, max_probe_timeout_s=5.0)
        qwen = [m for m in data_tags.get("models", []) if m.get("name") == "qwen3:1.7b"]
        if st_tags != 200 or st_ps != 200 or len(qwen) != 1 or data_ps.get("models") != []:
            raise RuntimeError(f"LOCAL_API_MISMATCH: tags={st_tags} ps={st_ps} qwen={len(qwen)}")
        model_inventory_verified = True
        (ev_dir / "LOCAL_API_READBACK.json").write_text(json.dumps({
            "utc": utc_now(), "tags_status": st_tags, "ps_status": st_ps, "ps_data": data_ps,
        }, indent=2), encoding="utf-8", newline="\n")
        (ev_dir / "LOCAL_MODEL_INVENTORY.json").write_text(json.dumps({
            "utc": utc_now(), "model_count": len(data_tags.get("models", [])), "qwen3_1_7b": qwen[0],
        }, indent=2), encoding="utf-8", newline="\n")

        # Post-API network observation (F04)
        obs1_ok, obs1_err = _obs_cb("post_api")
        if not obs1_ok:
            security_violation = True
            raise RuntimeError(f"SECURITY_NETWORK_VIOLATION: {obs1_err}")
        network_ok = True

    except Exception as e:
        primary_error = f"{type(e).__name__}: {e}"
    finally:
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

            if runtime_started and (ev_dir / "RUNTIME_STARTUP_STDERR.log").exists():
                err_txt = (ev_dir / "RUNTIME_STARTUP_STDERR.log").read_text(encoding="utf-8", errors="replace")
                out_txt = (ev_dir / "RUNTIME_STARTUP_STDOUT.log").read_text(encoding="utf-8", errors="replace")
                cloud_lines = [l.strip() for l in (out_txt + "\n" + err_txt).splitlines() if "cloud" in l.lower() or "127.0.0.1:11434" in l.lower()]
                cloud_disabled_verified = any("ollama cloud disabled: true" in l.lower() for l in cloud_lines)
                if not cloud_disabled_verified:
                    security_violation = True
                (ev_dir / "CLOUD_DISABLED_EVIDENCE.json").write_text(json.dumps({
                    "utc": utc_now(),
                    "startup_log_matches": cloud_lines,
                    "cloud_disabled_verified": cloud_disabled_verified,
                }, indent=2), encoding="utf-8", newline="\n")
            else:
                (ev_dir / "CLOUD_DISABLED_EVIDENCE.json").write_text(json.dumps({"status": "NOT_RUN"}, indent=2), encoding="utf-8", newline="\n")

            if not (ev_dir / "READINESS_TIMELINE.json").exists():
                (ev_dir / "READINESS_TIMELINE.json").write_text(json.dumps({"status": "NOT_RUN"}, indent=2), encoding="utf-8", newline="\n")
            if not (ev_dir / "LOCAL_API_READBACK.json").exists():
                (ev_dir / "LOCAL_API_READBACK.json").write_text(json.dumps({"status": "NOT_RUN"}, indent=2), encoding="utf-8", newline="\n")
            if not (ev_dir / "LOCAL_MODEL_INVENTORY.json").exists():
                (ev_dir / "LOCAL_MODEL_INVENTORY.json").write_text(json.dumps({"status": "NOT_RUN"}, indent=2), encoding="utf-8", newline="\n")
            (ev_dir / "NETWORK_OBSERVATION.json").write_text(json.dumps({
                "status": "EXECUTED" if net_observations else "NOT_RUN",
                "observations": net_observations,
                "network_ok": network_ok,
            }, indent=2), encoding="utf-8", newline="\n")

            cleanup_clean, cleanup_data = verify_cleanup(
                stopped_pid=new_pid,
                cleanup_error=cleanup_error,
                get_ollama_procs_fn=get_ollama_procs_fn,
                get_ports_fn=get_ports_fn,
            )
            (ev_dir / "CLEANUP_EVIDENCE.json").write_text(json.dumps(cleanup_data, indent=2), encoding="utf-8", newline="\n")

            try:
                res_after = get_ram_gpu_fn()
                res_after["utc"] = utc_now()
                (ev_dir / "RESOURCE_AFTER.json").write_text(json.dumps(res_after, indent=2), encoding="utf-8", newline="\n")
            except Exception as re_exc:
                (ev_dir / "RESOURCE_AFTER.json").write_text(json.dumps({"error": str(re_exc)}, indent=2), encoding="utf-8", newline="\n")
        except Exception as ce:
            cleanup_error = f"{type(ce).__name__}: {ce}"
            cleanup_clean = False

        gates = {
            "preflight_ok": preflight_ok,
            "cloud_disabled_verified": cloud_disabled_verified,
            "loopback_verified": loopback_verified,
            "api_ready": api_ready,
            "model_inventory_verified": model_inventory_verified,
            "network_ok": network_ok,
            "cleanup_clean": cleanup_clean,
        }
        final_gate = determine_final_gate(
            preflight_ok=preflight_ok,
            runtime_started=runtime_started,
            gates=gates,
            primary_error=primary_error,
            cleanup_error=cleanup_error,
            security_violation=security_violation,
        )
        manifest.update({
            "end_utc": utc_now(),
            "runtime_started": runtime_started,
            "new_pid": new_pid,
            "primary_error": primary_error,
            "cleanup_error": cleanup_error,
            "security_violation": security_violation,
            "acceptance_gates": gates,
            "final_gate": final_gate,
            "os_level_network_isolation": "NOT_VERIFIED",
        })
        (ev_dir / "RUN_MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8", newline="\n")

    return manifest, ev_dir


if __name__ == "__main__":
    m, d = execute_verification()
    print(json.dumps({"run_id": m["run_id"], "final_gate": m["final_gate"], "evidence_dir": str(d)}, indent=2))
