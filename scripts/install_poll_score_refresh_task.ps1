# A local Python task: no AI CLI, API key, password, or elevated run level.
$ErrorActionPreference = 'Stop'
$pollScoreRoot = Split-Path -Parent $PSScriptRoot
$pollScorePython = Join-Path $pollScoreRoot '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $pollScorePython)) {
    throw "Python windowless executable not found: $pollScorePython"
}
$pollScoreIdentity = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $pollScoreIdentity -or $pollScoreIdentity -match 'Sandbox') {
    throw 'The interactive Windows user could not be verified; refusing to schedule the job under a sandbox account.'
}
$pollScoreAction = New-ScheduledTaskAction -Execute $pollScorePython `
    -Argument '-m app.services.poll_score_refresh --once' -WorkingDirectory $pollScoreRoot
$pollScoreTrigger = New-ScheduledTaskTrigger -Daily -At '00:10'
# Explicit Eastern offset: January 1, 2027, 12:10 a.m. EST.
$pollScoreTrigger.StartBoundary = '2027-01-01T00:10:00-05:00'
$pollScoreLogin = New-ScheduledTaskTrigger -AtLogOn -User $pollScoreIdentity
$pollScorePrincipal = New-ScheduledTaskPrincipal -UserId $pollScoreIdentity -LogonType Interactive -RunLevel Limited
$pollScoreSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
$pollScoreTask = New-ScheduledTask -Action $pollScoreAction -Trigger @($pollScoreTrigger, $pollScoreLogin) `
    -Principal $pollScorePrincipal -Settings $pollScoreSettings `
    -Description 'Beginning Jan 1, 2027, update election pollster scores from raw 2026 polls and finalized results. Catch up at login, retry pending results daily, preserve the prior rating version on failure. No AI credits.'
Register-ScheduledTask -TaskName 'Election Terminal - 2026 Poll Score Refresh' -InputObject $pollScoreTask -Force | Out-Null
Get-ScheduledTask -TaskName 'Election Terminal - 2026 Poll Score Refresh' |
    Select-Object TaskName, State, @{Name='RunLevel';Expression={$_.Principal.RunLevel}}
