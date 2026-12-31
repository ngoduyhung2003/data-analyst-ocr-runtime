@echo off
setlocal EnableExtensions
call "D:\AI-SYSTEM\AB84D_D36C3B_OPERATIONAL_EXECUTION_CLOSURE_R03\run_controller_operational.cmd" "D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_r03_03" "D:\AI-SYSTEM\AB84D_B42C_READY_FIXTURE_01\sessions\live_r03_03\cutover_evidence.json" "Asus-FPT" "PRM-R03LIVE000003"
exit /b %ERRORLEVEL%
