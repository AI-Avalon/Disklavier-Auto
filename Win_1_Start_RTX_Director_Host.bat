@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo  Strata Home RTX 3070 Director Server (Port 8090)
echo ============================================================

set "PY_BIN=%LOCALAPPDATA%\Programs\SyncStrata\app\python\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=python"

if exist "config.remote.env" (
  for /f "usebackq tokens=1,* delims==" %%A in ("config.remote.env") do (
    if not "%%A"=="" if not "%%A:~0,1%"=="#" set "%%A=%%~B"
  )
)

where tailscale >nul 2>nul
if %ERRORLEVEL%==0 (
  for /f "delims=" %%T in ('tailscale ip -4 2^>nul') do echo [Tailscale] Director URL: http://%%T:8090
) else (
  echo [INFO] Tailscale CLI not found in PATH. Binding 0.0.0.0:8090.
)

tasklist /FI "IMAGENAME eq ollama.exe" 2>nul | find /I "ollama.exe" >nul
if %ERRORLEVEL%==0 (
  tasklist /FI "IMAGENAME eq sync-strata.exe" 2>nul | find /I "sync-strata.exe" >nul
  if %ERRORLEVEL%==0 (
    echo [WARN] Both Ollama and Sync-Strata processes detected; single-GPU mode will prioritize Sync-Strata to avoid 8GB VRAM contention.
  )
)

:watchdog
echo [START] Launching strata.remote_director_server on 0.0.0.0:8090 ...
"%PY_BIN%" scripts\pyrun.py -m strata.remote_director_server --host 0.0.0.0 --port 8090
echo [WARN] Director server exited with code %ERRORLEVEL%. Restarting in 3 seconds...
timeout /t 3 /nobreak >nul
goto watchdog
