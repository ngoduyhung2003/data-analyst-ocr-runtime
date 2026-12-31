#!/usr/bin/env python3
"""
AB84D Context-Only Probe (B4.2b - R02 Context Observation)
Standard-library-only, finite-runtime, read-only context probe.
Reports boolean presence of platform env vars without leaking values.
Redacts any Sidecar ID not matching pinned expected identity.
Includes a finite 5s observation window (clamped to max 10s).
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

PINNED_EXPECTED_SIDECAR_ID = "ab84d-context-probe"
PINNED_EXPECTED_WORKSPACE = os.path.normcase(os.path.realpath(str(Path(__file__).resolve().parent)))
DEFAULT_OBSERVATION_HOLD_SECONDS = 5.0
MAX_OBSERVATION_HOLD_SECONDS = 10.0

UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|password|passwd|auth|credential|api_key|apikey|ghp_|sk-)", re.IGNORECASE
)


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
        return _normalize_path(uri[len("file:///"):])
    if uri.startswith("file://"):
        return _normalize_path(uri[len("file://"):])
    return _normalize_path(uri)


def _validate_project_uuid(val: Any) -> tuple[str | None, bool]:
    if not isinstance(val, str):
        return None, False
    val = val.strip()
    if not val or SENSITIVE_KEY_RE.search(val):
        return None, False
    if UUID_RE.match(val):
        return val.lower(), True
    return None, False


def _sanitize_observed_sidecar_id(val: Any) -> tuple[str | None, bool]:
    """Redact ALL Sidecar IDs that do not exactly match PINNED_EXPECTED_SIDECAR_ID."""
    if not isinstance(val, str) or not val.strip():
        return None, False
    if val.strip() == PINNED_EXPECTED_SIDECAR_ID:
        return PINNED_EXPECTED_SIDECAR_ID, True
    return "[REDACTED_UNEXPECTED_IDENTITY]", False


def _evaluate_grants(meta: dict[str, Any]) -> tuple[str, bool]:
    """Evaluate access_grants policy; missing key is NOT inferred as empty."""
    if "access_grants" not in meta:
        return "MISSING_ACCESS_GRANTS", False
    grants = meta["access_grants"]
    if not isinstance(grants, list):
        return "REJECT_MALFORMED_GRANTS", False
    if len(grants) == 0:
        return "PASS_EMPTY", True
    return "REJECT_UNEXPECTED_GRANTS", False


def _observe_env_presence() -> dict[str, bool]:
    """Report boolean presence only; never read/store/output token or LS address values."""
    return {
        "ANTIGRAVITY_PROJECT_ID": bool(os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()),
        "ANTIGRAVITY_LS_ADDRESS": bool(os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()),
        "ANTIGRAVITY_CSRF_TOKEN": bool(os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()),
        "ANTIGRAVITY_SIDECAR_ID": bool(os.environ.get("ANTIGRAVITY_SIDECAR_ID", "").strip()),
    }


def _resolve_hold_seconds(hold_seconds: float | None) -> float:
    if hold_seconds is None:
        raw = os.environ.get("AB84D_OBSERVATION_HOLD_SECONDS", "").strip()
        if raw:
            try:
                hold_seconds = float(raw)
            except ValueError:
                hold_seconds = DEFAULT_OBSERVATION_HOLD_SECONDS
        else:
            hold_seconds = DEFAULT_OBSERVATION_HOLD_SECONDS
    return max(0.0, min(float(hold_seconds), MAX_OBSERVATION_HOLD_SECONDS))


def run_probe(
    synthetic_metadata: dict[str, Any] | str | None = None,
    hold_seconds: float | None = 0.0,
) -> tuple[dict[str, Any], int]:
    """
    Execute context probe.
    Operational entrypoint passes synthetic_metadata=None and default 5s observation hold.
    """
    t0 = time.monotonic()
    script_path = Path(os.path.realpath(__file__))
    cwd_norm = _normalize_path(os.getcwd())

    observed_env_presence = _observe_env_presence()
    observed_sidecar_id: str | None = None
    verified_sidecar_id: str | None = None
    project_id: str | None = None
    project_id_valid = False
    workspace_binding_ok = False
    grants_policy_status = "UNVERIFIED"
    metadata_malformed = False
    verified_context_present = False
    missing_reasons: list[str] = []
    mismatch_reasons: list[str] = []

    if synthetic_metadata is None:
        # Operational mode: no trusted platform metadata channel exists yet.
        missing_reasons.append("MISSING_PLATFORM_CONTEXT")
    else:
        try:
            if isinstance(synthetic_metadata, str):
                meta = json.loads(synthetic_metadata)
            elif isinstance(synthetic_metadata, dict):
                meta = synthetic_metadata
            else:
                raise ValueError("metadata must be dict or JSON string")
            if not isinstance(meta, dict):
                raise ValueError("metadata root must be object")

            verified_context_present = True

            if "sidecar_id" not in meta or not isinstance(meta["sidecar_id"], str) or not meta["sidecar_id"].strip():
                missing_reasons.append("MISSING_SIDECAR_ID")
            else:
                observed_sidecar_id, id_match = _sanitize_observed_sidecar_id(meta["sidecar_id"])
                if id_match:
                    verified_sidecar_id = PINNED_EXPECTED_SIDECAR_ID
                else:
                    mismatch_reasons.append("SIDECAR_IDENTITY_MISMATCH")

            if "project_id" not in meta:
                missing_reasons.append("MISSING_PROJECT_ID")
            else:
                project_id, project_id_valid = _validate_project_uuid(meta.get("project_id"))
                if not project_id_valid:
                    mismatch_reasons.append("INVALID_PROJECT_UUID")

            ws_uris = meta.get("workspace_uris")
            if not isinstance(ws_uris, list) or len(ws_uris) == 0:
                missing_reasons.append("MISSING_WORKSPACE_BINDING")
            else:
                norm_uris = [_workspace_uri_to_path(u) for u in ws_uris]
                if len(norm_uris) > 1:
                    mismatch_reasons.append("EXTRA_WORKSPACE_FORBIDDEN")
                elif norm_uris[0] != PINNED_EXPECTED_WORKSPACE:
                    mismatch_reasons.append("WORKSPACE_MISMATCH")
                else:
                    workspace_binding_ok = True

            grants_policy_status, grants_ok = _evaluate_grants(meta)
            if not grants_ok:
                if grants_policy_status == "MISSING_ACCESS_GRANTS":
                    missing_reasons.append(grants_policy_status)
                else:
                    mismatch_reasons.append(grants_policy_status)

        except Exception:
            metadata_malformed = True
            mismatch_reasons.append("MALFORMED_METADATA")

    applied_hold = _resolve_hold_seconds(hold_seconds)
    if applied_hold > 0.0:
        time.sleep(applied_hold)

    failure_reasons = missing_reasons + mismatch_reasons

    if metadata_malformed:
        status = "FAIL_MALFORMED_METADATA"
        exit_code = 4
    elif mismatch_reasons:
        status = "FAIL_POLICY_OR_BINDING"
        exit_code = 3
    elif not verified_context_present or missing_reasons:
        status = "UNVERIFIED"
        exit_code = 2
    else:
        status = "PASS_CONTEXT_ONLY"
        exit_code = 0

    runtime_ms = round((time.monotonic() - t0) * 1000.0, 3)

    evidence = {
        "probe_version": "AB84D_B42_CONTEXT_PROBE_V1_R02",
        "utc_timestamp": _utc_now_iso(),
        "status": status,
        "context_present": verified_context_present,
        "verified_context_present": verified_context_present,
        "observed_env_presence": observed_env_presence,
        "observation_hold_seconds": applied_hold,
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
        "expected_sidecar_id": PINNED_EXPECTED_SIDECAR_ID,
        "observed_sidecar_id": observed_sidecar_id,
        "verified_sidecar_id": verified_sidecar_id,
        "workspace_binding_verified": workspace_binding_ok,
        "agentapi_on_path": shutil.which("agentapi") is not None,
        "access_grants_policy": grants_policy_status,
        "failure_reasons": failure_reasons,
        "runtime_ms": runtime_ms,
        "exit_status": exit_code,
    }
    return evidence, exit_code


def main() -> int:
    evidence, exit_code = run_probe(synthetic_metadata=None, hold_seconds=None)
    sys.stdout.write(json.dumps(evidence, indent=2, sort_keys=True) + "\n")
    sys.stdout.flush()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
