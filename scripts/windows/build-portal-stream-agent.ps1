[CmdletBinding()]
param([string]$NasmDirectory)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$manifest = Join-Path $PSScriptRoot '..\..\stream-agent\Cargo.toml'
$previousPath = $env:Path
try {
    if ($NasmDirectory) { $env:Path = (Resolve-Path -LiteralPath $NasmDirectory).Path + ';' + $env:Path }
    & nasm -v
    if ($LASTEXITCODE) { throw 'NASM is required for the x64 OpenH264 build.' }
    # Inspect the exact cached dependency selected by Cargo, not an older build directory.
    $messages = & cargo build --manifest-path $manifest --locked --release --message-format=json-render-diagnostics
    if ($LASTEXITCODE) { throw 'Agent release build failed.' }
    $events = $messages | ForEach-Object { ConvertFrom-Json -InputObject $_ }
    $build = $events | Where-Object { $_.reason -eq 'build-script-executed' -and $_.package_id -match 'openh264-sys2' }
    if (@($build).Count -ne 1) { throw 'Could not identify the active OpenH264 build.' }
    $lib = Join-Path $build.out_dir 'openh264_encoder.lib'
    $symbols = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($lib))
    if ($symbols -notmatch 'WelsScan4x4Ac_sse2' -or $symbols -notmatch 'WelsGetNoneZeroCount_sse42' -or
        -not (Test-Path -LiteralPath (Join-Path $build.out_dir 'quant.o'))) {
        throw "OpenH264 x64 assembly missing. With NASM on PATH run cargo clean --manifest-path `"$manifest`" --release -p openh264-sys2 then rebuild."
    }
    $agent = $events | Where-Object { $_.reason -eq 'compiler-artifact' -and $_.target.name -eq 'portal-stream-agent' -and $_.executable }
    Get-FileHash -LiteralPath $agent.executable -Algorithm SHA256
} finally {
    $env:Path = $previousPath
}
