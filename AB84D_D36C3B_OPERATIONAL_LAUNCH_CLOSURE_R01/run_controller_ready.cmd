@echo off
setlocal EnableExtensions

rem AB84D-D36C3B-READY-LIFECYCLE-HARDENING-R01 — Controller Wrapper (B5)
rem - Binds exact single session argument (never auto-discovers or creates sessions)
rem - Never retries, never launches Sidecar, never prints fake readiness signal
rem - Preserves exact Controller exit code

if "%~1"=="" (
  echo ERROR: Exact approved session directory argument is required.
  set "RC=2"
  goto :finish
)
if not "%~2"=="" (
  echo ERROR: Exactly one session directory argument is allowed.
  set "RC=2"
  goto :finish
)

set "SESSION_DIR=%~1"
set "PYTHON_EXE=C:\Users\Asus-FPT\AppData\Local\Python\pythoncore-3.15-64\python.exe"
set "CONTROLLER_SCRIPT=%~dp0launch_ready_controller.py"

if not exist "%CONTROLLER_SCRIPT%" (
  echo ERROR: Controller launcher not found: "%CONTROLLER_SCRIPT%"
  set "RC=3"
  goto :finish
)

"%PYTHON_EXE%" -B "%CONTROLLER_SCRIPT%" "%SESSION_DIR%"
set "RC=%ERRORLEVEL%"

:finish
if not "%AB84D_WRAPPER_NO_PAUSE%"=="1" (
  echo.
  echo Controller exited with code %RC%. Press any key to close...
  pause >nul
)
exit /b %RC%
