# Run ON THE SERVER (not the laptop), in PowerShell opened as administrator: copy this whole file, paste it there, press Enter.
# It turns on secure remote login (SSH) for the laptop's key only, without passwords over SSH. Safe to run again.
# The key below is the PUBLIC half. The private half stays on the laptop and is never copied anywhere.
& {
    $ErrorActionPreference = 'Stop'
    $publicKey = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAILLYV7qECtB9jJ9EWxZOSwrRqr1AgX7yGLtv3wkYV4+b election-terminal-deploy'

    $me = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
    if (-not $me.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { throw 'Open PowerShell with "Run as administrator" and try again.' }

    if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) {
        Write-Host 'Installing OpenSSH Server. This can take several minutes...'
        Add-WindowsCapability -Online -Name 'OpenSSH.Server~~~~0.0.1.0' | Out-Null
    }
    Set-Service sshd -StartupType Automatic
    Start-Service sshd    # the first start creates the settings file and the server's own identity keys

    # Windows reads administrators' keys from this one file, and ignores it unless only administrators and the system can open it.
    $keyFile = "$env:ProgramData\ssh\administrators_authorized_keys"
    $keys = @()
    if (Test-Path $keyFile) { $keys = @(Get-Content $keyFile) }
    if ($keys -notcontains $publicKey) { $keys += $publicKey }
    Set-Content -Path $keyFile -Value $keys -Encoding ascii
    icacls $keyFile /inheritance:r /grant '*S-1-5-32-544:F' /grant '*S-1-5-18:F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not set the permissions on the key file.' }

    # Key logins only over SSH. The first value in the file wins, so these go at the top. (Remote Desktop is not changed.)
    $sshd = (Get-CimInstance Win32_Service -Filter "Name='sshd'").PathName.Trim('"')
    $config = "$env:ProgramData\ssh\sshd_config"
    $marker = '# Election Terminal: key logins only'
    $current = @(Get-Content $config)
    if ($current -notcontains $marker) {
        Copy-Item $config "$config.before-election-terminal" -Force
        $added = @($marker, 'PubkeyAuthentication yes', 'PasswordAuthentication no', 'KbdInteractiveAuthentication no')
        Set-Content -Path $config -Value ($added + $current) -Encoding ascii
        & $sshd -t
        if ($LASTEXITCODE -ne 0) {
            Copy-Item "$config.before-election-terminal" $config -Force
            throw 'The new SSH settings were rejected, so the old ones were put back.'
        }
    }

    New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell -PropertyType String -Force `
        -Value "$env:WINDIR\System32\WindowsPowerShell\v1.0\powershell.exe" | Out-Null

    $ruleName = 'OpenSSH-Server-In-TCP'
    if (Get-NetFirewallRule -Name $ruleName -ErrorAction SilentlyContinue) { Set-NetFirewallRule -Name $ruleName -Enabled True -Profile Any }
    else { New-NetFirewallRule -Name $ruleName -DisplayName 'OpenSSH Server (sshd)' -Direction Inbound -Protocol TCP -LocalPort 22 -Action Allow -Profile Any | Out-Null }
    Restart-Service sshd

    $os = Get-CimInstance Win32_OperatingSystem
    $disk = Get-PSDrive -Name $env:SystemDrive.TrimEnd(':')
    $addresses = Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' }
    $keygen = Join-Path (Split-Path $sshd) 'ssh-keygen.exe'
    Write-Host ''
    Write-Host '===== Copy everything below and send it to Claude (it contains no password) ====='
    Write-Host "User name   : $env:USERNAME"
    Write-Host "IP address  : $($addresses.IPAddress -join ', ')"
    Write-Host "Windows     : $($os.Caption)"
    Write-Host "Cores / RAM : $env:NUMBER_OF_PROCESSORS / $([math]::Round($os.TotalVisibleMemorySize / 1MB, 1)) GB"
    Write-Host "Free disk   : $([math]::Round($disk.Free / 1GB)) GB"
    Write-Host "SSH service : $((Get-Service sshd).Status)"
    Write-Host "Server ID   : $(& $keygen -lf "$env:ProgramData\ssh\ssh_host_ed25519_key.pub")"
}
