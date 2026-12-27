# Windows Host Pre-Flight Checks (L1/L2/L4/L5)

Open this file only when auditing a Windows Server capture/streaming host.

## 1. OS Build vs `Windows.Graphics.Capture` (WGC) Matrix

Do not assume WGC works just because `GraphicsCapture.dll` or `Windows.Graphics.winmd` exists on disk.

| WGC API / Feature | Min OS Build | Windows Version | Server 2019 (`17763`) |
| :--- | :---: | :--- | :---: |
| `Direct3D11CaptureFramePool.CreateFreeThreaded` | `17763` | Win10 1809 / Server 2019 | Yes |
| `IGraphicsCaptureItemInterop::CreateForWindow` | `18362` | Win10 1903 | **No** (silent window capture blocked) |
| `IsCursorCaptureEnabled` | `19041` | Win10 2004 | **No** |
| `IsBorderRequired` | `20348` | Win10 21H1 / Server 2022 | **No** |
| `MinUpdateInterval` | `26100` | Win11 24H2 / Server 2025 | **No** |

- **Trap**: Even on Server 2022+ where WGC works, pure-CPU hosts still pay software rendering + CPU H.264 encode costs; WGC alone does not add hardware encoding.

## 2. CPUID / Instruction Set Detection Trap on Build `17763`

- **Trap**: `IsProcessorFeaturePresent(39/40/41)` (`AVX` / `AVX2` / `AVX512F`) requires **Build `19041+`** (Server 2022 `20348` works; Server 2019 `17763` returns `FALSE` even if the CPU actually supports them).
- **Check on `17763`**:
  1. Check `HKLM\HARDWARE\DESCRIPTION\System\CentralProcessor\0` (`ProcessorNameString`, `Identifier`). `Common KVM processor` + `Intel64 Family 15 Model 6 Stepping 1` indicates QEMU default `kvm64`.
  2. Check OS-enabled extended state via `GetEnabledXStateFeatures()` (`0x4` = AVX, `0xE0` = AVX-512), or run Sysinternals `coreinfo.exe -f` for exact `AVX2` / `FMA` / `SSE4.2` bits.

## 3. Multi-User Isolation & Input Constraints

- **Verify RDS role & CALs first**: non-RDS Server 2019/2022 (`fSingleSessionPerUser=1`) enforces a 2-session admin cap.
- **Do NOT propose `CreateDesktopW (HDESK)`** for multi-user input isolation: `SendInput` / `GetForegroundWindow` / `GetCursorPos` target only the active input desktop, and users inside one session share `HKCU`, `%APPDATA%`, `%TEMP%`, and mapped drive `U:\`.
- True Windows isolation requires **1 user = 1 RDS session** (with CALs), or offloading Linux-native open-source apps to Linux containers.

## 4. Runtime Defaults, Drivers & Startup I/O Traps

- **Graphics ICD**: verify active `HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion\OpenGLDrivers\MSOGL` (`mesadrv.dll` version vs `d3d10warp.dll` version). Re-benchmark both after unlocking `AVX2/AVX-512`.
- **`LP_NUM_THREADS` runaway trap**: check whether `stream-mesa-threads.txt` actually exists in `C:\ProgramData\NercarPortal\`. If missing, launchers can default to `ProcessorCount - 2` (e.g., `30` threads per user), causing severe multi-user thrashing.
- **Working directory trap**: never set a CAE process's `WorkingDirectory` to mapped network drive `U:\` (RDPDR). Windows loader will probe `U:\` for missing DLLs (observed `29,803` failed probes flooding `guacd` logs). Keep `WorkingDirectory` local and pass `U:\` only as the file-dialog default directory.
- **Launcher wait trap**: inspect launcher timestamps (`child_started` -> `worker_started`). Waiting for a wrapper launcher's own `MainWindowHandle` (which stays `0`) wastes ~`33 s`.
- **WinRM PowerShell quoting**: prefer running short encoded scripts or `.ps1` files via `preflight_windows.ps1` rather than complex inline `cmd /c powershell` strings (avoids `%` / quote mangling and command-line length errors).
