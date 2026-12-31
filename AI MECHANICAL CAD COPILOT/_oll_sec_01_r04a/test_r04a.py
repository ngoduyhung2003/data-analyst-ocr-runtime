#!/usr/bin/env python3
"""Offline regression suite for CAD-M1.3-OLL-SEC-01-R04A-OFFLINE (0 real Ollama starts).

Preserves all 35 R04 tests (T01-T35) and adds 14 targeted ERR-06..ERR-11 tests (T36-T49)
including full end-to-end mocked execution runs.
"""
import json
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r04a")
sys.path.insert(0, str(BASE))

import run_oll_sec_01_r04a as r04a


class FakeGracefulProc:
    def __init__(self, pid=100, *, poll_seq=None, timeout_on_wait=False, stderr_file=None, log_cloud=True):
        self.pid = pid
        self.poll_seq = list(poll_seq or [None])
        self.returncode = None
        self.timeout_on_wait = timeout_on_wait
        self.signals_received = []
        self.terminate_called = False
        self.kill_called = False
        if stderr_file is not None and log_cloud:
            stderr_file.write(
                b'time=2026-12-03T16:50:00+07:00 level=INFO msg="Ollama cloud disabled: true"\n'
                b'time=2026-12-03T16:50:00+07:00 level=INFO msg="Listening on 127.0.0.1:11434 (version 0.40.20)"\n'
            )
            stderr_file.flush()

    def poll(self):
        if len(self.poll_seq) > 1:
            self.returncode = self.poll_seq.pop(0)
        else:
            self.returncode = self.poll_seq[0]
        return self.returncode

    def send_signal(self, sig):
        self.signals_received.append(sig)
        if not self.timeout_on_wait:
            self.poll_seq = [0]
            self.returncode = 0

    def wait(self, timeout=None):
        if self.timeout_on_wait:
            raise subprocess.TimeoutExpired(cmd="ollama", timeout=timeout)
        self.returncode = 0
        return 0

    def terminate(self):
        self.terminate_called = True
        raise AssertionError("terminate() MUST NOT be called on Windows (ERR-06)")

    def kill(self):
        self.kill_called = True
        raise AssertionError("kill() MUST NOT be called (ERR-06)")


VALID_GPU = {"ram_free_bytes": r04a.MIN_RAM_BYTES + 1024, "ram_free_gb": 2.5, "gpu": "NVIDIA GeForce GTX 1650, 4096 MiB, 3937 MiB, 0 MiB", "gpu_rc": 0}
ROOT_PROC = {"ProcessId": 100, "ParentProcessId": 1, "Name": "ollama.exe", "ExecutablePath": r04a.EXPECTED_EXE, "CreationDate": "2026-12-03T09:50:00Z"}
HELPER_PROC = {"ProcessId": 200, "ParentProcessId": 100, "Name": "helper.exe", "ExecutablePath": r"C:\tools\helper.exe", "CreationDate": "2026-12-03T09:50:01Z"}
LOOPBACK_11434 = {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 100}


