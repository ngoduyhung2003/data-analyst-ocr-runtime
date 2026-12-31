#!/usr/bin/env python3
"""Targeted R04a offline-audited runtime verification harness (CAD-M1.3-OLL-SEC-01-R04A-OFFLINE).

Addresses ERR-06 through ERR-11 on top of R04:
- ERR-06: Windows graceful shutdown via CREATE_NEW_PROCESS_GROUP + CTRL_BREAK_EVENT (no terminate/kill/taskkill /F).
- ERR-07: Full-inventory descendant cleanup tracking (PID + CreationDate + ExecutablePath), catching any lingering helper.
- ERR-08: Strict PASS_LIVE_APP_SCOPE requiring runtime_started=True, preflight_ok=True, all mandatory boolean True gates.
- ERR-09: Reject duplicate PIDs, invalid parent cycles/self-parent, missing CreationDate, PID reuse drift, and invalid Windows TCP states (e.g. State=99).
- ERR-10: Pass remaining absolute deadline into observer process/network queries; separate cleanup budget.
- ERR-11: Validate GPU query exit/format and qwen3:1.7b digest/size metadata; package runtime evidence with SHA256SUMS.txt.
"""
import hashlib
import json
import os
import pathlib
import re
import signal
import socket
import subprocess
import time
import zipfile
from datetime import datetime, timezone
from urllib.parse import urlsplit

EXPECTED_EXE = r"C:\Users\Asus-FPT\AppData\Local\Programs\Ollama\ollama.exe"
EXPECTED_VER = "0.40.20"
MIN_RAM_BYTES = 2 * 1024 * 1024 * 1024  # 2,147,483,648 bytes
DEFAULT_BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r04a")

LOOPBACK_ADDRS = frozenset({"127.0.0.1", "::1"})
PLACEHOLDER_ADDRS = frozenset({"0.0.0.0", "::"})
ALLOWED_PORT_11434 = 11434
GATEWAY_PORT = 8791

# Verified Windows Get-NetTCPConnection MIB_TCP_STATE values (1..12) + Bound (100)
VALID_WINDOWS_TCP_STATES = frozenset(range(1, 13)) | {100}

MANDATORY_GATE_KEYS = (
    "preflight_ok",
    "cloud_disabled_verified",
    "loopback_verified",
    "api_ready",
    "model_inventory_verified",
    "network_ok",
    "cleanup_clean",
)

_GPU_LINE_RE = re.compile(r"^[^,]+,\s*\d+\s*MiB,\s*\d+\s*MiB,\s*\d+\s*MiB$")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def make_run_evidence_dir(base_dir: pathlib.Path, run_id: str | None = None) -> tuple[str, pathlib.Path]:
    if not run_id:
        run_id = datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%S_%fZ")
    ev_dir = base_dir / "runs" / run_id
    if ev_dir.exists():
        raise FileExistsError(f"Evidence directory already exists (isolation violation): {ev_dir}")
    ev_dir.mkdir(parents=True, exist_ok=False)
    return run_id, ev_dir


def check_graceful_shutdown_support() -> tuple[bool, str | None]:
    """Verify Windows console process-group & CTRL_BREAK_EVENT support before LIVE start (ERR-06)."""
    if not hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        return False, "GRACEFUL_SHUTDOWN_UNSUPPORTED: subprocess.CREATE_NEW_PROCESS_GROUP unavailable"
    if not hasattr(signal, "CTRL_BREAK_EVENT"):
        return False, "GRACEFUL_SHUTDOWN_UNSUPPORTED: signal.CTRL_BREAK_EVENT unavailable"
    return True, None


def graceful_shutdown_process(proc, *, timeout_s: float = 10.0) -> tuple[bool, str | None]:
    """Send CTRL_BREAK_EVENT to our dedicated console process group; NEVER call terminate() or kill() (ERR-06)."""
    if proc is None:
        return True, None
    if proc.poll() is not None:
        return True, None
    supported, reason = check_graceful_shutdown_support()
    if not supported:
        return False, reason
    try:
        proc.send_signal(signal.CTRL_BREAK_EVENT)
    except (OSError, ValueError, AttributeError) as e:
        return False, f"Graceful CTRL_BREAK_EVENT failed: {type(e).__name__}: {e}"
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return False, f"Graceful shutdown timed out after {timeout_s}s; no force kill permitted"
    if proc.poll() is None:
        return False, "Process still alive after wait() returned"
    return True, None


