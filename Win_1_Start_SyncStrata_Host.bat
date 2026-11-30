@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo  Sync-Strata 125B MoE (Sync-M) Host Launcher (Home RTX)
echo ============================================================

set "SYNC_CMD=%LOCALAPPDATA%\Programs\SyncStrata\app\launcher\sync.cmd"
if not exist "%SYNC_CMD%" (
  echo [ERROR] Sync-Strata not found at %SYNC_CMD%
  pause
  exit /b 1
)

tasklist /FI "IMAGENAME eq ollama.exe" 2>nul | find /I "ollama.exe" >nul
if %ERRORLEVEL%==0 (
  echo [WARN] ollama.exe is running and may compete for 8GB VRAM.
)

if exist "config.remote.env" (
  for /f "usebackq tokens=1,* delims==" %%A in ("config.remote.env") do (
    if not "%%A"=="" if not "%%A:~0,1%"=="#" (
      set "VAL=%%~B"
      if "%%A"=="SYNC_STRATA_API_KEY" set "STRATA_API_KEY=%%~B"
    )
  )
)

set "LISTEN_HOST=127.0.0.1"
if not "%STRATA_API_KEY%"=="" (
  set "LISTEN_HOST=0.0.0.0"
  echo [INFO] STRATA_API_KEY detected: binding 0.0.0.0:8080 for Tailscale/Mac access.
) else (
  echo [INFO] Local mode: binding 127.0.0.1:8080. Set SYNC_STRATA_API_KEY in config.remote.env for remote Mac access.
)

where tailscale >nul 2>nul
if %ERRORLEVEL%==0 (
  for /f "delims=" %%T in ('tailscale ip -4 2^>nul') do echo [INFO] Tailscale IPv4: http://%%T:8080/v1
)

call "%SYNC_CMD%" up --api-only --preset speed --host %LISTEN_HOST% --port 8080
if errorlevel 1 (
  echo [ERROR] Sync-Strata failed to start.
  pause
  exit /b 1
)
echo [OK] Sync-Strata API is active on %LISTEN_HOST%:8080
pause
