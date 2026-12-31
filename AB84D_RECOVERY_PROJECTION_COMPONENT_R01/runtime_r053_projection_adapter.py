"""Isolated Read-Only Runtime R05.3 Recovery Projection Adapter Prototype (R01.1-REPAIR01).

TASK_ID: AB84D-R053-READONLY-PROJECTION-ADAPTER-R01.1-REPAIR01
PARENT: AB84D-R053-READONLY-PROJECTION-ADAPTER-R01.1
MODE: MINIMAL PATCH + ISOLATED REGRESSION (READ_ONLY EVIDENCE ACCESS)

Strict boundaries:
- Consumes existing local evidence strictly read-only (SQLite URI ?mode=ro + PRAGMA query_only=ON).
- Reuses accepted Schema v2 validation & hashing functions from colocated registry_schema_v2.py.
- Produces validated, non-executable Schema v2 RECOVERY_METADATA_RECORD DTOs only.
- NEVER imports or invokes Registry CAS writers, GitHub API clients, Runtime R05.3 launchers,
  Operational Queue publishers, AgentAPI, Owner Permits, or LIVE/dispatch paths.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

ENV_SCHEMA_V2_PATH = "AB84D_SCHEMA_V2_PATH"
ENV_R053_ROOT = "AB84D_R053_ROOT"
ENV_R053_MANIFEST_SHA256 = "AB84D_R053_MANIFEST_SHA256"
ENV_ORIGINAL_LEDGER_DB = "AB84D_REAL_ORIGINAL_LEDGER_DB"
ENV_DIAGNOSTIC_JOURNAL_DB = "AB84D_REAL_DIAGNOSTIC_JOURNAL_DB"
ENV_OVERLAY_DB = "AB84D_REAL_OVERLAY_DB"
ENV_OVERLAY_ZIP = "AB84D_REAL_OVERLAY_ZIP"
ENV_INSPECTOR_REPORT_JSON = "AB84D_REAL_INSPECTOR_REPORT_JSON"
ENV_INSPECTOR_ZIP = "AB84D_REAL_INSPECTOR_ZIP"
ENV_GITHUB_SNAPSHOT_JSON = "AB84D_REAL_GITHUB_SNAPSHOT_JSON"
ENV_PROVENANCE_DB = "AB84D_REAL_PROVENANCE_DB"
ENV_PROVENANCE_ANCHOR_JSON = "AB84D_REAL_PROVENANCE_ANCHOR_JSON"
ENV_PROVENANCE_ANCHOR_SHA256 = "AB84D_REAL_PROVENANCE_ANCHOR_SHA256"

DEFAULT_SCHEMA_V2_PATH = Path(__file__).resolve().with_name("registry_schema_v2.py")
EXPECTED_SCHEMA_V2_SHA256 = (
    "18c3018e2dc1126454be81936244e02b999796629800a709e49baf4f2ca41c85"
)
DEFAULT_R053_ROOT: Path | None = None
EXPECTED_R053_MANIFEST_SHA256 = (
    "962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745"
)

HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
HEX32_RE = re.compile(r"^[0-9a-f]{32}$")
GITHUB_REQ_ID_RE = re.compile(r"^[A-Fa-f0-9]{1,16}(?::[A-Fa-f0-9]{1,16}){4}$")
SECRET_VALUE_PATTERNS = (
    re.compile(r"github_pat_[A-Za-z0-9_]+"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{10,}\b"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{10,}", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)
FORBIDDEN_SECRET_KEY_TOKENS = frozenset({"pat", "token", "secret", "nonce", "permit", "authorization", "password", "credential", "credentials"})
FORBIDDEN_RAW_BODY_KEYS = frozenset({"raw_body", "request_body", "comment_body", "raw_comment", "raw_response", "response_body"})


class AdapterError(RuntimeError):
    """Base fail-closed error for RuntimeR053RecoveryProjectionAdapter."""


class AdapterEvidenceError(AdapterError):
    """Missing, corrupt, unreadable, or contract-invalid evidence source."""


class AdapterSecretHygieneError(AdapterError):
    """Detected credential, secret, or raw body leakage risk."""


class AdapterIntegrityError(AdapterError):
    """Source module or Runtime R05.3 manifest integrity pin mismatch."""


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_schema_v2_module(
    schema_path: Path = DEFAULT_SCHEMA_V2_PATH,
    expected_sha256: str = EXPECTED_SCHEMA_V2_SHA256,
) -> Any:
    """Load accepted registry_schema_v2.py strictly for validation/hashing (no CAS writer use).

    Registers the module under spec.name in sys.modules BEFORE exec_module() per standard
    importlib semantics (required by Python 3.13+ dataclass resolution) and cleans up on failure.
    """
    p = Path(schema_path).resolve()
    if not p.is_file() or p.is_symlink():
        raise AdapterIntegrityError(f"SCHEMA_V2_SOURCE_UNAVAILABLE:{p}")
    actual_sha = _sha256_file(p)
    if actual_sha != expected_sha256:
        raise AdapterIntegrityError(
            f"SCHEMA_V2_SHA256_MISMATCH:expected={expected_sha256},actual={actual_sha}"
        )
    cache_key = hashlib.sha256(f"{p}|{actual_sha}".encode("utf-8")).hexdigest()[:16]
    mod_name = f"_ab84d_registry_schema_v2_ro_{cache_key}"
    cached = sys.modules.get(mod_name)
    if cached is not None and getattr(cached, "__file__", None) == str(p):
        return cached

    prev_flag = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location(mod_name, str(p))
        if spec is None or spec.loader is None:
            raise AdapterIntegrityError("SCHEMA_V2_SPEC_LOAD_FAILED")
        mod = importlib.util.module_from_spec(spec)
        prev_mod = sys.modules.get(spec.name)
        sys.modules[spec.name] = mod
        try:
            spec.loader.exec_module(mod)
        except Exception as exc:
            if prev_mod is None:
                sys.modules.pop(spec.name, None)
            else:
                sys.modules[spec.name] = prev_mod
            raise AdapterIntegrityError(
                f"SCHEMA_V2_EXEC_FAILED:{type(exc).__name__}"
            ) from None
        return mod
    finally:
        sys.dont_write_bytecode = prev_flag


def _assert_safe_existing_file(path: Path, label: str) -> Path:
    if not isinstance(path, Path):
        path = Path(path)
    if path.is_symlink():
        raise AdapterEvidenceError(f"SYMLINK_SOURCE_FORBIDDEN:{label}")
    if not path.exists() or not path.is_file():
        raise AdapterEvidenceError(f"SOURCE_FILE_MISSING:{label}")
    resolved = path.resolve(strict=True)
    if resolved.is_symlink():
        raise AdapterEvidenceError(f"SYMLINK_SOURCE_FORBIDDEN:{label}")
    return resolved


def open_sqlite_readonly(path: Path, label: str) -> sqlite3.Connection:
    """Open SQLite strictly via URI mode=ro + PRAGMA query_only=ON + integrity_check."""
    resolved = _assert_safe_existing_file(path, label)
    uri = "file:" + quote(resolved.as_posix(), safe="/:") + "?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=5.0, isolation_level=None)
    except sqlite3.Error as exc:
        raise AdapterEvidenceError(f"SQLITE_RO_OPEN_FAILED:{label}:{type(exc).__name__}") from None
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA query_only = ON;")
        ic = con.execute("PRAGMA integrity_check;").fetchone()
        if not ic or str(ic[0]).lower() != "ok":
            raise AdapterEvidenceError(f"SQLITE_INTEGRITY_FAILED:{label}")
        return con
    except AdapterError:
        con.close()
        raise
    except sqlite3.Error as exc:
        con.close()
        raise AdapterEvidenceError(f"SQLITE_RO_VERIFY_FAILED:{label}:{type(exc).__name__}") from None


def _scan_for_secrets_in_object(obj: Any, *, allow_github_body_fields: bool = False, path_prefix: str = "") -> None:
    """Fail closed if credential patterns or forbidden secret keys appear."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            kl = str(k).lower()
            tokens = set(re.split(r"[^a-z0-9]+", kl))
            if tokens & FORBIDDEN_SECRET_KEY_TOKENS:
                raise AdapterSecretHygieneError(f"FORBIDDEN_SECRET_KEY:{path_prefix}{k}")
            if not allow_github_body_fields and kl in FORBIDDEN_RAW_BODY_KEYS:
                raise AdapterSecretHygieneError(f"FORBIDDEN_RAW_BODY_KEY:{path_prefix}{k}")
            _scan_for_secrets_in_object(
                v,
                allow_github_body_fields=allow_github_body_fields,
                path_prefix=f"{path_prefix}{k}.",
            )
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _scan_for_secrets_in_object(
                item,
                allow_github_body_fields=allow_github_body_fields,
                path_prefix=f"{path_prefix}[{idx}].",
            )
    elif isinstance(obj, str):
        for pat in SECRET_VALUE_PATTERNS:
            if pat.search(obj):
                raise AdapterSecretHygieneError(f"SECRET_VALUE_PATTERN_DETECTED:{path_prefix}")