class TestR04aOfflineHarness(unittest.TestCase):
    # --- Preserved T01-T16 (Supervisor 16 port classifier groups) ---
    def test_t01_empty_socket_inventory(self):
        self.assertEqual(r04a.classify_port_11434_state([], query_ok=True), "READY")

    def test_t02_time_wait_only_pid_0(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11, "OwningProcess": 0}], query_ok=True), "READY")

    def test_t03_ipv4_listener(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 1234}], query_ok=True), "BLOCKED")

    def test_t04_ipv6_listener(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "::1", "LocalPort": 11434, "State": 2, "OwningProcess": 1234}], query_ok=True), "BLOCKED")

    def test_t05_time_wait_plus_listener(self):
        ports = [
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11, "OwningProcess": 0},
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 5678},
        ]
        self.assertEqual(r04a.classify_port_11434_state(ports, query_ok=True), "BLOCKED")

    def test_t06_unexpected_established(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 5, "OwningProcess": 5678}], query_ok=True), "BLOCKED")

    def test_t07_unknown_or_malformed_state(self):
        for bad in (
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": "Listen", "OwningProcess": 0}],
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 99, "OwningProcess": 0}],
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": None, "OwningProcess": 0}],
        ):
            self.assertEqual(r04a.classify_port_11434_state(bad, query_ok=True), "BLOCKED")

    def test_t08_query_failure(self):
        self.assertEqual(r04a.classify_port_11434_state([], query_ok=False), "BLOCKED")

    def test_t09_bound_socket(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 1, "OwningProcess": 999}], query_ok=True), "BLOCKED")

    def test_t10_time_wait_after_cleanup(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "::1", "LocalPort": 11434, "State": 11, "OwningProcess": 0}], query_ok=True), "READY")

    def test_t11_missing_local_port(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "State": 11, "OwningProcess": 0}], query_ok=True), "BLOCKED")

    def test_t12_string_local_port(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": "11434", "State": 11, "OwningProcess": 0}], query_ok=True), "BLOCKED")

    def test_t13_empty_socket_dict(self):
        self.assertEqual(r04a.classify_port_11434_state([{}], query_ok=True), "BLOCKED")

    def test_t14_top_level_empty_dict(self):
        self.assertEqual(r04a.classify_port_11434_state({}, query_ok=True), "BLOCKED")

    def test_t15_top_level_empty_string(self):
        self.assertEqual(r04a.classify_port_11434_state("", query_ok=True), "BLOCKED")

    def test_t16_missing_owning_process(self):
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11}], query_ok=True), "BLOCKED")

    # --- Preserved T17-T35 ---
    def test_t17_ps_query_failure_invalid_json_empty_stdout(self):
        with patch.object(r04a, "run_ps", return_value=(1, "", "ps error", None)):
            self.assertFalse(r04a.get_ports()[0])
        with patch.object(r04a, "run_ps", return_value=(0, "", "", None)):
            self.assertFalse(r04a.get_ports()[0])
        with patch.object(r04a, "run_ps", return_value=(0, "{bad", "", None)):
            self.assertFalse(r04a.get_ollama_procs()[0])

    def test_t18_delayed_api_readiness(self):
        proc = FakeGracefulProc(poll_seq=[None])
        calls = {"n": 0}
        def fake_get(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("t1")
            return 200, {"version": "0.40.20"}
        with patch.object(r04a.time, "sleep"):
            ready, reason, tl = r04a.wait_for_api_ready(proc, absolute_deadline=time.monotonic() + 20.0, max_probes=6, min_interval_s=0.01, http_get_fn=fake_get)
        self.assertTrue(ready)
        self.assertEqual(reason, "API_READY")
        self.assertEqual(len(tl), 2)

    def test_t19_readiness_probe_limit(self):
        proc = FakeGracefulProc(poll_seq=[None])
        def always_to(*args, **kwargs):
            raise TimeoutError("t")
        with patch.object(r04a.time, "sleep"):
            ready, reason, tl = r04a.wait_for_api_ready(proc, absolute_deadline=time.monotonic() + 20.0, max_probes=2, min_interval_s=0.01, http_get_fn=always_to)
        self.assertFalse(ready)
        self.assertEqual(reason, "PROBE_LIMIT_EXCEEDED")

    def test_t20_unexpected_process_exit(self):
        proc = FakeGracefulProc(poll_seq=[1])
        ready, reason, _ = r04a.wait_for_api_ready(proc, absolute_deadline=time.monotonic() + 10.0)
        self.assertFalse(ready)
        self.assertEqual(reason, "PROCESS_EXITED")

    def test_t21_final_gate_strictness(self):
        base = {k: True for k in r04a.MANDATORY_GATE_KEYS}
        self.assertEqual(r04a.determine_final_gate(preflight_ok=True, runtime_started=True, gates=base, primary_error=None, cleanup_error=None), "PASS_LIVE_APP_SCOPE")
        self.assertEqual(r04a.determine_final_gate(preflight_ok=True, runtime_started=True, gates=dict(base, cleanup_clean=False), primary_error=None, cleanup_error=None), "FAIL")
        self.assertEqual(r04a.determine_final_gate(preflight_ok=True, runtime_started=True, gates=base, primary_error="timeout", cleanup_error=None), "PARTIAL")

    def test_t22_rc0_stderr_query_failure_stdout_empty_list(self):
        with patch.object(r04a, "run_ps", return_value=(0, "[]", "Access denied", None)):
            ok, _, err = r04a.get_ports()
        self.assertFalse(ok)
        self.assertIn("stderr", err)

    def test_t23_network_query_failure_not_empty_inventory(self):
        ok, snap = r04a.observe_runtime_network_snapshot(
            100, phase="startup",
            get_all_procs_fn=lambda timeout=15.0: (True, [ROOT_PROC], None),
            get_ports_fn=lambda timeout=15.0: (False, [], "PowerShell timeout"),
        )
        self.assertFalse(ok)
        self.assertIn("Network inventory query failed", snap["error"])

    def test_t24_wildcard_listener_on_non_11434_port(self):
        for addr in ("0.0.0.0", "::"):
            sockets = [LOOPBACK_11434, {"LocalAddress": addr, "LocalPort": 54321, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 100}]
            ok, violations = r04a.validate_runtime_network(sockets, {100}, root_pid=100)
            self.assertFalse(ok)
            self.assertEqual(violations[0]["type"], "NON_LOOPBACK_OR_WILDCARD_LISTENER")

    def test_t25_http_success_after_absolute_deadline_rejected(self):
        proc = FakeGracefulProc(poll_seq=[None])
        dead = time.monotonic() + 0.05
        def slow_200(*args, **kwargs):
            time.sleep(0.08)
            return 200, {"version": "0.40.20"}
        ready, reason, tl = r04a.wait_for_api_ready(proc, absolute_deadline=dead, max_probes=3, http_get_fn=slow_200)
        self.assertFalse(ready)
        self.assertEqual(reason, "DEADLINE_EXCEEDED")

    def test_t26_deadline_not_reset_between_startup_and_readiness(self):
        seen = []
        with tempfile.TemporaryDirectory() as td:
            phase = {"started": False}
            def fake_procs(timeout=15.0):
                if phase["started"]:
                    time.sleep(0.06)
                    return True, [ROOT_PROC], None
                return True, [], None
            def fake_popen(*a, **kw):
                phase["started"] = True
                return FakeGracefulProc(pid=100, stderr_file=kw.get("stderr"))
            manifest, _ = r04a.execute_verification(
                base_dir=pathlib.Path(td), run_id="t26",
                get_ram_gpu_fn=lambda: dict(VALID_GPU),
                get_all_procs_fn=fake_procs,
                get_ports_fn=lambda timeout=15.0: (True, [], None),
                popen_fn=fake_popen,
                version_fn=lambda: (0, "ollama version is 0.40.20"),
                http_get_fn=lambda *a, **kw: (seen.append(1), (200, {"version": "0.40.20"}))[1],
                startup_deadline_s=0.04,
            )
            self.assertEqual(seen, [])
            self.assertIn("DEADLINE_EXCEEDED", manifest["primary_error"])

    def test_t27_unexpected_descendant_network_connection(self):
        sockets = [LOOPBACK_11434, {"LocalAddress": "192.168.1.10", "LocalPort": 50000, "RemoteAddress": "104.18.1.1", "RemotePort": 443, "State": 5, "OwningProcess": 200}]
        ok, snap = r04a.observe_runtime_network_snapshot(
            100, phase="readiness_probe_1",
            get_all_procs_fn=lambda timeout=15.0: (True, [ROOT_PROC, HELPER_PROC], None),
            get_ports_fn=lambda timeout=15.0: (True, sockets, None),
        )
        self.assertFalse(ok)
        self.assertEqual(snap["violations"][0]["type"], "UNEXPECTED_NON_LOOPBACK_CONNECTION")

    def test_t28_periodic_observation_failure_stops_readiness(self):
        proc = FakeGracefulProc(poll_seq=[None])
        ready, reason, _ = r04a.wait_for_api_ready(proc, absolute_deadline=time.monotonic() + 10.0, observer_cb=lambda p: (False, "Network query failed"))
        self.assertFalse(ready)
        self.assertEqual(reason, "NETWORK_OBSERVATION_FAILED")

    def test_t29_cleanup_port_8791_conflict(self):
        ports = [{"LocalAddress": "127.0.0.1", "LocalPort": 8791, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 999}]
        clean, data = r04a.verify_cleanup(stopped_pid=100, get_all_procs_fn=lambda timeout=10.0: (True, [], None), get_ports_fn=lambda timeout=10.0: (True, ports, None))
        self.assertFalse(clean)
        self.assertEqual(data["port_8791_state"], "BLOCKED")

    def test_t30_cleanup_query_failure(self):
        clean, data = r04a.verify_cleanup(stopped_pid=100, get_all_procs_fn=lambda timeout=10.0: (False, [], "CIM failure"), get_ports_fn=lambda timeout=10.0: (True, [], None))
        self.assertFalse(clean)
        self.assertFalse(data["proc_query_ok"])

    def test_t31_preflight_failure_returns_blocked(self):
        with tempfile.TemporaryDirectory() as td:
            manifest, ev_dir = r04a.execute_verification(
                base_dir=pathlib.Path(td), run_id="t31",
                get_ram_gpu_fn=lambda: {"ram_free_bytes": 500_000_000, "ram_free_gb": 0.47, "gpu": VALID_GPU["gpu"], "gpu_rc": 0},
                get_all_procs_fn=lambda timeout=15.0: (True, [], None),
                get_ports_fn=lambda timeout=15.0: (True, [], None),
            )
            self.assertEqual(manifest["final_gate"], "BLOCKED")
            self.assertFalse(manifest["runtime_started"])
            self.assertEqual(json.loads((ev_dir / "READINESS_TIMELINE.json").read_text())["status"], "NOT_RUN")

    def test_t32_evidence_isolation_between_runs(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            _, d1 = r04a.make_run_evidence_dir(base, run_id="iso_01")
            _, d2 = r04a.make_run_evidence_dir(base, run_id="iso_02")
            self.assertNotEqual(d1, d2)
            with self.assertRaises(FileExistsError):
                r04a.make_run_evidence_dir(base, run_id="iso_01")

    def test_t33_slow_response_body_exceeds_absolute_deadline(self):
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
                r04a.http_get_json_deadline(f"http://127.0.0.1:{port}/api/version", absolute_deadline=t0 + 0.20, max_probe_timeout_s=5.0)
            el = time.monotonic() - t0
            self.assertGreaterEqual(el, 0.16)
            self.assertLessEqual(el, 0.45)
        finally:
            th.join(timeout=2.0)

    def test_t34_pid_identity_mismatch(self):
        wrong = [{"ProcessId": 100, "ParentProcessId": 1, "Name": "ollama.exe", "ExecutablePath": r"C:\evil\fake.exe", "CreationDate": "2026-12-03T09:50:00Z"}]
        ok1, _, err1 = r04a.get_process_tree_identities(100, wrong, expected_exe=r04a.EXPECTED_EXE)
        self.assertFalse(ok1)
        self.assertIn("PID_IDENTITY_MISMATCH", err1)

    def test_t35_malformed_process_and_network_records(self):
        self.assertFalse(r04a.validate_process_records([{"ProcessId": True, "ParentProcessId": 1, "Name": "x"}])[0])
        self.assertFalse(r04a.validate_network_records([{"LocalAddress": "127.0.0.1", "LocalPort": True, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 1}])[0])

    # --- R04a NEW TARGETED TESTS T36-T49 (ERR-06..ERR-11 + Full Mocked E2E) ---
    def test_t36_windows_graceful_shutdown_no_terminate_or_kill(self):
        """ERR-06: graceful_shutdown_process sends CTRL_BREAK_EVENT and NEVER calls terminate()/kill()."""
        proc = FakeGracefulProc(pid=100)
        ok, err = r04a.graceful_shutdown_process(proc, timeout_s=2.0)
        self.assertTrue(ok)
        self.assertIsNone(err)
        self.assertEqual(proc.signals_received, [signal.CTRL_BREAK_EVENT])
        self.assertFalse(proc.terminate_called)
        self.assertFalse(proc.kill_called)

    def test_t37_graceful_shutdown_timeout_no_force_kill(self):
        """ERR-06: graceful shutdown timeout fails cleanup cleanly without escalating to terminate()/kill()."""
        proc = FakeGracefulProc(pid=100, timeout_on_wait=True)
        ok, err = r04a.graceful_shutdown_process(proc, timeout_s=0.05)
        self.assertFalse(ok)
        self.assertIn("timed out", err)
        self.assertFalse(proc.terminate_called)
        self.assertFalse(proc.kill_called)

    def test_t38_descendant_helper_lingers_after_root_stops(self):
        """ERR-07: helper.exe PID 200 still alive after root PID 100 stops MUST fail cleanup."""
        observed = {100: ROOT_PROC, 200: HELPER_PROC}
        clean, data = r04a.verify_cleanup(
            stopped_pid=100,
            observed_identities=observed,
            get_all_procs_fn=lambda timeout=10.0: (True, [HELPER_PROC], None),
            get_ports_fn=lambda timeout=10.0: (True, [], None),
        )
        self.assertFalse(clean)
        self.assertEqual(len(data["lingering_observed_descendants"]), 1)
        self.assertEqual(data["lingering_observed_descendants"][0]["ProcessId"], 200)

    def test_t39_pid_reuse_identity_mismatch_detected(self):
        """ERR-09: PID 200 changing CreationDate between observations triggers PID_REUSE_OR_IDENTITY_MISMATCH."""
        observed = {100: ROOT_PROC, 200: HELPER_PROC}
        reused = dict(HELPER_PROC, CreationDate="2026-12-03T09:59:59Z")
        ok, _, err = r04a.get_process_tree_identities(100, [ROOT_PROC, reused], observed_identities=observed)
        self.assertFalse(ok)
        self.assertIn("PID_REUSE_OR_IDENTITY_MISMATCH", err)

    def test_t40_runtime_not_started_with_all_gates_true_cannot_pass(self):
        """ERR-08: runtime_started=False with all gates True MUST NOT return PASS_LIVE_APP_SCOPE."""
        all_true = {k: True for k in r04a.MANDATORY_GATE_KEYS}
        gate = r04a.determine_final_gate(preflight_ok=True, runtime_started=False, gates=all_true, primary_error=None, cleanup_error=None)
        self.assertEqual(gate, "FAIL")

    def test_t41_missing_empty_and_wrong_type_gates_fail(self):
        """ERR-08: Missing gate keys, empty dict {}, or non-bool values (1/'true') MUST return FAIL."""
        self.assertEqual(r04a.determine_final_gate(preflight_ok=True, runtime_started=True, gates={}, primary_error=None, cleanup_error=None), "FAIL")
        partial_keys = {k: True for k in r04a.MANDATORY_GATE_KEYS[:-1]}
        self.assertEqual(r04a.determine_final_gate(preflight_ok=True, runtime_started=True, gates=partial_keys, primary_error=None, cleanup_error=None), "FAIL")
        wrong_type = {k: (1 if k == "api_ready" else True) for k in r04a.MANDATORY_GATE_KEYS}
        self.assertEqual(r04a.determine_final_gate(preflight_ok=True, runtime_started=True, gates=wrong_type, primary_error=None, cleanup_error=None), "FAIL")

    def test_t42_tcp_state_99_on_loopback_rejected(self):
        """ERR-09: TCP State=99 MUST be rejected even when LocalAddress and RemoteAddress are both 127.0.0.1."""
        bad_sock = [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "RemoteAddress": "127.0.0.1", "RemotePort": 50000, "State": 99, "OwningProcess": 100}]
        self.assertFalse(r04a.validate_network_records(bad_sock)[0])
        ok, viols = r04a.validate_runtime_network(bad_sock, {100}, root_pid=100)
        self.assertFalse(ok)
        self.assertEqual(viols[0]["type"], "MALFORMED_SOCKET_INVENTORY")

    def test_t43_duplicate_pid_and_parent_cycle_rejected(self):
        """ERR-09: Duplicate PIDs and parent cycles in process inventory MUST fail closed."""
        dup = [ROOT_PROC, dict(ROOT_PROC)]
        ok1, err1 = r04a.validate_process_records(dup)
        self.assertFalse(ok1)
        self.assertIn("DUPLICATE_PID", err1)

        cyc_a = {"ProcessId": 10, "ParentProcessId": 20, "Name": "a.exe", "ExecutablePath": r"C:\a.exe", "CreationDate": "2026-12-03T09:50:00Z"}
        cyc_b = {"ProcessId": 20, "ParentProcessId": 10, "Name": "b.exe", "ExecutablePath": r"C:\b.exe", "CreationDate": "2026-12-03T09:50:00Z"}
        ok2, _, err2 = r04a.get_process_tree_identities(100, [ROOT_PROC, cyc_a, cyc_b])
        self.assertFalse(ok2)
        self.assertIn("cycle", err2)

    def test_t44_network_observer_respects_and_fails_on_deadline(self):
        """ERR-10: Observer passes remaining budget to queries and fails when deadline exceeded."""
        seen_timeouts = []
        def slow_procs(timeout=15.0):
            seen_timeouts.append(timeout)
            time.sleep(0.06)
            return True, [ROOT_PROC], None
        dead = time.monotonic() + 0.04
        ok, snap = r04a.observe_runtime_network_snapshot(
            100, phase="startup", absolute_deadline=dead,
            get_all_procs_fn=slow_procs,
            get_ports_fn=lambda timeout=15.0: (True, [], None),
        )
        self.assertFalse(ok)
        self.assertIn("DEADLINE_EXCEEDED", snap["error"])
        self.assertLessEqual(seen_timeouts[0], 0.05)

    def test_t45_gpu_query_failure_rejected(self):
        """ERR-11: GPU error text or nonzero gpu_rc MUST fail validation and block preflight."""
        self.assertFalse(r04a.validate_gpu_info("NVIDIA-SMI has failed because it couldn't communicate", gpu_rc=9)[0])
        self.assertFalse(r04a.validate_gpu_info("nvidia-smi : The term is not recognized", gpu_rc=0)[0])
        with tempfile.TemporaryDirectory() as td:
            manifest, _ = r04a.execute_verification(
                base_dir=pathlib.Path(td), run_id="t45_gpu_fail",
                get_ram_gpu_fn=lambda: {"ram_free_bytes": r04a.MIN_RAM_BYTES + 100, "ram_free_gb": 2.5, "gpu": "NVIDIA-SMI has failed", "gpu_rc": 1},
                get_all_procs_fn=lambda timeout=15.0: (True, [], None),
                get_ports_fn=lambda timeout=15.0: (True, [], None),
            )
            self.assertEqual(manifest["final_gate"], "BLOCKED")
            self.assertIn("GPU_QUERY_FAILED", manifest["primary_error"])

    def test_t46_model_missing_digest_or_size_rejected(self):
        """ERR-11: qwen3:1.7b missing digest or invalid size MUST fail validate_model_metadata."""
        self.assertFalse(r04a.validate_model_metadata({"name": "qwen3:1.7b", "size": 123456})[0])
        self.assertFalse(r04a.validate_model_metadata({"name": "qwen3:1.7b", "digest": "sha256:abcdef012345", "size": 0})[0])
        self.assertTrue(r04a.validate_model_metadata({"name": "qwen3:1.7b", "digest": "sha256:abcdef012345", "size": 1359293444})[0])

    def _run_mocked_e2e(self, *, linger_helper=False, good_model_meta=True):
        with tempfile.TemporaryDirectory() as td:
            state = {"live": False, "stopped": False, "creationflags": None, "proc": None}
            def fake_procs(timeout=15.0):
                if not state["live"]:
                    return True, [], None
                if state["stopped"]:
                    return True, ([HELPER_PROC] if linger_helper else []), None
                return True, [ROOT_PROC, HELPER_PROC], None
            def fake_ports(timeout=15.0):
                if state["live"] and not state["stopped"]:
                    return True, [LOOPBACK_11434], None
                return True, [], None
            def fake_popen(cmd, **kw):
                state["creationflags"] = kw.get("creationflags")
                state["live"] = True
                p = FakeGracefulProc(pid=100, stderr_file=kw.get("stderr"), log_cloud=True)
                state["proc"] = p
                return p
            def fake_shutdown(proc, *, timeout_s=10.0):
                ok, err = r04a.graceful_shutdown_process(proc, timeout_s=timeout_s)
                state["stopped"] = True
                return ok, err
            def fake_http(url, *, absolute_deadline, max_probe_timeout_s=5.0):
                if url.endswith("/api/version"):
                    return 200, {"version": "0.40.20"}
                if url.endswith("/api/tags"):
                    model = {"name": "qwen3:1.7b", "digest": "sha256:abcdef0123456789", "size": 1359293444} if good_model_meta else {"name": "qwen3:1.7b"}
                    return 200, {"models": [model]}
                if url.endswith("/api/ps"):
                    return 200, {"models": []}
                raise AssertionError(f"Unexpected URL {url}")

            manifest, ev_dir = r04a.execute_verification(
                base_dir=pathlib.Path(td),
                run_id="e2e_run",
                get_ram_gpu_fn=lambda: dict(VALID_GPU),
                get_all_procs_fn=fake_procs,
                get_ports_fn=fake_ports,
                popen_fn=fake_popen,
                version_fn=lambda: (0, "ollama version is 0.40.20"),
                http_get_fn=fake_http,
                shutdown_fn=fake_shutdown,
            )
            zip_meta = r04a.package_runtime_evidence_zip(ev_dir, pathlib.Path(td) / "e2e_ev.zip")
            cleanup_json = json.loads((ev_dir / "CLEANUP_EVIDENCE.json").read_text(encoding="utf-8"))
            return manifest, state, cleanup_json, zip_meta

    def test_t47_full_mocked_e2e_success(self):
        """Full mocked E2E: PASS_LIVE_APP_SCOPE, CREATE_NEW_PROCESS_GROUP, CTRL_BREAK_EVENT, verified evidence ZIP."""
        manifest, state, cleanup_json, zip_meta = self._run_mocked_e2e(linger_helper=False, good_model_meta=True)
        self.assertEqual(manifest["final_gate"], "PASS_LIVE_APP_SCOPE")
        self.assertEqual(state["creationflags"], subprocess.CREATE_NEW_PROCESS_GROUP)
        self.assertEqual(state["proc"].signals_received, [signal.CTRL_BREAK_EVENT])
        self.assertTrue(cleanup_json["cleanup_clean"])
        self.assertGreaterEqual(zip_meta["file_count"], 10)

    def test_t48_full_mocked_e2e_lingering_descendant_fails(self):
        """Full mocked E2E: lingering helper.exe PID 200 after root exits MUST result in FAIL."""
        manifest, _, cleanup_json, _ = self._run_mocked_e2e(linger_helper=True, good_model_meta=True)
        self.assertEqual(manifest["final_gate"], "FAIL")
        self.assertFalse(cleanup_json["cleanup_clean"])
        self.assertEqual(cleanup_json["lingering_observed_descendants"][0]["ProcessId"], 200)

    def test_t49_full_mocked_e2e_missing_model_metadata_cannot_pass(self):
        """Full mocked E2E: missing digest/size on qwen3:1.7b MUST NOT pass."""
        manifest, _, _, _ = self._run_mocked_e2e(linger_helper=False, good_model_meta=False)
        self.assertFalse(manifest["acceptance_gates"]["model_inventory_verified"])
        self.assertNotEqual(manifest["final_gate"], "PASS_LIVE_APP_SCOPE")
        self.assertIn("MODEL_METADATA_INVALID", manifest["primary_error"])

    def test_t50_bound_state_100_target_vs_unrelated(self):
        """Bound (State=100) on 11434/8791 (IPv4/IPv6) is BLOCKED; on unrelated port is READY; State=99 & query failure remain BLOCKED."""
        for addr in ("127.0.0.1", "::1"):
            self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": addr, "LocalPort": 11434, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 100, "OwningProcess": 999}], query_ok=True), "BLOCKED")
            self.assertEqual(r04a.classify_port_8791_state([{"LocalAddress": addr, "LocalPort": 8791, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 100, "OwningProcess": 999}], query_ok=True), "BLOCKED")
        unrelated = [{"LocalAddress": "0.0.0.0", "LocalPort": 50000, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 100, "OwningProcess": 999}]
        self.assertEqual(r04a.classify_port_11434_state(unrelated, query_ok=True), "READY")
        self.assertEqual(r04a.classify_port_8791_state(unrelated, query_ok=True), "READY")
        self.assertEqual(r04a.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 99, "OwningProcess": 999}], query_ok=True), "BLOCKED")
        self.assertEqual(r04a.classify_port_11434_state([], query_ok=False), "BLOCKED")


class DetailedResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.records = []
        self._t0 = 0.0

    def startTest(self, test):
        super().startTest(test)
        self._t0 = time.monotonic()

    def _rec(self, test, status, detail="PASS"):
        self.records.append({
            "test_id": test.id().split(".")[-1],
            "expected": "PASS",
            "actual": detail,
            "duration_s": round(time.monotonic() - self._t0, 4),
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
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestR04aOfflineHarness)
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
