import ast
import hashlib
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
RUNNER = ROOT / "run_owner_foreground_verification.py"
ADAPTER = ROOT / "owner_verification_adapter.py"


def load_helpers():
    tree = ast.parse(RUNNER.read_text(encoding="utf-8"))
    wanted = {"normalize_consent_response", "consent_input_diagnostics"}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    module = ast.Module(body=nodes, type_ignores=[])
    namespace = {}
    exec(compile(module, str(RUNNER), "exec"), namespace)
    return namespace


class InputRemediationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helpers = load_helpers()

    def test_ascii_space_and_tab_trimmed(self):
        fn = self.helpers["normalize_consent_response"]
        self.assertEqual(fn(" \tCONFIRM\t "), "CONFIRM")

    def test_crlf_trimmed(self):
        fn = self.helpers["normalize_consent_response"]
        self.assertEqual(fn("\r\nCONFIRM\r\n"), "CONFIRM")

    def test_internal_whitespace_preserved(self):
        fn = self.helpers["normalize_consent_response"]
        self.assertEqual(fn("CON FIRM"), "CON FIRM")
        self.assertNotEqual(fn("CON FIRM"), "CONFIRM")

    def test_case_and_unicode_not_normalized(self):
        fn = self.helpers["normalize_consent_response"]
        self.assertEqual(fn(" confirm "), "confirm")
        self.assertEqual(fn("ＣＯＮＦＩＲＭ"), "ＣＯＮＦＩＲＭ")

    def test_diagnostics_detect_trim_only_mismatch_without_raw_text(self):
        diag = self.helpers["consent_input_diagnostics"]("  CONFIRM \r\n", "CONFIRM")
        self.assertEqual(diag["expected_len"], 7)
        self.assertEqual(diag["received_len"], len("  CONFIRM ".encode()))
        self.assertTrue(diag["has_leading_or_trailing_whitespace"])
        self.assertTrue(diag["is_ascii"])
        self.assertTrue(diag["trimmed_match_would_succeed"])
        self.assertNotIn("raw", diag)
        self.assertNotIn("response", diag)


    def test_normal_enter_newline_is_not_reported_as_extra_whitespace(self):
        diag = self.helpers["consent_input_diagnostics"]("CONFIRM\n", "CONFIRM")
        self.assertFalse(diag["has_leading_or_trailing_whitespace"])
        self.assertEqual(diag["received_len"], 7)
        self.assertTrue(diag["trimmed_match_would_succeed"])

    def test_diagnostics_flag_non_ascii_and_true_mismatch(self):
        diag = self.helpers["consent_input_diagnostics"]("CONFIRMé", "CONFIRM")
        self.assertFalse(diag["is_ascii"])
        self.assertFalse(diag["trimmed_match_would_succeed"])

    def test_adapter_persists_only_allowlisted_diagnostics(self):
        source = ADAPTER.read_text(encoding="utf-8")
        self.assertIn("input_diagnostics: dict | None = None", source)
        self.assertIn("'trimmed_match_would_succeed'", source)
        self.assertIn("sort_keys=True, separators=(',', ':')", source)
        self.assertIn("journal_detail = json.dumps", source)
        block = source[source.find("journal_detail = reason"):source.find("self._journal(c, challenge_id, f") ]
        self.assertNotIn("response_text", block)
        self.assertIn("allowed = {", block)
        self.assertIn("raw_response_text = sys.stdin.readline()", RUNNER.read_text(encoding="utf-8"))
        self.assertIn("response_text = normalize_consent_response(raw_response_text)", RUNNER.read_text(encoding="utf-8"))
        self.assertIn("input_diagnostics=input_diagnostics", RUNNER.read_text(encoding="utf-8"))

if __name__ == "__main__":
    unittest.main(verbosity=2)
