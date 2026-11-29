# Run on the laptop: schedules scripts/auto_publish.py once a minute while you are signed in, with no window.
# Turn automatic publishing off:  .venv\Scripts\python.exe scripts\auto_publish.py pause
# Remove it altogether:           Unregister-ScheduledTask -TaskName 'ElectionTerminalAutoPublish' -Confirm:$false
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$action = New-ScheduledTaskAction -Execute "$root\.venv\Scripts\pythonw.exe" -Argument "`"$root\scripts\auto_publish.py`" run" -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
# Priority 4 is normal. A task's default (7) runs with background processor and disk priority, which made a publish several times slower on a busy laptop.
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 30) -Priority 4
Register-ScheduledTask -TaskName 'ElectionTerminalAutoPublish' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force `
    -Description 'Publishes finished changes in The Election Terminal to theelectionterminal.com' | Out-Null
"automatic publishing scheduled: every minute while $env:USERNAME is signed in"
