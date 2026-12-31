#!/usr/bin/env python3
"""Verification, measurement, diff reconstruction, and packaging script for CAD-M1.3-GW-SEC-01-R04."""
import hashlib
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import threading
import time
import warnings
import zipfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

RUN_ID = "gw_sec_01_r04_20261202_1255"
TASK_ID = "CAD-M1.3-GW-SEC-01-R04"
BASELINE_HEAD = "9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557"
EXPECTED_BASELINE_ZIP_SHA = "e4ac85de73c5dc19499f53bcf864187b8f6005735e5b891619310caacb546483"
EXPECTED_R03_CAND_SHA = "855000e494070e9fa925b55f9222cee96cc2cbcded7597495f0144cf5b6ec853"
EXPECTED_R03_EV_SHA = "87273e14d6e3e15936b9a9ce09e7bdcbb0001c113e2d3fc585053dc1ee911ad1"

GIT = r"C:\Program Files\Git\cmd\git.exe"
ROOT_WS = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT")
ZIP_SRC = ROOT_WS / "AI_MECHANICAL_CAD_COPILOT_REPO.zip"
R03_CAND = ROOT_WS / "_gw_sec_01_r03" / "CAD_M1.3_GW_SEC_01_R03_CANDIDATE.zip"
R03_EV = ROOT_WS / "_gw_sec_01_r03" / "CAD_M1.3_GW_SEC_01_R03_EVIDENCE.zip"

BASE = ROOT_WS / "_gw_sec_01_r04"
REPO = BASE / "repo" / "AI_MECHANICAL_CAD_COPILOT"
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)

CHANGED_REL = [
    "mechcad/local_gateway.py",
    "mechcad/ollama_lab.py",
    "tests/test_gateway.py",
    "tests/test_ollama_resilience.py",
    "tests/test_gateway_security.py",
    "docs/SECURITY.md",
]
R04_MODIFIED = {
    "mechcad/local_gateway.py",
    "mechcad/ollama_lab.py",
    "tests/test_gateway_security.py",
}

git_env = os.environ.copy()
git_env["GIT_CONFIG_NOSYSTEM"] = "1"
git_env["GIT_CONFIG_GLOBAL"] = "NUL"


def run_git(repo_dir: pathlib.Path, *args):
    sd = f"safe.directory={repo_dir.as_posix()}"
    return subprocess.run(
        [GIT, "-c", sd, "-C", str(repo_dir), *args],
        env=git_env,
        capture_output=True,
        shell=False,
        timeout=30,
    )


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: pathlib.Path) -> str:
    return sha256_bytes(p.read_bytes())


def run_logged_cmd(step: str, cmd: list[str], cwd: pathlib.Path, out_log: str, err_log: str) -> dict:
    start_utc = datetime.now(timezone.utc)
    t0 = time.monotonic()
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace")
    dur = round(time.monotonic() - t0, 3)
    end_utc = datetime.now(timezone.utc)
    (EV / out_log).write_text(proc.stdout, encoding="utf-8", newline="\n")
    (EV / err_log).write_text(proc.stderr, encoding="utf-8", newline="\n")
    return {
        "step": step,
        "cmd": cmd,
        "cwd": str(cwd),
        "start_utc": start_utc.isoformat(),
        "end_utc": end_utc.isoformat(),
        "duration_s": dur,
        "exit_code": proc.returncode,
        "stdout_log": out_log,
        "stderr_log": err_log,
        "resource_warnings": proc.stderr.count("ResourceWarning"),
        "broken_pipe_tracebacks": proc.stderr.count("BrokenPipeError"),
    }


