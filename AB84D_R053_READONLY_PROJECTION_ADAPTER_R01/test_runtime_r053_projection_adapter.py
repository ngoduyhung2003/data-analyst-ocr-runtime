"""Isolated Python test suite for AB84D-R053-READONLY-PROJECTION-ADAPTER-R01.

Covers all 20 required verification cases, clearly distinguishing REAL local read-only
evidence readback from SYNTHETIC test fixtures.
Never mutates Original Ledger, Runtime R05.3, Canonical Provenance DB, or any input ZIP.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

import runtime_r053_projection_adapter as adapter_mod
from runtime_r053_projection_adapter import (
    AdapterEvidenceError,
    AdapterIntegrityError,
    AdapterSecretHygieneError,
    LocalRecoveryEvidenceInputs,
    RuntimeR053RecoveryProjectionAdapter,
    open_sqlite_readonly,
)

REAL_ATTEMPTS_DB = Path(os.environ.get("LOCALAPPDATA", "")) / "AB84D" / "standalone-result-publisher-r01" / "attempts.db"
REAL_PROVENANCE_DB = Path(r"D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\provenance.db")
REAL_PROVENANCE_ANCHOR = Path(r"D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\PROVENANCE_ANCHOR.json")
REAL_PROVENANCE_ANCHOR_SHA256 = "4cbbcf36656f8d102611214a41a2cff93b45fbc4cbadb7acc74afc9c81018cd0"
R053_ROOT = Path(r"D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_3")
R053_MANIFEST = R053_ROOT / "SHA256SUMS.txt"
R053_MANIFEST_SHA256 = "962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745"

OVERLAY_ZIP = Path(r"C:\Users\Asus-FPT\Downloads\AB84D_PUBLICATION_RECOVERY_OVERLAY_R01.zip")
INSPECTOR_ZIP = Path(r"C:\Users\Asus-FPT\Downloads\AB84D_RECOVERY_INSPECTOR_R01.zip")
OVERLAY_ZIP_SHA256 = "8972de644751c94ee7c21df44ddf50ec5fec6da0739e88d983fd74e93108cc65"
INSPECTOR_ZIP_SHA256 = "4cf9f400fa2911659031c8d6115af7eb07aa15a61040d88765e710ef07d44643"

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


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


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
        (run, task, issue_number, issue_id, body_sha256, "2026-12-30T06:00:00.000Z", phase, None, 201 if comment_id else None, request_id, comment_id),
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


class RuntimeR053ProjectionAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = RuntimeR053RecoveryProjectionAdapter()
        self.tmp = tempfile.TemporaryDirectory()
        self.td = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    # 1. SQLite read-only enforcement
    def test_01_sqlite_readonly_enforcement(self) -> None:
        db = _create_synthetic_ledger(self.td / "ro_check.db")
        before = db.read_bytes()
        con = open_sqlite_readonly(db, "RO_CHECK")
        try:
            qo = con.execute("PRAGMA query_only;").fetchone()[0]
            self.assertEqual(qo, 1)
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("INSERT INTO attempts VALUES ('X', 1, '0', 'POST_RESERVED', NULL)")
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("CREATE TABLE forbidden (x INT)")
        finally:
            con.close()
        self.assertEqual(db.read_bytes(), before)

    # 2. Original Ledger unchanged before/after (BOTH real host attempts.db AND synthetic)
    def test_02_original_ledger_unchanged_before_after(self) -> None:
        # Synthetic ledger
        s_db = _create_synthetic_ledger(self.td / "synth_attempts.db")
        s_before = s_db.read_bytes()
        s_rec = self.adapter.read_original_ledger(s_db)
        self.assertEqual(s_rec["task_id"], SYNTH_TASK)
        self.assertEqual(s_db.read_bytes(), s_before)

        # REAL host Original Ledger (read-only)
        self.assertTrue(REAL_ATTEMPTS_DB.is_file(), f"Missing real Original Ledger: {REAL_ATTEMPTS_DB}")
        real_before = REAL_ATTEMPTS_DB.read_bytes()
        real_sha_before = _sha256(REAL_ATTEMPTS_DB)
        real_rec = self.adapter.read_original_ledger(REAL_ATTEMPTS_DB)
        self.assertEqual(real_rec["task_id"], "AB84D-R053-MANIFEST-INTEGRITY-R01")
        self.assertEqual(real_rec["issue_id"], 7331443270)
        self.assertEqual(real_rec["body_hash"], "d1199bbc78cfe11b1137574573cf43c36d1ad2afd21447df4bed8278a0588532")
        self.assertEqual(real_rec["ledger_state"], "POST_RESERVED")
        self.assertIsNone(real_rec["comment_id"])
        self.assertEqual(REAL_ATTEMPTS_DB.read_bytes(), real_before)
        self.assertEqual(_sha256(REAL_ATTEMPTS_DB), real_sha_before)

    # 3. Diagnostic Journal unchanged before/after (synthetic fixture)
    def test_03_diagnostic_journal_unchanged_before_after(self) -> None:
        dj = _create_synthetic_diagnostic_journal(self.td / "publisher-diagnostics-v1.db")
        before = dj.read_bytes()
        res = self.adapter.read_diagnostic_journal(dj)
        self.assertEqual(res["run_id"], SYNTH_RUN_ID)
        self.assertEqual(res["request_ids"], [SYNTH_REQ_ID])
        self.assertEqual(dj.read_bytes(), before)

    # 4. Overlay DB unchanged before/after (REAL overlay bytes from immutable ZIP)
    def test_04_overlay_db_unchanged_before_after(self) -> None:
        zip_sha_before = _sha256(OVERLAY_ZIP)
        self.assertEqual(zip_sha_before, OVERLAY_ZIP_SHA256)
        with zipfile.ZipFile(OVERLAY_ZIP, "r") as zf:
            ov_bytes = zf.read("recovery-overlay.db")
        ov_path = self.td / "recovery-overlay.db"
        ov_path.write_bytes(ov_bytes)
        res = self.adapter.read_overlay_db(ov_path)
        self.assertEqual(res["classification"], "POST_OUTCOME_UNRESOLVED")
        self.assertEqual(res["task_id"], "AB84D-R053-MANIFEST-INTEGRITY-R01")
        self.assertEqual(ov_path.read_bytes(), ov_bytes)
        self.assertEqual(_sha256(OVERLAY_ZIP), OVERLAY_ZIP_SHA256)

    # 5. Runtime R05.3 manifest unchanged + real Canonical Provenance V3 read-only correlation
    def test_05_runtime_r053_manifest_and_canonical_provenance_unchanged(self) -> None:
        r053_before = _sha256(R053_MANIFEST)
        self.assertEqual(r053_before, R053_MANIFEST_SHA256)
        prov_db_before = REAL_PROVENANCE_DB.read_bytes()
        anchor_before = REAL_PROVENANCE_ANCHOR.read_bytes()

        pin_res = self.adapter.verify_r053_manifest_pin()
        self.assertTrue(pin_res["verified"])

        corr_non_op = self.adapter.read_canonical_provenance_readonly(
            anchor_path=REAL_PROVENANCE_ANCHOR,
            expected_anchor_sha256=REAL_PROVENANCE_ANCHOR_SHA256,
            task_id="AB84D-R053-MANIFEST-INTEGRITY-R01",
            expected_canonical_db_path=REAL_PROVENANCE_DB,
        )
        self.assertEqual(corr_non_op["anchor_sha256"], REAL_PROVENANCE_ANCHOR_SHA256)
        self.assertEqual(corr_non_op["status"], "PROVENANCE_CHAIN_INCOMPLETE_NON_OPERATIONAL_OR_UNADMITTED")
        self.assertFalse(corr_non_op["proposal_present"])

        corr_op = self.adapter.read_canonical_provenance_readonly(
            anchor_path=REAL_PROVENANCE_ANCHOR,
            expected_anchor_sha256=REAL_PROVENANCE_ANCHOR_SHA256,
            task_id="AB84D-R05-1-INTEGRATED-PILOT-R02",
            expected_canonical_db_path=REAL_PROVENANCE_DB,
        )
        self.assertTrue(corr_op["verified"])
        self.assertEqual(corr_op["status"], "PROVENANCE_CHAIN_VERIFIED")
        self.assertTrue(corr_op["proposal_present"])
        self.assertTrue(corr_op["admission_present"])
        self.assertTrue(corr_op["handoff_present"])
        self.assertNotIn("permit_id", corr_op)

        self.assertEqual(_sha256(R053_MANIFEST), R053_MANIFEST_SHA256)
        self.assertEqual(REAL_PROVENANCE_DB.read_bytes(), prov_db_before)
        self.assertEqual(REAL_PROVENANCE_ANCHOR.read_bytes(), anchor_before)
        self.assertFalse(any(R053_ROOT.rglob("__pycache__")))

    # 6. Valid synthetic unresolved-POST evidence + REAL Issue #6 readback projection
    def test_06_valid_synthetic_unresolved_post_and_real_issue6_readback(self) -> None:
        # Part A: SYNTHETIC unresolved-POST fixture with all 5 local evidence sources
        s_led = _create_synthetic_ledger(self.td / "s_attempts.db")
        s_dj = _create_synthetic_diagnostic_journal(self.td / "s_diag.db")
        s_ov = _create_synthetic_overlay(self.td / "s_overlay.db")
        s_gh = _create_synthetic_github_readback(self.td / "s_gh.json")
        s_insp = _create_synthetic_inspector_json(self.td / "s_insp.json")

        res_synth = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(
                original_ledger_db=s_led,
                diagnostic_journal_db=s_dj,
                overlay_db=s_ov,
                inspector_report_json=s_insp,
                github_readback_snapshot_json=s_gh,
            ),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        self.assertEqual(res_synth.record["classification"], "POST_OUTCOME_UNRESOLVED")
        self.assertEqual(res_synth.record["recovery_decision"], "HOLD_NO_POST")
        self.assertIsNone(res_synth.record["comment_id"])
        self.assertEqual(res_synth.record["evidence_refs"]["diagnostic_run_id"], SYNTH_RUN_ID)
        self.assertTrue(res_synth.reconciliation_report["hold_no_post_does_not_prove_post_never_occurred"])
        self.assertFalse(res_synth.authority_granted)

        # Part B: REAL host Issue #6 evidence (real attempts.db + real Overlay DB + real GitHub snapshot + real Provenance V3 RO)
        # Note: real publisher-diagnostics-v1.db and real pre-generated inspector JSON are absent on host -> None
        with zipfile.ZipFile(OVERLAY_ZIP, "r") as zf:
            real_ov = self.td / "real_overlay.db"
            real_ov.write_bytes(zf.read("recovery-overlay.db"))
        with zipfile.ZipFile(INSPECTOR_ZIP, "r") as zf:
            real_gh = self.td / "real_gh_issue6.json"
            real_gh.write_bytes(zf.read("github_issue6_readback_2026-12-29.json"))

        res_real = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(
                original_ledger_db=REAL_ATTEMPTS_DB,
                diagnostic_journal_db=None,
                overlay_db=real_ov,
                inspector_report_json=None,
                github_readback_snapshot_json=real_gh,
                provenance_anchor_json=REAL_PROVENANCE_ANCHOR,
                expected_provenance_anchor_sha256=REAL_PROVENANCE_ANCHOR_SHA256,
                expected_canonical_provenance_db=REAL_PROVENANCE_DB,
            ),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        self.assertEqual(res_real.record["task_id"], "AB84D-R053-MANIFEST-INTEGRITY-R01")
        self.assertEqual(res_real.record["issue_number"], 6)
        self.assertEqual(res_real.record["issue_id"], 7331443270)
        self.assertEqual(res_real.record["classification"], "POST_OUTCOME_UNRESOLVED")
        self.assertEqual(res_real.record["recovery_decision"], "HOLD_NO_POST")
        self.assertIsNone(res_real.record["comment_id"])
        self.assertIsNone(res_real.record["evidence_refs"]["diagnostic_run_id"])
        self.assertEqual(res_real.reconciliation_report["conflicts"], [])
        self.assertEqual(_sha256(INSPECTOR_ZIP), INSPECTOR_ZIP_SHA256)

    # 7. Confirmed comment readback (authoritative match) vs unverified comment hold
    def test_07_confirmed_comment_readback_and_unverified_comment_hold(self) -> None:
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

        # Unverified comment (wrong author or body) -> HOLD_NO_POST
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

    # 8. Missing comment_id (valid for POST_RESERVED, rejected for READBACK_VERIFIED)
    def test_08_missing_comment_id_handling(self) -> None:
        bad_led = _create_synthetic_ledger(self.td / "bad_verified.db", state="READBACK_VERIFIED", comment_id=None)
        with self.assertRaises(AdapterEvidenceError) as ctx:
            self.adapter.read_original_ledger(bad_led)
        self.assertIn("ORIGINAL_LEDGER_VERIFIED_MISSING_COMMENT_ID", str(ctx.exception))

    # 9. Conflicting repository identity -> quarantine
    def test_09_conflicting_repository_identity_quarantined(self) -> None:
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

    # 10. Conflicting issue identity -> quarantine
    def test_10_conflicting_issue_identity_quarantined(self) -> None:
        led = _create_synthetic_ledger(self.td / "i_led.db", issue_id=SYNTH_ISSUE_ID)
        gh = _create_synthetic_github_readback(self.td / "i_gh.json", issue_id=SYNTH_ISSUE_ID + 1)
        res = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        self.assertEqual(res.record["classification"], "REMOTE_IDENTITY_MISMATCH")
        self.assertEqual(res.record["recovery_decision"], "QUARANTINE_IDENTITY_MISMATCH")
        self.assertIn("CONFLICT_ISSUE_ID:ledger_vs_github", res.reconciliation_report["conflicts"])

    # 11. Conflicting task identity -> quarantine
    def test_11_conflicting_task_identity_quarantined(self) -> None:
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

    # 12. Body hash preservation & zero raw body export
    def test_12_body_hash_preserved_without_raw_body_export(self) -> None:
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

    # 13. Raw-body and secret leakage rejection
    def test_13_raw_body_and_secret_leakage_rejected(self) -> None:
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

    # 14. Invalid Schema v2 DTO rejection
    def test_14_invalid_schema_v2_dto_rejected(self) -> None:
        led = _create_synthetic_ledger(self.td / "inv_led.db")
        gh = _create_synthetic_github_readback(self.td / "inv_gh.json")
        # Invalid timestamp fails Schema v2 validation
        with self.assertRaises(AdapterEvidenceError) as c1:
            self.adapter.project_recovery_record(
                inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh),
                observed_at_utc="not-a-utc-timestamp",
            )
        self.assertIn("SCHEMA_V2_DTO_VALIDATION_FAILED", str(c1.exception))

        # Tampered R05.3 manifest pin fails closed
        with self.assertRaises(AdapterIntegrityError):
            self.adapter.verify_r053_manifest_pin(expected_manifest_sha256="0" * 64)

    # 15. Authority flags always false across all classifications
    def test_15_authority_flags_always_false(self) -> None:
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

    # 16. Duplicate evidence detection
    def test_16_duplicate_evidence_detection(self) -> None:
        led = _create_synthetic_ledger(self.td / "dup_led.db")
        gh = _create_synthetic_github_readback(self.td / "dup_gh.json")
        inp = LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh)

        first = self.adapter.project_recovery_record(inputs=inp, observed_at_utc="2026-12-30T06:00:00Z", existing_records=[])
        self.assertEqual(first.duplicate_status, "NEW_CANDIDATE")

        second = self.adapter.project_recovery_record(inputs=inp, observed_at_utc="2026-12-30T06:00:00Z", existing_records=[first.record])
        self.assertEqual(second.duplicate_status, "DUPLICATE")

        # Same identity, different observed_at -> DUPLICATE_IDENTITY_CONFLICT
        conflict = self.adapter.project_recovery_record(inputs=inp, observed_at_utc="2026-12-30T06:05:00Z", existing_records=[first.record])
        self.assertEqual(conflict.duplicate_status, "DUPLICATE_IDENTITY_CONFLICT")

        # Semantic conflict: two different confirmed comment IDs for same attempt
        gh_c1 = _create_synthetic_github_readback(
            self.td / "dup_c1.json",
            comments=[{
                "id": 1001,
                "body": SYNTH_COMMENT_BODY,
                "user": {"id": SYNTH_AUTHOR_ID},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-1001",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
            }],
        )
        gh_c2 = _create_synthetic_github_readback(
            self.td / "dup_c2.json",
            comments=[{
                "id": 1002,
                "body": SYNTH_COMMENT_BODY,
                "user": {"id": SYNTH_AUTHOR_ID},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-1002",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
            }],
        )
        c1 = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_c1, expected_comment_author_id=SYNTH_AUTHOR_ID),
            observed_at_utc="2026-12-30T06:01:00Z",
        )
        c2 = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_c2, expected_comment_author_id=SYNTH_AUTHOR_ID),
            observed_at_utc="2026-12-30T06:02:00Z",
            existing_records=[c1.record],
        )
        self.assertEqual(c2.duplicate_status, "SEMANTIC_CONFLICT_MULTIPLE_COMMENTS")

    # 17. Supersedes record identity validation
    def test_17_supersedes_record_identity_validation(self) -> None:
        led = _create_synthetic_ledger(self.td / "sup_led.db")
        gh_unres = _create_synthetic_github_readback(self.td / "sup_gh1.json")
        cid = 444555
        gh_conf = _create_synthetic_github_readback(
            self.td / "sup_gh2.json",
            comments=[{
                "id": cid,
                "body": SYNTH_COMMENT_BODY,
                "user": {"id": SYNTH_AUTHOR_ID},
                "html_url": f"https://github.com/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}#issuecomment-{cid}",
                "issue_url": f"https://api.github.com/repos/{SYNTH_REPO}/issues/{SYNTH_ISSUE_NUM}",
            }],
        )
        unres = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_unres),
            observed_at_utc="2026-12-30T06:00:00Z",
        )
        # Valid supersedes chain passes
        conf = self.adapter.project_recovery_record(
            inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_conf, expected_comment_author_id=SYNTH_AUTHOR_ID),
            observed_at_utc="2026-12-30T06:05:00Z",
            supersedes_record_id=unres.record_id,
            existing_records=[unres.record],
        )
        self.assertEqual(conf.record["supersedes_record_id"], unres.record_id)

        # Missing target rejected
        with self.assertRaises(AdapterEvidenceError) as c1:
            self.adapter.project_recovery_record(
                inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_conf, expected_comment_author_id=SYNTH_AUTHOR_ID),
                observed_at_utc="2026-12-30T06:05:00Z",
                supersedes_record_id="f" * 64,
                existing_records=[unres.record],
            )
        self.assertIn("SUPERSEDES_TARGET_NOT_FOUND", str(c1.exception))

        # Self-reference rejected
        with self.assertRaises(AdapterEvidenceError):
            self.adapter.project_recovery_record(
                inputs=LocalRecoveryEvidenceInputs(original_ledger_db=led, github_readback_snapshot_json=gh_unres),
                observed_at_utc="2026-12-30T06:00:00Z",
                supersedes_record_id=unres.record_id,
                existing_records=[unres.record],
            )

    # 18. Missing or corrupt source evidence rejected fail-closed
    def test_18_missing_or_corrupt_source_evidence_rejected(self) -> None:
        # Missing file
        with self.assertRaises(AdapterEvidenceError):
            self.adapter.read_original_ledger(self.td / "does_not_exist.db")

        # Corrupt SQLite bytes
        corrupt_db = self.td / "corrupt.db"
        corrupt_db.write_bytes(b"NOT A VALID SQLITE FILE")
        with self.assertRaises(AdapterEvidenceError):
            self.adapter.read_original_ledger(corrupt_db)

        # Corrupt JSON
        corrupt_json = self.td / "corrupt.json"
        corrupt_json.write_text("{broken json", encoding="utf-8")
        with self.assertRaises(AdapterEvidenceError):
            self.adapter.read_github_readback_snapshot(corrupt_json)

        # No ledger and no overlay provided
        gh = _create_synthetic_github_readback(self.td / "only_gh.json")
        with self.assertRaises(AdapterEvidenceError) as cm:
            self.adapter.project_recovery_record(
                inputs=LocalRecoveryEvidenceInputs(github_readback_snapshot_json=gh),
                observed_at_utc="2026-12-30T06:00:00Z",
            )
        self.assertIn("AT_LEAST_ONE_LEDGER_OR_OVERLAY_SOURCE_REQUIRED", str(cm.exception))

    # 19. Repeated projection determinism
    def test_19_repeated_projection_determinism(self) -> None:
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

    # 20. No Registry transport, publication, or network invocation
    def test_20_no_registry_transport_or_network_invocation(self) -> None:
        src_path = Path(adapter_mod.__file__)
        src_text = src_path.read_text(encoding="utf-8")
        tree = ast.parse(src_text)

        imported_modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_modules.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported_modules.add(node.module)

        forbidden_modules = {
            "http", "http.client", "urllib.request", "requests", "socket", "subprocess",
            "launch_operational_controller", "r05_provenance_launch_gate", "operational_authority",
            "github_publisher", "live_publisher_candidate", "standalone_result_publisher",
        }
        self.assertEqual(imported_modules & forbidden_modules, set())

        # Ensure adapter never references Registry CAS writer or GitHub transport methods
        for forbidden_attr in ("PersistentRegistryV2", "append_v2_record", "append_once", "update_file", "fetch_file", "HTTPSConnection"):
            self.assertNotIn(forbidden_attr, src_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
