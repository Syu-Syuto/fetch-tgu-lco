@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
echo Live Campus One 2026 - Open Classrooms
echo [1] Check counts only
echo [2] Full download / Resume
echo [3] Download next 100 / Resume
choice /C 123 /N
set "mode=plan"
if errorlevel 2 set "mode=full"
if errorlevel 3 set "mode=full --limit 100"
python fetch_lco.py --mode %mode%
pause
