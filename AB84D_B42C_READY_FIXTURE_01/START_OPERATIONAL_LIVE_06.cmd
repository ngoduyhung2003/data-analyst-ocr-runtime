@echo off
setlocal EnableExtensions
call "D:\AI-SYSTEM\AB84D_D36C3B_TEMPORAL_RECOVERY_INV19_R04\run_controller_operational.cmd" "D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r04_06" "D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r04_06\cutover_evidence.json" "Asus-FPT" "PRM-LIVE06INVR0401"
exit /b %ERRORLEVEL%
