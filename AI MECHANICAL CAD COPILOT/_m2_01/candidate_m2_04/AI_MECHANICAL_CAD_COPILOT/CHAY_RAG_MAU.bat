@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
python co_khi_kien_thuc.py --question "Mot lo 25H7 co du ket luan lap long khong?" --ollama
pause
