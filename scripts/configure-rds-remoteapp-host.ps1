param(
    [switch]$Apply,
    [int]$MaxDisconnectionTimeMs = 60000,
    [switch]$EnableDriveMappingTask,
    [string]$DriveLetter = "U",
    [string]$ShareName = "UserSpace"
)

$ErrorActionPreference = "Stop"

$tsMain = "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server"
$tsPol  = "HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"
$rdpTcp = "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp"

Write-Host "=== Current RDS state on $env:COMPUTERNAME ==="
Get-ItemProperty $tsMain -ErrorAction SilentlyContinue | Select-Object fSingleSessionPerUser, fDenyTSConnections | Format-List
Get-ItemProperty $tsPol  -ErrorAction SilentlyContinue | Select-Object fSingleSessionPerUser, RemoteAppLogoffTimeLimit, MaxDisconnectionTime, MaxIdleTime, MaxConnectionTime, fResetBroken | Format-List
Get-ItemProperty $rdpTcp -ErrorAction SilentlyContinue | Select-Object fDisableCdm, fInheritReconnectSame, fReconnectSame, fResetBroken, MaxDisconnectionTime | Format-List
Get-PSDrive -PSProvider FileSystem | Format-Table Name, Root, DisplayRoot -AutoSize

if (-not $Apply) {
    Write-Host "Audit mode only. Re-run with -Apply to update RDS policies."
    exit 0
}

Write-Host "=== Applying RDS multi-session & fast-cleanup policies ==="
New-Item -Path $tsPol -Force | Out-Null
Set-ItemProperty -Path $tsMain -Name fSingleSessionPerUser    -Type DWord -Value 0
Set-ItemProperty -Path $tsPol  -Name fSingleSessionPerUser    -Type DWord -Value 0
Set-ItemProperty -Path $tsPol  -Name RemoteAppLogoffTimeLimit -Type DWord -Value 0
Set-ItemProperty -Path $tsPol  -Name MaxDisconnectionTime     -Type DWord -Value $MaxDisconnectionTimeMs
Set-ItemProperty -Path $tsPol  -Name fResetBroken             -Type DWord -Value 1

if (-not (Test-Path "C:\Users\Public\Documents")) {
    New-Item -ItemType Directory -Path "C:\Users\Public\Documents" | Out-Null
}

if ($EnableDriveMappingTask) {
    $scriptDir = "C:\ProgramData\PortalRemoteApp"
    New-Item -ItemType Directory -Path $scriptDir -Force | Out-Null
    $mapScript = Join-Path $scriptDir "map-userspace.cmd"
    $cmdBody = @"
@echo off
setlocal
for /L %%i in (1,1,20) do (
  if exist "\\tsclient\$ShareName\" (
    if not exist "${DriveLetter}:\" (
      net use ${DriveLetter}: "\\tsclient\$ShareName" /persistent:no >nul 2>&1
    )
    exit /b 0
  )
  ping -n 2 127.0.0.1 >nul
)
exit /b 0
"@
    [System.IO.File]::WriteAllText($mapScript, $cmdBody, [System.Text.Encoding]::ASCII)

    # Launch hidden via wscript so RemoteApp (RAIL) never flashes a cmd.exe window.
    $vbsScript = Join-Path $scriptDir "map-userspace-hidden.vbs"
    $vbsBody = "CreateObject(""WScript.Shell"").Run """"""$mapScript"""""", 0, False"
    [System.IO.File]::WriteAllText($vbsScript, $vbsBody, [System.Text.Encoding]::ASCII)

    $taskName = "PortalMap${ShareName}Drive"
    $action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$vbsScript`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    $principal = New-ScheduledTaskPrincipal -GroupId "BUILTIN\Users" -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances Parallel
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Host "Registered hidden logon task '$taskName' -> ${DriveLetter}: \\tsclient\$ShareName"
}

Write-Host "=== Verified RDS state on $env:COMPUTERNAME ==="
Get-ItemProperty $tsMain | Select-Object fSingleSessionPerUser | Format-List
Get-ItemProperty $tsPol  | Select-Object fSingleSessionPerUser, RemoteAppLogoffTimeLimit, MaxDisconnectionTime, fResetBroken | Format-List
