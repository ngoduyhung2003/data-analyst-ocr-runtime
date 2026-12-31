#!/usr/bin/env python3
"""Offline regression suite for CAD-M1.3-OLL-SEC-01-RUNTIME-R03 (no Ollama started)."""
import difflib
import hashlib
import io
import json
import pathlib
import sys
import unittest
import urllib.error
from unittest.mock import patch

BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r03")
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(BASE))

import run_oll_sec_01_r03 as r03


class FakeProc:
    def __init__(self, poll_seq=None):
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


class TestR03Hardening(unittest.TestCase):
    # Original T01-T10
    def test_t01_empty_socket_inventory(self):
        self.assertEqual(r03.classify_port_11434_state([], query_ok=True), "READY")

    def test_t02_time_wait_only_pid_0(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11, "OwningProcess": 0}], query_ok=True), "READY")

    def test_t03_ipv4_listener(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 1234}], query_ok=True), "BLOCKED")

    def test_t04_ipv6_listener(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "::1", "LocalPort": 11434, "State": 2, "OwningProcess": 1234}], query_ok=True), "BLOCKED")

    def test_t05_time_wait_plus_listener(self):
        ports = [
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11, "OwningProcess": 0},
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 5678},
        ]
        self.assertEqual(r03.classify_port_11434_state(ports, query_ok=True), "BLOCKED")

    def test_t06_unexpected_established(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 5, "OwningProcess": 5678}], query_ok=True), "BLOCKED")

    def test_t07_unknown_or_malformed_state(self):
        for bad in (
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": "Listen", "OwningProcess": 0}],
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 99, "OwningProcess": 0}],
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": None, "OwningProcess": 0}],
        ):
            self.assertEqual(r03.classify_port_11434_state(bad, query_ok=True), "BLOCKED")

    def test_t08_query_failure(self):
        self.assertEqual(r03.classify_port_11434_state([], query_ok=False), "BLOCKED")

    def test_t09_bound_socket(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 1, "OwningProcess": 999}], query_ok=True), "BLOCKED")

    def test_t10_time_wait_after_cleanup(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "::1", "LocalPort": 11434, "State": 11, "OwningProcess": 0}], query_ok=True), "READY")

    # Supervisor T11-T16
    def test_t11_missing_local_port(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "State": 11, "OwningProcess": 0}], query_ok=True), "BLOCKED")

    def test_t12_string_local_port(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": "11434", "State": 11, "OwningProcess": 0}], query_ok=True), "BLOCKED")

    def test_t13_empty_socket_dict(self):
        self.assertEqual(r03.classify_port_11434_state([{}], query_ok=True), "BLOCKED")

    def test_t14_top_level_empty_dict(self):
        self.assertEqual(r03.classify_port_11434_state({}, query_ok=True), "BLOCKED")

    def test_t15_top_level_empty_string(self):
        self.assertEqual(r03.classify_port_11434_state("", query_ok=True), "BLOCKED")

    def test_t16_missing_owning_process(self):
        self.assertEqual(r03.classify_port_11434_state([{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11}], query_ok=True), "BLOCKED")

    # Extended hardening tests
    def test_t17_ps_query_failure_invalid_json_empty_stdout(self):
        with patch.object(r03, "run_ps", return_value=(1, "", "ps error", None)):
            ok, _, _ = r03.get_ports()
            self.assertFalse(ok)
        with patch.object(r03, "run_ps", return_value=(0, "", "", None)):
            ok, _, _ = r03.get_ports()
            self.assertFalse(ok)
        with patch.object(r03, "run_ps", return_value=(0, "{bad", "", None)):
            ok, _, _ = r03.get_ollama_procs()
            self.assertFalse(ok)

    def test_t18_delayed_api_readiness(self):
        proc = FakeProc([None])
        with patch.object(r03, "http_get_json", side_effect=[TimeoutError("t1"), (200, {"version": "0.40.19"})]), patch.object(r03.time, "sleep"):
            ready, reason, tl = r03.wait_for_api_ready(proc, total_deadline_s=20, max_probes=6, min_interval_s=0.01)
        self.assertTrue(ready)
        self.assertEqual(reason, "API_READY")
        self.assertEqual(len(tl), 2)

    def test_t19_readiness_deadline_and_probe_limit(self):
        proc = FakeProc([None])
        with patch.object(r03, "http_get_json", side_effect=TimeoutError("t")), patch.object(r03.time, "sleep"):
            ready, reason, tl = r03.wait_for_api_ready(proc, total_deadline_s=5, max_probes=2, min_interval_s=0.01)
        self.assertFalse(ready)
        self.assertEqual(reason, "PROBE_LIMIT_EXCEEDED")
        self.assertEqual(len(tl), 2)

    def test_t20_unexpected_process_exit(self):
        proc = FakeProc([1])
        ready, reason, _ = r03.wait_for_api_ready(proc)
        self.assertFalse(ready)
        self.assertEqual(reason, "PROCESS_EXITED")

    def test_t21_gates_fail_closed_on_cloud_network_cleanup_http_error(self):
        _, g1 = r03.evaluate_acceptance_gates(preflight_ok=True, cloud_disabled_verified=False, loopback_verified=True, api_ready=True, model_inventory_verified=True, network_ok=True, cleanup_clean=True, primary_error=None)
        self.assertEqual(g1, "PARTIAL")
        _, g2 = r03.evaluate_acceptance_gates(preflight_ok=True, cloud_disabled_verified=True, loopback_verified=True, api_ready=True, model_inventory_verified=True, network_ok=False, cleanup_clean=True, primary_error=None)
        self.assertEqual(g2, "PARTIAL")
        _, g3 = r03.evaluate_acceptance_gates(preflight_ok=True, cloud_disabled_verified=True, loopback_verified=True, api_ready=True, model_inventory_verified=True, network_ok=True, cleanup_clean=False, primary_error=None)
        self.assertEqual(g3, "PARTIAL")
        _, g4 = r03.evaluate_acceptance_gates(preflight_ok=True, cloud_disabled_verified=True, loopback_verified=True, api_ready=True, model_inventory_verified=True, network_ok=True, cleanup_clean=True, primary_error="HTTPError: 500")
        self.assertEqual(g4, "PARTIAL")


if __name__ == "__main__":
    old_p = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r02\run_oll_sec_01_r02.py")
    new_p = BASE / "run_oll_sec_01_r03.py"
    (EV / "SCRIPT_BEFORE_SHA256.txt").write_text(f"{hashlib.sha256(old_p.read_bytes()).hexdigest()}  {old_p}\n", encoding="utf-8", newline="\n")
    (EV / "SCRIPT_AFTER_SHA256.txt").write_text(f"{hashlib.sha256(new_p.read_bytes()).hexdigest()}  {new_p}\n", encoding="utf-8", newline="\n")
    (EV / "R03_DIFF.diff").write_text("".join(difflib.unified_diff(
        old_p.read_text(encoding="utf-8").splitlines(keepends=True),
        new_p.read_text(encoding="utf-8").splitlines(keepends=True),
        fromfile="run_oll_sec_01_r02.py",
        tofile="run_oll_sec_01_r03.py",
    )), encoding="utf-8", newline="\n")
    (EV / "ERROR_REGISTRY_ENTRIES.json").write_text(json.dumps([
        {"id": "OLL-SEC-ERR-02", "summary": "Readiness probe loop with 60s monotonic deadline and max 6 GET /api/version probes"},
        {"id": "OLL-SEC-ERR-03", "summary": "Fail-closed port classifier validating top-level list and full socket schema"},
        {"id": "OLL-SEC-ERR-04", "summary": "Query failure separation for PowerShell timeout, nonzero exit, empty stdout, invalid JSON"},
        {"id": "OLL-SEC-ERR-05", "summary": "Guaranteed try/finally evidence finalization and strict all-gates PASS_LIVE_APP_SCOPE"},
    ], indent=2), encoding="utf-8", newline="\n")

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestR03Hardening)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    (EV / "REGRESSION_RESULTS.json").write_text(json.dumps({
        "tests_run": res.testsRun,
        "failures": len(res.failures),
        "errors": len(res.errors),
        "was_successful": res.wasSuccessful(),
    }, indent=2), encoding="utf-8", newline="\n")
    sys.exit(0 if res.wasSuccessful() else 1)
