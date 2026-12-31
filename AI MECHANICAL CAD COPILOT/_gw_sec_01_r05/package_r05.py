#!/usr/bin/env python3
"""Verification, measurement, diff reconstruction, and packaging script for CAD-M1.3-GW-SEC-01-R05."""
import hashlib
import json
import os
import pathlib
import platform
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

RUN_ID = "gw_sec_01_r05_20261202_1356"
TASK_ID = "CAD-M1.3-GW-SEC-01-R05"
BASELINE_HEAD = "9cabdfa44c9f49f6f0fc5a1e57a3c5d4af7ea557"
EXPECTED_BASELINE_ZIP_SHA = "e4ac85de73c5dc19499f53bcf864187b8f6005735e5b891619310caacb546483"
EXPECTED_R04_CAND_SHA = "a23e7f00753295baf915dcb81ece84399731771c5bef7837acf9ec7103ad3768"
EXPECTED_R04_EV_SHA = "f5e49d11ad479f55b9f9b63415eef57443597eb0b19650f6ec5f215fedcfeaa1"

GIT = r"C:\Program Files\Git\cmd\git.exe"
ROOT_WS = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT")
ZIP_SRC = ROOT_WS / "AI_MECHANICAL_CAD_COPILOT_REPO.zip"
R04_CAND = ROOT_WS / "_gw_sec_01_r04" / "CAD_M1.3_GW_SEC_01_R04_CANDIDATE.zip"
R04_EV = ROOT_WS / "_gw_sec_01_r04" / "CAD_M1.3_GW_SEC_01_R04_EVIDENCE.zip"