@dataclass(frozen=True)
class LocalRecoveryEvidenceInputs:
    """Strictly read-only local evidence paths (zero write or network authority)."""

    github_readback_snapshot_json: Path
    original_ledger_db: Path | None = None
    diagnostic_journal_db: Path | None = None
    overlay_db: Path | None = None
    inspector_report_json: Path | None = None
    provenance_anchor_json: Path | None = None
    expected_provenance_anchor_sha256: str | None = None
    expected_canonical_provenance_db: Path | None = None
    expected_comment_author_id: int | None = None


@dataclass(frozen=True)
class RecoveryRecordProjectionResult:
    """Validated, non-executable Schema v2 RECOVERY_METADATA_RECORD projection."""

    record: dict[str, Any]
    record_id: str
    payload_sha256: str
    source_digests: dict[str, str | None]
    reconciliation_report: dict[str, Any]
    duplicate_status: str
    authority_granted: bool = False


@dataclass(frozen=True)
class HostEvidenceConfig:
    """Explicitly configured evidence paths (zero hardcoded developer-specific paths)."""

    r053_root: Path | None = None
    expected_r053_manifest_sha256: str = EXPECTED_R053_MANIFEST_SHA256
    original_ledger_db: Path | None = None
    diagnostic_journal_db: Path | None = None
    overlay_db: Path | None = None
    overlay_zip: Path | None = None
    inspector_report_json: Path | None = None
    inspector_zip: Path | None = None
    github_readback_snapshot_json: Path | None = None
    provenance_db: Path | None = None
    provenance_anchor_json: Path | None = None
    expected_provenance_anchor_sha256: str | None = None

    @staticmethod
    def _env_path(env: dict[str, str], key: str) -> Path | None:
        raw = env.get(key)
        if raw is None:
            return None
        stripped = raw.strip()
        if not stripped:
            raise AdapterIntegrityError(f"MALFORMED_ENV_PATH:{key}")
        return Path(stripped)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "HostEvidenceConfig":
        source = dict(os.environ) if env is None else env
        manifest_pin = source.get(ENV_R053_MANIFEST_SHA256, EXPECTED_R053_MANIFEST_SHA256).strip()
        if not HEX64_RE.fullmatch(manifest_pin):
            raise AdapterIntegrityError("R053_MANIFEST_PIN_MALFORMED")
        anchor_pin = source.get(ENV_PROVENANCE_ANCHOR_SHA256)
        if anchor_pin is not None:
            anchor_pin = anchor_pin.strip()
            if not HEX64_RE.fullmatch(anchor_pin):
                raise AdapterIntegrityError("PROVENANCE_ANCHOR_PIN_MALFORMED")
        return cls(
            r053_root=cls._env_path(source, ENV_R053_ROOT),
            expected_r053_manifest_sha256=manifest_pin,
            original_ledger_db=cls._env_path(source, ENV_ORIGINAL_LEDGER_DB),
            diagnostic_journal_db=cls._env_path(source, ENV_DIAGNOSTIC_JOURNAL_DB),
            overlay_db=cls._env_path(source, ENV_OVERLAY_DB),
            overlay_zip=cls._env_path(source, ENV_OVERLAY_ZIP),
            inspector_report_json=cls._env_path(source, ENV_INSPECTOR_REPORT_JSON),
            inspector_zip=cls._env_path(source, ENV_INSPECTOR_ZIP),
            github_readback_snapshot_json=cls._env_path(source, ENV_GITHUB_SNAPSHOT_JSON),
            provenance_db=cls._env_path(source, ENV_PROVENANCE_DB),
            provenance_anchor_json=cls._env_path(source, ENV_PROVENANCE_ANCHOR_JSON),
            expected_provenance_anchor_sha256=anchor_pin,
        )

    def audit_availability(self) -> dict[str, str]:
        """Truthfully report whether each configured real-host evidence path is present."""
        def _status(p: Path | None, *, expect_dir: bool = False) -> str:
            if p is None:
                return "UNCONFIGURED"
            if p.is_symlink():
                return "SYMLINK_REJECTED"
            ok = p.is_dir() if expect_dir else p.is_file()
            return "AVAILABLE" if ok else "MISSING_ON_HOST"

        return {
            "r053_root": _status(self.r053_root, expect_dir=True),
            "original_ledger_db": _status(self.original_ledger_db),
            "diagnostic_journal_db": _status(self.diagnostic_journal_db),
            "overlay_db": _status(self.overlay_db),
            "overlay_zip": _status(self.overlay_zip),
            "inspector_report_json": _status(self.inspector_report_json),
            "inspector_zip": _status(self.inspector_zip),
            "github_readback_snapshot_json": _status(self.github_readback_snapshot_json),
            "provenance_db": _status(self.provenance_db),
            "provenance_anchor_json": _status(self.provenance_anchor_json),
        }


