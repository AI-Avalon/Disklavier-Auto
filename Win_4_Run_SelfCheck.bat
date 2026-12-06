@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_BIN=%LOCALAPPDATA%\Programs\SyncStrata\app\python\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=python"

echo [1/5] Running Ruff lint...
"%PY_BIN%" scripts\pyrun.py -m ruff check src tests scripts
if errorlevel 1 exit /b 1

echo [2/5] Running pytest suite...
"%PY_BIN%" scripts\pyrun.py -m pytest -v
if errorlevel 1 exit /b 1

echo [3/5] Running remote failover self-test...
"%PY_BIN%" scripts\pyrun.py scripts\check_remote_connection.py --self-test
if errorlevel 1 exit /b 1

echo [4/5] Verifying static web-demo bundle...
"%PY_BIN%" scripts\pyrun.py scripts\verify_web_demo.py
if errorlevel 1 exit /b 1

echo [5/5] Running Playwright visual audit...
"%PY_BIN%" scripts\pyrun.py scripts\playwright_audit.py
if errorlevel 1 exit /b 1

echo [PASS] All Strata checks passed.
pause
