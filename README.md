# Guacamole RemoteApp Portal — `feat/win2022-streaming` 封存归档

> **状态：已封存（Archived / Stopped）** — 2026-12-27  
> 本分支记录我们在**无 GPU 的 Windows Server 2019 / 2022 主机**上探索**纯 CPU 自研 WebRTC 窗口流化方案**的完整代码、架构设计与真机实测数据。经过多轮深挖与端到端实测后，综合体验稳定性、并发天花板与长期维护成本，**已决定放弃继续推进自研流化路线，将本分支封存备查**。  
> **当前生产/主攻主线**：请切换至 [`main`](https://github.com/MagicXran/gucamole_app/tree/main) 分支（基于 Apache Guacamole 的多主机 RemoteApp 门户，天然支持通过数据库同时挂载 `10.0.9.108:3389` 与 `10.0.3.31:7301` 等多台 Windows 服务器）。

---

## 1. 项目立意

在工业仿真与 CAD 远程应用门户（Guacamole + guacd + RDP/RemoteApp）中，传统 RDP 图形转发在浏览器的交互跟手度、3D 视口旋转帧率和带宽利用上存在明显短板。  
本实验分支的目标是在**不采购 GPU、不引入商业云桌面协议**的前提下，于现有纯 CPU Windows Server（Server 2019 `Build 17763` / Server 2022 `Build 20348`）上自研一套轻量窗口级 WebRTC 推流与无损瓦片混合方案（`stream-agent` + FastAPI 信令 + 浏览器播放器 + 托管启动器），尝试回答三个问题：

1. 纯 CPU + `AVX2`（`E5-2640 v4`）能否把工业软件（COMSOL、ANSYS Workbench / Fluent、AutoCAD、FreeCAD 等）的 1080p 交互帧率稳定推到 `30–60 FPS`？
2. 利用 Windows Server 2022 的 `Windows.Graphics.Capture`（WGC，含去黄框 API）与 `64×64` 增量无损瓦片，能否兼顾“动态流畅、静止文字清晰、低 CPU 占用”？
3. 在同一份二进制中通过 OS Build + CPUID 运行时分派，能否保底 Server 2019 并在不可恢复故障时平滑回退到 Guacamole RDP？

---

## 2. 核心功能与架构

```mermaid
flowchart LR
    subgraph OS["运行时能力分派（同一份二进制）"]
        Detect["OS Build + CPUID + GPU 探测"]
    end

    subgraph S2022["Server 2022 主路径 (Build >= 20348, AVX2)"]
        Cap["三级采集: WindowDc → WGC (去黄框) → PrintClient/Full"]
        SIMD["AVX2 SIMD BGRA→I420 + 线程复用"]
        ENC["openh264-sys2 真 CABAC 多 slice / deblocking_idc=1"]
        TILE["portal-tile-v1 (64×64 无损增量瓦片, 可选开关)"]
    end

    subgraph S2019["Server 2019 保底路径 (Build 17763, SSE2)"]
        GDI["WindowDc / PrintWindow 混合采集"]
        SSE["标量/SSE2 I420 + 保守参数"]
    end

    subgraph Portal["门户与浏览器"]
        Sig["FastAPI WebRTC 信令 (/api/webrtc/ws/)"]
        FE["stream.html + stream-client.js + stream-tile.js + stream-recovery.js"]
        Guac["Guacamole RDP 兜底 (allow_guac_fallback=1)"]
    end

    Detect -->|"Build >= 20348"| Cap
    Detect -->|"Build < 18362"| GDI
    Cap -->|"动态帧"| SIMD --> ENC --> FE
    Cap -->|"小脏区/静止"| TILE --> FE
    GDI --> SSE --> ENC
    Sig -.-> FE
    ENC -->|"不可恢复故障"| Guac
```

### 已实现的核心模块

| 模块 | 关键路径 | 主要能力 |
| --- | --- | --- |
| **Dual-OS 能力探测** | `stream-agent/src/capabilities.rs` | `RtlGetVersion` 识别真实 Build（`17763` / `20348`）与 `AVX2`，自动选路并保留一键环境变量回退开关 |
| **三级窗口采集后端** | `stream-agent/src/capture.rs`、`wgc.rs`、`app_window.rs` | `WindowDc → WGC → PrintClient/Full` 自动择优；WGC 仅捕获目标 `hwnd`（严守 RemoteApp 窗口隔离），支持 Build `20348+` `IsBorderRequired=false` 与 `IsCursorCaptureEnabled=false`；DWM 隔离下放行被任务栏/置顶窗遮挡的 `WindowDc` 采样（提供 `PORTAL_STREAM_ALLOW_OCCLUDED_DC=0` 回退）；`!IsHungAppWindow` 与主窗切换重探测 |
| **AVX2 色彩转换与真 CABAC 软编码** | `stream-agent/src/capture.rs`、`openh264_tuned.rs` | 运行时 `AVX2` 分派 `BGRA→I420`；绕开 `openh264-0.9.10` 高层限制，直调 `openh264-sys2` 解锁真 `Main/High CABAC`、多 slice 真多线程、`deblocking_idc=1`、`screen_content` 模式、`active_agents` 自适应 `4→2` slice、以及 `skip_frames=false` |
| **WebRTC 传输与包级准入** | `stream-agent/src/webrtc_session.rs` | 在 `register_default_codecs()` 之前注册独立 `PT 106`（避免被默认 `PT 125` 覆盖）；接入 `PacketSlotBudget`（`PORTAL_STREAM_MAX_QUEUE_PKTS` 默认 `96`）防止突发塞爆队列；支持 `PORTAL_STREAM_MAX_FPS`（`5..=144`）、静止退避与 `motion_tile_cooldown` 跳探帧 |
| **64×64 增量无损瓦片** | `stream-agent/src/portal_tile.rs`、`frontend/js/stream-tile.js` | `portal-tile-v1` DataChannel 传输 LZ4 压缩的 `64×64` 无损瓦片，含 `TILE_ENTER_STREAK=10` 滞回与 `RotatingQuarter` 四相采样，未握手老客户端自动回退纯 H.264 |
| **托管启动器与零 `C:` 写入布局** | `scripts/windows/PortalFreeCADLauncher.cs` | 进程/作业对象回收、转发 `stream-*.txt` 可选参数、收敛 `RUST_LOG`、全组件落 `D:\PortalRtcApps\`（规避慢速/濒危 `NFS_N1` `C:` 盘与 `U:\` RDPDR 探测风暴） |
| **门户信令与播放恢复** | `backend/webrtc_router.py`、`frontend/js/stream-client.js`、`stream-recovery.js` | WebSocket 信令、RTT 自适应 `jitterBuffer`、冻帧两阶段看门狗、隐藏 Guacamole iframe 兜底 |

> **封存快照说明**：本分支基于提交 `5d34a87`（2026-12-26），同时**一并保留了放弃前工作树上的最终未复测实验改动（`cpu60v1`）**，包括：在线修改编码分辨率与 QP（免重建编码器）、`client_profile` / `cpu_only` 客户端软硬解能力提示、标签页隐藏完全暂停采集编码、多路 IDR 相位错峰、将 `PORTAL_STREAM_TILES` 改为默认关闭以规避真实 CAD 菜单引发的 SCTP 洪水，以及 `WM_NULL` 120 ms 假死探测。该批 `cpu60v1` 改动仅作代码存档，未做最终真机全量复测。

---

## 3. 关键实测数据

完整原始记录见 [`docs/2026-12-23-win2022-streaming-architecture-plan.md`](docs/2026-12-23-win2022-streaming-architecture-plan.md) 及同目录 `JSON`/`CSV` 文件。

### 3.1 验证环境基线

| 节点 | OS / Build | CPU / 指令集 | 内存 / 存储 | 角色 |
| --- | --- | --- | --- | --- |
| `10.0.3.31`（主验机） | Windows Server 2022 21H2 (`20348.4052` → `.6019`) | `1×12` vCPU `Xeon E5-2640 v4 @ 2.40GHz`（**AVX2**, 无 GPU） | `42 GiB`（启用 `BalloonService`）；`C:` 慢速 `NFS_N1`、`D:` `504 GiB` 本地盘 | Server 2022 研发验机（RDP 端口 `7301`） |
| `10.0.9.108`（保底机） | Windows Server 2019 (`17763.9245`) | `1×32` vCPU `kvm64`（**仅 SSE2/SSE3**, 无 GPU） | `32 GiB`；`C: 100 GB` + `D: 2 TB` | Server 2019 生产保底机（RDP 端口 `3389`） |
| `10.0.9.93`（门户） | Linux Docker | — | — | Portal + Nginx + MySQL + guacd（`.93 ↔ .31` `480.66 Mbps / 0–1 ms`） |
| VPN 实测管道 | `.31 → 开发机` | — | — | 双流合计 **`29.38 Mbps`**（共享管道，`RTT ~25–29 ms`） |

### 3.2 单项微基准突破（`1920×1080`）

- **`BGRA→I420` 色彩转换（`AVX2` vs 标量）**：
  - 标量 `1t`：`6.57–7.92 ms` → 标量 `4t`（旧版默认）：`3.36–4.61 ms` → **`AVX2 1t`：`2.00–2.26 ms`（相对标量 `1t` 提速 `3.3–3.5×`，比旧 `4t` 快约 `2.0×` 且省 3 核）**。
- **解锁 `openh264-sys2` 真 `Main CABAC` + 多 slice + `deblocking_idc=1`**：
  - 离线 `QP28` 编码：旧高层伪 `Main 4t` `12.15 ms`（`863.0 kbps`）→ **真 `main_cabac_4s4t` `5.62 ms`（`562.4 kbps`，提速 `2.16×`、码率 `-34.8%`）**；`deblocking_idc=1` 进一步缩短纯编码耗时约 `16%`（P95 `-27%`）。
- **修复 `PT 125` 覆盖与 `skip_frames=false`**：
  - `720p` 基线修复前 `openh264_skips=231/257` 仅 **`2.56 FPS`** → 修复后 **`58.90 FPS`（`23×`）**。

### 3.3 `.31` 动画夹具与 3 路 `1080p` 独立桌面并发（外置 Edge 解码，`server_edge=0`）

| 场景（`1920×1080`） | 整机 CPU 均值 / 峰值 | agent 核数 | Edge 解码 / 呈现 FPS | `P95 / max_gap` (ms) | 码率 (Mbps) | 丢包 / NACK / PLI |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 单路真静止（开 `portal-tile-v1`） | **`0.7% / 1.6%`** | **`0.05C`** | — | — | 仅首帧 `64.8 KB` | `0 / 0 / 1` |
| 单路 1 Hz 轻交互（开 `portal-tile-v1`） | **`1.2% / 1.5%`** | **`0.11C`** | — | — | 每次更新 `539 B` | `0 / 0 / 1` |
| 单路 60 Hz 动帧（`MAX_FPS=120`, `deblocking=1`） | `28.0% / 35.2%` | `1.79C` | **`59.38 / 59.31`** | `24.2 / 66.5` | `3.49` | `0 / 0 / 0` |
| `.93 → .31` 正式门户端到端（`w22-gray-31`） | — | — | **`90.09 / 76.73`** | `18.5 / 55.2` | `3.59` | `0 / 0 / 0` |
| **3 路动帧基线（§9.9，`2s2t`）** | `98.5% / 100%` | — | `27.8–28.1`（合计 `~83`） | `60.7–61.1 / 534` | — | `0 / 64 / —` |
| **3 路动帧优化后（§9.12，`d1_2s`）** | **`70.1% / 73.8%`** | `6.36C` | **`55.41 / 55.06 / 55.53`（合计 `166.0`）** | `30.2–30.3 / 78.7–96.9` | `3.02 × 3` | **`0 / 0 / 0`** |

### 3.4 4 款真实工业软件经 `.93:8880 → .31:7301` 正式门户 E2E 实测（2026-12-26）

| 应用 | 首帧耗时 (s) | 主窗分辨率 | 采集路径（`WindowDc` vs `PrintClient / PrintFull`） | `portal-tile-v1` | `rtcp_nack` | `RTT` |
| --- | ---: | ---: | --- | --- | ---: | ---: |
| COMSOL 6.0 | `41.69`（主窗 `71.98`） | `1616×874` | `WindowDc 4.07 ms` vs `9.20 / 55.81 ms`（`13.7×`） | `2` 帧（`171.9 KB`） | `0` | `27 ms` |
| Workbench 2021 R1 | `41.79` | `1600×840` | `WindowDc 3.44 ms` vs `49.97 / 87.87 ms`（`25.6×`） | `5` 帧（`662.1 KB`） | `0` | `28 ms` |
| Fluent 2021 R1 | `9.35` | `1600×840` | `WindowDc 3.45 ms` vs `7.83 / 34.33 ms`（`9.9×`） | `1` 帧（`400.3 KB`） | `0` | `29 ms` |
| AutoCAD 2025 | `10.41` | `1600×862` | `WindowDc 3.93 ms` vs `259.55 / 443.97 ms`（`113×`） | `17` 帧（`670.4 KB`） | `0` | `28 ms` |

---

## 4. 目前放弃 / 封存的核心卡点

虽然合成动画夹具数据漂亮，但在真实工业软件与多用户生产视角下，仍存在难以低成本根治的硬卡点：

1. **纯 CPU 物理算力天花板（无 GPU）**：
   - Server 2022 并不会凭空提供 NVENC/QSV/AMF 或 3D GPU。软件光栅化（OSMesa / WPF DX9 / WARP）+ 色彩转换 + H.264 软编码全部挤占同一池 CPU。
   - `.31` 仅 `12` vCPU（`.108` 的 `37.5%`），多路重度 3D 动帧并发天花板锁死在服务器 CPU；`3` 路纯夹具已占 `70%–80%` CPU，尚未计入真实大模型软件渲染负载。
2. **WGC / DWM 开销与工业软件窗口模型过于脆弱**：
   - 同机实测 `WGC` 动帧下 `dwm.exe` 占用高达 **`66.8%` 单核**，并在窗口遮挡/切换期多次触发 **`3.05–3.08 s` 沉默超时**；
   - 每款工业软件都有各自怪癖：启动壳与主窗 `hwnd` 切换（COMSOL）、启动期 `IsHungAppWindow` 假死（AutoCAD 长达 `~50 s`）、`1043×27` 分层 `HwndWrapper` 工具条触发 `0x80070057`、WPF DX9 与 `GetDC` 表面割裂（`diff_dc=81.1%`）、以及 AutoCAD 2025 遗留 `System.ComponentModel.Composition` `0x80004003 (E_POINTER)` 弹窗。
   - COMSOL 即使传 `-3drend ogl` 仍硬加载自带 `lib\win64\osmesa.dll` 与 `System32\OPENGL32.dll`，无法通过 `PATH` 无缝切换便携 Mesa3D 做统一加速。
3. **无损瓦片通道在真实 CAD 场景下反噬视频流**：
   - 在合成静止/轻交互夹具下 `portal-tile-v1` 很省 CPU，但在真实 CAD 菜单与对话框高频切换时，未压缩瓦片 DataChannel 曾出现 **`40 MB / 16.4 Mbps` SCTP 洪水**，直接饿死 `<video>` 轨并引发 PLI 风暴（因此 `cpu60v1` 最终不得不将 `PORTAL_STREAM_TILES` 改为默认关闭）。
4. **软编码器与 WebRTC 协商摩擦多**：
   - `openh264-0.9.10` 高层 API 存在伪 `Main/High` 与伪多线程限制，内部 `skip_frames` 曾在真实 CAD 场景静默丢弃约 **`45%`** 动帧（`205/460`）；
   - `webrtc-0.17.3` 默认 `PT 125` 静默覆盖自定义 Profile，且纯 CPU 客户端默认协商 `Baseline CAVLC`；
   - `screen_content` 模式虽省 `39%` 码率，但纯编码耗时从 `6.79 ms` 飙升至 **`24.49 ms`**，帧率腰斩至 `31.7 FPS`；
   - `libx264` 虽有性能对比价值，但受 GPL 边界约束未作为默认依赖。
5. **合规与运维前置债务**：
   - 多会话并发仍依赖非合规 `RDPWrap-v1.6.2`（正式生产需替换为正版 `RDS-RD-Server` + CAL）；
   - `.31` 宿主存在 `BalloonService` 动态内存回收、慢速 `NFS_N1` `C:` 盘、火绒实时扫描干扰等非代码因素；
   - 浏览器仍需隐藏加载 Guacamole iframe 做兜底，带来额外的 `404 .../sharingProfiles` 与 `RawAudioRecorder.bind` 噪音及双重资源占用。
6. **维护复杂度与投入产出比失衡**：
   - 自研链路横跨 **Rust Windows 采集/编码 Agent + C# 托管启动器 + FastAPI 信令/调度 + Vue/JS 播放器与恢复引擎 + 桌面软件特化规则**，每升级一款 CAD/CAE 软件或浏览器内核都可能引入新兼容问题；相比已经成熟稳定的 Apache Guacamole RemoteApp 主线，继续投入自研纯 CPU 流化的性价比过低。

---

## 5. 文档与数据索引

- 架构设计与完整实测日志（§1–§9.13）：[`docs/2026-12-23-win2022-streaming-architecture-plan.md`](docs/2026-12-23-win2022-streaming-architecture-plan.md)
- CPU 流化优化设计：[`docs/2026-12-22-cpu-streaming-optimization-design.md`](docs/2026-12-22-cpu-streaming-optimization-design.md)
- WebRTC 3D 流化蓝图：[`docs/2026-12-11-webrtc-3d-streaming-blueprint.md`](docs/2026-12-11-webrtc-3d-streaming-blueprint.md)
- 原始实测数据：
  - [`docs/2026-12-24-win2022-concurrency.csv`](docs/2026-12-24-win2022-concurrency.csv) / [`.json`](docs/2026-12-24-win2022-concurrency.json)
  - [`docs/2026-12-24-win2022-frame-intervals.csv`](docs/2026-12-24-win2022-frame-intervals.csv) / [`step1-samples.csv`](docs/2026-12-24-win2022-step1-samples.csv)
  - [`docs/2026-12-25-win2022-opt-results.json`](docs/2026-12-25-win2022-opt-results.json)
  - [`docs/2026-12-26-win2022-v2-opt-results.json`](docs/2026-12-26-win2022-v2-opt-results.json)
  - [`docs/2026-12-26-win2022-v3-frontier-results.json`](docs/2026-12-26-win2022-v3-frontier-results.json)
  - [`docs/2026-12-26-win2022-prod-e2e-results.json`](docs/2026-12-26-win2022-prod-e2e-results.json)

---

## 6. 安全与隐私说明

- 本公开封存分支已从提交树和可达历史中**彻底移除 `password.txt`**，不包含真实服务器登录凭据。
- `docs/` 中出现的内网 IP（如 `10.0.x.x`）仅作为历史实验环境拓扑记录。
- 若你 Fork 或复用本仓库，请自行配置 `.env`、`config/config.json` 与所有密钥占位符，勿将真实密码或生产密钥提交至公开仓库。

---

## 7. 许可证

本项目封存内容采用 **MIT License** 开源，详见 [`LICENSE`](LICENSE)。  
（注：仓库内引用的第三方组件，如 Apache Guacamole、OpenH264、LZ4、Brotli 等，各自保留其原始许可证。）
