# Runs the candidate-roster/headline-freshness check headlessly via the
# Claude Code CLI (see scripts/daily_election_data_check.md for what it
# actually does). No longer scheduled — app/services/boot_check.py now
# triggers this same check automatically when the local dev server boots
# (see that module's docstring). Safe to still run manually any time.

$env:Path = "C:\Program Files\nodejs;$env:APPDATA\npm;" + $env:Path
Set-Location "C:\Users\Micha\OneDrive\Documents\Claude Projects"

$logDir = "C:\Users\Micha\OneDrive\Documents\Claude Projects\scripts\logs"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$logFile = Join-Path $logDir ("daily_check_{0}.log" -f (Get-Date -Format "yyyy-MM-dd_HHmmss"))

# Write diagnostics FIRST, unconditionally, so a total failure below still
# leaves a log explaining why instead of silently producing nothing.
$diag = @(
    "=== diagnostics ===",
    "Started: $(Get-Date -Format o)",
    "Whoami: $(whoami)",
    "PID: $PID",
    "PSVersion: $($PSVersionTable.PSVersion)",
    "PATH: $env:Path",
    "APPDATA: $env:APPDATA",
    ("claude command: " + ((Get-Command claude -ErrorAction SilentlyContinue) | Out-String)),
    "==================="
) -join "`r`n"
$diag | Out-File -FilePath $logFile -Encoding utf8

try {
    $prompt = Get-Content "scripts\daily_election_data_check.md" -Raw
    # claude's own stdout defaults to UTF-16 on Windows when redirected with
    # PowerShell's *> operator; capture as text and write out as plain UTF-8
    # instead so the log is actually readable.
    $output = $prompt | claude -p --dangerously-skip-permissions --output-format text 2>&1 | Out-String
    $output | Out-File -FilePath $logFile -Encoding utf8 -Append
    "`r`nExit code: $LASTEXITCODE" | Out-File -FilePath $logFile -Encoding utf8 -Append
} catch {
    "`r`n=== SCRIPT ERROR ===`r`n$($_ | Out-String)`r`n$($_.ScriptStackTrace)" | Out-File -FilePath $logFile -Encoding utf8 -Append
}

# Keep the 30 most recent logs, delete anything older.
Get-ChildItem $logDir -Filter "daily_check_*.log" |
    Sort-Object LastWriteTime -Descending |
    Select-Object -Skip 30 |
    Remove-Item -Force
