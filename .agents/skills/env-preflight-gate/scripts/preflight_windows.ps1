# Read-only Windows L1/L2/L4 pre-flight collector (safe on Server 2019 Build 17763+)
$ErrorActionPreference = 'SilentlyContinue'

$os = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
$build = [int]$os.CurrentBuild
Write-Output ("OS: {0} | Build={1}.{2}" -f $os.ProductName, $os.CurrentBuild, $os.UBR)

$cpuReg = Get-ItemProperty 'HKLM:\HARDWARE\DESCRIPTION\System\CentralProcessor\0'
Write-Output ("CPU_REG: Name={0} | Id={1} | MHz={2}" -f $cpuReg.ProcessorNameString, $cpuReg.Identifier, $cpuReg.'~MHz')

$procs = @(Get-CimInstance Win32_Processor)
if ($procs.Count -gt 0) {
    Write-Output ("CPU_TOPO: Sockets={0} | CoresPerSocket={1} | LogicalPerSocket={2} | TotalLogical={3}" -f $procs.Count, $procs[0].NumberOfCores, $procs[0].NumberOfLogicalProcessors, [Environment]::ProcessorCount)
}

$cs = Get-CimInstance Win32_ComputerSystem
Write-Output ("SYSTEM: Model={0} | Hypervisor={1} | RAM_GB={2}" -f $cs.Model, $cs.HypervisorPresent, [math]::Round($cs.TotalPhysicalMemory / 1GB, 2))

Add-Type -TypeDefinition 'using System.Runtime.InteropServices; public class PfProbe { [DllImport("kernel32.dll")] public static extern bool IsProcessorFeaturePresent(uint f); [DllImport("kernel32.dll")] public static extern ulong GetEnabledXStateFeatures(); }'
$xstate = [PfProbe]::GetEnabledXStateFeatures()
Write-Output ("XSTATE: Mask=0x{0:X} | OS_AVX={1} | OS_AVX512={2}" -f $xstate, [bool]($xstate -band 4), [bool](($xstate -band 0xE0) -eq 0xE0))
if ($build -ge 19041) {
    Write-Output ("PF_FLAGS: SSE2={0} SSSE3={1} SSE41={2} SSE42={3} AVX={4} AVX2={5} AVX512F={6}" -f `
        [PfProbe]::IsProcessorFeaturePresent(10), [PfProbe]::IsProcessorFeaturePresent(36), `
        [PfProbe]::IsProcessorFeaturePresent(37), [PfProbe]::IsProcessorFeaturePresent(38), `
        [PfProbe]::IsProcessorFeaturePresent(39), [PfProbe]::IsProcessorFeaturePresent(40), `
        [PfProbe]::IsProcessorFeaturePresent(41))
} else {
    Write-Output "PF_FLAGS: Build < 19041; skipping IsProcessorFeaturePresent(39/40/41) due to Windows false negatives (use coreinfo.exe -f for exact AVX2/FMA)."
}

$vids = Get-CimInstance Win32_VideoController | ForEach-Object { "{0} ({1})" -f $_.Name, $_.DriverVersion }
Write-Output ("VIDEO: {0}" -f ($vids -join '; '))

Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3' | ForEach-Object {
    Write-Output ("DISK {0} Free={1}GB / Total={2}GB" -f $_.DeviceID, [math]::Round($_.FreeSpace / 1GB, 1), [math]::Round($_.Size / 1GB, 1))
}

$msogl = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\OpenGLDrivers\MSOGL').DLL
$mesaVer = (Get-Item 'C:\Windows\System32\mesadrv.dll').VersionInfo.FileVersion
$warpVer = (Get-Item 'C:\Windows\System32\d3d10warp.dll').VersionInfo.FileVersion
Write-Output ("GL: MSOGL={0} | Mesa={1} | WARP={2}" -f $msogl, $mesaVer, $warpVer)
Write-Output ("WGC: GraphicsCaptureDLL={0} | WinMD={1} | CreateForWindowSupported={2}" -f (Test-Path 'C:\Windows\System32\GraphicsCapture.dll'), (Test-Path 'C:\Windows\System32\WinMetadata\Windows.Graphics.winmd'), ($build -ge 18362))

$ts = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server'
$rds = Get-WindowsFeature RDS-RD-Server
Write-Output ("RDS: SingleSessionPerUser={0} | RoleInstalled={1}" -f $ts.fSingleSessionPerUser, ($(if ($rds) { $rds.Installed } else { 'unknown' })))

$cfgDir = 'C:\ProgramData\NercarPortal'
if (Test-Path $cfgDir) {
    $files = Get-ChildItem $cfgDir -Filter 'stream-*.txt' | ForEach-Object { "{0}={1}" -f $_.Name, ((Get-Content $_.FullName -Raw).Trim()) }
    Write-Output ("PORTAL_CFG: {0}" -f ($files -join ' | '))
    Write-Output ("PORTAL_CFG_MESA_THREADS_PRESENT: {0}" -f (Test-Path (Join-Path $cfgDir 'stream-mesa-threads.txt')))
} else {
    Write-Output "PORTAL_CFG: directory missing"
}
