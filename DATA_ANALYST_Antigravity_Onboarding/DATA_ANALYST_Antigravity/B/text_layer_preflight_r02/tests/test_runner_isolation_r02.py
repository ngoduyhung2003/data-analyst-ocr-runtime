"""Negative isolation & fail-closed tests for TEXT_LAYER_PREFLIGHT_R02 runner.py.

Verifies defense against:
1. PYTHONPATH module shadowing
2. PYTHONHOME contamination
3. User site-packages contamination
4. CWD module shadowing
5. Malformed / schema-invalid / tampered subprocess JSON
6. Wrong dependency version / origin mismatch
7. Regression parity with R01 classifications
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from fixture_builder import (  # noqa: E402
    build_encrypted_pdf_stub,
    build_flate_decompression_bomb_pdf,
    build_image_scan_pdf,
    build_mixed_multipage_pdf,
    build_unicode_pdf,
    write_fixture,
)
from pdf_text_layer_preflight import (  # noqa: E402
    PreflightLimits,
    preflight_pdf,
    run_preflight_isolated,
)
from pdf_text_layer_preflight import runner as runner_mod  # noqa: E402

_HARMLESS_SHADOW_PYPDF = (
    '__version__ = "0.0.0-shadow"\n'
    'raise RuntimeError("HARMLESS_SHADOW_PYPDF_MUST_NOT_LOAD")\n'
)

_HARMLESS_SHADOW_PKG = (
    'raise RuntimeError("HARMLESS_SHADOW_PACKAGE_MUST_NOT_LOAD")\n'
)


class TestRunnerIsolationR02(unittest.TestCase):
    """Negative security & fail-closed tests for R02 isolated subprocess runner."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="da-r02-iso-")
        self.tmp = Path(self._tmpdir.name)
        self.sample_pdf = write_fixture(
            self.tmp,
            "sample_vn.pdf",
            build_unicode_pdf(
                [(60.0, 760.0, "Kiểm thử cô lập R02 — Báo cáo tài chính hợp nhất giả lập")]
            ),
        )
        self._saved_env = {
            k: os.environ.get(k)
            for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "OCR_SANDBOX_SECRET")
        }
        self._saved_cwd = os.getcwd()

    def tearDown(self) -> None:
        os.chdir(self._saved_cwd)
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmpdir.cleanup()

    def test_r02_01_pythonpath_module_shadowing_blocked(self) -> None:
        shadow_dir = self.tmp / "evil_pythonpath"
        shadow_dir.mkdir()
        (shadow_dir / "pypdf.py").write_text(_HARMLESS_SHADOW_PYPDF, encoding="utf-8")
        (shadow_dir / "pdf_text_layer_preflight.py").write_text(_HARMLESS_SHADOW_PKG, encoding="utf-8")

        os.environ["PYTHONPATH"] = str(shadow_dir)
        res = run_preflight_isolated(self.sample_pdf)

        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["classification"], "TEXT_CLEAN")
        self.assertEqual(res["parser"], {"name": "pypdf", "version": runner_mod.EXPECTED_PYPDF_VERSION})
        self.assertIn("Kiểm thử cô lập R02", res["pages"][0]["raw_text"])

    def test_r02_02_pythonhome_contamination_blocked(self) -> None:
        fake_home = self.tmp / "contaminated_pythonhome"
        fake_home.mkdir()
        os.environ["PYTHONHOME"] = str(fake_home)

        res = run_preflight_isolated(self.sample_pdf)
        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["classification"], "TEXT_CLEAN")
        self.assertEqual(res["parser"]["version"], runner_mod.EXPECTED_PYPDF_VERSION)

    def test_r02_03_user_site_packages_contamination_blocked(self) -> None:
        user_base = self.tmp / "fake_userbase"
        # Populate both Windows and POSIX user site-packages layouts
        ver = f"Python{sys.version_info.major}{sys.version_info.minor}"
        ver_dot = f"python{sys.version_info.major}.{sys.version_info.minor}"
        for rel in (
            Path(ver) / "site-packages",
            Path("Lib") / "site-packages",
            Path("lib") / ver_dot / "site-packages",
        ):
            d = user_base / rel
            d.mkdir(parents=True, exist_ok=True)
            (d / "pypdf.py").write_text(_HARMLESS_SHADOW_PYPDF, encoding="utf-8")

        os.environ["PYTHONUSERBASE"] = str(user_base)
        res = run_preflight_isolated(self.sample_pdf)

        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["classification"], "TEXT_CLEAN")
        self.assertEqual(res["parser"]["version"], runner_mod.EXPECTED_PYPDF_VERSION)

    def test_r02_04_cwd_module_shadowing_blocked(self) -> None:
        poison_cwd = self.tmp / "poison_cwd"
        poison_cwd.mkdir()
        (poison_cwd / "pypdf.py").write_text(_HARMLESS_SHADOW_PYPDF, encoding="utf-8")
        (poison_cwd / "pdf_text_layer_preflight.py").write_text(_HARMLESS_SHADOW_PKG, encoding="utf-8")

        os.chdir(poison_cwd)
        res = run_preflight_isolated(self.sample_pdf)

        self.assertEqual(res["status"], "OK")
        self.assertEqual(res["classification"], "TEXT_CLEAN")
        self.assertEqual(res["parser"]["version"], runner_mod.EXPECTED_PYPDF_VERSION)

    def test_r02_05_child_runtime_origin_under_combined_contamination(self) -> None:
        shadow_dir = self.tmp / "combined_shadow"
        shadow_dir.mkdir()
        (shadow_dir / "pypdf.py").write_text(_HARMLESS_SHADOW_PYPDF, encoding="utf-8")
        os.environ["PYTHONPATH"] = str(shadow_dir)
        os.environ["PYTHONHOME"] = str(shadow_dir)
        os.environ["PYTHONUSERBASE"] = str(shadow_dir)
        os.environ["OCR_SANDBOX_SECRET"] = "secret_must_not_inherit"
        os.chdir(shadow_dir)

        runner_script = Path(runner_mod.__file__).resolve()
        expected_src = runner_script.parent.parent.resolve()
        with tempfile.TemporaryDirectory(prefix="da-r02-origin-cwd-") as neutral_cwd:
            proc = subprocess.run(
                [
                    os.path.abspath(sys.executable),
                    "-I",
                    str(runner_script),
                    "--print-runtime-origin",
                    "--expected-src-dir",
                    str(expected_src),
                    "--subprocess-flag",
                ],
                env=runner_mod._minimal_child_env(),
                cwd=neutral_cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )

        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        origin = json.loads(proc.stdout)
        self.assertTrue(origin["verified"])
        self.assertEqual(origin["failures"], [])
        self.assertTrue(origin["isolated_mode"])
        self.assertTrue(origin["no_user_site"])
        self.assertFalse(origin["site_enable_user_site"])
        self.assertEqual(origin["pypdf_version"], runner_mod.EXPECTED_PYPDF_VERSION)
        self.assertNotIn("PYTHONPATH", origin["inherited_python_env_keys"])
        self.assertNotIn("PYTHONHOME", origin["inherited_python_env_keys"])
        self.assertNotIn("PYTHONUSERBASE", origin["inherited_python_env_keys"])
        self.assertNotIn(str(shadow_dir), origin["sys_path"])
        self.assertEqual(Path(origin["cwd"]).resolve(), Path(neutral_cwd).resolve())

    def test_r02_06_fail_closed_invalid_json_from_subprocess(self) -> None:
        fake_proc = subprocess.CompletedProcess(
            args=["python"], returncode=0, stdout="{invalid-json-payload", stderr=""
        )
        with mock.patch.object(runner_mod.subprocess, "run", return_value=fake_proc):
            res = run_preflight_isolated(self.sample_pdf)

        self.assertEqual(res["status"], "REJECTED")
        self.assertEqual(res["classification"], "NEEDS_REVIEW")
        self.assertEqual(res["verification_status"], "NOT_PERFORMED")
        self.assertIn("SUBPROCESS_INVALID_JSON_OUTPUT", res["reasons"])

    def test_r02_07_fail_closed_tampered_verification_status_or_missing_keys(self) -> None:
        # Case A: missing required schema keys
        fake_missing = subprocess.CompletedProcess(
            args=["python"], returncode=0, stdout='{"status":"OK"}', stderr=""
        )
        with mock.patch.object(runner_mod.subprocess, "run", return_value=fake_missing):
            res_a = run_preflight_isolated(self.sample_pdf)
        self.assertEqual(res_a["status"], "REJECTED")
        self.assertEqual(res_a["classification"], "NEEDS_REVIEW")
        self.assertIn("SUBPROCESS_INVALID_JSON_OUTPUT", res_a["reasons"])

        # Case B: child tampers verification_status to VERIFIED
        valid_payload = preflight_pdf(self.sample_pdf).to_dict()
        valid_payload["verification_status"] = "VERIFIED"
        fake_tamper = subprocess.CompletedProcess(
            args=["python"], returncode=0, stdout=json.dumps(valid_payload), stderr=""
        )
        with mock.patch.object(runner_mod.subprocess, "run", return_value=fake_tamper):
            res_b = run_preflight_isolated(self.sample_pdf)
        self.assertEqual(res_b["status"], "REJECTED")
        self.assertEqual(res_b["classification"], "NEEDS_REVIEW")
        self.assertEqual(res_b["verification_status"], "NOT_PERFORMED")
        self.assertIn("SUBPROCESS_INVALID_JSON_OUTPUT", res_b["reasons"])

    def test_r02_08_fail_closed_wrong_dependency_version_in_child(self) -> None:
        res = run_preflight_isolated(self.sample_pdf, expected_pypdf_version="0.0.0-invalid")
        self.assertEqual(res["status"], "REJECTED")
        self.assertEqual(res["classification"], "NEEDS_REVIEW")
        self.assertIn("SUBPROCESS_DEPENDENCY_VERIFICATION_FAILED", res["reasons"])

    def test_r02_09_fail_closed_wrong_parser_version_in_stdout(self) -> None:
        valid_payload = preflight_pdf(self.sample_pdf).to_dict()
        valid_payload["parser"] = {"name": "pypdf", "version": "6.0.0-unapproved"}
        fake_proc = subprocess.CompletedProcess(
            args=["python"], returncode=0, stdout=json.dumps(valid_payload), stderr=""
        )
        with mock.patch.object(runner_mod.subprocess, "run", return_value=fake_proc):
            res = run_preflight_isolated(self.sample_pdf)
        self.assertEqual(res["status"], "REJECTED")
        self.assertEqual(res["classification"], "NEEDS_REVIEW")
        self.assertIn("SUBPROCESS_DEPENDENCY_VERIFICATION_FAILED", res["reasons"])

    def test_r02_10_regression_classification_parity_with_r01(self) -> None:
        fixtures = [
            ("vn_clean.pdf", build_unicode_pdf([(60.0, 760.0, "Báo cáo tài chính hợp nhất năm 2026")]), PreflightLimits()),
            ("scan.pdf", build_image_scan_pdf(2), PreflightLimits()),
            ("mixed.pdf", build_mixed_multipage_pdf([(72.0, 720.0, "Mixed document page one clean text")]), PreflightLimits()),
            ("garbled.pdf", build_unicode_pdf([(72.0, 760.0, "\ue001\ue002\ufffd\ufffd (cid:12) \ue003\ue004")]), PreflightLimits()),
            ("encrypted.pdf", build_encrypted_pdf_stub(), PreflightLimits()),
            ("bomb.pdf", build_flate_decompression_bomb_pdf(16_000_000), PreflightLimits(max_decompressed_stream_bytes=1_000_000)),
        ]
        for name, data, lim in fixtures:
            path = write_fixture(self.tmp, name, data)
            direct = preflight_pdf(path, limits=lim).to_dict()
            isolated = run_preflight_isolated(path, limits=lim)
            self.assertEqual(isolated["status"], direct["status"], msg=name)
            self.assertEqual(isolated["classification"], direct["classification"], msg=name)
            self.assertEqual(isolated["reasons"], direct["reasons"], msg=name)
            self.assertEqual(isolated["page_summary"], direct["page_summary"], msg=name)
            self.assertEqual(isolated["verification_status"], "NOT_PERFORMED", msg=name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
