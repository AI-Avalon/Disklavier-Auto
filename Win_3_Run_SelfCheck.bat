@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_BIN=%LOCALAPPDATA%\Programs\SyncStrata\app\python\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=python"

echo [1/4] Running pytest suite...
"%PY_BIN%" scripts\pyrun.py -m pytest -v tests\test_parallel_strata.py
if errorlevel 1 exit /b 1

echo [2/4] Running 10x stability check...
"%PY_BIN%" scripts\pyrun.py scripts\run_10x_stability_check.py
if errorlevel 1 exit /b 1

echo [3/4] Verifying static web-demo bundle...
"%PY_BIN%" scripts\pyrun.py scripts\verify_web_demo.py
if errorlevel 1 exit /b 1

echo [4/4] Running Playwright visual and zero-overlap audit...
"%PY_BIN%" scripts\pyrun.py scripts\playwright_audit.py
if errorlevel 1 exit /b 1

echo [PASS] All checks succeeded.
pause
