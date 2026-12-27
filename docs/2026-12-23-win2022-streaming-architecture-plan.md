# Windows Server 2022 分支架构设计与演进规划（保底 Server 2019）

> 日期：2026-12-23
> 分支：`feat/win2022-streaming`（当前切出基点：`feat/webrtc-3d-streaming` @ `596fd35`）
> 目标验证机：`10.0.3.31`（主机名 `PSD`，PVE VM 165 `Xuguozhu01`，Windows Server 2022 Standard 21H2 `Build 20348.4052`）
> 保底生产基线：`10.0.9.108`（Windows Server 2019 Standard `Build 17763.9245`）+ `1d8d` 工作树 `v9`（`DB8B443F2087`）

---

## 1. 分支隔离与真源对齐策略（先保底，绝不回归）

经 L4 真源核验，当前仓库存在**两份互补但尚未合并的代码树**，直接从任一边单向开发都会丢功能：

| 代码树 / 分支 | 当前状态 | 独有资产 | 角色定位 |
| :--- | :--- | :--- | :--- |
| `C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app`（`codex/rgb-portal-preflight-1215` + 67 dirty） | 现网 `.108` `v9`（`DB8B443F2087`）真实来源 | `webrtc_session.rs`（`96 KB`，**已实现** `screen_codec_config`/`stream_profile`/`periodic_idr_enabled`）、`capture.rs`（`ReusableYuvBuffer` 4 线程）、`capabilities.rs`（`is_basic_render_driver` 修复）、`rgb_temporal.rs`/`rgb_motion.rs`/`rgb_delivery.rs`/`present_lab.rs`/`surface_guard.rs`、`stream-recovery.js`（**已实现** `cachedDecodingInfo`/`createJitterBufferController`/`createPresentationWatchdog`）、`stream-hybrid.js` | **Server 2019 生产保底树（冻结，不做破坏性修改）** |
| `feat/webrtc-3d-streaming` @ `596fd35` | 主仓提交快照 | `os_tuning.rs`（1 ms 定时器/线程优先级/EcoQoS RAII）、`portal_tile.rs`（`64×64` 无损增量瓦片引擎）、`live_bench.rs`（ABBA 基准套件）、`.agents/skills/env-preflight-gate/` | 主仓历史基点（保留不动） |
| **`feat/win2022-streaming`**（本次新建） | 自 `596fd35` 切出（`password.txt` 未暂存且不提交） | 承载 Server 2022 适配规划与后续增量合入 | **Server 2022 研发主分支** |

### 保底契约（Dual-OS 运行时能力分派，而非永久双分叉）

1. **不动 `.108` 与 `1d8d`**：Server 2019 线上 `v9` 基线（`ElmerGUI 27.36 FPS` / `FreeCAD d_bear 36.34 FPS` / `0% 丢包`）随时可回切。
2. **一份二进制，按 OS Build + CPUID 运行时自动选路**：
   - `Build >= 20348`（Server 2022）且启用 `wgc-window`：允许进入 **WGC 窗口采集路径**（支持无黄框 `IsBorderRequired=false` 与 `IsCursorCaptureEnabled=false`），失败即自动降级到 `GDI`。
   - `Build < 18362`（Server 2019 `17763`）：自动锁定 **`WindowDc / PrintWindow` 混合采集路径**（沿用 `v9` 保底逻辑）。
   - `is_x86_feature_detected!("avx2")`：自动走 **`AVX2` SIMD `BGRA→I420`**（否则回退 `SSE2`/标量）。
   - 门户侧继续保留 `allow_guac_fallback=1`、`stream_engine` 单应用灰度与 **Guacamole RDP 兜底**。
3. **Phase 0 必做对齐**：在写任何 Server 2022 新代码前，先把 `1d8d` `v9` 运行时模块与 `596fd35` 的 `os_tuning.rs` / `portal_tile.rs` / `live_bench.rs` 干净合入 `feat/win2022-streaming`，消除两树分叉；**严禁**跳过对齐直接基于 `596fd35` 覆盖部署。

---

## 2. 环境 Pre-Flight Gate（L1–L6 实测对照）

以下全部来自 `2026-12-23` 对 `10.0.3.31` 的只读 WinRM 实测（`.108` 为既有多轮实测基线）：

| 层级 | 检查项 | `10.0.3.31`（Server 2022 目标机） | `10.0.9.108`（Server 2019 保底机） | 状态 | 卡点归属 | 对方案的实质影响 |
| :--- | :--- | :--- | :--- | :---: | :---: | :--- |
| L1 | 虚拟化 / 机型 | PVE `QEMU Q35 + ICH9`、`OVMF (UEFI)`、`VirtIO SCSI/Net`、`QEMU-GA Running` | ArStor `i440FX`、`Legacy`、`Cirrus` | `[已验证]` | 无 | `.31` 虚拟化底座明显更现代，**无需迁机或改 UEFI** |
| L1 | CPU / 指令集 | `Xeon E5-2640 v4 @ 2.40GHz`（Broadwell-EP，`Family 6 Model 79`），**`1×12` 核**，**`AVX/AVX2=True`，`AVX512F=False`**（`XSTATE 0x7`，`FeatureSet 0x311B3DFF`） | `Common KVM processor`（`kvm64`），`1×32` 核，**仅 SSE2/SSE3** | `[已验证]` | 无（.108 属运维） | `.31` 终于解锁 **AVX2/FMA**，但**总核数只有 `.108` 的 37.5%（12 vs 32）**，单核宽向量更强、并发槽位更少 |
| L1 | 内存 / 气球回收 | **`41.99 GB`**（空闲 `30.94 GB`），但 **`BalloonService Running/Automatic`** | `32 GB`（动态分配 + 内存回收已启用） | `[已验证]` | **运维** | 内存比 `.108` 宽裕 `10 GB`；须在 PVE 关气球回收防宿主机压测时回收内存 |
| L1 | 磁盘空间 / 放置 | **`C:`（`NFS_N1` 链接克隆）仅剩 `7.2 / 99.9 GB`**（含 `Windows.old` 与 `pagefile.sys 6400 MB`）；**`D:`（`vmDiskLocal`）剩 `504.6 / 700 GB`** | `C: 100 GB` + `D: 2 TB`（ArStor） | `[已验证]` | **运维 + 代码** | **`C:` 濒危且 NFS 极慢**（递归扫描 120 s 超时）。所有推流组件、Mesa、工作目录、缓存、日志**强制落 `D:\`** |
| L1 | GPU / 显示器 | `Microsoft Basic Display Adapter` / `Remote Display Adapter`（`VRAM=0MB`），`Microsoft Basic Render Driver` | `Cirrus`，无 GPU | `[已验证]` | 无（纯 CPU） | 仍为纯 CPU 节点；无 NVENC/QSV/AMF |
| L1 | 电源策略 / 嵌套虚拟化 | **`Balanced` 平衡模式**；已装 `Hyper-V` 角色与 `vEthernet` 交换机（`Virt=False`，无运行中 VM） | — | `[已验证]` | **运维** | 建议切**高性能**电源计划；确认 `Hyper-V` 虚机交换机是否仍需保留 |
| L2 | OS Build / WGC | `Server 2022 Standard 21H2`，**`Build 20348.4052`**；`CreateForWindow(18362)=True`、`Cursor(19041)=True`、`IsBorderRequired(20348)=True`、`MinUpdateInterval(26100)=False`；`GraphicsCapture.dll=True`、`WinMD=True` | `Server 2019 17763.9245`，WGC 静默窗口抓屏**不可用** | `[已验证]` | 无 | **首次具备完整窗口级 WGC（含去黄框 API）**；但无 `MinUpdateInterval(26100)`，仍需自行节流防空转 |
| L2 | RDP / RDS 授权 | **`RDP Port=7301`**（非 `3389`），`SingleSess=1`，**未装 `RDS-RD-Server` 角色**，存在 **`C:\Program Files\RDP Wrapper`（`RDPWrap-v1.6.2`）**，当前 `UstbNercar`（ID 2）在线 | 非 RDS，2 会话管理员上限 | `[已验证]` | **运维 / 合规** | 正式多用户生产**必须改用合规 `RDS-RD-Server` + CAL**，不可依赖 RDP Wrapper |
| L2 | 防火墙 / 常驻软件 | `Domain=True`，`Private/Public=False`；监听 `80/443/5985/7301`；常驻 **`HipsDaemon`（火绒 `295 MB`）**、`MySQL80`（`380 MB`）、`Myrtille.Services`（`81 MB`）、`ToDesk`（`76 MB`） | — | `[已验证]` | **运维** | 须把 `D:\PortalRtcApps` 等加入火绒白名单；核实 `Myrtille`/现有 `nginx`（`80/443`）是否与门户端口冲突 |
| L3 | 网络路径 | `.31 ↔ .93` ping **`0–1 ms`**（`TCP 8880/22 OPEN`）；`.31 ↔ .108` ping **`0–2 ms`**；本机 PC → `.31` ping `24–29 ms`（均值 `25 ms`） | `.108 ↔ .93` `4,026.99 Mbps / 0.47 ms`；VPN `10.58 Mbps / 24 ms` | `[已验证]` | 无 | 同内网 `< 2 ms` 直连门户 `.93`；用户端仍是约 `25 ms` VPN 路径 |
| L3 | LAN 实测吞吐 & VPN 独享性 | `.31 ↔ .93` 吞吐待测；VPN 是否多人共享待测 | VPN `10.58 Mbps` 是否共享待测 | `[未核实]` | **运维/测试** | Phase 1 首轮用 `iperf`/HTTP 与双用户压测补齐 |
| L4 | 图形/编码运行库 | **`MSOGL` 为空（未装 Mesa）**；`WARP = 10.0.20348.3451`；`mfh264enc.dll=True`；`VC++ 2015–2022` 已装；**无 Rust/NASM** | `mesadrv.dll`（Mesa `26.1.3.0`）全局 ICD；`d3d10warp.dll` `17763.9020` | `[已验证]` | 代码 | 需在开发机交叉/本地编译后部署到 `D:\PortalRtcApps\`；Mesa 用**进程级便携 DLL** 做 ABBA，先不改全局 `MSOGL` |
| L4 | CAE 软件栈 | `D:\Program Files\ANSYS Inc\v211`、`COMSOL\COMSOL60`、`Autodesk\AutoCAD 2025`；**未发现 FreeCAD / ElmerGUI / ANSYS v222** | `FreeCAD` / `ElmerGUI` / `Fluent 2022 R2` / `lsrun` | `[已验证]` | **运维/部署** | 横向对比 `.108` 基线前，先确认是否将 `FreeCAD`/`ElmerGUI` 部署至 `.31` 的 `D:\`（同时可扩测 **`COMSOL 6.0` / `ANSYS v211` / `AutoCAD 2025`** 通用性） |
| L4 | `wgc.rs` 接线状态 | `wgc.rs` **仅接入 `rgb_channel.rs:361`**（`wgc-window` feature），**未接入 `webrtc_session.rs` 视频流**，且**未调用 `SetIsBorderRequired(false)`** | 走 GDI `WindowDc / PrintWindow` | `[已验证]` | 代码 | Server 2022 必须把 WGC 提升为统一采集层并补 `IsBorderRequired=false` |
| L5 | `stream-mesa-threads.txt` 与启动链路 | `C:\ProgramData\NercarPortal\` 尚不存在；`LP_NUM_THREADS` 未设置 | 缺失，默认 `30` 线程；`MainWindowHandle` 空等 `33 s`；`U:\` `29,803` 次 DLL 探测 | `[已验证]` | 代码 | `.31` 上线首日即按 `12C` 写好配额，根除 `U:\` 工作目录与空等循环 |

---

## 3. Windows Server 2022 高效目标架构

```mermaid
flowchart LR
    subgraph OS["运行时能力分派（同一份二进制）"]
        Detect["OS Build + CPUID + GPU 探测"]
    end

    subgraph S2022["Server 2022 主路径 (Build >= 20348, AVX2)"]
        WGC["统一 WGC 窗口采集 (IsCursor=false, IsBorder=false)"]
        SIMD["AVX2 SIMD BGRA→I420 + 常驻线程池"]
        ENC22["OpenH264 AVX2 / A/B libx264.dll (CABAC, 无周期IDR)"]
        GL22["便携 Mesa AVX2 vs WARP 20348 (ABBA 择优)"]
        TILE["64×64 增量无损瓦片 (portal_tile.rs)"]
    end

    subgraph S2019["Server 2019 保底路径 (Build 17763, SSE2)"]
        GDI["WindowDc / PrintWindow 自动探测混合采集"]
        SSE["SSE2/标量 I420 + v9 既有参数"]
    end

    subgraph Fall["最终兜底"]
        RDP["Guacamole RDP (allow_guac_fallback=1)"]
    end

    Detect -->|"Build >= 20348"| GL22 --> WGC
    WGC -->|"动态视频"| SIMD --> ENC22
    WGC -->|"静止/框选/高精"| TILE
    Detect -->|"Build < 18362 或 WGC 失败"| GDI --> SSE --> ENC22
    ENC22 -->|"不可恢复故障"| RDP
