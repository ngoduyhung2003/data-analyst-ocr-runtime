"""Offline tests for R01.1 callback-pair publisher; no OneDrive access."""
from __future__ import annotations
import hashlib
import importlib.util
import sys
import tempfile
import types
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent
guard = types.ModuleType("offline_guard_verifier")
guard.verify_and_activate_offline_guard = lambda *_a, **_k: {
    "guard_verified": True, "socket_blocked": True, "agentapi_blocked": True
}
sys.modules["offline_guard_verifier"] = guard
for name in ("admission_gate", "proposal_handoff_adapter", "proposal_registry", "supervisor_callback_adapter"):
    mod = types.ModuleType(name)
    if name == "admission_gate":
        mod.SyntheticMockOwnerVerifier = object
        mod.ProposalAdmissionGate = object
    elif name == "proposal_handoff_adapter":
        mod.ProposalHandoffAdapter = object
    elif name == "proposal_registry":
        mod.PROPOSAL_REPO_ID = 0
    elif name == "supervisor_callback_adapter":
        mod.SupervisorCallbackAdapter = object
        mod.compute_result_sha256 = lambda *_a, **_k: ""
    sys.modules[name] = mod

spec = importlib.util.spec_from_file_location("pilot_r011", BASE / "run_callback_transport_pilot_r01_1.py")
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)

class TestCallbackPairPublisher(unittest.TestCase):
    def test_exact_owner_approved_filenames_and_hash(self):
        with tempfile.TemporaryDirectory() as td:
            payload = b'{"synthetic":true,"live_authorized":false}\\n'
            env, sha, digest = pilot._publish_callback_pair(Path(td), "SYNTH-LIVE-CBK-PILOT-R01-001", payload)
            self.assertEqual(env.name, "SYNTH-LIVE-CBK-PILOT-R01-001.callback.json")
            self.assertEqual(sha.name, "SYNTH-LIVE-CBK-PILOT-R01-001.sha256")
            self.assertEqual(hashlib.sha256(env.read_bytes()).hexdigest(), digest)
            self.assertEqual(sha.read_text("ascii"), f"{digest}  {env.name}\\n")

    def test_existing_envelope_blocks_without_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            env = Path(td) / "TASK.callback.json"
            env.write_bytes(b"owner-existing")
            with self.assertRaises(FileExistsError):
                pilot._publish_callback_pair(Path(td), "TASK", b"new")
            self.assertEqual(env.read_bytes(), b"owner-existing")
            self.assertFalse((Path(td) / "TASK.sha256").exists())

    def test_existing_checksum_rolls_back_new_envelope(self):
        with tempfile.TemporaryDirectory() as td:
            sha = Path(td) / "TASK.sha256"
            sha.write_bytes(b"owner-existing-checksum")
            with self.assertRaises(FileExistsError):
                pilot._publish_callback_pair(Path(td), "TASK", b"new-payload")
            self.assertFalse((Path(td) / "TASK.callback.json").exists())
            self.assertEqual(sha.read_bytes(), b"owner-existing-checksum")

    def test_unsafe_task_id_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError):
                pilot._publish_callback_pair(Path(td), "../TASK", b"payload")
            self.assertEqual(list(Path(td).iterdir()), [])

if __name__ == "__main__":
    unittest.main(verbosity=2)
