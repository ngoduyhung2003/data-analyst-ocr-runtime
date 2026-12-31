#!/usr/bin/env python3
"""Synthetic regression tests T01-T10 for port 11434 state classification (no Ollama started)."""
import difflib
import hashlib
import json
import pathlib
import sys
import unittest

BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01_r02")
EV = BASE / "evidence"
EV.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(BASE))

from run_oll_sec_01_r02 import classify_port_11434_state


class TestPortStateClassification(unittest.TestCase):
    def test_t01_empty_socket_inventory(self):
        self.assertEqual(classify_port_11434_state([], query_ok=True), "READY")

    def test_t02_time_wait_only_pid_0(self):
        ports = [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11, "OwningProcess": 0}]
        self.assertEqual(classify_port_11434_state(ports, query_ok=True), "READY")

    def test_t03_ipv4_listener(self):
        ports = [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 1234}]
        self.assertEqual(classify_port_11434_state(ports, query_ok=True), "BLOCKED")

    def test_t04_ipv6_listener(self):
        ports = [{"LocalAddress": "::1", "LocalPort": 11434, "State": 2, "OwningProcess": 1234}]
        self.assertEqual(classify_port_11434_state(ports, query_ok=True), "BLOCKED")

    def test_t05_time_wait_plus_listener(self):
        ports = [
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 11, "OwningProcess": 0},
            {"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 2, "OwningProcess": 5678},
        ]
        self.assertEqual(classify_port_11434_state(ports, query_ok=True), "BLOCKED")

    def test_t06_unexpected_established_connection(self):
        ports = [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 5, "OwningProcess": 5678}]
        self.assertEqual(classify_port_11434_state(ports, query_ok=True), "BLOCKED")

    def test_t07_unknown_or_malformed_state(self):
        for bad in (
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": "Listen", "OwningProcess": 0}],
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 99, "OwningProcess": 0}],
            [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": None, "OwningProcess": 0}],
        ):
            self.assertEqual(classify_port_11434_state(bad, query_ok=True), "BLOCKED")

    def test_t08_socket_inventory_query_failure(self):
        self.assertEqual(classify_port_11434_state([], query_ok=False), "BLOCKED")
        self.assertEqual(classify_port_11434_state(None, query_ok=True), "BLOCKED")

    def test_t09_bound_socket(self):
        ports = [{"LocalAddress": "127.0.0.1", "LocalPort": 11434, "State": 1, "OwningProcess": 999}]
        self.assertEqual(classify_port_11434_state(ports, query_ok=True), "BLOCKED")

    def test_t10_time_wait_after_successful_cleanup(self):
        ports = [{"LocalAddress": "::1", "LocalPort": 11434, "State": 11, "OwningProcess": 0}]
        self.assertEqual(classify_port_11434_state(ports, query_ok=True), "READY")


if __name__ == "__main__":
    # Record before/after SHA-256, diff, and error registry entry
    old_p = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_oll_sec_01\run_oll_sec_01.py")
    new_p = BASE / "run_oll_sec_01_r02.py"
    old_sha = hashlib.sha256(old_p.read_bytes()).hexdigest()
    new_sha = hashlib.sha256(new_p.read_bytes()).hexdigest()
    (EV / "SCRIPT_BEFORE_SHA256.txt").write_text(f"{old_sha}  {old_p}\n", encoding="utf-8", newline="\n")
    (EV / "SCRIPT_AFTER_SHA256.txt").write_text(f"{new_sha}  {new_p}\n", encoding="utf-8", newline="\n")
    diff_txt = "".join(difflib.unified_diff(
        old_p.read_text(encoding="utf-8").splitlines(keepends=True),
        new_p.read_text(encoding="utf-8").splitlines(keepends=True),
        fromfile="run_oll_sec_01.py",
        tofile="run_oll_sec_01_r02.py",
    ))
    (EV / "PORT_STATE_FIX.diff").write_text(diff_txt, encoding="utf-8", newline="\n")
    (EV / "ERROR_REGISTRY_ENTRY.json").write_text(json.dumps({
        "error_id": "OLL-SEC-ERR-01",
        "title": "False-positive port 11434 conflict on TIME_WAIT socket (State=11, OwningProcess=0)",
        "root_cause": "run_oll_sec_01.py checked any(p['LocalPort'] == 11434) without filtering State==11/OwningProcess==0.",
        "fix": "Added classify_port_11434_state() distinguishing READY vs BLOCKED across IPv4/IPv6 and query failures.",
    }, indent=2), encoding="utf-8", newline="\n")

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestPortStateClassification)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    (EV / "PORT_STATE_REGRESSION.json").write_text(json.dumps({
        "tests_run": res.testsRun,
        "failures": len(res.failures),
        "errors": len(res.errors),
        "was_successful": res.wasSuccessful(),
    }, indent=2), encoding="utf-8", newline="\n")
    sys.exit(0 if res.wasSuccessful() else 1)
