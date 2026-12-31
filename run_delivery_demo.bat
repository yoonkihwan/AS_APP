@echo off
setlocal
cd /d "%~dp0"
chcp 65001 > nul
if exist "runtime\python.exe" (
    "runtime\python.exe" -B -X utf8 "src\run_delivery_demo.py"
) else (
    "venv\Scripts\python.exe" -B -X utf8 "run_delivery_demo.py"
)
if errorlevel 1 pause
