#!/usr/bin/env python3
"""Thin read-only CLI wrapper for AB84D_RECOVERY_PROJECTION_COMPONENT_R01.

Calls the unmodified RuntimeR053RecoveryProjectionAdapter interface directly.
Reads JSON configuration from --config <file> or stdin.
Emits deterministic JSON on stdout and sanitized diagnostics on stderr only.
Writes zero implicit output files and performs zero network/Registry/Runtime mutations.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

COMPONENT_NAME = "AB84D_RECOVERY_PROJECTION_COMPONENT_R01"
COMPONENT_VERSION = "0.1.0-r01"
SCHEMA_VERSION = 2

# Stable exit codes
EXIT_OK = 0
EXIT_INVALID_INPUT = 2
EXIT_MISSING_REQUIRED_SOURCE = 3
EXIT_IDENTITY_CONFLICT = 4
EXIT_INTEGRITY_FAILURE = 5
EXIT_SCHEMA_VALIDATION_FAILURE = 6
EXIT_SECRET_HYGIENE_FAILURE = 7
EXIT_INTERNAL_ERROR = 10

_ALLOWED_CONFIG_KEYS = frozenset({
    "github_readback_snapshot_json",
    "observed_at_utc",
    "original_ledger_db",
    "diagnostic_journal_db",
    "overlay_db",
    "inspector_report_json",
    "provenance_anchor_json",
    "expected_provenance_anchor_sha256",
    "expected_canonical_provenance_db",
    "expected_comment_author_id",
    "r053_root",
    "expected_r053_manifest_sha256",
    "verify_r053_pin",
    "supersedes_record_id",
    "existing_records",
    "schema_v2_path",
    "expected_schema_v2_sha256",
})


def _emit_err(code_name: str, detail: str) -> None:
    payload = {"error_code": code_name, "detail": detail}
    sys.stderr.write(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n")


def _sha256_file_if_present(path_str: str | None) -> str | None:
    if path_str is None:
        return None
    p = Path(path_str)
    if p.is_symlink() or not p.is_file():
        return None
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _read_config(config_path: str | None) -> dict[str, Any]:
    if config_path is not None:
        p = Path(config_path)
        if p.is_symlink() or not p.is_file():
            raise ValueError(f"CONFIG_FILE_MISSING:{config_path}")
        raw_text = p.read_text(encoding="utf-8")
    else:
        raw_text = sys.stdin.read()
    if not raw_text.strip():
        raise ValueError("EMPTY_JSON_CONFIG")
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        raise ValueError("CONFIG_MUST_BE_JSON_OBJECT")
    unknown = sorted(set(data.keys()) - _ALLOWED_CONFIG_KEYS)
    if unknown:
        raise ValueError(f"UNKNOWN_CONFIG_KEYS:{','.join(unknown)}")
    return data


def _build_source_integrity(
    before: dict[str, str | None],
    after: dict[str, str | None],
) -> tuple[dict[str, dict[str, Any]], list[str], bool]:
    integrity: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    changed_any = False
    for name in sorted(before.keys()):
        b_sha = before[name]
        a_sha = after[name]
        if b_sha is None and a_sha is None:
            status = "MISSING_NOT_VERIFIABLE"
            missing.append(name)
        elif b_sha is not None and a_sha is not None and b_sha == a_sha:
            status = "UNCHANGED_VERIFIED"
        else:
            status = "CHANGED"
            changed_any = True
        integrity[name] = {
            "status": status,
            "before_sha256": b_sha,
            "after_sha256": a_sha,
        }
    return integrity, missing, changed_any


def _cmd_project(args: argparse.Namespace) -> int:
    # Ensure colocated imports work cleanly without polluting caller cwd
    pkg_dir = str(Path(__file__).resolve().parent)
    if pkg_dir not in sys.path:
        sys.path.insert(0, pkg_dir)

    import runtime_r053_projection_adapter as adapter_mod

    try:
        cfg = _read_config(args.config)
    except Exception as exc:
        _emit_err("INVALID_INPUT", type(exc).__name__)
        return EXIT_INVALID_INPUT

    # Required top-level fields
    gh_path = cfg.get("github_readback_snapshot_json")
    observed_at = cfg.get("observed_at_utc")
    if not isinstance(gh_path, str) or not gh_path.strip():
        _emit_err("INVALID_INPUT", "MISSING_github_readback_snapshot_json")
        return EXIT_INVALID_INPUT
    if not isinstance(observed_at, str) or not observed_at.strip():
        _emit_err("INVALID_INPUT", "MISSING_observed_at_utc")
        return EXIT_INVALID_INPUT

    if not Path(gh_path).is_file():
        _emit_err("MISSING_REQUIRED_SOURCE", "github_readback_snapshot_json")
        return EXIT_MISSING_REQUIRED_SOURCE
    if cfg.get("original_ledger_db") is None and cfg.get("overlay_db") is None:
        _emit_err("MISSING_REQUIRED_SOURCE", "original_ledger_db_or_overlay_db")
        return EXIT_MISSING_REQUIRED_SOURCE

    verify_pin = bool(cfg.get("verify_r053_pin", cfg.get("r053_root") is not None))

    # Track before SHA-256 of all known source slots
    tracked_paths: dict[str, str | None] = {
        "github_readback_snapshot_json": gh_path,
        "original_ledger_db": cfg.get("original_ledger_db"),
        "diagnostic_journal_db": cfg.get("diagnostic_journal_db"),
        "overlay_db": cfg.get("overlay_db"),
        "inspector_report_json": cfg.get("inspector_report_json"),
        "provenance_anchor_json": cfg.get("provenance_anchor_json"),
        "expected_canonical_provenance_db": cfg.get("expected_canonical_provenance_db"),
    }
    before_hashes = {k: _sha256_file_if_present(v) for k, v in tracked_paths.items()}

    # If a caller explicitly specified a missing optional/required file path, fail closed
    for k in ("original_ledger_db", "diagnostic_journal_db", "overlay_db", "inspector_report_json", "provenance_anchor_json"):
        if cfg.get(k) is not None and before_hashes[k] is None:
            _emit_err("MISSING_REQUIRED_SOURCE", k)
            return EXIT_MISSING_REQUIRED_SOURCE

    try:
        adapter_kwargs: dict[str, Any] = {}
        if cfg.get("schema_v2_path") is not None:
            adapter_kwargs["schema_v2_path"] = Path(cfg["schema_v2_path"])
        if cfg.get("expected_schema_v2_sha256") is not None:
            adapter_kwargs["expected_schema_v2_sha256"] = cfg["expected_schema_v2_sha256"]
        if cfg.get("r053_root") is not None:
            adapter_kwargs["r053_root"] = Path(cfg["r053_root"])
        if cfg.get("expected_r053_manifest_sha256") is not None:
            adapter_kwargs["expected_r053_manifest_sha256"] = cfg["expected_r053_manifest_sha256"]
        adapter = adapter_mod.RuntimeR053RecoveryProjectionAdapter(**adapter_kwargs)
    except adapter_mod.AdapterIntegrityError as exc:
        _emit_err("INTEGRITY_FAILURE", str(exc).split(":", 1)[0])
        return EXIT_INTEGRITY_FAILURE
    except Exception as exc:
        _emit_err("INTERNAL_ERROR", type(exc).__name__)
        return EXIT_INTERNAL_ERROR

    inputs = adapter_mod.LocalRecoveryEvidenceInputs(
        github_readback_snapshot_json=Path(gh_path),
        original_ledger_db=Path(cfg["original_ledger_db"]) if cfg.get("original_ledger_db") else None,
        diagnostic_journal_db=Path(cfg["diagnostic_journal_db"]) if cfg.get("diagnostic_journal_db") else None,
        overlay_db=Path(cfg["overlay_db"]) if cfg.get("overlay_db") else None,
        inspector_report_json=Path(cfg["inspector_report_json"]) if cfg.get("inspector_report_json") else None,
        provenance_anchor_json=Path(cfg["provenance_anchor_json"]) if cfg.get("provenance_anchor_json") else None,
        expected_provenance_anchor_sha256=cfg.get("expected_provenance_anchor_sha256"),
        expected_canonical_provenance_db=Path(cfg["expected_canonical_provenance_db"]) if cfg.get("expected_canonical_provenance_db") else None,
        expected_comment_author_id=cfg.get("expected_comment_author_id"),
    )

    try:
        res = adapter.project_recovery_record(
            inputs=inputs,
            observed_at_utc=observed_at,
            supersedes_record_id=cfg.get("supersedes_record_id"),
            existing_records=cfg.get("existing_records"),
            verify_r053_pin=verify_pin,
        )
    except adapter_mod.AdapterSecretHygieneError as exc:
        _emit_err("SECRET_HYGIENE_FAILURE", str(exc).split(":", 1)[0])
        return EXIT_SECRET_HYGIENE_FAILURE
    except adapter_mod.AdapterIntegrityError as exc:
        _emit_err("INTEGRITY_FAILURE", str(exc).split(":", 1)[0])
        return EXIT_INTEGRITY_FAILURE
    except adapter_mod.AdapterEvidenceError as exc:
        msg = str(exc)
        if "SCHEMA_V2_DTO_VALIDATION_FAILED" in msg or "SUPERSEDES_" in msg:
            _emit_err("SCHEMA_VALIDATION_FAILURE", msg.split(":", 1)[0])
            return EXIT_SCHEMA_VALIDATION_FAILURE
        if "SOURCE_FILE_MISSING" in msg:
            _emit_err("MISSING_REQUIRED_SOURCE", msg.split(":", 1)[0])
            return EXIT_MISSING_REQUIRED_SOURCE
        _emit_err("SCHEMA_VALIDATION_FAILURE", msg.split(":", 1)[0])
        return EXIT_SCHEMA_VALIDATION_FAILURE
    except Exception as exc:
        _emit_err("INTERNAL_ERROR", type(exc).__name__)
        return EXIT_INTERNAL_ERROR

    after_hashes = {k: _sha256_file_if_present(v) for k, v in tracked_paths.items()}
    source_integrity, missing_sources, changed_any = _build_source_integrity(before_hashes, after_hashes)

    # Comment ID classification rule (separate envelope metadata; core DTO untouched)
    classification = res.record["classification"]
    comment_id = res.record["comment_id"]
    if classification == "POST_OUTCOME_UNRESOLVED" and comment_id is None:
        comment_id_status = "MISSING_OR_NOT_ESTABLISHED"
    elif comment_id is None:
        comment_id_status = "MISSING_OR_NOT_ESTABLISHED"
    else:
        comment_id_status = "ESTABLISHED"

    # Determine execution_status & exit code
    if changed_any:
        execution_status = "INTEGRITY_FAILURE"
        exit_code = EXIT_INTEGRITY_FAILURE
    elif classification == "REMOTE_IDENTITY_MISMATCH":
        execution_status = "IDENTITY_CONFLICT_QUARANTINED"
        exit_code = EXIT_IDENTITY_CONFLICT
    else:
        execution_status = "PROJECTED_PARTIAL" if missing_sources else "PROJECTED_COMPLETE"
        exit_code = EXIT_OK

    envelope = {
        "component_name": COMPONENT_NAME,
        "component_version": COMPONENT_VERSION,
        "schema_version": SCHEMA_VERSION,
        "execution_status": execution_status,
        "record_id": res.record_id,
        "payload_sha256": res.payload_sha256,
        "classification": classification,
        "recovery_decision": res.record["recovery_decision"],
        "comment_id_status": comment_id_status,
        "source_integrity": source_integrity,
        "missing_sources": missing_sources,
        "reconciliation_report": res.reconciliation_report,
        "authority_flags": {
            "synthetic": res.record["synthetic"],
            "executable": res.record["executable"],
            "live_authorized": res.record["live_authorized"],
            "dispatch_authorized": res.record["dispatch_authorized"],
            "authority_granted": res.authority_granted,
        },
        "dto": res.record,
    }
    sys.stdout.write(json.dumps(envelope, sort_keys=True, indent=2) + "\n")
    return exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="recovery_projection_cli.py",
        description="Read-only Recovery Projection Component CLI (AB84D).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p_proj = sub.add_parser("project", help="Project local read-only evidence into a Schema v2 DTO envelope.")
    p_proj.add_argument("--config", default=None, help="Optional path to JSON config file; defaults to stdin.")
    args = parser.parse_args(argv)
    if args.command == "project":
        return _cmd_project(args)
    _emit_err("INVALID_INPUT", "UNKNOWN_COMMAND")
    return EXIT_INVALID_INPUT


if __name__ == "__main__":
    raise SystemExit(main())
