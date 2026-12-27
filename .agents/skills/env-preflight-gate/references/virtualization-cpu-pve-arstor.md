# Virtualization / CPU / PVE / ArStor Pre-Flight Checks (L1)

Open this file when inspecting VM settings on KVM, Proxmox VE (PVE), or ArStor-style cloud portals.

## 1. CPU Model & Instruction Set (`kvm64` Trap)

- **Symptom**: Windows guest reports `Common KVM processor` + `Intel64 Family 15 Model 6 Stepping 1` (`~MHz 2394`), exposing only `SSE2/SSE3` even when sibling Linux VMs on the same cluster expose `AVX2 / FMA / AVX-512`.
- **Impact**: Mesa `llvmpipe` LLVM JIT, `d3d10warp.dll`, `OpenH264` NASM ASM, and `x264` all drop to narrow 128-bit SSE2 paths.
- **Fix priority**:
  1. Single host / homogeneous cluster: **`host`** (`host-passthrough`).
  2. Mixed-generation cluster needing live migration: newest shared Intel server model (highest -> lowest):
     `Icelake-Server-noTSX` -> `Cascadelake-Server-noTSX` -> `Skylake-Server-noTSX-IBRS` -> `Haswell-noTSX` (minimum for `AVX2 + FMA`).
- **Apply rule**: changing CPU model requires a **cold Stop -> Start**, NOT an in-guest OS reboot. Verify in PVE host shell: `qm config <VMID> | grep -E '^(cpu|cores|sockets):'`.
- **Topology**: prefer `1 socket x N cores` (or `2 sockets x N/2 cores` on dual-socket NUMA hosts), never `N sockets x 1 core`.

## 2. Cloud / PVE VM Checklist

| Setting | Bad Default Seen in Practice | Recommended |
| :--- | :--- | :--- |
| CPU instruction set / type | `系统默认` (`kvm64`) | `host` (or newest shared `-noTSX` model) |
| Host placement | **`Controller-*` control node** | Migrate to **`Compute-*`** node |
| Memory allocation / balloon | `动态分配` + `内存回收: 已启用` (`Ballooning`) | Static/fixed RAM, disable balloon/reclaim |
| System disk size (`C:`) | **`30 GB`** (Server 2022 hits ~65% day 1) | At least **`100 GB`** |
| Disk placement | OS disk on shared `NFS` linked clone | Put apps/workdir/temp on local `vmDiskLocal` disk |
| Disk controller | Legacy IDE / LSI | `VirtIO SCSI single` + `iothread=1` (keep if already set) |
| Machine / BIOS | Switching live OS between `i440fx` and `q35` | New Win11/2022 VMs: `q35` + `OVMF`; existing VMs: **do not flip** |
| Display adapter | `Cirrus` (tiny VRAM, slow 2D console) | Snapshot first; `default`/`VGA`/`QXL` helps console only (not Mesa 3D) |
| `QEMU Guest Agent` | Asking whether to disable | **Keep enabled (`VirtIO`)**; leave `guest-trim` unchecked unless needed |
| `net0` `firewall=1` | Unexplained UDP/WinRM blocks | Remember to check PVE VM firewall rules if WebRTC/WinRM times out |
| CPU shares / NUMA | `中` / off on 32 vCPU | Raise shares under contention; enable NUMA on 16-32+ vCPU dual-socket hosts |

## 3. Do-Not-Touch Guardrails (Before Admin Changes)

Always take a VM snapshot first, and do **NOT** change on an existing production Windows VM:
- Firmware / chipset (`Legacy/i440FX` <-> `UEFI/q35`).
- Boot disk controller without verifying `viostor` driver is installed.
- NIC MAC, SMBIOS UUID, or disk serials (breaks Windows activation and node-locked CAE licenses).
