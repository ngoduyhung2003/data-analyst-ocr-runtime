"""Targeted Acceptance & Windows Security Tests (TL01–TL12) for AB84D-CAS-R01-TRUSTED-LAUNCHER.

Mock-only / isolated workspace tests.
Never creates PATs, calls real GitHub, modifies Runtime R05.3, creates Windows accounts,
elevates privileges, or alters system ACLs outside its disposable temp workspace.
"""
from __future__ import annotations

import ast
import copy
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import registry_schema_v2 as reg2
from durable_permit_journal import (
    JournalMissingError,
    JournalRollbackError,
    JournalTamperError,
    PermitBindingError,
    PermitConsumedError,
    issue_sealed_permit,
    provision_durable_journal,
    register_permit_in_journal,
    verify_journal_integrity,
)
from trusted_launcher import PINNED_IMMUTABLE_SOURCES, TrustedRegistryLauncher
from windows_security_gate import (
    QueueCredentialLeakError,
    SecurityContextError,
    WindowsProcessContext,
    harden_workspace_path_acl,
    inspect_windows_process_context,
    validate_windows_process_context,
    verify_workspace_ntfs_acl_enforcement,
)

SOURCE_DIR = Path(__file__).resolve().parent
R053_MANIFEST = Path(r"D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_3\SHA256SUMS.txt")
EXPECTED_R053_SHA = "962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745"

REPO = "fixture/registry"
BRANCH = "sandbox"
RPATH = "recovery/registry.json"
SIGNING_KEY = b"AB84D_MOCK_TRUSTED_LAUNCHER_KEY_V1"
ISSUED_AT = "2026-12-30T10:00:00Z"
NOW_VALID = "2026-12-30T10:05:00Z"
EXPIRES_AT = "2026-12-30T10:15:00Z"
NOW_EXPIRED = "2026-12-30T10:16:00Z"
NOW_BEFORE_ISSUE = "2026-12-30T09:59:00Z"


def _compute_expected_payload_sha(initial_raw: str, record: dict) -> tuple[str, str]:
    blob_sha = reg2.git_blob_sha1(initial_raw.encode("utf-8"))
    doc = json.loads(initial_raw)
    slices = reg2.extract_raw_record_slices(initial_raw)
    updated, outcome = reg2.append_v2_record(doc, record)
    assert outcome == "NEW"
    serialized = reg2.serialize_registry_preserving_raw_records(updated, slices)
    return blob_sha, reg2.sha256_text(serialized)


class TrustedLauncherAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ctx = inspect_windows_process_context()
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name) / "ws"
        self.ws.mkdir()
        harden_workspace_path_acl(self.ws, self.ctx.user_account)

        self.anchor_dir = Path(self.tmp.name) / "anchor_store"
        self.anchor_dir.mkdir()
        harden_workspace_path_acl(self.anchor_dir, self.ctx.user_account)

        self.journal = self.ws / "permit_journal.db"
        self.anchor = self.anchor_dir / "journal_anchor.json"
        provision_durable_journal(
            self.journal,
            repository=REPO,
            branch=BRANCH,
            path=RPATH,
            anchor_path=self.anchor,
        )
        harden_workspace_path_acl(self.journal, self.ctx.user_account)
        harden_workspace_path_acl(self.anchor, self.ctx.user_account)

        self.initial_raw = reg2.canonical_json(reg2.empty_registry_v2()) + "\n"
        self.record = reg2.make_v2_synthetic_record(
            synthetic_test_id="TL-ACCEPTANCE-001",
            observed_at="2026-12-30T10:00:00Z",
        )
        self.blob_sha, self.payload_sha = _compute_expected_payload_sha(self.initial_raw, self.record)
        self.permit = issue_sealed_permit(
            permit_id="PRM-TL-001",
            repository=REPO,
            branch=BRANCH,
            path=RPATH,
            expected_blob_sha=self.blob_sha,
            payload_sha256=self.payload_sha,
            issued_at=ISSUED_AT,
            expires_at=EXPIRES_AT,
            signing_key=SIGNING_KEY,
        )
        register_permit_in_journal(
            self.journal,
            self.permit,
            signing_key=SIGNING_KEY,
            anchor_path=self.anchor,
        )
        self.launcher = TrustedRegistryLauncher(
            source_dir=SOURCE_DIR,
            expected_user_sid=self.ctx.user_sid,
            expected_user_account=self.ctx.user_account,
            require_non_elevated=True,
            min_integrity_level="MEDIUM",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _read_permit_state(self, permit_id: str = "PRM-TL-001") -> tuple[str, int]:
        con = sqlite3.connect(f"file:{self.journal.as_posix()}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT state, writes_used FROM permits WHERE permit_id=?", (permit_id,)).fetchone()
            return row[0], int(row[1])
        finally:
            con.close()

    # TL01: Valid permit accepted
    def test_tl01_valid_permit_accepted(self) -> None:
        res = self.launcher.launch_mock_append(
            workspace_dir=self.ws,
            journal_path=self.journal,
            anchor_path=self.anchor,
            permit=self.permit,
            record=self.record,
            signing_key=SIGNING_KEY,
            now_utc=NOW_VALID,
            initial_registry_raw=self.initial_raw,
        )
        self.assertEqual(res["returncode"], 0, res)
        self.assertEqual(res["worker_output"]["status"], "MOCK_READBACK_OK")
        self.assertEqual(res["worker_output"]["put_calls"], 1)
        self.assertEqual(res["worker_output"]["raw_sha256"], self.payload_sha)
        self.assertEqual(self._read_permit_state(), ("COMPLETED_VERIFIED", 1))

    # TL02: Tampered payload or tampered permit rejected before synthetic PUT
    def test_tl02_tampered_payload_or_permit_rejected_before_put(self) -> None:
        # Modified record -> payload_sha256 mismatch
        alt_rec = reg2.make_v2_synthetic_record(synthetic_test_id="TL-TAMPERED-REC", observed_at="2026-12-30T10:00:00Z")
        with self.assertRaises(PermitBindingError) as c1:
            self.launcher.launch_mock_append(
                workspace_dir=self.ws,
                journal_path=self.journal,
                anchor_path=self.anchor,
                permit=self.permit,
                record=alt_rec,
                signing_key=SIGNING_KEY,
                now_utc=NOW_VALID,
                initial_registry_raw=self.initial_raw,
            )
        self.assertIn("PERMIT_PAYLOAD_SHA256_MISMATCH", str(c1.exception))
        self.assertEqual(self._read_permit_state(), ("ISSUED", 0))

        # Tampered permit field without valid MAC
        bad_permit = copy.deepcopy(self.permit)
        bad_permit["max_writes"] = 2
        with self.assertRaises(PermitBindingError):
            self.launcher.launch_mock_append(
                workspace_dir=self.ws,
                journal_path=self.journal,
                anchor_path=self.anchor,
                permit=bad_permit,
                record=self.record,
                signing_key=SIGNING_KEY,
                now_utc=NOW_VALID,
                initial_registry_raw=self.initial_raw,
            )
        self.assertEqual(self._read_permit_state(), ("ISSUED", 0))

        # Wrong signing key
        with self.assertRaises((PermitBindingError, JournalTamperError)):
            self.launcher.launch_mock_append(
                workspace_dir=self.ws,
                journal_path=self.journal,
                anchor_path=self.anchor,
                permit=self.permit,
                record=self.record,
                signing_key=b"WRONG_SIGNING_KEY_1234567890",
                now_utc=NOW_VALID,
                initial_registry_raw=self.initial_raw,
            )
        self.assertEqual(self._read_permit_state(), ("ISSUED", 0))

    # TL03: Wrong repository, branch, or path rejected
    def test_tl03_wrong_repository_branch_or_path_rejected(self) -> None:
        for kw, exp_err in (
            ({"repository": "evil/repo"}, "PERMIT_REPOSITORY_MISMATCH"),
            ({"branch": "main"}, "PERMIT_BRANCH_MISMATCH"),
            ({"path": "other/file.json"}, "PERMIT_PATH_MISMATCH"),
        ):
            with self.assertRaises(PermitBindingError) as ctx:
                self.launcher.launch_mock_append(
                    workspace_dir=self.ws,
                    journal_path=self.journal,
                    anchor_path=self.anchor,
                    permit=self.permit,
                    record=self.record,
                    signing_key=SIGNING_KEY,
                    now_utc=NOW_VALID,
                    initial_registry_raw=self.initial_raw,
                    **kw,
                )
            self.assertIn(exp_err, str(ctx.exception))
        self.assertEqual(self._read_permit_state(), ("ISSUED", 0))

    # TL04: Wrong expected Blob SHA rejected
    def test_tl04_wrong_expected_blob_sha_rejected(self) -> None:
        # Modify initial_registry_raw so current remote blob SHA differs from permit's expected_blob_sha
        other_doc = reg2.empty_registry_v2()
        other_doc["revision"] = 5
        stale_raw = reg2.canonical_json(other_doc) + "\n"
        with self.assertRaises(PermitBindingError) as ctx:
            self.launcher.launch_mock_append(
                workspace_dir=self.ws,
                journal_path=self.journal,
                anchor_path=self.anchor,
                permit=self.permit,
                record=self.record,
                signing_key=SIGNING_KEY,
                now_utc=NOW_VALID,
                initial_registry_raw=stale_raw,
            )
        self.assertIn("PERMIT_BLOB_SHA_MISMATCH", str(ctx.exception))
        self.assertEqual(self._read_permit_state(), ("ISSUED", 0))

    # TL05: Expired (or not-yet-valid) permit rejected
    def test_tl05_expired_permit_rejected(self) -> None:
        with self.assertRaises(PermitBindingError) as c1:
            self.launcher.launch_mock_append(
                workspace_dir=self.ws,
                journal_path=self.journal,
                anchor_path=self.anchor,
                permit=self.permit,
                record=self.record,
                signing_key=SIGNING_KEY,
                now_utc=NOW_EXPIRED,
                initial_registry_raw=self.initial_raw,
            )
        self.assertIn("PERMIT_EXPIRED", str(c1.exception))

        with self.assertRaises(PermitBindingError) as c2:
            self.launcher.launch_mock_append(
                workspace_dir=self.ws,
                journal_path=self.journal,
                anchor_path=self.anchor,
                permit=self.permit,
                record=self.record,
                signing_key=SIGNING_KEY,
                now_utc=NOW_BEFORE_ISSUE,
                initial_registry_raw=self.initial_raw,
            )
        self.assertIn("PERMIT_NOT_YET_VALID", str(c2.exception))
        self.assertEqual(self._read_permit_state(), ("ISSUED", 0))

    # TL06: Consumed permit cannot be reused (success, lost_ack HOLD, crash HOLD, concurrent race)
    def test_tl06_consumed_permit_reused_lost_ack_crash_and_concurrent(self) -> None:
        # A. Reuse after success -> denied
        r1 = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=self.permit, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
        )
        self.assertEqual(r1["returncode"], 0)
        r2 = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=self.permit, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
        )
        self.assertEqual(r2["returncode"], 5)
        self.assertIn("PERMIT_ALREADY_CONSUMED_OR_HELD", r2["worker_output"]["reason"])

        # B. Lost ACK -> HOLD_UNCERTAIN (exit 3), restart denied (exit 5), zero retry
        p_lost = issue_sealed_permit(
            permit_id="PRM-TL-LOST", repository=REPO, branch=BRANCH, path=RPATH,
            expected_blob_sha=self.blob_sha, payload_sha256=self.payload_sha,
            issued_at=ISSUED_AT, expires_at=EXPIRES_AT, signing_key=SIGNING_KEY,
        )
        register_permit_in_journal(self.journal, p_lost, signing_key=SIGNING_KEY, anchor_path=self.anchor)
        rl1 = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=p_lost, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw, mode="lost_ack",
        )
        self.assertEqual(rl1["returncode"], 3)
        self.assertEqual(self._read_permit_state("PRM-TL-LOST"), ("HOLD_UNCERTAIN", 1))
        rl2 = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=p_lost, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw, mode="success",
        )
        self.assertEqual(rl2["returncode"], 5)

        # C. Crash mid-flight -> RESERVED_IN_FLIGHT (exit 77), restart denied (exit 5)
        p_crash = issue_sealed_permit(
            permit_id="PRM-TL-CRASH", repository=REPO, branch=BRANCH, path=RPATH,
            expected_blob_sha=self.blob_sha, payload_sha256=self.payload_sha,
            issued_at=ISSUED_AT, expires_at=EXPIRES_AT, signing_key=SIGNING_KEY,
        )
        register_permit_in_journal(self.journal, p_crash, signing_key=SIGNING_KEY, anchor_path=self.anchor)
        rc1 = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=p_crash, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw, mode="crash",
        )
        self.assertEqual(rc1["returncode"], 77)
        self.assertEqual(self._read_permit_state("PRM-TL-CRASH"), ("RESERVED_IN_FLIGHT", 1))
        rc2 = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=p_crash, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw, mode="success",
        )
        self.assertEqual(rc2["returncode"], 5)

        # D. Concurrent workers racing on one permit -> exactly [0, 5]
        p_race = issue_sealed_permit(
            permit_id="PRM-TL-RACE", repository=REPO, branch=BRANCH, path=RPATH,
            expected_blob_sha=self.blob_sha, payload_sha256=self.payload_sha,
            issued_at=ISSUED_AT, expires_at=EXPIRES_AT, signing_key=SIGNING_KEY,
        )
        register_permit_in_journal(self.journal, p_race, signing_key=SIGNING_KEY, anchor_path=self.anchor)
        with ThreadPoolExecutor(2) as ex:
            codes = list(
                ex.map(
                    lambda _: self.launcher.launch_mock_append(
                        workspace_dir=self.ws, journal_path=self.journal, anchor_path=None,
                        permit=p_race, record=self.record, signing_key=SIGNING_KEY,
                        now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
                    )["returncode"],
                    range(2),
                )
            )
        self.assertEqual(sorted(codes), [0, 5])

    # TL07: Missing or tampered journal fails closed (never auto-recreated)
    def test_tl07_missing_or_tampered_journal_fails_closed(self) -> None:
        # A. Direct SQLite tampering: reset consumed permit back to ISSUED without event chain
        r1 = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=self.permit, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
        )
        self.assertEqual(r1["returncode"], 0)
        con = sqlite3.connect(str(self.journal))
        con.execute("UPDATE permits SET state='ISSUED', writes_used=0 WHERE permit_id='PRM-TL-001'")
        con.commit()
        con.close()
        with self.assertRaises(JournalTamperError) as ct:
            verify_journal_integrity(self.journal, signing_key=SIGNING_KEY, anchor_path=self.anchor)
        self.assertIn("PERMIT_STATE_TAMPERED_VS_EVENT_CHAIN", str(ct.exception))

        # B. Missing journal denied & NEVER recreated
        self.journal.unlink()
        with self.assertRaises(JournalMissingError):
            self.launcher.launch_mock_append(
                workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
                permit=self.permit, record=self.record, signing_key=SIGNING_KEY,
                now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
            )
        self.assertFalse(self.journal.exists())

    # TL08: Journal rollback detected with independent anchor & honest limitation without anchor
    def test_tl08_journal_rollback_detection_and_honest_limitation(self) -> None:
        # Snapshot journal BEFORE consumption
        backup_db = Path(self.tmp.name) / "journal_before_consume.bak"
        shutil.copy2(self.journal, backup_db)

        # Consume permit (advances both journal and independent anchor)
        r1 = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=self.permit, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
        )
        self.assertEqual(r1["returncode"], 0)

        # Rollback attack: restore pre-consumption journal.db over current journal.db
        shutil.copy2(backup_db, self.journal)
        harden_workspace_path_acl(self.journal, self.ctx.user_account)

        # With independent anchor -> DETECTED!
        with self.assertRaises(JournalRollbackError) as cr:
            self.launcher.launch_mock_append(
                workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
                permit=self.permit, record=self.record, signing_key=SIGNING_KEY,
                now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
            )
        self.assertIn("JOURNAL_ROLLBACK_DETECTED", str(cr.exception))

        # Without independent anchor -> explicitly reports limitation (never claims immunity)
        no_anchor_info = verify_journal_integrity(self.journal, signing_key=SIGNING_KEY, anchor_path=None)
        self.assertEqual(
            no_anchor_info["rollback_protection_status"],
            "ROLLBACK_UNPROTECTED_NO_INDEPENDENT_ANCHOR",
        )

    # TL09: Queue credentials not inherited
    def test_tl09_queue_credentials_not_inherited(self) -> None:
        contaminated_parent = {
            **os.environ,
            "GITHUB_TOKEN": "QUEUE_FIXTURE",
            "GH_TOKEN": "ghp_QUEUE_FAKE_TOKEN_1234567890",
            "AB84D_QUEUE_PAT": "github_pat_FAKE_QUEUE_SECRET_001",
            "AB84D_QUEUE_REPO": "ai-agent-bridge-queue",
        }
        res = self.launcher.launch_mock_append(
            workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
            permit=self.permit, record=self.record, signing_key=SIGNING_KEY,
            now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
            parent_env=contaminated_parent,
        )
        self.assertEqual(res["returncode"], 0)

        # Direct Queue credential injection into child env MUST fail closed
        with self.assertRaises(QueueCredentialLeakError):
            self.launcher.launch_mock_append(
                workspace_dir=self.ws, journal_path=self.journal, anchor_path=self.anchor,
                permit=self.permit, record=self.record, signing_key=SIGNING_KEY,
                now_utc=NOW_VALID, initial_registry_raw=self.initial_raw,
                inject_child_env_override={"GITHUB_TOKEN": "QUEUE_FIXTURE"},
            )

    # TL10: Windows process identity verified & invalid security context rejected
    def test_tl10_windows_process_identity_verified_and_invalid_rejected(self) -> None:
        whoami_out = subprocess.run(["whoami", "/user"], capture_output=True, text=True, timeout=10).stdout
        self.assertIn(self.ctx.user_sid, whoami_out)
        self.assertEqual(self.ctx.platform, "win32")
        self.assertFalse(self.ctx.is_elevated)
        self.assertEqual(self.ctx.integrity_level, "MEDIUM")

        # Invalid expected SID rejected
        bad_launcher = TrustedRegistryLauncher(
            source_dir=SOURCE_DIR,
            expected_user_sid="S-1-5-21-0-0-0-9999",
        )
        with self.assertRaises(SecurityContextError) as c1:
            bad_launcher.verify_process_context()
        self.assertIn("USER_SID_MISMATCH", str(c1.exception))

        # Elevated token rejected when require_non_elevated=True
        fake_elev = WindowsProcessContext(
            pid=1, ppid=0, executable="python.exe", user_account=self.ctx.user_account,
            user_sid=self.ctx.user_sid, integrity_level="HIGH", integrity_sid="S-1-16-12288",
            is_elevated=True, platform="win32",
        )
        with self.assertRaises(SecurityContextError) as c2:
            validate_windows_process_context(fake_elev, require_non_elevated=True)
        self.assertIn("UNEXPECTED_ELEVATED_PROCESS_DENIED", str(c2.exception))

        # Low integrity rejected
        fake_low = WindowsProcessContext(
            pid=1, ppid=0, executable="python.exe", user_account=self.ctx.user_account,
            user_sid=self.ctx.user_sid, integrity_level="LOW", integrity_sid="S-1-16-4096",
            is_elevated=False, platform="win32",
        )
        with self.assertRaises(SecurityContextError) as c3:
            validate_windows_process_context(fake_low, min_integrity_level="MEDIUM")
        self.assertIn("INTEGRITY_LEVEL_TOO_LOW", str(c3.exception))

    # TL11: Real Windows NTFS ACL access test + honest BLOCKED_OS_IDENTITY_ISOLATION for cross-account
    def test_tl11_real_windows_ntfs_acl_enforcement_and_os_isolation_status(self) -> None:
        probe_dir = Path(self.tmp.name) / "acl_probe_dir"
        probe_dir.mkdir()
        acl_res = verify_workspace_ntfs_acl_enforcement(probe_dir, self.ctx)
        self.assertTrue(acl_res["readonly_ace_blocked_write"])
        self.assertTrue(acl_res["deny_ace_blocked_read"])
        self.assertEqual(acl_res["same_account_ntfs_acl_status"], "PASS_WINDOWS_SCOPED")
        self.assertEqual(acl_res["cross_account_os_identity_status"], "BLOCKED_OS_IDENTITY_ISOLATION")

    # TL12: Zero real network requests + immutable baseline & Runtime R05.3 pins intact
    def test_tl12_zero_real_network_and_immutable_pins(self) -> None:
        for fn in ("windows_security_gate.py", "durable_permit_journal.py", "trusted_worker.py", "trusted_launcher.py"):
            src = (SOURCE_DIR / fn).read_text(encoding="utf-8")
            tree = ast.parse(src)
            imported: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(a.name for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
            self.assertEqual(imported & {"http.client", "requests", "urllib.request", "socket"}, set())

        # Verify immutable core source pins
        for fn, exp_sha in PINNED_IMMUTABLE_SOURCES.items():
            got = hashlib.sha256((SOURCE_DIR / fn).read_bytes()).hexdigest()
            self.assertEqual(got, exp_sha)

        # Verify Runtime R05.3 untouched
        self.assertEqual(hashlib.sha256(R053_MANIFEST.read_bytes()).hexdigest(), EXPECTED_R053_SHA)


if __name__ == "__main__":
    unittest.main(verbosity=2)
