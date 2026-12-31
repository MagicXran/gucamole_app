param(
    [switch]$Apply,
    [int]$MaxDisconnectionTimeMs = 0,
    [int]$MaxIdleTimeMs = 0,
    [int]$MaxConnectionTimeMs = 0,
    [switch]$EnableDriveMappingTask,
    [switch]$EnableAutoMaximize,
    [int]$HideDrivesMask = 0,
    [string]$DriveLetter = "U",
    [string]$ShareName = "UserSpace"
)

$ErrorActionPreference = "Stop"

$tsMain = "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server"
$tsPol  = "HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"
$rdpTcp = "HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp"
$expPol = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\Explorer"
$sysPol = "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System"

Write-Host "=== Current RDS state on $env:COMPUTERNAME ==="
Get-ItemProperty $tsMain -ErrorAction SilentlyContinue | Select-Object fSingleSessionPerUser, fDenyTSConnections | Format-List
Get-ItemProperty $tsPol  -ErrorAction SilentlyContinue | Select-Object fSingleSessionPerUser, RemoteAppLogoffTimeLimit, MaxDisconnectionTime, MaxIdleTime, MaxConnectionTime, fResetBroken | Format-List
Get-ItemProperty $rdpTcp -ErrorAction SilentlyContinue | Select-Object fDisableCdm, fInheritReconnectSame, fReconnectSame, fResetBroken, MaxDisconnectionTime | Format-List
Get-ItemProperty $expPol -ErrorAction SilentlyContinue | Select-Object NoDrives | Format-List
Get-ItemProperty $sysPol -ErrorAction SilentlyContinue | Select-Object EnableLinkedConnections | Format-List
Get-PSDrive -PSProvider FileSystem | Format-Table Name, Root, DisplayRoot -AutoSize

if (-not $Apply) {
    Write-Host "Audit mode only. Re-run with -Apply to update RDS policies."
    exit 0
}

Write-Host "=== Applying RDS multi-session & fast-cleanup policies ==="
if (-not (Test-Path $tsPol)) {
    New-Item -Path $tsPol -Force | Out-Null
}
Set-ItemProperty -Path $tsMain -Name fSingleSessionPerUser    -Type DWord -Value 0
Set-ItemProperty -Path $tsPol  -Name fSingleSessionPerUser    -Type DWord -Value 0
Set-ItemProperty -Path $tsPol  -Name RemoteAppLogoffTimeLimit -Type DWord -Value 0
Set-ItemProperty -Path $tsPol  -Name MaxIdleTime              -Type DWord -Value $MaxIdleTimeMs
Set-ItemProperty -Path $tsPol  -Name MaxConnectionTime        -Type DWord -Value $MaxConnectionTimeMs
Set-ItemProperty -Path $tsPol  -Name MaxDisconnectionTime     -Type DWord -Value $MaxDisconnectionTimeMs
Set-ItemProperty -Path $tsPol  -Name fResetBroken             -Type DWord -Value $(if ($MaxDisconnectionTimeMs -gt 0) { 1 } else { 0 })

# Prevent RemoteApp modal dialogs from blinking continuously on focus loss (0 = infinite in Windows!)
$userHives = Get-ChildItem "Registry::HKEY_USERS" | Where-Object { $_.PSChildName -match "^S-1-5-21-" -and $_.PSChildName -notmatch "_Classes$" }
foreach ($h in $userHives) {
    $desk = "$($h.PSPath)\Control Panel\Desktop"
    if (Test-Path $desk) {
        Set-ItemProperty -Path $desk -Name ForegroundFlashCount  -Type DWord -Value 1
        Set-ItemProperty -Path $desk -Name ForegroundLockTimeout -Type DWord -Value 0
    }
}
Set-ItemProperty -Path "Registry::HKEY_USERS\.DEFAULT\Control Panel\Desktop" -Name ForegroundFlashCount  -Type DWord -Value 1 -ErrorAction SilentlyContinue
Set-ItemProperty -Path "Registry::HKEY_USERS\.DEFAULT\Control Panel\Desktop" -Name ForegroundLockTimeout -Type DWord -Value 0 -ErrorAction SilentlyContinue

if ($HideDrivesMask -gt 0) {
    New-Item -Path $expPol -Force | Out-Null
    Set-ItemProperty -Path $expPol -Name NoDrives -Type DWord -Value $HideDrivesMask
}

if (-not (Test-Path "C:\Users\Public\Documents")) {
    New-Item -ItemType Directory -Path "C:\Users\Public\Documents" | Out-Null
}

