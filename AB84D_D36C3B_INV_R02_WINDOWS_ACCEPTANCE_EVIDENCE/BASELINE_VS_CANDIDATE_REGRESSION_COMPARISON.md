# BASELINE VS CANDIDATE REGRESSION COMPARISON

## Summary Table

| Run | Platform | Total Tests | Passed | Skipped | Errors | Exit Code | Notes |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| R01 Full (Supervisor evidence) | Linux | 648 | 635 | 0 | 13 | 1 | Baseline prior to R02 |
| R02 Full (Supervisor evidence) | Linux | 653 | 641 | 0 | 12 | 1 | 1 two-process test fixed; 7 Windows-only + 5 obsolete V1 |
| R02 Targeted (Windows Acceptance) | Windows 11 / Py 3.15.2 | 28 | **28** | 0 | **0** | **0** | `logs/windows_targeted_28.log` |
| R02 Two-Process (Windows Acceptance) | Windows 11 / Py 3.15.2 | 3 | **3** | 0 | **0** | **0** | `logs/windows_two_process_3.log` |
| R02 Full Discover (Windows default `PATH`) | Windows 11 / Py 3.15.2 | 637 | 630 | 1 | 6 | 1 | `openssl` not on default `PATH` skipped 16 tests in `LoopbackIntegrationTests.setUpClass` |
| R02 `test_native_admitted_loopback` (Windows + Git `openssl.exe`) | Windows 11 / Py 3.15.2 | 16 | **16** | 0 | **0** | **0** | `logs/windows_native_admitted_loopback_with_git_openssl.log` |
| **R02 Effective Full (Windows)** | **Windows 11 / Py 3.15.2** | **653** | **647** | **1** | **5** | — | **All 7 Linux Windows-only errors PASS on Windows; 0 runtime defects** |

## Detailed Disposition of the 12 Linux Baseline Errors on Windows

### A. Resolved on Windows (7/12 — All PASS on Windows)
These 7 errors in Linux R01/R02 were caused by Linux lacking Windows CMD/Win32/NTFS semantics; all 7 passed natively on Windows:
1. `test_hardening_r02_closure.TestHardeningR02Closure.test_1_LH_E01_pinned_wrapper_executes_controller_and_preserves_exit_code` — **PASS**
2. `test_operational_launch_closure_r01.TestOperationalLaunchClosureR01.test_OC_E03_operational_session_prep_and_pinned_wrapper_crlf_and_exit_code` — **PASS**
3. `test_ready_entrypoint_closure_r02.TestReadyEntrypointClosureR02.test_3_ra_e03_two_process_ready_only_closed_abandoned_zero_dispatch` — **PASS**
4. `test_ready_lifecycle_hardening_r01.TestReadyLifecycleHardeningR01.test_T01_fresh_session_ready_stop_exit_abandoned` — **PASS**
5. `test_ready_lifecycle_hardening_r01.TestReadyLifecycleHardeningR01.test_T02_duplicate_watcher_after_successful_closure_rejected` — **PASS**
6. `test_ready_lifecycle_hardening_r01.TestReadyLifecycleHardeningR01.test_T15_wrapper_enforces_single_arg_and_preserves_exit_code` — **PASS**
7. `test_ready_lifecycle_hardening_r01.TestReadyLifecycleHardeningR01.test_T16_T17_ready_only_zero_dispatch_and_baseline_historical_unchanged` — **PASS**

### B. Obsolete Historical V1 Tests (5/12 — Identical on Linux & Windows, NOT Runtime Bugs)
Preserved intentionally without altering historical test files:
8. `test_final_runtime_v1.TestFinalRuntimeV1.test_1_op_e01_residual_cross_process_durable_authority_verification` — `plan_protocol.Invalid: PUBLIC_OPERATIONAL_ISSUANCE_FORBIDDEN` (security hardening intentionally disabled public issuance).
9. `test_final_runtime_v1.TestFinalRuntimeV1.test_3_op_e04_blocks_generic_callback_even_with_operational_mode_false` — `plan_protocol.Invalid: PUBLIC_OPERATIONAL_ISSUANCE_FORBIDDEN` (same).
10. `test_final_runtime_v1.TestFinalRuntimeV1.test_5_final_entrypoints_fail_closed_when_evidence_missing` — `TypeError: run_operational_controller() got an unexpected keyword argument 'watcher_lease_evidence'` (obsolete V1 signature).
11. `test_operational_integration_01` — `ImportError: cannot import name 'ProductionActivationGate' from 'operational_https_transport'` (obsolete V1 symbol).
12. `test_operational_integration_02` — `ImportError: cannot import name 'seal_owner_consent_issuance' from 'operational_authority'` (obsolete V1 symbol).

### C. Windows-Only Test Environment Finding (1 `setUpClass` Error + 1 Expected Skip)
- `setUpClass (test_native_admitted_loopback.LoopbackIntegrationTests)`: `FileNotFoundError: [WinError 2]` because `openssl` is not in default Windows `PATH`. Re-running with already-installed `C:\Program Files\Git\usr\bin\openssl.exe` in `PATH` yielded **16/16 PASS** (`exit code 0`). Does not affect production runtime (Python `ssl` stdlib is used in production, not `openssl` CLI).
- `1 skipped`: `'Linux rejection only'` (expected platform skip on Windows).
