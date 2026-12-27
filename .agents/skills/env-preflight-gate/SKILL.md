---
name: env-preflight-gate
description: >-
  Run a 6-layer read-only environment pre-flight audit (hardware/VM/CPU ISA,
  OS build/licensing/RDS, real network bandwidth/RTT, active drivers/configs/dead
  code, staged startup/IO logs, and deployment truth source) before optimizing
  performance, choosing capture/codec paths, estimating multi-user concurrency,
  or troubleshooting remote streaming hosts. Do NOT use for small isolated code
  edits, UI styling, docs typos, or pure unit-test changes.
---

# Environment Pre-Flight Gate (L1-L6)

Prevent optimizing against assumed environments. Always verify real runtime
ceilings with read-only commands **before** writing tuning plans, estimating
capacity, or declaring a code path viable.

## Execution Rules

1. **No evidence, no claim.** Every fact about CPU flags, OS APIs, configs,
   network links, or concurrency limits must be tagged `[已验证]` (with command
   output/screenshot) or `[未核实]`.
2. **Never bulk-load `references/`.** Use the routing table below to open **only
   the 1-2 files** that match your current platform or symptom.
3. **Separate authority boundaries.** Always split findings into:
   - `[运维/云管卡点]` (requires hypervisor, OS upgrade, license, or hardware change)
   - `[代码/配置可直接改]` (can be fixed inside the repo or host configs immediately)

## 6-Layer Pre-Flight Checklist

1. **L1 Physical & Virtualization**: VM vs bare metal, CPU model/ISA (`host` vs
   `kvm64`), topology (`sockets x cores`), NUMA, RAM total & ballooning/dynamic
   allocation, disk placement (local vs NFS / free C: space), GPU presence, and
   whether the VM sits on a Compute node vs Controller node.
2. **L2 OS / API / Licensing**: exact OS Build + UBR, API build gates (e.g., WGC
   or Win32 feature flags), session mode/licensing (e.g., RDS + CALs vs 2-session
   admin cap), and VM/OS firewall rules.
3. **L3 Real Network Path**: separate internal LAN from actual user path (e.g.,
   VPN throughput/RTT/loss/MTU), verify whether bandwidth is dedicated or shared,
   and check for hidden duplicate streams (e.g., background RDP iframe).
4. **L4 Drivers, Runtime Config & Truth Source**: effective DLL/ICD versions,
   whether optional config files/env vars actually exist on the host (catch
   silent defaults), whether helper functions are actually wired or dead code,
   and which git branch/worktree/container mount is really live.
5. **L5 Startup & I/O Boundaries**: stage-by-stage cold-start timing, process
   `WorkingDirectory` (never accidentally on a network share), and high-frequency
   error/probe storms in logs.
6. **L6 Capacity & Action Split**: state bounded concurrency assumptions and
   separate infra-admin actions from immediate code actions.

## Required Output Table

Return this compact table before proposing edits or architecture changes:

| 层级 | 检查项 | 实测值 / 证据 | 状态 (`[已验证]`/`[未核实]`) | 卡点归属 (`运维`/`代码`/`无`) | 影响 |
| :--- | :--- | :--- | :--- | :--- | :--- |

## On-Demand Routing Table (Load Only Matching Files)

| 触发场景 / 平台 / 症状关键词 | 只读哪个文件或脚本 |
| :--- | :--- |
| Windows 主机核验、`17763`/`20348`、WGC 不可用、`IsProcessorFeaturePresent` 误报、RDS/CALs、`SendInput`/`HDESK`、`U:\` DLL 探测风暴、`MainWindowHandle`、`LP_NUM_THREADS` | [windows-host-checks.md](./references/windows-host-checks.md) |
| PVE / ArStor / KVM 虚机配置、`kvm64`、`Common KVM processor`、`host`、`Icelake-Server`、动态内存/气球回收、`Controller` 节点、`30 GB` 系统盘、`Cirrus`、`q35`/`OVMF`、`VirtIO SCSI single`、`NFS`、`QEMU Guest Agent` | [virtualization-cpu-pve-arstor.md](./references/virtualization-cpu-pve-arstor.md) |
| LAN vs VPN 带宽/RTT 差异、隐藏 Guacamole `iframe` 双倍推流、`OpenH264 skip_frames`、周期 IDR、`CABAC`、`playoutDelayHint`、`fill_from_bgra` 标量、死代码配额、容器非 bind mount | [streaming-network-checks.md](./references/streaming-network-checks.md) |
| 按症状/标签查历史踩坑索引（不确定的报错或跨层问题先查索引，只打开命中的条目） | [cases/INDEX.md](./references/cases/INDEX.md) |
| 在 Windows 目标机一键只读采集 L1/L2/L4 | [preflight_windows.ps1](./scripts/preflight_windows.ps1) |
| 在 Linux 宿主/目标机一键只读采集 L1/L2/L4 | [preflight_linux.sh](./scripts/preflight_linux.sh) |

## Scaling Convention (How to Add Future Lessons Without Bloat)

Keep startup context small as engineering experience grows to dozens or hundreds
of items:

1. **Keep hub skills few (target 3-6 project skills total).** Do NOT create a
   new top-level `.agents/skills/<one-bug>/` folder for every lesson — every
   skill's `name` + `description` is injected into every conversation.
2. **File growth rule inside a hub skill:**
   - **0-15 pitfalls per domain**: add a concise bullet/row to the matching
     `references/<domain>.md`.
   - **15+ pitfalls or long postmortems**: create `references/cases/YYYY-MM-DD-<slug>.md`
     with a single-line entry (`ID | tags | 触发症状 | 目标文件#锚点`) in
     `references/cases/INDEX.md`. Agents grep or read only `INDEX.md` first,
     then open 1-2 matching case files.
3. **New unrelated domain** (e.g., MySQL/Docker deploy, frontend VTK, auth/ACL):
   create one new hub skill under `.agents/skills/` with strict
   `Use when ... / Do NOT use when ...` frontmatter.
4. **Cross-project promotion**: keep repo-specific facts in workspace
   `.agents/skills/`; copy only generic, sanitized skills to global
   `~/.gemini/config/skills/` when needed across other repositories.
5. **Security hygiene**: never write real passwords, tokens, private IPs, or VM
   UUIDs into committed skills or reference files.
