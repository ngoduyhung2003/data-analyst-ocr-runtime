# Proposal Controller Bridge R02 — Closure of BRIDGE-01

- **Task ID**: `AB84D-PROPOSAL-CONTROLLER-BRIDGE-R02`
- **Checkpoint**: `D3.6c3b`
- **Milestone**: `8 — Autonomous Supervisor`
- **Authorization**: `ISOLATED_OFFLINE_REMEDIATION`
- **Runtime R04 Status**: `IMMUTABLE` (original `230/230` manifest preserved untouched; isolated `r04_runtime/` copy used only inside sandbox)
- **Live Authorization**: `DISABLED` (`live_authorized=False`, `dispatch_authorized=False`, `executable=False` on all bridge artifacts)

## 1. Confirmed Finding Closed (`BRIDGE-01`)

**Finding**: *Proposal-to-Controller Binding Not Proven*.
In Bridge R01, `test_01` generated an independent `session_id` and placeholder `plan_sha256 = 'a' * 64`, `_run_r04_controller_sandbox()` built its R04 Controller environment independently, and `session_id`/`plan_sha256` in the returned dictionary were copied from handoff inputs rather than read from actual R04 `AuthorityStore`.

**Closure in Bridge R02**:
1. **Pre-Reservation Preparation**: The isolated R04 Controller session and canonical plan are prepared *before* `reserve_handoff()`, so `session_id` and `plan_sha256` are derived directly from actual R04 `AuthorityStore` (`authority.db` `meta.record`) via `read_authoritative_controller_state()`.
2. **Unified Binding**: `ProposalHandoffAdapter.reserve_handoff()` binds `(task_id, repository_id, issue_id, payload_sha256, canonical_digest, expires_at, permit_id, session_id, plan_sha256)` in `handoff_sessions` with `UNIQUE(task_id)` and `UNIQUE(session_id)`, and requires `authority_db_path` to be bound to the actual R04 `AuthorityStore`.
3. **Pre-Execution Authoritative Revalidation**: Before invoking the Controller runner (`runner_fn`), `execute_sandbox_handoff()` reads `authority.db` in read-only SQLite URI mode (`file:...?mode=ro`) and verifies `pre_auth["session_id"] == session_id` and `pre_auth["plan_sha256"] == plan_sha256`. Any mismatch halts `HALTED_FAIL_CLOSED` with **zero mocked dispatches**.
4. **Post-Execution Independent Readback**: After `runner_fn` returns, `execute_sandbox_handoff()` ignores caller-supplied `session_id`/`plan_sha256`/`authority_status` for authority verification and independently reads `authority.db` directly:
   - `post_auth["session_id"] == session_id`
   - `post_auth["plan_sha256"] == plan_sha256`
   - `post_auth["status"] == "COMPLETE"`
   - `post_auth["steps"]` has `A=RELEASED` and `B=RELEASED`
   - `post_auth["active_reservation"] is None`
   - Causal `history` proves Step A reached `RELEASED` strictly before Step B began.
5. **Strict 4-Archive Verification**: Before transitioning to `COMPLETE_MOCKED`, all four 64-hex archive digests (`archive_a_sha256`, `archive_b_sha256`, `lifecycle_a_sha256`, `lifecycle_b_sha256`) are required, validated as 64-hex lowercase digests, matched against `post_auth["steps"]`, and (when paths are present) verified against on-disk archive bytes.
6. **Verified Terminal Row Update**: `_update_handoff_terminal()` asserts `cur.rowcount == 1` inside an `IMMEDIATE` transaction; otherwise it rolls back and raises `HandoffDatabaseError("HANDOFF_TERMINAL_UPDATE_ROWCOUNT_MISMATCH")`.
7. **Zero Automatic Retries**: Any post-execution binding mismatch, archive tampering, or uncertain Controller outcome marks `HALTED_UNCERTAIN` / `HALTED_FAIL_CLOSED` permanently and never triggers retry.

## 2. Two-Step A/B Fixture Semantics

Runtime R04's unmodified `final_runtime_entrypoints.py` executes a two-step (`A -> B`) synthetic `echo_ping` plan. Both fixture steps belong to this single isolated synthetic integration test to verify causal ordering (`A=RELEASED` before `B`) without modifying Runtime R04 or creating an R05 derivative. This does **not** generalize one real production task into two real executions.

## 3. Verification Summary

- **Preserved Admission Gate R03 + Registry R02 Suite**: `37/37 PASS` (`ACTUAL_EXIT_CODE=0`)
- **Proposal Controller Bridge R02 Suite**: `14/14 PASS` (`ACTUAL_EXIT_CODE=0`, preserving all 16 Bridge R01 scenarios semantically + 10 new `BRIDGE-01` adversarial tests)
- **Offline Guard**: Blocks real `socket.connect` and real `agentapi` subprocess invocation (`test_14`).
- **Immutability**: Original Runtime R04 (`230/230` manifest) and Bridge R01 Evidence ZIP (`fccf52521900a9aa1ec37d3196dcc43fefb85681e7fd7b8288eb5fc752713675`) verified unchanged.

## 4. Residual Limitations

1. **Mocked Authority Only**: Uses `SyntheticMockOwnerVerifier` inside the isolated sandbox. Real foreground Owner Permit issuance/verification is `NOT_TESTED` and rejected in production mode.
2. **Mocked External Boundaries**: Uses R04's `ScriptedWire` and `FixtureBoundedDispatchAdapter`. Zero real GitHub API calls and zero real Antigravity AgentAPI dispatches occurred.
3. **Supervisor Result Callback**: Not implemented in this milestone.
4. **No Production Cutover**: `LIVE_AUTHORIZATION=DISABLED`.