if ($EnableDriveMappingTask -or $EnableAutoMaximize) {
    $scriptDir = "C:\ProgramData\PortalRemoteApp"
    New-Item -ItemType Directory -Path $scriptDir -Force | Out-Null
    $vbsLines = @('Dim sh: Set sh = CreateObject("WScript.Shell")')

    if ($EnableDriveMappingTask) {
        # Share mapped network drives across standard and elevated (UAC/Administrator) tokens
        # so Fluent and other CAE apps launched under Administrator can see U:\ in Select File.
        if (-not (Test-Path $sysPol)) {
            New-Item -Path $sysPol -Force | Out-Null
        }
        Set-ItemProperty -Path $sysPol -Name EnableLinkedConnections -Type DWord -Value 1

        $mapScript = Join-Path $scriptDir "map-userspace.cmd"
        $cmdBody = @"
@echo off
setlocal
set "LOG=%TEMP%\portal-map-userspace.log"
echo [%DATE% %TIME%] start mapping ${DriveLetter}: to \\tsclient\$ShareName > "%LOG%"
for /L %%i in (1,1,45) do (
  if exist "\\tsclient\$ShareName\" (
    if not exist "${DriveLetter}:\" (
      net use ${DriveLetter}: /delete /y >> "%LOG%" 2>&1
      net use ${DriveLetter}: "\\tsclient\$ShareName" /persistent:no >> "%LOG%" 2>&1
    )
    if exist "${DriveLetter}:\" (
      echo [%DATE% %TIME%] mapped ${DriveLetter}: ok on attempt %%i >> "%LOG%"
      exit /b 0
    )
  )
  ping -n 2 127.0.0.1 >nul
)
echo [%DATE% %TIME%] timeout waiting for \\tsclient\$ShareName >> "%LOG%"
exit /b 0
"@
        [System.IO.File]::WriteAllText($mapScript, $cmdBody, [System.Text.Encoding]::ASCII)
        $vbsLines += "sh.Run `"`"`"$mapScript`"`"`", 0, False"
    }

    if ($EnableAutoMaximize) {
        $maxScript = Join-Path $scriptDir "auto-maximize.ps1"
        $maxBody = @'
$ErrorActionPreference = 'SilentlyContinue'
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class WinMax {
    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumWindowsProc cb, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr hWnd, int nIndex);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
    [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
}
"@
$mySid = (Get-Process -Id $PID).SessionId
$targets = '^(freecad|acad|elmergui|elmer.*|comsol|comsolclient|runwb2|ansys.*|fluent|cx\d+|fl\d+|lsprepost.*|lsrun)$'
$seen = @{}
$sawApp = $false
$zeroCount = 0
$maxDeadline = (Get-Date).AddSeconds(90)
while ($true) {
    $now = Get-Date
    $apps = Get-Process | Where-Object { $_.SessionId -eq $mySid -and $_.ProcessName -match $targets }
    if ($apps) {
        $sawApp = $true
        $zeroCount = 0
        if ($now -lt $maxDeadline) {
            [WinMax]::EnumWindows({
                param($hWnd, $lParam)
                if ($seen.ContainsKey($hWnd.ToInt64())) { return $true }
                if (-not [WinMax]::IsWindowVisible($hWnd)) { return $true }
                if (([WinMax]::GetWindowLong($hWnd, -16) -band 0x10000) -eq 0) { return $true }
                [uint32]$wpid = 0
                [void][WinMax]::GetWindowThreadProcessId($hWnd, [ref]$wpid)
                $p = Get-Process -Id $wpid -ErrorAction SilentlyContinue
                if (-not $p -or $p.SessionId -ne $mySid -or $p.ProcessName -notmatch $targets) { return $true }
                $sb = New-Object System.Text.StringBuilder 256
                [void][WinMax]::GetWindowText($hWnd, $sb, 256)
                if ($sb.ToString() -match 'Fluent Launcher|Splash|Loading') { return $true }
                $rc = New-Object WinMax+RECT
                [void][WinMax]::GetWindowRect($hWnd, [ref]$rc)
                if (($rc.Right - $rc.Left) -lt 400 -or ($rc.Bottom - $rc.Top) -lt 300) { return $true }
                if (-not [WinMax]::IsZoomed($hWnd)) { [void][WinMax]::ShowWindow($hWnd, 3) }
                $seen[$hWnd.ToInt64()] = $true
                return $true
            }, [IntPtr]::Zero) | Out-Null
        }
    } elseif ($sawApp) {
        $zeroCount++
        if ($zeroCount -ge 4) {
            # Only force immediate logoff in RemoteApp sessions (no explorer.exe desktop shell).
            if (-not (Get-Process -Name explorer -ErrorAction SilentlyContinue | Where-Object { $_.SessionId -eq $mySid })) {
                Start-Process -FilePath "logoff.exe" -ArgumentList "$mySid" -WindowStyle Hidden
            }
            break
        }
    } elseif ($now -gt $maxDeadline) {
        break
    }
    Start-Sleep -Milliseconds 500
}
'@
        [System.IO.File]::WriteAllText($maxScript, $maxBody, (New-Object System.Text.UTF8Encoding($false)))
        $vbsLines += "sh.Run `"powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File $maxScript`", 0, False"
    }

    # Launch hidden via wscript so RemoteApp (RAIL) never flashes a console window.
    $vbsScript = Join-Path $scriptDir "map-userspace-hidden.vbs"
    [System.IO.File]::WriteAllText($vbsScript, ($vbsLines -join "`r`n") + "`r`n", [System.Text.Encoding]::ASCII)

    $taskName = "PortalMap${ShareName}Drive"
    $action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "`"$vbsScript`""
    $trigger = New-ScheduledTaskTrigger -AtLogOn
    $principal = New-ScheduledTaskPrincipal -GroupId "BUILTIN\Users" -RunLevel Limited
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances Parallel
    Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
    Write-Host "Registered hidden logon task '$taskName' (drive=$EnableDriveMappingTask, autoMax=$EnableAutoMaximize)"
}

Write-Host "=== Verified RDS state on $env:COMPUTERNAME ==="
Get-ItemProperty $tsMain | Select-Object fSingleSessionPerUser | Format-List
Get-ItemProperty $tsPol  | Select-Object fSingleSessionPerUser, RemoteAppLogoffTimeLimit, MaxIdleTime, MaxConnectionTime, MaxDisconnectionTime, fResetBroken | Format-List
Get-ItemProperty $expPol -ErrorAction SilentlyContinue | Select-Object NoDrives | Format-List
Get-ItemProperty $sysPol -ErrorAction SilentlyContinue | Select-Object EnableLinkedConnections | Format-List
