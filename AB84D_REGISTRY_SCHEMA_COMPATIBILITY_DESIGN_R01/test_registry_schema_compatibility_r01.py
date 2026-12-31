"""Isolated Python test suite for AB84D Registry Schema Compatibility Design R01.

Reads the immutable historical input ZIPs strictly read-only in memory.
Never writes to GitHub, Runtime R05.3, Original Ledger, Operational Queue, or any input ZIP.
"""
from __future__ import annotations

import copy
import json
import sqlite3
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

import registry_schema_v2 as reg2

DOWNLOADS = Path(r"C:\Users\Asus-FPT\Downloads")
COMMIT_INPUTS_ZIP = DOWNLOADS / "AB84D_REGISTRY_COMMIT_INPUTS_R01.zip"
BRIDGE_R01_ZIP = DOWNLOADS / "AB84D_PERSISTENT_REGISTRY_BRIDGE_R01.zip"
OVERLAY_R01_ZIP = DOWNLOADS / "AB84D_PUBLICATION_RECOVERY_OVERLAY_R01.zip"
INSPECTOR_R01_ZIP = DOWNLOADS / "AB84D_RECOVERY_INSPECTOR_R01.zip"

EXPECTED_COMMIT_INPUTS_ZIP_SHA256 = "c0d5bf27d852c8a426b28ab053a9e4eb42da7f1c7c4d5b2ef676e47891a825e8"
REV0_COMMIT = "412e8633fa1bf7ec12c0e0f1f907860333fb7c56"
REV1_COMMIT = "22db911137174123d455aefaf06fd216498d0951"
REV0_FILE = f"registry-r01_at_{REV0_COMMIT}.json"
REV1_FILE = f"registry-r01_at_{REV1_COMMIT}.json"
REV0_RAW_SHA256 = "da2c998f82a827f5d3df64738a9ebe78064d89b9318631302b6a0ef1baf3eefe"
REV0_BLOB_SHA1 = "cfe192ebfbfcfc1469cdb493739bb88cd034a7ce"
REV1_RAW_SHA256 = "c4a819762c46deac90a0b76b4673b0530e8cf47364f3ceea13c30672dce5d5f4"
REV1_BLOB_SHA1 = "4a9b31dca3ac2bb9a4b55bf09740657e1607c995"

R053_MANIFEST_PATH = Path(r"D:\AI-SYSTEM\AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05_3\SHA256SUMS.txt")
R053_EXPECTED_MANIFEST_SHA256 = "962bad0970d849060c568c8fd4a375877345b308a643e758e901d9de3f4ae745"


class FakeGitHubCAS:
    """In-memory optimistic CAS transport using exact Git Blob SHA-1 semantics."""

    def __init__(self, initial_raw_text: str, initial_commit_sha: str = REV1_COMMIT):
        self.content = initial_raw_text
        self.sha = reg2.git_blob_sha1(initial_raw_text.encode("utf-8"))
        self.commit_sha = initial_commit_sha
        self.history: list[tuple[str, str, str]] = [(self.commit_sha, self.sha, self.content)]
        self.writes = 0
        self.update_attempts = 0
        self.fail_after_commit = False
        self.incomplete_response = False

    def fetch_file(self, *, repository: str, path: str, branch: str) -> dict:
        return {"content": self.content, "sha": self.sha}

    def update_file(
        self,
        *,
        repository: str,
        path: str,
        branch: str,
        content: str,
        sha: str,
        message: str,
    ) -> dict:
        self.update_attempts += 1
        if sha != self.sha:
            raise reg2.RegistryConflict("REGISTRY_CONFLICT_NO_RETRY:STALE_BLOB_SHA")
        self.writes += 1
        self.content = content
        self.sha = reg2.git_blob_sha1(content.encode("utf-8"))
        self.commit_sha = reg2.sha256_text(f"{self.commit_sha}|{self.sha}|{self.writes}")[:40]
        self.history.append((self.commit_sha, self.sha, self.content))
        if self.fail_after_commit:
            raise TimeoutError("simulated network drop after remote commit landed")
        if self.incomplete_response:
            return {"content_sha": self.sha}  # missing commit_sha
        return {"commit_sha": self.commit_sha, "content_sha": self.sha}


def _load_legacy_registry_core() -> types.ModuleType:
    with zipfile.ZipFile(BRIDGE_R01_ZIP, "r") as zf:
        src = zf.read("registry_core.py").decode("utf-8")
    mod = types.ModuleType("legacy_registry_core")
    exec(compile(src, "registry_core.py", "exec"), mod.__dict__)
    return mod