```

### 六大核心设计决策（紧贴 `10.0.3.31` 实情）

#### 3.1 统一 `CaptureBackend` + 完整 WGC（Build `20348` 专属红利）
- 将 [wgc.rs](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/stream-agent/src/wgc.rs) 从仅服务 `rgb_channel.rs` 抽成通用 `CaptureBackend`（`Wgc` / `GdiHybrid`），同时供给 **H.264 视频路径**与 **RGB 增量路径**。
- **严守 RemoteApp 窗口隔离**：只允许 `IGraphicsCaptureItemInterop::CreateForWindow(hwnd)`，绝不使用 `DXGI` 全桌面抓屏。
- **补齐 `IsBorderRequired=false`**（Build `20348+` 运行时探测）：调用前先尝试 `GraphicsCaptureAccess::RequestAccessAsync(Borderless)`（非打包 Win32 进程在 headless 会话下的实际授权行为需真机验证 `[未核实]`），若被拒则静默保留默认边框不崩溃。
- **保留 `FrameArrived` 事件驱动 + `pacing` 节流**：因 Server 2022 无 `MinUpdateInterval(26100)`，靠 `sync_channel(1)` 合并通知 + `max_fps` 令牌防 DWM 推送风暴；窗口静止即零拷贝、零编码 CPU 占用。
- **自动回退**：任何 `CreateForWindow` / `WARP` 设备丢失 / 窗口尺寸瞬变超时，无缝降级回 `WindowDc / PrintWindow`（复用 `v9` 保底逻辑）。

> **诚实边界提醒**：WGC 解决的是**低开销、无黑框、无遮挡伪影的窗口帧获取**，它本身**不提供硬件编码**。在无 GPU 的 `.31` 上，真正的算力大头仍在 **软件 3D 光栅化 + 色彩转换 + H.264 软编码**。

#### 3.2 真正吃满 `E5-2640 v4` 的 `AVX2` 管线
1. **`BGRA→I420` 向量化 + 常驻线程池**：
   - 现有 `1d8d` `capture.rs:21-116` `ReusableYuvBuffer::fill_from_bgra()` 是**纯标量 Rust 循环 + 每帧 `std::thread::scope` 现建 4 个 OS 线程**——即使开了 `AVX2`，它也不会自动变快！
   - 方案：增加运行时 `is_x86_feature_detected!("avx2")` 分派的 **256-bit AVX2 BT.601 核**（`SSE2` / 标量保底）+ **每会话常驻 worker 线程池**（消除每帧线程创建/回收抖动），并在 WGC `staging` 映射后**直接按 RowPitch 零多余拷贝转换**。
2. **编码器三方 ABBA 实测（`E5-2640 v4` AVX2）**：
   - 候选 A：`OpenH264 0.9.10`（已内置 NASM `X86_ASM` 运行时 CPUID `AVX2` 调度；复用 `1d8d` 已写好的 `screen_codec_config()` + `stream_profile` `Main/High CABAC` + 去周期 `IDR` + 补齐 `wels_set_bitrate` 调整顺序）。
   - 候选 B：动态加载 `libx264.dll`（`ultrafast` / `zerolatency` / `vbv-bufsize=kbps/2` / `keyint=infinite`，`TailRemote` `tr_encoder_sw.c:220-278` 思路；需注意 `x264` 第三方 GPL 授权边界，优先做性能基准对标）。
   - 候选 C：`Windows Media Foundation` 软件 `mfh264enc.dll`（系统自带，仅作低优先级对照基线，通常延迟/码控不如前两者）。
   - 同步补齐 **P1-1 包级准入控制**（参考 `tailrtc_send.c:81-170` `need_pkts <= free_slots`，避免 IDR 突发塞爆发送队列）及 `portal_tile.rs`（`64×64` 无损增量瓦片）对接。
3. **软件 3D 渲染后端 ABBA：`WARP 20348` vs 便携 `Mesa AVX2`**：
   - Server 2022 的 `d3d10warp.dll`（`10.0.20348.3451`）比 Server 2019 新一大代，天然走 `AVX2`；先**不**写全局 `MSOGL`。
   - 对每个应用做 `WARP`（如支持 ANGLE/DX）vs **进程级便携 `Mesa llvmpipe`（放 `D:\PortalRtcApps\mesa\`）** 的 ABBA 对比；同时把 `capabilities.rs:39-43` 的死代码 `compute_mesa_thread_quota()` 真正接线——按 `12` 核单机容量算，**默认 `LP_NUM_THREADS=4`（单会话）或 `min(4, 10 / active_sessions)`**，避免一开软件就把 `12` 核抢满拖垮编码线程！

#### 3.3 `C:\` 零写入与 `D:\` 专用部署布局（针对 `7.2 GB` 濒危系统盘）
- **硬约束**：`portal-stream-agent.exe`、便携 Mesa、启动器、配置覆写、日志、临时目录、`WorkingDirectory` **一律落 `D:\`**，禁止往 `C:\` 写入大文件或临时转储：
  - `D:\PortalRtcApps\agent\`（二进制与 `libx264` 对照 DLL）
  - `D:\PortalRtcApps\mesa\`（便携版，不污染 `System32`）
  - `D:\PortalRtcApps\launchers\`
  - `D:\PortalWork\`（本地 `WorkingDirectory`，彻底摆脱 `U:\` RDPDR 探测风暴）
  - `D:\PortalTemp\`（`TEMP`/`TMP` 与模型缓存）
  - `D:\PortalLogs\`（轮转限额日志）
- **火绒 AV 白名单**：建议运维将 `D:\PortalRtcApps\`、`D:\PortalWork\`、`D:\PortalTemp\` 加入 `HipsDaemon` 排除项，否则实时扫描会放大文件打开与 DLL 加载延迟。

#### 3.4 结合已发现的「TailRemote P0 现状修正」
此前文档将 TailRemote P0 标为待开发，本次 L4 源码核验确认 **`1d8d` 已写好 P0 代码**：
- `1d8d/stream-agent/src/webrtc_session.rs` 已有：`screen_codec_config()`（关 `AQ`/`BG`/`SCD`）、`stream_profile()`（`baseline`/`main`/`high`）、`periodic_idr_enabled()`。
- `1d8d/frontend/js/stream-recovery.js` 已有并被 `stream-client.js` 引入：`cachedDecodingInfo`、`createJitterBufferController`（RTT 自适应 `playoutDelayHint`/`jitterBufferTarget`）、`createPresentationWatchdog`（两阶段冻帧自愈）。
- **真正仍待补齐的 TailRemote 项**：
  1. `1d8d` 这批 P0 代码在 Server 2022 上完成 **ABBA 真机量化**（确认 `Main/High CABAC` 是否优于 `42e02a`、`periodic_idr=0` 丢包恢复是否稳健）。
  2. `wels_set_bitrate` 顺序护栏（先提 `MAX` 再提 `TARGET`；先降 `TARGET` 再降 `MAX`）。
  3. **P1-1**：`need_pkts` 包级准入控制（当前 `0 hits`）。
  4. **P1-2**：`libx264.dll` 对比实验（当前 `0 hits`）。
  5. **P1-3**：`transfer_pacer.h` AIMD 文件下载限速反馈（`backend/file_router.py`）。
  6. **P2**：在 P0/P1 + `AVX2` 数据收齐后，再评估 **P2a（`bwe.c` → Rust 喂 `webrtc-rs` TWCC）** vs **P2b（`TailRTC` MSVC C FFI）**。

#### 3.5 百倍级启动与端到端延迟止血（Server 2019/2022 通用）
1. **消除启动器 `33 s` `MainWindowHandle` 空等**：直接监测子进程真实顶层窗口。
2. **`WorkingDirectory` 移至 `D:\PortalWork\`**：仅在文件对话框初始路径保留 `U:\`。
3. **预热会话池 + 去隐藏 `1920×1080` Guacamole `iframe` 双倍推流**：直连 `portal-stream-agent` 拉起目标应用，只在失败/切回兼容模式时启动 RDP `iframe`，目标**点击→首帧 `< 200 ms`**（冷启动另计，预热态达标）。

---

## 4. `10.0.3.31`（`12C / 42 GB RAM / AVX2`）多用户容量模型（待实测校验）

| 维度 | `10.0.3.31`（Server 2022） | `10.0.9.108`（Server 2019） | 说明 |
| :--- | :---: | :---: | :--- |
| CPU 算力结构 | **`12` 核 × `AVX2`** | `32` 核 × `SSE2` | 单用户软件渲染/编码帧率上限 `.31` 更高；多用户并行总槽位受 `12` 核限制 |
| 可用内存 | **`41.99 GB`**（扣除常驻 `MySQL`/`Hips` 后约 `38–39 GB` 可分配） | `32 GB`（回收风险更高） | `.31` 更不易触发换页抖动，前提是关掉 `BalloonService` |
| 理论并发估算（`[未核实]`，待双用户实测修正） | 轻/中量 CAD **`3–4` 路**；重度 `COMSOL`/`ANSYS`/`Fluent` **`2` 路**（每路分配 `3–4` 核 Mesa + `2` 核编码余量） | 轻/中量 `10–14` 路；重度 `5–7` 路 | **不要把 `.31` 当高并发主机硬塞 8–10 路**；它最适合做 **Server 2022 单用户极速高帧率/新一代架构验证机 + 低并发重内存节点**，后续扩容直接加 `24–32C AVX2` 节点 |
| 并发合规门禁 | **必须替换 `RDP Wrapper` 为正版 `RDS-RD-Server` + CAL** | 同左 | 严禁用 `CreateDesktopW (HDESK)` 单会话塞多用户 |

---

## 5. 分阶段执行路线图（每阶段可回滚、单变量 ABBA）

| 阶段 | 目标与改动范围 | 最小验证与通过门禁 | 回滚方式 |
| :--- | :--- | :--- | :--- |
| **Phase 0：双树对齐（代码先行）** | 在 `feat/win2022-streaming` 干净合并 `1d8d` `v9` 模块 + `596fd35`（`os_tuning.rs`、`portal_tile.rs`、`live_bench.rs`、`env-preflight-gate`），统一 `Cargo.toml` features（含 `wgc-window`、`present-lab`、`rgb-temporal`）并跑通 `cargo test` + `node --test` | 零功能回退；`cargo test --offline` 全绿；`1d8d` 原封不动 | 切回 `1d8d` / `.108` `v9` |
| **Phase 1：`.31` 环境止血 & 基线采集（含运维协同）** | **运维项**：清理 `C:\Windows.old`（释出磁盘）、PVE 关 `Ballooning`、电源切高性能、火绒排除 `D:\PortalRtcApps`/`PortalWork`/`PortalTemp`、确认 `80/443`/`Myrtille` 用途、规划合规 RDS 授权。<br>**部署项**：所有文件落 `D:\PortalRtcApps\`；测 `.31 ↔ .93` 实际吞吐；测同机 `COMSOL 6.0` / `ANSYS v211`（及按需拷贝 `FreeCAD`/`ElmerGUI` 对照） | `C:` 剩余空间脱离警戒（建议 `>= 25 GB`）；LAN 吞吐实证入表；记录 `v9`（`GDI` 模式）在 `.31` `AVX2` 上的原始基线 | 不改 `.93` 现网默认路由，仅挂独立测试应用/节点 |
| **Phase 2：`AVX2` 管线 + 线程配额接线** | `capture.rs` 实现 `AVX2` SIMD `BGRA→I420` + 常驻线程池；接线 `compute_mesa_thread_quota()`（`12C` 自适应）与 `os_tuning.rs`；验证 `wels_set_bitrate` 护栏 | `live_bench.rs` 微基准对比标量版：色彩转换耗时下降 `>= 3×`；真实推流 CPU/帧与尾延迟 P95 实测改善 | env `PORTAL_STREAM_YUV_SIMD=scalar` 一键回退 |
| **Phase 3：统一 `WGC (20348)` + `WARP` vs 便携 `Mesa` ABBA** | 抽 `CaptureBackend` 接口把 `wgc.rs` 接入 `webrtc_session.rs` 与 `rgb_channel.rs`；补 `SetIsBorderRequired(false)` 探测；对比 `WGC` vs `GDI Hybrid`、便携 `Mesa AVX2` vs `WARP 20348`；确认 Server 2019 (`17763`) 自动降级零异常 | 无黄框（或优雅回退）、零黑框/遮挡伪影、静止帧 CPU 趋近 0%、动帧 FPS/P95 优于 Phase 2 | env `PORTAL_STREAM_CAPTURE=gdi` 一键切回 |
| **Phase 4：TailRemote P1 + `portal_tile.rs` + 双用户压测** | 接入 `need_pkts` 包级准入、`portal_tile.rs` 无损增量通道、ABBA `OpenH264` vs `libx264.dll`（及 `mfh264enc` 对照）；验证 `stream-recovery.js` + `Main/High CABAC` + 无周期 IDR；跑 **2 用户并发**（同步测清 VPN 是否共享） | 弱网阶梯（`20→4→15 Mbps`）零冻帧、NACK 下降；框选/CAD 静止文字达真无损且码率骤降；2 并发不触发内存回收与线程打架 | 各特性独立 env 开关 |
| **Phase 5：去隐藏 `iframe` + 预热会话池 + P2 评估** | 移除 `MainWindowHandle` `33 s` 等待、本地 `D:\PortalWork\`、直连预热会话（去隐藏 RDP `iframe` 双流）；基于 Phase 4 实测决定 **P2a（Rust GCC `bwe.c`）** vs **P2b（`TailRTC` C FFI）** vs **`wtransport`** | 点击→首帧 `< 200 ms`（预热态），`guacd` 跨网 DLL 探测清零 | 保留 `allow_guac_fallback=1` |

---

## 6. 需要提前向运维确认 / 核实的清单

- **`[运维高优]` `C:` 盘仅剩 `7.2 GB`**：是否允许通过「磁盘清理」安全移除 `C:\Windows.old`（`2024-09-12` 遗留）？在此之前**禁止**在 `C:` 装任何软件或写日志。
- **`[运维高优]` PVE 关闭 `Ballooning`（气球回收）**：当前客机内 `BalloonService` 处于 `Running/Automatic`，建议在 PVE 勾选取消动态内存分配并重启生效（避免压测回收）。
- **`[运维合规]` `RDP Wrapper` 与 `RDS-RD-Server` + CAL**：`.31` 现装 `RDPWrap-v1.6.2` 且未装正式 `RDS-RD-Server`；生产多用户请规划正版 RDS 许可。
- **`[运维确认]` 现存服务用途**：`.31` 上 `MySQL80`、`nginx (80/443)`、`Myrtille.Services`、`ToDesk`、`Hyper-V` 交换机是否仍在被其他业务使用？（切勿未经确认停用。）
- **`[运维确认]` 火绒白名单与电源计划**：请将 `D:\PortalRtcApps\`、`D:\PortalWork\`、`D:\PortalTemp\` 加入火绒排除列表，并把电源方案从「平衡」切至「高性能」。
- **`[范围确认]` 测试软件矩阵**：是否需要往 `.31` 的 `D:\` 拷贝 `FreeCAD` / `ElmerGUI` 与 `.108` 做严格同软件横向对比，还是同时把 `.31` 现有的 `COMSOL 6.0` / `ANSYS v211` / `AutoCAD 2025` 纳入通用性验证？

---

## 7. `10.0.3.31`（`Xeon E5-2640 v4` `AVX2`）真机实测与核心落地（2026-12-23）

### 7.1 环境吞吐与存储实测（`[已验证]`）

| 指标 | 实测值 | 备注 |
| :--- | :---: | :--- |
| `.93 → .31` 内网 HTTP 单流拉取 | **`480.66 Mbps`**（`34.14 MB / 568.1 ms`） | 已做 SHA-256 校验（`a98f07e8561d` / `718e7c14b196`）；临时中转已清空 |
| `D:`（本地盘）64 MB 顺序写 / 读 | **`203.4 MB/s` / `739.2 MB/s`** | 三次测得 `172–203 MB/s` 写、`739–934 MB/s` 读；全量部署在 `D:\PortalRtcApps\` |
| `--probe-only` 实测输出 | `os_build=20348`、`wgc_window_supported=true`、`wgc_borderless_supported=true`、`recommended_capture_backend="wgc"`、`recommended_mesa_threads=8`、`simd=["AVX2"]`、`logical_cores=12` | `RtlGetVersion` 真实识别 Build `20348` |

### 7.2 `1920×1080` `BGRA→I420` 硅片对比（`AVX2` vs 标量）

| 模式 | `med_ms` | `p95_ms` | 相对标量 1t | 结论 |
| :--- | :---: | :---: | :---: | :--- |
| `scalar` `1t` | `6.568–7.916 ms` | `7.050–9.442 ms` | `1.00×` | 仅作兜底 |
| `scalar` `4t`（旧版 `v9` 默认） | `3.356–4.610 ms` | `4.171–5.411 ms` | `1.7–2.0×` | 占用 4 核 + 每帧建线程 |
| **`avx2` `1t`（现默认）** | **`1.999–2.263 ms`** | **`2.334–2.638 ms`** | **`3.3–3.5×`** | **比旧版标量 4t 快约 `2.0×` 且省 3 核** |
| `avx2` `2t` / `4t` | `1.968–2.381 ms` / `1.913–2.183 ms` | `2.617–3.253 ms` / `2.290–2.607 ms` | — | 受内存带宽与建线程开销限制，边际收益不足 `0.35 ms` |

### 7.3 抓出 `openh264-0.9.10` 两大隐蔽限制并已通过 `openh264-sys2` 解锁

1. **伪 `Main`/`High`**：高层 `EncoderConfig::profile()` 只写 `uiProfileIdc`，**从未设置 `iEntropyCodingModeFlag = 1`**，`Baseline`/`Main`/`High` 输出字节完全相同（`104,283 B` / `863.0 kbps`）。
2. **伪多线程**：未设 `max_slice_len` 时高层硬编码 `SM_SINGLE_SLICE`（`uiSliceNum = 1`），`num_threads(4/6)` 仍只用 1 核（`~12.1 ms`）。

| `1080p QP28` 实测（`AQ/BG/SCD/skip=false`） | `med_ms` | `p95_ms` | 30 FPS 码率 | P 帧字节 | 对比旧高层伪 `Main` `4t` |
| :--- | :---: | :---: | :---: | :---: | :--- |
| 旧高层 `main` `threads=4`（CAVLC 单 slice） | `12.147 ms` | `19.816 ms` | `863.0 kbps` | `104,283 B` | 基线 `1.00×` |
| 真 `main_cabac_1s`（单核极省带宽） | `9.088 ms` | `14.786 ms` | **`500.6 kbps`** | **`60,484 B`** | **码率 `-42.0%`** |
| 真 `main_cabac_2s2t`（高并发均衡档） | `7.626 ms` | `8.790 ms` | **`529.6 kbps`** | **`63,997 B`** | 提速 `1.59×`，码率 `-38.6%` |
| **真 `main_cabac_4s4t`（Server 2022 默认）** | **`5.617 ms`** | **`7.426 ms`** | **`562.4 kbps`** | **`67,955 B`** | **提速 `2.16×`（P95 降 `2.67×`），码率 `-34.8%`** |
| 真 `high_cabac_4s4t` | `5.790 ms` | `8.050 ms` | `549.1 kbps` | `66,344 B` | 提速 `2.10×`，码率 `-36.4%` |
| 真 `main_cabac_6s6t` | `6.342 ms` | `8.592 ms` | `582.1 kbps` | `70,332 B` | 过犹不及（略退化） |

**单帧纯 CPU（转换 + 编码）总预算从 `16.76 ms`（P95 `~25 ms`）压到 `7.87 ms`（P95 `~9.99 ms`），同时码率降 `34.8%`**；零新增第三方依赖（复用 `Cargo.lock` 已有 `openh264-sys2 0.9.10`），零 `libx264` GPL 风险。

### 7.4 分层一键回滚开关（`Server 2019 Build 17763` 自动保持保守基线）

| 环境变量 | Server 2022（`>=20348`）默认 | Server 2019（`17763`）默认 | 一键回滚值 |
| :--- | :---: | :---: | :---: |
| `PORTAL_STREAM_CAPTURE` | `wgc`（失败自动降级 `gdi`） | `gdi` | `gdi` |
| `PORTAL_STREAM_WGC_BORDERLESS` | `1`（无权限静默保留边框） | N/A | `0` |
| `PORTAL_STREAM_YUV_SIMD` | `auto`（命中 `AVX2`） | `auto`（回退标量） | `scalar` |
| `PORTAL_STREAM_YUV_THREADS` | `1`（`AVX2` 实测最优） | `4`（标量） | `4` |
| `PORTAL_STREAM_PROFILE` | `main`（SDP `4d002a`） | `baseline`（`42e02a`） | `baseline` |
| `PORTAL_STREAM_CABAC` | `1`（`Main`/`High`） | `0`（`Baseline`） | `0` |
| `PORTAL_STREAM_FIXED_SLICES` | `4`（`>=8C`） | `2` / `1` | `1` |

---

## 8. 端到端真机实测总表（`10.0.3.31` `Active` `1920×1080` `guacd` RDP + `Edge 159` WebRTC，2026-12-24）

### 8.1 Day 2 环境复核增量（`[已验证]`）

- **`C:` 盘空间**：已由 `7.2 GB` 释放至 **`22.4 / 99.9 GB`**；`D:` 仍为 `504.6 / 700 GB`。
- **多会话并发策略**：`POL_TS: SingleSess=0, MaxConn=99999`；实测同时拉起 **3 路 `1920×1080` `guacd` RDP 会话**均返回 `GUAC_READY`（`SID 8/10/11`）。*合规提示：`RDS-RD-Server` 角色仍未安装，正式企业生产须替换为正版 RDS + CAL。*
- **剩余运维项**：`BalloonService` 仍为 `Running/Automatic`；电源计划仍为「平衡」；`MSOGL` 仍为空（未装便携 Mesa）。

### 8.2 本轮真机抓出并修复的 3 个关键缺陷

1. **SDP `PT 125` 静默覆盖缺陷**：`webrtc-0.17.3` 的 `register_default_codecs()` 已占用 `PT 125`（`42e01f` Baseline 3.1），导致后注册的 `4d002a`/`42e02a` 未进入 Offer SDP。改为在 `register_default_codecs()` **之前**注册 **`PT 106`**，实测 Offer SDP 已真实输出 `a=fmtp:106 ... profile-level-id=4d002a`（`sdpMain=True`）及 `42e02a`（`sdpBase=True`）。
2. **`screen_codec_config()` 未显式关 `skip_frames`**：导致 `adaptive=false` 下 `Baseline` 触发 `231/257` 丢帧仅 **`2.56 FPS`**；补齐 `.skip_frames(false)` 后同一 `720p` 场景飙升至 **`58.90 FPS`（`23×`）**。
3. **`WGC` 首帧 `1 s` 超时偏紧 + 缺少阶段上下文**：首轮出现 `WGC timed out` 回退；放宽至 `3 s` 后 `wgc_borderless` 与 `wgc_bordered` **零回退全通**；并在 `wgc.rs` 为 `CreateForWindow`/`item.Size`/`CreateFreeThreaded`/`CreateCaptureSession` 补齐阶段与 `hwnd` 错误详情。

### 8.3 `1920×1080` / `720p` 真实 `Edge 159` WebRTC 端到端数据（`0%` 丢包、`0` NACK）

| 测试用例（二进制 `83725ae98323`，隔离信令 `127.0.0.1`） | SDP Profile | 分辨率 | 采集耗时/帧 | `YUV` 转换/帧 | 编码耗时/帧 | Edge 稳态 FPS | 码率 | `jb_delay` | 备注 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `gdi_base_cavlc_1s_scalar_4t`（修复前） | `42e01f` | `1280×720` | `39.2 ms` | `3.01 ms` | `4.24 ms` | **`2.56 FPS`** | `0.052 Mbps` | `1.29 ms` | `openh264_skips=231/257` |
| `gdi_base_noskip_720p`（修复后） | **`42e02a`** | `1280×720` | `10.98 ms` | `2.80 ms` | `9.79 ms` | **`58.90 FPS`** | **`0.470 Mbps`** | `19.69 ms` | `576` 帧呈现，`0` 丢帧 |
| `wgc_borderOn_1080p_4s4t`（`d2` `QP20`） | `42e01f` | `1920×1080` | **`11.33 ms`** | **`2.65 ms`** | `11.51 ms` | `20.89 FPS`（编 `29.12`） | `2.751 Mbps` | `14.37 ms` | 对比 `GDI 51.28 ms` **快 `4.53×`** |
| `wgc_borderless_1080p_4s4t`（`v2` 无黄框） | **`4d002a`** | `1920×1080` | **`11.85 ms`** | **`2.92 ms`** | `13.03 ms` | `23.11 FPS`（编 `29.4`） | `2.956 Mbps` | `14.75 ms` | 首帧 `2.0 s`，零回退 |
| `wgc_bordered_1080p_4s4t`（`v2` 有框对照） | **`4d002a`** | `1920×1080` | `19.96 ms` | `2.84 ms` | `11.61 ms` | **`31.16 FPS`** | `3.843 Mbps` | `11.66 ms` | 首帧 `5.0 s`，零回退 |
| `gdi_1080p_4s4t_avx2`（`v2` `GDI` 对照） | **`4d002a`** | `1920×1080` | `20.17 ms` | `3.76 ms` | `14.31 ms` | `30.67 FPS` | `3.920 Mbps` | `10.79 ms` | `backpressure_skips=149` |

> **关键发现**：`adaptive=true` 默认将 `QP` 拉到 **`20`**（码率 `3–4 Mbps`、编码耗时 `11.5–14.3 ms` 且触发 `backpressure_skips=77..149`）；后续若开放目标 QP `26–28` 与 `queue_depth` 调优，`1080p` `WGC` 链路具备冲刺 `45–60 FPS` 余量。

### 8.4 真实工业软件（`WGC` + 自动回退）实测

| 软件 | 启动/窗口 | `WGC` 行为 | 实测采集与推流 | 结论 |
| :--- | :---: | :--- | :--- | :--- |
| **`AutoCAD 2025`** | `13.1 s`，`168 MB` | 初始化报 `0x80070057`（疑似启动页/附属窗），**秒级自动回退 `GDI`** | 选中 **`WindowDc` 仅 `4.53 ms`**（比 `PrintClient 236.8 ms` 快 **`52×`**！）；Edge 收到 **`1920×1040` `4d002a`**，`12/12` 帧，`0` 丢包、`0` NACK | 形成 **三级最优采集梯队**：`WindowDc (4.5 ms)` → `WGC (11.3 ms)` → `PrintClient/Full` |
| **`COMSOL 6.0`** | `2.3 s`，`58 MB`（启动壳） | 报 `0x80070057`，回退 `GDI`（测试窗未进主界面） | `firstMs=None` | 须等待主客户端进程 `comsolmphclient.exe` 窗口就绪后再绑定 PID |
| **`ANSYS WB v211`** | `>28.6 s` 未出主窗 | — | 未进入采集 | 同 `Fluent cx2220`，冷启动超 `30 s`，须用 `owned_pids` 长等待或预热池 |

### 8.5 多会话并发实测与 `12C / 42 GB` 诚实容量上限（`[已验证]`）

- **3 路并发登录**：`UstbNercar` + 临时 `w22_t2`/`w22_t3` 全部 `GUAC_READY`（结束后已强制注销并删除临时账号，`CLEANUP_OK`）。
- **2 路全链路并发推流**（`SID 8` + `SID 10`，同机同时跑 `2×` `PortalAnimFixture 60 Hz` + `2×` `WGC 1080p Main CABAC 2s2t` + `2×` `Edge 159` 软解）：
  - **宿主 CPU**：`89% → 100% → 99.2% → 99.1% → 82.7%`（12 核打满）。
  - **宿主空闲内存**：`33.53 GB → 32.64 GB`（**仅多占 `0.89 GB`！内存余量极大**）。
  - **推流表现**：`s2` 达 **`30–32 FPS @ 1080p`、`3.07–3.45 Mbps`、`0` 丢包、`0` NACK**（`WGC 16.86 ms`、`AVX2 1t 3.51 ms`、`encode 2s2t 23.8 ms`）；`s1` 在 100% CPU 争抢下出现饥饿（仅 `25` 帧）。
- **容量结论**：`.31` **硬瓶颈是 12 个 CPU 核，不是 42 GB 内存**。扣除浏览器解码迁回用户 PC（约省 `25–35%` CPU）后，诚实安全容量为 **`2–3` 路重度持续动帧 `1080p` CAD**（建议默认 `2s2t` + `LP_NUM_THREADS=3–4`）或 **`4–6` 路轻/间歇交互应用**。

### 8.6 下一轮最值钱的 3 个动作

1. **接 `.93` 独立灰度入口（不动 `.108` 生产）**：部署新版 `portal-stream-agent.exe`（`wgc.rs` 带诊断增强）到 `.31`，并按 `docs` 计划接入 `WindowDc -> WGC -> PrintClient` 优先级与 `AutoCAD/COMSOL` 主窗口进程跟踪（避开启动壳 `58 MB` `comsol.exe`）。
2. **`1080p` `QP20 → QP26–28` + `backpressure` 队列调优 + `portal_tile.rs` 静止无损瓦片**：释放目前被 `QP20` 吃掉的编码余量，直冲 `1080p 45–60 FPS`。
3. **补装便携 `Mesa AVX2` 到 `D:\PortalRtcApps\mesa\`** 与 `d3d10warp.dll` 做 `COMSOL`/`ANSYS` 3D 渲染 ABBA，同时推进运维关闭 `BalloonService`、切高性能电源、部署正版 `RDS-RD-Server` + CAL。

> *注：以上 3 项已细化为下方 §9 可直接交接执行的完整任务清单（含最新排查出的 2 处代码浪费点与去污染并发重测要求）。*

---

## 9. 下一阶段详细执行清单（AI 交接版，2026-12-24）

### 9.0 交接状态、隔离红线与构建/部署约定

- **当前分支与基线**：`feat/win2022-streaming` @ `6e35900`，唯一允许编辑的工作树为 `D:\Nercar\NanGang\PSD\Apps\gucamole_app\.worktrees\win2022-streaming`。
- **绝对禁区（多 Agent 隔离）**：
  - 严禁修改主仓 `D:\Nercar\NanGang\PSD\Apps\gucamole_app`（另一 AI 正在 `feat/webrtc-3d-streaming` 并行推进 Server 2019）；
  - 严禁修改 `C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app`（线上 `.108` `v9` 保底真源）；
  - 严禁触碰 `10.0.9.108` 及 `.93` 现网容器、数据库、应用条目 `id=4,5,6,7`（`.93` 仅允许只读检查或临时 `/tmp/w22_relay_*` 中转且在 `finally:` 清理）。
- **凭据**：仅从 `D:\Nercar\NanGang\PSD\Apps\gucamole_app\password.txt` 读取（第 1 行 `.93`，第 2 行 `.108`，第 3 行 `10.0.3.31`），**禁止在日志、文档或回复中打印任何明文密码**。
- **`.31` 现部署二进制**：`D:\PortalRtcApps\agent\portal-stream-agent.exe` = `83725ae98323`（含 `PT 106`、`skip_frames=false`、`WGC 3 s`，**尚不含** `6e35900` 的 `wgc.rs` 诊断日志增强）。
- **离线 Rust 编译环境**（不可用 `--locked`，需 `--offline`）：
  ```powershell
  $env:PDE_LZ4_DIR="D:\Nercar\NanGang\PSD\Apps\gucamole_app\output\pde-lan-1212\lz4-1.10.0\lib"
  $env:PDE_BROTLI_DIR="C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app\output\rtc19i\brotli-1.2.0\c"
  $env:CARGO_TARGET_DIR="D:\Nercar\NanGang\PSD\Apps\gucamole_app\.worktrees\win2022-streaming\target"
  $env:PATH="C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app\output\rtc22a\tools\nasm-2.16.03;$env:PATH"
  cargo test --offline --manifest-path "D:\Nercar\NanGang\PSD\Apps\gucamole_app\.worktrees\win2022-streaming\stream-agent\Cargo.toml" --features present-lab,rgb-temporal,wgc-window --bins
  cargo build --offline --release --manifest-path "D:\Nercar\NanGang\PSD\Apps\gucamole_app\.worktrees\win2022-streaming\stream-agent\Cargo.toml" --features present-lab,rgb-temporal,wgc-window
  ```
- **文件与编码约定**：遵循仓根 `AGENTS.md`，Windows 文本/Markdown 保持 `CRLF` + UTF-8 无 BOM；所有 `.31` 部署/临时文件/日志强制落 **`D:\`**（勿写 `C:\`）。
- **`.31` 传文件约束**：VPN 拦截 SMB `445`（`error 64`）；需经 `.93` `/tmp/w22_relay_*` 起随机端口（`21000–29000`）`setsid </dev/null >/dev/null 2>&1` 临时 HTTP 拉取 + `gzip` + **强制 SHA-256 断言** + `finally:` 杀进程并删目录。WinRM 单条命令避免超 `2000` 字符（长 `.ps1` 分片 base64 落盘）。
- **可复用压测脚本目录**：`C:\Users\ZDxia\.gemini\antigravity\brain\c5d1b23e-0610-49d3-9877-01e13bd27ea1\scratch\`（含 `run_w22_suite_v2.py`、`run_w22_cae_test.py`、`run_w22_multisess.py`、`PortalAnimFixture.cs`、`w22_signaling_server.py`、`reprobe_2022_day2.py`）。

### 9.1 Step 1（最高 ROI，立即执行）：修 2 处 CPU 浪费 + 部署 `6e35900` + 无污染重测

| 状态 | 编号 | 任务与精确改动位置 | 验收标准 / 回滚开关 |
| :---: | :---: | :--- | :--- |
| `[x]` | 1.1 | 修复编码线程数硬编码：[webrtc_session.rs:1543](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/webrtc_session.rs#L1543) 现为 `(fixed_slices as u16).max(4)`，即使并发传 `fixed_slices=2` 仍开 4 线程/路。改为按 `fixed_slices`（最小 `1`）派生并记录进启动日志。 | `fixed_slices=2` 时实开 `2` 线程；补充单元测试校验。 |
| `[ ]` | 1.2 | 开放/下调默认动帧 QP 压力：[webrtc_session.rs:678-683](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/webrtc_session.rs#L678-L683) 非 `hybrid` 模式默认 `QP20`（导致 `1080p` 编码 `11.5–14.3 ms`、`backpressure_skips=77..149`）。评估将默认调至 `26–28`（保持 `PORTAL_STREAM_MOTION_QP` 可显式覆盖），并对比 `queue_depth`（[webrtc_session.rs:1282](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/webrtc_session.rs#L1282) 现为 `if lock_resolution { 1 } else { 2 }`）设为 `1` vs `2` 对帧率、尾延迟与丢帧的影响。 | `1080p` `WGC` 编码耗时明显回落、`backpressure_skips` 大幅下降、FPS 向 `45–60` 推进；设 `PORTAL_STREAM_MOTION_QP=20` 可一键回退。 |
| `[x]` | 1.3 | 跑通 `cargo test --offline --bins` 后编译 release（包含 `6e35900` 的 [wgc.rs:67/86/90](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/wgc.rs#L67-L90) 阶段/`hwnd`/尺寸诊断增强），通过 `.93` 临时中转部署至 `.31` `D:\PortalRtcApps\agent\portal-stream-agent.exe` 并校验 SHA-256。 | 新 SHA 与本地构建完全一致；`.93` 中转进程与目录清空。 |
| `[x]` | 1.4 | 修复 `PortalAnimFixture.cs:54`：在 `idleMode == true` 时冻结 `t = 0.0` 且不随重绘刷新 `Time:` 文本，重编 `D:\PortalRtcApps\bench\PortalAnimFixture.exe` 并跑 `wgc_idle` 测试。 | 已新增静止降频 + `portal-tile-v1` + PLI 抑制；真静止 agent CPU 已从 `4.59%` 降至 **`0.37% (0.04C)`**，详见 §9.10。 |
| `[x]` | 1.5 | 重跑 `run_w22_cae_test.py` 补齐 3 款工业软件真机结论：① **`AutoCAD 2025`** 记录 `WGC 0x80070057` 准确失败阶段 + `hwnd` + 窗口尺寸；② **`COMSOL 6.0`** 跳过 `58 MB` `comsol.exe` 启动壳，改为跟踪子进程 **`comsolmphclient.exe`** 主窗；③ **`ANSYS WB v211`** 启动等待从 `28.6 s` 拉长到 **`60 s+`**（跟踪 `RunWB2`/`AnsysFWW`）。 | 三款软件均有确凿 `hwnd`/尺寸/采集后端/Edge 收帧或明确阻塞原因记录。 |
| `[x]` | 1.6 | **去污染重测多并发（关键）**：将浏览器 `Edge` 解码迁出 `.31`（改由开发机或另一台机器拉流，消除此前 `2× Edge` 同机软解污染！），分别测两档并发（`2` / `3` / 按余量递增加测）：① **轻/间歇交互档**（静止为主 + 偶发小面积变更，贴近原生 RDP 日常场景）；② **连续 `1080p` 动帧档**（`2s2t` + `QP26–28`）。结束后删除临时测试账号并校验 `qwinsta` 干净。 | 已用开发机 Edge 完成 `1/2/3/4` 路独立桌面复测（无污染，`server_edge=0`），详见 §9.10；长时压测与真实 3D 模型并发上限仍 `[未核实]`。 |

### 9.2 Step 2：三级采集后端自动择优（`WindowDc → WGC → PrintClient`）

| 状态 | 编号 | 任务与精确改动位置 | 验收标准 / 回滚开关 |
| :---: | :---: | :--- | :--- |
| `[x]` | 2.1 | 依据 1.5 抓到的 `0x80070057` 根因，在调用 `CreateForWindow` 前预过滤 `0×0`、隐藏/最小化、启动壳及异常附属窗，消除无意义报错回退耗时。 | 已补 `!IsHungAppWindow` 主窗就绪等待（最长 60 s）；AutoCAD 2025 在 2.2 s 未响应期绑定自动等到恢复无报错。注：COMSOL 1.2 s 启动窗非 hung 状态仍需后续补“主窗 `hwnd` 切换重探测”。 |
| `[x]` | 2.2 | 调整统一采集探测优先级为 **`WindowDc`（`AutoCAD` 实测 `4.53 ms`）→ `WGC`（`11.33 ms`，Qt/WARP 合成窗）→ `PrintClient/Full`（兜底）**，涉及 [capture.rs:453-455](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/capture.rs#L453-L455) 与 [webrtc_session.rs](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/webrtc_session.rs)。 | Build ≥20348 默认 `auto` 先探测 `WindowDc`，拒绝/遮挡/分层/`>20 ms` 自动晋升 `WGC`；Build 17763 保持 `gdi`；`PORTAL_STREAM_CAPTURE=gdi|wgc|auto` 一键回退。 |

### 9.3 Step 3：接入 `portal_tile.rs` 实现真正空间级“动静分离” + 包级准入

| 状态 | 编号 | 任务与精确改动位置 | 验收标准 / 回滚开关 |
| :---: | :---: | :--- | :--- |
| `[x]` | 3.1 | 打通三态动静分离（复用 [capture.rs:1139](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/capture.rs#L1139) `dirty_area_lower_bound()` + [portal_tile.rs:15](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/portal_tile.rs#L15) `RotatingQuarter` 四相采样 + [pipeline.rs:96](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/.worktrees/win2022-streaming/stream-agent/src/pipeline.rs#L96) 状态机）：① 脏面积 `== 0%` → 零编码零发送；② 小面积脏区（初值建议 `<= 5–10%`，env 可配）→ **仅编码发送变化 `64×64` 无损瓦片**，不触发整屏 `YUV + H.264`；③ 大面积持续变更（如 3D 拖转）→ 无缝切全帧 `H.264`（`QP26–28`），停手 `100 ms` 自动发 `QP16` 精修帧。 | 已接入 `portal-tile-v1`（阈值默认 `12%`，`PORTAL_STREAM_TILES=0` 回退）并真机验证 `idle/light/script_tile_switch`；老客户端不握手自动保持纯视频。 |
| `[x]` | 3.2 | 接入 TailRemote P1-1 包级发送准入控制（`need_pkts <= free_slots`），减少 IDR/大帧突发塞爆发送队列导致的 NACK 与抖动。 | 已接入编码前 `PacketSlotBudget`（`PORTAL_STREAM_MAX_QUEUE_PKTS` 默认 `96`，关键帧恒放行）并补单测；弱网阶梯压测 `[未核实]`。 |
| `[x]` | 3.3 | 复测 Step 1.6 两档并发（对比接入瓦片前后 CPU/路与最大安全并发路数）。 | 已回填 §9.10 对比表。 |

### 9.4 Step 4：便携 `Mesa AVX2` 3D 渲染 ABBA + `.93` 独立灰度验收

| 状态 | 编号 | 任务与精确改动位置 | 验收标准 / 回滚开关 |
| :---: | :---: | :--- | :--- |
| `[ ]` | 4.1 | 部署便携 `Mesa llvmpipe` 至 `D:\PortalRtcApps\mesa\`（**绝不写全局 `MSOGL`**）；接线 `capabilities.rs` 的 `recommended_mesa_threads(12, active_sessions)` 动态配额（并发场景建议限制 `3–4`，防单路抢光 12 核）；对比 `d3d10warp.dll`（`10.0.20348.3451`）做 `COMSOL`/`ANSYS` 3D 视口渲染 ABBA。 | 产出一份明确的“按应用选 `Mesa AVX2` 还是 `WARP 20348`”实测表。 |
| `[ ]` | 4.2 | 在 `.93` 新增**独立灰度测试应用**指向 `.31`（**不动 `.108` 生产 `id=4,5,6,7`**），通过真实 VPN（`25 ms` RTT）做浏览器端到端手感验收，并补测 **2 用户同时拉流**核实 VPN `10.58 Mbps` 是独享还是共享。 | VPN 下交互流畅、无冻帧、并发带宽归属 `[已验证]`。 |
| `[ ]` | 4.3 | 测试收尾清理：删除 `.31` `D:\PortalRtcApps\bench\` 临时压测脚本、日志与残留临时目录，仅保留正式运行文件。 | `qwinsta` 无残留测试会话，`D:\PortalRtcApps\bench\` 清理记录入档。 |

### 9.5 运维 / 合规待办（独立跟进，不阻塞 Step 1–3）

- `[ ]` PVE 关闭动态内存 / 气球回收（当前 `BalloonService Running/Automatic`）。
- `[ ]` 电源计划由「平衡」切至「高性能」。
- `[ ]` 火绒 `HipsDaemon` 白名单加入 `D:\PortalRtcApps\`、`D:\PortalWork\`、`D:\PortalTemp\`。
- `[ ]` 审批是否安全清理 `C:\Windows.old`（当前 `C:` 已释放至 `22.4 GB`，但仍为慢 `NFS_N1` 链接克隆）。
- `[ ]` 正式企业多用户生产前，替换 `RDPWrap-v1.6.2` 为正版 **`RDS-RD-Server` + CAL**。
- `[ ]` 核实 `.31` 上 `MySQL80`、`nginx (80/443)`、`Myrtille.Services`、`ToDesk`、`Hyper-V` 交换机是否仍被其他业务使用。

### 9.6 本轮增量记录（按步骤验收）

- [已验证] 基线 `6e35900` 后已有清单提交 `5472f4b`。WinRM 复核：Build `20348.6019`、WARP `20348.5756`、12 核 AVX2、42 GiB，BalloonService 运行中，RDS 角色未安装。开发机 ping 27/29 ms。§8.5 容量推算 [未核实]，不用于验收。
- 1.1 [已验证] `tuned_threads_follow_slice_count` 单测通过；tuned 路径按 0/1/2/4/8 切片请求 1/1/2/4/8 线程并记录配置；运行时工作线程数 [未核实]。
- 1.2 [已验证] `EncodeNative` 原先在非 hybrid 自适应模式下使用 `pipeline.rs` 返回的 20，覆盖了初始化 QP（旧 v2 脚本实际传入 28）。现将 Build ≥20348 的自适应原生动帧默认设为 26，`PORTAL_STREAM_MOTION_QP=20` 回退；hybrid 默认 28，17763 非 hybrid 默认 20。降采样 26、静止精修 16 不变。`PORTAL_STREAM_QUEUE_DEPTH=1|2` 可覆盖，默认锁分辨率 1、否则 2。QP 是开启码控时的下限，不代表实际帧 QP。真机对照见 §9.7。
- 1.3 [已验证] §9.0 离线 `--bins` 107 通过、0 失败、17 忽略；release 构建成功，包含 `6e35900` WGC 诊断。经 `.93` 临时中转 gzip 拉取，替换前和替换后均校验；本轮中转进程及目录已清理。`.31` `--probe-only` 返回 `os_build=20348`、`wgc_window_supported=true`、AVX2。回滚文件为目标文件同目录同名追加 `.91e44fe246.bak`，旧 agent 回读前缀 `83725AE98323`。

| `.31` 目标（相对 `D:\PortalRtcApps`） | SHA-256（本地与远端一致） |
| --- | --- |
| `agent\portal-stream-agent.exe` | `97462562B64DD33B6C452D8734851524B6DF56EC6417EDAEA42E60EBE674E52B` |
| `bench\PortalAnimFixture.exe` | `60E0DF4DC3764E571DE55D9C4FE3704EFB62FC92B93B6CF82F447320762F9F35` |

- 1.4 [已验证] 隔离树 `stream-agent/bench/PortalAnimFixture.cs` 冻结静止模式时钟，`Time:` 与几何共用 `t=0.0`。本地 `DrawToBitmap` 每次间隔 200 ms，三次 1920×1080 重绘：静止 1 种 SHA-256，运动 3 种。WGC 对照见 §9.7。
- 1.4–1.6 [已验证] `qwinsta` 无 Active 用户，用户配置根目录 `C:\Users`，用户 TEMP 在 C 盘；旧压测入口依赖 `.93` 现网容器 `docker exec`，未执行。未建账号、未变更系统策略。后续已获直接登录测试授权；应用、测试临时文件和日志仍须定向 D 盘。4.2 新增灰度应用需单独授权，当前 `.93` 仅允许只读/临时中转。

### 9.7 开发机 Edge 经 VPN 直连 `.31`（2026-12-24）

[已验证] 本地 Windows RDP 控件直连 7301，远端 `Screen.Bounds=1920×1080`，桌面保持连接；`.31` 运行夹具、agent `97462562B64D` 和限来源的临时信令，开发机 Edge 解码。未经过 `.93`。RDP 本身仍有显示流量，不等同于生产单流。以下为一次顺序测试，不作因果或容量外推。

#### 1.2 动帧矩阵（`w22_d22474453d`）

WGC、Main CABAC 4s4t，锁 1080p、目标 60 FPS、码控上限 10 Mbps。每组浏览器 20 s，按 20/1、26/2、28/1、28/2、26/1、20/2 顺序执行。FPS 和码率从第 4 秒样本后计算；P95 是浏览器视频帧呈现回调间隔，不是输入延迟。CPU 取 agent 启动后 6–20 s 宿主采样平均；编码耗时和背压取最后一条累计 `stream_metrics`（20/2 为约 20 s，其余约 15 s）。丢包为 `packetsLost` 包数，不是比例。

| QP/队列 | CPU % | 编码 ms/帧 | 背压跳帧 | 解码/呈现 FPS | P95 ms | Mbps | 丢包/NACK | 浏览器丢帧 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|20/1|32.0|9.55|5|29.9/25.9|90.9|4.10|6/101|16|
|20/2|29.7|10.18|0|25.2/21.6|115.2|4.02|1182/141|49|
|26/1|27.6|10.01|1|30.6/29.6|42.4|2.52|0/24|13|
|26/2|29.6|9.52|0|31.7/31.7|36.5|2.55|0/7|0|
|28/1|29.8|9.36|2|31.2/31.2|36.6|2.14|0/0|0|
|28/2|31.7|9.55|0|31.9/32.0|36.5|2.16|0/0|0|

[已验证] 最低可用内存 33.81 GiB。QP28 两组码率较低且无丢包或 NACK，但编码耗时未明显下降，未达 45–60 FPS。另一次 16 s 预跑 26/1 呈现仅 22.1 FPS、丢包 11、NACK 124。网络波动和源帧率上限 [未核实]，不据此更改队列默认值。

#### 1.4 静止对照

[已验证] 默认 200 ms 保活：5→10 s 时脏帧均为 1，编码 23→46，16 s 浏览器解码 67 帧，PLI 0。`PORTAL_STREAM_IDLE_P_MS=0`：5→15 s 脏帧均为 1，编码 2→5，累计编码 87.40→125.36 ms；21 s 浏览器解码 7 帧，全部关键帧，PLI 6。两组丢包/NACK 均为 0。agent 进程 CPU（处理器时间差除以墙钟时间及 12 核）分别为 4.59% / 4.38%。编码计时不是线程 CPU；关闭保活仍有恢复请求和采集开销，不能认定静止零 CPU，保留默认值。

#### 1.5 真机工业软件（诊断完成，不代表三款均可用）

[已验证] 每款独立登录 1920×1080 桌面，仅跟踪本次会话内目标程序；开发机 Edge 每轮观察 18 s，首帧为约 1 s 采样精度。旧 `run_w22_cae_test.py` 依赖现网容器且按进程名全局清场，改用隔离运行器复测原路径。未加载业务模型。

| 应用 | 进程与窗口 | 采集证据 | Edge |
|---|---|---|---|
| AutoCAD 2025 首轮 | PID 12368，2.03 s 主窗 66234，外框 1936×1056，客户区 1920×1040 | `Layer::open` 尺寸校验：WGC 1936×1056，DWM 可见框 1920×1040；退 GDI，`sent_frames=0` | 无首帧 |
| AutoCAD 延迟 15 s 再绑定 | PID 4256，主窗 66308；出错窗 `0x20146`，矩形 `(396,996,1439,1023)`，1043×27 | `CreateForWindow(hwnd=0x20146)` 返回 `0x80070057`，不是主窗；GDI 未见选路成功记录 | 无首帧，回退阻塞位置 [未核实] |
| COMSOL 6.0 | 首轮 90.51 s 未见 `comsolmphclient.exe`；同 PID 16712 从 57 MB、567×340 启动窗转为大窗。复测 PID 14584，52.09 s 命中 HWND 131512，客户区 1646×1076 | WGC 1646×1080，DWM 1646×1077，回退 `PrintClient` 10.24 ms；`occluded=true`，未探测 DC | 1646×1076，解码 239、呈现 236，首帧约 3 s，丢包/NACK 0/0 |
| ANSYS WB v211 | 等待上限 95 s；`AnsysFWW` PID 14636 在 26.34 s 出现 HWND 197336 但 0×0，33.07 s 换成 131430，客户区 1008×729 | WGC 1024×768，DWM 1010×761，回退 `PrintClient` 46.61 ms；`occluded=true` | 1008×728，解码/呈现 88/88，首帧约 4 s，丢包/NACK 0/0 |

[已验证] `app_window.rs` 已剔除隐藏、最小化、cloaked 和空客户区。仅按进程名、非零句柄或内存大小无法判断主窗就绪。§9.2 还需分别处理附属窗不支持采集、实际外框与 DWM 可见边界不同两类问题，不应直接丢弃工具条或放宽表面越界检查。

#### 1.6 外置解码并发曲线

[已验证] 2 路 SID 19/20，3 路复测 SID 22/23/24；每路独立账号、RDP 桌面、夹具与 agent，`.31` 采样 `msedge` 数为 0，开发机每路一个独立 Edge。WGC 1080p、`fixed_slices=2 tuned_threads=Some(2) motion_qp=28 queue_depth=2`。每组 22 s，按第 4 秒后浏览器差值计算 FPS；CPU 为首路 agent 启动后 6–22 s 宿主均值，内存为同期最低可用量。轻档每秒只更新 300×45 区域内计数文字，含默认保活；P95 是帧呈现间隔，不是交互时延。

| 负载 | CPU | 可用 GiB | 各路解码 FPS | 各路呈现 FPS | 各路 P95 ms | 各路丢包数 | 各路 NACK |
|---|---:|---:|---|---|---|---|---|
|2 路轻|27.7%|33.13|5.6 / 5.6|5.3 / 5.3|242 / 327|0 / 0|0 / 0|
|3 路轻|26.6%|32.60|5.7 / 5.9 / 5.9|5.7 / 5.9 / 5.9|236 / 224 / 339|0 / 0 / 0|0 / 0 / 0|
|2 路持续|68.7%|33.06|24.5 / 26.2|17.8 / 18.2|206 / 200|29 / 93|181 / 204|
|3 路持续|85.7%|32.52|25.1 / 28.4 / 27.6|14.4 / 14.4 / 15.3|249 / 231 / 230|34 / 28 / 45|258 / 295 / 274|

[已验证] 首轮三路有报告缺失、取数超时，未拼接数据，延长收集等待后整组重跑。两轮结束后 `qwinsta` 均恢复到 0 Disc、1 Conn 和两个 Listen；临时账号、测试任务、agent、夹具、23465 监听均为 0。三路轻载短测通过；持续两路已低于每路 30 FPS，三路不宜再加压。§8.5 的重载 2–3 路、轻载 4–6 路不能作为安全容量。多路共用同一开发机及 VPN，未剥离 RDP 显示流、网络和客户端呈现瓶颈，长时安全上限 [未核实]。

原始数据：[19 路次采样表](2026-12-24-win2022-step1-samples.csv)（860 条，`edge` 为浏览器时间、`host` 为 agent 启动后时间、`agent` 为编码器累计时间，各自独立起点，空字段表示未采集）及[呈现间隔](2026-12-24-win2022-frame-intervals.csv)（毫秒，第二次呈现后起算，按空格分隔）。

### 9.8 Step 2 首轮修复及真机回归（2026-12-24）

[已验证] `wgc.rs` 视频启动时遇短边 ≤32 px 的非主窗，保留整个布局交由 GDI 合成，避免直接丢弃工具条。若 WGC 初始化尺寸不等于 DWM 可见框，仅当其精确匹配 `GetWindowRect` 且物理框包含可见框、可见框包含客户区时才继续。首版 `AF5F3240681B` 通过初始化但首帧 `WGC content size changed`，仍回退。再按实际 `ContentSize` 选择对应原点裁剪，保留纹理与客户区边界检查，未知尺寸仍回退。

[已验证] 离线 110 通过、0 失败、17 忽略；release 已部署 `.31`，回读 SHA-256 `9C3AC1763A6B421751AFEC5E59199585F23C1F7A7782BEC7741D5357B0350189`。恢复 Step 1 版本用 `portal-stream-agent.exe.1bf97ae692.bak`（`97462562B64D`），不是中间版 `.1d0af95225.bak`。

| 应用 | 实际窗口与后端 | 开发机 Edge 18 s 解码/呈现 | 丢包/NACK |
|---|---|---|---|
| AutoCAD 2025 | 主窗 66246，1043×27 的分层 `HwndWrapper` 触发整窗 GDI；主窗选 `WindowDc` 6.37 ms，`PrintClient` 395.20 ms、`PrintFull` 340.16 ms 为同次探测值 | 1920×1040，70/70 | 0/0 |
| ANSYS WB v211 | `AnsysFWW` 131862，物理 1024×768、可见 1010×761，WGC 无回退 | 1008×728，83/83 | 0/0 |
| COMSOL 6.0 | `comsol` 328434，52.12 s 见有效主窗，物理 1646×1080、可见 1646×1077，WGC 无回退 | 1646×1076，76/76 | 0/0 |

**未完成项**：AutoCAD 15 s 绑定时即使过滤附属窗仍为 0 帧。再测 `IsHungAppWindow`：10.33 s 主窗和附属窗均为 true，49.76 s 均恢复，延至 50 s 后绑定才成功；不可把固定等待写入产品。当前是测试端等待，不是运行时就绪检测。短边阈值是临时策略，其他工具条场景 [未核实]。全局 `WindowDc → WGC → PrintClient` 自动择优、工业模型交互、画面像素对齐和安全容量均未验收，2.1/2.2 不打勾。

[已验证] 两次部署中转均清理，`.31` 最终 `qwinsta` 无测试会话，临时账号、计划任务、测试进程、23465 监听均为 0；按本轮精确目录清单核验 `worker.ps1` 和结束标识，删除 `D:\PortalTemp` 下 19 个本轮目录（258 个文件），复查剩余 0。保留既有 `bench`、正式程序及备份，不涉及 §9.4 现网变更。

### 9.9 当前部署版多人并发复测（2026-12-24）

[已验证] `.31` 版本 `9C3AC1763A6B`，12 核、约 42 GiB，BalloonService 运行中，RDS 角色未安装；测试前开发机 ping 26/28 ms。独立 RDP 桌面均为 1920×1080，每路一套 WinForms 夹具、WGC agent 和开发机 Edge，主机采样 Edge 数 0。目标 60 FPS，Main CABAC、2s2t、QP 下限 28、队列 2。`full`/`low` 均持续绘制同一动画，分别输出 1080p/720p；`light` 每秒更新一次 300×45 区域内计数；`mix` 只有 r0 持续动帧，其余轻交互。没有加载工业模型，未经过门户，RDP 仍有显示流量，所有浏览器共用一台开发机和 VPN。

**有效组：** 每组浏览器运行 40 s；21 路次均收到完整报告，每路 WTS 采样状态均为 Active。FPS 取首个 ≥12 s 样本至末样本的呈现增量；CPU 均值/峰值和最低可用内存取首路 agent 启动后 12–38 s；P95/最大间隔取浏览器第二次呈现后全程回调间隔，非输入时延。丢包是 `packetsLost` 末值，NACK 为反馈计数，两者不能互相替代。下表混合组 FPS、P95、最大间隔仅列动帧路，NACK 为同组所有路合计；所有有效路的丢包末值均为 0。

| 负载 | CPU 均值/峰值 | 最低可用 GiB | 每路呈现 FPS | P95 ms | 最大间隔 ms | NACK |
|---|---:|---:|---|---|---:|---:|
| 4 轻 |35.2% / 68%|32.17|5.2 / 5.3 / 5.2 / 5.3|233 / 224 / 230 / 225|401|0|
| 1 动 + 2 轻 |53.3% / 63%|32.58|31.9|36.8|92|4|
| 1 动 + 3 轻 |69.5% / 78%|32.19|31.3|37.1|97|0|
| 2 动 1080p |76.4% / 85%|32.96|31.5 / 31.6|36.8 / 36.6|146|11|
| 2 动 720p |76.8% / 89%|33.12|27.6 / 31.7|37.7 / 36.8|3034|19|
| 3 动 1080p |98.5% / 100%|32.56|28.1 / 27.8 / 27.9|60.7 / 61.1 / 60.9|534|64|
| 3 动 720p |97.7% / 100%|32.57|25.3 / 25.5 / 25.1|70.3 / 66.5 / 72.5|140|20|

**异常同样保留：** 首轮 2 动 1080p 最长间隔 4.04 / 7.46 s，WinRM HTTP 400，重新连接取回报告并注销；另轮 720p 主桌面断开，复跑 1080p 报告 0/2 后终止。不能断言 HTTP 错误或桌面断开是卡顿的原因。三轻组浏览器报告 3/3，进程检查通过，但按文本提取会话状态失败，未纳入有效组。改用各桌面独立 WTS 采样后重测。有效双路 720p 仍出现一次 3034 ms 长间隔，不能仅看 P95 判断流畅。

[已验证] 三动两组 CPU 都触顶，未继续加压四动。相比 §9.7 及本轮异常数据，双动结果波动明显；不能把一次 31 FPS 当作稳定承诺，也不能据此认定新版提升幅度。四人一动三轻已通过 40 s 夹具短测，真实模型、不同终端、长时安全上限和网络瓶颈归属 [未核实]。

[逐路汇总 CSV](2026-12-24-win2022-concurrency.csv) / [采样与呈现间隔 JSON](2026-12-24-win2022-concurrency.json)：共 28 路次，`active` 21、`interrupted` 4、`process_check_only` 3。`wts` 每行依次为秒、会话 ID、状态（0 为 Active）。宿主数据只记录在 r0。已核对 28 路次标识及 P95。测试后 `qwinsta` 仅 0 Disc、1 Conn 和两个 Listen，临时账号、任务、测试进程、信令监听均为 0；本轮 17 个临时目录、229 个文件已清理，剩余 0。agent SHA-256 未变。

### 9.10 根因排查、Step 2/3 落地及全量真机复测（2026-12-25）

#### 根因实锤（均 `[已验证]`）

1. **旧夹具 32 FPS 上限**：`PortalAnimFixture.cs` 使用 `System.Windows.Forms.Timer(Interval = 16)` 且未调 `timeBeginPeriod(1)`，`.31` 实测仅 **`32.7 Hz`**（仅加 `timeBeginPeriod(1)`+`16 ms` 为 `40.7 Hz`，`timeBeginPeriod(1)`+`15 ms` 为 `64.0 Hz`），故 §9.7/§9.9 齐刷刷停在 ~31.7 FPS。
2. **真静止高 CPU 根因**：旧版在完全静止时仍以 `GDI 58.2 FPS` 空轮询 `BitBlt` + `8.3 MB` 扫描（agent `29%` 单核），`WGC` 则被 DWM 重复唤醒 `30.8 FPS`（WARP `EventPairLow` 线程占 `36.4%` 单核），叠加默认 `200 ms` 全帧保活（`4.59%` of 12C）。
3. **WGC 动帧 DWM 开销**：同机实测 `WGC` 动帧导致 `dwm.exe` 达 **`66.8%` 单核**（而 `GDI WindowDc` 仅 **`1.6%` 单核**）；同时 `gdi_capture_breakdown` 显示 `WindowDc` 动帧 `27–36 ms` 中 `EnumWindows` 仅 `0.06–0.25 ms`、`8.3 MB` 拷贝仅 `1.0–1.8 ms`，**92% 耗时在 `BitBlt(GetDC) + GdiFlush` 与重绘争用窗口表面**（静止仅 `4.2–5.4 ms`）。
4. **瓦片模式 PLI 忙等 Bug（已当场修复）**：首版屏蔽 `refresh_due` 后漏改 `wait_timeout_while` 谓词，导致 `rtcp_refresh=1, handled_refresh=0` 空转吃满 1 核（`7.06%`）。补 `tile_mode_active || !feedback.has_pending(handled_refresh)` 后即刻回落至 **`0.37%`（0.04 核）**。

#### 已落地改动与验证状态

- **离线验证 `[已验证]`**：Rust `--bins` **`111 passed; 0 failed; 17 ignored`**；JS 单测（含新增 `tests/test_stream_tile.mjs`）**`11/11 passed`**。
- **`.31` 现部署版本 `[已验证]`**：`D:\PortalRtcApps\agent\portal-stream-agent.exe` = **`BC0E852167849B5BCCB0006040BC4416917372B381F325E5030848F0CA3C8433`**（`16,969,728 B`，回滚备份 `.9c3ac1763a6b.bak`）。
- **核心能力（均带回退开关）**：输入唤醒静止降频（`PORTAL_STREAM_IDLE_BACKOFF=1|0`，`60→10→4→2 Hz`，非输入小变化保 10 Hz）、`WGC` 超时跳过 + 排空取最新帧 + `SystemRelativeTime` 去重、通用 `!IsHungAppWindow` 就绪等待（60 s）、Build ≥20348 默认 `auto`（`WindowDc → WGC → PrintClient/Full`，`PORTAL_STREAM_CAPTURE=gdi|wgc|auto`）、`portal-tile-v1` `64×64` 无损瓦片动静分离（`PORTAL_STREAM_TILES=0` 回退，阈值默认 `12%`）、编码前 `PacketSlotBudget` 包级准入（`PORTAL_STREAM_MAX_QUEUE_PKTS` 默认 `96`）、`YUV` env `OnceLock` 缓存与直采冗余 `PatBlt` 跳过。

#### 并发与单路前后对比（`BC0E85216784`，开发机 Edge，`server_edge=0`）

| 场景（独立 1080p RDP 桌面） | 之前整机均值/峰值（§9.9） | 现在整机均值/峰值 | agent 合计 CPU | 呈现 FPS / P95 ms | 丢包 / NACK | 瓦片 / 编码表现 |
| --- | ---: | ---: | ---: | --- | ---: | --- |
| 真静止 `1` 路（`s_idle_tile`） | agent `4.59%`（§9.7） | `5.4% / 15.2%` | **`0.37% (0.04C)`** | — | `0 / 0` | `encoded=1`，后续 0 编码，首帧 `64.8 KB` 无损 |
| 轻交互 `1` 路（`s_light_tile`） | ~`4.6%` agent | **`2.5% / 2.9%`** | **`1.70% (0.20C)`** | — | `0 / 0` | `encoded=1`，每次 1080p 更新 **`539 B`** 无损 |
| 单路 60 Hz 动帧 `2s2t` | — | `24.7% / 34.0%` | `12.39% (1.49C)` | `32.4 / 48.5` | `0 / 0` | `WindowDc`，`2.28 Mbps`，`0` PLI |
| 单路 60 Hz 动帧 `4s4t` | — | `20.6% / 23.8%` | `12.42% (1.49C)` | `30.9 / 42.2` | `0 / 0` | `WindowDc`，`2.37 Mbps`，`0` PLI |
| **`4` 路轻交互（`m_light4`）** | `35.2% / 68%` | **`23.2% / 34.5%`** | **`7.25% (0.87C)`** | — | `0 / 0` | 4 路均 `encoded=1`，`25–27` 帧仅 `77–81 KB` |
| **`1` 动 + `3` 轻（`m_mix4`）** | `69.5% / 78%` | **`38.5% / 54.2%`** | **`16.28% (1.95C)`** | 动 **`25.65 / 60.4`** | `0 / 0` | 均值降 **31 pp**（约省 **3.7 核**） |
| **`2` 路持续动帧（`m_full2`）** | `76.4% / 85%` | **`62.2% / 87.0%`** | `22.07% (2.65C)` | `25.9, 25.1 / 72.6, 66.7` | `0 / 0` | NACK `11 → 0`，`1.68 Mbps/路` |
| **`3` 路持续动帧（`m_full3`）** | `98.5% / 100%` | **`62.0% / 81.7%`** | `32.81% (3.94C)` | `23.1, 23.3, 24.1 / 54.7–60.5` | `0 / 0` | 均值降 **36.5 pp**（省 **4.4 核**），NACK `64 → 0` |

原始汇总：[2026-12-25-win2022-opt-results.json](2026-12-25-win2022-opt-results.json)。

#### 3 款工业软件 `auto` 回归（`72253DF7F4F8`，启动阶段实测）

- **AutoCAD 2025**（故意于 `2.2 s` 未响应期绑定）：`!IsHungAppWindow` 自动等到主窗就绪（无 `0x80070057`、无固定 sleep），命中 `WindowDc + portal-tile-v1`（`1.53 MB` 无损整帧），稳态静止采集 `2.00 Hz`（`0.15%` of 12C），`0` NACK。
- **ANSYS WB v211**：直接命中 `WindowDc` `4.18 ms`（vs `PrintClient 58.54 ms`、`PrintFull 102.97 ms`，快 **24.6×**），稳态静止采集 `2.00 Hz`（`0.12%` of 12C），`0` NACK。
- **COMSOL 6.0**：`1.2 s` 时先绑定 `567×340` 启动窗（非 hung），`WGC` 返回 `0x80070057` 后退 GDI 保活未崩；后续可补“主窗 `hwnd` 切换时重新探测 `WindowDc`”。

#### 清理状态与剩余待办（均 `[未核实]` / 待授权）

- **清理 `[已验证]`**：`.31` 最终 `qwinsta` 仅 `services/console/Listen`，`w22_*` 临时账号 `0` 个，`23470–23490` 监听 `0` 个，临时压测脚本与日志已删除。
- **仍待推进**：① **Step 4.1**：待真实 `.mph`/`.wbpj` 3D 模型就绪后，部署便携 `Mesa llvmpipe` 至 `D:\PortalRtcApps\mesa\`（本地已缓存于 `output\cpu-validation-20261212\mesa\x64\`）并与 `d3d10warp.dll` 做 3D 视口 ABBA；② **Step 4.2**：需用户单独授权后在 `.93` 新增隔离灰度应用指向 `.31` 实测 VPN 并发带宽归属；③ **COMSOL 主窗切换重探测**、**持续动帧 `BitBlt` 35–49 ms 争用优化**、**弱网阶梯压测 / 长时稳定性浸泡**、以及 **§9.5 运维合规项**（关 `BalloonService`、切高性能电源、火绒白名单、正版 `RDS-RD-Server` + CAL 替换 `RDPWrap-v1.6.2`）。

### 9.11 DWM 隔离 `WindowDc`、瓦片滞回、便携 Mesa 部署与 `58.5 FPS` / 3 路 `111 FPS` 实测（2026-12-26）

#### 新查明并根治的 4 项根因（`21AA0DD5F89B85CB518E8F78A1A674A2E4559755A0290CA44B67AB36B451E9DE`）

1. **`CapBench` 证伪“GDI `BitBlt` 自身慢”**：在 `.31` 同一份 60 Hz `FixFast.exe` 上实测，`BitBlt(GetDC(hwnd)) + GdiFlush` 均值仅 **`6.01 ms`**（`p95=9.34 ms`、`diffs=39/39`），`GetWindowDC` 为 `5.67 ms`，`DDB+GetDIBits` 为 `8.61 ms`，而 **`ScreenDC` 反而高达 `31.76 ms`**、`PrintClient` 为 `39.09 ms`（max `153.02 ms`）、`PrintFull` 为 `42.38 ms`。
2. **`Shell_TrayWnd` 误遮挡 + WGC 3 s 停顿**：`.31` 桌面 Z 序常驻 `Shell_TrayWnd`（`[0,1040-1920,1080]`）和 `ServerManager`（`[130,130-910,610]`），导致全屏窗口常被标为 `occluded=true (occ_total=1)`，进而跳过 `WindowDc` 走 `PrintClient`，再触发 WGC 晋升后的 **`3.05–3.08 s` 沉默超时（`max_gap=3054–3079 ms`）**。
3. **像素级 DWM 隔离实证**：在 `.31`（Build `20348.6019`）将品红全屏窗置于置顶绿窗与任务栏下方，实测 `BitBlt(GetDC(hwnd))` 三点采样均返回纯应用像素：`Clear(500,500)=RGB(255,0,255)`、`UnderFgGreen(250,250)=RGB(255,0,255)`、`UnderTaskbar(500,1060)=RGB(255,0,255)`。据此仅在 Server 2022+（`build >= 20348`）默认开启 `allow_occluded_dc`（提供 `PORTAL_STREAM_ALLOW_OCCLUDED_DC=0` 一键回退；Server 2019 保持 fail-closed；`accept_window_dc` / `should_demote_window_dc` 仍与 `PrintWindow` 校验内容覆盖率）。
4. **动帧误降级 + 瓦片抖动 + 线程配额**：修复 `accept_window_dc` / `should_demote_window_dc` 区分“真实内容缺失”与“40–90 ms 探测跨度内的正常动画位移”，周期复核拉宽至 `600` 帧并消除 `WindowDc` 分支重复 `GdiFlush()`；加入 `TILE_ENTER_STREAK=10`（约 `160 ms`）滞回消除慢速转向瓦片抖动与误触发 `100 ms` 退避睡眠；`mesa_injector.rs` 改调 `recommended_mesa_threads`（预留 2 核）；`webrtc_session.rs` 将弃用 `fetch_update` 换为 `try_update`。

离线验证 `[已验证]`：`cargo test --offline --features present-lab,rgb-temporal,wgc-window --bins` **`111 passed; 0 failed; 17 ignored`**（`0.79 s`），release 构建 `56.67 s`；原始数据见 [2026-12-26-win2022-v2-opt-results.json](./2026-12-26-win2022-v2-opt-results.json)。

#### 单路、弱网准入与 2–4 路独立桌面并发对比（`1920×1080`，开发机 Edge 解码，`server_edge=0`）

| 场景 | §9.9 基线（`b089f2b`） | §9.10 上版（`BC0E85216784`） | **本轮新版（`21AA0DD5F89B`）** | 丢包 / NACK / PLI |
| --- | --- | --- | --- | ---: |
| 单路静止（`s_idle_tile`） | agent `4.59%`（§9.7） | CPU `5.4%` / agent `0.37%` | CPU **`0.7% / 1.6%`**，agent **`0.45% (0.05C)`**，`64.8 KB` 瓦片 | `0 / 0 / 1` |
| 单路 1 Hz 轻交互（`s_light_tile`） | ~`4.6%` agent | CPU `2.5%` / agent `1.70%` | CPU **`1.2% / 1.5%`**，agent **`0.92% (0.11C)`**，`WindowDc 4.87 ms` | `0 / 0 / 1` |
| 单路 60 Hz 纯 H.264（`s_m60_4s4t_t0`） | ~`31 FPS` | `30.9 FPS`，`p95 42.2 ms` | **`58.42 dec / 58.50 pre FPS`**，**`p95 24.3 ms`**，`max_gap 90.7 ms`，CPU **`21.2%`**（agent `1.61C`） | **`0 / 0 / 0`** |
| 单路 60 Hz 开瓦片（`s_m60_4s4t_t1`） | — | `31 FPS`（抖动 `57` 瓦片） | **`54.58 dec / 52.67 pre FPS`**，`p95 30.4 ms`，CPU `26.7%`，**`tile_frames=0`** | **`0 / 0 / 0`** |
| 单路 60 Hz `2s2t` 开瓦片（`s_m60_2s2t_t1`） | — | `32.4 FPS`，`p95 48.5 ms` | **`47.08 dec / 47.17 pre FPS`**，`p95 36.4 ms`，`max_gap 72.6 ms`，CPU `22.2%`，`tile_frames=0` | **`0 / 0 / 0`** |
| 弱网准入压测（`1.2 Mbps` / `Q=32`） | 未测 | 未测 | **`21.67 dec / 20.92 pre FPS`**，`1.113 Mbps`，**`pkt_admission_skips=197`** | **`0 / 0 / 0`** |
| **2 路 1080p 动帧（`m_full2_v2`）** | `76.4% / 85%`，`31.5 / 31.6 FPS`，NACK `11` | `62.2% / 87%`，`25.9 / 25.1 FPS`，`p95 72.6 / 66.7` | CPU **`63.1% / 87.0%`**，**`40.00 / 38.17 FPS`**，**`p95 42.4 / 42.4 ms`** | **`0 / 0 / 0`** |
| **3 路 1080p 动帧（`m_full3_v2`）** | `98.5% / 100%`，`27.8–28.1 FPS`，NACK `64` | `62.0% / 81.7%`，`23.1–24.1 FPS`，`p95 54.7–60.5` | CPU **`68.8% / 80.2%`**，**`33.56 / 37.33 / 40.33 FPS`（总计 `111.2 FPS`）**，**`p95 36.7–42.3 ms`** | **`0 / 0 / 0`** |
| **4 路混合（1 动 + 3 轻，`m_mix4_v2`）** | `69.5% / 78%`，`25.65 FPS` | `38.5% / 54.2%`，`25.65 FPS` | CPU **`34.1% / 53.9%`**（agent `1.99C`）；动帧端 **`encoded=709 / 15.06 s ≈ 47.1 FPS`**，3 路轻交互各 `16–17` 瓦片共 `74.5–77.1 KB`（注：该组并发读取 `v2_reports.json` 尾部触发 `Extra data`，未拿到 Edge 端汇总） | agent `nack=0` |

#### 便携 Mesa3D 部署与 3 款真实工业软件验证（`[已验证]`）

- **便携 Mesa3D**：已从本地缓存（只读）通过 `.93` 临时中继校验 SHA-256 部署至 `.31` `D:\PortalRtcApps\mesa\`（`opengl32.dll` `2AE2472A335B...`、`libgallium_wgl.dll` `8F6A0670AAF7...`，**未修改全局 `MSOGL`**）；`portal-stream-agent.exe --probe-only --mesa-dir D:\PortalRtcApps\mesa` 返回 `os_build=20348`、`recommended_capture_backend="auto"`、`recommended_mesa_threads=8`、`mesa_llvmpipe_gl45=true`。
- **AutoCAD 2025（`chroma.dwg`）**：`1920×1040` 主窗命中 **`WindowDc 5.98 ms`**（vs `PrintClient 312.36 ms` / `PrintFull 400.36 ms`，快 **`66.9×`**），稳态 `portal-tile-v1` `1` 帧无损（`947 KB`），`rtcp_nack=0`；实际加载 `dxgi/d3d11/D3D12` 与 `System32\OPENGL32.dll`。
- **ANSYS WB v211**：`1920×1017` 主窗命中 **`WindowDc 5.48 ms`**（vs `PrintClient 124.37 ms` / `PrintFull 154.97 ms`，快 **`28.3×`**），稳态 `tile_frames=5`（`483 KB`），`rtcp_nack=0`；实际加载自带 `OSMESA32.dll` / `MESAGL32.dll` / `MesaGLU32.dll` 及 `d3d10warp.dll` / `d3d11.dll`。
- **COMSOL 6.0（`capacitor_fringing_fields.mph`，默认 vs `PATH` 注入 Mesa）**：`auto_capture` **已验证可在启动窗切换至 `1936×1052` 主窗时自动重探测**，且因 WPF DX9 表面与 `GetDC` 差异 **`diff_dc=81.1%`**（`dc_ms=34.7–41.3 ms`），正确拒绝 `WindowDc` 并稳态运行于 `PrintClient`（`layers_ms=12.16–16.67 ms`），`tile_frames=2`（`211–259 KB`），`rtcp_nack=0`。**诚实模块核验**：默认与 `mesa=1` 均加载 `csgraphics_wpf_dx9.dll` + COMSOL 自带 `lib\win64\osmesa.dll`，未加载 `D:\PortalRtcApps\mesa\libgallium_wgl.dll`（仅在后续强制 `-3drend ogl` 并做真实 3D 旋转时才有意义对比）。注：本轮 `cae2_mesa_results.json` 未拿到 Edge 尾部统计（`edge: null`），上述为 `.31` agent 实测指标。

#### 清理状态与剩余待办

- **清理 `[已验证]`**：`.31` `qwinsta` 仅 `services/console/Listen`，`w22_*` 账号 `0` 个，`23470–23490` 监听 `0` 个，临时压测脚本/日志/进程已全部清除（保留 `D:\PortalRtcApps\agent\portal-stream-agent.exe` `21AA0DD5F89B...` 与 `D:\PortalRtcApps\mesa\`）。
- **剩余项**：① **Step 4.2（待用户授权）**：在 `.93` 新增 1 个隔离灰度应用指向 `.31`，实测端到端 VPN 浏览器体感与 2 用户同时拉流带宽归属；② **真实 3D 模型交互旋转 ABBA**：测试 COMSOL `-3drend ogl` 与便携 Mesa3D vs 自带 `osmesa.dll` / `WPF DX9`，并补采 `m_mix4_v2` 与 3 款 CAE 的 Edge 尾部 JSON；③ **可选微优化**：H.264 持续动帧期间隔帧扫描瓦片（当前 `s_m60_4s4t_t1` 比 `t0` 多约 `0.45C`）；④ **§9.5 运维合规项**（关 `BalloonService`、切高性能电源、火绒白名单、正版 `RDS-RD-Server` + CAL 替换 `RDPWrap-v1.6.2`）。

### 9.12 为何 2019 → 2022 初期未见质变，及 v3 编码前沿 / `166 FPS` 3 路 / `.93` 端到端 `90 FPS` 实测（2026-12-26）

#### 根因分析：为什么换到 Server 2022 初期没有“质变”（均 `[已验证]`）

1. **核心数少了 62.5%**：`.108`（Server 2019 `17763`，`kvm64` 仅 SSE2/SSE3）是 **32 vCPU**；`.31`（Server 2022 `20348.6019`，`Xeon E5-2640 v4 @ 2.40GHz`，AVX2 已开）只有 **12 vCPU**。按总算力算，`.31` 只有 `.108` 的 `37.5%` 核数，靠单核 AVX2 才能追平并反超。
2. **正式门户当时根本没切到 `.31`**：`.93` 数据库 `remote_app` 中 `id=4`（`lsrun`）、`5`（`ElmerGUI`）、`6`（`Fluent 2022 R2`）、`7`（`freecad`）全部仍指向 `10.0.9.108:3389` 且 `stream_agent_id=None`。
3. **无 GPU / 无硬件编码器**：Server 2022 本身不增加 NVENC/QSV 或 3D GPU。`WGC` 走 `WARP` 在动帧时仅 `dwm.exe` 就吃掉 `66.8%` 单核并伴随 `3 s` 沉默超时；工业软件 3D 视口仍靠软件光栅化（自带 `osmesa.dll` / `WPF DX9`）。
4. **旧代码硬编码 `60 FPS` 上限与瓦片热路径开销**：`webrtc_session.rs:cpu_frame_rate` 将非 temporal 通道锁在 `60 Hz`；同时 H.264 持续动帧期每帧仍做瓦片扫描与 LZ4 压缩。

#### v3 代码改动与离线验证（`.31` 现部署 SHA-256 = `E2940C7D202082C12BC753F0E2EA6B273A8D2F6E7B96FDCB61CEA379C9DDC635`）

- **`stream-agent/src/openh264_tuned.rs`**：
  - 新增 `screen_content: bool`（`PORTAL_STREAM_USAGE=screen|camera`，默认 `camera`），`screen` 模式切至 `SCREEN_CONTENT_REAL_TIME` 并开启 `bEnableSceneChangeDetect`。
  - 新增 `deblocking_idc: i32`（`PORTAL_STREAM_DEBLOCKING=0|1|2`，Build ≥ `20348` 默认 `DEBLOCKING_IDC_1` 关闭环路去块滤波，旧版默认 `0` 保持 `.108` 基线不变）。
  - 新增 `#[ignore]` 1080p 编码前沿基准 `bench_openh264_frontier_1080p`。
