@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PY_BIN=%LOCALAPPDATA%\Programs\SyncStrata\app\python\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=python"

if exist "config.remote.env" (
  for /f "usebackq tokens=1,* delims==" %%A in ("config.remote.env") do (
    if not "%%A"=="" if not "%%A:~0,1%"=="#" set "%%A=%%~B"
  )
)

if "%HOST%"=="" set "HOST=127.0.0.1"
if "%PORT%"=="" set "PORT=8000"

echo [START] Opening Strata Studio UI at http://%HOST%:%PORT% ...
start "" "http://%HOST%:%PORT%"
"%PY_BIN%" scripts\pyrun.py -m strata.server --host %HOST% --port %PORT%
pause
