@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo  Strata Cloudflare Tunnel (HTTPS 443 Fallback for RTX :8090)
echo ============================================================

where cloudflared >nul 2>nul
if not %ERRORLEVEL%==0 (
  echo [ERROR] cloudflared.exe not found in PATH. Install Cloudflare Tunnel first.
  pause
  exit /b 1
)

echo [INFO] Starting quick tunnel to http://127.0.0.1:8090 ...
echo [INFO] Copy the https://*.trycloudflare.com URL into CLOUDFLARE_DIRECTOR_URL in Mac config.remote.env.
cloudflared tunnel --url http://127.0.0.1:8090
pause
