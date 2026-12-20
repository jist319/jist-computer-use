<#
.SYNOPSIS
  JistComputerUse (JCU v3.0) — Windows Multi-Session Loopback RDP Isolated Background Desktop Manager.

.DESCRIPTION
  Creates and manages a dedicated background Windows local GUI session (`JCUAgent`) over loopback
  RDP (`127.0.0.1`) so AI Agents operate Chrome and desktop apps in background RAM (`2560x1600`)
  WITHOUT moving or stealing the primary console user's physical mouse, keyboard focus, or clipboard!

  Actions:
    - setup   : (Run as Administrator once) Creates local user `JCUAgent`, adds to `Remote Desktop Users`,
                enables localhost RDP, and registers Scheduled Task `JistComputerUse-IsolatedWorker`
                to launch `jcu serve --host 127.0.0.1 --port 8766` inside `JCUAgent`'s GUI session.
    - start   : Connects a minimized background loopback RDP session (`127.0.0.1`) and waits for
                the in-session JCU worker (`http://127.0.0.1:8766/health`) to become ready.
    - ensure  : Starts the background RDP session only if not already running.
    - status  : Prints Windows session table (`qwinsta`) and JCU worker health.
    - monitor : Opens the compact 860x560 Live PiP & Takeover window (`http://127.0.0.1:8766/monitor`).
    - stop    : Logs off the background `JCUAgent` session cleanly to free RAM.
#>

param(
    [ValidateSet("setup", "start", "ensure", "status", "monitor", "stop")]
    [string]$Action = "status",
    [string]$AgentUser = "JCUAgent",
    [int]$Port = 8766,
    [int]$Width = 2560,
    [int]$Height = 1600
)

$ErrorActionPreference = "Stop"
$ConfigDir = Join-Path $env:LOCALAPPDATA "JistComputerUse"
if (-not (Test-Path $ConfigDir)) { New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null }
$SessionJson = Join-Path $ConfigDir "isolated_session.json"
$RdpFile = Join-Path $ConfigDir "jcu_loopback.rdp"

function Test-WorkerReady {
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 1
        return ($null -ne $resp -and $resp.ok -eq $true)
    } catch {
        return $false
    }
}

function Get-OrCreateConfig {
    if (Test-Path $SessionJson) {
        return Get-Content $SessionJson -Raw | ConvertFrom-Json
    }
    $tok = [guid]::NewGuid().ToString("N")
    $obj = [ordered]@{
        platform     = "windows"
        host         = "127.0.0.1"
        port         = $Port
        token        = $tok
        windows_user = $AgentUser
        geometry     = "${Width}x${Height}"
    }
    $obj | ConvertTo-Json | Set-Content -Path $SessionJson -Encoding UTF8
    return $obj
}

