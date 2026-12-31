"""Subprocess-isolated CLI runner for PDF Text-Layer Preflight Core (R02).

Hardened subprocess isolation compared to R01:
- Drops untrusted PYTHONPATH, PYTHONHOME, PYTHONUSERBASE, and all PYTHON* vars
  from the inherited environment.
- Invokes the child Python interpreter in isolated mode (-I) with
  PYTHONNOUSERSITE=1 and a fresh, empty neutral working directory (cwd).
- Verifies interpreter prefix, pypdf exact version (7.4.2), pypdf module origin
  (must reside inside sys.prefix), and local package origin before parsing.
- Fails closed on malformed/invalid JSON, schema violations, or dependency
  mismatches from the child process.
"""

from __future__ import annotations

import argparse
import json
import os
import site
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

# Support direct isolated execution (`python -I /abs/path/to/runner.py`) without
# requiring PYTHONPATH or CWD on sys.path.
if __name__ == "__main__" and __package__ in (None, ""):
    _bootstrap_src = str(Path(__file__).resolve().parent.parent)
    if _bootstrap_src not in sys.path:
        sys.path.append(_bootstrap_src)

from pdf_text_layer_preflight.config import PreflightLimits
from pdf_text_layer_preflight.extractor import preflight_pdf
from pdf_text_layer_preflight.models import SCHEMA_VERSION, Classification
from pdf_text_layer_preflight.structure import inspect_pdf_structure

EXPECTED_PYPDF_VERSION = "7.4.2"
_EXIT_DEPENDENCY_MISMATCH = 86
_VALID_CLASSIFICATIONS = frozenset(c.value for c in Classification)
_VALID_STATUSES = frozenset({"OK", "REJECTED", "PARTIAL"})
_REQUIRED_REPORT_KEYS = frozenset(
    {
        "schema_version",
        "parser",
        "file_info",
        "classification",
        "status",
        "verification_status",
        "reasons",
        "limits_applied",
        "page_summary",
        "pages",
        "telemetry",
        "errors",
    }
)


def _minimal_child_env() -> dict[str, str]:
    """Construct a minimal, secret-free child environment without PYTHON* inheritance."""
    allowed = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")
    env = {k: os.environ[k] for k in allowed if k in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONNOUSERSITE"] = "1"
    return env


def _is_within_directory(target: Path, parent: Path) -> bool:
    try:
        target.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def verify_runtime_origin(
    *,
    expected_pypdf_version: str = EXPECTED_PYPDF_VERSION,
    expected_src_dir: Path | None = None,
    require_isolated: bool = False,
) -> dict[str, Any]:
    """Verify interpreter isolation, pypdf version, and verified module origins."""
    import pypdf
    import pdf_text_layer_preflight

    src_dir = (expected_src_dir or Path(__file__).resolve().parent.parent).resolve()
    sys_prefix = Path(sys.prefix).resolve()
    pypdf_file = getattr(pypdf, "__file__", None)
    pkg_file = getattr(pdf_text_layer_preflight, "__file__", None)

    pypdf_origin = Path(pypdf_file).resolve() if pypdf_file else None
    pkg_origin = Path(pkg_file).resolve() if pkg_file else None
    pypdf_ver = str(getattr(pypdf, "__version__", ""))

    failures: list[str] = []

    if require_isolated:
        if sys.flags.isolated != 1:
            failures.append(f"ISOLATED_MODE_NOT_ACTIVE(flags.isolated={sys.flags.isolated})")
        if site.ENABLE_USER_SITE:
            failures.append("USER_SITE_ENABLED")

    if pypdf_ver != expected_pypdf_version:
        failures.append(
            f"PYPDF_VERSION_MISMATCH(expected={expected_pypdf_version},actual={pypdf_ver})"
        )

    if pypdf_origin is None or not _is_within_directory(pypdf_origin, sys_prefix):
        failures.append(
            f"PYPDF_ORIGIN_OUTSIDE_PREFIX(origin={pypdf_origin},sys_prefix={sys_prefix})"
        )

    if pkg_origin is None or not _is_within_directory(pkg_origin, src_dir):
        failures.append(
            f"PACKAGE_ORIGIN_OUTSIDE_SRC(origin={pkg_origin},expected_src={src_dir})"
        )

    info = {
        "executable": os.path.abspath(sys.executable),
        "python_version": ".".join(map(str, sys.version_info[:3])),
        "sys_prefix": str(sys_prefix),
        "sys_base_prefix": str(Path(sys.base_prefix).resolve()),
        "isolated_mode": bool(sys.flags.isolated),
        "no_user_site": bool(sys.flags.no_user_site),
        "site_enable_user_site": bool(site.ENABLE_USER_SITE),
        "cwd": str(Path.cwd().resolve()),
        "pypdf_version": pypdf_ver,
        "pypdf_origin": str(pypdf_origin) if pypdf_origin else None,
        "package_origin": str(pkg_origin) if pkg_origin else None,
        "sys_path": list(sys.path),
        "inherited_python_env_keys": sorted(
            k for k in os.environ if k.upper().startswith("PYTHON")
        ),
        "verified": len(failures) == 0,
        "failures": failures,
    }
    return info


def _build_subprocess_failure_report(
    *,
    pdf_path: str | os.PathLike[str],
    cfg: PreflightLimits,
    start: float,
    parser_state: str,
    reason_code: str,
    message: str,
) -> dict[str, Any]:
    insp = inspect_pdf_structure(pdf_path, cfg)
    return {
        "schema_version": SCHEMA_VERSION,
        "parser": {"name": "pypdf", "version": parser_state},
        "file_info": insp.to_file_info(),
        "classification": Classification.NEEDS_REVIEW.value,
        "status": "REJECTED",
        "verification_status": "NOT_PERFORMED",
        "reasons": [reason_code],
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
                "code": reason_code,
                "message": message[:300],
            }
        ],
    }


