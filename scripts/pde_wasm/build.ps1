param(
    [string]$Lab = "$PSScriptRoot\..\..\output\pde-lan-1212",
    [string]$Revision = "ee54e7000f431afb0d07e318eabe67cb5ff8201a",
    [switch]$RgbOnly,
    [switch]$Lz4,
    [switch]$Portal
)
$ErrorActionPreference = "Stop"
$Lab = (Resolve-Path -LiteralPath $Lab).Path
if ($Portal) { $Lz4 = $true; $RgbOnly = $true }
$sdk = "$Lab\emsdk-4.0.15"
$out = New-Item -ItemType Directory -Force -Path "$Lab\wasm"
$rgbFlags = @(
    '-O3', '-msimd128', '-msse2', '--no-entry', '-sMODULARIZE=1', '-sEXPORT_NAME=createRgb',
    '-sEXPORTED_RUNTIME_METHODS=HEAPU8', '-sINITIAL_MEMORY=33554432',
    "$PSScriptRoot\..\..\stream-agent\native\rgb.c"
)
if ($Portal) {
    $out = New-Item -ItemType Directory -Force -Path "$Lab\wasm\portal"
    $rgbFlags += '-DPDE_PORTAL'
}
if ($Lz4) {
    $lz = (Resolve-Path -LiteralPath "$Lab\lz4-1.10.0\lib").Path
    $rgbFlags += @('-DPDE_LZ4', "-I$lz", "$lz\lz4.c", '-o', "$($out.FullName)\rgb-lz4.js")
} else {
    $rgbFlags += @('-o', "$($out.FullName)\rgb.js")
}
& "$sdk\upstream\emscripten\emcc.bat" @rgbFlags
if ($LASTEXITCODE -ne 0) { throw "RGB emcc exited $LASTEXITCODE" }
if ($Portal) {
    $web = (Resolve-Path -LiteralPath "$PSScriptRoot\..\..\frontend\js").Path
    foreach ($file in @('rgb-lz4.js', 'rgb-lz4.wasm')) {
        Copy-Item -LiteralPath "$($out.FullName)\$file" -Destination $web
    }
}
if ($RgbOnly) { return }
$src = (Resolve-Path -LiteralPath "$Lab\SVT-JPEG-XS-$Revision\Source").Path
$common = "$src\Lib\Common\Codec"
$decoder = "$src\Lib\Decoder\Codec"
$units = Get-ChildItem -LiteralPath $common, "$common\Threads", $decoder -Filter '*.c'
$flags = @(
    '-O3', '-msimd128', '-pthread', '-DNDEBUG', '--no-entry',
    '-sMODULARIZE=1', '-sEXPORT_NAME=createXs', '-sEXPORTED_RUNTIME_METHODS=HEAPU8',
    '-sINITIAL_MEMORY=268435456', '-sPTHREAD_POOL_SIZE=10', '-sPTHREAD_POOL_SIZE_STRICT=2',
    "-I$src\API", "-I$common", "-I$decoder", "-I$src\Lib\Encoder\Codec",
    "$PSScriptRoot\decoder.c"
) + $units.FullName + @('-o', "$($out.FullName)\xs.js")
& "$sdk\upstream\emscripten\emcc.bat" @flags
if ($LASTEXITCODE -ne 0) { throw "emcc exited $LASTEXITCODE" }