def _normalize_optional_path(value: Path | str | None, label: str) -> Path | None:
    if value is None:
        return None
    if isinstance(value, str):
        if not value.strip():
            raise AdapterIntegrityError(f"MALFORMED_PATH_CONFIG:{label}")
        return Path(value.strip())
    if isinstance(value, Path):
        if not str(value).strip():
            raise AdapterIntegrityError(f"MALFORMED_PATH_CONFIG:{label}")
        return value
    raise AdapterIntegrityError(f"MALFORMED_PATH_CONFIG:{label}")


class RuntimeR053RecoveryProjectionAdapter:
    """Out-of-band read-only projection adapter producing Schema v2 RECOVERY_METADATA_RECORD DTOs.

    Never writes to any database, file, GitHub, Registry, or Runtime R05.3 directory.
    """

    def __init__(
        self,
        *,
        schema_v2_path: Path | str | None = None,
        expected_schema_v2_sha256: str = EXPECTED_SCHEMA_V2_SHA256,
        r053_root: Path | str | None = None,
        expected_r053_manifest_sha256: str | None = None,
    ) -> None:
        env_schema = os.environ.get(ENV_SCHEMA_V2_PATH)
        resolved_schema = _normalize_optional_path(
            schema_v2_path if schema_v2_path is not None else (env_schema if env_schema is not None else DEFAULT_SCHEMA_V2_PATH),
            "SCHEMA_V2_PATH",
        )
        assert resolved_schema is not None
        if not isinstance(expected_schema_v2_sha256, str) or not HEX64_RE.fullmatch(expected_schema_v2_sha256):
            raise AdapterIntegrityError("SCHEMA_V2_PIN_MALFORMED")

        env_r053 = os.environ.get(ENV_R053_ROOT)
        raw_r053 = r053_root if r053_root is not None else (env_r053 if env_r053 is not None else DEFAULT_R053_ROOT)
        norm_r053 = _normalize_optional_path(raw_r053, "R053_ROOT")

        env_pin = os.environ.get(ENV_R053_MANIFEST_SHA256)
        raw_pin = expected_r053_manifest_sha256 if expected_r053_manifest_sha256 is not None else (
            env_pin if env_pin is not None else EXPECTED_R053_MANIFEST_SHA256
        )
        if not isinstance(raw_pin, str) or not HEX64_RE.fullmatch(raw_pin.strip()):
            raise AdapterIntegrityError("R053_MANIFEST_PIN_MALFORMED")

        self._schema_path = resolved_schema.resolve()
        self._expected_schema_sha = expected_schema_v2_sha256
        self._r053_root: Path | None = norm_r053.resolve() if norm_r053 is not None else None
        self._expected_r053_manifest_sha = raw_pin.strip()
        self._schema = _load_schema_v2_module(self._schema_path, self._expected_schema_sha)

    def _require_r053_root(self, r053_root: Path | str | None = None) -> Path:
        candidate = _normalize_optional_path(r053_root, "R053_ROOT") if r053_root is not None else self._r053_root
        if candidate is None:
            raise AdapterIntegrityError("R053_ROOT_NOT_CONFIGURED")
        if candidate.is_symlink():
            raise AdapterIntegrityError("R053_ROOT_SYMLINK_FORBIDDEN")
        if not candidate.exists() or not candidate.is_dir():
            raise AdapterIntegrityError("R053_ROOT_MISSING_OR_NOT_DIR")
        return candidate.resolve(strict=True)

    def verify_r053_manifest_pin(
        self,
        r053_root: Path | str | None = None,
        expected_manifest_sha256: str | None = None,
    ) -> dict[str, Any]:
        root = self._require_r053_root(r053_root)
        exp = expected_manifest_sha256 if expected_manifest_sha256 is not None else self._expected_r053_manifest_sha
        if not isinstance(exp, str) or not HEX64_RE.fullmatch(exp):
            raise AdapterIntegrityError("R053_MANIFEST_PIN_MALFORMED")
        manifest_path = _assert_safe_existing_file(root / "SHA256SUMS.txt", "R053_MANIFEST")
        actual = _sha256_file(manifest_path)
        if actual != exp:
            raise AdapterIntegrityError(
                f"R053_MANIFEST_SHA256_MISMATCH:expected={exp},actual={actual}"
            )
        return {
            "r053_root": str(root),
            "manifest_path": str(manifest_path),
            "manifest_sha256": actual,
            "verified": True,
        }

    # ---- Individual Strict Read-Only Evidence Readers (Explicit Column Allowlists) ----

    def read_original_ledger(self, db_path: Path, *, task_id: str | None = None) -> dict[str, Any]:
        resolved = _assert_safe_existing_file(db_path, "ORIGINAL_LEDGER")
        file_sha = _sha256_file(resolved)
        con = open_sqlite_readonly(resolved, "ORIGINAL_LEDGER")
        try:
            tables = {
                r[0]
                for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if "attempts" not in tables:
                raise AdapterEvidenceError("ORIGINAL_LEDGER_MISSING_ATTEMPTS_TABLE")
            cols = {r[1] for r in con.execute('PRAGMA table_info("attempts")')}
            required_cols = {"task", "issue_id", "body_hash", "state", "comment_id"}
            if not required_cols.issubset(cols):
                raise AdapterEvidenceError("ORIGINAL_LEDGER_REQUIRED_COLUMNS_MISSING")

            # Explicit column allowlist ONLY — never SELECT *
            if task_id is not None:
                rows = [
                    dict(r)
                    for r in con.execute(
                        "SELECT task, issue_id, body_hash, state, comment_id FROM attempts WHERE task = ?",
                        (task_id,),
                    )
                ]
            else:
                rows = [
                    dict(r)
                    for r in con.execute(
                        "SELECT task, issue_id, body_hash, state, comment_id FROM attempts"
                    )
                ]
        except AdapterError:
            raise
        except sqlite3.Error as exc:
            raise AdapterEvidenceError(f"ORIGINAL_LEDGER_READ_FAILED:{type(exc).__name__}") from None
        finally:
            con.close()

        if len(rows) != 1:
            raise AdapterEvidenceError(f"ORIGINAL_LEDGER_ROW_COUNT_UNEXPECTED:{len(rows)}")
        row = rows[0]
        _scan_for_secrets_in_object(row)
        if not isinstance(row["task"], str) or not row["task"].strip():
            raise AdapterEvidenceError("ORIGINAL_LEDGER_TASK_INVALID")
        if type(row["issue_id"]) is not int or row["issue_id"] <= 0:
            raise AdapterEvidenceError("ORIGINAL_LEDGER_ISSUE_ID_INVALID")
        if not isinstance(row["body_hash"], str) or not HEX64_RE.fullmatch(row["body_hash"]):
            raise AdapterEvidenceError("ORIGINAL_LEDGER_BODY_HASH_INVALID")
        if row["state"] not in ("POST_RESERVED", "READBACK_VERIFIED"):
            raise AdapterEvidenceError(f"ORIGINAL_LEDGER_STATE_INVALID:{row['state']}")
        cid = row["comment_id"]
        if cid is not None and (type(cid) is not int or cid <= 0):
            raise AdapterEvidenceError("ORIGINAL_LEDGER_COMMENT_ID_INVALID")
        if row["state"] == "READBACK_VERIFIED" and cid is None:
            raise AdapterEvidenceError("ORIGINAL_LEDGER_VERIFIED_MISSING_COMMENT_ID")

        canonical_snapshot = {
            "source": "ORIGINAL_LEDGER",
            "mode": "READ_ONLY",
            "task": row["task"],
            "issue_id": row["issue_id"],
            "body_sha256": row["body_hash"],
            "state": row["state"],
            "comment_id": cid,
        }
        snapshot_sha = self._schema.sha256_text(self._schema.canonical_json(canonical_snapshot))
        return {
            "file_sha256": file_sha,
            "snapshot_sha256": snapshot_sha,
            "task_id": row["task"],
            "issue_id": row["issue_id"],
            "body_hash": row["body_hash"],
            "ledger_state": row["state"],
            "comment_id": cid,
        }

    def read_diagnostic_journal(self, db_path: Path, *, task_id: str | None = None) -> dict[str, Any]:
        resolved = _assert_safe_existing_file(db_path, "DIAGNOSTIC_JOURNAL")
        file_sha = _sha256_file(resolved)
        con = open_sqlite_readonly(resolved, "DIAGNOSTIC_JOURNAL")
        try:
            tables = {
                r[0]
                for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if "events" not in tables:
                raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_MISSING_EVENTS_TABLE")
            cols = {r[1] for r in con.execute('PRAGMA table_info("events")')}
            allowlist = {
                "seq", "run", "task", "issue_number", "issue_id", "body_sha256",
                "utc", "phase", "error", "http_status", "request_id", "comment_id",
            }
            if not allowlist.issubset(cols):
                raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_REQUIRED_COLUMNS_MISSING")

            # Explicit column allowlist ONLY
            if task_id is not None:
                rows = [
                    dict(r)
                    for r in con.execute(
                        "SELECT seq, run, task, issue_number, issue_id, body_sha256, "
                        "utc, phase, error, http_status, request_id, comment_id "
                        "FROM events WHERE task = ? ORDER BY seq",
                        (task_id,),
                    )
                ]
            else:
                rows = [
                    dict(r)
                    for r in con.execute(
                        "SELECT seq, run, task, issue_number, issue_id, body_sha256, "
                        "utc, phase, error, http_status, request_id, comment_id "
                        "FROM events ORDER BY seq"
                    )
                ]
        except AdapterError:
            raise
        except sqlite3.Error as exc:
            raise AdapterEvidenceError(f"DIAGNOSTIC_JOURNAL_READ_FAILED:{type(exc).__name__}") from None
        finally:
            con.close()

        if not rows:
            raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_EMPTY")

        _scan_for_secrets_in_object(rows)
        runs = sorted({r["run"] for r in rows})
        tasks = sorted({r["task"] for r in rows})
        issue_numbers = sorted({r["issue_number"] for r in rows})
        issue_ids = sorted({r["issue_id"] for r in rows})
        body_hashes = sorted({r["body_sha256"] for r in rows})
        if len(runs) != 1 or not isinstance(runs[0], str) or not HEX32_RE.fullmatch(runs[0]):
            raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_RUN_ID_AMBIGUOUS_OR_INVALID")
        if len(tasks) != 1 or len(issue_numbers) != 1 or len(issue_ids) != 1 or len(body_hashes) != 1:
            raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_INTERNAL_IDENTITY_INCONSISTENT")
        if not isinstance(body_hashes[0], str) or not HEX64_RE.fullmatch(body_hashes[0]):
            raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_BODY_SHA256_INVALID")

        request_ids = []
        comment_ids = set()
        for r in rows:
            rid = r["request_id"]
            if rid is not None:
                if not isinstance(rid, str) or not GITHUB_REQ_ID_RE.fullmatch(rid):
                    raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_REQUEST_ID_INVALID")
                request_ids.append(rid)
            cid = r["comment_id"]
            if cid is not None:
                if type(cid) is not int or cid <= 0:
                    raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_COMMENT_ID_INVALID")
                comment_ids.add(cid)

        if len(comment_ids) > 1:
            raise AdapterEvidenceError("DIAGNOSTIC_JOURNAL_CONFLICTING_COMMENT_IDS")

        return {
            "file_sha256": file_sha,
            "run_id": runs[0],
            "task_id": tasks[0],
            "issue_number": issue_numbers[0],
            "issue_id": issue_ids[0],
            "body_hash": body_hashes[0],
            "comment_id": next(iter(comment_ids)) if comment_ids else None,
            "request_ids": sorted(set(request_ids)),
            "last_phase": rows[-1]["phase"],
            "event_count": len(rows),
        }

    def read_overlay_db(self, db_path: Path) -> dict[str, Any]:
        resolved = _assert_safe_existing_file(db_path, "OVERLAY_DB")
        file_sha = _sha256_file(resolved)
        con = open_sqlite_readonly(resolved, "OVERLAY_DB")
        try:
            tables = {
                r[0]
                for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )
            }
            if not {"snapshots", "decisions"}.issubset(tables):
                raise AdapterEvidenceError("OVERLAY_DB_MISSING_TABLES")

            # Explicit column allowlists ONLY
            snap_rows = [
                dict(r)
                for r in con.execute("SELECT id, source, payload, sha256 FROM snapshots ORDER BY id")
            ]
            dec_rows = [
                dict(r)
                for r in con.execute(
                    "SELECT id, ledger_id, github_id, classification, rationale FROM decisions ORDER BY id"
                )
            ]
        except AdapterError:
            raise
        except sqlite3.Error as exc:
            raise AdapterEvidenceError(f"OVERLAY_DB_READ_FAILED:{type(exc).__name__}") from None
        finally:
            con.close()

        if not dec_rows:
            raise AdapterEvidenceError("OVERLAY_DB_NO_DECISIONS")
        if len(dec_rows) != 1:
            raise AdapterEvidenceError(f"OVERLAY_DB_AMBIGUOUS_DECISION_COUNT:{len(dec_rows)}")

        snap_by_id: dict[str, dict[str, Any]] = {}
        for sr in snap_rows:
            if self._schema.sha256_text(sr["payload"]) != sr["sha256"]:
                raise AdapterEvidenceError(f"OVERLAY_SNAPSHOT_HASH_MISMATCH:{sr['id']}")
            try:
                parsed = json.loads(sr["payload"])
            except Exception:
                raise AdapterEvidenceError(f"OVERLAY_SNAPSHOT_JSON_INVALID:{sr['id']}") from None
            _scan_for_secrets_in_object(parsed)
            snap_by_id[sr["id"]] = {"source": sr["source"], "sha256": sr["sha256"], "data": parsed}

        dec = dec_rows[0]
        if dec["ledger_id"] not in snap_by_id or dec["github_id"] not in snap_by_id:
            raise AdapterEvidenceError("OVERLAY_DECISION_DANGLING_SNAPSHOT_REF")
        if not HEX64_RE.fullmatch(str(dec["id"])):
            raise AdapterEvidenceError("OVERLAY_DECISION_ID_INVALID")

        l_snap = snap_by_id[dec["ledger_id"]]
        g_snap = snap_by_id[dec["github_id"]]
        ld = l_snap["data"]
        gd = g_snap["data"]

        # Extract allowlisted fields only
        return {
            "file_sha256": file_sha,
            "decision_id": dec["id"],
            "classification": dec["classification"],
            "ledger_snapshot_sha256": l_snap["sha256"],
            "github_snapshot_sha256": g_snap["sha256"],
            "task_id": ld.get("task"),
            "ledger_issue_id": ld.get("issue_id"),
            "body_hash": ld.get("body_sha256"),
            "ledger_state": ld.get("state"),
            "ledger_comment_id": ld.get("comment_id"),
            "source_repo": gd.get("repository"),
            "source_repo_id": gd.get("repository_id"),
            "issue_number": gd.get("issue_number"),
            "github_issue_id": gd.get("issue_id"),
            "comments_count": gd.get("comments_count"),
            "comment_ids": gd.get("comment_ids"),
        }

    def read_inspector_report(self, json_path: Path) -> dict[str, Any]:
        resolved = _assert_safe_existing_file(json_path, "INSPECTOR_REPORT")
        raw_bytes = resolved.read_bytes()
        file_sha = hashlib.sha256(raw_bytes).hexdigest()
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            raise AdapterEvidenceError("INSPECTOR_REPORT_JSON_INVALID") from None
        if not isinstance(data, dict):
            raise AdapterEvidenceError("INSPECTOR_REPORT_NOT_OBJECT")
        _scan_for_secrets_in_object(data)

        gh = data.get("github")
        led = data.get("ledger")
        if not isinstance(gh, dict) or not isinstance(led, dict):
            raise AdapterEvidenceError("INSPECTOR_REPORT_STRUCTURE_INVALID")
        if led.get("integrity_check") != "ok":
            raise AdapterEvidenceError("INSPECTOR_REPORT_LEDGER_INTEGRITY_NOT_OK")

        comment_ids = []
        for cm in gh.get("comment_metadata") or []:
            if isinstance(cm, dict) and type(cm.get("id")) is int and cm["id"] > 0:
                comment_ids.append(cm["id"])

        return {
            "file_sha256": file_sha,
            "task_id": data.get("task_id"),
            "mode": data.get("mode"),
            "remote_state": gh.get("remote_state"),
            "comment_count": gh.get("comment_count"),
            "comment_ids": comment_ids,
            "recovery_decision": data.get("recovery_decision"),
        }

    def read_github_readback_snapshot(
        self,
        json_path: Path,
        *,
        expected_body_hash: str | None = None,
        expected_author_id: int | None = None,
    ) -> dict[str, Any]:
        resolved = _assert_safe_existing_file(json_path, "GITHUB_READBACK_SNAPSHOT")
        raw_bytes = resolved.read_bytes()
        file_sha = hashlib.sha256(raw_bytes).hexdigest()
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except Exception:
            raise AdapterEvidenceError("GITHUB_SNAPSHOT_JSON_INVALID") from None
        if not isinstance(data, dict):
            raise AdapterEvidenceError("GITHUB_SNAPSHOT_NOT_OBJECT")

        # Scan for secret tokens everywhere; raw issue/comment body is allowed ONLY inside input readback for in-memory hashing
        _scan_for_secrets_in_object(data, allow_github_body_fields=True)
        for bad_raw in FORBIDDEN_RAW_BODY_KEYS:
            if bad_raw in data:
                raise AdapterSecretHygieneError(f"FORBIDDEN_RAW_BODY_KEY:{bad_raw}")

        repo = data.get("repository")
        repo_id = data.get("repository_id")
        if not isinstance(repo, str) or not repo.strip() or type(repo_id) is not int or repo_id <= 0:
            raise AdapterEvidenceError("GITHUB_SNAPSHOT_REPO_IDENTITY_INVALID")

        # Format A: Inspector readback ({repository, repository_id, issue: {...}, comments: [...]})
        if isinstance(data.get("issue"), dict):
            issue = data["issue"]
            issue_number = issue.get("number")
            issue_id = issue.get("id")
            if type(issue_number) is not int or issue_number <= 0 or type(issue_id) is not int or issue_id <= 0:
                raise AdapterEvidenceError("GITHUB_SNAPSHOT_ISSUE_IDENTITY_INVALID")
            issue_task_id = None
            raw_issue_body = issue.get("body")
            if isinstance(raw_issue_body, str) and raw_issue_body.strip():
                try:
                    parsed_ib = json.loads(raw_issue_body)
                    if isinstance(parsed_ib, dict) and isinstance(parsed_ib.get("task_id"), str):
                        issue_task_id = parsed_ib["task_id"]
                except Exception:
                    issue_task_id = None

            comments = data.get("comments")
            if not isinstance(comments, list):
                raise AdapterEvidenceError("GITHUB_SNAPSHOT_COMMENTS_NOT_LIST")

            parsed_comments = []
            for c in comments:
                if not isinstance(c, dict) or type(c.get("id")) is not int or c["id"] <= 0:
                    raise AdapterEvidenceError("GITHUB_SNAPSHOT_COMMENT_ENTRY_INVALID")
                c_body = c.get("body")
                c_body_sha = (
                    self._schema.sha256_text(c_body)
                    if isinstance(c_body, str) and len(c_body) > 0
                    else None
                )
                author_id = (c.get("user") or {}).get("id") if isinstance(c.get("user"), dict) else None
                html_url = c.get("html_url")
                issue_url = c.get("issue_url")
                expected_html = f"https://github.com/{repo}/issues/{issue_number}#issuecomment-{c['id']}"
                expected_issue_url = f"https://api.github.com/repos/{repo}/issues/{issue_number}"
                urls_match = (html_url == expected_html) and (issue_url == expected_issue_url)
                author_match = (expected_author_id is None) or (author_id == expected_author_id)
                body_match = (expected_body_hash is not None) and (c_body_sha == expected_body_hash)
                # Raw comment body is NEVER stored in parsed_comments!
                parsed_comments.append({
                    "comment_id": c["id"],
                    "author_id": author_id,
                    "body_sha256": c_body_sha,
                    "urls_match": urls_match,
                    "author_match": author_match,
                    "body_match": body_match,
                    "authoritative_match": bool(body_match and author_match and urls_match),
                })

            return {
                "file_sha256": file_sha,
                "snapshot_format": "INSPECTOR_READBACK",
                "source_repo": repo,
                "source_repo_id": repo_id,
                "issue_number": issue_number,
                "issue_id": issue_id,
                "issue_task_id": issue_task_id,
                "comments_count": len(parsed_comments),
                "comments": parsed_comments,
            }

        # Format B: Overlay snapshot ({source: "GITHUB", repository, repository_id, issue_number, issue_id, comments_count, comment_ids})
        issue_number = data.get("issue_number")
        issue_id = data.get("issue_id")
        comments_count = data.get("comments_count")
        comment_ids = data.get("comment_ids")
        if (
            type(issue_number) is not int
            or issue_number <= 0
            or type(issue_id) is not int
            or issue_id <= 0
            or type(comments_count) is not int
            or comments_count < 0
            or not isinstance(comment_ids, list)
            or len(comment_ids) != comments_count
        ):
            raise AdapterEvidenceError("GITHUB_OVERLAY_SNAPSHOT_INVALID")

        parsed_comments = []
        for cid in comment_ids:
            if type(cid) is not int or cid <= 0:
                raise AdapterEvidenceError("GITHUB_OVERLAY_COMMENT_ID_INVALID")
            parsed_comments.append({
                "comment_id": cid,
                "author_id": None,
                "body_sha256": None,
                "urls_match": False,
                "author_match": False,
                "body_match": False,
                "authoritative_match": False,  # ID-only snapshot cannot prove body/author match
            })

        return {
            "file_sha256": file_sha,
            "snapshot_format": "OVERLAY_GITHUB_SNAPSHOT",
            "source_repo": repo,
            "source_repo_id": repo_id,
            "issue_number": issue_number,
            "issue_id": issue_id,
            "issue_task_id": None,
            "comments_count": comments_count,
            "comments": parsed_comments,
        }

    def read_canonical_provenance_readonly(
        self,
        *,
        anchor_path: Path,
        expected_anchor_sha256: str,
        task_id: str,
        expected_canonical_db_path: Path | None = None,
    ) -> dict[str, Any]:
        """Optional read-only correlation via frozen R05.3 provenance_store_v3.read_provenance_readonly()."""
        root = self._require_r053_root()
        self.verify_r053_manifest_pin(root)
        prov_module_path = _assert_safe_existing_file(
            root / "provenance_store_v3.py", "R053_PROVENANCE_STORE_V3"
        )
        prev_flag = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        r053_str = str(root)
        added_path = False
        try:
            if r053_str not in sys.path:
                sys.path.insert(0, r053_str)
                added_path = True
            prov_sha = _sha256_file(prov_module_path)
            prov_key = hashlib.sha256(f"{prov_module_path}|{prov_sha}".encode("utf-8")).hexdigest()[:16]
            prov_mod_name = f"_ab84d_r053_prov_ro_{prov_key}"
            cached_prov = sys.modules.get(prov_mod_name)
            if cached_prov is not None and getattr(cached_prov, "__file__", None) == str(prov_module_path):
                mod = cached_prov
            else:
                spec = importlib.util.spec_from_file_location(prov_mod_name, str(prov_module_path))
                if spec is None or spec.loader is None:
                    raise AdapterIntegrityError("R053_PROVENANCE_SPEC_LOAD_FAILED")
                mod = importlib.util.module_from_spec(spec)
                prev_mod = sys.modules.get(spec.name)
                sys.modules[spec.name] = mod
                try:
                    spec.loader.exec_module(mod)
                except Exception as exc:
                    if prev_mod is None:
                        sys.modules.pop(spec.name, None)
                    else:
                        sys.modules[spec.name] = prev_mod
                    raise AdapterIntegrityError(
                        f"R053_PROVENANCE_EXEC_FAILED:{type(exc).__name__}"
                    ) from None
            try:
                res = mod.read_provenance_readonly(
                    anchor_path,
                    expected_anchor_sha256=expected_anchor_sha256,
                    task_id=task_id,
                    expected_canonical_db_path=expected_canonical_db_path,
                )
            except mod.ProvenanceError as pexc:
                if str(pexc) == "PROVENANCE_CHAIN_INCOMPLETE":
                    return {
                        "verified": False,
                        "status": "PROVENANCE_CHAIN_INCOMPLETE_NON_OPERATIONAL_OR_UNADMITTED",
                        "anchor_sha256": expected_anchor_sha256,
                        "task_id": task_id,
                        "proposal_present": False,
                        "admission_present": False,
                        "handoff_present": False,
                        "max_handoff_seq": None,
                    }
                raise AdapterEvidenceError(f"PROVENANCE_RO_CORRELATION_FAILED:{pexc}") from None
            # Extract strictly allowlisted non-secret correlation metadata (never permit_id/secrets)
            return {
                "verified": bool(res.get("verified")),
                "status": "PROVENANCE_CHAIN_VERIFIED",
                "anchor_sha256": res.get("anchor_sha256"),
                "provenance_db_uuid": res.get("provenance_db_uuid"),
                "task_id": task_id,
                "proposal_present": res.get("proposal") is not None,
                "admission_present": res.get("admission") is not None,
                "handoff_present": res.get("handoff") is not None,
                "max_handoff_seq": res.get("max_handoff_seq"),
            }
        except AdapterError:
            raise
        except Exception as exc:
            raise AdapterEvidenceError(f"PROVENANCE_RO_CORRELATION_FAILED:{type(exc).__name__}") from None
        finally:
            if added_path and r053_str in sys.path:
                sys.path.remove(r053_str)
            sys.dont_write_bytecode = prev_flag

    # ---- Core Projection & Identity Reconciliation ----

    def project_recovery_record(
        self,
        *,
        inputs: LocalRecoveryEvidenceInputs,
        observed_at_utc: str,
        supersedes_record_id: str | None = None,
        existing_records: list[dict[str, Any]] | None = None,
        verify_r053_pin: bool = True,
    ) -> RecoveryRecordProjectionResult:
        """Reconcile strictly read-only evidence and project one validated Schema v2 DTO."""
        if verify_r053_pin:
            self.verify_r053_manifest_pin()

        # Require at least one local ledger/overlay evidence source alongside GitHub readback
        if inputs.original_ledger_db is None and inputs.overlay_db is None:
            raise AdapterEvidenceError("AT_LEAST_ONE_LEDGER_OR_OVERLAY_SOURCE_REQUIRED")

        ledger = (
            self.read_original_ledger(inputs.original_ledger_db)
            if inputs.original_ledger_db is not None
            else None
        )
        overlay = (
            self.read_overlay_db(inputs.overlay_db)
            if inputs.overlay_db is not None
            else None
        )
        primary_body_hash = (
            ledger["body_hash"]
            if ledger is not None
            else (overlay["body_hash"] if overlay is not None else None)
        )
        github = self.read_github_readback_snapshot(
            inputs.github_readback_snapshot_json,
            expected_body_hash=primary_body_hash,
            expected_author_id=inputs.expected_comment_author_id,
        )
        diag = (
            self.read_diagnostic_journal(inputs.diagnostic_journal_db)
            if inputs.diagnostic_journal_db is not None
            else None
        )
        inspector = (
            self.read_inspector_report(inputs.inspector_report_json)
            if inputs.inspector_report_json is not None
            else None
        )

        # ---- Identity Reconciliation Across All Supplied Sources ----
        conflicts: list[str] = []

        # Primary canonical anchors (never synthesized from filenames)
        source_repo = github["source_repo"]
        source_repo_id = github["source_repo_id"]
        issue_number = github["issue_number"]
        issue_id = ledger["issue_id"] if ledger is not None else github["issue_id"]
        task_id = ledger["task_id"] if ledger is not None else (
            overlay["task_id"] if overlay is not None else github["issue_task_id"]
        )
        attempt_body_sha256 = ledger["body_hash"] if ledger is not None else (
            overlay["body_hash"] if overlay is not None else None
        )
        ledger_state = ledger["ledger_state"] if ledger is not None else (
            overlay["ledger_state"] if overlay is not None else None
        )

        if not task_id or not attempt_body_sha256 or not ledger_state:
            raise AdapterEvidenceError("REQUIRED_CANONICAL_IDENTITY_UNAVAILABLE")

        # Cross-check repository identity
        if overlay is not None:
            if overlay["source_repo"] != source_repo:
                conflicts.append("CONFLICT_REPOSITORY_NAME:overlay_vs_github")
            if overlay["source_repo_id"] != source_repo_id:
                conflicts.append("CONFLICT_REPOSITORY_ID:overlay_vs_github")

        # Cross-check issue_number
        if overlay is not None and overlay["issue_number"] != issue_number:
            conflicts.append("CONFLICT_ISSUE_NUMBER:overlay_vs_github")
        if diag is not None and diag["issue_number"] != issue_number:
            conflicts.append("CONFLICT_ISSUE_NUMBER:diagnostic_vs_github")

        # Cross-check issue_id
        if ledger is not None and github["issue_id"] != ledger["issue_id"]:
            conflicts.append("CONFLICT_ISSUE_ID:ledger_vs_github")
        if overlay is not None:
            if overlay["ledger_issue_id"] != overlay["github_issue_id"]:
                conflicts.append("CONFLICT_ISSUE_ID:overlay_internal")
            if overlay["github_issue_id"] != issue_id:
                conflicts.append("CONFLICT_ISSUE_ID:overlay_vs_primary")
        if diag is not None and diag["issue_id"] != issue_id:
            conflicts.append("CONFLICT_ISSUE_ID:diagnostic_vs_primary")

        # Cross-check task_id
        if github["issue_task_id"] is not None and github["issue_task_id"] != task_id:
            conflicts.append("CONFLICT_TASK_ID:github_issue_body_vs_primary")
        if overlay is not None and overlay["task_id"] != task_id:
            conflicts.append("CONFLICT_TASK_ID:overlay_vs_primary")
        if diag is not None and diag["task_id"] != task_id:
            conflicts.append("CONFLICT_TASK_ID:diagnostic_vs_primary")
        if inspector is not None and inspector["task_id"] != task_id:
            conflicts.append("CONFLICT_TASK_ID:inspector_vs_primary")

        # Cross-check body_hash
        if overlay is not None and overlay["body_hash"] != attempt_body_sha256:
            conflicts.append("CONFLICT_BODY_HASH:overlay_vs_primary")
        if diag is not None and diag["body_hash"] != attempt_body_sha256:
            conflicts.append("CONFLICT_BODY_HASH:diagnostic_vs_primary")

        # Cross-check comment_id consistency across local sources
        ledger_cid = ledger["comment_id"] if ledger is not None else (
            overlay["ledger_comment_id"] if overlay is not None else None
        )
        if ledger is not None and overlay is not None and overlay["ledger_comment_id"] != ledger["comment_id"]:
            conflicts.append("CONFLICT_COMMENT_ID:ledger_vs_overlay")
        if diag is not None and diag["comment_id"] is not None and ledger_cid is not None and diag["comment_id"] != ledger_cid:
            conflicts.append("CONFLICT_COMMENT_ID:diagnostic_vs_ledger")
        if inspector is not None and inspector["remote_state"] == "REMOTE_IDENTITY_MISMATCH":
            conflicts.append("CONFLICT_INSPECTOR_REMOTE_IDENTITY_MISMATCH")

        # Optional canonical provenance correlation (strictly read-only)
        prov_corr = None
        if inputs.provenance_anchor_json is not None:
            if not inputs.expected_provenance_anchor_sha256:
                raise AdapterEvidenceError("PROVENANCE_ANCHOR_SHA256_PIN_REQUIRED")
            prov_corr = self.read_canonical_provenance_readonly(
                anchor_path=inputs.provenance_anchor_json,
                expected_anchor_sha256=inputs.expected_provenance_anchor_sha256,
                task_id=task_id,
                expected_canonical_db_path=inputs.expected_canonical_provenance_db,
            )

        # ---- Classification & Conservative Decision ----
        matched_comments = [c for c in github["comments"] if c["authoritative_match"]]
        all_comment_ids = [c["comment_id"] for c in github["comments"]]

        if conflicts:
            classification = "REMOTE_IDENTITY_MISMATCH"
            recovery_decision = "QUARANTINE_IDENTITY_MISMATCH"
            resolved_comment_id: int | None = None
        elif len(matched_comments) > 1:
            conflicts.append("CONFLICT_MULTIPLE_MATCHING_COMMENTS_ON_GITHUB")
            classification = "REMOTE_IDENTITY_MISMATCH"
            recovery_decision = "QUARANTINE_IDENTITY_MISMATCH"
            resolved_comment_id = None
        elif len(matched_comments) == 1:
            mc = matched_comments[0]
            if ledger_cid is not None and ledger_cid != mc["comment_id"]:
                conflicts.append("CONFLICT_COMMENT_ID:ledger_vs_github_confirmed")
                classification = "REMOTE_IDENTITY_MISMATCH"
                recovery_decision = "QUARANTINE_IDENTITY_MISMATCH"
                resolved_comment_id = None
            elif diag is not None and diag["comment_id"] is not None and diag["comment_id"] != mc["comment_id"]:
                conflicts.append("CONFLICT_COMMENT_ID:diagnostic_vs_github_confirmed")
                classification = "REMOTE_IDENTITY_MISMATCH"
                recovery_decision = "QUARANTINE_IDENTITY_MISMATCH"
                resolved_comment_id = None
            else:
                classification = "POST_OUTCOME_CONFIRMED_READBACK"
                recovery_decision = "RECONCILED_NO_RETRY"
                resolved_comment_id = mc["comment_id"]
        elif github["comments_count"] == 0:
            if ledger_state == "READBACK_VERIFIED" or ledger_cid is not None:
                conflicts.append("CONFLICT_LEDGER_CLAIMS_VERIFIED_BUT_GITHUB_ZERO_COMMENTS")
                classification = "REMOTE_IDENTITY_MISMATCH"
                recovery_decision = "QUARANTINE_IDENTITY_MISMATCH"
                resolved_comment_id = None
            else:
                classification = "POST_OUTCOME_UNRESOLVED"
                recovery_decision = "HOLD_NO_POST"
                resolved_comment_id = None
        else:
            # Comments exist on GitHub but authoritative content+author+URL match was NOT established
            if ledger_state == "READBACK_VERIFIED":
                conflicts.append("CONFLICT_LEDGER_VERIFIED_WITHOUT_AUTHORITATIVE_GITHUB_MATCH")
                classification = "REMOTE_IDENTITY_MISMATCH"
                recovery_decision = "QUARANTINE_IDENTITY_MISMATCH"
                resolved_comment_id = None
            else:
                classification = "COMMENT_PRESENT_REQUIRES_CONTENT_AND_AUTHOR_MATCH"
                recovery_decision = "HOLD_NO_POST"
                resolved_comment_id = all_comment_ids[0]

        # ---- Build Evidence Digest References ----
        evidence_refs = {
            "ledger_snapshot_sha256": (
                ledger["snapshot_sha256"]
                if ledger is not None
                else (overlay["ledger_snapshot_sha256"] if overlay is not None else None)
            ),
            "github_snapshot_sha256": (
                overlay["github_snapshot_sha256"]
                if overlay is not None and github["snapshot_format"] == "OVERLAY_GITHUB_SNAPSHOT"
                else github["file_sha256"]
            ),
            "overlay_decision_id": overlay["decision_id"] if overlay is not None else None,
            "inspector_report_sha256": inspector["file_sha256"] if inspector is not None else None,
            "diagnostic_run_id": diag["run_id"] if diag is not None else None,
        }

        # ---- Validate & Build Schema v2 DTO using accepted registry_schema_v2.py ----
        try:
            dto = self._schema.make_v2_recovery_record(
                source_repo=source_repo,
                source_repo_id=source_repo_id,
                issue_number=issue_number,
                issue_id=issue_id,
                task_id=task_id,
                attempt_body_sha256=attempt_body_sha256,
                comment_id=resolved_comment_id,
                ledger_state=ledger_state,
                classification=classification,
                recovery_decision=recovery_decision,
                evidence_refs=evidence_refs,
                observed_at=observed_at_utc,
                supersedes_record_id=supersedes_record_id,
            )
            self._schema.validate_v2_recovery_record(dto)
        except Exception as exc:
            raise AdapterEvidenceError(f"SCHEMA_V2_DTO_VALIDATION_FAILED:{exc}") from None

        # ---- Supersedes & Duplicate Checking Against Optional Read-Only Prior Records ----
        duplicate_status = "NEW_CANDIDATE"
        if existing_records is not None:
            by_id = {r.get("record_id"): r for r in existing_records if isinstance(r, dict)}
            if supersedes_record_id is not None:
                if supersedes_record_id not in by_id:
                    raise AdapterEvidenceError("SUPERSEDES_TARGET_NOT_FOUND")
                target = by_id[supersedes_record_id]
                same_attempt = (
                    target.get("record_type") == self._schema.RECORD_TYPE_RECOVERY
                    and target.get("source_repo_id") == dto["source_repo_id"]
                    and target.get("issue_number") == dto["issue_number"]
                    and target.get("issue_id") == dto["issue_id"]
                    and target.get("task_id") == dto["task_id"]
                    and target.get("attempt_body_sha256") == dto["attempt_body_sha256"]
                )
                if not same_attempt:
                    raise AdapterEvidenceError("SUPERSEDES_ATTEMPT_MISMATCH")

            if dto["record_id"] in by_id:
                duplicate_status = (
                    "DUPLICATE"
                    if by_id[dto["record_id"]] == dto
                    else "DUPLICATE_IDENTITY_CONFLICT"
                )
            elif dto["classification"] == "POST_OUTCOME_CONFIRMED_READBACK":
                for ex in existing_records:
                    if (
                        isinstance(ex, dict)
                        and ex.get("record_type") == self._schema.RECORD_TYPE_RECOVERY
                        and ex.get("classification") == "POST_OUTCOME_CONFIRMED_READBACK"
                        and ex.get("source_repo_id") == dto["source_repo_id"]
                        and ex.get("issue_number") == dto["issue_number"]
                        and ex.get("issue_id") == dto["issue_id"]
                        and ex.get("task_id") == dto["task_id"]
                        and ex.get("attempt_body_sha256") == dto["attempt_body_sha256"]
                        and ex.get("comment_id") != dto["comment_id"]
                    ):
                        duplicate_status = "SEMANTIC_CONFLICT_MULTIPLE_COMMENTS"
                        break

        # ---- Mandatory Non-Authority & Output Secret Hygiene Final Gate ----
        if (
            dto["record_type"] != "RECOVERY_METADATA_RECORD"
            or dto["synthetic"] is not False
            or dto["executable"] is not False
            or dto["live_authorized"] is not False
            or dto["dispatch_authorized"] is not False
        ):
            raise AdapterEvidenceError("NON_AUTHORITY_INVARIANT_FAILED")

        reconciliation_report = {
            "task_id": task_id,
            "classification": classification,
            "recovery_decision": recovery_decision,
            "duplicate_status": duplicate_status,
            "conflicts": conflicts,
            "hold_no_post_does_not_prove_post_never_occurred": True,
            "retry_authorized": False,
            "publication_authorized": False,
            "sources_present": {
                "original_ledger_db": ledger is not None,
                "diagnostic_journal_db": diag is not None,
                "overlay_db": overlay is not None,
                "inspector_report_json": inspector is not None,
                "github_readback_snapshot_json": True,
                "canonical_provenance_v3": prov_corr is not None,
            },
            "diagnostic_request_ids": diag["request_ids"] if diag is not None else [],
            "provenance_correlation": prov_corr,
        }
        _scan_for_secrets_in_object(dto)
        _scan_for_secrets_in_object(reconciliation_report)

        source_digests = {
            "original_ledger_db_sha256": ledger["file_sha256"] if ledger is not None else None,
            "diagnostic_journal_db_sha256": diag["file_sha256"] if diag is not None else None,
            "overlay_db_sha256": overlay["file_sha256"] if overlay is not None else None,
            "inspector_report_json_sha256": inspector["file_sha256"] if inspector is not None else None,
            "github_readback_snapshot_json_sha256": github["file_sha256"],
        }

        return RecoveryRecordProjectionResult(
            record=dto,
            record_id=dto["record_id"],
            payload_sha256=dto["payload_sha256"],
            source_digests=source_digests,
            reconciliation_report=reconciliation_report,
            duplicate_status=duplicate_status,
            authority_granted=False,
        )