- **`stream-agent/src/webrtc_session.rs`**：
  - `cpu_frame_rate` 支持 `PORTAL_STREAM_MAX_FPS`（钳制 `5..=144`，默认仍为 `60`）。
  - `encode_tile_batch` 新增 `skip_compress: bool`：在 `small_tile_streak + 1 < TILE_ENTER_STREAK` 且非瓦片态时不执行无用的 LZ4 压缩。
  - 新增 `motion_tile_cooldown: u8`：持续 H.264 动帧期间跳过 3 帧冗余扫描，探测帧采用 `SampleMode::RotatingQuarter`。
  - 启动日志补充输出 `screen_content`、`deblocking_idc`、`target_fps`。
- **离线验证 `[已验证]`**：`cargo test --offline --features present-lab,rgb-temporal,wgc-window --bins` **`111 passed; 0 failed; 18 ignored`**；release 构建成功。原始数据：[2026-12-26-win2022-v3-frontier-results.json](./2026-12-26-win2022-v3-frontier-results.json)。

#### 本机 OpenH264 1080p 编码前沿扫描（`bench_openh264_frontier_1080p`，`[已验证]`）

| 档位 | 中位编码耗时 | P95 耗时 | 平均帧大小 | 折算 60 FPS 码率 |
| --- | ---: | ---: | ---: | ---: |
| `cam_cabac_d0_4s4t_q28` | `1.09 ms` | `1.54 ms` | `3,306 B` | `1.59 Mbps` |
| **`cam_cabac_d1_4s4t_q28`** | **`0.92 ms`（`-16%`）** | **`1.12 ms`（`-27%`）** | `3,313 B` | `1.59 Mbps` |
| `cam_cavlc_d1_4s4t_q28` | `0.88 ms` | `1.22 ms` | `4,161 B`（`+26%`） | `2.00 Mbps` |
| `scr_cabac_d0_4s4t_q28` | `5.77 ms` | `6.60 ms` | `1,088 B` | `0.52 Mbps` |
| `scr_cabac_d1_4s4t_q28` | `5.82 ms` | `6.70 ms` | **`1,076 B`（`3×` 更省）** | **`0.52 Mbps`** |

