@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

if not exist ".env" (
    echo ERROR: .env file not found in %cd%
    echo Create one with a line like: DATABASE_URL=postgresql://...
    pause
    exit /b 1
)

REM Plain "python" resolves through whatever the OS's own PATH finds first —
REM for a double-clicked shortcut that's the bare system Python install, not
REM this project's virtualenv, and that bare install doesn't have
REM fastapi/uvicorn/sqlalchemy etc. installed. Using the venv's own
REM python.exe directly sidesteps PATH order entirely, the same fix as
REM boot_check.py's shutil.which(..., path=env["PATH"]) resolution.
set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON_EXE%" (
    echo ERROR: Virtual environment not found at %PYTHON_EXE%
    echo Create it with:
    echo   python -m venv .venv
    echo   .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

REM ---- One launch at a time -------------------------------------------------------------------------------------------------
REM Clicking the shortcut again while a launch is still waiting for the server (startup can take 30+ seconds) used to start a second launch:
REM it killed the server the first one was starting, started another, and BOTH launches then opened a browser tab. A lock folder makes the
REM second click a no-op -- the launch already in progress opens the one browser tab. A lock older than 3 minutes is a leftover from a
REM launch that was closed halfway and is discarded.
set "LOCK=%TEMP%\election_terminal_boot.lock"
if exist "%LOCK%" powershell -NoProfile -Command "if (((Get-Date) - (Get-Item '%LOCK%').LastWriteTime).TotalMinutes -gt 3) { Remove-Item '%LOCK%' -Recurse -Force }"
mkdir "%LOCK%" 2>nul
if errorlevel 1 (
    echo The Election Terminal is already starting -- it will open in your browser in a moment. Nothing more to do.
    timeout /t 4 >nul
    exit /b 0
)

echo Stopping any old server (and its console window)...
powershell -NoProfile -Command "$c = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue; if ($c) { $c.OwningProcess | Sort-Object -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } }; Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*uvicorn app.main:app*' -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 1 /nobreak >nul

echo Loading .env...
for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    set "%%A=%%B"
)

echo Starting the 2026 Midterms Election Map server...
REM 0.0.0.0 (not 127.0.0.1) so the server accepts connections from other
REM devices -- your tablet over Tailscale/LAN, not just this PC itself.
REM Still only reachable by devices that can actually route to this PC
REM (your Tailscale network, or your home WiFi) -- never the open internet,
REM since nothing here forwards the port through your router.
REM WebSocket compression is off: between devices on your own network, squeezing each broadcast map picture cost more time than sending it.
start "2026 Midterms Election Map Server" cmd /k ""%PYTHON_EXE%" -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --ws-per-message-deflate false"

REM Real startup time varies a lot — right after a fresh reboot, or when the
REM database has gone idle and needs to wake back up, it can take 30+
REM seconds, not the few seconds it takes on a warm re-run. A fixed wait
REM here either opens the browser too early (looks like a dead page/failure
REM when the server is still starting) or wastes time waiting once it's
REM already up, so poll for the real ready signal instead of guessing.
echo Waiting for the server to actually respond (up to 90 seconds)...
powershell -NoProfile -Command ^
    "$ready = $false;" ^
    "for ($i = 0; $i -lt 90; $i++) {" ^
    "    try {" ^
    "        $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8000/' -UseBasicParsing -TimeoutSec 2;" ^
    "        if ($r.StatusCode -eq 200) { $ready = $true; break }" ^
    "    } catch {}" ^
    "    Start-Sleep -Seconds 1" ^
    "}" ^
    "if ($ready) { Write-Host 'Server is up.'; Start-Process 'http://127.0.0.1:8000/' }" ^
    "else { Write-Host 'Server did not respond within 90 seconds -- check the \"2026 Midterms Election Map Server\" window for an error, then try opening http://127.0.0.1:8000/ manually.' }"

rmdir "%LOCK%" 2>nul

echo.
echo Server is running in the "2026 Midterms Election Map Server" window.
echo Close that window (or Ctrl+C inside it) to stop the server.
echo This window will close itself shortly...
timeout /t 4 >nul