def _validate_subprocess_payload(
    raw_stdout: str,
    *,
    expected_pypdf_version: str,
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    """Fail-closed validation of child stdout JSON, schema invariants, and parser version."""
    try:
        data = json.loads(raw_stdout)
    except json.JSONDecodeError as exc:
        return None, "SUBPROCESS_INVALID_JSON_OUTPUT", f"Malformed JSON from child: {exc}"

    if not isinstance(data, dict):
        return None, "SUBPROCESS_INVALID_JSON_OUTPUT", "Child JSON root is not an object."

    missing = sorted(_REQUIRED_REPORT_KEYS - set(data.keys()))
    if missing:
        return (
            None,
            "SUBPROCESS_INVALID_JSON_OUTPUT",
            f"Child JSON missing required keys: {', '.join(missing)}",
        )

    if data.get("schema_version") != SCHEMA_VERSION:
        return (
            None,
            "SUBPROCESS_INVALID_JSON_OUTPUT",
            f"Unexpected schema_version: {data.get('schema_version')!r}",
        )

    if data.get("verification_status") != "NOT_PERFORMED":
        return (
            None,
            "SUBPROCESS_INVALID_JSON_OUTPUT",
            f"Invalid verification_status: {data.get('verification_status')!r}",
        )

    if data.get("classification") not in _VALID_CLASSIFICATIONS:
        return (
            None,
            "SUBPROCESS_INVALID_JSON_OUTPUT",
            f"Invalid classification: {data.get('classification')!r}",
        )

    if data.get("status") not in _VALID_STATUSES:
        return (
            None,
            "SUBPROCESS_INVALID_JSON_OUTPUT",
            f"Invalid status: {data.get('status')!r}",
        )

    parser_info = data.get("parser")
    if (
        not isinstance(parser_info, dict)
        or parser_info.get("name") != "pypdf"
        or parser_info.get("version") != expected_pypdf_version
    ):
        return (
            None,
            "SUBPROCESS_DEPENDENCY_VERIFICATION_FAILED",
            f"Unexpected parser identity from child: {parser_info!r} (expected pypdf {expected_pypdf_version})",
        )

    if not isinstance(data.get("pages"), list) or not isinstance(data.get("reasons"), list):
        return None, "SUBPROCESS_INVALID_JSON_OUTPUT", "Child JSON pages/reasons must be lists."

    return data, None, None


def run_preflight_isolated(
    pdf_path: str | os.PathLike[str],
    limits: PreflightLimits | None = None,
    *,
    python_executable: str | None = None,
    expected_pypdf_version: str = EXPECTED_PYPDF_VERSION,
) -> dict[str, Any]:
    """Run preflight_pdf inside a fresh, isolated (-I), hard-timeout child process."""
    cfg = limits or PreflightLimits()
    start = time.monotonic()
    # Preserve venv symlink path (do NOT resolve() symlinks to base interpreter)
    exe = os.path.abspath(python_executable or sys.executable)
    runner_script = Path(__file__).resolve()
    expected_src_dir = runner_script.parent.parent.resolve()

    cmd = [
        exe,
        "-I",
        str(runner_script),
        str(Path(pdf_path).resolve()),
        "--limits-json",
        json.dumps(cfg.to_dict()),
        "--expected-pypdf-version",
        expected_pypdf_version,
        "--expected-src-dir",
        str(expected_src_dir),
        "--subprocess-flag",
    ]
    hard_timeout = cfg.max_wall_seconds + 3.0

    try:
        with tempfile.TemporaryDirectory(prefix="da-preflight-cwd-") as neutral_cwd:
            proc = subprocess.run(
                cmd,
                env=_minimal_child_env(),
                cwd=neutral_cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=hard_timeout,
                check=False,
            )
    except subprocess.TimeoutExpired:
        return _build_subprocess_failure_report(
            pdf_path=pdf_path,
            cfg=cfg,
            start=start,
            parser_state="subprocess_terminated",
            reason_code="SUBPROCESS_TIMEOUT_EXCEEDED",
            message=f"Child process exceeded hard timeout ({hard_timeout:.1f}s) and was killed.",
        )
    except OSError as exc:
        return _build_subprocess_failure_report(
            pdf_path=pdf_path,
            cfg=cfg,
            start=start,
            parser_state="subprocess_launch_failed",
            reason_code="SUBPROCESS_EXECUTION_FAILED",
            message=f"Failed to launch isolated child process: {exc}",
        )

    if proc.returncode == _EXIT_DEPENDENCY_MISMATCH:
        return _build_subprocess_failure_report(
            pdf_path=pdf_path,
            cfg=cfg,
            start=start,
            parser_state="dependency_mismatch",
            reason_code="SUBPROCESS_DEPENDENCY_VERIFICATION_FAILED",
            message=proc.stderr.strip() or "Child runtime/dependency origin verification failed.",
        )

    if proc.returncode != 0 or not proc.stdout.strip():
        return _build_subprocess_failure_report(
            pdf_path=pdf_path,
            cfg=cfg,
            start=start,
            parser_state="subprocess_failed",
            reason_code="SUBPROCESS_EXECUTION_FAILED",
            message=f"Child exited with code {proc.returncode}: {proc.stderr.strip()}",
        )

    validated, err_code, err_msg = _validate_subprocess_payload(
        proc.stdout, expected_pypdf_version=expected_pypdf_version
    )
    if validated is None:
        return _build_subprocess_failure_report(
            pdf_path=pdf_path,
            cfg=cfg,
            start=start,
            parser_state="invalid_output",
            reason_code=err_code or "SUBPROCESS_INVALID_JSON_OUTPUT",
            message=err_msg or "Invalid child output.",
        )
    return validated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PDF Text-Layer Preflight Core CLI (R02)")
    parser.add_argument("pdf_path", nargs="?", default=None, help="Path to local PDF file to preflight")
    parser.add_argument("--limits-json", default=None, help="Optional JSON object overriding PreflightLimits")
    parser.add_argument("--no-coordinates", action="store_true", help="Omit per-span coordinates from output")
    parser.add_argument("--output", default=None, help="Optional output JSON file path (default stdout)")
    parser.add_argument(
        "--expected-pypdf-version",
        default=EXPECTED_PYPDF_VERSION,
        help="Expected pinned pypdf version",
    )
    parser.add_argument(
        "--expected-src-dir",
        default=None,
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--print-runtime-origin",
        action="store_true",
        help="Verify and print runtime/dependency origin JSON and exit",
    )
    parser.add_argument("--subprocess-flag", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    origin = verify_runtime_origin(
        expected_pypdf_version=args.expected_pypdf_version,
        expected_src_dir=Path(args.expected_src_dir) if args.expected_src_dir else None,
        require_isolated=args.subprocess_flag,
    )
    if args.print_runtime_origin:
        sys.stdout.write(json.dumps(origin, ensure_ascii=False, indent=2) + "\n")
        return 0 if origin["verified"] else _EXIT_DEPENDENCY_MISMATCH

    if not origin["verified"]:
        sys.stderr.write("DEPENDENCY_VERIFICATION_FAILED: " + "; ".join(origin["failures"]) + "\n")
        return _EXIT_DEPENDENCY_MISMATCH

    if not args.pdf_path:
        parser.error("pdf_path is required unless --print-runtime-origin is set")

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
