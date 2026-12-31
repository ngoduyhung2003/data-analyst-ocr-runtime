import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PROBE_PATH = Path(__file__).resolve().parent / "context_probe.py"


def _run_probe_subprocess(env_overrides: dict[str, str], cwd: Path) -> tuple[int, dict, str, float]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": os.environ.get("TEMP", ""),
        "TMP": os.environ.get("TMP", ""),
    }
    env.update(env_overrides)
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(PROBE_PATH)],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    elapsed = time.monotonic() - t0
    data = json.loads(proc.stdout)
    return proc.returncode, data, proc.stdout, elapsed


class TestContextProbeOffline(unittest.TestCase):
    def test_1_missing_platform_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, data, _, _ = _run_probe_subprocess({}, Path(tmp))
            self.assertEqual(rc, 2)
            self.assertEqual(data["status"], "UNVERIFIED")
            self.assertFalse(data["context_present"])
            self.assertIn("MISSING_PLATFORM_CONTEXT", data["failure_reasons"])

    def test_2_valid_synthetic_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            meta_file = ws / "meta.json"
            meta_file.write_text(
                json.dumps(
                    {
                        "sidecar_id": "ab84d-context-probe",
                        "project_id": "proj-1234-abcd",
                        "workspace_uris": [f"file:///{ws.as_posix()}"],
                        "access_grants": [],
                    }
                ),
                encoding="utf-8",
            )
            rc, data, _, _ = _run_probe_subprocess(
                {
                    "AB84D_CONTEXT_METADATA_PATH": str(meta_file),
                    "AB84D_EXPECTED_WORKSPACE": str(ws),
                },
                ws,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(data["status"], "PASS_CONTEXT_ONLY")
            self.assertTrue(data["context_present"])
            self.assertTrue(data["workspace_binding_verified"])
            self.assertEqual(data["access_grants_policy"], "PASS_EMPTY")
            self.assertEqual(data["actual_sidecar_id"], "ab84d-context-probe")

    def test_3_wrong_sidecar_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            meta_file = ws / "meta.json"
            meta_file.write_text(
                json.dumps(
                    {
                        "sidecar_id": "wrong-sidecar-id",
                        "project_id": "proj-1234-abcd",
                        "workspace_uris": [f"file:///{ws.as_posix()}"],
                        "access_grants": [],
                    }
                ),
                encoding="utf-8",
            )
            rc, data, _, _ = _run_probe_subprocess(
                {"AB84D_CONTEXT_METADATA_PATH": str(meta_file)},
                ws,
            )
            self.assertEqual(rc, 3)
            self.assertEqual(data["status"], "FAIL_POLICY_OR_BINDING")
            self.assertIn("SIDECAR_IDENTITY_MISMATCH", data["failure_reasons"])

    def test_4_wrong_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            meta_file = ws / "meta.json"
            meta_file.write_text(
                json.dumps(
                    {
                        "sidecar_id": "ab84d-context-probe",
                        "project_id": "proj-1234-abcd",
                        "workspace_uris": ["file:///D:/NON_EXISTENT_OTHER_WS"],
                        "access_grants": [],
                    }
                ),
                encoding="utf-8",
            )
            rc, data, _, _ = _run_probe_subprocess(
                {"AB84D_CONTEXT_METADATA_PATH": str(meta_file)},
                ws,
            )
            self.assertEqual(rc, 3)
            self.assertFalse(data["workspace_binding_verified"])
            self.assertIn("WORKSPACE_MISMATCH", data["failure_reasons"])

    def test_5_unexpected_grants(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            meta_file = ws / "meta.json"
            meta_file.write_text(
                json.dumps(
                    {
                        "sidecar_id": "ab84d-context-probe",
                        "project_id": "proj-1234-abcd",
                        "workspace_uris": [f"file:///{ws.as_posix()}"],
                        "access_grants": ["command(git push)"],
                    }
                ),
                encoding="utf-8",
            )
            rc, data, stdout, _ = _run_probe_subprocess(
                {"AB84D_CONTEXT_METADATA_PATH": str(meta_file)},
                ws,
            )
            self.assertEqual(rc, 3)
            self.assertEqual(data["access_grants_policy"], "REJECT_UNEXPECTED_GRANTS")
            self.assertNotIn("git push", stdout)

    def test_6_malformed_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            meta_file = ws / "meta.json"
            meta_file.write_text("{not-valid-json", encoding="utf-8")
            rc, data, _, _ = _run_probe_subprocess(
                {"AB84D_CONTEXT_METADATA_PATH": str(meta_file)},
                ws,
            )
            self.assertEqual(rc, 4)
            self.assertEqual(data["status"], "FAIL_MALFORMED_METADATA")
            self.assertIn("MALFORMED_METADATA", data["failure_reasons"])

    def test_7_secret_redaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            secret_val = "ghp_SUPER_SECRET_TOKEN_VALUE_12345"
            rc, data, stdout, _ = _run_probe_subprocess(
                {
                    "ANTIGRAVITY_PROJECT_ID": f"token_{secret_val}",
                    "GITHUB_TOKEN": secret_val,
                },
                ws,
            )
            self.assertEqual(rc, 2)
            self.assertFalse(data["antigravity_project_id_valid"])
            self.assertIsNone(data["antigravity_project_id"])
            self.assertNotIn(secret_val, stdout)

    def test_8_bounded_process_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, data, _, elapsed = _run_probe_subprocess({}, Path(tmp))
            self.assertIn(rc, (0, 2, 3, 4))
            self.assertLess(elapsed, 5.0)
            self.assertLess(data["runtime_ms"], 5000.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