switch ($Action) {
    "setup" {
        $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
            [Security.Principal.WindowsBuiltInRole]::Administrator
        )
        if (-not $isAdmin) {
            Write-Error "Please run PowerShell as Administrator once for `-Action setup`."
            exit 1
        }
        $cfg = Get-OrCreateConfig
        Write-Host "[1/4] Configuring background Windows user '$AgentUser'..."
        $plainPass = "Jcu!" + ([guid]::NewGuid().ToString("N").Substring(0, 12)) + "9a"
        $secPass = ConvertTo-SecureString $plainPass -AsPlainText -Force
        if (-not (Get-LocalUser -Name $AgentUser -ErrorAction SilentlyContinue)) {
            New-LocalUser -Name $AgentUser -Password $secPass -FullName "JistComputerUse Background Desktop" -PasswordNeverExpires -UserMayNotChangePassword | Out-Null
        } else {
            Set-LocalUser -Name $AgentUser -Password $secPass
        }
        Add-LocalGroupMember -Group "Remote Desktop Users" -Member $AgentUser -ErrorAction SilentlyContinue

        Write-Host "[2/4] Enabling local loopback Remote Desktop (TermService)..."
        Set-ItemProperty -Path "HKLM:\System\CurrentControlSet\Control\Terminal Server" -Name "fDenyTSConnections" -Value 0
        Set-ItemProperty -Path "HKLM:\System\CurrentControlSet\Control\Terminal Server" -Name "fSingleSessionPerUser" -Value 0 -ErrorAction SilentlyContinue
        Start-Service TermService -ErrorAction SilentlyContinue

        Write-Host "[3/4] Storing loopback credentials in Windows Credential Manager (cmdkey)..."
        cmdkey /generic:TERMSRV/127.0.0.1 /user:"localhost\$AgentUser" /pass:$plainPass | Out-Null
        cmdkey /generic:TERMSRV/127.0.0.2 /user:"localhost\$AgentUser" /pass:$plainPass | Out-Null

        Write-Host "[4/4] Registering in-session JCU Worker Scheduled Task..."
        $jcuExe = (Get-Command jcu -ErrorAction SilentlyContinue).Source
        if (-not $jcuExe) {
            $RepoRoot = Split-Path -Parent $PSScriptRoot
            $jcuExe = Join-Path $RepoRoot ".venv\Scripts\jcu.exe"
        }
        $taskAction = New-ScheduledTaskAction -Execute $jcuExe -Argument "serve --host 127.0.0.1 --port $Port --token $($cfg.token)"
        $taskTrigger = New-ScheduledTaskTrigger -AtLogOn -User $AgentUser
        $taskSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
        Register-ScheduledTask -TaskName "JistComputerUse-IsolatedWorker" -Action $taskAction -Trigger $taskTrigger -Settings $taskSettings -User $AgentUser -Password $plainPass -Force | Out-Null

        Write-Host "[OK] Windows isolated background RDP desktop setup complete!"
        Write-Host "     Start anytime with: powershell -File scripts\agent_desktop_windows.ps1 -Action start"
    }

    { $_ -in @("start", "ensure") } {
        if (Test-WorkerReady) {
            Write-Host "[OK] JistComputerUse isolated Windows RDP worker already running on 127.0.0.1:$Port"
            exit 0
        }
        $rdpContent = @"
full address:s:127.0.0.2:3389
username:s:localhost\$AgentUser
screen mode id:i:1
desktopwidth:i:$Width
desktopheight:i:$Height
session bpp:i:32
smart sizing:i:1
authentication level:i:0
prompt for credentials:i:0
negotiate security layer:i:1
"@
        Set-Content -Path $RdpFile -Value $rdpContent -Encoding ASCII
        Start-Process "mstsc.exe" -ArgumentList "`"$RdpFile`"" -WindowStyle Minimized
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Milliseconds 500
            if (Test-WorkerReady) {
                Write-Host "[OK] Isolated Windows background desktop ready on 127.0.0.1:$Port (${Width}x${Height})"
                exit 0
            }
        }
        Write-Warning "RDP session launched, waiting for in-session worker (run `-Action setup` as Admin if not yet configured)."
        exit 1
    }

    "status" {
        $ready = Test-WorkerReady
        Write-Host "=== JistComputerUse Windows Isolated Desktop Status ==="
        Write-Host ("Worker (127.0.0.1:{0}) : {1}" -f $Port, ($(if ($ready) { "RUNNING" } else { "STOPPED" })))
        qwinsta 2>$null | Out-Host
    }

    "monitor" {
        $cfg = Get-OrCreateConfig
        $url = "http://127.0.0.1:$Port/monitor?token=$($cfg.token)"
        $chrome = "${env:ProgramFiles}\Google\Chrome\Application\chrome.exe"
        if (Test-Path $chrome) {
            Start-Process $chrome -ArgumentList "--app=$url", "--window-size=860,560"
        } else {
            Start-Process $url
        }
    }

    "stop" {
        $lines = qwinsta 2>$null
        foreach ($line in $lines) {
            if ($line -match "\s+$AgentUser\s+(\d+)\s+") {
                $sid = $Matches[1]
                logoff $sid
                Write-Host "[OK] Logged off background session $sid ($AgentUser)."
            }
        }
    }
}
