"""Trusted Launcher for AB84D-CAS-R01-TRUSTED-LAUNCHER (Mock-Only / Isolated Development).

Enforces:
1. Immutable source SHA-256 verification (registry_schema_v2.py, github_client.py, cas_binding.py).
2. Real Windows process security context verification (SID, integrity level, non-elevated).
3. Windows NTFS owner SID & DACL verification on source directory, workspace, and journal DB.
4. Pre-launch durable journal integrity & independent anchor rollback verification.
5. Pre-launch sealed permit verification (permit_id, target, expected_blob_sha, payload_sha256,
   operation_type, expiration, one-shot write budget).
6. Strict Registry-vs-Queue environment separation (strips all Queue/GitHub credentials).
7. Isolated subprocess launch passing mock credential & permit via anonymous stdin pipe only.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import registry_schema_v2 as reg2
from durable_permit_journal import (
    verify_journal_integrity,
    verify_sealed_permit,
)
from windows_security_gate import (
    WindowsProcessContext,
    assert_no_queue_credentials_inherited,
    build_isolated_registry_env,
    inspect_windows_path_acl,
    inspect_windows_process_context,
    validate_windows_process_context,
)

PINNED_IMMUTABLE_SOURCES = {
    "registry_schema_v2.py": "18c3018e2dc1126454be81936244e02b999796629800a709e49baf4f2ca41c85",
    "github_client.py": "5daaf9bc54124052a8a692f0f53f4dde4de363f9624eded56e37045cad6feec7",
    "cas_binding.py": "a21fb6f8b0bd40d9d2ecb44239bbfb3c928828948179b8cdadd8cfd8c8c0c196",
}


class LauncherIntegrityError(RuntimeError):
    """Fail-closed source hash or preflight integrity failure."""


class TrustedRegistryLauncher:
    """Trusted Windows launcher isolating Registry mock CAS execution from Queue & live networks."""

    def __init__(
        self,
        *,
        source_dir: Path,
        expected_user_sid: str | None = None,
        expected_user_account: str | None = None,
        require_non_elevated: bool = True,
        min_integrity_level: str = "MEDIUM",
        check_source_acl: bool = True,
    ) -> None:
        self.source_dir = Path(source_dir).resolve(strict=True)
        self.expected_user_sid = expected_user_sid
        self.expected_user_account = expected_user_account
        self.require_non_elevated = require_non_elevated
        self.min_integrity_level = min_integrity_level
        self.check_source_acl = check_source_acl

    def verify_immutable_source_pins(self) -> dict[str, str]:
        verified: dict[str, str] = {}
        for fn, exp_sha in PINNED_IMMUTABLE_SOURCES.items():
            p = self.source_dir / fn
            if not p.is_file() or p.is_symlink():
                raise LauncherIntegrityError(f"SOURCE_PIN_FILE_MISSING:{fn}")
            got = hashlib.sha256(p.read_bytes()).hexdigest()
            if got != exp_sha:
                raise LauncherIntegrityError(f"SOURCE_PIN_MISMATCH:{fn}:expected={exp_sha},actual={got}")
            verified[fn] = got
        worker = self.source_dir / "trusted_worker.py"
        if not worker.is_file() or worker.is_symlink():
            raise LauncherIntegrityError("TRUSTED_WORKER_MISSING")
        verified["trusted_worker.py"] = hashlib.sha256(worker.read_bytes()).hexdigest()
        return verified

    def verify_process_context(self) -> WindowsProcessContext:
        ctx = inspect_windows_process_context()
        validate_windows_process_context(
            ctx,
            expected_user_sid=self.expected_user_sid,
            expected_user_account=self.expected_user_account,
            require_non_elevated=self.require_non_elevated,
            min_integrity_level=self.min_integrity_level,
        )
        return ctx

    def launch_mock_append(
        self,
        *,
        workspace_dir: Path,
        journal_path: Path,
        permit: dict[str, Any],
        record: dict[str, Any],
        signing_key: bytes,
        now_utc: str,
        initial_registry_raw: str,
        repository: str = "fixture/registry",
        branch: str = "sandbox",
        path: str = "recovery/registry.json",
        mock_credential: str = "MOCK_REGISTRY_ONLY",
        mode: str = "success",
        anchor_path: Path | None = None,
        parent_env: dict[str, str] | None = None,
        inject_child_env_override: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        # 1. Verify immutable source pins
        source_hashes = self.verify_immutable_source_pins()

        # 2. Verify Windows process security context
        ctx = self.verify_process_context()

        # 3. Verify NTFS ownership & ACL on workspace, source dir, and journal
        ws_acl = inspect_windows_path_acl(
            Path(workspace_dir), expected_owner_sid=ctx.user_sid, forbid_broad_write=True
        )
        src_acl = (
            inspect_windows_path_acl(self.source_dir, expected_owner_sid=ctx.user_sid, forbid_broad_write=False)
            if self.check_source_acl
            else None
        )

        # 4. Pre-verify durable journal integrity & rollback state BEFORE spawning child
        journal_state = verify_journal_integrity(
            journal_path,
            signing_key=signing_key,
            anchor_path=anchor_path,
            expected_owner_sid=ctx.user_sid,
        )

        # 5. Pre-verify sealed permit binding against current synthetic state BEFORE spawning child
        current_blob_sha = reg2.git_blob_sha1(initial_registry_raw.encode("utf-8"))
        current_doc = json.loads(initial_registry_raw)
        raw_slices = reg2.extract_raw_record_slices(initial_registry_raw)
        updated_doc, outcome = reg2.append_v2_record(current_doc, record)
        if outcome != "NEW":
            raise LauncherIntegrityError(f"PREFLIGHT_APPEND_OUTCOME:{outcome}")
        expected_serialized = reg2.serialize_registry_preserving_raw_records(updated_doc, raw_slices)
        expected_payload_sha256 = reg2.sha256_text(expected_serialized)

        verify_sealed_permit(
            permit,
            signing_key=signing_key,
            now_utc=now_utc,
            expected_repository=repository,
            expected_branch=branch,
            expected_path=path,
            expected_blob_sha=current_blob_sha,
            expected_payload_sha256=expected_payload_sha256,
        )

        # 6. Build Queue-isolated child environment
        child_env = build_isolated_registry_env(parent_env)
        if inject_child_env_override is not None:
            child_env.update(inject_child_env_override)
            assert_no_queue_credentials_inherited(child_env)

        # 7. Spawn isolated worker subprocess via anonymous stdin pipe (zero CLI/env secrets)
        bundle = {
            "mode": mode,
            "mock_credential": mock_credential,
            "expected_user_sid": ctx.user_sid,
            "expected_user_account": ctx.user_account,
            "require_non_elevated": self.require_non_elevated,
            "min_integrity_level": self.min_integrity_level,
            "journal_path": str(Path(journal_path).resolve()),
            "anchor_path": str(Path(anchor_path).resolve()) if anchor_path is not None else None,
            "signing_key_hex": bytes(signing_key).hex(),
            "permit": permit,
            "record": record,
            "now_utc": now_utc,
            "initial_registry_raw": initial_registry_raw,
            "target": {"repository": repository, "branch": branch, "path": path},
        }
        proc = subprocess.run(
            [sys.executable, "-B", str(self.source_dir / "trusted_worker.py")],
            cwd=str(self.source_dir),
            input=json.dumps(bundle),
            text=True,
            capture_output=True,
            env=child_env,
            timeout=20,
        )
        parsed_out = None
        if proc.stdout.strip():
            try:
                parsed_out = json.loads(proc.stdout.strip().splitlines()[-1])
            except Exception:
                parsed_out = {"raw_stdout": proc.stdout.strip()}

        return {
            "returncode": proc.returncode,
            "worker_output": parsed_out,
            "stderr": proc.stderr.strip(),
            "launcher_context": {
                "user_account": ctx.user_account,
                "user_sid": ctx.user_sid,
                "integrity_level": ctx.integrity_level,
                "is_elevated": ctx.is_elevated,
            },
            "workspace_acl_owner_sid": ws_acl["owner_sid"],
            "source_acl_checked": src_acl is not None,
            "journal_rollback_status": journal_state["rollback_protection_status"],
            "source_hashes": source_hashes,
        }
