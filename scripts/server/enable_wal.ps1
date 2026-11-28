# Run once on the server as administrator: switches the database to write-ahead logging ("WAL"), so the program keeps writing while the daily backup reads.
# The program is stopped for the change and started again. The setting is stored in the database file. To undo: the same steps with journal_mode=delete.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = 'C:\ElectionTerminal'

$all = @(Get-CimInstance Win32_Process)
$ids = New-Object System.Collections.Generic.List[int]
$all | Where-Object { $_.ProcessId -ne $PID -and ($_.CommandLine -like '*run_server.ps1*' -or $_.CommandLine -like '*uvicorn app.main:app*') } | ForEach-Object { $ids.Add([int]$_.ProcessId) }
for ($i = 0; $i -lt $ids.Count; $i++) {
    $parent = $all | Where-Object { $_.ProcessId -eq $ids[$i] } | Select-Object -First 1
    $all | Where-Object { $_.ParentProcessId -eq $ids[$i] -and $_.CreationDate -ge $parent.CreationDate -and $_.Name -notlike 'ssh*' -and -not $ids.Contains([int]$_.ProcessId) } |
        ForEach-Object { $ids.Add([int]$_.ProcessId) }
}
Stop-ScheduledTask -TaskName 'ElectionTerminal'
foreach ($id in $ids) { if ($id -ne $PID) { Stop-Process -Id $id -Force -ErrorAction SilentlyContinue } }
foreach ($try in 1..30) { if (-not (Get-NetTCPConnection -LocalPort 8000, 8001 -State Listen -ErrorAction SilentlyContinue)) { break }; Start-Sleep -Seconds 1 }

try {
    $code = "import sqlite3; c = sqlite3.connect('C:/ElectionTerminal/data/election.db', timeout=60); print('journal mode:', c.execute('pragma journal_mode=wal').fetchone()[0]); print('check:', c.execute('pragma quick_check(1)').fetchone()[0]); c.close()"
    $code | & "$root\.venv\Scripts\python.exe" -I -
    if ($LASTEXITCODE -ne 0) { throw 'the database setting could not be changed' }
}
finally {
    Start-ScheduledTask -TaskName 'ElectionTerminal'     # the website comes back whatever happened above
}
foreach ($i in 1..60) { try { $page = Invoke-WebRequest 'http://127.0.0.1:8000/' -UseBasicParsing -TimeoutSec 10; break } catch { Start-Sleep -Seconds 3 } }
"website after restart: $($page.StatusCode)"
