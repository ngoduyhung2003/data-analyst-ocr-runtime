"""Integration checks against pinned CEO PDF and archived region evidence."""
import json
import os
from pathlib import Path
import unittest

from unified_extract import run

ROOT = Path(__file__).resolve().parents[1]
PDF_HASH = "d1ad7df8fcee42331e9c0381ea568ad729e1d35dd503ebf53cb7f25f64c6a601"
MANIFEST_HASH = "018c3b037ffe37e722466cdd0332f7dd8a9cc7ffb0d6bb572d47c6f0cae16495"
REGION_HASH = "1cd170acb9779e8c1d734599b0768b92814ab6e6640341fb394af2c15e36be9a"
MANIFEST = ROOT / "evidence/ceo_ocr/manifest.json"


def facts(result):
    return result["binder_document"]["six_indicators"]


class IntegratedReplay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pdf = Path(os.environ["DA_PDF"])
        cls.archive = Path(os.environ["DA_R09"])

    def invoke(self, **options):
        return run(self.pdf, "CEO", "2026-09-30", "SEPARATE", PDF_HASH,
                   replay=MANIFEST, **options)

    def test_five_facts_preserve_expected_evidence_and_cfo_is_blocked(self):
        result = self.invoke(replay_sha256=MANIFEST_HASH, region_archive=self.archive,
                             region_sha256=REGION_HASH)
        expected = json.loads((ROOT / "baseline/cfo_historical_after.json").read_text("utf-8"))
        document_facts = facts(result)
        self.assertEqual(sum(v["status"] == "PENDING" for v in document_facts.values()), 5)
        self.assertEqual(result["new_ocr_calls"], 0)
        self.assertEqual(result["stage_status"]["period_link_r08"], "LINKED")
        self.assertEqual(result["stage_status"]["region_ocr_recovery"], "REPLAYED_STORED_ATTEMPTS")
        self.assertEqual(result["stage_status"]["source_conflict_r01"], "SOURCE_LABEL_CODE_CONFLICT")
        self.assertEqual(document_facts["OPERATING_CASH_FLOW"]["status"], "NEEDS_REVIEW")
        self.assertIsNone(document_facts["OPERATING_CASH_FLOW"]["normalized_value_vnd"])
        self.assertTrue(all(v["verification_status"] == "NOT_PERFORMED"
                            for v in document_facts.values()))
        for key, original in expected.items():
            self.assertEqual({field: document_facts[key][field] for field in original}, original)

    def test_wrong_archive_falls_back_to_attested_r08(self):
        result = self.invoke(replay_sha256=MANIFEST_HASH, region_archive=self.archive,
                             region_sha256="0" * 64)
        self.assertIn("EVIDENCE_VALIDATION:REGION_ARCHIVE_HASH_MISMATCH", result["issues"])
        self.assertEqual(result["stage_status"]["region_ocr_recovery"], "REJECTED")
        self.assertEqual(sum(v["status"] == "PENDING" for v in facts(result).values()), 3)

    def test_wrong_source_manifest_prevents_binding(self):
        result = self.invoke(replay_sha256="0" * 64)
        self.assertIn("EVIDENCE_VALIDATION:OCR_MANIFEST_HASH_MISMATCH", result["issues"])
        self.assertEqual(len(result["unbound_pages"]), 30)
        self.assertTrue(all(v["status"] == "NEEDS_REVIEW" for v in facts(result).values()))

    def test_legacy_replay_never_attests_the_source(self):
        result = self.invoke(region_archive=self.archive, region_sha256=REGION_HASH)
        self.assertEqual(result["stage_status"]["period_link_r08"], "SKIPPED_NO_ATTESTED_PAGES")
        self.assertEqual(result["stage_status"]["region_ocr_recovery"], "SKIPPED_NO_ATTESTED_INPUT")
        self.assertEqual(result["stage_status"]["source_conflict_r01"], "SKIPPED_NO_ATTESTED_PAGES")
        self.assertEqual(sum(v["status"] == "PENDING" for v in facts(result).values()), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