#### `.31` 真机 v3 基准与 3 路 1080p 并发（开发机 Edge 解码，`server_edge=0`，`[已验证]`）

| 场景（`1920×1080`） | 整机 CPU 均值 / 峰值 | agent 核数 | Edge `dec / pre` FPS | `p95 / max_gap` (ms) | 码率 (Mbps) | 丢包 / NACK / PLI | 纯编码均值 (不含 YUV) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `f_60_d0_t1`（去块 `0`） | `33.5% / 64.0%` | `1.97C` | `50.36 / 50.45` | `24.3 / 1060.3` | `3.086` | `0 / 0 / 0` | `8.01 ms` |
| `f_60_d1_t1`（去块 `1`） | `33.6% / 66.8%` | `1.85C` | `51.36 / 51.36` | `24.3 / 636.2` | `3.035` | `0 / 0 / 0` | `7.53 ms` |
| **`f_120_d1_t1`（`MAX_FPS=120`）** | **`28.0% / 35.2%`** | **`1.79C`** | **`59.38 / 59.31`** | **`24.2 / 66.5`** | `3.492` | `0 / 0 / 0` | **`6.79 ms`（≈ `147 FPS`）** |
| `f_60_screen_t1`（`screen` 模式） | `34.0% / 60.9%` | `1.99C` | `31.73 / 31.64` | `48.4 / 902.9` | **`1.849`（`-39%`）** | `0 / 0 / 0` | `24.49 ms` |
| **`m_full3_d1_4s`（3 路×4 slice）** | `80.2% / 87.9%` | `6.39C` | **`58.00 / 53.41 / 54.59`（合计 `166.0`）** | **`24.3–24.4` / `84.5–272.7`** | `2.25–3.05` | **`0 / 0 / 0`** | `9.03–9.59 ms` |
| **`m_full3_d1_2s`（3 路×2 slice）** | **`70.1% / 73.8%`** | **`6.36C`** | **`55.41 / 55.06 / 55.53`（合计 `166.0`）** | **`30.2–30.3` / `78.7–96.9`** | **`3.02 / 3.02 / 3.02`** | **`0 / 0 / 0`** | `12.12–12.33 ms` |

