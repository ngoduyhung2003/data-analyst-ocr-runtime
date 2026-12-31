"""Generate reproducible telemetry benchmark and structured test evidence (R01).

Measures actual runtime, tracemalloc peak, and OS process RSS on deterministic
synthetic fixtures (1-page to 50-page Unicode) using only the isolated runtime
environment (pypdf==7.4.2 + stdlib).
"""

from __future__ import annotations

import json
import platform
import sys
import tempfile
import time
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
_TESTS = _ROOT / "tests"
for p in (_SRC, _TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import pypdf  # noqa: E402
from fixture_builder import (  # noqa: E402
    build_encrypted_pdf_stub,
    build_flate_decompression_bomb_pdf,
    build_image_scan_pdf,
    build_mixed_multipage_pdf,
    build_text_pdf,
    build_unicode_pdf,
    write_fixture,
)
from pdf_text_layer_preflight import (  # noqa: E402
    PreflightLimits,
    preflight_pdf,
    run_preflight_isolated,
)


def _run_unittest_structured() -> tuple[dict, str]:
    loader = unittest.TestLoader()
    suite = loader.discover(str(_TESTS), pattern="test_*.py")
    buf_lines: list[str] = []

    class _CapturingResult(unittest.TextTestResult):
        def addSuccess(self, test: unittest.TestCase) -> None:
            super().addSuccess(test)
            buf_lines.append(f"PASS: {test.id()}")

        def addFailure(self, test: unittest.TestCase, err) -> None:
            super().addFailure(test, err)
            buf_lines.append(f"FAIL: {test.id()}")

        def addError(self, test: unittest.TestCase, err) -> None:
            super().addError(test, err)
            buf_lines.append(f"ERROR: {test.id()}")

    import io

    stream = io.StringIO()
    runner = unittest.TextTestRunner(stream=stream, verbosity=2, resultclass=_CapturingResult)
    t0 = time.monotonic()
    result = runner.run(suite)
    elapsed = round(time.monotonic() - t0, 4)

    summary = {
        "scope": "PASS_ISOLATED_SYNTHETIC_ONLY" if result.wasSuccessful() else "FAILED",
        "tests_run": result.testsRun,
        "passed": result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped),
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "elapsed_seconds": elapsed,
        "cases": buf_lines,
    }
    return summary, stream.getvalue()


def _run_benchmarks() -> list[dict]:
    records: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="da-bench-r01-") as td:
        tmp = Path(td)

        # 50-page synthetic ASCII statement-like fixture
        pages_50 = [
            [
                (60.0, 780.0 - row * 16.0, f"Page {p + 1:02d} Row {row:02d} Code {100 + row} Value {1000000 + p * 1000 + row}")
                for row in range(25)
            ]
            for p in range(50)
        ]

        cases = [
            ("01_valid_text_1p", build_text_pdf([[(72.0, 760.0, "Synthetic valid text layer document line 1"), (72.0, 730.0, "Synthetic metric row 1234567890")]]), PreflightLimits()),
            ("02_vietnamese_unicode_1p", build_unicode_pdf([(60.0, 780.0, "Báo cáo tài chính hợp nhất giả lập — Lợi nhuận sau thuế: 1.250.000.000 đồng"), (60.0, 750.0, "Đơn vị tính: VND — Tổng tài sản và nguồn vốn")]), PreflightLimits()),
            ("03_image_scan_2p", build_image_scan_pdf(2), PreflightLimits()),
            ("04_mixed_2p", build_mixed_multipage_pdf([(72.0, 720.0, "Mixed document page one clean text layer")]), PreflightLimits()),
            ("05_truncated", build_text_pdf([[(72.0, 720.0, "Truncated payload fixture")]])[:180], PreflightLimits()),
            ("06_encrypted", build_encrypted_pdf_stub(), PreflightLimits()),
            ("07_decompression_bomb_16mb", build_flate_decompression_bomb_pdf(16_000_000), PreflightLimits(max_decompressed_stream_bytes=1_000_000)),
            ("08_garbled_pua_cid", build_unicode_pdf([(72.0, 760.0, "\ue001\ue002\ue003\ufffd\ufffd (cid:42) \ue004\ue005")]), PreflightLimits()),
            ("09_stress_50_pages_text", build_text_pdf(pages_50), PreflightLimits()),
        ]

        for name, data, lim in cases:
            path = write_fixture(tmp, f"{name}.pdf", data)
            rep = preflight_pdf(path, limits=lim)
            records.append(
                {
                    "fixture": name,
                    "size_bytes": len(data),
                    "status": rep.status,
                    "classification": rep.classification.value,
                    "page_count": rep.file_info.get("page_count"),
                    "reasons": rep.reasons,
                    "elapsed_ms": round(rep.telemetry["elapsed_seconds"] * 1000.0, 3),
                    "peak_tracemalloc_kib": round((rep.telemetry["peak_tracemalloc_bytes"] or 0) / 1024.0, 2),
                    "process_peak_rss_mib": round((rep.telemetry["process_rss_bytes"] or 0) / (1024.0 * 1024.0), 2)
                    if rep.telemetry["process_rss_bytes"]
                    else None,
                }
            )

        # Also measure 1 subprocess-isolated cold invocation
        vn_path = tmp / "02_vietnamese_unicode_1p.pdf"
        t0 = time.monotonic()
        sub_rep = run_preflight_isolated(vn_path)
        sub_wall_ms = round((time.monotonic() - t0) * 1000.0, 3)
        records.append(
            {
                "fixture": "10_subprocess_cold_vietnamese_1p",
                "size_bytes": vn_path.stat().st_size,
                "status": sub_rep["status"],
                "classification": sub_rep["classification"],
                "page_count": sub_rep["file_info"].get("page_count"),
                "reasons": sub_rep["reasons"],
                "elapsed_ms": sub_wall_ms,
                "child_internal_ms": round(sub_rep["telemetry"]["elapsed_seconds"] * 1000.0, 3),
                "peak_tracemalloc_kib": round((sub_rep["telemetry"]["peak_tracemalloc_bytes"] or 0) / 1024.0, 2),
                "process_peak_rss_mib": round((sub_rep["telemetry"]["process_rss_bytes"] or 0) / (1024.0 * 1024.0), 2)
                if sub_rep["telemetry"]["process_rss_bytes"]
                else None,
            }
        )
    return records


def main() -> int:
    ev_dir = _ROOT / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)

    summary, raw_log = _run_unittest_structured()
    benchmarks = _run_benchmarks()

    payload = {
        "environment": {
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "pypdf_version": pypdf.__version__,
        },
        "test_summary": summary,
        "benchmarks": benchmarks,
    }
    (ev_dir / "test_run_raw.log").write_text(raw_log, encoding="utf-8")
    (ev_dir / "test_and_benchmark_results.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if summary["failures"] == 0 and summary["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