def run_ps(cmd: str, timeout: float = 15.0):
    if timeout <= 0:
        return -1, "", "", "PowerShell timeout budget exhausted"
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
    """Validate process schema, reject duplicate PIDs and invalid self-parenting (ERR-09)."""
    if not isinstance(procs, list):
        return False, f"Process inventory must be list, got {type(procs).__name__}"
    seen_pids = set()
    for idx, p in enumerate(procs):
        if not isinstance(p, dict):
            return False, f"Process record[{idx}] is not dict"
        pid = p.get("ProcessId")
        ppid = p.get("ParentProcessId")
        if type(pid) is not int or pid < 0:
            return False, f"Process record[{idx}] invalid ProcessId"
        if pid in seen_pids:
            return False, f"DUPLICATE_PID: ProcessId {pid} appears multiple times"
        seen_pids.add(pid)
        if type(ppid) is not int or ppid < 0:
            return False, f"Process record[{idx}] invalid ParentProcessId"
        if pid != 0 and pid == ppid:
            return False, f"INVALID_PARENT_RELATIONSHIP: ProcessId {pid} equals ParentProcessId"
        if not isinstance(p.get("Name"), str) or not p["Name"]:
            return False, f"Process record[{idx}] invalid Name"
        exe = p.get("ExecutablePath")
        if exe is not None and not isinstance(exe, str):
            return False, f"Process record[{idx}] invalid ExecutablePath"
        cdate = p.get("CreationDate")
        if cdate is not None and not isinstance(cdate, str):
            return False, f"Process record[{idx}] invalid CreationDate"
    return True, None


def validate_network_records(sockets) -> tuple[bool, str | None]:
    """Validate socket schema and enforce verified Windows TCP state set 1..12 (ERR-09)."""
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
        if type(st) is not int or st not in VALID_WINDOWS_TCP_STATES:
            return False, f"Socket record[{idx}] invalid TCP State: {st}"
        if type(pid) is not int or pid < 0:
            return False, f"Socket record[{idx}] invalid OwningProcess"
    return True, None


def validate_gpu_info(gpu_str: str, gpu_rc: int = 0) -> tuple[bool, str | None]:
    """Validate GPU query succeeded and returned well-formed nvidia-smi CSV (ERR-11)."""
    if gpu_rc != 0:
        return False, f"GPU_QUERY_FAILED: nvidia-smi exited with rc={gpu_rc}"
    if not isinstance(gpu_str, str) or not gpu_str.strip():
        return False, "GPU_QUERY_FAILED: empty GPU output"
    lines = [l.strip() for l in gpu_str.strip().splitlines() if l.strip()]
    if not lines or not all(_GPU_LINE_RE.fullmatch(l) for l in lines):
        return False, f"GPU_QUERY_FAILED: malformed or error GPU output: {gpu_str[:120]}"
    return True, None


def validate_model_metadata(model_obj) -> tuple[bool, str | None]:
    """Validate qwen3:1.7b metadata includes non-empty digest and positive int size (ERR-11)."""
    if not isinstance(model_obj, dict):
        return False, "MODEL_METADATA_INVALID: model entry is not dict"
    if model_obj.get("name") != "qwen3:1.7b":
        return False, f"MODEL_METADATA_INVALID: unexpected name {model_obj.get('name')}"
    digest = model_obj.get("digest")
    if not isinstance(digest, str) or len(digest.strip()) < 12:
        return False, "MODEL_METADATA_INVALID: missing or invalid digest"
    size = model_obj.get("size")
    if type(size) is not int or size <= 0:
        return False, "MODEL_METADATA_INVALID: missing or invalid size"
    return True, None


