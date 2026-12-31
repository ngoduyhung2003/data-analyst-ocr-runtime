@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
echo Chi ket noi noi bo 127.0.0.1. KHONG mo port ra Internet.
python gateway.py
pause
