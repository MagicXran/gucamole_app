# Optional lab assets only. Use the MIT-licensed Brotli 1.2.0 source c/ directory.
param(
    [Parameter(Mandatory)][string]$Sdk,
    [Parameter(Mandatory)][string]$Destination,
    [string]$Brotli = $env:PDE_BROTLI_DIR,
    [switch]$SparseWords
)
$ErrorActionPreference = "Stop"
$dir = (Resolve-Path -LiteralPath $Destination).Path
$root = (Resolve-Path -LiteralPath $Brotli).Path
$files = (Get-ChildItem "$root/common/*.c","$root/dec/*.c" -File).FullName
if (!$files -or !(Test-Path "$root/../LICENSE")) { throw 'Missing Brotli source or license' }
# Word decoding is now the only WASM implementation. Preserve the old lab
# switch's no-overwrite contract for callers staging a side-by-side build.
if ($SparseWords) {
    if ((Test-Path "$dir/mask-br.wasm") -or (Test-Path "$dir/mask-br.js")) {
        throw 'Build the decoder in a separate empty directory'
    }
}
& "$Sdk/emcc.bat" '-O3' '-msimd128' '-msse2' '--no-entry' '-sMODULARIZE=1' '-sEXPORT_NAME=createMask' '-sEXPORTED_RUNTIME_METHODS=HEAPU8' '-sINITIAL_MEMORY=67108864' '-sENVIRONMENT=worker' "-I$root/include" "$PSScriptRoot/mask_decoder.c" @files -o "$dir/mask-br.js"
if ($LASTEXITCODE) { throw "mask decoder build failed: $LASTEXITCODE" }
Copy-Item -LiteralPath "$root/../LICENSE" -Destination "$dir/mask-br-LICENSE.txt"
