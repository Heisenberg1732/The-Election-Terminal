@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo Stopping anything already using port 8000...
powershell -NoProfile -Command "$c = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue; if ($c) { $c.OwningProcess | Sort-Object -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue } }"
timeout /t 1 /nobreak >nul

if not exist ".env" (
    echo ERROR: .env file not found in %cd%
    echo Create one with a line like: DATABASE_URL=postgresql://...
    pause
    exit /b 1
)

echo Loading .env...
for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env") do (
    set "%%A=%%B"
)

echo Starting the 2026 Midterms Election Map server...
start "2026 Midterms Election Map Server" cmd /k "python -m uvicorn app.main:app --host 127.0.0.1 --port 8000"

echo Waiting for it to come up...
timeout /t 4 /nobreak >nul

start "" http://127.0.0.1:8000/

echo.
echo Server is running in the "2026 Midterms Election Map Server" window.
echo Close that window (or Ctrl+C inside it) to stop the server.
echo This window will close itself shortly...
timeout /t 4 >nul
