param(
    [Parameter(Mandatory)][string]$Binary,
    [string]$OutputDir = $PSScriptRoot,
    [ValidateSet('Window', 'FullContent', 'StableDC', 'Retained', 'Compare')][string]$Mode = 'Window'
)
$ErrorActionPreference = 'Stop'
$exe = (Resolve-Path -LiteralPath $Binary).Path
$out = (Resolve-Path -LiteralPath $OutputDir).Path
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash
$session = [Diagnostics.Process]::GetCurrentProcess().SessionId
if ($session -eq 0) { throw 'Run in the interactive test session, not Session 0.' }
if ($Mode -eq 'Compare') {
    $failed = @()
    foreach ($variant in 'Window', 'Retained', 'FullContent', 'StableDC') {
        try {
            & $PSCommandPath -Binary $exe -OutputDir $out -Mode $variant
        } catch {
            Write-Warning $_.Exception.Message
            $failed += $variant
        }
    }
    if ($failed.Count) { throw "Not accepted: $($failed -join ', ')" }
    return
}
$name = "capture-$($hash.Substring(0,12))-s$session-$Mode-$(Get-Date -Format yyyyMMdd-HHmmss-fff)"
$log = Join-Path $out "$name.log"
$old = $env:PDE_MOTION_CSV
$previousMode = $env:PDE_STABLE_DC
$previousFull = $env:PDE_PRINT_FULL
$previousPortalFull = $env:PORTAL_STREAM_PRINT_FULL
$previousRetained = $env:PDE_RETAINED_DRAW
try {
    $env:PORTAL_STREAM_PRINT_FULL = '0'
    $env:PDE_RETAINED_DRAW = if ($Mode -eq 'Retained') { '1' } else { $null }
    $env:PDE_PRINT_FULL = if ($Mode -eq 'FullContent') { '1' } else { $null }
    $env:PDE_STABLE_DC = if ($Mode -eq 'StableDC') { '1' } else { $null }
    $env:PDE_MOTION_CSV = Join-Path $out "$name.csv"
    $os = Get-CimInstance Win32_OperatingSystem
    "os=$($os.Caption) build=$($os.BuildNumber) session=$session type=$env:SESSIONNAME mode=$Mode sha256=$hash" |
        Out-File -LiteralPath $log -Encoding utf8 -NoClobber
    foreach ($case in 'application_windows_only','restored_window_excludes_foreign_background','independent_motion') {
        $full = "capture::window_capture_test::$case"
        $previousPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $lines = @(& $exe --exact $full --ignored --nocapture 2>&1)
            $code = $LASTEXITCODE
        } finally {
            $ErrorActionPreference = $previousPreference
        }
        $lines | Out-File -LiteralPath $log -Append -Encoding utf8
        "case=$full code=$code" | Out-File -LiteralPath $log -Append -Encoding utf8
        if ($code -ne 0 -or !($lines -match 'test result: ok\. 1 passed')) {
            throw "Capture test failed: $case. See $log"
        }
    }
    if (!(Test-Path -LiteralPath $env:PDE_MOTION_CSV)) { throw "No motion CSV: $name" }
    $gate = @($lines -match '^PDE-CAPTURE-GATE (pass|fail)$')
    if ($gate.Count -ne 1) { throw "Missing capture gate. Verify the test binary. See $log" }
    Get-Content -LiteralPath $log -Encoding utf8
    if ($gate[0] -ne 'PDE-CAPTURE-GATE pass') {
        throw "Capture performance gate failed. See $log"
    }
} finally {
    $env:PDE_MOTION_CSV = $old
    $env:PDE_STABLE_DC = $previousMode
    $env:PDE_PRINT_FULL = $previousFull
    $env:PORTAL_STREAM_PRINT_FULL = $previousPortalFull
    $env:PDE_RETAINED_DRAW = $previousRetained
}
