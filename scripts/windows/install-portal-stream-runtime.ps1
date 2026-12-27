[CmdletBinding()]
param(
    [string]$AgentBinary,
    [string]$MesaDirectory,
    [string]$PortalWsUrl,
    [string]$StateRoot = 'C:\ProgramData\NercarPortal',
    [string]$FreeCADBin = 'C:\Program Files\FreeCAD 1.1\bin',
    [string]$RestoreBackup,
    [ValidateRange(1, 2147483647)][int]$MesaThreads,
    [switch]$PlanOnly,
    [switch]$WorkerOnly,
    [string]$RgbAliases,
    [ValidateSet('inherit', 'lan-gdi-full', 'lan-wgc', 'lan-wgc-rect')][string]$RgbProfile,
    [ValidateNotNullOrEmpty()][string]$FreeCADLauncherBinary
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$StateRoot = [IO.Path]::GetFullPath($StateRoot)
$FreeCADBin = [IO.Path]::GetFullPath($FreeCADBin)
$targets = @(
    (Join-Path $StateRoot 'portal-stream-agent.exe'),
    (Join-Path $StateRoot 'stream-portal-url.txt')
)
if ($WorkerOnly) {
    if ($PSBoundParameters.ContainsKey('MesaThreads') -or $PSBoundParameters.ContainsKey('MesaDirectory')) {
        throw 'WorkerOnly does not install Mesa or configure its threads.'
    }
} else {
    $targets += @((Join-Path $FreeCADBin 'opengl32.dll'), (Join-Path $FreeCADBin 'libgallium_wgl.dll'))
}
$threadFile = Join-Path $StateRoot 'stream-mesa-threads.txt'
if (!$WorkerOnly -and ($RestoreBackup -or $PSBoundParameters.ContainsKey('MesaThreads'))) {
    $targets += $threadFile
}
$rgbFile = Join-Path $StateRoot 'stream-rgb-aliases.txt'
if ($RestoreBackup -or $PSBoundParameters.ContainsKey('RgbAliases')) { $targets += $rgbFile }
$profileFile = Join-Path $StateRoot 'stream-rgb-profile.txt'
if ($PSBoundParameters.ContainsKey('RgbProfile') -and
    ($RestoreBackup -or !$PSBoundParameters.ContainsKey('RgbAliases') -or $RgbAliases -eq 'off')) {
    throw 'RgbProfile requires an explicit active RgbAliases list during installation.'
}
# A new explicit list must not silently apply a previous list's capture settings.
$writeProfile = $PSBoundParameters.ContainsKey('RgbProfile') -or
    ($PSBoundParameters.ContainsKey('RgbAliases') -and (Test-Path -LiteralPath $profileFile -PathType Leaf))
if ($RestoreBackup -or $writeProfile) { $targets += $profileFile }
if ($RestoreBackup -or $FreeCADLauncherBinary) {
    $targets += (Join-Path $StateRoot 'PortalFreeCADLauncher.exe')
}
function Get-Sha256([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    $algorithm = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try { return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '') }
    finally { $stream.Dispose(); $algorithm.Dispose() }
}
function Restore-Files($Entries, [string]$Directory) {
    foreach ($entry in $Entries) {
        if ((Get-Sha256 $entry.destination) -eq $entry.original_sha256) { continue }
        if ($entry.existed) { Copy-Item -LiteralPath (Join-Path $Directory $entry.backup_file) -Destination $entry.destination -Force }
        elseif (Test-Path -LiteralPath $entry.destination -PathType Leaf) { Remove-Item -LiteralPath $entry.destination -Force }
    }
}
if ($RestoreBackup) {
    $saved = Get-Content -LiteralPath (Join-Path $RestoreBackup 'runtime-installation.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($entry in $saved.files) {
        if ($entry.destination -notin $targets) { throw 'Backup contains an unexpected destination.' }
        $currentHash = Get-Sha256 $entry.destination
        if ($currentHash -ne $entry.installed_sha256 -and $currentHash -ne $entry.original_sha256) { throw "Installed file changed after deployment: $($entry.destination)" }
        if ($entry.existed -and (Get-Sha256 (Join-Path $RestoreBackup $entry.backup_file)) -ne $entry.original_sha256) { throw "Backup checksum mismatch: $($entry.destination)" }
    }
    if (-not $PlanOnly) {
        Restore-Files $saved.files $RestoreBackup
        foreach ($entry in $saved.files) {
            if ((Get-Sha256 $entry.destination) -ne $entry.original_sha256) { throw "Restore checksum mismatch: $($entry.destination)" }
        }
    }
    [ordered]@{ action = if ($PlanOnly) { 'restore_planned' } else { 'restored' }; files = $saved.files.Count } | ConvertTo-Json -Compress
    exit 0
}
$portal = $null
if (-not [Uri]::TryCreate($PortalWsUrl, [UriKind]::Absolute, [ref]$portal) -or
    $portal.Scheme -notin @('ws', 'wss') -or $portal.UserInfo -or $portal.Query -or $portal.Fragment -or $portal.AbsolutePath -ne '/') { throw 'PortalWsUrl must be a ws/wss origin without credentials, path or query.' }
if ([string]::IsNullOrWhiteSpace($AgentBinary)) { throw 'AgentBinary is required.' }
$sources = @($AgentBinary, $null)
if (!$WorkerOnly) {
    $sources += @((Join-Path $MesaDirectory 'opengl32.dll'), (Join-Path $MesaDirectory 'libgallium_wgl.dll'))
    if (-not (Test-Path -LiteralPath (Join-Path $FreeCADBin 'freecad.exe') -PathType Leaf)) { throw 'FreeCAD executable missing.' }
}
foreach ($source in $sources) {
    if ($null -ne $source -and -not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Source file missing: $source" }
}
$generated = @{}
$generated[$targets[1]] = $utf8.GetBytes($portal.GetLeftPart([UriPartial]::Authority) + [Environment]::NewLine)
if ($PSBoundParameters.ContainsKey('MesaThreads')) {
    $sources += ,$null
    $generated[$threadFile] = $utf8.GetBytes([string]$MesaThreads)
}
if ($PSBoundParameters.ContainsKey('RgbAliases')) {
    $names = @($RgbAliases.Split(','))
    if ($RgbAliases -cne 'off') {
        foreach ($name in $names) {
            if ($name -cnotmatch '\Aportal-[a-z0-9][a-z0-9-]{0,47}\z') {
                throw 'RgbAliases must be off or a comma-separated list of lowercase portal- aliases.'
            }
        }
    }
    $sources += ,$null
    $generated[$rgbFile] = $utf8.GetBytes((($names | Sort-Object -Unique) -join [Environment]::NewLine) + [Environment]::NewLine)
}
if ($writeProfile) {
    if (!$PSBoundParameters.ContainsKey('RgbProfile')) { $RgbProfile = 'inherit' }
    $sources += ,$null
    $generated[$profileFile] = $utf8.GetBytes($RgbProfile.ToLowerInvariant() + [Environment]::NewLine)
}
if ($FreeCADLauncherBinary) {
    if (-not (Test-Path -LiteralPath $FreeCADLauncherBinary -PathType Leaf)) { throw 'Launcher binary missing.' }
    $sources += $FreeCADLauncherBinary
}
$entries = @()
for ($index = 0; $index -lt $targets.Count; $index++) {
    $original = Get-Sha256 $targets[$index]
    $installed = if ($generated.ContainsKey($targets[$index])) {
        $sha = [Security.Cryptography.SHA256]::Create()
        try { [BitConverter]::ToString($sha.ComputeHash($generated[$targets[$index]])).Replace('-', '') }
        finally { $sha.Dispose() }
    } else { Get-Sha256 $sources[$index] }
    $entries += [pscustomobject]@{
        destination = $targets[$index]
        source = $sources[$index]
        backup_file = "$index.bin"
        existed = $null -ne $original
        original_sha256 = $original
        installed_sha256 = $installed
    }
}
$changed = @($entries | Where-Object { $_.original_sha256 -ne $_.installed_sha256 })
if ($PlanOnly -or $changed.Count -eq 0) {
    [ordered]@{ action = if ($PlanOnly) { 'planned' } else { 'unchanged' }; changed_files = $changed.Count; files = $entries } | ConvertTo-Json -Depth 5 -Compress
    exit 0
}
# Complete all backups before replacing files. Close applications holding changed DLLs first.
$backupDirectory = Join-Path (Join-Path $StateRoot 'backups') ('runtime-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
New-Item -ItemType Directory -Path $backupDirectory -Force | Out-Null
foreach ($entry in $changed) {
    if ($entry.existed) {
        $backupPath = Join-Path $backupDirectory $entry.backup_file
        Copy-Item -LiteralPath $entry.destination -Destination $backupPath
        if ((Get-Sha256 $backupPath) -ne $entry.original_sha256) { throw "Backup checksum mismatch: $($entry.destination)" }
    }
}
[IO.File]::WriteAllText((Join-Path $backupDirectory 'runtime-installation.json'), (@{ files = $changed } | ConvertTo-Json -Depth 5), $utf8)
$applied = @()
try {
    foreach ($entry in $changed) {
        if ((Get-Sha256 $entry.destination) -ne $entry.original_sha256) { throw "File changed before deployment: $($entry.destination)" }
        $applied += $entry
        if ($entry.source) { Copy-Item -LiteralPath $entry.source -Destination $entry.destination -Force }
        else { [IO.File]::WriteAllBytes($entry.destination, $generated[$entry.destination]) }
        if ((Get-Sha256 $entry.destination) -ne $entry.installed_sha256) { throw "Deployment checksum mismatch: $($entry.destination)" }
    }
}
catch { Restore-Files $applied $backupDirectory; throw }
[ordered]@{ action = 'installed'; changed_files = $changed.Count; backup_directory = $backupDirectory; files = $entries } | ConvertTo-Json -Depth 5 -Compress
