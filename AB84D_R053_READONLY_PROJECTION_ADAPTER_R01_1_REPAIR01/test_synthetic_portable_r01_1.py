"""SYNTHETIC_PORTABLE_TESTS for AB84D-R053-READONLY-PROJECTION-ADAPTER-R01.1.

Runs cleanly in any isolated directory (Windows or Linux) using ONLY the colocated
registry_schema_v2.py dependency and ephemeral temp synthetic fixtures.
Zero developer-specific absolute paths, zero network calls, zero Registry CAS writers.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import runtime_r053_projection_adapter as adapter_mod
from runtime_r053_projection_adapter import (
    AdapterEvidenceError,
    AdapterIntegrityError,
    AdapterSecretHygieneError,
    HostEvidenceConfig,
    LocalRecoveryEvidenceInputs,
    RuntimeR053RecoveryProjectionAdapter,
    open_sqlite_readonly,
)

SYNTH_REPO = "ngoduyhung2003/ai-agent-bridge-proposals"
SYNTH_REPO_ID = 1507366094
SYNTH_ISSUE_NUM = 99
SYNTH_ISSUE_ID = 990000111
SYNTH_TASK = "AB84D-SYNTH-RECOVERY-TEST-001"
SYNTH_COMMENT_BODY = '{"synthetic":true,"task_id":"AB84D-SYNTH-RECOVERY-TEST-001","status":"PASS"}'
SYNTH_BODY_HASH = hashlib.sha256(SYNTH_COMMENT_BODY.encode("utf-8")).hexdigest()
SYNTH_AUTHOR_ID = 151661549
SYNTH_RUN_ID = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
SYNTH_REQ_ID = "ABCD:1234:5678:90AB:CDEF"


def _create_synthetic_ledger(
    path: Path,
    *,
    task: str = SYNTH_TASK,
    issue_id: int = SYNTH_ISSUE_ID,
    body_hash: str = SYNTH_BODY_HASH,
    state: str = "POST_RESERVED",
    comment_id: int | None = None,
) -> Path:
    con = sqlite3.connect(str(path))
    con.execute(
        "CREATE TABLE attempts (task TEXT PRIMARY KEY, issue_id INTEGER NOT NULL, "
        "body_hash TEXT NOT NULL, state TEXT NOT NULL, comment_id INTEGER)"
    )
    con.execute(
        "INSERT INTO attempts VALUES (?, ?, ?, ?, ?)",
        (task, issue_id, body_hash, state, comment_id),
    )
    con.commit()
    con.close()
    return path


def _create_synthetic_diagnostic_journal(
    path: Path,
    *,
    run: str = SYNTH_RUN_ID,
    task: str = SYNTH_TASK,
    issue_number: int = SYNTH_ISSUE_NUM,
    issue_id: int = SYNTH_ISSUE_ID,
    body_sha256: str = SYNTH_BODY_HASH,
    request_id: str | None = SYNTH_REQ_ID,
    comment_id: int | None = None,
    phase: str = "POST_REQUEST_ENTER",
) -> Path:
    con = sqlite3.connect(str(path))
    con.execute(
        """CREATE TABLE events(
            seq INTEGER PRIMARY KEY, run TEXT NOT NULL, task TEXT NOT NULL,
            issue_number INTEGER NOT NULL, issue_id INTEGER NOT NULL, body_sha256 TEXT NOT NULL,
            utc TEXT NOT NULL, phase TEXT NOT NULL, error TEXT, http_status INTEGER,
            request_id TEXT, comment_id INTEGER)"""
    )
    con.execute(
        "INSERT INTO events(run,task,issue_number,issue_id,body_sha256,utc,phase,error,http_status,request_id,comment_id) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            run,
            task,
            issue_number,
            issue_id,
            body_sha256,
            "2026-12-30T06:00:00.000Z",
            phase,
            None,
            201 if comment_id else None,
            request_id,
            comment_id,
        ),
    )
    con.commit()
    con.close()
    return path


def _create_synthetic_overlay(
    path: Path,
    *,
    repo: str = SYNTH_REPO,
    repo_id: int = SYNTH_REPO_ID,
    issue_number: int = SYNTH_ISSUE_NUM,
    issue_id: int = SYNTH_ISSUE_ID,
    task: str = SYNTH_TASK,
    body_hash: str = SYNTH_BODY_HASH,
    state: str = "POST_RESERVED",
    comment_id: int | None = None,
    comments_count: int = 0,
    comment_ids: list[int] | None = None,
    classification: str = "POST_OUTCOME_UNRESOLVED",
) -> Path:
    def canon(x):
        return json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    l_obj = {
        "source": "ORIGINAL_LEDGER",
        "mode": "READ_ONLY",
        "task": task,
        "issue_id": issue_id,
        "body_sha256": body_hash,
        "state": state,
        "comment_id": comment_id,
    }
    g_obj = {
        "source": "GITHUB",
        "repository": repo,
        "repository_id": repo_id,
        "issue_number": issue_number,
        "issue_id": issue_id,
        "issue_state": "open",
        "comments_count": comments_count,
        "comment_ids": comment_ids if comment_ids is not None else [],
        "updated_at": "2026-12-30T06:00:00Z",
    }
    l_raw, g_raw = canon(l_obj), canon(g_obj)
    l_sha = hashlib.sha256(l_raw.encode("utf-8")).hexdigest()
    g_sha = hashlib.sha256(g_raw.encode("utf-8")).hexdigest()
    l_sid, g_sid = f"ORIGINAL_LEDGER:{l_sha}", f"GITHUB:{g_sha}"
    did = hashlib.sha256(f"{l_sid}|{g_sid}|{classification}".encode("utf-8")).hexdigest()

    con = sqlite3.connect(str(path))
    con.executescript(
        """CREATE TABLE snapshots(id TEXT PRIMARY KEY,source TEXT NOT NULL,payload TEXT NOT NULL,sha256 TEXT NOT NULL,observed_at TEXT DEFAULT CURRENT_TIMESTAMP);
           CREATE TABLE decisions(id TEXT PRIMARY KEY,ledger_id TEXT NOT NULL,github_id TEXT NOT NULL,classification TEXT NOT NULL,rationale TEXT NOT NULL,created_at TEXT DEFAULT CURRENT_TIMESTAMP);"""
    )
    con.execute("INSERT INTO snapshots(id,source,payload,sha256) VALUES(?,?,?,?)", (l_sid, "ORIGINAL_LEDGER", l_raw, l_sha))
    con.execute("INSERT INTO snapshots(id,source,payload,sha256) VALUES(?,?,?,?)", (g_sid, "GITHUB", g_raw, g_sha))
    con.execute(
        "INSERT INTO decisions(id,ledger_id,github_id,classification,rationale) VALUES(?,?,?,?,?)",
        (did, l_sid, g_sid, classification, canon({"synthetic": True})),
    )
    con.commit()
    con.close()
    return path


def _create_synthetic_github_readback(
    path: Path,
    *,
    repo: str = SYNTH_REPO,
    repo_id: int = SYNTH_REPO_ID,
    issue_number: int = SYNTH_ISSUE_NUM,
    issue_id: int = SYNTH_ISSUE_ID,
    task: str = SYNTH_TASK,
    comments: list[dict] | None = None,
    extra_fields: dict | None = None,
) -> Path:
    doc = {
        "repository": repo,
        "repository_id": repo_id,
        "issue": {
            "number": issue_number,
            "id": issue_id,
            "state": "open",
            "title": f"[NON-OPERATIONAL RESULT] {task}",
            "updated_at": "2026-12-30T06:00:00Z",
            "body": json.dumps({"task_id": task, "live_authorized": False, "dispatch_authorized": False}),
        },
        "comments": comments if comments is not None else [],
    }
    if extra_fields:
        doc.update(extra_fields)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def _create_synthetic_inspector_json(
    path: Path,
    *,
    task: str = SYNTH_TASK,
    remote_state: str = "NO_COMMENT_CURRENTLY_VISIBLE_POST_OUTCOME_STILL_UNRESOLVED",
    comment_count: int = 0,
    extra_fields: dict | None = None,
) -> Path:
    doc = {
        "task_id": task,
        "mode": "READ_ONLY",
        "ledger": {"integrity_check": "ok", "tables": []},
        "github": {"remote_state": remote_state, "comment_count": comment_count, "comment_metadata": []},
        "recovery_decision": "HOLD_NO_POST",
    }
    if extra_fields:
        doc.update(extra_fields)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


class SyntheticPortableTests(unittest.TestCase):
    """14+ portable synthetic tests requiring zero developer-specific absolute paths."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.td = Path(self.tmp.name)
        # Create a clean synthetic R05.3 manifest dir inside temp so pin verification is exercised portably
        self.synth_r053_root = self.td / "synthetic_r053_root"
        self.synth_r053_root.mkdir()
        manifest_bytes = b"0" * 64 + b"  synthetic_placeholder.txt\n"
        (self.synth_r053_root / "SHA256SUMS.txt").write_bytes(manifest_bytes)
        self.synth_r053_sha = hashlib.sha256(manifest_bytes).hexdigest()

        # Default schema_v2_path MUST resolve automatically to colocated registry_schema_v2.py
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in list(os.environ.keys()):
                if k.startswith("AB84D_"):
                    os.environ.pop(k, None)
            self.adapter = RuntimeR053RecoveryProjectionAdapter(
                r053_root=self.synth_r053_root,
                expected_r053_manifest_sha256=self.synth_r053_sha,
            )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # 1. Colocated default schema loading & SQLite read-only enforcement
    def test_01_colocated_schema_and_sqlite_readonly_enforcement(self) -> None:
        expected_colocated = Path(adapter_mod.__file__).resolve().with_name("registry_schema_v2.py")
        self.assertEqual(self.adapter._schema_path, expected_colocated)

        db = _create_synthetic_ledger(self.td / "ro_check.db")
        before = db.read_bytes()
        con = open_sqlite_readonly(db, "RO_CHECK")
        try:
            self.assertEqual(con.execute("PRAGMA query_only;").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("INSERT INTO attempts VALUES ('X', 1, '0', 'POST_RESERVED', NULL)")
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("CREATE TABLE forbidden (x INT)")
        finally:
            con.close()
        self.assertEqual(db.read_bytes(), before)

    # 2. Synthetic Ledger, Diagnostic Journal & Overlay DBs unchanged before/after
    def test_02_synthetic_sqlite_sources_unchanged_before_after(self) -> None:
        s_led = _create_synthetic_ledger(self.td / "synth_attempts.db")
        s_dj = _create_synthetic_diagnostic_journal(self.td / "publisher-diagnostics-v1.db")
        s_ov = _create_synthetic_overlay(self.td / "recovery-overlay.db")

        led_before, dj_before, ov_before = s_led.read_bytes(), s_dj.read_bytes(), s_ov.read_bytes()
        self.assertEqual(self.adapter.read_original_ledger(s_led)["task_id"], SYNTH_TASK)
        dj_res = self.adapter.read_diagnostic_journal(s_dj)
        self.assertEqual(dj_res["run_id"], SYNTH_RUN_ID)
        self.assertEqual(dj_res["request_ids"], [SYNTH_REQ_ID])
        ov_res = self.adapter.read_overlay_db(s_ov)
        self.assertEqual(ov_res["classification"], "POST_OUTCOME_UNRESOLVED")

        self.assertEqual(s_led.read_bytes(), led_before)
        self.assertEqual(s_dj.read_bytes(), dj_before)
        self.assertEqual(s_ov.read_bytes(), ov_before)

    # 3. Valid synthetic unresolved-POST projection (all 5 local sources)
    def test_03_valid_synthetic_unresolved_post_projection(self) -> None:
        s_led = _create_synthetic_ledger(self.td / "s_attempts.db")
        s_dj = _create_synthetic_diagnostic_journal(self.td / "s_diag.db")
        s_ov = _create_synthetic_overlay(self.td / "s_overlay.db")
        s_gh = _create_synthetic_github_readback(self.td / "s_gh.json")
        s_insp = _create_synthetic_inspector_json(self.td / "s_insp.json")

        res = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(
                original_ledger_db=s_led,
                diagnostic_journal_db=s_dj,
                overlay_db=s_ov,
                inspector_report_json=s_insp,
                github_readback_snapshot_json=s_gh,
            ),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        self.assertEqual(res.record["classification"], "POST_OUTCOME_UNRESOLVED")
        self.assertEqual(res.record["recovery_decision"], "HOLD_NO_POST")
        self.assertIsNone(res.record["comment_id"])
        self.assertEqual(res.record["evidence_refs"]["diagnostic_run_id"], SYNTH_RUN_ID)
        self.assertTrue(res.reconciliation_report["hold_no_post_does_not_prove_post_never_occurred"])
        self.assertFalse(res.authority_granted)

    # 4. Confirmed comment readback (authoritative match) vs unverified comment hold
    def test_04_confirmed_comment_readback_and_unverified_comment_hold(self) -> None:
        led = _create_synthetic_ledger(self.td / "c_led.db", state="POST_RESERVED", comment_id=None)
        cid = 888777666
        gh_auth = _create_synthetic_github_readback(
            self.td / "c_gh_auth.json",
            comments=[{
                "id": cid,
                "body": SYNTH_COMMENT_BODY,
                "user": {"id": SYNTH_AUTHOR_ID},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-{cid}",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
                "updated_at": "2026-12-30T06:01:00Z",
            }],
        )
        res = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(
                original_ledger_db=led,
                github_readback_snapshot_json=gh_auth,
                expected_comment_author_id=SYNTH_AUTHOR_ID,
            ),
            observed_at_utc="2026-12-30T06:02:00Z",
        )
        self.assertEqual(res.record["classification"], "POST_OUTCOME_CONFIRMED_READBACK")
        self.assertEqual(res.record["recovery_decision"], "RECONCILED_NO_RETRY")
        self.assertEqual(res.record["comment_id"], cid)

        gh_unverified = _create_synthetic_github_readback(
            self.td / "c_gh_unver.json",
            comments=[{
                "id": cid,
                "body": "unexpected-body",
                "user": {"id": 999},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-{cid}",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
            }],
        )
        res_hold = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(
                original_ledger_db=led,
                github_readback_snapshot_json=gh_unverified,
                expected_comment_author_id=SYNTH_AUTHOR_ID,
            ),
            observed_at_utc="2026-12-30T06:02:00Z",
        )
        self.assertEqual(res_hold.record["classification"], "COMMENT_PRESENT_REQUIRES_CONTENT_AND_AUTHOR_MATCH")
        self.assertEqual(res_hold.record["recovery_decision"], "HOLD_NO_POST")

    # 5. Missing comment_id rejected when ledger claims READBACK_VERIFIED
    def test_05_missing_comment_id_handling(self) -> None:
        bad_led = _create_synthetic_ledger(self.td / "bad_verified.db", state="READBACK_VERIFIED", comment_id=None)
        with self.assertRaises(AdapterEvidenceError) as ctx:
            self.adapter.read_original_ledger(bad_led)
        self.assertIn("ORIGINAL_LEDGER_VERIFIED_MISSING_COMMENT_ID", str(ctx.exception))

    # 6. Conflicting repository identity -> quarantine
    def test_06_conflicting_repository_identity_quarantined(self) -> None:
        led = _create_synthetic_ledger(self.td / "r_led.db")
        ov = _create_synthetic_overlay(self.td / "r_ov.db", repo_id=111111111)
        gh = _create_synthetic_github_readback(self.td / "r_gh.json", repo_id=SYNTH_REPO_ID)
        res = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, overlay_db=ov, github_readback_snapshot_json=gh),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        self.assertEqual(res.record["classification"], "REMOTE_IDENTITY_MISMATCH")
        self.assertEqual(res.record["recovery_decision"], "QUARANTINE_IDENTITY_MISMATCH")
        self.assertIsNone(res.record["comment_id"])
        self.assertIn("CONFLICT_REPOSITORY_ID:overlay_vs_github", res.reconciliation_report["conflicts"])

    # 7. Conflicting issue identity -> quarantine
    def test_07_conflicting_issue_identity_quarantined(self) -> None:
        led = _create_synthetic_ledger(self.td / "i_led.db", issue_id=SYNTH_ISSUE_ID)
        gh = _create_synthetic_github_readback(self.td / "i_gh.json", issue_id=SYNTH_ISSUE_ID + 1)
        res = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        self.assertEqual(res.record["classification"], "REMOTE_IDENTITY_MISMATCH")
        self.assertEqual(res.record["recovery_decision"], "QUARANTINE_IDENTITY_MISMATCH")
        self.assertIn("CONFLICT_ISSUE_ID:ledger_vs_github", res.reconciliation_report["conflicts"])

    # 8. Conflicting task identity -> quarantine
    def test_08_conflicting_task_identity_quarantined(self) -> None:
        led = _create_synthetic_ledger(self.td / "t_led.db", task=SYNTH_TASK)
        gh = _create_synthetic_github_readback(self.td / "t_gh.json", task="OTHER-TASK-999")
        insp = _create_synthetic_inspector_json(self.td / "t_insp.json", task="THIRD-TASK-888")
        res = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, inspector_report_json=insp, github_readback_snapshot_json=gh),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        self.assertEqual(res.record["classification"], "REMOTE_IDENTITY_MISMATCH")
        self.assertEqual(res.record["recovery_decision"], "QUARANTINE_IDENTITY_MISMATCH")
        self.assertIn("CONFLICT_TASK_ID:github_issue_body_vs_primary", res.reconciliation_report["conflicts"])
        self.assertIn("CONFLICT_TASK_ID:inspector_vs_primary", res.reconciliation_report["conflicts"])

    # 9. Body hash preservation & zero raw body export
    def test_09_body_hash_preserved_without_raw_body_export(self) -> None:
        led = _create_synthetic_ledger(self.td / "bh_led.db")
        cid = 123456
        gh = _create_synthetic_github_readback(
            self.td / "bh_gh.json",
            comments=[{
                "id": cid,
                "body": SYNTH_COMMENT_BODY,
                "user": {"id": SYNTH_AUTHOR_ID},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-{cid}",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
            }],
        )
        res = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(
                original_ledger_db=led,
                github_readback_snapshot_json=gh,
                expected_comment_author_id=SYNTH_AUTHOR_ID,
            ),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        self.assertEqual(res.record["attempt_body_sha256"], SYNTH_BODY_HASH)
        dumped = json.dumps({"record": res.record, "report": res.reconciliation_report})
        self.assertNotIn(SYNTH_COMMENT_BODY, dumped)

    # 10. Raw-body and secret leakage rejection
    def test_10_raw_body_and_secret_leakage_rejected(self) -> None:
        led = _create_synthetic_ledger(self.td / "sec_led.db")
        for idx, bad_extra in enumerate((
            {"github_pat": "github_pat_FAKE_SECRET_1234567890"},
            {"authorization": "Bearer secret_token_value_12345"},
            {"owner_permit": "PRM-SECRET"},
            {"nonce": "nonce-123"},
            {"raw_body": "DO_NOT_EXPORT"},
            {"note": "leaked github_pat_11ABCDEFGH1234567890"},
        )):
            gh = _create_synthetic_github_readback(self.td / f"sec_gh_{idx}.json", extra_fields=bad_extra)
            with self.assertRaises(AdapterSecretHygieneError):
                self.adapter.project_recovery_record(
                    inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh),
                    observed_at_utc="2026-12-30T06:00:00Z",
                )

    # 11. Invalid Schema v2 DTO, missing paths, and malformed configuration fail closed
    def test_11_invalid_schema_v2_dto_and_malformed_config_rejected(self) -> None:
        led = _create_synthetic_ledger(self.td / "inv_led.db")
        gh = _create_synthetic_github_readback(self.td / "inv_gh.json")
        with self.assertRaises(AdapterEvidenceError) as c1:
            self.adapter.project_recovery_record(
                inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh),
                observed_at_utc="not-a-utc-timestamp",
            )
        self.assertIn("SCHEMA_V2_DTO_VALIDATION_FAILED", str(c1.exception))

        # Unconfigured r053_root fails closed when verify_r053_pin=True
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in list(os.environ.keys()):
                if k.startswith("AB84D_"):
                    os.environ.pop(k, None)
            unconfigured = RuntimeR053RecoveryProjectionAdapter()
        with self.assertRaises(AdapterIntegrityError) as c2:
            unconfigured.verify_r053_manifest_pin()
        self.assertIn("R053_ROOT_NOT_CONFIGURED", str(c2.exception))

        # Malformed / whitespace path or malformed SHA-256 pin rejected
        with self.assertRaises(AdapterIntegrityError):
            RuntimeR053RecoveryProjectionAdapter(r053_root="   ")
        with self.assertRaises(AdapterIntegrityError):
            RuntimeR053RecoveryProjectionAdapter(expected_r053_manifest_sha256="not-a-hex-sha")
        with self.assertRaises(AdapterIntegrityError):
            RuntimeR053RecoveryProjectionAdapter(schema_v2_path=self.td / "missing_schema.py")
        with self.assertRaises(AdapterIntegrityError):
            HostEvidenceConfig.from_env({"AB84D_R053_ROOT": "   "})
        with self.assertRaises(AdapterIntegrityError):
            HostEvidenceConfig.from_env({"AB84D_R053_MANIFEST_SHA256": "badpin"})

        # Wrong R05.3 manifest pin rejected
        with self.assertRaises(AdapterIntegrityError):
            self.adapter.verify_r053_manifest_pin(expected_manifest_sha256="f" * 64)

    # 12. Authority flags always false across all classifications
    def test_12_authority_flags_always_false(self) -> None:
        led = _create_synthetic_ledger(self.td / "af_led.db")
        gh_unres = _create_synthetic_github_readback(self.td / "af_gh1.json")
        cid = 555666
        gh_conf = _create_synthetic_github_readback(
            self.td / "af_gh2.json",
            comments=[{
                "id": cid,
                "body": SYNTH_COMMENT_BODY,
                "user": {"id": SYNTH_AUTHOR_ID},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-{cid}",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
            }],
        )
        gh_quar = _create_synthetic_github_readback(self.td / "af_gh3.json", issue_id=SYNTH_ISSUE_ID + 99)

        for gh_path in (gh_unres, gh_conf, gh_quar):
            res = self.adapter.project_recovery_record(
                inputs=LocalRecoveryEvidenceInputs(
                    original_ledger_db=led,
                    github_readback_snapshot_json=gh_path,
                    expected_comment_author_id=SYNTH_AUTHOR_ID,
                ),
                observed_at_utc="2026-12-30T06:00:00Z",
            )
            self.assertEqual(res.record["record_type"], "RECOVERY_METADATA_RECORD")
            self.assertIs(res.record["synthetic"], False)
            self.assertIs(res.record["executable"], False)
            self.assertIs(res.record["live_authorized"], False)
            self.assertIs(res.record["dispatch_authorized"], False)
            self.assertIs(res.authority_granted, False)
            self.assertIs(res.reconciliation_report["retry_authorized"], False)
            self.assertIs(res.reconciliation_report["publication_authorized"], False)

    # 13. Duplicate evidence & supersedes_record_id validation
    def test_13_duplicate_evidence_and_supersedes_validation(self) -> None:
        led = _create_synthetic_ledger(self.td / "dup_led.db")
        gh_unres = _create_synthetic_github_readback(self.td / "dup_gh1.json")
        inp_unres = LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_unres)

        first = self.adapter.project_recovery_record(inputs=inp_unres, observed_at_utc="2026-12-30T06:00:00Z", existing_records=[])
        self.assertEqual(first.duplicate_status, "NEW_CANDIDATE")

        second = self.adapter.project_recovery_record(inputs=inp_unres, observed_at_utc="2026-12-30T06:00:00Z", existing_records=[first.record])
        self.assertEqual(second.duplicate_status, "DUPLICATE")

        conflict = self.adapter.project_recovery_record(inputs=inp_unres, observed_at_utc="2026-12-30T06:05:00Z", existing_records=[first.record])
        self.assertEqual(conflict.duplicate_status, "DUPLICATE_IDENTITY_CONFLICT")

        cid1, cid2 = 1001, 1002
        gh_c1 = _create_synthetic_github_readback(
            self.td / "dup_c1.json",
            comments=[{
                "id": cid1,
                "body": SYNTH_COMMENT_BODY,
                "user": {"id": SYNTH_AUTHOR_ID},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-{cid1}",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
            }],
        )
        gh_c2 = _create_synthetic_github_readback(
            self.td / "dup_c2.json",
            comments=[{
                "id": cid2,
                "body": SYNTH_COMMENT_BODY,
                "user": {"id": SYNTH_AUTHOR_ID},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-{cid2}",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
            }],
        )
        c1 = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_c1, expected_comment_author_id=SYNTH_AUTHOR_ID),
            observed_at_utc="2026-12-30T06:01:00Z",
            supersedes_record_id=first.record_id,
            existing_records=[first.record],
        )
        self.assertEqual(c1.record["supersedes_record_id"], first.record_id)

        c2 = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_c2, expected_comment_author_id=SYNTH_AUTHOR_ID),
            observed_at_utc="2026-12-30T06:02:00Z",
            existing_records=[first.record, c1.record],
        )
        self.assertEqual(c2.duplicate_status, "SEMANTIC_CONFLICT_MULTIPLE_COMMENTS")

        with self.assertRaises(AdapterEvidenceError) as cs:
            self.adapter.project_recovery_record(
                inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_c1, expected_comment_author_id=SYNTH_AUTHOR_ID),
                observed_at_utc="2026-12-30T06:03:00Z",
                supersedes_record_id="f" * 64,
                existing_records=[first.record],
            )
        self.assertIn("SUPERSEDES_TARGET_NOT_FOUND", str(cs.exception))

    # 14. Missing/corrupt evidence, repeated determinism, and static no-transport/no-hardcoded-path guard
    def test_14_corrupt_evidence_determinism_and_no_transport_or_hardcoded_paths(self) -> None:
        # Missing & corrupt evidence fail closed
        with self.assertRaises(AdapterEvidenceError):
            self.adapter.read_original_ledger(self.td / "missing.db")
        corrupt_db = self.td / "corrupt.db"
        corrupt_db.write_bytes(b"NOT A VALID SQLITE FILE")
        with self.assertRaises(AdapterEvidenceError):
            self.adapter.read_original_ledger(corrupt_db)
        corrupt_json = self.td / "corrupt.json"
        corrupt_json.write_text("{broken json", encoding="utf-8")
        with self.assertRaises(AdapterEvidenceError):
            self.adapter.read_github_readback_snapshot(corrupt_json)

        # Repeated projection determinism
        led = _create_synthetic_ledger(self.td / "det_led.db")
        dj = _create_synthetic_diagnostic_journal(self.td / "det_dj.db")
        ov = _create_synthetic_overlay(self.td / "det_ov.db")
        gh = _create_synthetic_github_readback(self.td / "det_gh.json")
        inp = LocalRecoveryEvidenceInputs(
            original_ledger_db=led, diagnostic_journal_db=dj, overlay_db=ov, github_readback_snapshot_json=gh
        )
        runs = [self.adapter.project_recovery_record(inputs=inp, observed_at_utc="2026-12-30T06:00:00Z") for _ in range(3)]
        for r in runs[1:]:
            self.assertEqual(r.record, runs[0].record)
            self.assertEqual(r.record_id, runs[0].record_id)
            self.assertEqual(r.payload_sha256, runs[0].payload_sha256)
            self.assertEqual(r.source_digests, runs[0].source_digests)
            self.assertEqual(r.reconciliation_report, runs[0].reconciliation_report)

        # Static AST & portability check on runtime_r053_projection_adapter.py
        src_path = Path(adapter_mod.__file__)
        src_text = src_path.read_text(encoding="utf-8")
        tree = ast.parse(src_text)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        forbidden_modules = {
            "http", "http.client", "urllib.request", "requests", "socket", "subprocess",
            "launch_operational_controller", "r05_provenance_launch_gate", "operational_authority",
            "github_publisher", "live_publisher_candidate", "standalone_result_publisher",
        }
        self.assertEqual(imported & forbidden_modules, set())
        for forbidden_ref in ("PersistentRegistryV2", "append_v2_record", "append_once", "update_file", "fetch_file", "HTTPSConnection"):
            self.assertNotIn(forbidden_ref, src_text)
        # Zero hardcoded developer-specific Windows paths in adapter source
        self.assertNotIn(r"D:\AI-SYSTEM", src_text)
        self.assertNotIn(r"C:\Users", src_text)

    # 15. Dynamic module loading: sys.modules registration before exec_module, caching & failure cleanup
    def test_15_dynamic_module_loading_registration_caching_and_failure_cleanup(self) -> None:
        import sys

        # A. Successful load registers exact module name in sys.modules (Python 3.13 dataclass compatibility)
        loaded_mod = self.adapter._schema
        self.assertIn(loaded_mod.__name__, sys.modules)
        self.assertIs(sys.modules[loaded_mod.__name__], loaded_mod)
        # Verify dataclass.__module__ resolves to registered module's __dict__ (exact Python 3.13 check)
        dc_cls = loaded_mod.RegistryLocation
        self.assertIsNotNone(sys.modules.get(dc_cls.__module__))
        self.assertIs(sys.modules[dc_cls.__module__], loaded_mod)
        self.assertIn("RegistryLocation", sys.modules[dc_cls.__module__].__dict__)

        # B. Repeated initialization preserves module caching (reuses exact cached module, no duplicate entries)
        before_schema_keys = {k for k in sys.modules if k.startswith("_ab84d_registry_schema_v2_ro_")}
        second_adapter = RuntimeR053RecoveryProjectionAdapter(
            r053_root=self.synth_r053_root,
            expected_r053_manifest_sha256=self.synth_r053_sha,
        )
        self.assertIs(second_adapter._schema, loaded_mod)
        after_schema_keys = {k for k in sys.modules if k.startswith("_ab84d_registry_schema_v2_ro_")}
        self.assertEqual(before_schema_keys, after_schema_keys)

        # C. Simulated Python 3.13 dataclass module-time sys.modules[__name__].__dict__ lookup succeeds
        py313_probe = self.td / "py313_dataclass_probe.py"
        py313_probe.write_text(
            "from __future__ import annotations\n"
            "import sys\n"
            "from dataclasses import dataclass\n"
            "assert sys.modules.get(__name__) is not None\n"
            "assert hasattr(sys.modules[__name__], '__dict__')\n"
            "@dataclass(frozen=True)\n"
            "class ProbeDC:\n"
            "    value: str\n",
            encoding="utf-8",
        )
        probe_sha = hashlib.sha256(py313_probe.read_bytes()).hexdigest()
        probe_mod = adapter_mod._load_schema_v2_module(py313_probe, probe_sha)
        try:
            self.assertIn(probe_mod.__name__, sys.modules)
            self.assertEqual(probe_mod.ProbeDC("ok").value, "ok")
        finally:
            sys.modules.pop(probe_mod.__name__, None)

        # D. Failed module execution cleans up partially registered module from sys.modules
        broken_rt = self.td / "broken_runtime_schema.py"
        broken_rt.write_text(
            "import sys\n"
            "PARTIAL_MARKER = True\n"
            "assert __name__ in sys.modules\n"
            "raise RuntimeError('simulated exec failure')\n",
            encoding="utf-8",
        )
        broken_rt_sha = hashlib.sha256(broken_rt.read_bytes()).hexdigest()
        expected_broken_name = (
            "_ab84d_registry_schema_v2_ro_"
            + hashlib.sha256(f"{broken_rt.resolve()}|{broken_rt_sha}".encode("utf-8")).hexdigest()[:16]
        )
        with self.assertRaises(AdapterIntegrityError) as crt:
            adapter_mod._load_schema_v2_module(broken_rt, broken_rt_sha)
        self.assertIn("SCHEMA_V2_EXEC_FAILED:RuntimeError", str(crt.exception))
        self.assertNotIn(expected_broken_name, sys.modules)

        # E. SyntaxError during module load also fails safely and leaves sys.modules clean
        broken_syn = self.td / "broken_syntax_schema.py"
        broken_syn.write_text("def broken(:\n", encoding="utf-8")
        broken_syn_sha = hashlib.sha256(broken_syn.read_bytes()).hexdigest()
        expected_syn_name = (
            "_ab84d_registry_schema_v2_ro_"
            + hashlib.sha256(f"{broken_syn.resolve()}|{broken_syn_sha}".encode("utf-8")).hexdigest()[:16]
        )
        with self.assertRaises(AdapterIntegrityError) as csyn:
            adapter_mod._load_schema_v2_module(broken_syn, broken_syn_sha)
        self.assertIn("SCHEMA_V2_EXEC_FAILED:SyntaxError", str(csyn.exception))
        self.assertNotIn(expected_syn_name, sys.modules)

        # F. SHA-256 mismatch still fails closed before loading
        with self.assertRaises(AdapterIntegrityError) as cmis:
            adapter_mod._load_schema_v2_module(py313_probe, "0" * 64)
        self.assertIn("SCHEMA_V2_SHA256_MISMATCH", str(cmis.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)
