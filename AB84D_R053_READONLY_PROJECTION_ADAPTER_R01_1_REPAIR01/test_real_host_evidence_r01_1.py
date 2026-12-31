"""REAL_HOST_EVIDENCE_TESTS for AB84D-R053-READONLY-PROJECTION-ADAPTER-R01.1.

Strictly configured via explicit AB84D_* environment variables (HostEvidenceConfig.from_env()).
Contains ZERO hardcoded developer-specific Windows paths.
When genuine host evidence is unconfigured or unavailable, tests skip with an explicit
BLOCKED_REAL_HOST_EVIDENCE_UNAVAILABLE reason — NEVER substituting synthetic fixtures.
"""
from __future__ import annotations

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path

from runtime_r053_projection_adapter import (
    AdapterEvidenceError,
    HostEvidenceConfig,
    LocalRecoveryEvidenceInputs,
    RuntimeR053RecoveryProjectionAdapter,
)


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class RealHostEvidenceTests(unittest.TestCase):
    """6 real-host read-only verification tests. Never fakes missing real evidence."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.cfg = HostEvidenceConfig.from_env()
        cls.avail = cls.cfg.audit_availability()

    def _require_path(self, key: str) -> Path:
        status = self.avail.get(key)
        path = getattr(self.cfg, key)
        if status != "AVAILABLE" or path is None:
            self.skipTest(f"BLOCKED_REAL_HOST_EVIDENCE_UNAVAILABLE:{key}:{status}")
        return path

    def _make_adapter(self, *, require_r053: bool = True) -> RuntimeR053RecoveryProjectionAdapter:
        if require_r053:
            root = self._require_path("r053_root")
            return RuntimeR053RecoveryProjectionAdapter(
                r053_root=root,
                expected_r053_manifest_sha256=self.cfg.expected_r053_manifest_sha256,
            )
        return RuntimeR053RecoveryProjectionAdapter(
            r053_root=self.cfg.r053_root,
            expected_r053_manifest_sha256=self.cfg.expected_r053_manifest_sha256,
        )

    # 1. Real Original Ledger (attempts.db) read-only and byte-unchanged
    def test_01_real_original_ledger_readonly_and_unchanged(self) -> None:
        ledger_path = self._require_path("original_ledger_db")
        adapter = self._make_adapter(require_r053=False)
        before_bytes = ledger_path.read_bytes()
        before_sha = _sha256(ledger_path)

        rec = adapter.read_original_ledger(ledger_path)
        self.assertEqual(rec["task_id"], "AB84D-R053-MANIFEST-INTEGRITY-R01")
        self.assertEqual(rec["issue_id"], 7331443270)
        self.assertEqual(rec["body_hash"], "d1199bbc78cfe11b1137574573cf43c36d1ad2afd21447df4bed8278a0588532")
        self.assertEqual(rec["ledger_state"], "POST_RESERVED")
        self.assertIsNone(rec["comment_id"])
        self.assertEqual(ledger_path.read_bytes(), before_bytes)
        self.assertEqual(_sha256(ledger_path), before_sha)

    # 2. Real Overlay DB (from immutable Overlay ZIP or configured DB) read-only and unchanged
    def test_02_real_overlay_db_readonly_and_unchanged(self) -> None:
        adapter = self._make_adapter(require_r053=False)
        if self.avail["overlay_db"] == "AVAILABLE" and self.cfg.overlay_db is not None:
            ov_path = self.cfg.overlay_db
            before = ov_path.read_bytes()
            res = adapter.read_overlay_db(ov_path)
            self.assertEqual(res["classification"], "POST_OUTCOME_UNRESOLVED")
            self.assertEqual(res["task_id"], "AB84D-R053-MANIFEST-INTEGRITY-R01")
            self.assertEqual(ov_path.read_bytes(), before)
            return

        overlay_zip = self._require_path("overlay_zip")
        zip_before_sha = _sha256(overlay_zip)
        with zipfile.ZipFile(overlay_zip, "r") as zf:
            ov_bytes = zf.read("recovery-overlay.db")
        with tempfile.TemporaryDirectory() as td:
            ov_tmp = Path(td) / "recovery-overlay.db"
            ov_tmp.write_bytes(ov_bytes)
            res = adapter.read_overlay_db(ov_tmp)
            self.assertEqual(res["classification"], "POST_OUTCOME_UNRESOLVED")
            self.assertEqual(res["task_id"], "AB84D-R053-MANIFEST-INTEGRITY-R01")
            self.assertEqual(ov_tmp.read_bytes(), ov_bytes)
        self.assertEqual(_sha256(overlay_zip), zip_before_sha)

    # 3. Real Runtime R05.3 manifest pin unchanged & zero __pycache__
    def test_03_real_r053_manifest_pin_and_zero_pycache(self) -> None:
        r053_root = self._require_path("r053_root")
        manifest_path = r053_root / "SHA256SUMS.txt"
        before_sha = _sha256(manifest_path)
        adapter = self._make_adapter(require_r053=True)
        pin_res = adapter.verify_r053_manifest_pin()
        self.assertTrue(pin_res["verified"])
        self.assertEqual(pin_res["manifest_sha256"], before_sha)
        self.assertEqual(_sha256(manifest_path), before_sha)
        self.assertFalse(any(r053_root.rglob("__pycache__")))

    # 4. Real Canonical Provenance V3 read-only correlation via frozen R05.3
    def test_04_real_canonical_provenance_v3_readonly_correlation(self) -> None:
        r053_root = self._require_path("r053_root")
        prov_db = self._require_path("provenance_db")
        anchor = self._require_path("provenance_anchor_json")
        if not self.cfg.expected_provenance_anchor_sha256:
            self.skipTest("BLOCKED_REAL_HOST_EVIDENCE_UNAVAILABLE:expected_provenance_anchor_sha256:UNCONFIGURED")

        prov_before = prov_db.read_bytes()
        anchor_before = anchor.read_bytes()
        r053_before_sha = _sha256(r053_root / "SHA256SUMS.txt")
        adapter = self._make_adapter(require_r053=True)

        corr_non_op = adapter.read_canonical_provenance_readonly(
            anchor_path=anchor,
            expected_anchor_sha256=self.cfg.expected_provenance_anchor_sha256,
            task_id="AB84D-R053-MANIFEST-INTEGRITY-R01",
            expected_canonical_db_path=prov_db,
        )
        self.assertEqual(corr_non_op["status"], "PROVENANCE_CHAIN_INCOMPLETE_NON_OPERATIONAL_OR_UNADMITTED")
        self.assertFalse(corr_non_op["proposal_present"])

        corr_op = adapter.read_canonical_provenance_readonly(
            anchor_path=anchor,
            expected_anchor_sha256=self.cfg.expected_provenance_anchor_sha256,
            task_id="AB84D-R05-1-INTEGRATED-PILOT-R02",
            expected_canonical_db_path=prov_db,
        )
        self.assertTrue(corr_op["verified"])
        self.assertEqual(corr_op["status"], "PROVENANCE_CHAIN_VERIFIED")
        self.assertNotIn("permit_id", corr_op)

        self.assertEqual(prov_db.read_bytes(), prov_before)
        self.assertEqual(anchor.read_bytes(), anchor_before)
        self.assertEqual(_sha256(r053_root / "SHA256SUMS.txt"), r053_before_sha)
        self.assertFalse(any(r053_root.rglob("__pycache__")))

    # 5. Real Issue #6 end-to-end read-only projection & determinism
    def test_05_real_issue6_end_to_end_readonly_projection_and_determinism(self) -> None:
        r053_root = self._require_path("r053_root")
        ledger_path = self._require_path("original_ledger_db")
        prov_db = self._require_path("provenance_db")
        anchor = self._require_path("provenance_anchor_json")
        if not self.cfg.expected_provenance_anchor_sha256:
            self.skipTest("BLOCKED_REAL_HOST_EVIDENCE_UNAVAILABLE:expected_provenance_anchor_sha256:UNCONFIGURED")

        overlay_zip = self._require_path("overlay_zip")
        inspector_zip = self._require_path("inspector_zip")
        ledger_before = ledger_path.read_bytes()
        r053_before_sha = _sha256(r053_root / "SHA256SUMS.txt")
        adapter = self._make_adapter(require_r053=True)

        with tempfile.TemporaryDirectory() as td:
            tdp = Path(td)
            with zipfile.ZipFile(overlay_zip, "r") as zf:
                ov_tmp = tdp / "recovery-overlay.db"
                ov_tmp.write_bytes(zf.read("recovery-overlay.db"))
            with zipfile.ZipFile(inspector_zip, "r") as zf:
                gh_tmp = tdp / "github_issue6_readback_2026-12-29.json"
                gh_tmp.write_bytes(zf.read("github_issue6_readback_2026-12-29.json"))

            inputs = LocalRecoveryEvidenceInputs(
                original_ledger_db=ledger_path,
                diagnostic_journal_db=self.cfg.diagnostic_journal_db if self.avail["diagnostic_journal_db"] == "AVAILABLE" else None,
                overlay_db=ov_tmp,
                inspector_report_json=self.cfg.inspector_report_json if self.avail["inspector_report_json"] == "AVAILABLE" else None,
                github_readback_snapshot_json=gh_tmp,
                provenance_anchor_json=anchor,
                expected_provenance_anchor_sha256=self.cfg.expected_provenance_anchor_sha256,
                expected_canonical_provenance_db=prov_db,
            )
            r1 = adapter.project_recovery_record(inputs=inputs, observed_at_utc="2026-12-30T06:00:00Z")
            r2 = adapter.project_recovery_record(inputs=inputs, observed_at_utc="2026-12-30T06:00:00Z")

        self.assertEqual(r1.record, r2.record)
        self.assertEqual(r1.record_id, "a9bff5486385e5c391334f227754700d30f3ba31caba2edb28cf9155669f76ce")
        self.assertEqual(r1.record["classification"], "POST_OUTCOME_UNRESOLVED")
        self.assertEqual(r1.record["recovery_decision"], "HOLD_NO_POST")
        self.assertIsNone(r1.record["comment_id"])
        self.assertIs(r1.authority_granted, False)
        self.assertEqual(r1.reconciliation_report["conflicts"], [])
        self.assertEqual(ledger_path.read_bytes(), ledger_before)
        self.assertEqual(_sha256(r053_root / "SHA256SUMS.txt"), r053_before_sha)

    # 6. Real optional Diagnostic Journal & Inspector JSON: never fabricated when absent
    def test_06_real_diagnostic_journal_and_inspector_never_fabricated_when_absent(self) -> None:
        self._require_path("original_ledger_db")
        adapter = self._make_adapter(require_r053=False)

        # If genuine real diagnostic journal or inspector JSON is absent, report explicitly & fail closed if missing path passed
        dj_status = self.avail["diagnostic_journal_db"]
        insp_status = self.avail["inspector_report_json"]
        if dj_status != "AVAILABLE" and insp_status != "AVAILABLE":
            with tempfile.TemporaryDirectory() as td:
                with self.assertRaises(AdapterEvidenceError):
                    adapter.read_diagnostic_journal(Path(td) / "absent_publisher-diagnostics-v1.db")
                with self.assertRaises(AdapterEvidenceError):
                    adapter.read_inspector_report(Path(td) / "absent_inspector_report.json")
            self.skipTest(
                f"BLOCKED_REAL_HOST_EVIDENCE_UNAVAILABLE:diagnostic_journal_db={dj_status},inspector_report_json={insp_status}"
            )

        if dj_status == "AVAILABLE" and self.cfg.diagnostic_journal_db is not None:
            before = self.cfg.diagnostic_journal_db.read_bytes()
            adapter.read_diagnostic_journal(self.cfg.diagnostic_journal_db)
            self.assertEqual(self.cfg.diagnostic_journal_db.read_bytes(), before)
        if insp_status == "AVAILABLE" and self.cfg.inspector_report_json is not None:
            before = self.cfg.inspector_report_json.read_bytes()
            adapter.read_inspector_report(self.cfg.inspector_report_json)
            self.assertEqual(self.cfg.inspector_report_json.read_bytes(), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
