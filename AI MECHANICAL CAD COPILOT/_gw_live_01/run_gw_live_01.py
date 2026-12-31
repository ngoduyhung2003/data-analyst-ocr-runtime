#!/usr/bin/env python3
"""Controlled LIVE verification for CAD-M1.3-GW-LIVE-01."""
import hashlib
import json
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone

ROOT_WS = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT")
REPO = ROOT_WS / "_gw_sec_01_r05_sync" / "repo" / "AI_MECHANICAL_CAD_COPILOT"
R04A_DIR = ROOT_WS / "_oll_sec_01_r04a"
sys.path.insert(0, str(R04A_DIR))
sys.path.insert(0, str(REPO))

import run_oll_sec_01_r04a as r04a
from mechcad.local_gateway import generate_session_token

BASE = ROOT_WS / "_gw_live_01"
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)
EXPECTED_HEAD = "cbeaedfd27b1adb64406fb3e38e2a6791a5138f3"
GIT = r"C:\Program Files\Git\cmd\git.exe"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git_check():
    sd = f"safe.directory={REPO.as_posix()}"
    h = subprocess.run([GIT, "-c", sd, "-C", str(REPO), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
    s = subprocess.run([GIT, "-c", sd, "-C", str(REPO), "status", "--short"], capture_output=True, text=True, timeout=10)
    return h.stdout.strip(), s.stdout.strip()


def classify_gateway_sockets(gw_sockets: list[dict], gw_pid: int) -> tuple[bool, list[dict]]:
    """Classify Gateway sockets, distinguishing Listen(2), Established(5), TimeWait(11), and Bound(100)."""
    if not isinstance(gw_sockets, list):
        return False, [{"type": "MALFORMED_INVENTORY"}]
    valid, v_err = r04a.validate_network_records(gw_sockets)
    if not valid:
        return False, [{"type": "MALFORMED_RECORD", "detail": v_err}]

    loopback = ("127.0.0.1", "::1")
    est_by_key = {}
    for s in gw_sockets:
        if s["OwningProcess"] == gw_pid and s["State"] == 5:
            fam = "v4" if "." in s["LocalAddress"] else "v6"
            est_by_key.setdefault((s["OwningProcess"], fam, s["LocalPort"]), []).append(s)

    violations = []
    for s in gw_sockets:
        pid = s["OwningProcess"]
        la, lp, ra, rp, st = s["LocalAddress"], s["LocalPort"], s["RemoteAddress"], s["RemotePort"], s["State"]
        if pid != gw_pid:
            continue
        if st == 2:  # Listen
            if la not in loopback or lp != 8791:
                violations.append({"type": "INVALID_LISTENER", "socket": s})
        elif st == 5:  # Established
            if la not in loopback or ra not in loopback:
                violations.append({"type": "NON_LOOPBACK_ESTABLISHED", "socket": s})
        elif st == 11:  # TimeWait
            if la not in loopback or ra not in (loopback + ("0.0.0.0", "::")):
                violations.append({"type": "NON_LOOPBACK_TIME_WAIT", "socket": s})
        elif st == 100:  # Bound
            if lp in (11434, 8791):
                violations.append({"type": "BOUND_ON_SERVICE_PORT", "socket": s})
            elif la in loopback and ra in ("0.0.0.0", "::") and rp == 0:
                pass
            elif la in ("0.0.0.0", "::") and ra == la and rp == 0:
                fam = "v4" if la == "0.0.0.0" else "v6"
                matches = est_by_key.get((pid, fam, lp), [])
                if not matches or not all(m["LocalAddress"] in loopback and m["RemoteAddress"] in loopback for m in matches):
                    violations.append({"type": "UNCORRELATED_WILDCARD_BOUND", "socket": s})
            else:
                violations.append({"type": "INVALID_BOUND_SOCKET", "socket": s})
        else:
            violations.append({"type": "UNEXPECTED_TCP_STATE", "socket": s})
    return len(violations) == 0, violations


def gw_call(opener, url: str, *, token: str | None = None, payload: dict | None = None, timeout: float = 135.0):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=("POST" if payload is not None else "GET"))
    t0 = time.monotonic()
    try:
        with opener.open(req, timeout=timeout) as res:
            body = json.loads(res.read().decode("utf-8"))
            return res.status, body, round(time.monotonic() - t0, 3)
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        finally:
            e.close()
        return e.code, body, round(time.monotonic() - t0, 3)


def main():
    manifest = {"task_id": "CAD-M1.3-GW-LIVE-01", "start_utc": utc_now()}
    ollama_proc = gw_proc = None
    o_out = o_err = g_out = g_err = None
    token = generate_session_token()  # memory-only

    dimensions = {
        "RUNTIME_STARTUP": "FAIL",
        "AUTHENTICATION": "FAIL",
        "API_CONTRACT": "FAIL",
        "INFERENCE_COMPLETION": "FAIL",
        "CREDENTIAL_LEAKAGE_CHECK": "FAIL",
        "NETWORK_OBSERVATION": "FAIL",
        "CLEANUP": "FAIL",
        "SOURCE_INTEGRITY": "FAIL",
    }
    primary_error = None
    net_obs = []

    try:
        # 1. Immediate preflight
        head_pre, st_pre = git_check()
        assert head_pre == EXPECTED_HEAD and st_pre == "", f"Repo dirty or HEAD mismatch: {head_pre} {st_pre}"
        res_pre = r04a.get_ram_gpu()
        assert res_pre["ram_free_bytes"] >= r04a.MIN_RAM_BYTES, f"Low RAM: {res_pre['ram_free_bytes']}"
        p_ok, procs_pre, _ = r04a.get_ollama_procs()
        assert p_ok and len(procs_pre) == 0, f"Existing procs: {procs_pre}"
        ports_ok, ports_pre, _ = r04a.get_ports()
        assert r04a.classify_port_11434_state(ports_pre, query_ok=ports_ok) == "READY"
        assert r04a.classify_port_8791_state(ports_pre, query_ok=ports_ok) == "READY"
        (EV / "PREFLIGHT.json").write_text(json.dumps({
            "utc": utc_now(), "head": head_pre, "clean": True, "ram_free_bytes": res_pre["ram_free_bytes"], "gpu": res_pre["gpu"],
        }, indent=2), encoding="utf-8", newline="\n")

        # 2. Start 1x Ollama
        o_env = os.environ.copy()
        o_env["OLLAMA_HOST"] = "127.0.0.1:11434"
        o_env["OLLAMA_NO_CLOUD"] = "1"
        o_out = open(EV / "OLLAMA_STDOUT.log", "wb")
        o_err = open(EV / "OLLAMA_STDERR.log", "wb")
        o_deadline = time.monotonic() + 60.0
        ollama_proc = subprocess.Popen(
            [r04a.EXPECTED_EXE, "serve"], env=o_env, stdout=o_out, stderr=o_err,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        api_ready, ready_reason, _ = r04a.wait_for_api_ready(ollama_proc, absolute_deadline=o_deadline)
        assert api_ready, f"Ollama not ready: {ready_reason}"

        # 3. Start 1x Gateway R05
        g_env = os.environ.copy()
        g_env["AI_CAD_API_TOKEN"] = token
        g_out = open(EV / "GATEWAY_STDOUT.log", "wb")
        g_err = open(EV / "GATEWAY_STDERR.log", "wb")
        gw_proc = subprocess.Popen(
            [sys.executable, "-m", "mechcad.local_gateway", "--port", "8791"],
            cwd=str(REPO), env=g_env, stdout=g_out, stderr=g_err,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        gw_ready = False
        t_gw = time.monotonic() + 15.0
        while time.monotonic() < t_gw:
            if gw_proc.poll() is not None:
                raise RuntimeError(f"Gateway exited early rc={gw_proc.returncode}")
            ok_p, p_list, _ = r04a.get_ports()
            if ok_p and any(p["LocalPort"] == 8791 and p["State"] == 2 and p["OwningProcess"] == gw_proc.pid for p in p_list):
                gw_ready = True
                break
            time.sleep(0.25)
        assert gw_ready, "Gateway failed to bind 127.0.0.1:8791"
        dimensions["RUNTIME_STARTUP"] = "PASS"

        # 4. Execute exact 5 requests (no proxy)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        base_url = "http://127.0.0.1:8791"

        c1, b1, d1 = gw_call(opener, f"{base_url}/health", token=None, timeout=10.0)
        assert c1 == 401, f"Req1 expected 401, got {c1}"
        dimensions["AUTHENTICATION"] = "PASS"

        c2, b2, d2 = gw_call(opener, f"{base_url}/health", token=token, timeout=10.0)
        assert c2 == 200 and b2.get("quarantined") is False, f"Req2 failed: {c2} {b2}"

        c3, b3, d3 = gw_call(opener, f"{base_url}/models", token=token, timeout=10.0)
        assert c3 == 200 and "qwen3:1.7b" in b3.get("models", []), f"Req3 failed: {c3} {b3}"

        c4, b4, d4 = gw_call(opener, f"{base_url}/ask", token=token, payload={"question": "test", "mode": "invalid"}, timeout=10.0)
        assert c4 == 400, f"Req4 expected 400, got {c4}"
        dimensions["API_CONTRACT"] = "PASS"

        # Observe network DURING R5 inference
        inf_done = threading.Event()
        def _obs_during():
            time.sleep(0.3)
            ok_o, snap_o = r04a.observe_runtime_network_snapshot(ollama_proc.pid, phase="during_inference")
            net_obs.append({"target": "ollama", "ok": ok_o, "snap": snap_o})
            ok_g, all_p, _ = r04a.get_all_procs()
            ok_n, socks, _ = r04a.get_ports()
            gw_socks = [s for s in socks if s["OwningProcess"] == gw_proc.pid] if ok_n else []
            gw_non_loop = [s for s in gw_socks if s["LocalAddress"] not in ("127.0.0.1", "::1") or s["RemoteAddress"] not in ("0.0.0.0", "::", "127.0.0.1", "::1")]
            net_obs.append({"target": "gateway", "ok": (ok_g and ok_n and len(gw_non_loop) == 0), "sockets": gw_socks})
            inf_done.set()

        t_obs = threading.Thread(target=_obs_during, daemon=True)
        t_obs.start()
        c5, b5, d5 = gw_call(
            opener, f"{base_url}/ask", token=token,
            payload={"question": "Nêu ngắn gọn công dụng của dung sai lắp ghép trong cơ khí.", "mode": "baseline"},
            timeout=135.0,
        )
        t_obs.join(timeout=5.0)
        assert c5 == 200 and b5.get("model") == "qwen3:1.7b" and isinstance(b5.get("answer"), str) and b5["answer"].strip() and b5.get("status") == "unverified_ai_response", f"Req5 failed: {c5} {b5}"
        dimensions["INFERENCE_COMPLETION"] = "PASS"
        if all(x["ok"] for x in net_obs):
            dimensions["NETWORK_OBSERVATION"] = "PASS"

        (EV / "GATEWAY_REQUESTS.json").write_text(json.dumps({
            "req1_unauth_health": {"status": c1, "duration_s": d1},
            "req2_auth_health": {"status": c2, "body": b2, "duration_s": d2},
            "req3_auth_models": {"status": c3, "body": b3, "duration_s": d3},
            "req4_invalid_ask": {"status": c4, "body": b4, "duration_s": d4},
            "req5_valid_ask": {"status": c5, "model": b5.get("model"), "status_label": b5.get("status"), "answer_len": len(b5.get("answer", "")), "duration_s": d5},
        }, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    except Exception as e:
        primary_error = f"{type(e).__name__}: {e}"
    finally:
        # Cleanup: Gateway first, then Ollama
        sd_gw_ok, sd_gw_err = r04a.graceful_shutdown_process(gw_proc, timeout_s=10.0)
        sd_ol_ok, sd_ol_err = r04a.graceful_shutdown_process(ollama_proc, timeout_s=10.0)
        for fh in (g_out, g_err, o_out, o_err):
            if fh is not None:
                fh.close()

        # Credential leakage check (never write token)
        leak_found = False
        for lf in ("OLLAMA_STDOUT.log", "OLLAMA_STDERR.log", "GATEWAY_STDOUT.log", "GATEWAY_STDERR.log", "GATEWAY_REQUESTS.json"):
            p = EV / lf
            if p.exists() and token in p.read_text(encoding="utf-8", errors="replace"):
                leak_found = True
        if not leak_found:
            dimensions["CREDENTIAL_LEAKAGE_CHECK"] = "PASS"

        time.sleep(0.5)
        clean_ok, clean_data = r04a.verify_cleanup(stopped_pid=(ollama_proc.pid if ollama_proc else None))
        if clean_ok and sd_gw_ok and sd_ol_ok:
            dimensions["CLEANUP"] = "PASS"

        head_post, st_post = git_check()
        if head_post == EXPECTED_HEAD and st_post == "":
            dimensions["SOURCE_INTEGRITY"] = "PASS"

        (EV / "NETWORK_OBSERVATION.json").write_text(json.dumps(net_obs, indent=2), encoding="utf-8", newline="\n")
        (EV / "CLEANUP.json").write_text(json.dumps({"gw_shutdown": [sd_gw_ok, sd_gw_err], "ollama_shutdown": [sd_ol_ok, sd_ol_err], "verify": clean_data}, indent=2), encoding="utf-8", newline="\n")

        all_pass = all(v == "PASS" for v in dimensions.values()) and primary_error is None
        manifest.update({
            "end_utc": utc_now(),
            "ollama_pid": ollama_proc.pid if ollama_proc else None,
            "gateway_pid": gw_proc.pid if gw_proc else None,
            "primary_error": primary_error,
            "dimensions": dimensions,
            "final_gate": "PASS_CONTROLLED_GATEWAY_LIVE" if all_pass else "FAIL",
            "os_level_network_isolation": "NOT_VERIFIED",
        })
        (EV / "RUN_MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8", newline="\n")

        z = r04a.package_runtime_evidence_zip(EV, BASE / "CAD_M1.3_GW_LIVE_01_EVIDENCE.zip")
        print(json.dumps({"dimensions": dimensions, "primary_error": primary_error, "final_gate": manifest["final_gate"], "evidence_zip": z}, indent=2))


if __name__ == "__main__":
    main()
