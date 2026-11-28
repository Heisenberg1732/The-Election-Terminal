# Keeps Election Terminal running through election night: every 30 seconds checks that the app answers on port 8000 and, after two failed checks in a row, starts it again with start_server.bat.
# Run it once (it stays in the background):  powershell -NoProfile -WindowStyle Hidden -File scripts\keep_server_running.ps1
$root = Split-Path -Parent $PSScriptRoot
$misses = 0
while ($true) {
    try {
        $code = (Invoke-WebRequest -Uri 'http://127.0.0.1:8000/' -UseBasicParsing -TimeoutSec 15).StatusCode
        if ($code -eq 200) { $misses = 0 } else { $misses++ }
    } catch { $misses++ }
    if ($misses -ge 2) {
        Start-Process -FilePath (Join-Path $root 'start_server.bat') -WorkingDirectory $root
        $misses = 0
        Start-Sleep -Seconds 90      # give the app time to come up before checking again
    }
    Start-Sleep -Seconds 30
}