def get_ram_gpu(timeout: float = 15.0):
    rc, out, err, exc = run_ps(
        "$ErrorActionPreference='Stop';"
        "$os=Get-CimInstance Win32_OperatingSystem;"
        "$m=Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory;"
        "$gOut=(& nvidia-smi --query-gpu=name,memory.total,memory.free,memory.used --format=csv,noheader 2>&1) -join \"`n\";"
        "$gRc=$LASTEXITCODE;"
        "[pscustomobject]@{"
        "ram_total_bytes=[int64]$os.TotalVisibleMemorySize*1024;"
        "ram_free_bytes=[int64]$os.FreePhysicalMemory*1024;"
        "ram_total_gb=[math]::Round($os.TotalVisibleMemorySize/1MB,2);"
        "ram_free_gb=[math]::Round($os.FreePhysicalMemory/1MB,2);"
        "committed_gb=[math]::Round($m.CommittedBytes/1GB,2);"
        "commit_limit_gb=[math]::Round($m.CommitLimit/1GB,2);"
        "gpu=$gOut;"
        "gpu_rc=$gRc"
        "} | ConvertTo-Json -Compress",
        timeout=timeout,
    )
    if exc or rc != 0 or err or not out:
        raise RuntimeError(f"RAM/GPU query failed: rc={rc} err={err} exc={exc}")
    data = json.loads(out)
    g_ok, g_err = validate_gpu_info(data.get("gpu", ""), data.get("gpu_rc", -1))
    if not g_ok:
        raise RuntimeError(g_err)
    return data


def get_all_procs(timeout: float = 15.0):
    rc, out, err, exc = run_ps(
        "$ErrorActionPreference='Stop';"
        "$p=@(Get-CimInstance Win32_Process | "
        "Select-Object ProcessId,ParentProcessId,Name,ExecutablePath,CommandLine,@{N='CreationDate';E={if($_.CreationDate){$_.CreationDate.ToUniversalTime().ToString('o')}else{''}}});"
        "ConvertTo-Json -InputObject $p -Compress",
        timeout=timeout,
    )
    ok, data, reason = _parse_ps_json_list(rc, out, err, exc)
    if not ok:
        return False, [], reason
    valid, v_err = validate_process_records(data)
    if not valid:
        return False, [], v_err
    return True, data, None


def get_ollama_procs(timeout: float = 15.0):
    ok, all_procs, reason = get_all_procs(timeout=timeout)
    if not ok:
        return False, [], reason
    matched = [
        p for p in all_procs
        if any(k in p["Name"].lower() for k in ("ollama", "llama", "gateway"))
    ]
    return True, matched, None


def get_ports(timeout: float = 15.0):
    rc, out, err, exc = run_ps(
        "$ErrorActionPreference='Stop';"
        "$c=@(Get-NetTCPConnection | "
        "Select-Object LocalAddress,LocalPort,RemoteAddress,RemotePort,State,OwningProcess);"
        "ConvertTo-Json -InputObject $c -Compress",
        timeout=timeout,
    )
    ok, data, reason = _parse_ps_json_list(rc, out, err, exc)
    if not ok:
        return False, [], reason
    valid, v_err = validate_network_records(data)
    if not valid:
        return False, [], v_err
    return True, data, None


def classify_port_state(ports, target_port: int, query_ok: bool = True) -> str:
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
            or st not in VALID_WINDOWS_TCP_STATES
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


def _norm_exe(path_str: str | None) -> str:
    return os.path.normcase(os.path.normpath(path_str or ""))


