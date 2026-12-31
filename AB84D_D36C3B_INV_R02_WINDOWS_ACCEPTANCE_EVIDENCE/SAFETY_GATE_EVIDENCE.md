# SAFETY GATE EVIDENCE (READ-ONLY VERIFICATION)

| Safety Gate | Target / Path | Observed State / Hash | Verdict |
| --- | --- | --- | --- |
| Legacy HALT | `D:\AI-SYSTEM\AI_AGENT_BRIDGE_AB1_1A\state\AB84_loop_service\halt.json` | `afe095b923a9fae93a734cde9bf4d602a0f34c30eabc69a7ef45ec6fb7ecddc0` (`REVIEW_REQUIRED_NO_RETRY`) | PASS (INTACT) |
| Fixture HALT | `D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A\state\AB84_loop_service\halt.json` | `fe320b7b548ac755d0626870ff8d8b261b522c7564b2a58c1086a0f514c23b95` (`DISPOSABLE_SYNTHETIC_FIXTURE`, `REVIEW_REQUIRED_NO_RETRY`) — matches `SAFETY_READBACK.md` | PASS (INTACT) |
| Sidecar Original Hash | `C:\Users\Asus-FPT\.gemini\config\sidecars\ab84d-ready-probe-once\sidecar.json` | `fe1a501ede4edd740e91380f8253779fe21678e12f4630dc6606d608095fc80d` — exact match to original baseline | PASS (INTACT) |
| Project & Grants Binding | `C:\Users\Asus-FPT\.gemini\config\projects\7b27e1a8-2658-4eb5-906d-ea03721fb327.json` | `sidecarId=ab84d-ready-probe-once`, fixture `folderUri`, exact 3 `permissionGrants.allow` rules | PASS |
| 5 Automations Paused | `C:\Users\Asus-FPT\.gemini\config\sidecars\*` (5 configs: `ab2-native-echo-once`, `ab21-event-once`, `ab7-slot-once`, `ab84d-context-probe`, `ab84d-ready-probe-once`) | All 5 sidecar configs present; UI pause toggle is `UNVERIFIED_FROM_CLI_ONLY` — Owner visual check required immediately prior to LIVE activation | VERIFY_IN_UI_PRE_LIVE |
| Physical Locks (Legacy) | `state\AB7_slot_recycle.lock`, `state\AB74_runtime_service\watch.lock` | `FREE`, `FREE` (non-blocking `msvcrt.locking` check) | PASS |
| Physical Locks (Fixture) | `state\AB7_slot_recycle.lock`, `state\AB74_runtime_service\watch.lock` (no 3rd lock active) | `FREE`, `FREE`; `controller.lock`/`authority.lock`/root `*.lock` ABSENT | PASS |
| Scheduler | `AI_AGENT_BRIDGE_RUNTIME_SERVICE` | `Disabled` (`Enabled=False`) | PASS |
| Fixture Slot & Archive | `D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\AI_AGENT_BRIDGE_AB1_1A` | `inbox/`=0, `outbox/`=0, `.agents/`=0 (hooks rolled back), `rec.inventory`=0 | PASS (CLEAN) |
| Historical Sessions | `D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\*` | All 16 historical dirs preserved untouched (`live_inv_r01_04/04b/04c`, `live_r03_01..03`, `ready_r02_01..07`, `run_01..03`) | PASS |
| Baseline Archives | `AB84D_D36C3B_FINAL_RUNTIME_V1_R02.zip`, `WINDOWS_READY_PILOT_01/02_EVIDENCE.zip` | All 3 SHA-256 hashes match `SAFETY_READBACK.md` exactly | PASS |
