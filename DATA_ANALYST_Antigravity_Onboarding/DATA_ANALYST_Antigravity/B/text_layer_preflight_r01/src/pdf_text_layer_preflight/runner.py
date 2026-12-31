"""Subprocess-isolated CLI runner for PDF Text-Layer Preflight Core.

Matches Luong B's single-document subprocess isolation pattern (app.py -> page_ocr.py):
- Strips inherited environment variables to a minimal allowlist (no secrets passed).
- Enforces hard wall-clock termination via subprocess timeout + process kill.
- Reclaims parser RAM completely on child exit.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .config import PreflightLimits
from .extractor import preflight_pdf
from .models import SCHEMA_VERSION, Classification
from .structure import inspect_pdf_structure


def _minimal_child_env() -> dict[str, str]:
    """Construct a minimal, secret-free child environment."""
    allowed = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PYTHONHOME", "PYTHONPATH")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    # Ensure the package's src root is importable in isolated child processes
    src_dir = str(Path(__file__).resolve().parent.parent)
    existing_pp = env.get("PYTHONPATH", "")
    if src_dir not in existing_pp.split(os.pathsep):
        env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing_pp}" if existing_pp else src_dir
    return env


def run_preflight_isolated(
    pdf_path: str | os.PathLike[str],
    limits: PreflightLimits | None = None,
    *,
    python_executable: str | None = None,
) -> dict[str, Any]:
    """Run preflight_pdf inside a fresh, hard-timeout child Python process."""
    cfg = limits or PreflightLimits()
    start = time.monotonic()
    exe = python_executable or sys.executable
    cmd = [
        exe,
        "-m",
        "pdf_text_layer_preflight.runner",
        str(Path(pdf_path).resolve()),
        "--limits-json",
        json.dumps(cfg.to_dict()),
        "--subprocess-flag",
    ]
    hard_timeout = cfg.max_wall_seconds + 3.0

    try:
        proc = subprocess.run(
            cmd,
            env=_minimal_child_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=hard_timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        insp = inspect_pdf_structure(pdf_path, cfg)
        return {
            "schema_version": SCHEMA_VERSION,
            "parser": {"name": "pypdf", "version": "subprocess_terminated"},
            "file_info": insp.to_file_info(),
            "classification": Classification.NEEDS_REVIEW.value,
            "status": "REJECTED",
            "verification_status": "NOT_PERFORMED",
            "reasons": ["SUBPROCESS_TIMEOUT_EXCEEDED"],
            "limits_applied": cfg.to_dict(),
            "page_summary": {c.value: 0 for c in Classification},
            "pages": [],
            "telemetry": {
                "elapsed_seconds": round(time.monotonic() - start, 6),
                "peak_tracemalloc_bytes": None,
                "process_rss_bytes": None,
                "executed_in_subprocess": True,
            },
            "errors": [
                {
                    "stage": "subprocess_guard",
                    "code": "SUBPROCESS_TIMEOUT_EXCEEDED",
                    "message": f"Child process exceeded hard timeout ({hard_timeout:.1f}s) and was killed.",
                }
            ],
        }

    if proc.returncode != 0 or not proc.stdout.strip():
        insp = inspect_pdf_structure(pdf_path, cfg)
        return {
            "schema_version": SCHEMA_VERSION,
            "parser": {"name": "pypdf", "version": "subprocess_failed"},
            "file_info": insp.to_file_info(),
            "classification": Classification.NEEDS_REVIEW.value,
            "status": "REJECTED",
            "verification_status": "NOT_PERFORMED",
            "reasons": ["SUBPROCESS_EXECUTION_FAILED"],
            "limits_applied": cfg.to_dict(),
            "page_summary": {c.value: 0 for c in Classification},
            "pages": [],
            "telemetry": {
                "elapsed_seconds": round(time.monotonic() - start, 6),
                "peak_tracemalloc_bytes": None,
                "process_rss_bytes": None,
                "executed_in_subprocess": True,
            },
            "errors": [
                {
                    "stage": "subprocess_guard",
                    "code": "SUBPROCESS_EXECUTION_FAILED",
                    "message": f"Child exited with code {proc.returncode}: {proc.stderr.strip()[:300]}",
                }
            ],
        }

    return json.loads(proc.stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PDF Text-Layer Preflight Core CLI (R01)")
    parser.add_argument("pdf_path", help="Path to local PDF file to preflight")
    parser.add_argument("--limits-json", default=None, help="Optional JSON object overriding PreflightLimits")
    parser.add_argument("--no-coordinates", action="store_true", help="Omit per-span coordinates from output")
    parser.add_argument("--output", default=None, help="Optional output JSON file path (default stdout)")
    parser.add_argument("--subprocess-flag", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    overrides: dict[str, Any] = {}
    if args.limits_json:
        overrides = json.loads(args.limits_json)
    if args.no_coordinates:
        overrides["include_coordinates"] = False

    limits = PreflightLimits(**overrides)
    report = preflight_pdf(args.pdf_path, limits=limits, _executed_in_subprocess=args.subprocess_flag)
    payload = json.dumps(report.to_dict(), ensure_ascii=False, indent=2)

    if args.output:
        Path(args.output).write_text(payload, encoding="utf-8")
    else:
        sys.stdout.write(payload + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