def get_process_tree_identities(
    root_pid: int,
    all_procs: list[dict],
    *,
    expected_exe: str | None = EXPECTED_EXE,
    observed_identities: dict[int, dict] | None = None,
):
    """Verify root PID & CreationDate/ExecutablePath identity, detect cycles & PID reuse, resolve full descendant tree (ERR-07/ERR-09)."""
    valid, v_err = validate_process_records(all_procs)
    if not valid:
        return False, {}, f"Malformed process inventory: {v_err}"

    by_pid = {p["ProcessId"]: p for p in all_procs}
    # Detect cycles in parent pointers among present processes
    for start_pid in by_pid:
        seen = set()
        cur = start_pid
        while cur in by_pid and cur != 0:
            if cur in seen:
                return False, {}, f"INVALID_PARENT_RELATIONSHIP: cycle detected involving PID {cur}"
            seen.add(cur)
            nxt = by_pid[cur]["ParentProcessId"]
            if nxt == cur:
                return False, {}, f"INVALID_PARENT_RELATIONSHIP: self-parent PID {cur}"
            cur = nxt

    root = by_pid.get(root_pid)
    if root is None:
        return False, {}, f"PID_IDENTITY_MISMATCH: root PID {root_pid} not found"
    if not isinstance(root.get("CreationDate"), str) or not root["CreationDate"].strip():
        return False, {}, f"PID_IDENTITY_MISMATCH: root PID {root_pid} missing CreationDate"
    if expected_exe is not None and _norm_exe(root.get("ExecutablePath")) != _norm_exe(expected_exe):
        return False, {}, f"PID_IDENTITY_MISMATCH: expected {expected_exe}, got {root.get('ExecutablePath')}"

    children_map: dict[int, list[int]] = {}
    for p in all_procs:
        children_map.setdefault(p["ParentProcessId"], []).append(p["ProcessId"])

    tree: dict[int, dict] = {}
    queue = [root_pid]
    while queue:
        cur = queue.pop(0)
        if cur in tree:
            continue
        rec = by_pid[cur]
        if not isinstance(rec.get("CreationDate"), str) or not rec["CreationDate"].strip():
            return False, {}, f"PID_IDENTITY_MISMATCH: PID {cur} missing CreationDate"
        ident = {
            "ProcessId": cur,
            "ParentProcessId": rec["ParentProcessId"],
            "Name": rec["Name"],
            "ExecutablePath": rec.get("ExecutablePath") or "",
            "CreationDate": rec["CreationDate"],
        }
        # Detect PID reuse / identity drift against previously observed identities
        if observed_identities is not None and cur in observed_identities:
            prev = observed_identities[cur]
            if prev["CreationDate"] != ident["CreationDate"] or _norm_exe(prev["ExecutablePath"]) != _norm_exe(ident["ExecutablePath"]):
                return False, {}, f"PID_REUSE_OR_IDENTITY_MISMATCH: PID {cur} changed identity"
        tree[cur] = ident
        for child in children_map.get(cur, []):
            if child not in tree and child in by_pid:
                queue.append(child)

    return True, tree, None


def validate_runtime_network(sockets: list[dict], tree_pids: set[int], *, root_pid: int, allowed_port: int = ALLOWED_PORT_11434):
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

        if st == 2 and lp == allowed_port and pid != root_pid:
            violations.append({"type": "FOREIGN_LISTENER_ON_11434", "socket": s})

        if pid not in tree_pids:
            continue

        if st == 2:
            if la not in LOOPBACK_ADDRS:
                violations.append({"type": "NON_LOOPBACK_OR_WILDCARD_LISTENER", "socket": s})
            elif lp != allowed_port or pid != root_pid:
                violations.append({"type": "UNEXPECTED_LISTENER_PORT_OR_PID", "socket": s})
        elif st == 11:
            if la not in LOOPBACK_ADDRS or ra not in (LOOPBACK_ADDRS | PLACEHOLDER_ADDRS):
                violations.append({"type": "NON_LOOPBACK_TIME_WAIT", "socket": s})
        elif st in (1, 100):
            if la not in LOOPBACK_ADDRS:
                violations.append({"type": "NON_LOOPBACK_BOUND_SOCKET", "socket": s})
        else:
            if la not in LOOPBACK_ADDRS or ra not in LOOPBACK_ADDRS:
                violations.append({"type": "UNEXPECTED_NON_LOOPBACK_CONNECTION", "socket": s})

    return len(violations) == 0, violations


