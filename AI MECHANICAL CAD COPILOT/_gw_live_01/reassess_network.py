#!/usr/bin/env python3
"""Offline network reassessment and replay for CAD-M1.3-GW-LIVE-01 (0 runtime starts)."""
import difflib
import hashlib
import json
import pathlib
import sys
import unittest
import zipfile
from datetime import datetime, timezone

BASE = pathlib.Path(r"D:\AI-SYSTEM\AI MECHANICAL CAD COPILOT\_gw_live_01")
REASSESS_DIR = BASE / "reassessment"
REASSESS_DIR.mkdir(parents=True, exist_ok=True)
ORIG_ZIP = BASE / "CAD_M1.3_GW_LIVE_01_EVIDENCE.zip"
EXPECTED_ORIG_ZIP_SHA = "3ce139db3dd77ca9511eb265135d3689ead728d428d1badeba1911b59684ef23"

sys.path.insert(0, str(BASE))
from run_gw_live_01 import classify_gateway_sockets


class TestGatewaySocketClassifier(unittest.TestCase):
    def test_valid_correlated_ephemeral_bound(self):
        socks = [
            {"LocalAddress": "0.0.0.0", "LocalPort": 59136, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 100, "OwningProcess": 21024},
            {"LocalAddress": "127.0.0.1", "LocalPort": 59136, "RemoteAddress": "127.0.0.1", "RemotePort": 11434, "State": 5, "OwningProcess": 21024},
            {"LocalAddress": "127.0.0.1", "LocalPort": 8791, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 21024},
        ]
        ok, v = classify_gateway_sockets(socks, 21024)
        self.assertTrue(ok, v)

    def test_bound_on_service_ports_blocked(self):
        for port in (11434, 8791):
            socks = [{"LocalAddress": "0.0.0.0", "LocalPort": port, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 100, "OwningProcess": 21024}]
            ok, v = classify_gateway_sockets(socks, 21024)
            self.assertFalse(ok)
            self.assertEqual(v[0]["type"], "BOUND_ON_SERVICE_PORT")

    def test_uncorrelated_wildcard_bound_blocked(self):
        socks = [{"LocalAddress": "0.0.0.0", "LocalPort": 59136, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 100, "OwningProcess": 21024}]
        ok, v = classify_gateway_sockets(socks, 21024)
        self.assertFalse(ok)
        self.assertEqual(v[0]["type"], "UNCORRELATED_WILDCARD_BOUND")

    def test_wildcard_listener_blocked(self):
        socks = [{"LocalAddress": "0.0.0.0", "LocalPort": 8791, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 2, "OwningProcess": 21024}]
        ok, v = classify_gateway_sockets(socks, 21024)
        self.assertFalse(ok)
        self.assertEqual(v[0]["type"], "INVALID_LISTENER")

    def test_non_loopback_established_blocked(self):
        socks = [{"LocalAddress": "192.168.1.5", "LocalPort": 59136, "RemoteAddress": "8.8.8.8", "RemotePort": 443, "State": 5, "OwningProcess": 21024}]
        ok, v = classify_gateway_sockets(socks, 21024)
        self.assertFalse(ok)
        self.assertEqual(v[0]["type"], "NON_LOOPBACK_ESTABLISHED")

    def test_malformed_and_unknown_state_blocked(self):
        self.assertFalse(classify_gateway_sockets([{"LocalAddress": "127.0.0.1"}], 21024)[0])
        self.assertFalse(classify_gateway_sockets([{"LocalAddress": "127.0.0.1", "LocalPort": 8791, "RemoteAddress": "0.0.0.0", "RemotePort": 0, "State": 99, "OwningProcess": 21024}], 21024)[0])


def main():
    orig_sha = hashlib.sha256(ORIG_ZIP.read_bytes()).hexdigest()
    assert orig_sha == EXPECTED_ORIG_ZIP_SHA, f"Original ZIP modified: {orig_sha}"

    bak = BASE / "run_gw_live_01.py.bak_orig"
    cur = BASE / "run_gw_live_01.py"
    diff_txt = "".join(difflib.unified_diff(
        bak.read_text(encoding="utf-8").splitlines(True),
        cur.read_text(encoding="utf-8").splitlines(True),
        fromfile="run_gw_live_01.py.bak_orig",
        tofile="run_gw_live_01.py",
    ))
    (REASSESS_DIR / "GW_LIVE_NET_FIX.diff").write_text(diff_txt, encoding="utf-8", newline="\n")

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestGatewaySocketClassifier)
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    assert res.wasSuccessful()

    with zipfile.ZipFile(ORIG_ZIP, "r") as zf:
        net_obs = json.loads(zf.read("NETWORK_OBSERVATION.json").decode("utf-8"))

    ollama_ok = net_obs[0]["ok"]
    gw_sockets = net_obs[1]["sockets"]
    gw_pid = gw_sockets[0]["OwningProcess"]
    gw_ok, gw_violations = classify_gateway_sockets(gw_sockets, gw_pid)

    replay_verdict = "REPLAY_PASS_APP_SCOPE" if (ollama_ok and gw_ok) else "BLOCKED"
    report = {
        "utc": datetime.now(timezone.utc).isoformat(),
        "original_zip_sha256": orig_sha,
        "original_zip_unchanged": (orig_sha == EXPECTED_ORIG_ZIP_SHA),
        "before_script_sha256": hashlib.sha256(bak.read_bytes()).hexdigest(),
        "after_script_sha256": hashlib.sha256(cur.read_bytes()).hexdigest(),
        "regression_tests_run": res.testsRun,
        "regression_passed": res.wasSuccessful(),
        "replay_ollama_ok": ollama_ok,
        "replay_gateway_pid": gw_pid,
        "replay_gateway_ok": gw_ok,
        "replay_gateway_violations": gw_violations,
        "reassessment_verdict": replay_verdict,
        "os_level_network_isolation": "NOT_VERIFIED",
    }
    (REASSESS_DIR / "REASSESSMENT_MANIFEST.json").write_text(json.dumps(report, indent=2), encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
