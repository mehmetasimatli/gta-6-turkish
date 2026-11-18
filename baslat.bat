@echo off
rem Cift tiklayin: OBS'i once acin, sonra bunu calistirin.
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
.venv\Scripts\python.exe altyazi.py --kaynak kamera:3
pause
