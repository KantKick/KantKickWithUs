@echo off
REM Start the zaku interface in a browser.
REM
REM One implementation: this serves the same HTML and drives the same pipeline as
REM `zaku web`, it only opens a window at it. The backend is identical -- there is
REM no second code path for app-mode, which is the whole reason the page is one
REM file with nothing fetched from anywhere.
REM
REM Set ZAKU_TOKEN before running this to require a token; leave it unset and the
REM server binds loopback with an open API, which is the default on purpose.

setlocal
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
  echo Python is not on PATH. zaku is a Python program and needs nothing else.
  exit /b 1
)

REM A fixed port so the browser can be pointed at it. Change this and the
REM line below together.
set ZAKU_UI_PORT=8074

start "zaku" /b python "%~dp0zaku_webapp.py" --port %ZAKU_UI_PORT%
REM The server needs a moment to bind before the browser asks it for anything,
REM and a failed request here shows an error page rather than a retry.
timeout /t 2 /nobreak >nul

start "" "http://127.0.0.1:%ZAKU_UI_PORT%/"

echo zaku is serving on http://127.0.0.1:%ZAKU_UI_PORT%/
echo This window closed does not stop it -- the server runs in the background.
echo Stop it with: taskkill /FI "WINDOWTITLE eq zaku*"