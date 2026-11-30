@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_BIN=%LOCALAPPDATA%\Programs\SyncStrata\app\python\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=python"

echo [INFO] Starting Sync-Strata Stage Studio at http://127.0.0.1:8000
start "" "http://127.0.0.1:8000"
"%PY_BIN%" scripts\pyrun.py -m strata_piano.server
pause
