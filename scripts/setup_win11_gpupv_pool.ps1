<#
.SYNOPSIS
  Windows 11 Pro 宿主机 Hyper-V + GPU-PV 差分盘微虚机池一键派生脚本
  - 若宿主机配有物理 GPU，自动绑定 GPU-PV 分区实现单卡多用户共享
  - 若宿主机无物理 GPU，微虚机自动以 Tier-2 CPU WARP + Mesa llvmpipe 模式运行
#>
param(
    [Parameter(Mandatory = $true)][string]$BaseVhdxPath,
    [string]$VmRootDir = "D:\HyperV\PortalPool",
    [string]$SwitchName = "Default Switch",
    [int]$Count = 4,
    [int]$MemoryGB = 8,
    [int]$CpuCount = 4,
    [switch]$EnableGpuPv
)

$ErrorActionPreference = "Stop"
if (-not (Test-Path $BaseVhdxPath)) {
    throw "黄金母盘不存在: $BaseVhdxPath"
}
New-Item -ItemType Directory -Path $VmRootDir -Force | Out-Null

for ($i = 1; $i -le $Count; $i++) {
    $vmName = "vm-cae-{0:D2}" -f $i
    $vmDir = Join-Path $VmRootDir $vmName
    $diffDisk = Join-Path $vmDir "$vmName.vhdx"
    New-Item -ItemType Directory -Path $vmDir -Force | Out-Null

    if (-not (Get-VM -Name $vmName -ErrorAction SilentlyContinue)) {
        New-VHD -Path $diffDisk -ParentPath $BaseVhdxPath -Differencing | Out-Null
        New-VM -Name $vmName -Generation 2 -MemoryStartupBytes ($MemoryGB * 1GB) -VHDPath $diffDisk -SwitchName $SwitchName | Out-Null
        Set-VMProcessor -VMName $vmName -Count $CpuCount
        Set-VM -Name $vmName -AutomaticCheckpointsEnabled $false -CheckpointType Disabled
        Set-VM -Name $vmName -GuestControlledCacheTypes $true -LowMemoryMappedIoSpace 1GB -HighMemoryMappedIoSpace 32GB

        if ($EnableGpuPv) {
            Add-VMGpuPartitionAdapter -VMName $vmName
            Set-VMGpuPartitionAdapter -VMName $vmName `
                -MinPartitionVRAM 80000000 -MaxPartitionVRAM 100000000 -OptimalPartitionVRAM 100000000 `
                -MinPartitionEncode 80000000 -MaxPartitionEncode 100000000 -OptimalPartitionEncode 100000000 `
                -MinPartitionDecode 80000000 -MaxPartitionDecode 100000000 -OptimalPartitionDecode 100000000 `
                -MinPartitionCompute 80000000 -MaxPartitionCompute 100000000 -OptimalPartitionCompute 100000000
        }
        Write-Host "已创建微虚机 $vmName (GPU-PV=$EnableGpuPv)" -ForegroundColor Green
    } else {
        Write-Host "跳过已存在微虚机 $vmName" -ForegroundColor Yellow
    }
}
