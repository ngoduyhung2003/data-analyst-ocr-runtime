# AB84D Post-Controller Callback Publisher R01

- **Task ID**: `AB84D-R04-POST-CONTROLLER-PUBLISHER-R01`
- **Checkpoint**: `D3.6c3b`
- **Milestone**: `8 — Autonomous Supervisor`
- **Authorization**: `ISOLATED_OFFLINE_IMPLEMENTATION` (`LIVE_AUTHORIZATION=DISABLED`)
- **Classification**: `PASS_ISOLATED`

## Architecture & Data-Flow

```text
Completed R04 Fixture (authority.db mode=ro + 4 archive files on disk)
  │  1. read_r04_live_authority_evidence() -> COMPLETE, causal A->B, 4-archive byte SHA-256
  ▼
Provenance Store V3 R01.1 (PROVENANCE_ANCHOR.json + provenance.db mode=ro)
  │  2. resolve_task_id_from_provenance() -> authoritative TASK_ID by session_id
  │  3. verify_canonical_provenance_and_permit() -> 3-way Permit ID + schema v3.0 + tip (seq, digest)
  ▼
SupervisorCallbackAdapter R02.2.1 (callback.db)
  │  4. submit_r04_live_callback() (or idempotent recovery if already persisted)
  │  5. readback_and_verify() -> atomic acknowledge() + idempotent replay + HWM readback
  ▼
Outbox Publisher (offline local dir; OneDrive blocked while offline_only=True)
  │  6. _publish_callback_pair() -> exclusive ('xb' + fsync) <task_id>.callback.json + <task_id>.sha256 (LF 0x0A)
  │     - Duplicate -> DUPLICATE_PUBLICATION_FORBIDDEN
  │     - Partial pair after power loss -> PARTIAL_PUBLICATION_BLOCKER (fail-closed)
  ▼
Independent Disk Verification
     7. verify_published_callback_pair() -> strict sidecar parsing, LF check, byte SHA-256, internal result_sha256
```

## Safety Invariants
- Zero modifications to Runtime R04, Provenance Store V3 R01.1, SupervisorCallbackAdapter R02.2.1, or Pilot R01.2.
- Zero Worker execution (`worker_executions = 0`); no Controller or AgentAPI code imported or callable.
- Offline guard enforced (`offline_test_guard/sitecustomize.py`) + explicit `ONEDRIVE_OUTBOX_FORBIDDEN_IN_OFFLINE_MODE` guard.
- Zero production DB or Anchor created.

## Test Verification
- `test_publish_r04_session_callback.py`: **10/10 PASS** (covering all 13 required scenarios), `EXIT_CODE=0`.
