[CmdletBinding()]
param(
    [string]$StateRoot = 'C:\ProgramData\NercarPortal',
    [string]$AppsRoot = 'C:\PortalUserApps',
    [string]$Alias = 'portal-userapp-runner',
    [string]$SourcePath = '',
    [switch]$PlanOnly,
    [switch]$Remove
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$launcherSource = if ([string]::IsNullOrWhiteSpace($SourcePath)) {
    Join-Path $PSScriptRoot 'PortalUserAppLauncher.cs'
} else {
    $SourcePath
}
$deployedSource = Join-Path $StateRoot 'PortalUserAppLauncher.cs'
$launcherExe = Join-Path $StateRoot 'PortalUserAppLauncher.exe'
$manifestPath = Join-Path $StateRoot 'portal-userapp-installation.json'
$compilerPath = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$remoteAppRoot = 'Registry::HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Terminal Server\TSAppAllowList\Applications'
$remoteAppKey = Join-Path $remoteAppRoot $Alias

if ($PlanOnly) {
    Write-Host "Plan: compile $launcherSource -> $launcherExe"
    Write-Host "Plan: ensure apps root $AppsRoot exists (read-only for standard users)"
    Write-Host "Plan: register RemoteApp alias '$Alias' at $remoteAppKey (CommandLineSetting=1)"
    exit 0
}

if ($Remove) {
    if (Test-Path -LiteralPath $remoteAppKey) {
        Remove-Item -LiteralPath $remoteAppKey -Recurse -Force
    }
    foreach ($file in @($launcherExe, $deployedSource, $manifestPath)) {
        if (Test-Path -LiteralPath $file) {
            Remove-Item -LiteralPath $file -Force
        }
    }
    Write-Host "Removed alias '$Alias' and launcher files."
    exit 0
}

if (-not (Test-Path -LiteralPath $compilerPath -PathType Leaf)) {
    throw "csc.exe not found at $compilerPath"
}
if (-not (Test-Path -LiteralPath $launcherSource -PathType Leaf)) {
    throw "PortalUserAppLauncher.cs not found at $launcherSource. Copy PortalUserAppLauncher.cs into the same directory as install-portal-userapp-launcher.ps1, or pass -SourcePath <path>."
}

New-Item -ItemType Directory -Path $StateRoot -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $StateRoot 'tmp') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $StateRoot 'output') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $StateRoot 'cancel') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $StateRoot 'cache') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $StateRoot 'logs') -Force | Out-Null
New-Item -ItemType Directory -Path $AppsRoot -Force | Out-Null
Copy-Item -LiteralPath $launcherSource -Destination $deployedSource -Force

& $compilerPath /nologo /target:winexe /optimize+ /codepage:65001 `
    /r:System.Windows.Forms.dll `
    /r:System.Drawing.dll `
    /r:System.IO.Compression.dll `
    /r:System.IO.Compression.FileSystem.dll `
    "/out:$launcherExe" $deployedSource
if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed with exit code $LASTEXITCODE"
}

if (-not (Test-Path -LiteralPath $remoteAppRoot)) {
    New-Item -Path $remoteAppRoot -Force | Out-Null
}
if (-not (Test-Path -LiteralPath $remoteAppKey)) {
    New-Item -Path $remoteAppKey -Force | Out-Null
}
Set-ItemProperty -LiteralPath $remoteAppKey -Name 'Name' -Type String -Value 'Portal UserApp Runner'
Set-ItemProperty -LiteralPath $remoteAppKey -Name 'Path' -Type String -Value $launcherExe
Set-ItemProperty -LiteralPath $remoteAppKey -Name 'VPath' -Type String -Value $launcherExe
Set-ItemProperty -LiteralPath $remoteAppKey -Name 'RequiredCommandLine' -Type String -Value ''
Set-ItemProperty -LiteralPath $remoteAppKey -Name 'CommandLineSetting' -Type DWord -Value 1
Set-ItemProperty -LiteralPath $remoteAppKey -Name 'IconPath' -Type String -Value $launcherExe
Set-ItemProperty -LiteralPath $remoteAppKey -Name 'IconIndex' -Type DWord -Value 0
Set-ItemProperty -LiteralPath $remoteAppKey -Name 'ShowInTSWA' -Type DWord -Value 0

& icacls $AppsRoot /grant '*S-1-5-32-545:(OI)(CI)(RX)' /Q | Out-Null
& icacls (Join-Path $StateRoot 'tmp') /grant '*S-1-5-32-545:(OI)(CI)(M)' /Q | Out-Null
& icacls (Join-Path $StateRoot 'output') /grant '*S-1-5-32-545:(OI)(CI)(M)' /Q | Out-Null
& icacls (Join-Path $StateRoot 'cancel') /grant '*S-1-5-32-545:(OI)(CI)(M)' /Q | Out-Null
& icacls (Join-Path $StateRoot 'cache') /grant '*S-1-5-32-545:(OI)(CI)(M)' /Q | Out-Null
& icacls (Join-Path $StateRoot 'logs') /grant '*S-1-5-32-545:(OI)(CI)(M)' /Q | Out-Null

$manifest = [ordered]@{
    alias = $Alias
    launcher_source_sha256 = (Get-FileHash -LiteralPath $deployedSource -Algorithm SHA256).Hash
    launcher_sha256 = (Get-FileHash -LiteralPath $launcherExe -Algorithm SHA256).Hash
    apps_root = $AppsRoot
    installed_at = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
}
[System.IO.File]::WriteAllText($manifestPath, ($manifest | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding($false)))
Write-Host "Installed RemoteApp alias '$Alias' successfully."