def http_get_json_deadline(url: str, *, absolute_deadline: float, max_probe_timeout_s: float = 5.0):
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost"):
        raise ValueError("Only loopback HTTP allowed")
    host = parsed.hostname
    port = parsed.port or 80
    path = parsed.path or "/"

    now = time.monotonic()
    if absolute_deadline - now <= 0:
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

        if time.monotonic() > absolute_deadline:
            raise TimeoutError("HTTP response completed after absolute deadline")

        return status_code, json.loads(body_bytes.decode("utf-8"))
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
    observed_identities: dict[int, dict] | None = None,
    absolute_deadline: float | None = None,
    get_all_procs_fn=None,
    get_ports_fn=None,
):
    """Deadline-bounded network & process-tree snapshot (ERR-07/ERR-09/ERR-10)."""
    get_all_procs_fn = get_all_procs_fn or get_all_procs
    get_ports_fn = get_ports_fn or get_ports
    snap = {"phase": phase, "utc": utc_now(), "ok": False, "error": None, "tree_pids": [], "violations": []}

    def _query_budget():
        if absolute_deadline is None:
            return 15.0
        return absolute_deadline - time.monotonic()

    rem1 = _query_budget()
    if rem1 <= 0:
        snap["error"] = "DEADLINE_EXCEEDED: before process inventory query"
        return False, snap

    p_ok, all_procs, p_err = get_all_procs_fn(timeout=min(15.0, rem1))
    if absolute_deadline is not None and time.monotonic() > absolute_deadline:
        snap["error"] = "DEADLINE_EXCEEDED: after process inventory query"
        return False, snap
    if not p_ok:
        snap["error"] = f"Process inventory query failed: {p_err}"
        return False, snap

    id_ok, tree_map, id_err = get_process_tree_identities(
        root_pid, all_procs, expected_exe=expected_exe, observed_identities=observed_identities
    )
    if not id_ok:
        snap["error"] = id_err
        return False, snap

    if observed_identities is not None:
        observed_identities.update(tree_map)
    tree_pids = set(tree_map.keys())
    snap["tree_pids"] = sorted(tree_pids)

    rem2 = _query_budget()
    if rem2 <= 0:
        snap["error"] = "DEADLINE_EXCEEDED: before network inventory query"
        return False, snap

    n_ok, sockets, n_err = get_ports_fn(timeout=min(15.0, rem2))
    if absolute_deadline is not None and time.monotonic() > absolute_deadline:
        snap["error"] = "DEADLINE_EXCEEDED: after network inventory query"
        return False, snap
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
    http_get_fn = http_get_fn or http_get_json_deadline
    timeline = []
    for idx in range(1, max_probes + 1):
        if proc.poll() is not None:
            timeline.append({"probe": idx, "utc": utc_now(), "result": "PROCESS_EXITED", "returncode": proc.returncode})
            return False, "PROCESS_EXITED", timeline
        if absolute_deadline - time.monotonic() <= 0:
            timeline.append({"probe": idx, "utc": utc_now(), "result": "DEADLINE_EXCEEDED"})
            return False, "DEADLINE_EXCEEDED", timeline

        if observer_cb is not None:
            obs_ok, obs_err = observer_cb(f"readiness_probe_{idx}")
            if not obs_ok:
                reason = "DEADLINE_EXCEEDED" if (obs_err and "DEADLINE_EXCEEDED" in obs_err) else "NETWORK_OBSERVATION_FAILED"
                timeline.append({"probe": idx, "utc": utc_now(), "result": reason, "error": obs_err})
                return False, reason, timeline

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


