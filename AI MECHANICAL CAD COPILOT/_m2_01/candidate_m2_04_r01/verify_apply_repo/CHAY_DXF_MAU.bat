@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
python cad_copilot.py "examples\MAU_KIEM_TRA.dxf" --out reports\mau_dxf
pause