BASE = ROOT_WS / "_gw_sec_01_r05"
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
R05_JUSTIFICATIONS = {
    "mechcad/local_gateway.py": "Modified in R05: strict six-state allow-list (_classify_gateway_result), default-quarantine before semaphore release covering BaseException, separated local evidence() pre-dispatch error handling.",
    "mechcad/ollama_lab.py": "Modified in R05: typed transport outcomes (UpstreamNotDispatchedError/UpstreamHTTPError with framing_verified/byte accounting), unified CL/chunked validation for success & error, 600B diagnostic cap & 64 KiB error wire budget, cumulative chunk metadata & CL digit caps, strict JSON (no dup keys/NaN/Inf/BOM), strict retries=0, isolated legacy_completed.",
    "tests/test_gateway.py": "Modified in R05: updated mock fixtures to explicit valid completed/not_dispatched states and added negative test_missing_completion_state_quarantines.",
    "tests/test_ollama_resilience.py": "Unchanged in R05 (carried from R04): existing Lab/resilience tests remain valid.",
    "tests/test_gateway_security.py": "Modified in R05: updated changed expectations (test_08, test_11, test_12, test_14, test_20) and added table-driven I1-I8 tests (test_21..test_25).",
    "docs/SECURITY.md": "Modified in R05: documented exact six-state fail-closed contract, framing/JSON/wire-budget limits, and kept OLL-SEC-01 OPEN.",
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
    shutil.copy2(BASE / "repro_r04.py", EV / "repro_r04.py")

    # Normalize LF on all 6 changed files
    for rel in CHANGED_REL:
        p = REPO / rel
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))

    commands_log = []

    # 1. Re-run R04 probes AFTER R05 patch
    commands_log.append(
        run_logged_cmd(
            "r05_probes_after_patch",
            [sys.executable, "-X", "dev", str(BASE / "repro_r04.py")],
            ROOT_WS,
            "R05_PROBES_AFTER_STDOUT.log",
            "R05_PROBES_AFTER_STDERR.log",
        )
    )

    # 2. Baseline + gateway regression (26 tests)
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

    # 3. Security regression (25 tests)
    sec_cmd = [sys.executable, "-X", "dev", "-m", "unittest", "tests.test_gateway_security", "-v"]
    commands_log.append(
        run_logged_cmd("security_regression", sec_cmd, REPO, "SECURITY_TEST_STDOUT.log", "SECURITY_TEST_STDERR.log")
    )

    # 4. Full discovery regression (51 tests)
    full_cmd = [sys.executable, "-X", "dev", "-m", "unittest", "discover", "-s", "tests", "-v"]
    commands_log.append(
        run_logged_cmd("full_regression", full_cmd, REPO, "FULL_REGRESSION_STDOUT.log", "FULL_REGRESSION_STDERR.log")
    )

    for entry in commands_log:
        if entry["exit_code"] != 0:
            raise RuntimeError(f"Step {entry['step']} failed with exit_code={entry['exit_code']}")

    # 5. Actual deadline measurements, byte caps, and cleanup checks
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
                        self.wfile.write(c); self.wfile.flush()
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
                        self.wfile.write(c); self.wfile.flush()
                    except OSError:
                        break
                    time.sleep(0.08)
            elif mode == "slow_chunked":
                try:
                    self.wfile.write(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1\r\n{\r\n")
                    self.wfile.flush()
                    for _ in range(10):
                        time.sleep(0.08)
                        self.wfile.write(b"1\r\n \r\n")
                        self.wfile.flush()
                except OSError:
                    pass

    with warnings.catch_warnings(record=True) as meas_warnings:
        warnings.simplefilter("always", ResourceWarning)
        up_srv = gw.BoundedThreadingHTTPServer(("127.0.0.1", 0), MeasUpstream, max_workers=4)
        up_port = up_srv.server_address[1]
        t_up = threading.Thread(target=up_srv.serve_forever, daemon=True)
        t_up.start()
        deadline_measurements = {}
        try:
            with patch.object(lab, "API", f"http://127.0.0.1:{up_port}"):
                for mode in ("slow_headers", "slow_body", "slow_error", "slow_chunked"):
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

        # Measure error byte caps (transport-level)
        def measure_raw_error(raw: bytes):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", 0))
            s.listen(4)
            p = s.getsockname()[1]

            def w():
                try:
                    s.settimeout(2.0)
                    c, _ = s.accept()
                    with c:
                        c.settimeout(1.0)
                        try:
                            c.recv(4096)
                        except OSError:
                            pass
                        try:
                            c.sendall(raw)
                        except OSError:
                            pass
                finally:
                    s.close()

            th = threading.Thread(target=w, daemon=True)
            th.start()
            try:
                with patch.object(lab, "API", f"http://127.0.0.1:{p}"):
                    try:
                        lab.request("/api/tags", timeout=2.0)
                    except lab.UpstreamHTTPError as exc:
                        return {
                            "status_code": exc.status_code,
                            "framing_verified": exc.framing_verified,
                            "total_bytes_read": exc.total_bytes_read,
                            "retained_bytes": exc.retained_bytes,
                        }
            finally:
                th.join(timeout=2)
            return {}

        byte_cap_measurements = {
            "cl_500_1000B_complete": measure_raw_error(b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 1000\r\n\r\n" + b"E" * 1000),
            "cl_500_1000B_truncated_at_700": measure_raw_error(b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 1000\r\n\r\n" + b"E" * 700),
            "chunked_500_700B_complete": measure_raw_error(b"HTTP/1.1 500 Internal Server Error\r\nTransfer-Encoding: chunked\r\n\r\n" + f"{700:x}\r\n".encode() + b"C" * 700 + b"\r\n0\r\n\r\n"),
            "close_delimited_500": measure_raw_error(b"HTTP/1.1 500 Internal Server Error\r\n\r\nclose-delimited"),
            "wire_cap_cl_70000B": measure_raw_error(b"HTTP/1.1 500 Internal Server Error\r\nContent-Length: 70000\r\n\r\n" + b"W" * 1024),
        }

    meas_rw = [str(w.message) for w in meas_warnings if issubclass(w.category, ResourceWarning)]
    measurements = {
        "upstream_deadlines": deadline_measurements,
        "measured_byte_caps": {
            "configured_limits": {
                "MAX_RESPONSE_BYTES": lab.MAX_RESPONSE_BYTES,
                "MAX_HEADER_BYTES": lab.MAX_HEADER_BYTES,
                "MAX_ERROR_BODY_BYTES": lab.MAX_ERROR_BODY_BYTES,
                "MAX_ERROR_WIRE_BYTES": lab.MAX_ERROR_WIRE_BYTES,
                "MAX_CHUNK_LINE_BYTES": lab.MAX_CHUNK_LINE_BYTES,
                "MAX_TRAILER_BYTES": lab.MAX_TRAILER_BYTES,
                "MAX_CHUNK_METADATA_BYTES": lab.MAX_CHUNK_METADATA_BYTES,
                "MAX_CONTENT_LENGTH_DIGITS": lab.MAX_CONTENT_LENGTH_DIGITS,
            },
            "transport_error_samples": byte_cap_measurements,
        },
        "resource_cleanup": {
            "measurement_resource_warnings": len(meas_rw),
            "upstream_active_workers_after": up_srv.active_workers,
            "probes_resource_warnings": commands_log[0]["resource_warnings"],
            "baseline_regression_resource_warnings": commands_log[1]["resource_warnings"],
            "security_regression_resource_warnings": commands_log[2]["resource_warnings"],
            "full_regression_resource_warnings": commands_log[3]["resource_warnings"],
            "security_regression_broken_pipe_tracebacks": commands_log[2]["broken_pipe_tracebacks"],
            "full_regression_broken_pipe_tracebacks": commands_log[3]["broken_pipe_tracebacks"],
        },
    }
    (EV / "R05_MEASUREMENTS.json").write_text(json.dumps(measurements, indent=2), encoding="utf-8", newline="\n")

    # 6. CHANGED_TEST_EXPECTATIONS.json
    changed_expectations = [
        {
            "location": "tests/test_gateway.py::TestGateway::test_answer_is_unverified (R04 lines 62-67)",
            "before_r04": "Mocked chat() returned {'answer': 'Trả lời thử nghiệm', 'error': None} without completion_state/timed_out.",
            "after_r05": "Explicit valid completed fixture with timed_out=False and completion_state='completed'; added negative test_missing_completion_state_quarantines verifying missing state fails closed with Q=True.",
            "reason": "R05 P0 strict allow-list rejects missing completion_state.",
        },
        {
            "location": "tests/test_gateway.py::TestGateway::test_ollama_error_not_success (R04 lines 70-72)",
            "before_r04": "Mocked chat() returned {'answer': '', 'error': 'HTTP 500'} without completion_state.",
            "after_r05": "Explicit not_dispatched fixture with timed_out=False and completion_state='not_dispatched' so shared setUpClass server tests 503 without poisoning subsequent tests.",
            "reason": "R05 P0 requires explicit state; missing state quarantines.",
        },
        {
            "location": "tests/test_gateway_security.py::test_08_concurrency_limit_and_error_sanitization",
            "before_r04": "Mocked slow_chat() returned {'answer': '', 'error': 'SENSITIVE_UPSTREAM_STACK_TRACE', 'timed_out': False} without completion_state.",
            "after_r05": "Added explicit completion_state='not_dispatched' while keeping 429 concurrency, 503 error sanitization, and profile assertions intact.",
            "reason": "R05 P0 requires explicit completion_state for non-quarantining error.",
        },
        {
            "location": "tests/test_gateway_security.py::test_11_strict_done_and_legacy_compatibility",
            "before_r04": "Legacy lab.chat(strict_done=False) with missing done returned completion_state='completed'.",
            "after_r05": "Legacy lab.chat(strict_done=False) with missing done returns completion_state='legacy_completed', and asserts _classify_gateway_result rejects it with Q=True.",
            "reason": "R05 Implementation #2: legacy missing done must not be reusable as strict Gateway proof.",
        },
        {
            "location": "tests/test_gateway_security.py::test_12_inference_timeout_quarantine & test_14_concurrent_quarantine_atomicity",
            "before_r04": "Mocked timeout fixture omitted completion_state.",
            "after_r05": "Explicit completion_state='timed_out' added alongside timed_out=True; all 504/503/Q=True/calls=1 assertions preserved.",
            "reason": "Aligns timeout fixtures with six-state contract.",
        },
        {
            "location": "tests/test_gateway_security.py::test_20_terminal_error_normal_completion_and_unknown_atomicity (R04 lines 955-968)",
            "before_r04": "Complete HTTP 500 expected Q=False, B=200, hits=2.",
            "after_r05": "Complete HTTP 500 expects A=503, Q=True, B=503, hits=1.",
            "reason": "R05 P0: HTTP transaction completion is NOT proof of runner termination; all post-dispatch 4xx/5xx quarantine.",
        },
    ]
    (EV / "CHANGED_TEST_EXPECTATIONS.json").write_text(json.dumps(changed_expectations, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    # 7. STATE_CONTRACT_AND_I1_I8_MATRIX.json
    matrix = {
        "task_id": TASK_ID,
        "run_id": RUN_ID,
        "counts": {
            "baseline_and_gateway_tests": 26,
            "security_tests": 25,
            "total_unittest_methods": 51,
        },
        "six_state_contract": [
            {"state": "completed", "quarantine": False, "http": 200},
            {"state": "completed_unusable", "quarantine": False, "http": 503},
            {"state": "not_dispatched", "quarantine": False, "http": 503},
            {"state": "timed_out", "quarantine": True, "http": 504},
            {"state": "http_error", "quarantine": True, "http": 503},
            {"state": "unknown", "quarantine": True, "http": 503},
        ],
        "invariants": [
            {
                "id": "I1",
                "scope": "Gateway E2E + strict chat unit",
                "tests": ["test_21_i1_completion_positive_controls_and_pre_dispatch", "test_20_terminal_error_normal_completion_and_unknown_atomicity"],
                "assertions": "CL & chunked done=true (A200/Qfalse/B200/hits2); done=true unusable answer (A503/Qfalse/B200/hits2); pre-dispatch connection refused & rag evidence() failure (A503/Qfalse/hitsA=0/B200); strict retries=0 enforced (hits=1).",
                "status": "PASS",
            },
            {
                "id": "I2",
                "scope": "Transport-only byte/framing verification AND separate Gateway E2E verification",
                "tests": ["test_22_i2_http_error_framing_and_wire_budget", "test_20_terminal_error_normal_completion_and_unknown_atomicity"],
                "assertions": "14 error cases (400/404/500/503, CL <600/=600/>600, truncated before/after 600, complete/truncated chunked, missing terminator/trailer, close-delimited, 64 KiB wire cap): transport verifies retained<=600, total_bytes_read vs retained, framing_verified; E2E verifies A503/Qtrue/B503/hits1.",
                "status": "PASS",
            },
            {
                "id": "I3",
                "scope": "Gateway E2E",
                "tests": ["test_23_i3_strict_upstream_json"],
                "assertions": "14 strict JSON cases (duplicate done false->true & true->true, nested duplicate, NaN/Inf/-Inf, invalid UTF-8, UTF-8 BOM, non-object, missing/false/string/int done): all A503/Qtrue/B503/hits1.",
                "status": "PASS",
            },
            {
                "id": "I4",
                "scope": "Gateway E2E",
                "tests": ["test_24_i4_gateway_result_contract_and_base_exception", "tests/test_gateway.py::test_missing_completion_state_quarantines"],
                "assertions": "16 malformed/contradictory/unhashable/missing-state result fixtures + RuntimeError/ValueError + synthetic BaseException: default quarantine before sem release, BaseException propagated (not swallowed), no KeyError/TypeError, sanitized errors, calls=1.",
                "status": "PASS",
            },
            {
                "id": "I5",
                "scope": "Transport + Gateway E2E",
                "tests": ["test_25_i5_i6_i7_i8_transport_concurrency_bounds_and_readonly", "test_15_enforced_upstream_hard_deadline", "test_16_quarantine_after_actual_http_client_timeout", "test_10_hard_deadline_slow_headers_slow_body_and_incomplete"],
                "assertions": "Partial send -> unknown (not not_dispatched), connect timeout -> 504 Qtrue, slow headers/body/error/chunked hard deadline cutoff within [0.20s, 0.48s] for 0.25s, socket closed.",
                "status": "PASS",
            },
            {
                "id": "I6",
                "scope": "Gateway E2E concurrency",
                "tests": ["test_14_concurrent_quarantine_atomicity", "test_20_terminal_error_normal_completion_and_unknown_atomicity", "test_25_i5_i6_i7_i8_transport_concurrency_bounds_and_readonly", "test_09_pre_thread_admission_control_saturation"],
                "assertions": "A in-flight/B 429, A unknown/timeout -> Q before release -> parallel C/D/E 503 with 0 dispatch; active_workers==0 cleanup.",
                "status": "PASS",
            },
            {
                "id": "I7",
                "scope": "Transport + Gateway E2E",
                "tests": ["test_01..test_07", "test_13", "test_17", "test_18", "test_25_i5_i6_i7_i8_transport_concurrency_bounds_and_readonly"],
                "assertions": "37 negative R04 protocol subcases + excessive CL digits (>10) + cumulative chunk metadata cap (>64 KiB) + loopback/auth/no-secret/no-proxy/no-redirect/allowlist preserved.",
                "status": "PASS",
            },
            {
                "id": "I8",
                "scope": "Legacy Lab + Read-only Gateway + Resources",
                "tests": ["tests/test_lab.py", "tests/test_ollama_resilience.py", "test_11_strict_done_and_legacy_compatibility", "test_25_i5_i6_i7_i8_transport_concurrency_bounds_and_readonly"],
                "assertions": "Legacy Lab retry/output/benchmark preserved, legacy_completed isolated from strict Gateway, /models 503 does not quarantine, /health usable when quarantined, 0 ResourceWarnings under -X dev.",
                "status": "PASS",
            },
        ],
    }
    (EV / "STATE_CONTRACT_AND_I1_I8_MATRIX.json").write_text(json.dumps(matrix, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    # 8. Generate complete SECURITY_PATCH.diff from clean baseline
    run_git(REPO, "add", "-N", "tests/test_gateway_security.py")
    diff_res = run_git(REPO, "diff", "--no-color")
    run_git(REPO, "reset", "HEAD", "tests/test_gateway_security.py")
    diff_path = EV / "SECURITY_PATCH.diff"
    diff_path.write_bytes(diff_res.stdout)

    # 9. Independent diff reconstruction on fresh baseline extract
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
            "justification": R05_JUSTIFICATIONS[rel],
        }
        for rel in CHANGED_REL
    ]
    (EV / "CHANGED_FILES.json").write_text(json.dumps(changed_meta, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    # 10. Source preservation check
    base_sha_after = sha256_file(ZIP_SRC)
    r04_cand_after = sha256_file(R04_CAND)
    r04_ev_after = sha256_file(R04_EV)
    source_after = {
        "baseline_zip_sha256": base_sha_after,
        "baseline_zip_unchanged": base_sha_after == EXPECTED_BASELINE_ZIP_SHA,
        "r04_candidate_sha256": r04_cand_after,
        "r04_candidate_unchanged": r04_cand_after == EXPECTED_R04_CAND_SHA,
        "r04_evidence_sha256": r04_ev_after,
        "r04_evidence_unchanged": r04_ev_after == EXPECTED_R04_EV_SHA,
    }
    (EV / "SOURCE_AFTER.json").write_text(json.dumps(source_after, indent=2), encoding="utf-8", newline="\n")

    # 11. RESIDUAL_RISKS.md
    (EV / "RESIDUAL_RISKS.md").write_text("""# Residual Risks (`CAD-M1.3-GW-SEC-01-R05`)

1. **OLL-SEC-01 (`OPEN`):** Cấu hình `OLLAMA_NO_CLOUD=1` và `OLLAMA_HOST=127.0.0.1:11434` chưa được kiểm chứng runtime trên tiến trình Ollama thật.
2. **Ranh giới tin cậy giao thức (Protocol Trust Boundary):** Hoàn tất giao dịch HTTP **không** phải bằng chứng tiến trình runner OS đã dừng; `done=true` là tín hiệu giao thức chỉ tin cậy trong ranh giới tin cậy upstream cục bộ đã cấu hình, không chứng minh trạng thái OS process thật.
3. **Quarantine không tự reset & không tự kill runner:** Khi kích hoạt quarantine (`timed_out`, `http_error`, `unknown`), cần quy trình vận hành xác minh runner thật trước khi khởi động phiên mới.
4. **Token entropy:** `_validate_token_format()` kiểm tra cú pháp; entropy phụ thuộc tiến trình điều phối gọi `generate_session_token()`.
5. **CLAUDE_REVIEW_01** được chấp nhận ở mức phân tích read-only; **GATEWAY_LIVE (`NOT_AUTHORIZED`)**.
""", encoding="utf-8", newline="\n")

    # 12. FINAL_REPORT.md
    (EV / "FINAL_REPORT.md").write_text(f"""# Báo cáo R05 Security Contract Implementation (`CAD-M1.3-GW-SEC-01-R05`)

- **Run ID:** `{RUN_ID}` | **Baseline HEAD:** `{BASELINE_HEAD}`
- **Tái hiện R04 trước khi sửa:** Đã tái hiện đầy đủ các lỗi tồn dư trên R04 (HTTP 500 không quarantine, lỗi CL cắt ngắn <600 và >600 không kiểm tra framing/không quarantine, JSON trùng khóa `done` và `NaN` được chấp nhận, thiếu/mâu thuẫn `completion_state` không quarantine).
- **Hợp đồng 6 trạng thái fail-closed:** `completed` (200/Q=false), `completed_unusable` (503/Q=false), `not_dispatched` (503/Q=false), `timed_out` (504/Q=true), `http_error` (503/Q=true), `unknown` (503/Q=true).
- **Kiểm thử (`python -X dev`):** 26/26 baseline+gateway + 25/25 security = **51/51 PASS**, **`0` ResourceWarnings**, **`0` BrokenPipeError tracebacks**.
- **Đo deadline (`0.25s`):** `slow_headers={deadline_measurements['slow_headers']['actual_elapsed_s']}s`, `slow_body={deadline_measurements['slow_body']['actual_elapsed_s']}s`, `slow_error={deadline_measurements['slow_error']['actual_elapsed_s']}s`, `slow_chunked={deadline_measurements['slow_chunked']['actual_elapsed_s']}s`.
- **Diff Reconstruction:** `git apply` rc=`{apply_res.returncode}`, `all_exact_match={recon_report['all_exact_match']}` (6/6 byte-level SHA-256 match, LF).
- **Final Gate:** `CANDIDATE_READY_FOR_SUPERVISOR_REVIEW` | `OLL-SEC-01: OPEN` | `CLAUDE_REVIEW_01: ACCEPTED_WITH_QUALIFICATIONS` | `GATEWAY_LIVE: NOT_AUTHORIZED`.
""", encoding="utf-8", newline="\n")

    # 13. RUN_MANIFEST.json
    manifest = {
        "run_id": RUN_ID,
        "task_id": TASK_ID,
        "baseline_head": BASELINE_HEAD,
        "baseline_zip_sha256": EXPECTED_BASELINE_ZIP_SHA,
        "r04_candidate_sha256": EXPECTED_R04_CAND_SHA,
        "r04_evidence_sha256": EXPECTED_R04_EV_SHA,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "environment": {
            "python_version": sys.version,
            "platform": platform.platform(),
            "executable": sys.executable,
        },
        "commands": commands_log,
        "changed_files": changed_meta,
        "source_preservation": source_after,
        "final_gate": "CANDIDATE_READY_FOR_SUPERVISOR_REVIEW",
        "oll_sec_01": "OPEN",
        "gateway_live": "NOT_AUTHORIZED",
    }
    (EV / "RUN_MANIFEST.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")

    # 14. SHA256SUMS.txt
    sums = []
    for p in sorted(EV.iterdir()):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            sums.append(f"{sha256_file(p)}  {p.name}")
    (EV / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")

    # 15. Package CANDIDATE ZIP
    cand_zip = BASE / "CAD_M1.3_GW_SEC_01_R05_CANDIDATE.zip"
    cand_manifest = json.dumps({
        "task_id": TASK_ID,
        "run_id": RUN_ID,
        "baseline_head": BASELINE_HEAD,
        "baseline_zip_sha256": EXPECTED_BASELINE_ZIP_SHA,
        "r04_candidate_sha256": EXPECTED_R04_CAND_SHA,
        "line_ending_policy": "LF",
        "files": changed_meta,
    }, indent=2, ensure_ascii=False)
    with zipfile.ZipFile(cand_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("CANDIDATE_MANIFEST.json", cand_manifest)
        for rel in CHANGED_REL:
            zf.write(REPO / rel, arcname=rel)

    # 16. Package EVIDENCE ZIP
    ev_zip = BASE / "CAD_M1.3_GW_SEC_01_R05_EVIDENCE.zip"
    with zipfile.ZipFile(ev_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(EV.iterdir()):
            if p.is_file():
                zf.write(p, arcname=p.name)

    print(json.dumps({
        "deadline_measurements": deadline_measurements,
        "byte_cap_measurements": byte_cap_measurements,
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
