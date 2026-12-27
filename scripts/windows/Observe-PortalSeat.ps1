# Run only from a trusted host supervisor outside the disposable RDS session.
# Emit two JSON lines to its private pipe; never write to the user's drive.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][Guid]$Lease,
    [Parameter(Mandatory)][int]$TargetPid,
    [Parameter(Mandatory)][string]$OwnerSid,
    [Parameter(Mandatory)][string]$ExpectedPath,
    [Parameter(Mandatory)][long]$CreatedUtcTicks,
    [ValidateRange(1, 86400)][int]$TimeoutSeconds = 300
)
$ErrorActionPreference = 'Stop'
if ($Lease -eq [Guid]::Empty -or $TargetPid -le 0 -or $OwnerSid -notmatch '^S-1-5-21-\d+-\d+-\d+-\d+$') {
    throw 'Invalid host scope'
}
if (-not ('PortalSeatWitness' -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
using System.ComponentModel;
public static class PortalSeatWitness {
    [StructLayout(LayoutKind.Sequential)]
    struct Entry { public int id; public IntPtr station; public int state; }
    [DllImport("Wtsapi32.dll", EntryPoint="WTSEnumerateSessionsW", SetLastError=true)]
    static extern bool Enumerate(IntPtr server, int reserved, int version, out IntPtr list, out int count);
    [DllImport("Wtsapi32.dll")]
    static extern void WTSFreeMemory(IntPtr pointer);
    public static bool Present(int id) {
        IntPtr list; int count;
        if (!Enumerate(IntPtr.Zero, 0, 1, out list, out count)) throw new Win32Exception();
        try {
            if (count <= 0 || list == IntPtr.Zero) throw new InvalidOperationException("Incomplete WTS snapshot");
            int size = Marshal.SizeOf(typeof(Entry));
            for (int i = 0; i < count; i++) {
                Entry row = (Entry)Marshal.PtrToStructure(IntPtr.Add(list, checked(i * size)), typeof(Entry));
                if (row.id == id) return true; // includes disconnected sessions
            }
            return false;
        } finally { WTSFreeMemory(list); }
    }
}
"@
}
$target = Get-CimInstance Win32_Process -Filter "ProcessId=$TargetPid"
$session = [int]$target.SessionId
if (!$target -or $session -le 0 -or $session -eq (Get-Process -Id $PID).SessionId -or
    !$target.CreationDate -or $target.CreationDate.ToUniversalTime().Ticks -ne $CreatedUtcTicks -or
    !$target.ExecutablePath -or $target.ExecutablePath -ne $ExpectedPath -or
    (Invoke-CimMethod -InputObject $target -MethodName GetOwnerSid).Sid -ne $OwnerSid -or
    ![PortalSeatWitness]::Present($session)) { throw 'Host identity mismatch' }
$proof = [ordered]@{
    session_id = $Lease.ToString('D'); target_pid = $TargetPid; owner_sid = $OwnerSid
    host = $env:COMPUTERNAME; login_instance = "$session/$($target.CreationDate.ToUniversalTime().Ticks)"
    at = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0; bound = $true
}
$proof | ConvertTo-Json -Compress
$clock = [Diagnostics.Stopwatch]::StartNew()
while ($clock.Elapsed.TotalSeconds -lt $TimeoutSeconds) {
    Start-Sleep -Milliseconds 500
    if ([PortalSeatWitness]::Present($session)) { continue }
    $all = @(Get-CimInstance Win32_Process -Property ProcessId,SessionId)
    if (!$all.Count -or @($all | Where-Object { $_.SessionId -eq $session }).Count) { continue }
    if ([PortalSeatWitness]::Present($session)) { continue }
    $proof.at = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
    $proof['processes_empty'] = $true
    $proof['rds_absent'] = $true
    $proof | ConvertTo-Json -Compress
    return
}
throw 'No confirmed RDS departure; retain lease'
