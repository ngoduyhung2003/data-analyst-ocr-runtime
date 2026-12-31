#!/usr/bin/env python3
"""Offline regression suite for CAD-M1.3-OLL-SEC-01-R04-OFFLINE (0 real Ollama starts).

Preserves all 21 R03 tests (T01-T21, including all 16 Supervisor port classifier groups)
and adds 14 new required R04 hardening tests (T22-T35).
"""
import json
import pathlib
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r04")
sys.path.insert(0, str(BASE))

import run_oll_sec_01_r04 as r04


class FakeProc:
    def __init__(self, pid=4242, poll_seq=None):
        self.pid = pid
        self.poll_seq = list(poll_seq or [None])
        self.returncode = None
        self.terminated = False

    def poll(self):
        if len(self.poll_seq) > 1:
            self.returncode = self.poll_seq.pop(0)
        else:
            self.returncode = self.poll_seq[0]
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return 0


class TestR04OfflineHarness(unittest.TestCase):
    # --- R02/R03 preserved T01-T16 (Supervisor 16 port classifier groups) ---
    def test_t01_empty_socket_inventory(self):
        self.assertEqual(r04.classify_port_11434_state([], query_ok=True), "READY")

    def test_t02_time_wait_only_pid_0(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11, "OwningProcess": 0}], query_ok=True), "READY")

    def test_t03_ipv4_listener(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 1234}], query_ok=True), "BLOCKED")

    def test_t04_ipv6_listener(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "::1", "LocalPort": 11434, "State": 2, "OwningProcess": 1234}], query_ok=True), "BLOCKED")

    def test_t05_time_wait_plus_listener(self):
        ports = [
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11, "OwningProcess": 0},
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 5678},
        ]
        self.assertEqual(r04.classify_port_11434_state(ports, query_ok=True), "BLOCKED")

    def test_t06_unexpected_established(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 5, "OwningProcess": 5678}], query_ok=True), "BLOCKED")

    def test_t07_unknown_or_malformed_state(self):
        for bad in (
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": "Listen", "OwningProcess": 0}],
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 99, "OwningProcess": 0}],
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": None, "OwningProcess": 0}],
        ):
            self.assertEqual(r04.classify_port_11434_state(bad, query_ok=True), "BLOCKED")

    def test_t08_query_failure(self):
        self.assertEqual(r04.classify_port_11434_state([], query_ok=False), "BLOCKED")

    def test_t09_bound_socket(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 1, "OwningProcess": 999}], query_ok=True), "BLOCKED")

    def test_t10_time_wait_after_cleanup(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "::1", "LocalPort": 11434, "State": 11, "OwningProcess": 0}], query_ok=True), "READY")

    def test_t11_missing_local_port(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "State": 11, "OwningProcess": 0}], query_ok=True), "BLOCKED")

    def test_t12_string_local_port(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": "11434", "State": 11, "OwningProcess": 0}], query_ok=True), "BLOCKED")

    def test_t13_empty_socket_dict(self):
        self.assertEqual(r04.classify_port_11434_state([{}], query_ok=True), "BLOCKED")

    def test_t14_top_level_empty_dict(self):
        self.assertEqual(r04.classify_port_11434_state({}, query_ok=True), "BLOCKED")

    def test_t15_top_level_empty_string(self):
        self.assertEqual(r04.classify_port_11434_state("", query_ok=True), "BLOCKED")

    def test_t16_missing_owning_process(self):
        self.assertEqual(r04.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11}], query_ok=True), "BLOCKED")

    # --- R03 preserved T17-T21 ---
    def test_t17_ps_query_failure_invalid_json_empty_stdout(self):
        with patch.object(r04, "run_ps", return_value=(1, "", "ps error", None)):
            self.assertFalse(r04.get_ports()[0])
        with patch.object(r04, "run_ps", return_value=(0, "", "", None)):
            self.assertFalse(r04.get_ports()[0])
        with patch.object(r04, "run_ps", return_value=(0, "{bad", "", None)):
            self.assertFalse(r04.get_ollama_procs()[0])

    def test_t18_delayed_api_readiness(self):
        proc = FakeProc(poll_seq=[None])
        dead = time.monotonic() + 20.0
        calls = {"n": 0}
        def fake_get(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("t1")
            return 200, {"version": "0.40.19"}
        with patch.object(r04.time, "sleep"):
            ready, reason, tl = r04.wait_for_api_ready(proc, absolute_deadline=dead, max_probes=6, min_interval_s=0.01, http_get_fn=fake_get)
        self.assertTrue(ready)
        self.assertEqual(reason, "API_READY")
        self.assertEqual(len(tl), 2)

    def test_t19_readiness_probe_limit(self):
        proc = FakeProc(poll_seq=[None])
        dead = time.monotonic() + 20.0
        def always_to(*args, **kwargs):
            raise TimeoutError("t")
        with patch.object(r04.time, "sleep"):
            ready, reason, tl = r04.wait_for_api_ready(proc, absolute_deadline=dead, max_probes=2, min_interval_s=0.01, http_get_fn=always_to)
        self.assertFalse(ready)
        self.assertEqual(reason, "PROBE_LIMIT_EXCEEDED")
        self.assertEqual(len(tl), 2)

    def test_t20_unexpected_process_exit(self):
        proc = FakeProc(poll_seq=[1])
        ready, reason, _ = r04.wait_for_api_ready(proc, absolute_deadline=time.monotonic() + 10.0)
        self.assertFalse(ready)
        self.assertEqual(reason, "PROCESS_EXITED")

    def test_t21_final_gate_strictness(self):
        base = dict(preflight_ok=True, cloud_disabled_verified=True, loopback_verified=True, api_ready=True, model_inventory_verified=True, network_ok=True, cleanup_clean=True)
        self.assertEqual(r04.determine_final_gate(preflight_ok=True, runtime_started=True, gates=base, primary_error=None, cleanup_error=None), "PASS_LIVE_APP_SCOPE")
        bad_clean = dict(base, cleanup_clean=False)
        self.assertEqual(r04.determine_final_gate(preflight_ok=True, runtime_started=True, gates=bad_clean, primary_error=None, cleanup_error=None), "FAIL")
        self.assertEqual(r04.determine_final_gate(preflight_ok=True, runtime_started=True, gates=base, primary_error="timeout", cleanup_error=None), "PARTIAL")

    # --- R04 NEW REQUIRED TESTS T22-T35 ---
    def test_t22_rc0_stderr_query_failure_stdout_empty_list(self):
        """Case 1: rc=0, non-empty stderr, stdout='[]' MUST fail closed."""
        with patch.object(r04, "run_ps", return_value=(0, "[]", "Access denied to Get-NetTCPConnection", None)):
            ok, data, err = r04.get_ports()
        self.assertFalse(ok)
        self.assertIn("stderr", err)

    def test_t23_network_query_failure_not_empty_inventory(self):
        """Case 2: Network query failure must NOT be converted to empty inventory."""
        all_procs = [{"ProcessId": 100, "ParentProcessId": 1, "Name": "ollama.exe", "ExecutablePath": r04.EXPECTED_EXE}]
        ok, snap = r04.observe_runtime_network_snapshot(
            100,
            phase="startup",
            get_all_procs_fn=lambda: (True, all_procs, None),
            get_ports_fn=lambda: (False, [], "PowerShell timeout"),
        )
        self.assertFalse(ok)
        self.assertIn("Network inventory query failed", snap["error"])

    def test_t24_wildcard_listener_on_non_11434_port(self):
        """Case 3: Wildcard listener (0.0.0.0 or ::) on any port other than 11434 MUST fail."""
        for addr in ("0.0.0.0", "::"):
            sockets = [
                {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 100},
                {"LocalAddress": addr, "LocalPort": 54321, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 100},
            ]
            ok, violations = r04.validate_runtime_network(sockets, {100}, root_pid=100)
            self.assertFalse(ok)
            self.assertEqual(violations[0]["type"], "NON_LOOPBACK_OR_WILDCARD_LISTENER")

    def test_t25_http_success_after_absolute_deadline_rejected(self):
        """Case 4: HTTP 200 arriving after absolute_deadline MUST be rejected."""
        proc = FakeProc(poll_seq=[None])
        dead = time.monotonic() + 0.05
        def slow_200(*args, **kwargs):
            time.sleep(0.08)
            return 200, {"version": "0.40.19"}
        ready, reason, tl = r04.wait_for_api_ready(proc, absolute_deadline=dead, max_probes=3, http_get_fn=slow_200)
        self.assertFalse(ready)
        self.assertEqual(reason, "DEADLINE_EXCEEDED")
        self.assertEqual(tl[0]["result"], "DEADLINE_EXCEEDED_POST_HTTP")

    def test_t26_deadline_not_reset_between_startup_and_readiness(self):
        """Case 5: Startup elapsed time consumes from the SAME absolute_deadline passed to readiness."""
        seen_deadlines = []
        with tempfile.TemporaryDirectory() as td:
            def slow_startup_obs(*args, **kwargs):
                time.sleep(0.06)
                return True, [{"ProcessId": 4242, "ParentProcessId": 1, "Name": "ollama.exe", "ExecutablePath": r04.EXPECTED_EXE}], None

            def capture_http(url, *, absolute_deadline, max_probe_timeout_s=5.0):
                seen_deadlines.append(absolute_deadline - time.monotonic())
                raise TimeoutError("expired")

            manifest, _ = r04.execute_verification(
                base_dir=pathlib.Path(td),
                run_id="t26_run",
                get_ram_gpu_fn=lambda: {"ram_free_bytes": r04.MIN_RAM_BYTES + 100, "ram_free_gb": 2.5, "gpu": "GTX"},
                get_ollama_procs_fn=lambda: (True, [], None),
                get_all_procs_fn=slow_startup_obs,
                get_ports_fn=lambda: (True, [], None),
                popen_fn=lambda *a, **kw: FakeProc(pid=4242),
                version_fn=lambda: (0, "ollama version is 0.40.19"),
                http_get_fn=capture_http,
                startup_deadline_s=0.04,  # already exceeded by 0.06s startup obs!
            )
            self.assertEqual(seen_deadlines, [])  # readiness saw rem <= 0 immediately, did NOT reset!
            self.assertIn("DEADLINE_EXCEEDED", manifest["primary_error"])

    def test_t27_unexpected_descendant_network_connection(self):
        """Case 6: Descendant PID making a non-loopback connection MUST trigger violation."""
        all_procs = [
            {"ProcessId": 100, "ParentProcessId": 1, "Name": "ollama.exe", "ExecutablePath": r04.EXPECTED_EXE},
            {"ProcessId": 200, "ParentProcessId": 100, "Name": "ollama_llama_server.exe", "ExecutablePath": r"C:\llama.exe"},
        ]
        sockets = [
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 100},
            {"LocalAddress": "192.168.1.10", "LocalPort": 50000, "RemoteAddress": "104.18.1.1", "RemotePort": 443, "State": 5, "OwningProcess": 200},
        ]
        ok, snap = r04.observe_runtime_network_snapshot(
            100,
            phase="readiness_probe_1",
            get_all_procs_fn=lambda: (True, all_procs, None),
            get_ports_fn=lambda: (True, sockets, None),
        )
        self.assertFalse(ok)
        self.assertEqual(snap["tree_pids"], [100, 200])
        self.assertEqual(snap["violations"][0]["type"], "UNEXPECTED_NON_LOOPBACK_CONNECTION")

    def test_t28_periodic_observation_failure_stops_readiness(self):
        """Case 7: Periodic observation failure aborts readiness immediately."""
        proc = FakeProc(poll_seq=[None])
        ready, reason, tl = r04.wait_for_api_ready(
            proc,
            absolute_deadline=time.monotonic() + 10.0,
            observer_cb=lambda phase: (False, "Network inventory query failed"),
        )
        self.assertFalse(ready)
        self.assertEqual(reason, "NETWORK_OBSERVATION_FAILED")
        self.assertEqual(len(tl), 1)

    def test_t29_cleanup_port_8791_conflict(self):
        """Case 8: Port 8791 occupied during cleanup MUST fail cleanup_clean."""
        ports = [{"LocalAddress": "127.0.0.1", "LocalPort": 8791, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 999}]
        clean, data = r04.verify_cleanup(
            stopped_pid=100,
            get_ollama_procs_fn=lambda: (True, [], None),
            get_ports_fn=lambda: (True, ports, None),
        )
        self.assertFalse(clean)
        self.assertEqual(data["port_8791_state"], "BLOCKED")

    def test_t30_cleanup_query_failure(self):
        """Case 9: Query failure during cleanup MUST fail cleanup_clean and final gate."""
        clean, data = r04.verify_cleanup(
            stopped_pid=100,
            get_ollama_procs_fn=lambda: (False, [], "CIM failure"),
            get_ports_fn=lambda: (True, [], None),
        )
        self.assertFalse(clean)
        self.assertFalse(data["proc_query_ok"])

    def test_t31_preflight_failure_returns_blocked(self):
        """Case 10: Preflight failure with 0 runtime starts MUST return BLOCKED and NOT_RUN placeholders."""
        with tempfile.TemporaryDirectory() as td:
            manifest, ev_dir = r04.execute_verification(
                base_dir=pathlib.Path(td),
                run_id="t31_blocked",
                get_ram_gpu_fn=lambda: {"ram_free_bytes": 500_000_000, "ram_free_gb": 0.47, "gpu": "GTX"},
                get_ollama_procs_fn=lambda: (True, [], None),
                get_ports_fn=lambda: (True, [], None),
            )
            self.assertEqual(manifest["final_gate"], "BLOCKED")
            self.assertFalse(manifest["runtime_started"])
            self.assertEqual(json.loads((ev_dir / "READINESS_TIMELINE.json").read_text())["status"], "NOT_RUN")

    def test_t32_evidence_isolation_between_runs(self):
        """Case 11: Each run uses a distinct directory; reusing a run_id raises FileExistsError."""
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            id1, d1 = r04.make_run_evidence_dir(base, run_id="iso_01")
            id2, d2 = r04.make_run_evidence_dir(base, run_id="iso_02")
            self.assertNotEqual(d1, d2)
            with self.assertRaises(FileExistsError):
                r04.make_run_evidence_dir(base, run_id="iso_01")

    def test_t33_slow_response_body_exceeds_absolute_deadline(self):
        """Case 12: Real local loopback socket trickling slow body is cut off at absolute deadline."""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        port = srv.getsockname()[1]

        def trickle():
            try:
                srv.settimeout(2.0)
                c, _ = srv.accept()
                with c:
                    c.settimeout(1.0)
                    try:
                        c.recv(4096)
                    except OSError:
                        pass
                    try:
                        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\n")
                        for _ in range(10):
                            time.sleep(0.06)
                            c.sendall(b"a")
                    except OSError:
                        pass
            finally:
                srv.close()

        th = threading.Thread(target=trickle, daemon=True)
        th.start()
        try:
            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                r04.http_get_json_deadline(
                    f"http://127.0.0.1:{port}/api/version",
                    absolute_deadline=t0 + 0.20,
                    max_probe_timeout_s=5.0,
                )
            elapsed = time.monotonic() - t0
            self.assertGreaterEqual(elapsed, 0.16)
            self.assertLessEqual(elapsed, 0.45)
        finally:
            th.join(timeout=2.0)

    def test_t34_pid_identity_mismatch(self):
        """Case 13: PID missing or ExecutablePath mismatch MUST fail closed."""
        procs_wrong_exe = [{"ProcessId": 100, "ParentProcessId": 1, "Name": "ollama.exe", "ExecutablePath": r"C:\evil\fake.exe"}]
        ok1, _, err1 = r04.get_process_tree_pids(100, procs_wrong_exe, expected_exe=r04.EXPECTED_EXE)
        self.assertFalse(ok1)
        self.assertIn("PID_IDENTITY_MISMATCH", err1)

        ok2, _, err2 = r04.get_process_tree_pids(999, procs_wrong_exe, expected_exe=r04.EXPECTED_EXE)
        self.assertFalse(ok2)
        self.assertIn("PID_IDENTITY_MISMATCH", err2)

    def test_t35_malformed_process_and_network_records(self):
        """Case 14: Malformed process or network records (missing fields, bool-as-int, bad types) fail closed."""
        self.assertFalse(r04.validate_process_records([{"ProcessId": True, "ParentProcessId": 1, "Name": "x"}])[0])
        self.assertFalse(r04.validate_process_records([{"ProcessId": 1, "Name": "x"}])[0])
        self.assertFalse(r04.validate_network_records([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 1}])[0])
        self.assertFalse(r04.validate_network_records([{"LocalAddress": "127.0.0.1", "LocalPort": True, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 1}])[0])


class DetailedResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.records = []
        self._t0 = 0.0

    def startTest(self, test):
        super().startTest(test)
        self._t0 = time.monotonic()

    def _rec(self, test, status, detail="PASS"):
        dur = round(time.monotonic() - self._t0, 4)
        tid = test.id().split(".")[-1]
        self.records.append({
            "test_id": tid,
            "expected": "PASS",
            "actual": detail,
            "duration_s": dur,
            "result": status,
        })

    def addSuccess(self, test):
        super().addSuccess(test)
        self._rec(test, "PASS", "PASS")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._rec(test, "FAIL", str(err[1]))

    def addError(self, test, err):
        super().addError(test, err)
        self._rec(test, "ERROR", str(err[1]))


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestR04OfflineHarness)
    res = DetailedResult()
    suite.run(res)
    out = {
        "total": res.testsRun,
        "passed": sum(1 for r in res.records if r["result"] == "PASS"),
        "failed": len(res.failures),
        "errors": len(res.errors),
        "was_successful": res.wasSuccessful(),
        "real_ollama_starts": 0,
        "tests": res.records,
    }
    print(json.dumps(out, indent=2))
    sys.exit(0 if res.wasSuccessful() else 1)