- 相对 §9.9 基线（3 路 1080p `27.8–28.1 FPS`、CPU `98.5% / 100%`、NACK `64`），`m_full3_d1_2s` 实现 **总帧率 `+100%`（`83 → 166 FPS`）、CPU 均值 `-28.4 pp`、峰值 `-26.2 pp`、NACK `64 → 0`**。

#### VPN 双流带宽归属、COMSOL 3D 核验与 `.93:8880 → .31` 端到端实测（`[已验证]`）

- **VPN 双流带宽归属（`.31 → 开发机`）**：`solo_A = 28.59 Mbps`、`overlap_A = 16.50 + overlap_B = 12.88 = 29.38 Mbps`、`solo_B = 29.40 Mbps`，判定为 **共享约 `29.4 Mbps` 管道**（足以承载约 8–9 路 `3 Mbps` 1080p `camera` 流或约 15 路 `screen` 低码率流；并发真正天花板在服务器 CPU 与 3D 软件渲染，不在 VPN）。
- **COMSOL 6.0 模块核验（`comsol_3d_orbit_31`）**：
  - `comsol_dx9_def`（等待 28 s 过短，未出主窗）加载 `d3d9.dll` + `csgraphics_wpf_dx9.dll` + 自带 `osmesa.dll`。
  - `comsol_ogl_sys` 与 `comsol_ogl_mesa` 在传入 `-3drend ogl` 后均弹出 `627×88` 提示窗，且**仍硬加载 `C:\Windows\SYSTEM32\OPENGL32.dll` + 自带 `lib\win64\osmesa.dll`**，未走 `PATH` 上的 `D:\PortalRtcApps\mesa\`。
- **真实 `.93:8880` Portal → `.31` 端到端 WebRTC E2E（临时管理灰度 `w22-gray-31`，`PORTAL_STREAM_MAX_FPS=120`，`deblocking_idc=1`，`4s4t`）**：
  - **Edge 解码 / 呈现**：`1920×1080`、**`dec_fps=90.09` / `pre_fps=76.73`**、**`p95=18.5 ms`**、`max_gap=55.2 ms`、**`loss=0 / nack=0 / pli=0`**、**`mbps=3.587`**、**`rtt_ms=28`**（向后兼容 `.93` 2026-12-19 旧 Portal，无 `"PTL1"` 时自动纯 H.264 推流）。
  - **`.31` Agent**：`WindowDc dc_ms=4.30 ms`、`encoded=885 / 10 s`、`overwritten=156`、`capture=7.24 ms/f`、`encode=8.92 ms/f`（含 YUV）。

#### 清理状态与下一步（`[已验证]`）

- **清理 `[已验证]`**：`.31` `qwinsta` 仅 `services / console / Listen`，`W22_USERS:0`，`LISTEN:0`，保留 `portal-stream-agent.exe`（`E2940C7D2020...`）与 `D:\PortalRtcApps\mesa\`；`.93` `remote_app` 核对仅剩生产行 `id=4,5,6,7`（均指向 `10.0.9.108`，`stream_agent_id=None`），临时灰度行 `8/9` 已清除。
- **可选后续**：① 延长 COMSOL `dx9` 加载等待至 `45 s+` 补测真实 3D 模型旋转帧率；② 多会话（`3+`）时自动降为 `fixed_slice_count=2` 以节省 `~10 pp` CPU（`70.1%` vs `80.2%`）；③ 可选 A/B 测试本地已缓存 `libx264-164.dll`（`ultrafast/zerolatency/AVX2`，注意 GPL 边界仅作 opt-in）；④ §9.5 运维合规项（关 `BalloonService`、高性能电源、火绒白名单、正版 `RDS-RD-Server` + CAL 替换 `RDPWrap-v1.6.2`）及就绪后切换灰度业务。

### 9.13 正式门户接入 `.31`、死代码清零、`portal-tile-v1` 解蔽与全链路 E2E 实测（2026-12-26）

#### 接入前 L1–L4 实测卡点（均 `[已验证]`）

1. **`.31` 实际 RDP 端口为 `7301`（非 `3389`）**：`TermService`（PID `4680`）监听 `0.0.0.0:7301`；`.93 → .31` 直连 ping `1.18 ms`。
2. **已装工业软件差异**：`.31` 实装 **COMSOL 6.0**、**ANSYS v211**（`RunWB2.exe` + `fluent.exe`）、**AutoCAD 2025**；**未装** `lsrun`、`ElmerGUI`、`Fluent 2022 R2 (v222)`、`FreeCAD`。因此保留 `.93` 上原 `.108` 的 **`id=4,5,6,7` 不动**作为保底，新增 **`id=10,11,12,13`** 正式接入 `.31:7301`。
3. **`.93` 门户缺少新版前端**：原容器 `/app/frontend/js/` 无 `stream-tile.js` 与 `stream-recovery.js`，且 `stream-client.js` 为 `Dec 22` 旧版（`501e0792...`）。
4. **`PortalFreeCADLauncher.cs` 旧代码遮蔽 `portal-tile-v1`**：首轮正式链路实测发现 `PORTAL_STREAM_HYBRID_RGB=1` 硬编码使 `.31` 仍走旧整帧 `portal-still-rgb-v1`（`41–110 KB`），遮蔽了新版 `portal-tile-v1`；同时 `RUST_LOG=info` 被 `dtls::handshake` `Unsupported Extension Type` 刷屏。
5. **硬件基线（暂不调核）**：`.31` 当前 `12C` `E5-2640 v4`（AVX2）、RAM `42 GiB`（空闲 `35.7 GB`）、`C:` 空闲 `13.96 GB`、`D:` 空闲 `504.48 GB`；已切换系统电源至 **高性能（`8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c`）**。

#### 代码优化、死代码清理与部署状态（`[已验证]`）

- **零警告死代码清理**：将仅单测使用的 `synthetic_frame`（`capture.rs`）、`offset_dynamic`（`present_lab.rs`）、`build_app_launch_env`（`mesa_injector.rs`）、`TierChangeEvent` / `on_hw_encoder_fault`（`pipeline.rs`）、`fixed_slice_count`（`openh264_tuned.rs`）、`switch_h264_qp`（`webrtc_session.rs`）收归 `#[cfg(test)]`（零运行时体积与开销）。
- **多会话自适应切片与热路径减负**：
  - `app_window.rs` 新增 `count_running_agent_processes()`（复用既有 `CreateToolhelp32Snapshot` FFI，零新增依赖）；`openh264_tuned.rs` 新增 `adaptive_fixed_slice_count()`：Build ≥ `20348` 且核数 ≥ `8` 时，`active_agents * 4 < logical_cores` 选 **`4` slice**，否则自动降为 **`2` slice**（`12C` 下 `1–2` 路 `4` slice、`3+` 路 `2` slice；未来扩容至 `24C/32C` 后自动放宽）。
  - `webrtc_session.rs` 在 `motion_tile_cooldown` 跳探帧期间跳过 `dirty_area_lower_bound` 8.3 MB 冗余扫描，直接记 `dirty = 1.0`，第 4 帧由 `RotatingQuarter` 复核。
  - `PortalFreeCADLauncher.cs` 补齐 `stream-max-fps.txt`、`stream-deblocking.txt`、`stream-usage.txt`、`stream-tiles.txt`、`stream-idle-backoff.txt`、`stream-fixed-slices.txt`、`stream-capture.txt`、`stream-hybrid-rgb.txt` 可选转发，并将 `RUST_LOG` 收敛为 `info,dtls=error,webrtc_mdns=error`。
  - `frontend/stream.html` 缓存版本号更新为 `?v=w22tile1`。