def _load_real_issue6_evidence() -> dict:
    with zipfile.ZipFile(OVERLAY_R01_ZIP, "r") as zf:
        ledger_snap = json.loads(zf.read("original_ledger_snapshot.json").decode("utf-8"))
        github_snap = json.loads(zf.read("github_issue6_snapshot.json").decode("utf-8"))
        sample_out = json.loads(zf.read("sample_reconcile_output.json").decode("utf-8"))
    with zipfile.ZipFile(INSPECTOR_R01_ZIP, "r") as zf:
        insp_readback = json.loads(zf.read("github_issue6_readback_2026-12-29.json").decode("utf-8"))
    return {
        "ledger_snap": ledger_snap,
        "github_snap": github_snap,
        "sample_out": sample_out,
        "insp_readback": insp_readback,
        "ledger_sha256": sample_out["ledger_snapshot_id"].split(":", 1)[1],
        "github_sha256": sample_out["github_snapshot_id"].split(":", 1)[1],
        "overlay_decision_id": sample_out["decision_id"],
    }


class RegistrySchemaCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.zip_sha_before = reg2.sha256_bytes(COMMIT_INPUTS_ZIP.read_bytes())
        with zipfile.ZipFile(COMMIT_INPUTS_ZIP, "r") as zf:
            cls.manifest = json.loads(zf.read("PROVENANCE_AND_HASH_MANIFEST.json").decode("utf-8"))
            cls.rev0_bytes = zf.read(REV0_FILE)
            cls.rev1_bytes = zf.read(REV1_FILE)
        cls.rev0_text = cls.rev0_bytes.decode("utf-8")
        cls.rev1_text = cls.rev1_bytes.decode("utf-8")
        cls.legacy_core = _load_legacy_registry_core()
        cls.issue6 = _load_real_issue6_evidence()
        cls.loc = reg2.RegistryLocation(
            repository="ngoduyhung2003/ai-agent-bridge-proposals",
            branch="sandbox/persistent-recovery-overlay-r01",
            path="recovery/registry-r01.json",
        )

    def _make_issue6_unresolved_record(self, **overrides) -> dict:
        ev = self.issue6
        params = dict(
            source_repo=ev["github_snap"]["repository"],
            source_repo_id=ev["github_snap"]["repository_id"],
            issue_number=ev["github_snap"]["issue_number"],
            issue_id=ev["github_snap"]["issue_id"],
            task_id=ev["ledger_snap"]["task"],
            attempt_body_sha256=ev["ledger_snap"]["body_sha256"],
            comment_id=None,
            ledger_state=ev["ledger_snap"]["state"],
            classification=ev["sample_out"]["classification"],
            recovery_decision="HOLD_NO_POST",
            evidence_refs={
                "ledger_snapshot_sha256": ev["ledger_sha256"],
                "github_snapshot_sha256": ev["github_sha256"],
                "overlay_decision_id": ev["overlay_decision_id"],
                "inspector_report_sha256": None,
                "diagnostic_run_id": None,
            },
            observed_at="2026-12-30T05:00:00Z",
            supersedes_record_id=None,
        )
        params.update(overrides)
        return reg2.make_v2_recovery_record(**params)

    # 1. Exact cryptographic verification of both historical snapshots
    def test_01_historical_zip_and_snapshot_hashes_exact_match(self) -> None:
        self.assertEqual(self.zip_sha_before, EXPECTED_COMMIT_INPUTS_ZIP_SHA256)
        snaps = {s["commit"]: s for s in self.manifest["snapshots"]}
        self.assertIn(REV0_COMMIT, snaps)
        self.assertIn(REV1_COMMIT, snaps)

        # Revision 0
        self.assertEqual(len(self.rev0_bytes), 134)
        self.assertTrue(self.rev0_bytes.endswith(b"\n"))
        self.assertNotIn(b"\r\n", self.rev0_bytes)
        self.assertEqual(reg2.sha256_bytes(self.rev0_bytes), REV0_RAW_SHA256)
        self.assertEqual(reg2.git_blob_sha1(self.rev0_bytes), REV0_BLOB_SHA1)
        self.assertEqual(snaps[REV0_COMMIT]["raw_file_sha256"], REV0_RAW_SHA256)
        self.assertEqual(snaps[REV0_COMMIT]["git_blob_sha1_recomputed"], REV0_BLOB_SHA1)

        # Revision 1
        self.assertEqual(len(self.rev1_bytes), 389)
        self.assertTrue(self.rev1_bytes.endswith(b"\n"))
        self.assertNotIn(b"\r\n", self.rev1_bytes)
        self.assertEqual(reg2.sha256_bytes(self.rev1_bytes), REV1_RAW_SHA256)
        self.assertEqual(reg2.git_blob_sha1(self.rev1_bytes), REV1_BLOB_SHA1)
        self.assertEqual(snaps[REV1_COMMIT]["raw_file_sha256"], REV1_RAW_SHA256)
        self.assertEqual(snaps[REV1_COMMIT]["git_blob_sha1_recomputed"], REV1_BLOB_SHA1)

    # 2. Exact rev0 -> rev1 diff & published synthetic payload_sha256 verification
    def test_02_rev0_to_rev1_diff_and_synthetic_contract(self) -> None:
        d0 = json.loads(self.rev0_text)
        d1 = json.loads(self.rev1_text)
        self.assertEqual(d0["schema_version"], 1)
        self.assertEqual(d1["schema_version"], 1)
        self.assertEqual(d0["revision"], 0)
        self.assertEqual(d1["revision"], 1)
        self.assertEqual(d0["records"], [])
        self.assertEqual(len(d1["records"]), 1)

        rec0 = d1["records"][0]
        self.assertEqual(
            list(rec0.keys()),
            ["classification", "dispatch_authorized", "live_authorized", "record_id", "synthetic", "payload_sha256"],
        )
        self.assertEqual(rec0["record_id"], "AB84D-PERSISTENT-REGISTRY-AUTOMATION-R01")
        self.assertEqual(rec0["classification"], "SYNTHETIC_PERSISTENCE_TEST")
        self.assertIs(rec0["synthetic"], True)
        self.assertIs(rec0["live_authorized"], False)
        self.assertIs(rec0["dispatch_authorized"], False)
        self.assertEqual(reg2.compute_payload_sha256(rec0), rec0["payload_sha256"])

        # Confirm naive sort_keys reserialization would corrupt rev1 bytes!
        naive_bytes = (reg2.canonical_json(d1) + "\n").encode("utf-8")
        self.assertNotEqual(naive_bytes, self.rev1_bytes)

    # 3. Prove Bridge R01 (legacy registry_core.py) incompatibility & clean v2 fail-closed rejection
    def test_03_legacy_bridge_r01_incompatibility_and_fail_closed_on_v2(self) -> None:
        d0 = json.loads(self.rev0_text)
        d1 = json.loads(self.rev1_text)
        self.legacy_core.validate_registry(d0)  # rev0 passes
        with self.assertRaises(self.legacy_core.RegistryError) as ctx1:
            self.legacy_core.validate_registry(d1)
        self.assertIn("RECORD_IDENTITY_INCOMPLETE", str(ctx1.exception))

        # Unresolved POST with comment_id=None also fails legacy core
        with self.assertRaises(self.legacy_core.RegistryError) as ctx2:
            self.legacy_core.record_identity({
                "source_repo_id": 1507366094,
                "issue_number": 6,
                "comment_id": None,
                "task_id": "AB84D-R053-MANIFEST-INTEGRITY-R01",
            })
        self.assertIn("RECORD_IDENTITY_INCOMPLETE", str(ctx2.exception))

        # Schema v2 fails cleanly at header check in legacy v1 reader
        with self.assertRaises(self.legacy_core.RegistryError) as ctx3:
            self.legacy_core.validate_registry(reg2.empty_registry_v2())
        self.assertIn("SCHEMA_VERSION_MISMATCH", str(ctx3.exception))

    # 4. Existing Revision 0 and Revision 1 remain valid & byte-unchanged under v2 reader
    def test_04_existing_rev0_and_rev1_valid_and_bytes_unchanged(self) -> None:
        for raw_text, exp_rev, exp_blob, exp_sha in (
            (self.rev0_text, 0, REV0_BLOB_SHA1, REV0_RAW_SHA256),
            (self.rev1_text, 1, REV1_BLOB_SHA1, REV1_RAW_SHA256),
        ):
            gh = FakeGitHubCAS(raw_text)
            reg = reg2.PersistentRegistryV2(gh, self.loc)
            doc, blob_sha, content, slices = reg.read()
            self.assertEqual(doc["schema_version"], 1)
            self.assertEqual(doc["revision"], exp_rev)
            self.assertEqual(blob_sha, exp_blob)
            self.assertEqual(reg2.sha256_text(content), exp_sha)
            reserialized = reg2.serialize_registry_preserving_raw_records(doc, slices)
            self.assertEqual(reserialized, raw_text)
            self.assertEqual(reg2.sha256_text(reserialized), exp_sha)
            self.assertEqual(reg2.git_blob_sha1(reserialized.encode("utf-8")), exp_blob)

    # 5. Historical record bytes remain byte-for-byte unchanged across v1->v2 migration and later appends
    def test_05_historical_record_bytes_preserved_verbatim_across_migration_and_appends(self) -> None:
        gh = FakeGitHubCAS(self.rev1_text, initial_commit_sha=REV1_COMMIT)
        reg = reg2.PersistentRegistryV2(gh, self.loc)
        orig_slices = reg2.extract_raw_record_slices(self.rev1_text)
        self.assertEqual(len(orig_slices), 1)
        orig_rec0_exact_bytes = orig_slices[0]
        self.assertEqual(len(orig_rec0_exact_bytes.encode("utf-8")), 255)
        self.assertTrue(orig_rec0_exact_bytes.endswith(
            '"synthetic":true,"payload_sha256":"4f51a3f575ae7c076f21d0575ce0971844d2c8b364d7c27cc5cd387a1db0f611"}'
        ))

        # Rev 1 (v1) -> Rev 2 (v2) with real Issue #6 unresolved POST recovery record
        rec_unresolved = self._make_issue6_unresolved_record()
        res2 = reg.append_once(rec_unresolved, v1_source_commit_sha=REV1_COMMIT)
        self.assertEqual(res2["outcome"], "NEW")
        self.assertEqual(res2["schema_version"], 2)
        self.assertEqual(res2["revision"], 2)
        self.assertEqual(res2["writes"], 1)

        doc2, _, raw2, slices2 = reg.read()
        self.assertEqual(slices2[0], orig_rec0_exact_bytes)
        self.assertIn(orig_rec0_exact_bytes, raw2)
        self.assertEqual(doc2["migration"]["from_commit_sha"], REV1_COMMIT)
        self.assertEqual(doc2["migration"]["from_git_blob_sha1"], REV1_BLOB_SHA1)
        self.assertEqual(doc2["migration"]["from_raw_sha256"], REV1_RAW_SHA256)
        self.assertEqual(doc2["migration"]["preserved_v1_record_count"], 1)

        # Rev 2 -> Rev 3 with a v2 synthetic persistence test record
        syn_v2 = reg2.make_v2_synthetic_record(
            synthetic_test_id="AB84D-SYNTH-V2-CHECK-001",
            observed_at="2026-12-30T05:05:00Z",
        )
        res3 = reg.append_once(syn_v2)
        self.assertEqual(res3["revision"], 3)
        _, _, raw3, slices3 = reg.read()
        self.assertEqual(slices3[0], orig_rec0_exact_bytes)
        self.assertEqual(slices3[1], slices2[1])

        # Rev 3 -> Rev 4 with confirmed readback superseding the unresolved record
        rec_confirmed = self._make_issue6_unresolved_record(
            comment_id=987654321,
            ledger_state="READBACK_VERIFIED",
            classification="POST_OUTCOME_CONFIRMED_READBACK",
            recovery_decision="RECONCILED_NO_RETRY",
            supersedes_record_id=rec_unresolved["record_id"],
            observed_at="2026-12-30T05:10:00Z",
        )
        res4 = reg.append_once(rec_confirmed)
        self.assertEqual(res4["revision"], 4)
        doc4, _, raw4, slices4 = reg.read()
        self.assertEqual(len(doc4["records"]), 4)
        self.assertEqual(slices4[0], orig_rec0_exact_bytes)
        self.assertEqual(slices4[1], slices2[1])
        self.assertEqual(slices4[2], slices3[2])
        self.assertIn(orig_rec0_exact_bytes, raw4)

        # Independent append-only transition verification across every revision step
        reg2.verify_append_only_transition(self.rev1_text, raw2)
        reg2.verify_append_only_transition(raw2, raw3)
        reg2.verify_append_only_transition(raw3, raw4)

    # 6. Synthetic record validation & strict separation from real records
    def test_06_synthetic_record_validation_and_confusion_rejection(self) -> None:
        valid = reg2.make_v2_synthetic_record(
            synthetic_test_id="SYNTH-TEST-001",
            observed_at="2026-12-30T05:00:00Z",
        )
        reg2.validate_v2_synthetic_record(valid)

        # synthetic=False rejected
        bad_syn = dict(valid, synthetic=False)
        bad_syn["payload_sha256"] = reg2.compute_payload_sha256(bad_syn)
        with self.assertRaises(reg2.RegistryError) as c1:
            reg2.validate_v2_synthetic_record(bad_syn)
        self.assertIn("SYNTHETIC_REAL_CONFUSION_FORBIDDEN", str(c1.exception))

        # real classification on synthetic record rejected
        bad_cls = dict(valid, classification="POST_OUTCOME_UNRESOLVED")
        bad_cls["payload_sha256"] = reg2.compute_payload_sha256(bad_cls)
        with self.assertRaises(reg2.RegistryError) as c2:
            reg2.validate_v2_synthetic_record(bad_cls)
        self.assertIn("CLASSIFICATION_NOT_ALLOWED", str(c2.exception))

        # extra field rejected (closed keyset)
        bad_extra = dict(valid, source_repo_id=1507366094)
        bad_extra["payload_sha256"] = reg2.compute_payload_sha256(bad_extra)
        with self.assertRaises(reg2.RegistryError):
            reg2.validate_v2_synthetic_record(bad_extra)

        # payload_sha256 tampering rejected
        bad_hash = dict(valid, payload_sha256="0" * 64)
        with self.assertRaises(reg2.RegistryError) as c3:
            reg2.validate_v2_synthetic_record(bad_hash)
        self.assertIn("PAYLOAD_SHA256_MISMATCH", str(c3.exception))

    # 7. Real recovery record validation (null comment_id, non-null comment_id, invariants, secret guard)
    def test_07_real_recovery_record_validation_and_secret_hygiene(self) -> None:
        # All 4 valid recovery classifications
        r_unres = self._make_issue6_unresolved_record()
        r_present = self._make_issue6_unresolved_record(
            comment_id=555111,
            ledger_state="POST_RESERVED",
            classification="COMMENT_PRESENT_REQUIRES_CONTENT_AND_AUTHOR_MATCH",
            recovery_decision="HOLD_NO_POST",
        )
        r_conf = self._make_issue6_unresolved_record(
            comment_id=555111,
            ledger_state="READBACK_VERIFIED",
            classification="POST_OUTCOME_CONFIRMED_READBACK",
            recovery_decision="RECONCILED_NO_RETRY",
        )
        r_mis = self._make_issue6_unresolved_record(
            comment_id=None,
            ledger_state="POST_RESERVED",
            classification="REMOTE_IDENTITY_MISMATCH",
            recovery_decision="QUARANTINE_IDENTITY_MISMATCH",
        )
        for rec in (r_unres, r_present, r_conf, r_mis):
            reg2.validate_v2_recovery_record(rec)

        # Cross-field invariant violations
        with self.assertRaises(reg2.RegistryError):
            self._make_issue6_unresolved_record(comment_id=123)  # unresolved cannot have comment_id
        with self.assertRaises(reg2.RegistryError):
            self._make_issue6_unresolved_record(
                comment_id=None,
                classification="POST_OUTCOME_CONFIRMED_READBACK",
                recovery_decision="RECONCILED_NO_RETRY",
            )  # confirmed readback must have comment_id
        with self.assertRaises(reg2.RegistryError):
            self._make_issue6_unresolved_record(recovery_decision="RECONCILED_NO_RETRY")  # unresolved must HOLD_NO_POST
        with self.assertRaises(reg2.RegistryError):
            self._make_issue6_unresolved_record(
                evidence_refs={k: None for k in reg2.EVIDENCE_REF_KEYS}
            )  # empty evidence_refs rejected

        # Synthetic/real confusion on real record rejected
        bad_real = copy.deepcopy(r_unres)
        bad_real["synthetic"] = True
        bad_real["payload_sha256"] = reg2.compute_payload_sha256(bad_real)
        with self.assertRaises(reg2.RegistryError) as cm:
            reg2.validate_v2_recovery_record(bad_real)
        self.assertIn("SYNTHETIC_REAL_CONFUSION_FORBIDDEN", str(cm.exception))

        # Secret / raw body keys rejected
        for forbidden_key in ("raw_body", "comment_body", "github_pat", "owner_permit", "nonce", "authorization"):
            tainted = copy.deepcopy(r_unres)
            tainted[forbidden_key] = "DO_NOT_STORE"
            with self.assertRaises(reg2.RegistryError) as cf:
                reg2.validate_v2_recovery_record(tainted)
            self.assertIn("FORBIDDEN_KEY_PRESENT", str(cf.exception))

    # 8. Duplicate, identity conflict, semantic conflict & supersedes validation
    def test_08_duplicate_identity_and_semantic_conflicts(self) -> None:
        gh = FakeGitHubCAS(self.rev1_text, initial_commit_sha=REV1_COMMIT)
        reg = reg2.PersistentRegistryV2(gh, self.loc)

        # Duplicate against historical v1 record -> 0 writes, stays v1 rev 1
        v1_rec = json.loads(self.rev1_text)["records"][0]
        r_dup_v1 = reg.append_once(copy.deepcopy(v1_rec))
        self.assertEqual(r_dup_v1["outcome"], "DUPLICATE")
        self.assertEqual(r_dup_v1["writes"], 0)
        self.assertEqual(r_dup_v1["schema_version"], 1)
        self.assertEqual(r_dup_v1["revision"], 1)
        self.assertEqual(gh.writes, 0)

        # Conflicting historical v1 record (same record_id, different content) -> 0 writes
        v1_conflict = copy.deepcopy(v1_rec)
        v1_conflict["payload_sha256"] = "f" * 64
        r_conf_v1 = reg.append_once(v1_conflict)
        self.assertEqual(r_conf_v1["outcome"], "DUPLICATE_IDENTITY_CONFLICT")
        self.assertEqual(r_conf_v1["writes"], 0)
        self.assertEqual(gh.writes, 0)

        # Append real unresolved record (migrates v1 -> v2, rev 2)
        rec_unres = self._make_issue6_unresolved_record()
        self.assertEqual(reg.append_once(rec_unres, v1_source_commit_sha=REV1_COMMIT)["outcome"], "NEW")
        self.assertEqual(gh.writes, 1)

        # Exact duplicate of real unresolved record -> DUPLICATE, 0 writes
        r_dup_real = reg.append_once(copy.deepcopy(rec_unres))
        self.assertEqual(r_dup_real["outcome"], "DUPLICATE")
        self.assertEqual(r_dup_real["writes"], 0)
        self.assertEqual(gh.writes, 1)

        # Same real identity with different evidence_refs -> DUPLICATE_IDENTITY_CONFLICT, 0 writes
        rec_unres_diff = self._make_issue6_unresolved_record(
            evidence_refs={
                "ledger_snapshot_sha256": self.issue6["ledger_sha256"],
                "github_snapshot_sha256": self.issue6["github_sha256"],
                "overlay_decision_id": self.issue6["overlay_decision_id"],
                "inspector_report_sha256": "a" * 64,
                "diagnostic_run_id": None,
            }
        )
        self.assertEqual(rec_unres_diff["record_id"], rec_unres["record_id"])
        r_conf_real = reg.append_once(rec_unres_diff)
        self.assertEqual(r_conf_real["outcome"], "DUPLICATE_IDENTITY_CONFLICT")
        self.assertEqual(r_conf_real["writes"], 0)
        self.assertEqual(gh.writes, 1)

        # Invalid supersedes_record_id referencing non-existent record rejected
        bad_sup = self._make_issue6_unresolved_record(
            comment_id=999001,
            ledger_state="READBACK_VERIFIED",
            classification="POST_OUTCOME_CONFIRMED_READBACK",
            recovery_decision="RECONCILED_NO_RETRY",
            supersedes_record_id="b" * 64,
        )
        with self.assertRaises(reg2.RegistryError) as cs:
            reg.append_once(bad_sup)
        self.assertIn("SUPERSEDES_TARGET_NOT_FOUND", str(cs.exception))
        self.assertEqual(gh.writes, 1)

        # Confirmed readback with comment_id=999001 succeeds
        good_conf1 = self._make_issue6_unresolved_record(
            comment_id=999001,
            ledger_state="READBACK_VERIFIED",
            classification="POST_OUTCOME_CONFIRMED_READBACK",
            recovery_decision="RECONCILED_NO_RETRY",
            supersedes_record_id=rec_unres["record_id"],
        )
        self.assertEqual(reg.append_once(good_conf1)["outcome"], "NEW")
        self.assertEqual(gh.writes, 2)

        # Second confirmed readback with DIFFERENT comment_id=999002 for same attempt -> SEMANTIC_CONFLICT
        bad_conf2 = self._make_issue6_unresolved_record(
            comment_id=999002,
            ledger_state="READBACK_VERIFIED",
            classification="POST_OUTCOME_CONFIRMED_READBACK",
            recovery_decision="RECONCILED_NO_RETRY",
            supersedes_record_id=rec_unres["record_id"],
        )
        r_sem = reg.append_once(bad_conf2)
        self.assertEqual(r_sem["outcome"], "SEMANTIC_CONFLICT_MULTIPLE_COMMENTS")
        self.assertEqual(r_sem["writes"], 0)
        self.assertEqual(gh.writes, 2)

    # 9. Unknown schema versions rejected
    def test_09_unknown_schema_versions_rejected(self) -> None:
        base = reg2.empty_registry_v2()
        for bad_ver in (0, 3, -1, "2", True, False, None):
            d = dict(base, schema_version=bad_ver)
            with self.assertRaises(reg2.RegistryError) as ctx:
                reg2.validate_registry(d)
            self.assertIn("SCHEMA_VERSION_UNSUPPORTED", str(ctx.exception))

    # 10. Invalid authorization flags rejected across all record classes
    def test_10_invalid_authorization_flags_rejected(self) -> None:
        # Historical v1
        v1_doc = json.loads(self.rev1_text)
        for flag in ("live_authorized", "dispatch_authorized"):
            for bad_val in (True, 0, "false", None):
                d = copy.deepcopy(v1_doc)
                d["records"][0][flag] = bad_val
                d["records"][0]["payload_sha256"] = reg2.compute_payload_sha256(d["records"][0])
                with self.assertRaises(reg2.RegistryError) as ctx:
                    reg2.validate_registry(d)
                self.assertIn("AUTHORIZATION_FLAG_INVALID", str(ctx.exception))

        # v2 synthetic & real recovery
        syn = reg2.make_v2_synthetic_record(synthetic_test_id="SYN-AUTH-01", observed_at="2026-12-30T05:00:00Z")
        real = self._make_issue6_unresolved_record()
        for template, fn in ((syn, reg2.validate_v2_synthetic_record), (real, reg2.validate_v2_recovery_record)):
            for flag in ("executable", "live_authorized", "dispatch_authorized"):
                for bad_val in (True, 0, 1, "false", None):
                    r = copy.deepcopy(template)
                    r[flag] = bad_val
                    r["payload_sha256"] = reg2.compute_payload_sha256(r)
                    with self.assertRaises(reg2.RegistryError) as ctx:
                        fn(r)
                    self.assertIn("AUTHORIZATION_FLAG_INVALID", str(ctx.exception))

    # 11. Concurrent update conflict (stale Git Blob SHA-1 CAS, zero retry)
    def test_11_concurrent_update_conflict_no_retry(self) -> None:
        gh = FakeGitHubCAS(self.rev1_text, initial_commit_sha=REV1_COMMIT)
        writer_a = reg2.PersistentRegistryV2(gh, self.loc)
        # Writer B sees stale snapshot before Writer A commits
        stale_blob_sha = gh.sha
        stale_content = gh.content

        class StaleWriterTransport:
            def __init__(self, backend: FakeGitHubCAS, snap_content: str, snap_sha: str):
                self.backend = backend
                self.snap_content = snap_content
                self.snap_sha = snap_sha
                self.attempts = 0

            def fetch_file(self, **kw):
                return {"content": self.snap_content, "sha": self.snap_sha}

            def update_file(self, **kw):
                self.attempts += 1
                return self.backend.update_file(**kw)

        # Writer A wins CAS
        rec_a = self._make_issue6_unresolved_record()
        res_a = writer_a.append_once(rec_a, v1_source_commit_sha=REV1_COMMIT)
        self.assertEqual(res_a["revision"], 2)
        self.assertEqual(gh.writes, 1)

        # Writer B attempts CAS with stale blob SHA -> fails immediately with 0 retries
        stale_tx = StaleWriterTransport(gh, stale_content, stale_blob_sha)
        writer_b = reg2.PersistentRegistryV2(stale_tx, self.loc)
        rec_b = reg2.make_v2_synthetic_record(synthetic_test_id="LOSER-WRITER-B", observed_at="2026-12-30T05:01:00Z")
        with self.assertRaises(reg2.RegistryConflict):
            writer_b.append_once(rec_b, v1_source_commit_sha=REV1_COMMIT)
        self.assertEqual(stale_tx.attempts, 1)
        self.assertEqual(gh.writes, 1)  # Writer A's commit untouched

    # 12. Uncertain write outcome without retry (timeout + incomplete response)
    def test_12_uncertain_write_outcome_zero_retry_and_separate_read_reconcile(self) -> None:
        # Case A: timeout after remote commit landed
        gh1 = FakeGitHubCAS(self.rev1_text, initial_commit_sha=REV1_COMMIT)
        gh1.fail_after_commit = True
        reg1 = reg2.PersistentRegistryV2(gh1, self.loc)
        rec = self._make_issue6_unresolved_record()
        with self.assertRaises(reg2.RegistryUncertain) as c1:
            reg1.append_once(rec, v1_source_commit_sha=REV1_COMMIT)
        self.assertIn("WRITE_OUTCOME_UNCERTAIN_NO_RETRY", str(c1.exception))
        self.assertEqual(gh1.update_attempts, 1)  # strictly zero retry

        # Separate read-only reconciliation discovers commit landed
        doc, _, _, _ = reg1.read()
        self.assertEqual(doc["revision"], 2)
        self.assertEqual(len(doc["records"]), 2)
        self.assertEqual(doc["records"][1]["record_id"], rec["record_id"])

        # Case B: incomplete response (missing commit_sha)
        gh2 = FakeGitHubCAS(self.rev1_text, initial_commit_sha=REV1_COMMIT)
        gh2.incomplete_response = True
        reg2_client = reg2.PersistentRegistryV2(gh2, self.loc)
        with self.assertRaises(reg2.RegistryUncertain) as c2:
            reg2_client.append_once(rec, v1_source_commit_sha=REV1_COMMIT)
        self.assertIn("WRITE_RESPONSE_INCOMPLETE_NO_RETRY", str(c2.exception))
        self.assertEqual(gh2.update_attempts, 1)

    # 13. Migration pin enforcement, downgrade protection, and Git rollback to Rev 1
    def test_13_migration_pin_downgrade_guard_and_rollback(self) -> None:
        gh = FakeGitHubCAS(self.rev1_text, initial_commit_sha=REV1_COMMIT)
        reg = reg2.PersistentRegistryV2(gh, self.loc)
        rec = self._make_issue6_unresolved_record()

        # Migrating without explicit 40-hex commit SHA fails closed
        with self.assertRaises(reg2.RegistryError) as cm:
            reg.append_once(rec)
        self.assertIn("V1_TO_V2_MIGRATION_COMMIT_SHA_REQUIRED", str(cm.exception))
        self.assertEqual(gh.writes, 0)

        # Authorized migration succeeds
        reg.append_once(rec, v1_source_commit_sha=REV1_COMMIT)
        rev2_raw = gh.content

        # Downgrade 2 -> 1 rejected by transition verifier
        with self.assertRaises(reg2.RegistryError) as cd:
            reg2.verify_append_only_transition(rev2_raw, self.rev1_text)
        self.assertIn("SCHEMA_VERSION_DOWNGRADE_FORBIDDEN", str(cd.exception))

        # Tampering with historical records[0] bytes (e.g. sort_keys reordering) rejected
        reordered_rev2 = reg2.canonical_json(json.loads(rev2_raw)) + "\n"
        self.assertNotEqual(reordered_rev2, rev2_raw)
        with self.assertRaises(reg2.RegistryError) as ct:
            reg2.verify_append_only_transition(self.rev1_text, reordered_rev2)
        self.assertIn("HISTORICAL_RECORD_BYTES_CHANGED:0", str(ct.exception))

        # Git rollback to Rev 1 commit restores exact 389-byte Rev 1 cleanly readable by v2 reader
        rollback_commit, rollback_blob, rollback_content = gh.history[0]
        self.assertEqual(rollback_commit, REV1_COMMIT)
        self.assertEqual(rollback_blob, REV1_BLOB_SHA1)
        self.assertEqual(reg2.sha256_text(rollback_content), REV1_RAW_SHA256)
        gh_rolled = FakeGitHubCAS(rollback_content, initial_commit_sha=rollback_commit)
        doc_rb, blob_rb, _, _ = reg2.PersistentRegistryV2(gh_rolled, self.loc).read()
        self.assertEqual(doc_rb["schema_version"], 1)
        self.assertEqual(doc_rb["revision"], 1)
        self.assertEqual(blob_rb, REV1_BLOB_SHA1)

    # 14. Overlay & Inspector read-only DB evidence checks + static offline/immutability check
    def test_14_overlay_db_readonly_and_offline_immutability_guarantees(self) -> None:
        # Verify recovery-overlay.db in OVERLAY_R01_ZIP matches expected decision_id in read-only mode
        with zipfile.ZipFile(OVERLAY_R01_ZIP, "r") as zf:
            db_bytes = zf.read("recovery-overlay.db")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "overlay.db"
            p.write_bytes(db_bytes)
            con = sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True)
            con.execute("PRAGMA query_only=ON")
            try:
                row = con.execute("SELECT id, classification FROM decisions").fetchone()
            finally:
                con.close()
            self.assertEqual(row, (self.issue6["overlay_decision_id"], "POST_OUTCOME_UNRESOLVED"))
            self.assertEqual(p.read_bytes(), db_bytes)

        # Static offline & boundary check on registry_schema_v2.py
        src = Path(reg2.__file__).read_text(encoding="utf-8")
        for forbidden in ("HTTPSConnection", "urllib", "requests", "socket", "subprocess", "launch_operational_controller"):
            self.assertNotIn(forbidden, src)

        # Confirm input ZIP and Runtime R05.3 manifest remain byte-unchanged
        self.assertEqual(reg2.sha256_bytes(COMMIT_INPUTS_ZIP.read_bytes()), EXPECTED_COMMIT_INPUTS_ZIP_SHA256)
        self.assertEqual(reg2.sha256_bytes(R053_MANIFEST_PATH.read_bytes()), R053_EXPECTED_MANIFEST_SHA256)


if __name__ == "__main__":
    unittest.main(verbosity=2)
