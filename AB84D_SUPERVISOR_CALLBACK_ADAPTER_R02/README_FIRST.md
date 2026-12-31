# AB84D SupervisorCallbackAdapter R02 (Schema v2.0)

- **Task ID**: `AB84D-SUPERVISOR-CALLBACK-ADAPTER-R02`
- **Checkpoint**: `D3.6c3b` | **Milestone**: `8 — Autonomous Supervisor`
- **Status**: **`PASS_ISOLATED`** *(NOT `PASS_LIVE`)*
- **Runtime R04 / Callback R01.1 / Bridge R02**: **`IMMUTABLE`** (verified unchanged)

## 1. Two-Mode Architecture

| Property | `SANDBOX_MOCKED` | `R04_LIVE_BOUNDED` |
|---|---|---|
| Entrypoint | `SupervisorCallbackAdapter(handoff)` + `submit_callback()` | `SupervisorCallbackAdapter.for_r04_live(db_path)` + `submit_r04_live_callback()` |
| `terminal_state` | `COMPLETE_MOCKED` (SQLite `CHECK`) | `COMPLETE` (SQLite `CHECK`, read from `authority.db` `mode=ro`) |
| `live_authorized` | `False` (`0`, SQLite `CHECK`) | Derived from `authority.db` `permit.live_authorized` (`True` / `1`) |
| `dispatch_authorized` | `False` (`0`, SQLite `CHECK`) | Derived from `authority.db` `steps[*].dispatch_confirmed_at` (`True` / `1`) |
| `authorization_origin` | `OFFLINE_SYNTHETIC_MOCK_NOT_REAL_OWNER` | `R04_AUTHORITY_DB_LIVE_BOUNDED` |
| `candidate_sha256` | Optional (R01.1 compat) | Mandatory 64-hex (SQLite `CHECK` + matched against `authority.db` & `permit`) |
| Authoritative Source | `handoff_sessions` (Bridge R02) | Read-only SQLite `authority.db` (`mode=ro`) |
| Execution Authority | None (evidence only) | None (evidence only; never creates/modifies/activates permits) |

## 2. Offline Verification Results (`28 / 28 PASS`, Exit Code `0`)

- `test_supervisor_callback_r01`: `10/10 PASS` (`1.203s`, exit code `0`)
- `test_supervisor_callback_r01_1`: `8/8 PASS` (`1.712s`, exit code `0`)
- `test_supervisor_callback_r02`: `10/10 PASS` (`0.808s`, exit code `0`, including real read-only copy of historical `LIVE06` `authority.db`, 6-process concurrent ACK, v1.0 silent-migration rejection, and offline guard proof)

## 3. Error Registry Update

- **`CONTRACT_INCOMPATIBLE_MOCKED_VS_LIVE_R04`**: **CLOSED_SCOPED (R02 Schema v2.0)** — replaced R01.1's single-mode `COMPLETE_MOCKED` / `live_authorized=0` lock with explicit two-mode schema v2.0 (`SANDBOX_MOCKED` vs `R04_LIVE_BOUNDED`) without weakening R01.1 invariants or modifying R04/R01.1/Bridge R02.

## 4. Remaining Limitations

1. `PASS_ISOLATED` only; live post-Controller → OneDrive Cloud → Supervisor E2E is not yet executed (`PASS_LIVE` not claimed).
2. `R04_LIVE_BOUNDED` verifies an already-completed `authority.db` on local disk (`mode=ro`); it does not verify live OneDrive sync or trigger Master Supervisor wake.