- **离线验证**：`cargo build --offline --release --features present-lab,rgb-temporal,wgc-window` **0 警告**；`cargo test --offline --features present-lab,rgb-temporal,wgc-window --bins` **`111 passed; 0 failed; 18 ignored`**（`0.74 s`）；`node --test tests/test_stream_tile.mjs` **`1/1 pass`**。
- **`.31` 正式部署（`C:\ProgramData\NercarPortal\`）**：
  - `portal-stream-agent.exe` = **`D87B1575B7F86EABDC6E3C3B1EF09893ECC8CFE61BF1D60A1B573555D2088FD6`**（同步 `D:\PortalRtcApps\agent\`）。
  - 配置：`stream-portal-url.txt=ws://10.0.9.93:8880`、`stream-max-fps.txt=120`、`stream-deblocking.txt=1`、`stream-idle-backoff.txt=1`、`stream-tiles.txt=1`、`stream-hybrid-rgb.txt=0`（不设 `stream-fixed-slices.txt`，走自动 `4→2` 切片）。
  - 4 个 `MANAGED_APP`（`-SupervisedReclaim -DisposableJob`）启动器及 `TSAppAllowList` 原生+侧车双别名已注册。
- **`.93` 正式门户部署（备份于 `/data/nercar-portal/backups/win2022-cutover-20261226/`）**：
  - 已更新容器 `/app/frontend/stream.html` 与 `stream-client.js`、`stream-tile.js`、`stream-recovery.js`（均 HTTP `200`）。
  - `/app/config/config.json` `sidecar_alias_map` 合并为 8 项（保留 `.108` 原 4 项，新增 `.31` 4 项）。
  - `remote_app` 新增 `id=10,11,12,13`（均指向 `10.0.3.31:7301`、`max_fps=120`、`stream_engine='auto'`、授权 `admin`/`test`），已清空 `token_cache`。