def verify_cleanup(
    *,
    stopped_pid,
    observed_identities: dict[int, dict] | None = None,
    cleanup_error: str | None = None,
    cleanup_timeout_s: float = 10.0,
    get_all_procs_fn=None,
    get_ports_fn=None,
):
    """Full-inventory cleanup verification checking root, ALL observed descendants, ollama/llama/gateway names, port 11434, and port 8791 (ERR-07)."""
    get_all_procs_fn = get_all_procs_fn or get_all_procs
    get_ports_fn = get_ports_fn or get_ports
    observed_identities = observed_identities or {}

    p_ok, all_procs, p_err = get_all_procs_fn(timeout=cleanup_timeout_s)
    ports_ok, ports_f, ports_err = get_ports_fn(timeout=cleanup_timeout_s)

    remaining_named = []
    lingering_observed = []
    if p_ok:
        by_pid = {p["ProcessId"]: p for p in all_procs}
        remaining_named = [
            p for p in all_procs
            if any(k in p["Name"].lower() for k in ("ollama", "llama", "gateway"))
        ]
        for pid, rec in observed_identities.items():
            cur = by_pid.get(pid)
            if cur is not None:
                same_creation = (cur.get("CreationDate") == rec.get("CreationDate"))
                same_exe = (_norm_exe(cur.get("ExecutablePath")) == _norm_exe(rec.get("ExecutablePath")))
                if same_creation and same_exe:
                    lingering_observed.append(cur)

    p11434 = classify_port_11434_state(ports_f, query_ok=ports_ok)
    p8791 = classify_port_8791_state(ports_f, query_ok=ports_ok)
    clean = (
        cleanup_error is None
        and p_ok
        and len(remaining_named) == 0
        and len(lingering_observed) == 0
        and ports_ok
        and p11434 == "READY"
        and p8791 == "READY"
    )
    return clean, {
        "utc": utc_now(),
        "stopped_pid": stopped_pid,
        "proc_query_ok": p_ok,
        "proc_query_error": p_err,
        "remaining_named_processes": remaining_named,
        "lingering_observed_descendants": lingering_observed,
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
    """Strict final gate evaluation (ERR-08)."""
    if preflight_ok is False and runtime_started is False:
        return "BLOCKED"
    if not isinstance(gates, dict):
        return "FAIL"
    missing_or_bad_type = [
        k for k in MANDATORY_GATE_KEYS
        if k not in gates or type(gates[k]) is not bool
    ]
    if missing_or_bad_type:
        return "FAIL"
    if security_violation is True or cleanup_error is not None or gates["cleanup_clean"] is not True:
        return "FAIL"
    if (
        preflight_ok is True
        and runtime_started is True
        and all(gates[k] is True for k in MANDATORY_GATE_KEYS)
        and primary_error is None
    ):
        return "PASS_LIVE_APP_SCOPE"
    if runtime_started is not True:
        return "FAIL"
    return "PARTIAL"


def package_runtime_evidence_zip(ev_dir: pathlib.Path, zip_path: pathlib.Path) -> dict:
    """Generate SHA256SUMS.txt and package runtime evidence directory into a verified ZIP."""
    sums = [
        f"{sha256_file(p)}  {p.name}"
        for p in sorted(ev_dir.iterdir())
        if p.is_file() and p.name != "SHA256SUMS.txt"
    ]
    (ev_dir / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(ev_dir.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)
    return {
        "zip_path": str(zip_path),
        "zip_size": zip_path.stat().st_size,
        "zip_sha256": sha256_file(zip_path),
        "file_count": len(sums) + 1,
    }


def execute_verification(
    *,
    base_dir: pathlib.Path = DEFAULT_BASE,
    run_id: str | None = None,
    get_ram_gpu_fn=None,
    get_all_procs_fn=None,
    get_ports_fn=None,
    popen_fn=None,
    version_fn=None,
    http_get_fn=None,
    shutdown_fn=None,
    startup_deadline_s: float = 60.0,
    cleanup_timeout_s: float = 10.0,
):
    """Execute Phases C-E with full ERR-06..ERR-11 hardening."""
    get_ram_gpu_fn = get_ram_gpu_fn or get_ram_gpu
    get_all_procs_fn = get_all_procs_fn or get_all_procs
    get_ports_fn = get_ports_fn or get_ports
    popen_fn = popen_fn or subprocess.Popen
    http_get_fn = http_get_fn or http_get_json_deadline
    shutdown_fn = shutdown_fn or graceful_shutdown_process

    run_id, ev_dir = make_run_evidence_dir(base_dir, run_id=run_id)
    manifest = {"task_id": "CAD-M1.3-OLL-SEC-01-RUNTIME-R04A", "run_id": run_id, "start_utc": utc_now()}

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
    observed_identities: dict[int, dict] = {}

    try:
        # Phase C: Immediate safety preflight (including graceful shutdown support & GPU validation)
        gs_ok, gs_err = check_graceful_shutdown_support()
        if not gs_ok:
            raise RuntimeError(gs_err)

        res_before = get_ram_gpu_fn()
        res_before["utc"] = utc_now()
        (ev_dir / "RESOURCE_BEFORE.json").write_text(json.dumps(res_before, indent=2), encoding="utf-8", newline="\n")
        if res_before["ram_free_bytes"] < MIN_RAM_BYTES:
            raise RuntimeError(f"PREFLIGHT_LOW_RAM: {res_before['ram_free_bytes']} < {MIN_RAM_BYTES}")
        g_ok, g_err = validate_gpu_info(res_before.get("gpu", ""), res_before.get("gpu_rc", 0))
        if not g_ok:
            raise RuntimeError(g_err)

        if version_fn is not None:
            ver_rc, ver_out = version_fn()
        else:
            vp = subprocess.run([EXPECTED_EXE, "--version"], capture_output=True, text=True, timeout=10)
            ver_rc, ver_out = vp.returncode, vp.stdout.strip()
        if ver_rc != 0 or EXPECTED_VER not in ver_out:
            raise RuntimeError(f"PREFLIGHT_VERSION_MISMATCH: rc={ver_rc} out={ver_out}")

        p_ok, all_procs_pre, p_err = get_all_procs_fn(timeout=15.0)
        if not p_ok:
            raise RuntimeError(f"PREFLIGHT_PROC_QUERY_FAILED: {p_err}")
        named_pre = [p for p in all_procs_pre if any(k in p["Name"].lower() for k in ("ollama", "llama", "gateway"))]
        if len(named_pre) != 0:
            raise RuntimeError(f"PREFLIGHT_PROCESS_CONFLICT: {named_pre}")

        ports_ok, ports_now, ports_err = get_ports_fn(timeout=15.0)
        p11434 = classify_port_11434_state(ports_now, query_ok=ports_ok)
        p8791 = classify_port_8791_state(ports_now, query_ok=ports_ok)
        if p11434 != "READY" or p8791 != "READY":
            raise RuntimeError(f"PREFLIGHT_PORT_CONFLICT: 11434={p11434} 8791={p8791} err={ports_err}")

        preflight_ok = True
        (ev_dir / "RESUME_PREFLIGHT.json").write_text(json.dumps({
            "utc": utc_now(),
            "ram_free_bytes": res_before["ram_free_bytes"],
            "gpu": res_before["gpu"],
            "executable": EXPECTED_EXE,
            "version_output": ver_out,
            "port_11434_status": p11434,
            "port_8791_status": p8791,
        }, indent=2), encoding="utf-8", newline="\n")

        # Phase D: Exactly 1 controlled runtime start with dedicated process group (ERR-06) + single absolute deadline (ERR-10)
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
        proc = popen_fn(
            [EXPECTED_EXE, "serve"],
            env=child_env,
            stdout=f_out,
            stderr=f_err,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        runtime_started = True
        new_pid = proc.pid
        (ev_dir / "PROCESS_IDENTITY.json").write_text(json.dumps({
            "pid": new_pid,
            "executable": EXPECTED_EXE,
            "start_utc": start_child_utc,
            "process_group_flag": "CREATE_NEW_PROCESS_GROUP",
        }, indent=2), encoding="utf-8", newline="\n")

        def _obs_cb(phase_name: str, *, use_deadline: float | None = absolute_deadline):
            ok_o, snap = observe_runtime_network_snapshot(
                new_pid,
                phase=phase_name,
                expected_exe=EXPECTED_EXE,
                observed_identities=observed_identities,
                absolute_deadline=use_deadline,
                get_all_procs_fn=get_all_procs_fn,
                get_ports_fn=get_ports_fn,
            )
            net_observations.append(snap)
            if not ok_o:
                return False, snap.get("error")
            return True, None

        obs0_ok, obs0_err = _obs_cb("startup", use_deadline=absolute_deadline)
        if not obs0_ok:
            if obs0_err and "DEADLINE_EXCEEDED" not in obs0_err:
                security_violation = True
            raise RuntimeError(f"STARTUP_OBSERVATION_FAILED: {obs0_err}")

        api_ready, ready_reason, probe_timeline = wait_for_api_ready(
            proc,
            absolute_deadline=absolute_deadline,
            observer_cb=lambda ph: _obs_cb(ph, use_deadline=absolute_deadline),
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

        ports_ok_l, ports_live, ports_err_l = get_ports_fn(timeout=10.0)
        if not ports_ok_l:
            raise RuntimeError(f"PORT_QUERY_FAILED: {ports_err_l}")
        listeners_11434 = [p for p in ports_live if p["LocalPort"] == ALLOWED_PORT_11434 and p["State"] == 2]
        if len(listeners_11434) != 1 or listeners_11434[0]["LocalAddress"] != "127.0.0.1" or listeners_11434[0]["OwningProcess"] != new_pid:
            security_violation = True
            raise RuntimeError(f"LOOPBACK_BINDING_VIOLATION: {listeners_11434}")
        loopback_verified = True
        (ev_dir / "PORT_OWNERSHIP.json").write_text(json.dumps({
            "utc": utc_now(), "expected_pid": new_pid, "listeners_11434": listeners_11434,
        }, indent=2), encoding="utf-8", newline="\n")

        # 1x GET /api/tags and 1x GET /api/ps + strict model metadata validation (ERR-11)
        api_deadline = time.monotonic() + 15.0
        st_tags, data_tags = http_get_fn("http://127.0.0.1:11434/api/tags", absolute_deadline=api_deadline, max_probe_timeout_s=5.0)
        st_ps, data_ps = http_get_fn("http://127.0.0.1:11434/api/ps", absolute_deadline=api_deadline, max_probe_timeout_s=5.0)
        qwen = [m for m in data_tags.get("models", []) if isinstance(m, dict) and m.get("name") == "qwen3:1.7b"]
        if st_tags != 200 or st_ps != 200 or len(qwen) != 1 or data_ps.get("models") != []:
            raise RuntimeError(f"LOCAL_API_MISMATCH: tags={st_tags} ps={st_ps} qwen={len(qwen)}")
        m_ok, m_err = validate_model_metadata(qwen[0])
        if not m_ok:
            raise RuntimeError(m_err)
        model_inventory_verified = True
        (ev_dir / "LOCAL_API_READBACK.json").write_text(json.dumps({
            "utc": utc_now(), "tags_status": st_tags, "ps_status": st_ps, "ps_data": data_ps,
        }, indent=2), encoding="utf-8", newline="\n")
        (ev_dir / "LOCAL_MODEL_INVENTORY.json").write_text(json.dumps({
            "utc": utc_now(), "model_count": len(data_tags.get("models", [])), "qwen3_1_7b": qwen[0],
        }, indent=2), encoding="utf-8", newline="\n")

        obs1_ok, obs1_err = _obs_cb("post_api", use_deadline=time.monotonic() + 15.0)
        if not obs1_ok:
            security_violation = True
            raise RuntimeError(f"POST_API_OBSERVATION_FAILED: {obs1_err}")
        network_ok = True

    except Exception as e:
        primary_error = f"{type(e).__name__}: {e}"
    finally:
        try:
            if proc is not None and proc.poll() is None:
                sd_ok, sd_err = shutdown_fn(proc, timeout_s=cleanup_timeout_s)
                if not sd_ok:
                    cleanup_error = sd_err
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
                    "utc": utc_now(), "startup_log_matches": cloud_lines, "cloud_disabled_verified": cloud_disabled_verified,
                }, indent=2), encoding="utf-8", newline="\n")
            else:
                (ev_dir / "CLOUD_DISABLED_EVIDENCE.json").write_text(json.dumps({"status": "NOT_RUN"}, indent=2), encoding="utf-8", newline="\n")

            for fname in ("READINESS_TIMELINE.json", "LOCAL_API_READBACK.json", "LOCAL_MODEL_INVENTORY.json"):
                if not (ev_dir / fname).exists():
                    (ev_dir / fname).write_text(json.dumps({"status": "NOT_RUN"}, indent=2), encoding="utf-8", newline="\n")

            (ev_dir / "NETWORK_OBSERVATION.json").write_text(json.dumps({
                "status": "EXECUTED" if net_observations else "NOT_RUN",
                "observed_identities": list(observed_identities.values()),
                "observations": net_observations,
                "network_ok": network_ok,
            }, indent=2), encoding="utf-8", newline="\n")

            cleanup_clean, cleanup_data = verify_cleanup(
                stopped_pid=new_pid,
                observed_identities=observed_identities,
                cleanup_error=cleanup_error,
                cleanup_timeout_s=cleanup_timeout_s,
                get_all_procs_fn=get_all_procs_fn,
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
    z = package_runtime_evidence_zip(d, d.parent / f"{m['run_id']}_EVIDENCE.zip")
    print(json.dumps({"run_id": m["run_id"], "final_gate": m["final_gate"], "evidence_zip": z}, indent=2))
