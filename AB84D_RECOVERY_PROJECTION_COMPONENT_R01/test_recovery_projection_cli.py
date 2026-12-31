"""Clean-room CLI & package test suite for AB84D_RECOVERY_PROJECTION_COMPONENT_R01.

Tests only the CLI wrapper, output contract, exit codes, determinism, secret hygiene,
and clean-room isolation. Does NOT rerun the accepted 15/15 core unit tests.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent
CLI_NAME = "recovery_projection_cli.py"
REQUIRED_ENVELOPE_KEYS = {
    "component_name",
    "component_version",
    "schema_version",
    "execution_status",
    "record_id",
    "payload_sha256",
    "classification",
    "recovery_decision",
    "comment_id_status",
    "source_integrity",
    "missing_sources",
    "reconciliation_report",
    "authority_flags",
    "dto",
}

SYNTH_REPO = "ngoduyhung2003/ai-agent-bridge-proposals"
SYNTH_REPO_ID = 1507366094
SYNTH_ISSUE_NUM = 77
SYNTH_ISSUE_ID = 770000111
SYNTH_TASK = "AB84D-CLI-SYNTH-001"
SYNTH_BODY_HASH = hashlib.sha256(b'{"synthetic":true,"task":"AB84D-CLI-SYNTH-001"}').hexdigest()


def _make_ledger(path: Path, *, task: str = SYNTH_TASK, issue_id: int = SYNTH_ISSUE_ID) -> Path:
    con = sqlite3.connect(str(path))
    con.execute(
        "CREATE TABLE attempts (task TEXT PRIMARY KEY, issue_id INTEGER NOT NULL, "
        "body_hash TEXT NOT NULL, state TEXT NOT NULL, comment_id INTEGER)"
    )
    con.execute("INSERT INTO attempts VALUES (?, ?, ?, 'POST_RESERVED', NULL)", (task, issue_id, SYNTH_BODY_HASH))
    con.commit()
    con.close()
    return path


def _make_gh(path: Path, *, issue_id: int = SYNTH_ISSUE_ID, task: str = SYNTH_TASK, extra: dict | None = None) -> Path:
    doc = {
        "repository": SYNTH_REPO,
        "repository_id": SYNTH_REPO_ID,
        "issue": {
            "number": SYNTH_ISSUE_NUM,
            "id": issue_id,
            "state": "open",
            "body": json.dumps({"task_id": task}),
        },
        "comments": [],
    }
    if extra:
        doc.update(extra)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("AB84D_")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


class RecoveryProjectionCLITests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pkg = self.root / "clean_pkg"
        self.ev = self.root / "evidence"
        self.pkg.mkdir()
        self.ev.mkdir()
        for fn in (CLI_NAME, "runtime_r053_projection_adapter.py", "registry_schema_v2.py", "VERSION"):
            shutil.copy2(PKG_DIR / fn, self.pkg / fn)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_cli(self, args: list[str], stdin_text: str | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-B", str(self.pkg / CLI_NAME), *args],
            cwd=str(self.ev),
            input=stdin_text,
            capture_output=True,
            text=True,
            env=_clean_env(),
        )

    def test_01_cli_startup_help(self) -> None:
        p = self._run_cli(["--help"])
        self.assertEqual(p.returncode, 0)
        self.assertIn("project", p.stdout)

    def test_02_valid_synthetic_projection_and_missing_optional_sources(self) -> None:
        led = _make_ledger(self.ev / "attempts.db")
        gh = _make_gh(self.ev / "gh.json")
        led_before, gh_before = led.read_bytes(), gh.read_bytes()
        cfg = {
            "original_ledger_db": str(led),
            "github_readback_snapshot_json": str(gh),
            "observed_at_utc": "2026-12-30T07:50:00Z",
        }
        p1 = self._run_cli(["project"], stdin_text=json.dumps(cfg))
        self.assertEqual(p1.returncode, 0, p1.stderr)
        self.assertEqual(p1.stderr, "")
        out1 = json.loads(p1.stdout)
        self.assertTrue(REQUIRED_ENVELOPE_KEYS.issubset(out1.keys()))
        self.assertEqual(out1["component_name"], "AB84D_RECOVERY_PROJECTION_COMPONENT_R01")
        self.assertEqual(out1["component_version"], "0.1.0-r01")
        self.assertEqual(out1["schema_version"], 2)
        self.assertEqual(out1["execution_status"], "PROJECTED_PARTIAL")
        self.assertEqual(out1["classification"], "POST_OUTCOME_UNRESOLVED")
        self.assertEqual(out1["recovery_decision"], "HOLD_NO_POST")
        self.assertEqual(out1["comment_id_status"], "MISSING_OR_NOT_ESTABLISHED")
        self.assertEqual(out1["source_integrity"]["original_ledger_db"]["status"], "UNCHANGED_VERIFIED")
        self.assertEqual(out1["source_integrity"]["diagnostic_journal_db"]["status"], "MISSING_NOT_VERIFIABLE")
        self.assertIsNone(out1["source_integrity"]["diagnostic_journal_db"]["before_sha256"])
        self.assertIsNone(out1["source_integrity"]["diagnostic_journal_db"]["after_sha256"])
        self.assertIn("diagnostic_journal_db", out1["missing_sources"])
        self.assertTrue(all(v is False for v in out1["authority_flags"].values()))

        # Determinism across two independent runs + --config file mode
        cfg_file = self.ev / "cfg.json"
        cfg_file.write_text(json.dumps(cfg), encoding="utf-8")
        p2 = self._run_cli(["project", "--config", str(cfg_file)])
        self.assertEqual(p2.returncode, 0, p2.stderr)
        self.assertEqual(p1.stdout, p2.stdout)

        # Zero source DB mutations, zero __pycache__, zero implicit output files
        self.assertEqual(led.read_bytes(), led_before)
        self.assertEqual(gh.read_bytes(), gh_before)
        self.assertFalse(any(self.pkg.rglob("__pycache__")))
        self.assertFalse(any(self.ev.rglob("__pycache__")))
        self.assertEqual(sorted(p.name for p in self.ev.iterdir()), ["attempts.db", "cfg.json", "gh.json"])

    def test_03_missing_required_source_exit_3(self) -> None:
        cfg = {
            "original_ledger_db": str(self.ev / "missing_attempts.db"),
            "github_readback_snapshot_json": str(self.ev / "missing_gh.json"),
            "observed_at_utc": "2026-12-30T07:50:00Z",
        }
        p = self._run_cli(["project"], stdin_text=json.dumps(cfg))
        self.assertEqual(p.returncode, 3)
        self.assertEqual(p.stdout, "")
        self.assertIn("MISSING_REQUIRED_SOURCE", p.stderr)

    def test_04_invalid_json_and_unknown_key_exit_2(self) -> None:
        p1 = self._run_cli(["project"], stdin_text="{not-json")
        self.assertEqual(p1.returncode, 2)
        self.assertIn("INVALID_INPUT", p1.stderr)

        p2 = self._run_cli(["project"], stdin_text=json.dumps({"bogus_key": 1}))
        self.assertEqual(p2.returncode, 2)
        self.assertIn("INVALID_INPUT", p2.stderr)

    def test_05_identity_conflict_exit_4(self) -> None:
        led = _make_ledger(self.ev / "attempts.db", issue_id=SYNTH_ISSUE_ID)
        gh = _make_gh(self.ev / "gh.json", issue_id=SYNTH_ISSUE_ID + 999)
        cfg = {
            "original_ledger_db": str(led),
            "github_readback_snapshot_json": str(gh),
            "observed_at_utc": "2026-12-30T07:50:00Z",
        }
        p = self._run_cli(["project"], stdin_text=json.dumps(cfg))
        self.assertEqual(p.returncode, 4)
        out = json.loads(p.stdout)
        self.assertEqual(out["execution_status"], "IDENTITY_CONFLICT_QUARANTINED")
        self.assertEqual(out["classification"], "REMOTE_IDENTITY_MISMATCH")
        self.assertEqual(out["recovery_decision"], "QUARANTINE_IDENTITY_MISMATCH")
        self.assertTrue(all(v is False for v in out["authority_flags"].values()))

    def test_06_schema_validation_failure_exit_6(self) -> None:
        led = _make_ledger(self.ev / "attempts.db")
        gh = _make_gh(self.ev / "gh.json")
        cfg = {
            "original_ledger_db": str(led),
            "github_readback_snapshot_json": str(gh),
            "observed_at_utc": "NOT_A_UTC_TIMESTAMP",
        }
        p = self._run_cli(["project"], stdin_text=json.dumps(cfg))
        self.assertEqual(p.returncode, 6)
        self.assertIn("SCHEMA_VALIDATION_FAILURE", p.stderr)

    def test_07_secret_leakage_rejection_exit_7(self) -> None:
        led = _make_ledger(self.ev / "attempts.db")
        fake_secret = "github_pat_FAKE_TEST_SECRET_1234567890"
        gh = _make_gh(self.ev / "gh.json", extra={"note": fake_secret})
        cfg = {
            "original_ledger_db": str(led),
            "github_readback_snapshot_json": str(gh),
            "observed_at_utc": "2026-12-30T07:50:00Z",
        }
        p = self._run_cli(["project"], stdin_text=json.dumps(cfg))
        self.assertEqual(p.returncode, 7)
        self.assertIn("SECRET_HYGIENE_FAILURE", p.stderr)
        self.assertNotIn(fake_secret, p.stdout)
        self.assertNotIn(fake_secret, p.stderr)

    def test_08_integrity_failure_exit_5(self) -> None:
        led = _make_ledger(self.ev / "attempts.db")
        gh = _make_gh(self.ev / "gh.json")
        cfg = {
            "original_ledger_db": str(led),
            "github_readback_snapshot_json": str(gh),
            "observed_at_utc": "2026-12-30T07:50:00Z",
            "expected_schema_v2_sha256": "0" * 64,
        }
        p = self._run_cli(["project"], stdin_text=json.dumps(cfg))
        self.assertEqual(p.returncode, 5)
        self.assertIn("INTEGRITY_FAILURE", p.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
