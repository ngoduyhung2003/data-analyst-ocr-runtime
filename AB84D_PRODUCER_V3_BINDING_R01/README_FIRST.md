# AB84D Producer-to-Provenance-V3 Integration (`AB84D-PRODUCER-V3-BINDING-R01`)

- **Checkpoint**: `D3.6c3b` (`MILESTONE: 8 — Autonomous Supervisor`)
- **Authorization**: `ISOLATED_OFFLINE_IMPLEMENTATION` (`LIVE_AUTHORIZATION=DISABLED`)
- **Classification**: `PASS_ISOLATED`

## Architecture

Single-writer thin integration adapter (`producer_v3_bridge.py`) closing the Producer-to-V3 Binding Gap without creating a second authoritative provenance writer:

```text
Proposal Payload (strict JSON + schema + ORCH07 guard via proposal_registry.py)
  -> ProducerV3Bridge.register_proposal() -> ProvenanceStoreV3.register_proposal()
  -> ProducerV3Bridge.admit_proposal()    -> OwnerAuthorityVerifier (synthetic mock in offline tests) -> ProvenanceStoreV3.record_admission()
  -> ProducerV3Bridge.reserve_handoff()   -> ProvenanceStoreV3.reserve_handoff() [BEFORE execution]
  -> ProducerV3Bridge.execute_and_reconcile_synthetic() [Pre-execution provenance gate -> 1x synthetic R04 fixture -> ProvenanceStoreV3.reconcile_from_r04_authority()]
  -> Publisher R01 (publish_r04_session_callback.py) -> Transport Outbox Fixture
  -> Ingress Receiver R01 (callback_ingress_receiver.py) -> Unmodified Callback Adapter R02.2.1 -> Verified ACK & Receipt
```

## Initializer CLI Resolution
Inspected `D:\AI-SYSTEM\AB84D_PROVENANCE_STORE_V3_R01_1\init_canonical_provenance.py` lines 27–35:
- `--confirm-owner-init` **IS REQUIRED** (omitting it exits with code `2` and prints `BLOCKED: --confirm-owner-init is required for one-shot canonical provenance initialization.`, verified in `test_07`).
- Exact one-shot command (NOT executed):
```powershell
python -B "D:\AI-SYSTEM\AB84D_PROVENANCE_STORE_V3_R01_1\init_canonical_provenance.py" --db-path "D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\provenance.db" --anchor-path "D:\AI-SYSTEM\AB84D_PROVENANCE_CANONICAL\PROVENANCE_ANCHOR.json" --confirm-owner-init
```

## Test Verification
- `test_producer_v3_e2e.py`: **7/7 PASS**, `EXIT_CODE=0` under verified pinned `offline_test_guard/sitecustomize.py`.
