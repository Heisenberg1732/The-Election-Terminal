# Run on the server as administrator: the browsers the results readers drive. Google Chrome (used first, as on the laptop) and Playwright's own Chromium
# (for readers that do not ask for Chrome), kept where the program's low-privilege account can run it. Safe to run again.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = 'C:\ElectionTerminal'
$chrome = 'C:\Program Files\Google\Chrome\Application\chrome.exe'

if (-not (Test-Path $chrome)) {
    $msi = "$root\setup\chrome_enterprise64.msi"
    Invoke-WebRequest -Uri 'https://dl.google.com/chrome/install/googlechromestandaloneenterprise64.msi' -OutFile $msi -UseBasicParsing
    $signature = Get-AuthenticodeSignature $msi
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'O=Google LLC') { throw "Chrome installer signature not accepted: $($signature.Status)" }
    $run = Start-Process msiexec.exe -ArgumentList '/i', "`"$msi`"", '/qn', '/norestart' -Wait -PassThru
    if ($run.ExitCode -notin 0, 3010) { throw "Chrome installer exit code $($run.ExitCode)" }
}
"chrome: $((Get-Item $chrome).VersionInfo.ProductVersion)"

$env:PLAYWRIGHT_BROWSERS_PATH = "$root\ms-playwright"
cmd /c "`"$root\.venv\Scripts\python.exe`" -m playwright install chromium 2>&1" | Select-Object -Last 3
if ($LASTEXITCODE -ne 0) { throw 'Playwright Chromium could not be installed' }
$envFile = "$root\server.env"
if (-not (Select-String -Path $envFile -Pattern '^PLAYWRIGHT_BROWSERS_PATH=' -Quiet)) { Add-Content $envFile "PLAYWRIGHT_BROWSERS_PATH=$root\ms-playwright" }
"playwright browsers: $((Get-ChildItem "$root\ms-playwright" -Directory).Name -join ', ')"
