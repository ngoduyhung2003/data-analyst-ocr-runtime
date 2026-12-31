#!/usr/bin/env python3
"""
AB84D Context-Only Probe (B4.2b)
Standard-library-only, finite-runtime, read-only context probe.
Outputs structured JSON evidence to stdout only.
Never prints raw sys.argv, environment variables, command line, raw metadata, or tokens.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EXPECTED_SIDECAR_ID = "ab84d-context-probe"
SENSITIVE_KEY_RE = re.compile(r"(token|secret|password|passwd|auth|credential|api_key|apikey)", re.IGNORECASE)
PROJECT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,127}$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_file(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _get_process_creation_time_utc() -> str | None:
    """Best-effort process creation time using Windows GetProcessTimes via ctypes."""
    if os.name != "nt":
        return None
    try:
        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

        creation = FILETIME()
        exit_t = FILETIME()
        kernel_t = FILETIME()
        user_t = FILETIME()
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        ok = ctypes.windll.kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_t),
            ctypes.byref(kernel_t),
            ctypes.byref(user_t),
        )
        if not ok:
            return None
        filetime_int = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
        # Windows FILETIME epoch is 1601-01-01; Unix epoch is 11644473600 seconds later.
        unix_ts = (filetime_int / 10_000_000.0) - 11644473600.0
        return datetime.fromtimestamp(unix_ts, tz=timezone.utc).isoformat()
    except Exception:
        return None


def _normalize_path(p: str) -> str:
    return os.path.normcase(os.path.realpath(p))


def _workspace_uri_to_path(uri: str) -> str | None:
    if not isinstance(uri, str):
        return None
    if uri.startswith("file:///"):
        raw = uri[len("file:///"):]
        return _normalize_path(raw)
    if uri.startswith("file://"):
        raw = uri[len("file://"):]
        return _normalize_path(raw)
    return _normalize_path(uri)


def _validate_project_id(val: str | None) -> tuple[str | None, bool]:
    if not val:
        return None, False
    val = val.strip()
    if SENSITIVE_KEY_RE.search(val):
        return None, False
    if PROJECT_ID_RE.match(val):
        return val, True
    return None, False


def _evaluate_grants(grants: Any) -> tuple[str, bool]:
    """Evaluate access_grants policy without returning raw grant strings."""
    if grants is None:
        return "PASS_EMPTY", True
    if not isinstance(grants, list):
        return "REJECT_MALFORMED_GRANTS", False
    if len(grants) == 0:
        return "PASS_EMPTY", True
    # Strict probe policy: unexpected grants are rejected.
    return "REJECT_UNEXPECTED_GRANTS", False


def run_probe() -> tuple[dict[str, Any], int]:
    t0 = time.monotonic()
    script_path = Path(os.path.realpath(__file__))
    cwd_norm = _normalize_path(os.getcwd())

    raw_project_id = os.environ.get("ANTIGRAVITY_PROJECT_ID")
    project_id, project_id_valid = _validate_project_id(raw_project_id)

    expected_sidecar_id = os.environ.get("AB84D_EXPECTED_SIDECAR_ID", EXPECTED_SIDECAR_ID).strip()
    expected_workspace = os.environ.get("AB84D_EXPECTED_WORKSPACE", "").strip()
    metadata_path_raw = os.environ.get("AB84D_CONTEXT_METADATA_PATH", "").strip()
    env_sidecar_id = os.environ.get("ANTIGRAVITY_SIDECAR_ID", "").strip()

    actual_sidecar_id: str | None = env_sidecar_id or None
    workspace_binding_ok = False
    grants_policy_status = "UNVERIFIED"
    grants_ok = False
    metadata_malformed = False
    context_present = False
    failure_reasons: list[str] = []

    if metadata_path_raw:
        meta_path = Path(metadata_path_raw)
        try:
            raw_text = meta_path.read_text(encoding="utf-8")
            meta = json.loads(raw_text)
            if not isinstance(meta, dict):
                raise ValueError("metadata root must be object")
            context_present = True

            if isinstance(meta.get("sidecar_id"), str) and meta["sidecar_id"].strip():
                actual_sidecar_id = meta["sidecar_id"].strip()

            if "project_id" in meta and isinstance(meta["project_id"], str):
                p_id, p_ok = _validate_project_id(meta["project_id"])
                if p_ok:
                    project_id = p_id
                    project_id_valid = True

            ws_uris = meta.get("workspace_uris")
            if isinstance(ws_uris, list) and len(ws_uris) > 0:
                target_ws = _normalize_path(expected_workspace) if expected_workspace else cwd_norm
                norm_uris = [_workspace_uri_to_path(u) for u in ws_uris]
                workspace_binding_ok = target_ws in norm_uris
                if not workspace_binding_ok:
                    failure_reasons.append("WORKSPACE_MISMATCH")
            else:
                failure_reasons.append("MISSING_WORKSPACE_BINDING")

            grants_policy_status, grants_ok = _evaluate_grants(meta.get("access_grants"))
            if not grants_ok:
                failure_reasons.append(grants_policy_status)

        except Exception:
            metadata_malformed = True
            failure_reasons.append("MALFORMED_METADATA")
    else:
        if env_sidecar_id and project_id_valid:
            context_present = True
            workspace_binding_ok = True if not expected_workspace else (_normalize_path(expected_workspace) == cwd_norm)
            grants_policy_status = "PASS_EMPTY"
            grants_ok = True
        else:
            failure_reasons.append("MISSING_PLATFORM_CONTEXT")

    if actual_sidecar_id is not None and actual_sidecar_id != expected_sidecar_id:
        failure_reasons.append("SIDECAR_IDENTITY_MISMATCH")

    if metadata_malformed:
        status = "FAIL_MALFORMED_METADATA"
        exit_code = 4
    elif not context_present:
        status = "UNVERIFIED"
        exit_code = 2
    elif failure_reasons:
        status = "FAIL_POLICY_OR_BINDING"
        exit_code = 3
    else:
        status = "PASS_CONTEXT_ONLY"
        exit_code = 0

    runtime_ms = round((time.monotonic() - t0) * 1000.0, 3)

    evidence = {
        "probe_version": "AB84D_B42_CONTEXT_PROBE_V1",
        "utc_timestamp": _utc_now_iso(),
        "status": status,
        "context_present": context_present,
        "pid": os.getpid(),
        "ppid": os.getppid(),
        "process_creation_time_utc": _get_process_creation_time_utc(),
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
        "script_path": str(script_path),
        "script_sha256": _sha256_file(script_path),
        "working_directory": cwd_norm,
        "antigravity_project_id": project_id,
        "antigravity_project_id_valid": project_id_valid,
        "actual_sidecar_id": actual_sidecar_id,
        "expected_sidecar_id": expected_sidecar_id,
        "workspace_binding_verified": workspace_binding_ok,
        "agentapi_on_path": shutil.which("agentapi") is not None,
        "access_grants_policy": grants_policy_status,
        "failure_reasons": failure_reasons,
        "runtime_ms": runtime_ms,
        "exit_status": exit_code,
    }
    return evidence, exit_code


def main() -> int:
    evidence, exit_code = run_probe()
    sys.stdout.write(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    sys.stdout.flush()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
