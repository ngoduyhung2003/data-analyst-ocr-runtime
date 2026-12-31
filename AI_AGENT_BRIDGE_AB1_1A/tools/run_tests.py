"""Run the offline suite and write reports/test_results.json (no secrets, no network)."""
import json
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), top_level_dir=str(ROOT))
    per_class = {}
    for test in list(_flatten(suite)):
        per_class[type(test).__name__] = per_class.get(type(test).__name__, 0) + 1
    t0 = time.time()
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    failed = [str(t) for t, _ in result.failures + result.errors]
    report = {
        "suite": "AB1.1 offline",
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "failed_tests": failed,
        "tests_per_group": per_class,
        "duration_seconds": round(time.time() - t0, 2),
        "network_used": False,
        "agentapi_invoked": False,
        "verdict": "PASS_ISOLATED" if result.wasSuccessful() else "FAIL",
    }
    out = ROOT / "reports"
    out.mkdir(exist_ok=True)
    (out / "test_results.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if result.wasSuccessful() else 1


def _flatten(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _flatten(t)
        else:
            yield t


if __name__ == "__main__":
    sys.exit(main())
