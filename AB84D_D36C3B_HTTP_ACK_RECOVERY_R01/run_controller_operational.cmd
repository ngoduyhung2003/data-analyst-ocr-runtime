@echo off
setlocal EnableExtensions
if "%~4"=="" (
  echo Usage: run_controller_operational.cmd ^<session_dir^> ^<cutover_evidence_json^> ^<owner_account^> ^<permit_id^>
  exit /b 2
)
if not "%~5"=="" (
  echo ERROR: Unexpected extra arguments.
  exit /b 2
)
set "PY_EXE=C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe"
set "LAUNCHER=%~dp0launch_operational_controller.py"
if not exist "%LAUNCHER%" (
  echo ERROR: Operational Controller launcher not found.
  exit /b 3
)
"%PY_EXE%" -B "%LAUNCHER%" "%~1" "%~2" "%~3" "%~4"
set "RC=%ERRORLEVEL%"
if not "%AB84D_WRAPPER_NO_PAUSE%"=="1" (
  echo.
  echo Operational Controller exited with code %RC%. Press any key to close...
  pause >nul
)
exit /b %RC%
