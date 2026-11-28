# Runs The Election Terminal on this server and starts it again if it stops. Started by the scheduled task "ElectionTerminal".
# It listens on this machine only (127.0.0.1); the web server in front of it is what the internet talks to.
$root = 'C:\ElectionTerminal'
Set-Location $root
foreach ($file in '.env', 'server.env') {
    foreach ($line in (Get-Content (Join-Path $root $file) -ErrorAction SilentlyContinue)) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$') { Set-Item -Path "Env:$($Matches[1])" -Value $Matches[2].Trim() }
    }
}
$env:PYTHONUNBUFFERED = '1'
$env:PYTHONIOENCODING = 'utf-8'
$logs = Join-Path $root 'logs'
while ($true) {
    $log = Join-Path $logs 'server.log'
    if (Test-Path $log) { Move-Item $log (Join-Path $logs ("server-{0:yyyyMMdd-HHmmss}.log" -f (Get-Date))) -Force }
    Get-ChildItem $logs -Filter 'server-*.log' | Sort-Object LastWriteTime -Descending | Select-Object -Skip 10 | Remove-Item -Force
    cmd /c "`"$root\.venv\Scripts\python.exe`" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-server-header --ws-max-size 8388608 > `"$log`" 2>&1"
    Add-Content (Join-Path $logs 'restarts.log') "$(Get-Date -Format s) server stopped (exit $LASTEXITCODE); starting again in 10 seconds"
    Start-Sleep -Seconds 10
}
