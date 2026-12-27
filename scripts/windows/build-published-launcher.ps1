param(
    [Parameter(Mandatory)][string]$Alias,
    [Parameter(Mandatory)][string]$Executable,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [switch]$FreeCadPresentLab,
    [switch]$HybridPresent,
    [switch]$SupervisedReclaim,
    [switch]$DisposableJob
)
$ErrorActionPreference = 'Stop'
if ($Alias -cnotmatch '\Aportal-[a-z0-9][a-z0-9-]{0,47}\z' -or $Alias -eq 'portal-freecad') {
    throw 'Expected a new lowercase portal- alias; the legacy FreeCAD launcher is built separately.'
}
if ($Executable -notmatch '\A[A-Za-z]:\\' -or $Executable.Substring(2).Contains(':')) {
    throw 'Expected an absolute local executable path.'
}
$app = Get-Item -LiteralPath $Executable
if ($app.PSIsContainer -or $app.Extension -ne '.exe' -or $app.FullName -match '[\"\r\n]') {
    throw 'Expected a local .exe file.'
}
$out = (Resolve-Path -LiteralPath $OutputDirectory).Path
$defines = 'MANAGED_APP'
if ($SupervisedReclaim) { $defines += ';SUPERVISED_RECLAIM' }
if ($DisposableJob) {
    if (-not $SupervisedReclaim) {
        throw 'Forced job cleanup requires -SupervisedReclaim.'
    }
    $defines += ';DISPOSABLE_JOB'
}
if ($FreeCadPresentLab) {
    # Windows may supply an 8.3 TEMP path. Compare both sides as FileSystemInfo.FullName.
    $out = (Get-Item -LiteralPath $out).FullName
    if ($app.FullName -ne (Join-Path $out 'FreeCAD-lab\bin\FreeCAD.exe')) {
        throw 'Expected the isolated FreeCAD copy under the launcher directory.'
    }
    $defines += ';PRESENT_RGB_LAB;FREECAD_PRESENT_LAB'
    if ($HybridPresent) { $defines += ';HYBRID_PRESENT' }
}
$bin = Join-Path $out "$Alias.exe"
if (Test-Path -LiteralPath $bin) { throw "Refusing to overwrite $bin" }
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$source = Join-Path $PSScriptRoot 'PortalFreeCADLauncher.cs'
$profile = Join-Path $out "$Alias.$([guid]::NewGuid().ToString('N')).cs"
$code = @"
namespace NercarPortal {
    internal static class PublishedApplication {
        internal const string Alias = "$Alias";
        internal const string Executable = @"$($app.FullName)";
    }
}
"@
try {
    [IO.File]::WriteAllText($profile, $code, [Text.UTF8Encoding]::new($false))
    & $compiler /nologo /target:winexe /codepage:65001 "/define:$defines" "/out:$bin" $source $profile
    if ($LASTEXITCODE -ne 0) { throw "Launcher compilation failed: $LASTEXITCODE" }
    Get-FileHash -LiteralPath $bin -Algorithm SHA256
} finally {
    if (Test-Path -LiteralPath $profile) { Remove-Item -LiteralPath $profile }
}
