# AB84D-R05-PROVENANCE-LAUNCH-GATE-R01 (`AB84D_D36C3B_PROVENANCE_LAUNCH_GATE_R05`)

- **Checkpoint**: `D3.6c3b` (`MILESTONE: 8 — Autonomous Supervisor`)
- **Authorization**: `GRANTED_ISOLATED_R05_DEVELOPMENT` (`LIVE_AUTHORIZATION=DISABLED`)
- **Classification**: `PASS_ISOLATED`

## 1. Mandatory R05 Provenance Launch Gate
- Integrated directly into `final_runtime_entrypoints.py:run_operational_controller()` right after `issue_independent_live_permit()` and BEFORE `UnifiedController` / `controller.begin_step('A')`.
- `provenance_gate_config: R05ProvenanceLaunchGateConfig` is a **required** parameter with **NO default, NO bypass flag, and NO legacy fallback**.
- `UnifiedController.begin_step()` independently calls `verify_launch_gate_proof()` on every `LIVE_BOUNDED` dispatch, blocking any alternate operational entrypoint that tries to call `UnifiedController` directly without a sealed `R05LaunchGateProof`.
- `launch_operational_controller.py` requires `<proposal_task_id>` and `<trusted_anchor_pin_json>` (loading `accepted_anchor_sha256` from the independent Owner-approved `TRUSTED_ANCHOR_PIN.json`, never from the adjacent Anchor file).
- `trusted_authority_db_root` is mandatory; `FORBIDDEN_R04_CANDIDATE_SHA256` (`a146d401...`) is explicitly rejected for R05.

## 2. Full 256-Bit Proposal-to-Plan Binding
- Without adding any unsupported R04 Plan or Permit fields or migrating V3 schema:
  - `b256 = SHA-256(f"{proposal_task_id}:{proposal_canonical_digest}:{proposal_payload_sha256}")` (64 hex chars = 256 bits)
  - `plan['steps'][0]['nonce'] == b256[0:32]` (128 bits, valid `[a-f0-9]{32}`)
  - `plan['steps'][1]['nonce'] == b256[32:64]` (128 bits, valid `[a-f0-9]{32}`)
  - `plan['plan_id'] == f"AB84D-LIVE-{b256[:16].upper()}"`
  - `plan['steps'][0/1]['task_id'] == f"AB7-AB84D-LIVE-{b256[:16].upper()}-A/B"`
- Verified 100% compatible with unmodified `live_plan_proposal.validate_proposal()`.

## 3. Honest Test Summary
- `test_r05_provenance_launch_gate`: **5/5 PASS** (`EXIT_CODE=0`, all 12 Phase C scenarios + full integrated offline E2E)
- `test_real_permit_v3_binding`: **7/7 PASS** (`EXIT_CODE=0`)
- `test_permit_remediation_r01_1`: **4/4 PASS** (`EXIT_CODE=0`)
- `test_inventory_reconciliation_r02`: **2/2 PASS** (`EXIT_CODE=0`)
- `test_live_plan_proposal`: **15/15 PASS** (`EXIT_CODE=0`)
- Legacy unguarded R04 tests calling `UnifiedController.begin_step()` directly on `LIVE_BOUNDED` without `R05LaunchGateProof`:
  - `test_temporal_recovery_r03`: **0/3 PASS** (`EXIT_CODE=1`, 3/3 blocked by `R05_PROVENANCE_GATE_REQUIRED_FOR_LIVE_DISPATCH` — proving no operational bypass!)
  - `test_http_ack_recovery_r02`: **4/7 PASS** (`EXIT_CODE=1`, 3/7 LIVE_BOUNDED direct-controller calls blocked by `R05_PROVENANCE_GATE_REQUIRED_FOR_LIVE_DISPATCH`).
