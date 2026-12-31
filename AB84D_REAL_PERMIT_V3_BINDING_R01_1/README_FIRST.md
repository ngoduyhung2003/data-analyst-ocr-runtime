# AB84D-REAL-PERMIT-V3-BINDING-R01-1 — TARGETED PERMIT REMEDIATION

- **Checkpoint**: `D3.6c3b` (`MILESTONE: 8 — Autonomous Supervisor`)
- **Authorization**: `ISOLATED_OFFLINE_DEVELOPMENT` (`LIVE_AUTHORIZATION=DISABLED`)
- **Classification**: `PASS_ISOLATED`

## Closed Findings
1. **`PERMIT-V3-01` (Cross-Proposal Permit Substitution)**:
   - Cryptographically binds registered Proposal `(task_id, canonical_digest)` → R04 Plan (`plan_id = AB84D-LIVE-<TAG16>`, `steps[A/B].task_id = AB7-AB84D-LIVE-<TAG16>-A/B`, `digest(plan_obj) == plan_sha256`) → activated R04 Permit (`permit.plan_sha256`) → `authority.db.plan_sha256` without inventing any unsupported R04 Permit fields or modifying Runtime R04 / V3 schema.
2. **`PERMIT-V3-02` (Recovery Binding Substitution After Admission)**:
   - Raw `reserve_handoff()` is blocked for `R04_AUTHORITY_DB_LIVE_BOUNDED` admissions (`RAW_RESERVE_HANDOFF_FORBIDDEN_FOR_R04_LIVE_USE_RECOVER_FROM_AUTHORITY`).
   - `recover_handoff_from_r04_authority()` re-reads `admissions.permit_id` and `proposals.(task_id, canonical_digest)`, re-verifies `authority.db` + `permit_evidence` + `plan_obj`, rejects any caller substitution of `session_id`/`plan_sha256`/`candidate_sha256`/`authority_db_uuid`/`permit_id`, and derives handoff bindings exclusively from verified `authority.db`.
3. **`PERMIT-V3-03` (Complete Temporal Contract)**:
   - Enforces `issued_at <= confirmed_at <= now_utc < expires_at`, rejecting future-issued, future-confirmed, out-of-order, and exact-expiry-boundary permits.
4. **Additional R04 Contract Checks**:
   - Enforces exact operational repository (`ngoduyhung2003/ai-agent-bridge-queue`, `1476547815`), distinct valid role UUIDs, operational ceilings (`<= 32/2/2/2`), `ACTIVE` / `LIVE_PERMIT_ACTIVE` pre-dispatch lifecycle (`steps == ['NEW', 'NEW']`), and optional `trusted_authority_db_root` containment.

## Real Controller Launch Gate (Honest Source Assessment)
- Unmodified Runtime R04 `final_runtime_entrypoints.py:run_operational_controller()` calls `issue_independent_live_permit()` (line 864) and proceeds directly to `controller.begin_step('A')` (line 895) WITHOUT calling `ProvenanceStoreV3`.
- Therefore, `execute_and_reconcile_synthetic()` is an isolated test harness ONLY; enforcing durable V3 provenance before real Controller dispatch requires either a future authorized Controller launch wrapper or a bounded R05 hook between line 872 and line 895.

## Tests
- `test_real_permit_v3_binding`: **7/7 PASS**, `EXIT_CODE=0`
- `test_permit_remediation_r01_1`: **4/4 PASS**, `EXIT_CODE=0`
