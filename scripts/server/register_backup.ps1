# Run on the server as administrator: protects the backup folder and schedules scripts/server/backup_database.py every day at 4:30 AM.
$ErrorActionPreference = 'Stop'
$root = 'C:\ElectionTerminal'
New-Item -ItemType Directory -Force -Path "$root\backups" | Out-Null
# Only administrators and the system: the website's own account cannot read, change or delete backups, nor change the script the system runs.
icacls "$root\backups" /inheritance:r /grant '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' /Q | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'could not protect the backup folder' }
Copy-Item "$root\scripts\server\backup_database.py" "$root\backup_database.py" -Force

$action = New-ScheduledTaskAction -Execute "$root\.venv\Scripts\python.exe" -Argument "-I $root\backup_database.py" -WorkingDirectory "$root\backups"
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 1) -StartWhenAvailable
Register-ScheduledTask -TaskName 'ElectionTerminalBackup' -Action $action -Principal $principal -Settings $settings -Trigger (New-ScheduledTaskTrigger -Daily -At '4:30AM') -Force | Out-Null
"scheduled daily at 4:30 AM ($((Get-TimeZone).Id))"