#### 真实 `.93:8880 → .31:7301` Playwright Edge 全链路验收（`[已验证]`）

原始汇总：[2026-12-26-win2022-prod-e2e-results.json](./2026-12-26-win2022-prod-e2e-results.json)。

| `app_id` / 应用 | 首帧耗时 (s) | 主窗分辨率 | 采集路径 (`dc_ms` vs `PrintClient / PrintFull`) | `portal-tile-v1` | 稳态 `encoded_count` | `rtcp_nack` | `RTT` (ms) |
| --- | ---: | ---: | --- | --- | --- | ---: | ---: |
| `10` COMSOL 6.0 (2022) | `41.69`（主窗 `71.98`） | `1616×874` | `WindowDc 4.07 ms` vs `9.20 / 55.81 ms`（`13.7×`） | `true`（`2` 帧，`171.9 KB`） | `20 → 20 → 20`（`0` 编帧） | `0` | `27` |
| `11` Workbench 2021 R1 (2022) | `41.79` | `1600×840` | `WindowDc 3.44 ms` vs `49.97 / 87.87 ms`（`25.6×`） | `true`（`5` 帧，`662.1 KB`） | `13 → 13 → 13`（`0` 编帧） | `0` | `28` |
| `12` Fluent 2021 R1 (2022) | **`9.35`** | `1600×840` | `WindowDc 3.45 ms` vs `7.83 / 34.33 ms`（`9.9×`） | `true`（`1` 帧，`400.3 KB`） | **`4 → 4 → 4`**（`0` 编帧） | `0` | `29` |
| `13` AutoCAD 2025 (2022) | **`10.41`** | `1600×862` | `WindowDc 3.93 ms` vs `259.55 / 443.97 ms`（**`113×`**） | `17` 帧（`670.4 KB`，切换期回视频） | `5 → 16` | `0` | `28` |

