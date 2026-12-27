<#
.SYNOPSIS
  Windows Server 2022/2025 WebRTC 3D 流化节点初始化脚本
  - 检测物理 GPU / 纯 CPU 模式
  - 为纯 CPU 节点配置 Mesa3D llvmpipe 路径
  - 配置用户空间 SMB 3.1.1 -> Z:\ 映射与 RDSH GPU 硬件加速组策略
  - 运行 portal-stream-agent.exe 硬件自检，交互式 worker 由 RemoteApp Launcher 启动
#>
param(
    [string]$PortalWsUrl = "ws://127.0.0.1:8000",
    [string]$AgentId = $env:COMPUTERNAME,
    [string]$AgentToken = "nercar-stream-agent-dev-token",
    [string]$AgentBinary = "C:\PortalStreamAgent\portal-stream-agent.exe",
    [string]$MesaDir = "C:\PortalStreamAgent\mesa",
    [switch]$InstallService
)

$ErrorActionPreference = "Stop"

if ($InstallService) {
    throw 'Use scripts/windows/install-portal-stream-runtime.ps1 and install-portal-freecad-launcher.ps1. The stream worker requires the application interactive session.'
}

Write-Host "[1/3] 执行节点 GPU / CPU 硬件自检 (--probe-only)..." -ForegroundColor Cyan
if (-not (Test-Path $AgentBinary)) {
    throw "未找到流化程序: $AgentBinary"
}
$probeArgs = @("--probe-only")
if (Test-Path $MesaDir) { $probeArgs += @("--mesa-dir", $MesaDir) }
& $AgentBinary @probeArgs

if ($LASTEXITCODE -ne 0) { throw "Stream agent probe failed with exit code $LASTEXITCODE" }
Write-Host "[2/3] 检查 RDSH 硬件图形适配器策略..." -ForegroundColor Cyan
$rdpPolicyPath = "HKLM:\SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services"
if (-not (Test-Path $rdpPolicyPath)) {
    New-Item -Path $rdpPolicyPath -Force | Out-Null
}
Set-ItemProperty -Path $rdpPolicyPath -Name "bEnumerateHWBeforeSW" -Type DWord -Value 1
Set-ItemProperty -Path $rdpPolicyPath -Name "fEnableVirtualizedGraphics" -Type DWord -Value 1

Write-Host "[3/3] Probe completed. Deploy the runtime and RemoteApp Launcher with scripts/windows installers."
