# Pre-Flight Case Index

Agents: read or `grep` **only this index** first, then open the 1-2 matching reference sections or case files. Never load all case files at once.

Format: `ID | tags | 触发症状 / 现象 | 去哪看`

| ID | Tags | Trigger Symptom | Target |
| :--- | :--- | :--- | :--- |
| `PF-001` | `windows` `wgc` `os-build` | Server 2019 上有 `GraphicsCapture.dll` 但 `CreateForWindow` / `IsCursorCaptureEnabled` 失败 | [windows-host-checks.md](../windows-host-checks.md#1-os-build-vs-windowsgraphicscapture-wgc-matrix) |
| `PF-002` | `windows` `cpuid` `17763` | `IsProcessorFeaturePresent(39/40/41)` 在 Server 2019 上误报 `False` | [windows-host-checks.md](../windows-host-checks.md#2-cpuid--instruction-set-detection-trap-on-build-17763) |
| `PF-003` | `kvm` `pve` `arstor` `cpu` | 虚机显示 `Common KVM processor` / `Family 15 Model 6`，只露出 SSE2/SSE3 | [virtualization-cpu-pve-arstor.md](../virtualization-cpu-pve-arstor.md#1-cpu-model--instruction-set-kvm64-trap) |
| `PF-004` | `pve` `arstor` `vm` `disk` | Server 2022 放在 `Controller` 节点、`30 GB` C 盘爆盘、`动态分配 + 内存回收`、`Cirrus` | [virtualization-cpu-pve-arstor.md](../virtualization-cpu-pve-arstor.md#2-cloud--pve-vm-checklist) |
| `PF-005` | `windows` `rds` `multi-user` | 误以为 `CreateDesktopW (HDESK)` 可单会话隔离多用户键鼠 | [windows-host-checks.md](../windows-host-checks.md#3-multi-user-isolation--input-constraints) |
| `PF-006` | `windows` `startup` `rdpdr` `dll` | `guacd` 日志出现海量 `U:\*.dll` 失败探测，或启动器 `child_started -> worker_started` 卡 ~`33 s` | [windows-host-checks.md](../windows-host-checks.md#4-runtime-defaults-drivers--startup-io-traps) |
| `PF-007` | `windows` `mesa` `threads` | 缺 `stream-mesa-threads.txt` 导致 `LP_NUM_THREADS` 默认拉满 `30` 核、`compute_mesa_thread_quota` 是死代码 | [windows-host-checks.md](../windows-host-checks.md#4-runtime-defaults-drivers--startup-io-traps) |
| `PF-008` | `network` `vpn` `iframe` `webrtc` | 内网 4 Gbps 但用户卡在 ~10 Mbps/24 ms、隐藏 Guacamole iframe 双倍推流、`playoutDelayHint=0` | [streaming-network-checks.md](../streaming-network-checks.md#1-network-path-vs-lab-lan-l3) |
| `PF-009` | `codec` `openh264` `simd` | `skip_frames=true` 丢掉 40%+ 动作帧、定时强插 IDR、`fill_from_bgra` 纯标量未吃 SIMD | [streaming-network-checks.md](../streaming-network-checks.md#2-software-encoder--capture-hot-path-checks-l4) |
| `PF-010` | `deploy` `truth-source` `docker` | 修改了非线上 worktree、容器 `/app/frontend/` 非 bind mount、测试脚本非真 pytest | [streaming-network-checks.md](../streaming-network-checks.md#3-source-of-truth--deployment-hygiene-l4) |

## Adding a New Case

When a new postmortem exceeds 1-2 bullets, create `YYYY-MM-DD-<slug>.md` in this folder and append one row above with concise searchable tags (`windows`/`linux`/`pve`/`arstor`/`kvm`/`network`/`codec`/`deploy`/`startup`/`db`).