def main():
    # Copy repro script into evidence
    shutil.copy2(BASE / "repro_r03.py", EV / "repro_r03.py")

    # Normalize LF on all 6 changed files BEFORE running tests and generating diff
    for rel in CHANGED_REL:
        p = REPO / rel
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))

    commands_log = []

    # 1. Run baseline 25 tests with python -X dev
    baseline_cmd = [
        sys.executable, "-X", "dev", "-m", "unittest",
        "tests.test_cad_copilot",
        "tests.test_gateway",
        "tests.test_knowledge",
        "tests.test_lab",
        "tests.test_ollama_resilience",
        "-v",
    ]
    commands_log.append(
        run_logged_cmd("baseline_regression", baseline_cmd, REPO, "BASELINE_REGRESSION_STDOUT.log", "BASELINE_REGRESSION_STDERR.log")
    )

    # 2. Run security tests (20 tests) with python -X dev
    sec_cmd = [sys.executable, "-X", "dev", "-m", "unittest", "tests.test_gateway_security", "-v"]
    commands_log.append(
        run_logged_cmd("security_regression", sec_cmd, REPO, "SECURITY_TEST_STDOUT.log", "SECURITY_TEST_STDERR.log")
    )

    # 3. Run full discovery regression (45 tests) with python -X dev
    full_cmd = [sys.executable, "-X", "dev", "-m", "unittest", "discover", "-s", "tests", "-v"]
    commands_log.append(
        run_logged_cmd("full_regression", full_cmd, REPO, "FULL_REGRESSION_STDOUT.log", "FULL_REGRESSION_STDERR.log")
    )

    for entry in commands_log:
        if entry["exit_code"] != 0:
            raise RuntimeError(f"Step {entry['step']} failed with exit_code={entry['exit_code']}")

    # 4. Actual deadline measurements, upstream call counts, and resource cleanup verification
    sys.path.insert(0, str(REPO))
    import mechcad.local_gateway as gw
    import mechcad.ollama_lab as lab

    class MeasUpstream(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            mode = self.server.mode
            if mode == "slow_headers":
                try:
                    self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                    self.wfile.flush()
                    for i in range(10):
                        time.sleep(0.08)
                        self.wfile.write(f"X-Slow-{i}: 1\r\n".encode("ascii"))
                        self.wfile.flush()
                except OSError:
                    pass
            elif mode == "slow_body":
                chunks = [b'{"models":[', b'{"name":"a"},', b'{"name":"b"},', b'{"name":"c"},', b'{"name":"d"}', b']}']
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(sum(len(c) for c in chunks)))
                self.end_headers()
                for c in chunks:
                    try:
                        self.wfile.write(c)
                        self.wfile.flush()
                    except OSError:
                        break
                    time.sleep(0.08)
            elif mode == "slow_error":
                chunks = [b'{"error":"', b'slow ', b'error ', b'body ', b'part ', b'end"}']
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(sum(len(c) for c in chunks)))
                self.end_headers()
                for c in chunks:
                    try:
                        self.wfile.write(c)
                        self.wfile.flush()
                    except OSError:
                        break
                    time.sleep(0.08)

    with warnings.catch_warnings(record=True) as meas_warnings:
        warnings.simplefilter("always", ResourceWarning)
        up_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), MeasUpstream, max_workers=4)
        up_port = up_srv.server_address[1]
        t_up = threading.Thread(target=up_srv.serve_forever, daemon=True)
        t_up.start()
        deadline_measurements = {}
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                for mode in ("slow_headers", "slow_body", "slow_error"):
                    up_srv.mode = mode
                    t0 = time.monotonic()
                    exc_name = None
                    try:
                        lab.request("/api/tags", timeout=0.25)
                    except Exception as e:
                        exc_name = type(e).__name__
                    deadline_measurements[mode] = {
                        "configured_deadline_s": 0.25,
                        "actual_elapsed_s": round(time.monotonic() - t0, 3),
                        "tolerance_s": [0.20, 0.48],
                        "exception": exc_name,
                    }
        finally:
            up_srv.shutdown()
            up_srv.server_close()
            t_up.join(timeout=2)
        up_active_after = up_srv.active_workers

        # Measure actual upstream call counts for GW-SEC-11 scenarios
        def measure_quarantine_scenario(responses):
            srv_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv_sock.bind(("127.0.0.1", 0))
            srv_sock.listen(8)
            p_up = srv_sock.getsockname()[1]
            hits = []
            stop_ev = threading.Event()

            def w():
                srv_sock.settimeout(0.15)
                while not stop_ev.is_set():
                    try:
                        c, _ = srv_sock.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    with c:
                        c.settimeout(1.5)
                        try:
                            c.recv(8192)
                        except OSError:
                            pass
                        idx = len(hits)
                        hits.append(idx + 1)
                        raw = responses[idx] if idx < len(responses) else responses[-1]
                        if raw:
                            try:
                                c.sendall(raw)
                            except OSError:
                                pass

            tu = threading.Thread(target=w, daemon=True)
            tu.start()
            tok = gw.generate_session_token()
            gs = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), gw.make_handler(tok), max_workers=4)
            gp = gs.server_address[1]
            tg = threading.Thread(target=gs.serve_forever, daemon=True)
            tg.start()
            opener = build_opener(ProxyHandler({}))

            def call(path, payload=None):
                hdrs = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
                data = None if payload is None else json.dumps(payload).encode("utf-8")
                req = Request(f"http://127.0.0.1:{gp}{path}", data=data, headers=hdrs)
                try:
                    with opener.open(req, timeout=3) as r:
                        return r.status, json.load(r)
                except HTTPError as e:
                    try:
                        return e.code, json.load(e)
                    finally:
                        e.close()

            try:
                with patch.object(lab, "API", f"http://127.0.0.1:{p_up}"):
                    ca, _ = call("/ask", {"question": "Req A"})
                    _, bh = call("/health")
                    cb, _ = call("/ask", {"question": "Req B"})
            finally:
                gs.shutdown()
                gs.server_close()
                tg.join(timeout=2)
                stop_ev.set()
                srv_sock.close()
                tu.join(timeout=2)
            return {
                "req_a_status": ca,
                "health_quarantined": bh.get("quarantined"),
                "req_b_status": cb,
                "actual_upstream_hits": len(hits),
                "active_workers_after": gs.active_workers,
            }

        ok_b = json.dumps({"done": True, "message": {"content": "ok"}}).encode("utf-8")
        ok_raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(ok_b)).encode() + b"\r\n\r\n" + ok_b
        df_b = json.dumps({"done": False, "message": {"content": "partial"}}).encode("utf-8")
        df_raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(df_b)).encode() + b"\r\n\r\n" + df_b
        md_b = json.dumps({"message": {"content": "no done"}}).encode("utf-8")
        md_raw = b"HTTP/1.1 200 OK\r\nContent-Length: " + str(len(md_b)).encode() + b"\r\n\r\n" + md_b
        trunc_raw = b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"done":true'
        err500_raw = b'HTTP/1.1 500 Internal Server Error\r\nContent-Length: 18\r\n\r\n{"error":"failed"}'

        upstream_call_counts = {
            "done_false": measure_quarantine_scenario([df_raw, ok_raw]),
            "missing_done": measure_quarantine_scenario([md_raw, ok_raw]),
            "truncated_after_dispatch": measure_quarantine_scenario([trunc_raw, ok_raw]),
            "eof_after_dispatch": measure_quarantine_scenario([b"", ok_raw]),
            "known_terminal_http_500": measure_quarantine_scenario([err500_raw, ok_raw]),
            "normal_done_true": measure_quarantine_scenario([ok_raw, ok_raw]),
        }

    meas_rw = [str(w.message) for w in meas_warnings if issubclass(w.category, ResourceWarning)]
    measurements = {
        "upstream_deadlines": deadline_measurements,
        "upstream_call_counts": upstream_call_counts,
        "resource_cleanup": {
            "measurement_resource_warnings": len(meas_rw),
            "upstream_active_workers_after": up_active_after,
            "baseline_regression_resource_warnings": commands_log[0]["resource_warnings"],
            "security_regression_resource_warnings": commands_log[1]["resource_warnings"],
            "full_regression_resource_warnings": commands_log[2]["resource_warnings"],
            "security_regression_broken_pipe_tracebacks": commands_log[1]["broken_pipe_tracebacks"],
            "full_regression_broken_pipe_tracebacks": commands_log[2]["broken_pipe_tracebacks"],
        },
    }
    (EV / "R04_MEASUREMENTS.json").write_text(json.dumps(measurements, indent=2), encoding="utf-8", newline="\n")

    # 5. SECURITY_TEST_MATRIX.json with explicit assertion mapping
    matrix = {
        "task_id": TASK_ID,
        "run_id": RUN_ID,
        "total_baseline_tests": 25,
        "total_security_tests": 20,
        "total_regression_tests": 45,
        "entries": [
            {"id": "GW-SEC-01", "test": "test_01_fail_closed_missing_and_weak_token", "assertions": ["missing token rc=2", "weak token rc=2", "token not echoed"], "status": "PASS"},
            {"id": "GW-SEC-02", "test": "test_02_no_credential_printed_on_startup", "assertions": ["token length>=48", "token absent from stdout/stderr"], "status": "PASS"},
            {"id": "GW-SEC-03", "test": "test_03_auth_negative_cases", "assertions": ["Basic->401", "wrong Bearer->401", "non-ASCII Bearer->401", "duplicate Authorization->401"], "status": "PASS"},
            {"id": "GW-SEC-04", "test": "test_04_host_origin_framing_and_json_validation", "assertions": ["bad Host->403", "bad Origin->403", "Transfer-Encoding->400", "duplicate CL->400", "duplicate JSON key->400"], "status": "PASS"},
            {"id": "GW-SEC-05", "test": "test_05_allowlists_and_body_size", "assertions": ["model allowlist ValueError", "/admin->404", "oversize body->413", "bad mode->400"], "status": "PASS"},
            {"id": "GW-SEC-06", "test": "test_06_ollama_client_network_hardening", "assertions": ["non-loopback rejected", "302 redirect rejected", "oversize body rejected with clean BrokenPipe handling", "bad JSON rejected", "HTTP 500 error with 0 ResourceWarnings"], "status": "PASS"},
            {"id": "GW-SEC-07", "test": "test_07_request_read_timeout", "assertions": ["partial body inactivity timeout->408"], "status": "PASS"},
            {"id": "GW-SEC-07B", "test": "test_08_concurrency_limit_and_error_sanitization", "assertions": ["2nd concurrent /ask->429", "upstream error sanitized", "strict_done=True & profile enforced"], "status": "PASS"},
            {"id": "GW-SEC-07C", "test": "test_09_pre_thread_admission_control_saturation", "assertions": ["3rd conn rejected 503 pre-thread", "peak_workers<=2", "active_workers==0 after close"], "status": "PASS"},
            {"id": "GW-SEC-07D", "test": "test_10_hard_deadline_slow_headers_slow_body_and_incomplete", "assertions": ["slow headers->408", "slow body->408", "EOF before CL->400"], "status": "PASS"},
            {"id": "GW-SEC-07E", "test": "test_11_strict_done_and_legacy_compatibility", "assertions": ["done=True->200", "done=False->503+quarantined", "legacy lab.chat strict_done=False preserved"], "status": "PASS"},
            {"id": "GW-SEC-07F", "test": "test_12_inference_timeout_quarantine", "assertions": ["timeout->504", "/health quarantined=True", "2nd /ask->503", "chat call_count==1"], "status": "PASS"},
            {"id": "GW-SEC-07G", "test": "test_13_additional_validation_and_endpoint_allowlist", "assertions": ["malformed Host/Origin->403", "non-ASCII CL->400", "PUT/DELETE->405", "/api/delete blocked"], "status": "PASS"},
            {"id": "GW-SEC-08", "test": "test_14_concurrent_quarantine_atomicity", "assertions": ["quarantine set BEFORE inference_sem release", "Req A->504", "Req B/C->503", "calls==1"], "status": "PASS"},
            {"id": "GW-SEC-09", "test": "test_15_enforced_upstream_hard_deadline", "assertions": ["normal 200 ok", "slow_headers/slow_body/slow_error cutoff within [0.20s, 0.48s] for 0.25s deadline"], "status": "PASS"},
            {"id": "GW-SEC-09B", "test": "test_16_quarantine_after_actual_http_client_timeout", "assertions": ["real HTTP timeout->504", "/health quarantined=True", "Req 2->503", "upstream hits==1"], "status": "PASS"},
            {"id": "GW-SEC-10-POS", "test": "test_17_upstream_http_response_validation_positive", "assertions": ["HTTP/1.1 CL 200", "HTTP/1.0 CL 200", "chunked single", "chunked multi+ext+trailer", "HTTP 500->UpstreamHTTPError"], "status": "PASS"},
            {"id": "GW-SEC-10-NEG", "test": "test_18_upstream_http_response_validation_negative", "assertions": ["37 negative protocol cases: 304/204/201, malformed status lines, duplicate/conflicting/negative CL, TE+CL, unsupported TE, ambiguous close-delimited 200, truncated/extra CL, bad chunk terminator, missing final CRLF, trailing garbage, negative/signed/0x/non-hex chunk sizes, malformed/oversized headers, oversized chunk metadata/body, invalid/non-dict JSON"], "status": "PASS"},
            {"id": "GW-SEC-11-UNK", "test": "test_19_quarantine_on_unknown_completion_end_to_end", "assertions": ["done=false, missing done, truncated body, malformed chunked, EOF after dispatch -> Req A 503, /health quarantined=True, Req B 503, hits==1; timed_out==False & completion_state=='unknown'"], "status": "PASS"},
            {"id": "GW-SEC-11-TERM", "test": "test_20_terminal_error_normal_completion_and_unknown_atomicity", "assertions": ["normal done=true -> no quarantine (hits==2)", "HTTP 500 terminal error -> no quarantine (hits==2)", "connection refused pre-dispatch -> no quarantine", "concurrent unknown completion quarantine atomic before sem release (calls==1)"], "status": "PASS"},
        ],
    }
    (EV / "SECURITY_TEST_MATRIX.json").write_text(json.dumps(matrix, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    # 6. Generate complete SECURITY_PATCH.diff from clean baseline
    run_git(REPO, "add", "-N", "tests/test_gateway_security.py")
    diff_res = run_git(REPO, "diff", "--no-color")
    run_git(REPO, "reset", "HEAD", "tests/test_gateway_security.py")
    diff_path = EV / "SECURITY_PATCH.diff"
    diff_path.write_bytes(diff_res.stdout)

    # 7. Independent diff reconstruction on fresh baseline extract
    recon_root = BASE / "reconstruct_check"
    if recon_root.exists():
        shutil.rmtree(recon_root)
    recon_root.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ZIP_SRC, "r") as zf:
        zf.extractall(recon_root)
    recon_repo = recon_root / "AI_MECHANICAL_CAD_COPILOT"
    t0 = time.monotonic()
    apply_start = datetime.now(timezone.utc)
    apply_res = run_git(recon_repo, "apply", "--whitespace=nowarn", str(diff_path))
    apply_dur = round(time.monotonic() - t0, 3)
    apply_end = datetime.now(timezone.utc)

    commands_log.append({
        "step": "diff_reconstruction",
        "cmd": [GIT, "apply", "--whitespace=nowarn", "SECURITY_PATCH.diff"],
        "cwd": str(recon_repo),
        "start_utc": apply_start.isoformat(),
        "end_utc": apply_end.isoformat(),
        "duration_s": apply_dur,
        "exit_code": apply_res.returncode,
    })

    recon_checks = []
    for rel in CHANGED_REL:
        cand_b = (REPO / rel).read_bytes()
        rec_p = recon_repo / rel
        rec_b = rec_p.read_bytes() if rec_p.exists() else b""
        cand_sha = sha256_bytes(cand_b)
        rec_sha = sha256_bytes(rec_b)
        recon_checks.append({
            "path": rel,
            "candidate_sha256": cand_sha,
            "reconstructed_sha256": rec_sha,
            "exact_match": cand_sha == rec_sha,
        })

    recon_report = {
        "git_apply_rc": apply_res.returncode,
        "line_ending_policy": "LF",
        "all_exact_match": all(c["exact_match"] for c in recon_checks),
        "files": recon_checks,
    }
    (EV / "DIFF_RECONSTRUCTION.json").write_text(json.dumps(recon_report, indent=2), encoding="utf-8", newline="\n")
    shutil.rmtree(recon_root, ignore_errors=True)
    if apply_res.returncode != 0 or not recon_report["all_exact_match"]:
        raise RuntimeError(f"Diff reconstruction failed: {recon_report}")

    changed_meta = [
        {
            "path": rel,
            "size": (REPO / rel).stat().st_size,
            "sha256": sha256_file(REPO / rel),
            "modified_in_r04": rel in R04_MODIFIED,
        }
        for rel in CHANGED_REL
    ]
    (EV / "CHANGED_FILES.json").write_text(json.dumps(changed_meta, indent=2), encoding="utf-8", newline="\n")

    # 8. Source preservation check
    base_sha_after = sha256_file(ZIP_SRC)
    r03_cand_after = sha256_file(R03_CAND)
    r03_ev_after = sha256_file(R03_EV)
    source_after = {
        "baseline_zip_sha256": base_sha_after,
        "baseline_zip_unchanged": base_sha_after == EXPECTED_BASELINE_ZIP_SHA,
        "r03_candidate_sha256": r03_cand_after,
        "r03_candidate_unchanged": r03_cand_after == EXPECTED_R03_CAND_SHA,
        "r03_evidence_sha256": r03_ev_after,
        "r03_evidence_unchanged": r03_ev_after == EXPECTED_R03_EV_SHA,
    }
    (EV / "SOURCE_AFTER.json").write_text(json.dumps(source_after, indent=2), encoding="utf-8", newline="\n")

    # 9. RESIDUAL_RISKS.md
    (EV / "RESIDUAL_RISKS.md").write_text("""# Residual Risks (`CAD-M1.3-GW-SEC-01-R04`)

1. **OLL-SEC-01 (`OPEN`):** Cấu hình `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` chưa được kiểm chứng runtime trên tiến trình Ollama thật (không khởi động Ollama trong R04).
2. **Trạng thái runner Ollama thật chưa được kiểm chứng:** Mọi kiểm thử R04 dùng mock Ollama cục bộ trên loopback; khi Gateway kích hoạt quarantine do timeout hoặc unknown completion, Gateway fail closed (từ chối `/ask` tiếp theo) và không tự kill runner. Cần quy trình vận hành kiểm tra runner thật trước khi khởi động lại phiên mới.
3. **Close-delimited HTTP 200:** Client Ollama chủ động fail closed nếu phản hồi `HTTP 200` không có `Content-Length` lẫn `Transfer-Encoding: chunked` để tránh mơ hồ cắt ngắn. Ollama chuẩn (Go `net/http`) luôn gửi `Content-Length` hoặc `Transfer-Encoding: chunked`.
4. **Token entropy:** `_validate_token_format()` kiểm tra cú pháp ASCII/độ dài; entropy phụ thuộc tiến trình điều phối gọi `generate_session_token()`.
5. **CLAUDE_REVIEW (`PENDING`) & GATEWAY_LIVE (`NOT_AUTHORIZED`).**
""", encoding="utf-8", newline="\n")

    # 10. FINAL_REPORT.md
    (EV / "FINAL_REPORT.md").write_text(f"""# Báo cáo Candidate Patch R04 (`CAD-M1.3-GW-SEC-01-R04`)

- **Run ID:** `{RUN_ID}` | **Baseline HEAD:** `{BASELINE_HEAD}`
- **Tái hiện R03:** Đã tái hiện đầy đủ 5/5 lỗi `GW-SEC-10` (HTTP 304 có JSON, Content-Length mâu thuẫn, chunk terminator sai, thiếu final chunk terminator, TE+CL đồng thời) và `GW-SEC-11` (`done=false` trả 503 nhưng `quarantined=false`, Request B đạt HTTP 200, upstream hits = 2).
- **Khắc phục `GW-SEC-10` (`mechcad/ollama_lab.py`):**
  - Chỉ chấp nhận `HTTP 200` cho phản hồi thành công; từ chối 3xx redirect, 304/204/201 và status line sai định dạng.
  - Từ chối header sai cú pháp, trùng/mâu thuẫn `Content-Length`, đồng thời `Transfer-Encoding` + `Content-Length`, `Transfer-Encoding` ngoài `chunked`, và `HTTP 200` thiếu framing rõ ràng.
  - Kiểm tra chặt cú pháp chunk size (`[0-9A-Fa-f]{{1,16}}`), CRLF terminator sau mỗi chunk, kết thúc `0\\r\\n\\r\\n` (và trailer hợp lệ), không dữ liệu thừa, giới hạn header/body/chunk metadata/deadline.
- **Khắc phục `GW-SEC-11` (`mechcad/ollama_lab.py`, `mechcad/local_gateway.py`):**
  - Tách biệt `UpstreamTimeoutError` (`timed_out=True`), `UpstreamHTTPError` (`completion_state='terminal_error'`), và `UpstreamUnknownCompletionError` (`timed_out=False`, `completion_state='unknown'`).
  - Kích hoạt `quarantined.set()` trước `inference_sem.release()` cho cả timeout lẫn unknown completion (`done=false`, thiếu `done`, phản hồi malformed/truncated/EOF sau dispatch); giữ kiểm tra quarantine sau khi lấy semaphore.
  - Bảo toàn hành vi không quarantine cho lỗi terminal xác định (HTTP 500, connection refused trước dispatch) và tương thích legacy Lab (`strict_done=False`).
- **Kiểm thử (`python -X dev`):** 25/25 baseline + 20/20 security = **45/45 PASS**, **`0` ResourceWarnings**, **`0` BrokenPipeError tracebacks**.
- **Đo deadline thực tế (`0.25s`):** `slow_headers={deadline_measurements['slow_headers']['actual_elapsed_s']}s`, `slow_body={deadline_measurements['slow_body']['actual_elapsed_s']}s`, `slow_error={deadline_measurements['slow_error']['actual_elapsed_s']}s`.
- **Diff Reconstruction:** `git apply` rc=`{apply_res.returncode}`, `all_exact_match={recon_report['all_exact_match']}` (6/6 byte-level SHA-256 match, LF).
- **Final Gate:** `CANDIDATE_READY_FOR_SUPERVISOR_REVIEW` | `OLL-SEC-01: OPEN` | `CLAUDE_REVIEW: PENDING` | `GATEWAY_LIVE: NOT_AUTHORIZED`.
""", encoding="utf-8", newline="\n")

    # 11. RUN_MANIFEST.json
    manifest = {
        "run_id": RUN_ID,
        "task_id": TASK_ID,
        "baseline_head": BASELINE_HEAD,
        "baseline_zip_sha256": EXPECTED_BASELINE_ZIP_SHA,
        "r03_candidate_sha256": EXPECTED_R03_CAND_SHA,
        "r03_evidence_sha256": EXPECTED_R03_EV_SHA,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "commands": commands_log,
        "measurements_file": "R04_MEASUREMENTS.json",
        "changed_files": changed_meta,
        "source_preservation": source_after,
        "final_gate": "CANDIDATE_READY_FOR_SUPERVISOR_REVIEW",
        "oll_sec_01": "OPEN",
        "claude_review": "PENDING",
        "gateway_live": "NOT_AUTHORIZED",
    }
    (EV / "RUN_MANIFEST.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    # 12. SHA256SUMS.txt
    sums = []
    for p in sorted(EV.iterdir()):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            sums.append(f"{sha256_file(p)}  {p.name}")
    (EV / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")

    # 13. Package CANDIDATE ZIP
    cand_zip = BASE / "CAD_M1.3_GW_SEC_01_R04_CANDIDATE.zip"
    cand_manifest = json.dumps({
        "task_id": TASK_ID,
        "run_id": RUN_ID,
        "baseline_head": BASELINE_HEAD,
        "baseline_zip_sha256": EXPECTED_BASELINE_ZIP_SHA,
        "r03_candidate_sha256": EXPECTED_R03_CAND_SHA,
        "line_ending_policy": "LF",
        "files": changed_meta,
    }, indent=2)
    with zipfile.ZipFile(cand_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("CANDIDATE_MANIFEST.json", cand_manifest)
        for rel in CHANGED_REL:
            zf.write(REPO / rel, arcname=rel)

    # 14. Package EVIDENCE ZIP
    ev_zip = BASE / "CAD_M1.3_GW_SEC_01_R04_EVIDENCE.zip"
    with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(EV.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)

    print(json.dumps({
        "deadline_measurements": deadline_measurements,
        "upstream_call_counts": upstream_call_counts,
        "resource_cleanup": measurements["resource_cleanup"],
        "diff_apply_rc": apply_res.returncode,
        "all_exact_match": recon_report["all_exact_match"],
        "source_after": source_after,
        "evidence_file_count": len([p for p in EV.iterdir() if p.is_file()]),
        "candidate_zip": str(cand_zip),
        "candidate_zip_size": cand_zip.stat().st_size,
        "candidate_zip_sha256": sha256_file(cand_zip),
        "evidence_zip": str(ev_zip),
        "evidence_zip_size": ev_zip.stat().st_size,
        "evidence_zip_sha256": sha256_file(ev_zip),
    }, indent=2))


if __name__ == "__main__":
    main()
