# AB84D-R05-PROVENANCE-LAUNCH-GATE-R01-1 — FINAL R05 CANDIDATE

- **Checkpoint**: `D3.6c3b` (`MILESTONE: 8 — Autonomous Supervisor`)
- **Authorization**: `ISOLATED_R05_DEVELOPMENT` (`LIVE_AUTHORIZATION=DISABLED`)
- **Classification**: `PASS_ISOLATED`

## Closed Acceptance Gaps
1. **Task A — Independent Trust Configuration (`launch_operational_controller.py`)**:
   - `verify_extracted_candidate_manifest()` verifies `SHA256SUMS.txt` against an independently supplied `expected_candidate_manifest_sha256` (avoiding circular archive-hash dependency) and validates every extracted file on disk before comparing against `manifest['candidate_sha256']`.
   - `CANONICAL_TRUSTED_AUTHORITY_ROOT = Path(r'D:\AI-SYSTEM\AB84D_OPERATIONAL_SESSIONS')` is independently pinned (never derived from `sdir.parent`).
   - `load_and_verify_trusted_anchor_pin()` verifies `TRUSTED_ANCHOR_PIN.json` against Owner-approved SHA-256 `f0693c7a10b3e424d27231a26200a3a9ec4590ec6a11f2c76fbda9f491b3ef9e` and cross-verifies `PROVENANCE_ANCHOR.json` SHA-256 and DB UUID.
2. **Task B — Regression Closure (Real R04 Ceilings + 6 Previously Blocked Cases)**:
   - Aligned `r04_live_permit_verifier.py` with exact Runtime R04 `unified_live_candidate.PROPOSED_CEILINGS` (`max_get<=32`, `max_issue_post<=2`, `max_comment_post<=2`, `max_dispatch<=2`, `max_echo<=2`, `max_uncertain_retry==0`, `max_duration_seconds<=7200`).
   - Adapted `test_http_ack_recovery_r02.py` (`_make_active_controller_env`) to execute the real `enforce_r05_provenance_launch_gate()` with a 256-bit bound proposal and isolated `ProvenanceStoreV3`.
   - `test_temporal_recovery_r03`: **3/3 PASS** (`EXIT_CODE=0`); `test_http_ack_recovery_r02`: **7/7 PASS** (`EXIT_CODE=0`).
3. **Task C — Actual `run_operational_controller()` Entrypoint Acceptance (`test_r05_actual_entrypoint.py`)**:
   - **4/4 PASS** (`EXIT_CODE=0`): proves gate failure -> 0 dispatches + HALT; valid gate -> durable V3 provenance (`ADMITTED` + `HANDOFF_RESERVED` + `EXECUTING`) committed BEFORE first mocked `ScriptedWire.exchange()` call; crash during gate -> 0 dispatches + HALT; tampered pin/manifest/file rejected.
4. **Total Regression Coverage**: **75/75 PASS** across 9 suites, `0` failed, `0` skipped.