- **已知非阻断现象（如实记录）**：
  - 4 个应用页面均 `page_errors=[]`，但隐藏 Guacamole iframe 自带 `404 .../sharingProfiles` 与 `RawAudioRecorder.bind` `TypeError` 及 `unload` 策略提示（非自研前端代码）。
  - AutoCAD 2025 截图可见一个 `System.ComponentModel.Composition` `0x80004003 (E_POINTER)` 弹窗（疑似 `WorkingDirectory=U:\` 或前次强杀后恢复态触发，后续单独核验）。
- **运维/后续待办**：
  - `[运维/云管卡点]`：`.31` 后续按需调整 CPU 核数、关闭 `BalloonService`、清理 `C:` 空间（当前余 `13.96 GB`）、正式放量前用正版 `RDS-RD-Server` + CAL 替换 `RDPWrap-v1.6.2`。
  - `[代码/验证后续]`：核验 AutoCAD `0x80004003` 弹窗原因；带真实 3D `.mph`/`.wbpj` 模型压测 `.31` 正式门户下的旋转帧率与多人并发（验证 `active_agents>=3` 自动 `2 slice`）；将 `feat/win2022-streaming` 合并回发布镜像分支，防止 `.93` 下次 rebuild 覆盖容器内拷贝的前端与 `config.json`。
