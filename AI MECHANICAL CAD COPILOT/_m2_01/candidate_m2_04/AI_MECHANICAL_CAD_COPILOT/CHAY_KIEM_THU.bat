@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo Kiem tra hoi quy, Ollama va GPU (chi doc)...
python diagnostics.py
if errorlevel 1 goto fail
echo.
echo HOAN THANH. Bao cao tai reports\diagnostics\latest.md
pause
exit /b 0
:fail
echo KIEM THU THAT BAI. Xem reports\diagnostics\latest.md
pause
exit /b 1
