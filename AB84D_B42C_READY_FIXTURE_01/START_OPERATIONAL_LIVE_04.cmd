@echo off
setlocal EnableExtensions
call "D:\AI-SYSTEM\AB84D_D36C3B_INVENTORY_RECONCILIATION_R01\run_controller_operational.cmd" "D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r01_04" "D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_inv_r01_04\cutover_evidence.json" "Asus-FPT" "PRM-LIVE04-INVR01"
exit /b %ERRORLEVEL%
