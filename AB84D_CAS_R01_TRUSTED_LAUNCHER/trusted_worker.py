"""Isolated Mock-Only Subprocess Worker for AB84D-CAS-R01-TRUSTED-LAUNCHER.

Reuses unchanged registry_schema_v2.py, github_client.py, and cas_binding.py.
- Receives mock credential, sealed permit, and target record ONLY via anonymous stdin pipe.
- Independently verifies Windows process identity, Queue env isolation, permit binding,
  and durable journal integrity BEFORE any synthetic PUT.
- Actively blocks real network sockets (socket.socket + urllib.request.build_opener).
- Never retries on lost ACK, timeout, or crash; preserves HOLD state durably.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import registry_schema_v2 as reg2
from cas_binding import MockAdmission, SyntheticWire, admitted_mock_binding
from durable_permit_journal import (
    JournalError,
    PermitBindingError,
    PermitConsumedError,
    consume_permit_atomic,
    finalize_permit_outcome,
)
from windows_security_gate import (
    AclSecurityError,
    QueueCredentialLeakError,
    SecurityContextError,
    assert_no_queue_credentials_inherited,
    inspect_windows_process_context,
    validate_windows_process_context,
)

EXIT_OK = 0
EXIT_DENIED = 2
EXIT_UNCERTAIN_HOLD = 3
EXIT_SECURITY_CONTEXT_DENIED = 4
EXIT_PERMIT_OR_JOURNAL_DENIED = 5
EXIT_CRASH_SIMULATED = 77


def _run_worker_inner() -> int:
    # 1. Independently verify zero Queue credentials inherited in child environment
    assert_no_queue_credentials_inherited(dict(os.environ))

    # 2. Read execution bundle from anonymous stdin pipe ONLY
    raw_in = sys.stdin.read()
    if not raw_in.strip():
        print(json.dumps({"status": "DENIED", "reason": "EMPTY_STDIN_BUNDLE"}))
        return EXIT_DENIED
    bundle = json.loads(raw_in)

    mode = bundle.get("mode", "success")
    if mode not in ("success", "lost_ack", "crash", "conflict"):
        print(json.dumps({"status": "DENIED", "reason": f"INVALID_MODE:{mode}"}))
        return EXIT_DENIED

    mock_credential = bundle.get("mock_credential")
    if mock_credential != "MOCK_REGISTRY_ONLY":
        print(json.dumps({"status": "DENIED", "reason": "MOCK_CREDENTIAL_REJECTED"}))
        return EXIT_DENIED

    # 3. Verify Windows process security context inside child
    ctx = inspect_windows_process_context()
    validate_windows_process_context(
        ctx,
        expected_user_sid=bundle.get("expected_user_sid"),
        expected_user_account=bundle.get("expected_user_account"),
        require_non_elevated=bool(bundle.get("require_non_elevated", True)),
        min_integrity_level=bundle.get("min_integrity_level", "MEDIUM"),
    )

    journal_path = Path(bundle["journal_path"])
    anchor_path = Path(bundle["anchor_path"]) if bundle.get("anchor_path") else None
    signing_key = bytes.fromhex(bundle["signing_key_hex"])
    permit = bundle["permit"]
    record = bundle["record"]
    now_utc = bundle["now_utc"]
    initial_registry_raw = bundle["initial_registry_raw"]
    target = bundle["target"]
    repo, branch, rpath = target["repository"], target["branch"], target["path"]

    # 4. Pre-compute exact serialized target payload & current wire blob SHA before consuming permit
    wire = SyntheticWire(initial_registry_raw)
    wire.mode = "" if mode in ("success", "crash") else mode
    current_blob_sha = reg2.git_blob_sha1(initial_registry_raw.encode("utf-8"))

    # Compute exact expected target serialized bytes using unchanged registry_schema_v2
    current_doc = json.loads(initial_registry_raw)
    raw_slices = reg2.extract_raw_record_slices(initial_registry_raw)
    updated_doc, outcome = reg2.append_v2_record(current_doc, record)
    if outcome != "NEW":
        print(json.dumps({"status": "DENIED", "reason": f"APPEND_OUTCOME:{outcome}"}))
        return EXIT_DENIED
    expected_serialized = reg2.serialize_registry_preserving_raw_records(updated_doc, raw_slices)
    expected_payload_sha256 = reg2.sha256_text(expected_serialized)

    # 5. Atomic durable journal consumption & full permit verification BEFORE any synthetic PUT
    consume_permit_atomic(
        journal_path,
        permit=permit,
        signing_key=signing_key,
        now_utc=now_utc,
        expected_repository=repo,
        expected_branch=branch,
        expected_path=rpath,
        expected_blob_sha=current_blob_sha,
        expected_payload_sha256=expected_payload_sha256,
        anchor_path=anchor_path,
        expected_owner_sid=ctx.user_sid,
    )

    # Crash simulation AFTER durable consumption (must stay RESERVED_IN_FLIGHT -> HOLD on restart)
    if mode == "crash":
        os._exit(EXIT_CRASH_SIMULATED)

    # 6. Execute synthetic CAS append through UNCHANGED cas_binding + registry_schema_v2
    admission = MockAdmission(authorized=True, credential=mock_credential)
    binding = admitted_mock_binding(wire, admission)
    core = reg2.PersistentRegistryV2(binding, reg2.RegistryLocation(repo, branch, rpath))
    try:
        receipt = core.append_once(record)
        if receipt.get("raw_sha256") != expected_payload_sha256:
            raise reg2.RegistryUncertain("PAYLOAD_SHA256_MISMATCH_AFTER_WRITE")
        binding.verify_readback(receipt)
        finalize_permit_outcome(
            journal_path,
            permit_id=permit["permit_id"],
            final_state="COMPLETED_VERIFIED",
            details={"commit_sha": receipt["commit_sha"], "content_sha": receipt["content_sha"]},
            anchor_path=anchor_path,
        )
        put_count = sum(1 for c in wire.calls if c[0] == "PUT")
        print(
            json.dumps({
                "status": "MOCK_READBACK_OK",
                "permit_id": permit["permit_id"],
                "commit_sha": receipt["commit_sha"],
                "content_sha": receipt["content_sha"],
                "raw_sha256": receipt["raw_sha256"],
                "put_calls": put_count,
                "worker_sid": ctx.user_sid,
                "worker_integrity": ctx.integrity_level,
            })
        )
        return EXIT_OK
    except reg2.RegistryConflict as exc:
        finalize_permit_outcome(
            journal_path,
            permit_id=permit["permit_id"],
            final_state="HOLD_UNCERTAIN",
            details={"reason": str(exc)},
            anchor_path=anchor_path,
        )
        print(json.dumps({"status": "CONFLICT_HOLD_NO_RETRY", "reason": str(exc)}))
        return EXIT_UNCERTAIN_HOLD
    except reg2.RegistryUncertain as exc:
        finalize_permit_outcome(
            journal_path,
            permit_id=permit["permit_id"],
            final_state="HOLD_UNCERTAIN",
            details={"reason": str(exc)},
            anchor_path=anchor_path,
        )
        print(json.dumps({"status": "UNCERTAIN_HOLD_NO_RETRY", "reason": str(exc)}))
        return EXIT_UNCERTAIN_HOLD
    finally:
        admission.close()


def main() -> int:
    try:
        with (
            patch("socket.socket", side_effect=AssertionError("NETWORK_DENIED")),
            patch("urllib.request.build_opener", side_effect=AssertionError("NETWORK_DENIED")),
        ):
            return _run_worker_inner()
    except (SecurityContextError, AclSecurityError, QueueCredentialLeakError) as exc:
        print(json.dumps({"status": "SECURITY_DENIED", "reason": str(exc)}))
        return EXIT_SECURITY_CONTEXT_DENIED
    except (PermitBindingError, JournalError, PermitConsumedError) as exc:
        print(json.dumps({"status": "PERMIT_OR_JOURNAL_DENIED", "reason": str(exc)}))
        return EXIT_PERMIT_OR_JOURNAL_DENIED
    except Exception as exc:
        print(json.dumps({"status": "DENIED", "reason": f"{type(exc).__name__}:{exc}"}))
        return EXIT_DENIED


if __name__ == "__main__":
    raise SystemExit(main())
