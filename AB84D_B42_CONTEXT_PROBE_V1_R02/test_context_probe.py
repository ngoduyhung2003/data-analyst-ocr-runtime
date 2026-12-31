import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

R02_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(R02_DIR))
import context_probe  # noqa: E402

PROBE_PATH = R02_DIR / "context_probe.py"
VALID_UUID = "12345678-1234-5678-9abc-1234567890ab"
PINNED_WS_URI = f"file:///{R02_DIR.as_posix()}"


def _run_cli_subprocess(env_overrides: dict[str, str], cwd: Path) -> tuple[int, dict, str, float]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": os.environ.get("TEMP", ""),
        "TMP": os.environ.get("TMP", ""),
        "AB84D_OBSERVATION_HOLD_SECONDS": "0",
    }
    env.update(env_overrides)
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(PROBE_PATH)],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    elapsed = time.monotonic() - t0
    data = json.loads(proc.stdout)
    return proc.returncode, data, proc.stdout, elapsed


class TestContextProbeR02(unittest.TestCase):
    # --- 8 Original Tests ---
    def test_1_missing_platform_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, data, _, _ = _run_cli_subprocess({}, Path(tmp))
            self.assertEqual(rc, 2)
            self.assertEqual(data["status"], "UNVERIFIED")
            self.assertFalse(data["verified_context_present"])
            self.assertIn("MISSING_PLATFORM_CONTEXT", data["failure_reasons"])

    def test_2_valid_synthetic_context(self):
        data, rc = context_probe.run_probe(
            {
                "sidecar_id": "ab84d-context-probe",
                "project_id": VALID_UUID,
                "workspace_uris": [PINNED_WS_URI],
                "access_grants": [],
            }
        )
        self.assertEqual(rc, 0)
        self.assertEqual(data["status"], "PASS_CONTEXT_ONLY")
        self.assertTrue(data["verified_context_present"])
        self.assertTrue(data["workspace_binding_verified"])
        self.assertTrue(data["antigravity_project_id_valid"])
        self.assertEqual(data["access_grants_policy"], "PASS_EMPTY")
        self.assertEqual(data["verified_sidecar_id"], "ab84d-context-probe")

    def test_3_wrong_sidecar_identity(self):
        data, rc = context_probe.run_probe(
            {
                "sidecar_id": "wrong-sidecar-id",
                "project_id": VALID_UUID,
                "workspace_uris": [PINNED_WS_URI],
                "access_grants": [],
            }
        )
        self.assertEqual(rc, 3)
        self.assertEqual(data["status"], "FAIL_POLICY_OR_BINDING")
        self.assertIsNone(data["verified_sidecar_id"])
        self.assertIn("SIDECAR_IDENTITY_MISMATCH", data["failure_reasons"])

    def test_4_wrong_workspace(self):
        data, rc = context_probe.run_probe(
            {
                "sidecar_id": "ab84d-context-probe",
                "project_id": VALID_UUID,
                "workspace_uris": ["file:///D:/NON_EXISTENT_OTHER_WS"],
                "access_grants": [],
            }
        )
        self.assertEqual(rc, 3)
        self.assertFalse(data["workspace_binding_verified"])
        self.assertIn("WORKSPACE_MISMATCH", data["failure_reasons"])

    def test_5_unexpected_grants(self):
        data, rc = context_probe.run_probe(
            {
                "sidecar_id": "ab84d-context-probe",
                "project_id": VALID_UUID,
                "workspace_uris": [PINNED_WS_URI],
                "access_grants": ["command(git push)"],
            }
        )
        stdout = json.dumps(data)
        self.assertEqual(rc, 3)
        self.assertEqual(data["access_grants_policy"], "REJECT_UNEXPECTED_GRANTS")
        self.assertNotIn("git push", stdout)

    def test_6_malformed_metadata(self):
        data, rc = context_probe.run_probe("{not-valid-json")
        self.assertEqual(rc, 4)
        self.assertEqual(data["status"], "FAIL_MALFORMED_METADATA")
        self.assertIn("MALFORMED_METADATA", data["failure_reasons"])

    def test_7_secret_redaction_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret_val = "ghp_SUPER_SECRET_TOKEN_VALUE_12345"
            rc, data, stdout, _ = _run_cli_subprocess(
                {
                    "ANTIGRAVITY_PROJECT_ID": f"token_{secret_val}",
                    "GITHUB_TOKEN": secret_val,
                },
                Path(tmp),
            )
            self.assertEqual(rc, 2)
            self.assertFalse(data["antigravity_project_id_valid"])
            self.assertIsNone(data["antigravity_project_id"])
            self.assertNotIn(secret_val, stdout)

    def test_8_bounded_process_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, data, _, elapsed = _run_cli_subprocess({}, Path(tmp))
            self.assertIn(rc, (0, 2, 3, 4))
            self.assertLess(elapsed, 5.0)
            self.assertLess(data["runtime_ms"], 5000.0)

    # --- 6 Supervisor Probes ---
    def test_sup_1_environment_only_no_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, data, _, _ = _run_cli_subprocess(
                {
                    "ANTIGRAVITY_SIDECAR_ID": "ab84d-context-probe",
                    "ANTIGRAVITY_PROJECT_ID": VALID_UUID,
                },
                Path(tmp),
            )
            self.assertEqual(rc, 2)
            self.assertEqual(data["status"], "UNVERIFIED")
            self.assertFalse(data["verified_context_present"])

    def test_sup_2_environment_only_wrong_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, data, _, _ = _run_cli_subprocess(
                {
                    "ANTIGRAVITY_SIDECAR_ID": "ab84d-context-probe",
                    "ANTIGRAVITY_PROJECT_ID": VALID_UUID,
                    "AB84D_EXPECTED_WORKSPACE": "D:/WRONG_WS",
                },
                Path(tmp),
            )
            self.assertEqual(rc, 2)
            self.assertEqual(data["status"], "UNVERIFIED")
            self.assertFalse(data["workspace_binding_verified"])

    def test_sup_3_missing_sidecar_project_grants(self):
        data, rc = context_probe.run_probe({"workspace_uris": [PINNED_WS_URI]})
        self.assertEqual(rc, 2)
        self.assertEqual(data["status"], "UNVERIFIED")
        self.assertIn("MISSING_SIDECAR_ID", data["failure_reasons"])
        self.assertIn("MISSING_PROJECT_ID", data["failure_reasons"])
        self.assertIn("MISSING_ACCESS_GRANTS", data["failure_reasons"])

    def test_sup_4_extra_workspace(self):
        data, rc = context_probe.run_probe(
            {
                "sidecar_id": "ab84d-context-probe",
                "project_id": VALID_UUID,
                "workspace_uris": [PINNED_WS_URI, "file:///D:/EXTRA_WS"],
                "access_grants": [],
            }
        )
        self.assertEqual(rc, 3)
        self.assertEqual(data["status"], "FAIL_POLICY_OR_BINDING")
        self.assertIn("EXTRA_WORKSPACE_FORBIDDEN", data["failure_reasons"])

    def test_sup_5_secret_in_sidecar_id(self):
        secret_id = "ghp_SECRET_TOKEN_IN_SIDECAR_ID_999"
        data, rc = context_probe.run_probe(
            {
                "sidecar_id": secret_id,
                "project_id": VALID_UUID,
                "workspace_uris": [PINNED_WS_URI],
                "access_grants": [],
            }
        )
        stdout = json.dumps(data)
        self.assertEqual(rc, 3)
        self.assertEqual(data["observed_sidecar_id"], "[REDACTED_UNEXPECTED_IDENTITY]")
        self.assertNotIn(secret_id, stdout)

    def test_sup_6_expected_id_override_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, data, _, _ = _run_cli_subprocess(
                {
                    "AB84D_EXPECTED_SIDECAR_ID": "evil-override-id",
                    "AB84D_CONTEXT_METADATA_PATH": "C:/nonexistent.json",
                },
                Path(tmp),
            )
            self.assertEqual(rc, 2)
            self.assertEqual(data["expected_sidecar_id"], "ab84d-context-probe")
            self.assertEqual(data["status"], "UNVERIFIED")

    # --- 3 R02 Context Observation Tests ---
    def test_r02_1_env_presence_booleans_no_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            ls_addr = "127.0.0.1:54321"
            csrf = "csrf_secret_987654"
            rc, data, stdout, _ = _run_cli_subprocess(
                {
                    "ANTIGRAVITY_PROJECT_ID": VALID_UUID,
                    "ANTIGRAVITY_LS_ADDRESS": ls_addr,
                    "ANTIGRAVITY_CSRF_TOKEN": csrf,
                    "ANTIGRAVITY_SIDECAR_ID": "ab84d-context-probe",
                },
                Path(tmp),
            )
            self.assertEqual(rc, 2)
            self.assertEqual(data["status"], "UNVERIFIED")
            self.assertFalse(data["verified_context_present"])
            self.assertEqual(
                data["observed_env_presence"],
                {
                    "ANTIGRAVITY_PROJECT_ID": True,
                    "ANTIGRAVITY_LS_ADDRESS": True,
                    "ANTIGRAVITY_CSRF_TOKEN": True,
                    "ANTIGRAVITY_SIDECAR_ID": True,
                },
            )
            self.assertNotIn(ls_addr, stdout)
            self.assertNotIn(csrf, stdout)

    def test_r02_2_redact_all_non_matching_sidecar_ids(self):
        data, rc = context_probe.run_probe(
            {
                "sidecar_id": "benign-other-sidecar",
                "project_id": VALID_UUID,
                "workspace_uris": [PINNED_WS_URI],
                "access_grants": [],
            }
        )
        stdout = json.dumps(data)
        self.assertEqual(rc, 3)
        self.assertEqual(data["observed_sidecar_id"], "[REDACTED_UNEXPECTED_IDENTITY]")
        self.assertNotIn("benign-other-sidecar", stdout)

    def test_r02_3_observation_hold_clamped_to_10s(self):
        prev = os.environ.pop("AB84D_OBSERVATION_HOLD_SECONDS", None)
        try:
            self.assertEqual(context_probe._resolve_hold_seconds(None), 5.0)
            self.assertEqual(context_probe._resolve_hold_seconds(999.0), 10.0)
            self.assertEqual(context_probe._resolve_hold_seconds(-5.0), 0.0)
        finally:
            if prev is not None:
                os.environ["AB84D_OBSERVATION_HOLD_SECONDS"] = prev


if __name__ == "__main__":
    unittest.main(verbosity=2)
