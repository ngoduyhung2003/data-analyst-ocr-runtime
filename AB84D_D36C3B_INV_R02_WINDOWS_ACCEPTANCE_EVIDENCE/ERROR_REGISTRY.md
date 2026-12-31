# ERROR REGISTRY — R02 WINDOWS OPERATIONAL ACCEPTANCE

| ID | Test / Component | Category | Root Cause | Windows Status | Runtime Impact |
| --- | --- | --- | --- | --- | --- |
| WIN-ERR-01 | `test_final_runtime_v1.test_1_op_e01_residual_cross_process_durable_authority_verification` | Obsolete Historical Test | Calls `record_durable_consent_issuance()`, intentionally disabled with `PUBLIC_OPERATIONAL_ISSUANCE_FORBIDDEN` in later security hardening. | Known historical error (matches Linux baseline) | NONE |
| WIN-ERR-02 | `test_final_runtime_v1.test_3_op_e04_blocks_generic_callback_even_with_operational_mode_false` | Obsolete Historical Test | Same as WIN-ERR-01 (`PUBLIC_OPERATIONAL_ISSUANCE_FORBIDDEN`). | Known historical error (matches Linux baseline) | NONE |
| WIN-ERR-03 | `test_final_runtime_v1.test_5_final_entrypoints_fail_closed_when_evidence_missing` | Obsolete Historical Test | Passes legacy kwarg `watcher_lease_evidence` removed from `run_operational_controller()`. | Known historical error (matches Linux baseline) | NONE |
| WIN-ERR-04 | `test_operational_integration_01` | Obsolete Historical Test | Imports removed V1 symbol `ProductionActivationGate` from `operational_https_transport`. | Known historical error (matches Linux baseline) | NONE |
| WIN-ERR-05 | `test_operational_integration_02` | Obsolete Historical Test | Imports removed V1 symbol `seal_owner_consent_issuance` from `operational_authority`. | Known historical error (matches Linux baseline) | NONE |
| WIN-ERR-06 | `test_native_admitted_loopback.LoopbackIntegrationTests.setUpClass` | Test Environment Tooling | Calls `openssl req` CLI to generate self-signed loopback test cert; `openssl` is not in default Windows `PATH`. | **16/16 PASS** when existing `C:\Program Files\Git\usr\bin\openssl.exe` is added to `PATH` | NONE (production uses Python `ssl`, not `openssl` CLI) |
| WIN-SKIP-01 | Linux-only negative test | Platform Skip | Skipped with `'Linux rejection only'` on Windows. | Expected platform skip | NONE |
| LINUX-RES-01..07 | 7 Windows CMD/Win32/NTFS tests (`test_hardening_r02_closure`, `test_operational_launch_closure_r01`, `test_ready_entrypoint_closure_r02`, `test_ready_lifecycle_hardening_r01` x4) | Linux Baseline Only | Failed on Linux due to Windows-specific CMD/Win32/NTFS behavior. | **ALL 7 PASS ON WINDOWS** | RESOLVED |

**Open Runtime Defects**: `0`
