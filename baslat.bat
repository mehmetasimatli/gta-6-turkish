@echo off
rem Cift tiklayin: OBS'i once acin, sonra bunu calistirin.
rem Program kapanir ya da cokerse 3 sn sonra kendiliginden yeniden acilir.
rem Tamamen durdurmak icin bu pencereyi kapatin.
title GTA Ceviri
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
:dongu
.venv\Scripts\python.exe altyazi.py --kaynak kamera:3
echo.
echo !! Program kapandi, 3 sn sonra yeniden aciliyor... (durdurmak icin pencereyi kapatin)
timeout /t 3 /nobreak >nul
goto dongu
