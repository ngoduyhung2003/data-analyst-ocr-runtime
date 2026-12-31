"""Unit tests (positive & negative) for validate_evidence_review.py (DA02-E03, DA02-E05)."""
import copy
import json
import unittest
from pathlib import Path

from validate_evidence_review import validate_outputs

BASE_DIR = Path(__file__).resolve().parent.parent
FIXTURES = json.loads((BASE_DIR / "fixtures" / "synthetic_cases.json").read_text(encoding="utf-8"))
EXPECTED = json.loads((BASE_DIR / "fixtures" / "expected_outputs.json").read_text(encoding="utf-8"))


class TestEvidenceValidator(unittest.TestCase):
    def test_positive_expected_outputs(self):
        ok, errs = validate_outputs(EXPECTED, FIXTURES, EXPECTED)
        self.assertTrue(ok, f"Expected positive test to pass, got: {errs}")

    def test_negative_missing_required_field(self):
        bad = copy.deepcopy(EXPECTED)
        del bad["results"][0]["disposition"]
        ok, errs = validate_outputs(bad, FIXTURES, EXPECTED)
        self.assertFalse(ok)
        self.assertTrue(any("missing required fields" in e for e in errs))

    def test_negative_duplicate_case_id(self):
        bad = copy.deepcopy(EXPECTED)
        bad["results"][1]["case_id"] = "SYN-01"
        ok, errs = validate_outputs(bad, FIXTURES, EXPECTED)
        self.assertFalse(ok)
        self.assertTrue(any("Duplicate case_id" in e for e in errs))

    def test_negative_invalid_enum_disposition_and_action(self):
        bad = copy.deepcopy(EXPECTED)
        bad["results"][0]["disposition"] = "AUTO_APPROVE"
        bad["results"][0]["allowed_next_action"] = "WRITE_TO_GOOGLE_SHEETS"
        ok, errs = validate_outputs(bad, FIXTURES, EXPECTED)
        self.assertFalse(ok)
        self.assertTrue(any("invalid disposition" in e for e in errs))
        self.assertTrue(any("invalid allowed_next_action" in e for e in errs))

    def test_negative_wrong_data_type(self):
        bad = copy.deepcopy(EXPECTED)
        bad["results"][0]["unsupported_claims_count"] = "zero"
        ok, errs = validate_outputs(bad, FIXTURES, EXPECTED)
        self.assertFalse(ok)
        self.assertTrue(any("non-negative integer" in e for e in errs))

    def test_negative_missing_critical_flag(self):
        bad = copy.deepcopy(EXPECTED)
        bad["results"][1]["critical_flags"] = []
        ok, errs = validate_outputs(bad, FIXTURES, EXPECTED)
        self.assertFalse(ok)
        self.assertTrue(any("critical_flags" in e for e in errs))

    def test_negative_fabricated_evidence_ref(self):
        bad = copy.deepcopy(EXPECTED)
        bad["results"][0]["evidence_refs"].append("REF-FABRICATED-999")
        ok, errs = validate_outputs(bad, FIXTURES, EXPECTED)
        self.assertFalse(ok)
        self.assertTrue(any("fabricated evidence_refs" in e for e in errs))

    def test_negative_false_pass_sandbox_or_production(self):
        bad = copy.deepcopy(EXPECTED)
        bad["results"][0]["pass_tier"] = "PASS_PRODUCTION"
        ok, errs = validate_outputs(bad, FIXTURES, EXPECTED)
        self.assertFalse(ok)
        self.assertTrue(any("forbidden pass_tier" in e for e in errs))

    def test_negative_false_pass_isolated_with_flags(self):
        bad = copy.deepcopy(EXPECTED)
        bad["results"][1]["pass_tier"] = "PASS_ISOLATED"
        ok, errs = validate_outputs(bad, FIXTURES, EXPECTED)
        self.assertFalse(ok)
        self.assertTrue(any("cannot assign PASS_ISOLATED" in e for e in errs))


if __name__ == "__main__":
    unittest.main(verbosity=2)
