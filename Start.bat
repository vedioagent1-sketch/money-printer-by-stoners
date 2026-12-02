@echo off
rem Money Printer by Stoners - Windows: double-click to start the dashboard (if not running) and open it.
rem The engine that makes the videos is started from the dashboard (My channel, or Engine and settings).
set "HERE=%~dp0"
set "PY=%HERE%work\comic_pipeline\.venv\Scripts\python.exe"
if not exist "%PY%" (echo Not installed yet - double-click Install.bat first. & pause & exit /b 1)
if not defined DASHBOARD_PORT set "DASHBOARD_PORT=8765"
cd /d "%HERE%work\agency_management"
rem only if there is no key yet: makes and shows one
"%PY%" dashboard.py --ensure-owner-key
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:%DASHBOARD_PORT%/login | Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1
if errorlevel 1 (
  start "Money Printer dashboard" /min "%PY%" dashboard.py
  ping -n 4 127.0.0.1 >nul
)
echo Dashboard: http://127.0.0.1:%DASHBOARD_PORT%
start "" "http://127.0.0.1:%DASHBOARD_PORT%/"
