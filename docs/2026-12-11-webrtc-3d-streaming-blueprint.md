# 自研 WebRTC 高性能 3D 仿真流化平台全景蓝图与落地方案

> 创建日期：2026-12-11  
> 适用仓库：`gucamole_app`（FastAPI RemoteApp Portal）  
> 目标环境：Windows Server 2022/2025（含 GPU 节点与纯 CPU 节点）、Windows 11 Pro（多用户并发），预留 Linux 计算节点扩展能力  
> 核心目标：在复用现有门户认证、资源池排队、审计监控与个人空间体系的前提下，自研低延迟 WebRTC 3D 流化数据面，实现 **GPU 节点 60FPS/<25ms 丝滑交互**、**纯 CPU 节点自动渲染编码降级可用**、**流化异常自动回退** 以及 **GB 级仿真文件双向满速传输**。

---

## 1. 背景诊断与总体设计原则

### 1.1 现有 Guacamole 链路在 3D 仿真场景下的根因瓶颈

结合当前仓库代码（`backend/router.py`、`backend/guacamole_crypto.py`、`deploy/docker-compose.yml`），现有架构运行 ANSYS、Abaqus、SolidWorks、COMSOL 等 3D 软件卡顿的根因在于协议与编码管线：

1. **硬件图形管道被强制关闭**：为规避 Guacamole RemoteApp 窗口局部刷新残影，`backend/router.py` 默认下发 `disable_gfx=True`，导致 Windows RDP 退回传统位图更新，无法启用服务端硬件 H.264/AVC444 编码。
2. **Guacamole RAIL（RemoteApp）模式不支持硬件视频流**：`guacd` 在 RemoteApp 多窗口合成模式下禁用 H.264/AVC444，只能由 `guacd` 容器使用 **CPU** 将画面二次重编码为 PNG/JPEG/WebP 图块并通过文本协议封装进 WebSocket。
3. **TCP 队头阻塞与虚拟磁盘抢占**：WebSocket 基于 TCP，3D 视口全屏旋转产生 30~80 Mbps 突发流量时极易触发拥塞抖动；同时 `\tsclient\用户空间`（RDPDR）的大文件读写与图形帧共用 `guacd` 进程，I/O 阻塞直接引发画面粘滞。

### 1.2 自研架构四大设计原则

1. **控制面 100% 复用，数据面平滑可插拔**：保留现有 FastAPI JWT 鉴权（`backend/auth.py`）、资源池并发锁与排队调度（`backend/resource_pool_service.py`）、会话心跳回收（`backend/monitor.py`）和分片文件服务（`backend/file_router.py`），仅新增 **WebRTC 流化引擎**，与 **Guacamole 引擎** 双轨并存。
2. **GPU/CPU 异构节点分级自适应（零人工干预自动切换）**：节点启动时自动探测 GPU 渲染与硬件编码能力；有 GPU 走显存零拷贝硬编，无 GPU（纯 CPU Windows Server）自动启用 **WARP/Mesa AVX 多线程软渲染 + 脏矩形增量软编 + 交互动态分辨率**，极端网络或服务故障时自动回退至 Guacamole RDP。
3. **无外壳会话画布（Shell-less Workspace）解决 CAE 多弹窗难题**：放弃脆弱的“单 HWND 抓窗”，在独立用户会话中以自研 `PortalAppShell.exe` 替代 `explorer.exe`，直接捕获会话虚拟显示器完整帧缓冲，原生兼容 CAE 多子窗口、模态框、右键菜单与浮动面板，同时杜绝越权访问系统桌面。
4. **显示流与文件流彻底物理分离**：音视频与键鼠走 WebRTC（UDP SRTP + 双 DataChannel），大体积网格与计算结果走 HTTP 并发分片上传 + Nginx `X-Accel-Redirect` 下载 + 内网 SMB 3.1.1 直挂 `Z:\`，互不抢占带宽与 CPU。

---

## 2. 全景系统拓扑蓝图

```text
┌─────────────────────────────────────────────────────────────────────────────────────────┐
│                                 Web 浏览器端 (无插件)                                    │
│  ┌────────────────────────┐  ┌─────────────────────────────────┐  ┌──────────────────┐  │
│  │ 现有门户卡片与排队 UI   │  │ 新增 stream.html (3D 流化工作台) │  │ 现有 viewer.html │  │
│  │ frontend/js/           │  │ • WebRTC <video> 硬件解码渲染    │  │ • VTK.js 本地渲染│  │
│  │ portal-launch.js       │  │ • Pointer Lock + 扫描码键鼠捕获 │  │ • 释放 CAE 许可证│  │
│  │ portal-queue-ui.js     │  │ • 悬浮文件抽屉(并发上传/秒级下载)│  └──────────────────┘  │
│  └───────────┬────────────┘  │ • HUD 状态栏(FPS/延迟/GPU-CPU档)│                         │
│              │               └───────┬────────────────┬────────┘                         │
└──────────────┼───────────────────────┼────────────────┼──────────────────────────────────┘
               │ HTTPS REST            │ WSS 信令       │ WebRTC Media (UDP SRTP + SCTP)
               │ 分片上传 / X-Accel下载 │ /api/webrtc/ws │ 内网 ICE Host 直连 / 跨网 TURN
               ▼                       ▼                ▼
┌──────────────────────────────────────────────────┐  ┌────────────────────────────────────┐
│          现有门户控制面 (Docker Compose)          │  │     coturn (STUN/TURN 中继服务)     │
│  • Nginx: 反向代理 + /internal-drive/ 零拷贝下载  │  │  • 内网同网段 0 经过，端到端直连    │
│  • FastAPI (backend/):                           │  │  • 跨网段/公网 UDP 3478 + 端口池    │
│    ├─ router.py (按引擎智能路由 & 故障自动降级)   │  └─────────────────┬──────────────────┘
│    ├─ resource_pool_service.py (异构算力评分调度)│                    │
│    ├─ webrtc_router.py [新增] (SDP/ICE/令牌校验) │                    │
│    ├─ file_router.py (50GB 分片上传 & 配额管理)  │                    │
│    └─ monitor.py (心跳监控 & 孤儿会话回收)        │                    │
│  • MySQL 8.0 + SMB 3.1.1 共享存储卷 (/drive)     │                    │
└────────────────────────┬─────────────────────────┘                    │
                         │ 内网 WSS Agent 控制通道 (端口 8000)           │
        ┌────────────────┴──────────────────────┬───────────────────────┴─────┐
        ▼                                       ▼                             ▼
┌───────────────────────────┐   ┌───────────────────────────────┐   ┌──────────────────────┐
│ 节点形态 A: WinServer GPU │   │ 节点形态 B: WinServer 纯 CPU  │   │ 节点形态 C: Win11 Pro│
│ (RDSH 多会话 + 物理显卡)   │   │ (RDSH 多会话 + 无物理显卡)     │   │ (Hyper-V + GPU-PV 池)│
│ • Tier-0 硬件零拷贝管线    │   │ • Tier-1 软渲染+增量软编管线   │   │ • 单卡切分 4~8 微虚机│
│ • WGC/DXGI -> NVENC/AMF   │   │ • D3D12 WARP + Mesa llvmpipe  │   │ • IddCx 虚拟显示器   │
│ • 1080p/2K @ 60FPS YUV444 │   │ • 脏矩形裁剪 + x264 ultrafast │   │ • 进程/注册表物理隔离 │
│ • 并发超限时新会话自动转CPU│   │ • 旋转动态降采样 + 静止高清帧  │   │ • SMB 挂载 Z:\       │
└───────────────────────────┘   └───────────────────────────────┘   └──────────────────────┘
```

---

## 3. 核心设计一：GPU / 纯 CPU 异构分级架构与全自动降级切换

针对生产环境中 **“部分 Windows Server 配有专业/消费级显卡，部分老旧或云端 Windows Server 只有多核 CPU 没有 GPU，甚至运行中途 GPU 编码器满载/重置”** 的实际情况，系统设计 **四级运行档位（Tier 0 ~ Tier 3）** 与 **三层自动切换状态机**。

### 3.1 四级渲染与编码运行档位定义

| 档位标识 | 触发条件 | 3D 渲染后端 | 屏幕采集方式 | 视频编码器与策略 | 交互帧率 / 延迟指标 | 适用场景 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | 
| **Tier 0: `GPU_HW_ZEROCOPY`** | 检测到物理独显/核显且硬件编码会话未满 | 物理 GPU（DirectX 11/12, OpenGL, Vulkan 原生硬加速） | `DXGI OutputDuplication` / `WGC` 显存纹理直读 | **NVENC / AMF / QSV**（`P2 Ultra-Low-Latency`、0 B-Frame、Intra-Refresh；支持 H.264 High444 / HEVC） | **60 FPS** / **15~30 ms** | 重度 3D CAD 装配体建模、千万网格前后处理云图旋转 |
| **Tier 1: `GPU_RENDER_CPU_ENC`** | 有物理 GPU，但消费级 GeForce 达到 **8 路 NVENC 上限**（第 9 个并发会话）或无硬编单元 | 物理 GPU（3D 建模和旋转依然由显卡满速渲染） | GPU 纹理异步 Staging 拷回系统内存（双缓冲 DMA） | **x264 `ultrafast` + `zerolatency`**（AVX2/AVX-512 多线程切片 + 脏矩形 ROI 编码） | **45~60 FPS** / **25~45 ms** | GeForce 显卡高并发溢出承接，避免第 9 位用户启动报错 |
| **Tier 2: `CPU_WARP_SOFT`** | **纯 CPU Windows Server（无物理 GPU）** 或 GPU 驱动 TDR 崩溃恢复期 | **Windows WARP**（DX11/12 AVX 软光栅）+ **Mesa3D `llvmpipe`**（OpenGL 4.5 多核软渲染） | 会话虚拟显示缓冲系统内存直读 + **Dirty-Rects 脏区域掩码** | **x264 `ultrafast` / `openh264`** + **动静双态分辨率**（拖拽旋转时自动 `0.7x` 降采样保 25~30FPS，松手 `150ms` 补发 `1.0x` 原生分辨率 `QP=16` 高清静止帧，静止时 `0 FPS` 零 CPU 占用） | 动态 **25~30 FPS**（静止 100% 锐利）/ **45~75 ms** | 纯 CPU 服务器运行常规前处理、参数设置、中低面片模型检视、求解监控 |
| **Tier 3: `GUACAMOLE_RDP_FALLBACK`** | 客户端处于严格 UDP/TURN 封锁网络、浏览器禁用 WebRTC，或节点 `PortalStreamAgent` 异常但 `3389` 可达 | Windows RDP 图形栈（`WARP` 或 GPU） | RDP 服务端原生推送 | 现有 `guacd` WebSocket 图块管线 | **15~25 FPS** / **80~150 ms** | 极端内网防火墙穿透兜底、纯 2D 工具或故障应急保活 |

---

### 3.2 纯 CPU Windows Server 跑通 3D 仿真的三大关键技术（重点攻克）

在没有 GPU 的 Windows Server 上，很多工业 3D 软件直接打不开、白屏或每秒只有 1~2 帧，根本原因不是 CPU 算不动，而是 **Windows 默认 OpenGL 退化成了 1995 年的单线程 GDI OpenGL 1.1**。自研 Agent 通过以下三项技术彻底解决纯 CPU 节点的 3D 可用性：

#### 1) 渲染层：DirectX 走内置 WARP，OpenGL 自动注入 Mesa3D `llvmpipe` 多核 AVX 引擎
- **DirectX 类仿真软件**：Windows Server 原生内置 **Microsoft Basic Render Driver（WARP，`d3d10warp.dll`）**，支持完整 Direct3D 11 / 12 特性，自动利用服务器 Xeon / EPYC 的 AVX2 / AVX-512 指令集多核并行光栅化，无需额外配置即可运行。
- **OpenGL 类 CAE 软件（ANSYS、Abaqus/CAE、FreeCAD、ParaView、Salome 等重度依赖 OpenGL 3.2~4.5）**：
  - 在无 GPU 的 Windows Server 上，系统自带 `C:\Windows\System32\opengl32.dll` 仅支持 OpenGL 1.1，会导致 CAE 视口初始化直接报错崩溃。
  - **自动注入机制**：当 `PortalHostService` 探测到当前机器为 `CPU_ONLY` 节点时，在拉起目标仿真软件进程的环境变量与启动目录中，自动挂载预编译的 **Mesa3D Windows (`opengl32.dll` + `libgallium_wgl.dll`)**：
    - 设置 `GALLIUM_DRIVER=llvmpipe`（基于 LLVM JIT 编译器的多核 SIMD OpenGL 4.5 软渲染器，实测在 Xeon 8~16 线程分配下，几十万面片 CAD 模型依然能跑到 25~40 FPS）；
    - **线程配额防饿死**：通过环境变量 `LP_NUM_THREADS = min(8, 逻辑核数 / 当前并发会话数)` 动态限制每个会话的软渲染线程数，防止单个用户旋转模型吃满整台双路服务器 CPU，保障多用户同机互不卡死。

#### 2) 采集与编码层：脏矩形跳过（Dirty-Rect Skip）+ 静止零开销
- CAE 界面 85% 的时间处于静止阅读、填表、看树状菜单或等待求解器迭代状态。
- `PortalStreamAgent` 读取每帧 `DirtyRects`（变化矩形区域）：
  - **完全静止帧（`DirtyRects == 0`）**：编码器完全休眠（**0% CPU 占用、0 Kbps 带宽**），浏览器保留上一帧高清画面；
  - **局部 UI 操作（仅菜单下拉、输入数字、光标闪烁，变化面积 < 屏幕 8%）**：保持 `1.0x` 原生分辨率（如 `1920x1080`），x264 仅对脏宏块做快速 P 帧编码，单路 CPU 占用不到半核；
  - **全屏 3D 视口旋转（变化面积 > 35% 且连续 3 帧以上）**：在纯 CPU 档位（Tier 2）自动触发 **交互期动态分辨率缩放（Dynamic Interaction Scaling）**。

#### 3) 动静双态分辨率（Dynamic Interaction Scaling）—— 纯 CPU 流畅不晕的核心
- **旋转拖拽中（Motion State）**：当用户按住鼠标中键/右键高速旋转 3D 模型时，人眼对帧率极其敏感而对边缘像素锐度不敏感。Agent 自动将编码输入下采样至 `70%`（例如 `1920x1080` 临时降为 `1344x756`，像素量直接减少 **51%**），`x264 ultrafast` 编码耗时砍半，确保纯 CPU 服务器也能稳定维持 **25~30 FPS 跟手不掉帧**；前端 `<video>` 自动硬件插值铺满画布，UI 布局与鼠标点击坐标完全不变。
- **松手静止瞬间（Stillness Refinement）**：一旦检测到鼠标停止移动或画面停止大幅变化达 **`150ms`**，Agent 立即切回 **`1920x1080` 1:1 原生分辨率**，并以高码率（`QP=16`）补发 1~2 帧超清帧。用户停下来观察网格线、尺寸标注和参数面板时，画面瞬间恢复刀锋级锐利。

---

### 3.3 三层全自动探测、调度与热切换机制

系统在 **节点启动期 $\rightarrow$ 会话分配期 $\rightarrow$ 会话运行期** 形成完整自动闭环，管理员无需手工区分配置某台机器有没有 GPU：

```text
[第 1 层：节点开机与心跳自检 (每 15s)] -> PortalHostService 探测 DXGI 适配器 & 编码器余量
       │  上报 capabilities_json: { tier: "GPU_HW" | "CPU_WARP", gpu_vram_free_mb, nvenc_free_slots, cpu_load }
       ▼
[第 2 层：门户启动智能调度 (launch_app)] -> ResourcePoolService 按应用 gpu_policy 自动打分选点
       │  • gpu_policy='required'  -> 仅调度有空闲 GPU 的节点，全满则进排队队列
       │  • gpu_policy='preferred' -> 优先分配 Tier-0 GPU 节点；若无 GPU 节点或已满，自动降级分配 Tier-1/Tier-2 CPU 节点
       │  • gpu_policy='cpu_only'  -> 优先分配纯 CPU 节点，把宝贵 GPU 留给重度 3D 应用
       ▼
[第 3 层：运行期毫秒级自愈与换挡 (Mid-Session)] -> 会话不中断、应用不关闭
       ├─ [NVENC 满 8 路 / 显存告警 / GPU 驱动重置] ──► Agent 内部 50ms 热切至 Tier-1/Tier-2 x264 软编
       ├─ [CPU 负载 > 85% 或 RTT 抖动丢包]          ──► 自动下调交互缩放比 (1.0x -> 0.7x -> 0.55x) 保跟手
       └─ [前端 5s 内 WebRTC ICE 建连失败]          ──► 前端自动请求 /fallback，透明跳转 Tier-3 Guacamole RDP
```

#### 关键自动切换规则明细：
1. **硬件能力开机自检算法（`PortalHostService`）**：
   - 调用 `IDXGIFactory1::EnumAdapters1` 遍历所有显卡适配器；
   - 剔除带有 `DXGI_ADAPTER_FLAG_SOFTWARE` 标志的 `Microsoft Basic Render Driver`；
   - 若存在有效硬件适配器，实测一次 `nvEncOpenEncodeSessionEx`（NVIDIA）、`AMFFactory::CreateContext`（AMD）或 `MFXInit`（Intel QSV）编码器试初始化：
     - 硬件适配器存在 + 硬编初始化成功 $\rightarrow$ 标记节点能力 `max_tier = 0 (GPU_HW_ZEROCOPY)`；
     - 硬件适配器存在 + 硬编不可用/满载 $\rightarrow$ 标记 `max_tier = 1 (GPU_RENDER_CPU_ENC)`；
     - 仅存在 `DXGI_ADAPTER_FLAG_SOFTWARE` $\rightarrow$ 标记 `max_tier = 2 (CPU_WARP_SOFT)`，自动就绪 Mesa `llvmpipe` 运行时。
2. **应用级算力亲和策略（`remote_app.gpu_policy`）**：
   - `preferred`（默认推荐）：有空闲 GPU 节点时自动走 GPU 60FPS；当所有 GPU 节点满载或机房只有纯 CPU Windows Server 时，自动降级调度到 CPU 节点（前端顶部状态胶囊提示 `当前模式：CPU 均衡加速`）。
   - `required`：如超大规模 Fluent 后处理或 OptiX 光追渲染，必须拿到物理 GPU，无空闲 GPU 时自动进入现有 `launch_queue` 排队，不盲目塞给纯 CPU 机器导致假死。
   - `none`：如网格脚本编辑、2D 报表工具、受限 VSCode，优先调度到纯 CPU 服务器，避免浪费 GPU 席位。
3. **运行中编码器热插拔（Encoder Hot-Swap）**：
   - WebRTC 的 H.264 RTP 轨道只关心输出的 `NALU` 字节流（`SPS/PPS/IDR/Slice`）。当 GPU 编码报错（如 `NV_ENC_ERR_RESOURCE_REGISTER_FAILED` 或驱动升级/TDR 重置）时，Agent 捕获异常后在 **同一条 `RTCRtpSender` 轨道** 上销毁硬件编码句柄，立即实例化 `x264` 软编码器并发送一帧新的 `SPS/PPS + IDR` 关键帧。浏览器 `<video>` 解码器无缝衔接，整个切换过程 **< 80ms**，用户的仿真软件进程不受任何影响。
4. **网络阻断时协议级自动兜底（WebRTC $\rightarrow$ Guacamole）**：
   - 当 `remote_app.stream_engine = 'auto'` 时，`launch_app` 优先返回 `stream.html`（WebRTC）；
   - 若客户端处于极端受限专网（UDP 全封且 TURN TCP 也被深层包检测拦截），`stream-client.js` 在 `ICEConnectionState == 'failed'`（超时 5 秒）时自动调用 `POST /api/remote-apps/sessions/{session_id}/fallback-guacamole`，后端复用同一 `active_session` 签发 Guacamole URL，页面无感刷新切入 `Guacamole` 模式继续操作同一 Windows 会话。

---

## 4. 核心设计二：Windows 多用户多会话隔离底座

针对你明确要求的 **Windows Server** 与 **Windows 11 Pro** 两种主力宿主系统，采用统一 Agent 二进制、差异化会话承载架构：

### 4.1 Windows Server 2022 / 2025（原生 RDSH 单机多会话模式）

1. **操作系统策略预置**：
   - 启用 **Remote Desktop Session Host (RDSH)** 角色，配置 RD 授权服务器。
   - 若机器配有 GPU，启用本地组策略：`计算机配置 -> 管理模板 -> Windows 组件 -> 远程桌面服务 -> 远程桌面会话主机 -> 远程会话环境 -> 将硬件图形适配器应用于所有远程桌面服务会话 = 已启用`。
2. **Session 0 常驻守护服务 `PortalHostService.exe`**：
   - 以 `LocalSystem` 权限运行在 Session 0，通过 WinSW 或原生 Windows Service 托管（与仓库现有 `docs/2026-04-10-worker-windows-service-standardization.md` 规范对齐）。
   - **无头活跃显示上下文激活（Headless Loopback Session Activation）**：
     - Windows 远程会话一旦处于 `Disconnected`（无连接客户端），系统的 `RdpIdd.dll` 显示表面会被挂起，`DXGI` / `WGC` 无法继续抓帧。
     - 当门户下发启动指令时，`PortalHostService` 在本机回环地址 `127.0.0.1` 启动一个极简嵌入式无头 RDP 附着器（仅完成安全握手与虚拟显示器分辨率协商，**不请求任何位图回传**），将该用户的 Windows 会话（如 `Session 3`）固定在 `Active` 状态。
     - 随后使用 `WTSQueryUserToken(SessionId)` + `CreateProcessAsUserW` 在该用户的活跃会话中拉起 `PortalAppShell.exe` 与 `PortalStreamAgent.exe`。
   - **断线保活与秒级重连**：即使外部用户关闭浏览器或网络断线，本地 `127.0.0.1` 回环附着器依然维持该会话 `Active`，正在跑的 Abaqus / ANSYS 求解进程和 3D 视口不中断；用户在 `stale_timeout_seconds` 宽限期内重新打开页面，WebRTC 重新握手即可瞬间接回原画面。

### 4.2 Windows 11 Pro（Hyper-V + GPU-PV 微虚机多座席池）

- **放弃破解 `termsrv.dll` 的工程理由**：Windows 11 Pro 许可证与内核默认限制单活跃交互会话；强行替换 `termsrv.dll` 不仅每次系统补丁后失效，且多用户在同一个桌面系统版 OS 内同时打开 ANSYS/SolidWorks 会发生 `C:\Temp` 临时锁文件、全局命名 Mutex 和本地许可证通信端口冲突。
- **标准化方案：Hyper-V + GPU-PV（GPU 半虚拟化分区）+ 差分盘**：
  1. 在 Windows 11 Pro 宿主机开启自带 Hyper-V，制作一个装好仿真软件、开源 **IddCx 虚拟显示器驱动（Virtual-Display-Driver）** 和 `PortalHostService` 的只读黄金母盘 `base_cae_win11.vhdx`。
  2. 通过 PowerShell 脚本一键派生 `N` 个差分磁盘微虚机（`vm-cae-01` ~ `vm-cae-08`），并使用 `Add-VMGpuPartitionAdapter` 将宿主机的一块物理 RTX 显卡动态共享给所有微虚机（若宿主机无独显，微虚机直接走 Tier 2 `CPU_WARP_SOFT` 模式，脚本完全兼容）。
  3. 每个微虚机作为现有门户 `resource_pool` 中的一个独立 `remote_app` 成员节点（`member_max_concurrent = 1`）。
  4. **优势**：所有用户共享同一块物理显卡的 3D 算力与 NVENC 编码器，同时拥有 **100% 独立的操作系统内核、文件系统、注册表与网络栈**，彻底消灭工业软件多开冲突。

### 4.3 无外壳应用沙箱 `PortalAppShell.exe`（解决多弹窗与安全封锁）

在用户会话内**不启动 `explorer.exe`**，由 `PortalAppShell.exe` 担任会话根进程：

1. **完整捕获所有弹窗**：由于捕获目标是会话的虚拟显示器（`IDXGIOutput1::DuplicateOutput` 或 `CreateForMonitor`），仿真软件弹出的任何网格设置子窗口、文件选择框、浮动色标条、报错提示框均在同一显示表面内合成，**100% 杜绝单窗口捕获漏弹窗问题**。
2. **安全封锁对齐**：无任务栏、无开始菜单、无桌面文件；底层低级键盘钩子（`WH_KEYBOARD_LL`）结合组策略屏蔽 `Win+R`、`Ctrl+Alt+Del` 任务管理器项、`Cmd/PowerShell` 拉起，安全隔离强度高于传统 RDP RemoteApp。
3. **浏览器 1:1 动态分辨率跟随**：前端窗口大小改变（防抖 200ms）后通过 DataChannel 发送 `{type: "resize", width, height, dpi}`，`PortalAppShell` 动态调整虚拟显示器分辨率（偶数对齐以适配编码器宏块），画面永远点对点无拉伸黑边。
4. **生命周期联动**：监控目标仿真主进程树（Job Object `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`）。当用户在软件里点击“退出”关闭主程序时，`PortalAppShell` 自动清理残留子进程并通知门户释放 `active_session` 席位，立即唤醒 `launch_queue` 中的下一位排队用户。

---

## 5. 核心设计三：3D 交互级 WebRTC 媒体与输入协议规范

### 5.1 推荐技术栈（`stream-agent/`）

采用 **Rust**（内存安全、单文件免依赖编译、原生跨 Windows/Linux）构建单二进制可执行程序：
- Windows API 绑定：`windows` crate（`DXGI`, `D3D11`, `D3D12`, `Windows.Graphics.Capture`, `Win32::UI::Input::KeyboardAndMouse`, `WTS`）
- 硬件编码：`nvidia-video-codec-sdk`（动态 `LoadLibrary("nvEncodeAPI64.dll")`，无 N 卡机器绝不因缺 DLL 报错退出！）+ Windows `MediaFoundation` 硬编接口（统一覆盖 AMD AMF / Intel QSV）
- 软件编码（纯 CPU 节点核心）：静态链接 `openh264` 或 `x264`（开启 NASM AVX2/AVX-512 汇编加速）
- WebRTC 协议栈：`webrtc-rs`（纯 Rust 实现 ICE / DTLS / SRTP / SCTP DataChannel）

### 5.2 信令交互协议（FastAPI `backend/webrtc_router.py`）

浏览器与节点 Agent 均通过门户 WebSocket 建立信令通道，复用门户 JWT 与 `active_session`：

- **浏览器端入口**：`WSS /api/webrtc/ws/client?session_id={uuid}&token={jwt}`
- **节点端入口**：`WSS /api/webrtc/ws/agent`（Header 携带 Worker 节点凭证）

```json
// 1. 服务端下发会话准备与 ICE 配置
{
  "type": "session_init",
  "session_id": "b7e2f8a0-91c4-4e2b-8f11-3c9a21d04e55",
  "tier": "GPU_HW_ZEROCOPY",
  "ice_servers": [
    { "urls": "stun:portal.internal:3478" },
    { "urls": "turn:portal.internal:3478?transport=udp", "username": "temp_u1", "credential": "hmac_secret" }
  ],
  "policy": {
    "allow_clipboard_Read": false,
    "allow_clipboard_write": false,
    "allow_upload": true,
    "allow_download": true
  }
}

// 2. Agent -> Browser: SDP Offer (携带 H.264 High444 / Constrained Baseline 多 Profile 候选)
{ "type": "offer", "session_id": "...", "sdp": "v=0\r\no=- ..." }

// 3. Browser -> Agent: SDP Answer & Trickle ICE Candidate
{ "type": "answer", "session_id": "...", "sdp": "v=0\r\no=- ..." }
{ "type": "ice_candidate", "session_id": "...", "candidate": { "candidate": "...", "sdpMid": "0", "sdpMLineIndex": 0 } }

// 4. 运行期档位切换实时通知 (用于前端 HUD 透明展示)
{
  "type": "tier_changed",
  "from_tier": "GPU_HW_ZEROCOPY",
  "to_tier": "GPU_RENDER_CPU_ENC",
  "reason": "nvenc_concurrency_limit_reached",
  "target_fps": 45
}
```

### 5.3 双 DataChannel 零粘滞 3D 键鼠协议

为贴合 SolidWorks / ANSYS / Abaqus 中高频使用的 **“按住鼠标中键旋转、Shift+中键平移、滚轮无级缩放、英文单键快捷键”**，采用紧凑二进制帧与双通道隔离：

1. **`input-unreliable`（`ordered: false, maxRetransmits: 0`）**——专传高频鼠标移动：
   - 帧格式（9 Bytes Little-Endian）：`[0x01 (1B)] [seq (2B uint16)] [x_norm (2B uint16, 0..65535)] [y_norm (2B uint16)] [dx_rel (1B int8)] [dy_rel (1B int8)]`
   - 支持 **绝对坐标模式** 与 **Pointer Lock 相对位移模式**（当用户在 3D 视口按住中键无限拖拽旋转超出浏览器边缘时，自动无缝启用相对位移注入 `MOUSEEVENTF_MOVE`）。
2. **`input-reliable`（`ordered: true`）**——专传按键、点击、滚轮、分辨率与剪贴板：
   - `0x02 MouseButton`：`[0x02] [button: Left=1|Middle=2|Right=3|X1=4|X2=5] [action: Down=1|Up=0] [modifiers_bitmask]`
   - `0x03 MouseWheel`：`[0x03] [delta_x (int16)] [delta_y (int16)]`（保留高精度滚轮步进）
   - `0x04 KeyScanCode`：`[0x04] [hardware_scancode (uint16)] [action: Down=1|Up=0] [flags: ExtendedKey]`（一律传物理 `KeyboardEvent.code` 映射的硬件扫描码 `KEYEVENTF_SCANCODE`，彻底避免中文输入法激活导致 CAD 快捷键失效）
   - `0x10 Resize` / `0x11 Clipboard` / `0x12 FileChangedNotify`：UTF-8 JSON 控制消息。
   - **防卡键保护（Stuck-Key Guard）**：浏览器窗口失焦（`blur`）或连接断开时，Agent 自动遍历释放当前按下的全部 `Shift` / `Ctrl` / `Alt` / 鼠标中键状态。

---

## 6. 核心设计四：高速文件双向传输与仿真结果联动方案

彻底淘汰通过 `guacd` 转发的大文件 I/O，围绕现有 `/drive/portal_u{user_id}` 构建 **“存储一处落盘、两端原生直通”** 闭环：

```text
[浏览器 stream.html 悬浮文件抽屉 / 全屏拖拽上传]
       │                          ▲
       │ 1. 4~6并发分片上传        │ 3. Nginx X-Accel-Redirect (/internal-drive/)
       │ (复用 /api/files)        │    内核 sendfile 满速直出 (100~800 MB/s)
       ▼                          │
┌─────────────────────────────────────────────┐
│  统一用户存储卷: /drive/portal_u{user_id}/  │  ──► .vtk/.stl 一键唤醒 viewer.html 本地 3D 预览
└──────────────────────┬──────────────────────┘
                       │ 2. 内网 SMB 3.1.1 (多通道 / 千兆~万兆直连)
                       │    按会话动态映射为本地 Z:\ (用户空间)，NTFS ACL 严格每用户隔离
                       ▼
        [Windows 仿真会话内 ANSYS / Abaqus 直接读写 Z:\]
        (ReadDirectoryChangesW 监听 Z:\Output -> DataChannel 实时弹窗提醒用户下载)
```

### 6.1 四项关键工程落地细节

1. **会话内高速本地盘符 `Z:\` 自动挂载（替代 `\\tsclient\用户空间`）**：
   - 在存储服务器/宿主机暴露内网专用 SMB 3.1.1 共享（仅对计算节点 VLAN 开放 445 端口）。
   - 每个门户用户目录 `portal_u{user_id}` 由 `PortalHostService` 在会话启动时通过动态子共享或受限凭据挂载为该会话专属的 `Z:\`（卷标：`用户空间`），并将仿真软件的默认工作目录（`remote_app_dir`）自动重写为 `Z:\`。
   - **兼容性与性能质的飞跃**：许多老牌 CAE 求解器（如早期 Fortran 编写的求解核）不支持 `\\tsclient\...` UNC 网络路径甚至会直接拒绝创建 Scratch/工程文件，而挂载为标准驱动器盘符 `Z:\` 后 100% 兼容，且 SMB 3.1.1 顺序读写吞吐比 `guacd` RDPDR 快 **8~15 倍**。
2. **Web 流化页内嵌悬浮文件工作台（无需切回门户主页）**：
   - 在 `frontend/stream.html` 顶部集成可自动隐藏的悬浮胶囊栏（`画质/FPS` | `文件传输` | `剪贴板` | `全屏` | `退出`）。
   - 点击 `文件传输` 滑出侧边抽屉，直接复用现有 `frontend/js/portal-files.js` 与 `portal-uploads.js` 接口，升级前端分片调度器为 **4 并发 Worker 队列** + **全屏拖入文件即传（Drag & Drop）**，上传完瞬间出现在仿真软件的 `Z:\` 打开对话框中。
3. **结果产物主动感知推送**：
   - `PortalStreamAgent` 调用 `ReadDirectoryChangesW` 监控 `Z:\Output`（对应 `config.json` 中的 `results_root`）。当求解器生成新的 `.rst` / `.odb` / `.vtk` / `.csv` 文件且写入句柄关闭稳定 1 秒后，通过 DataChannel 向浏览器右下角推送轻量 Toast（“检测到新仿真结果 `bracket_stress.vtk` (128 MB)，点击下载或在线 3D 预览”）。
4. **策略矩阵与现有数据库 100% 兼容**：
   - 严格继承 `backend/router.py:_resolve_transfer_policy` 的三态权限控制：若某应用配置为 `restricted_remoteapp` 且 `disable_upload=1` / `disable_download=1`，则 `stream.html` 自动隐藏对应上传/下载入口，且后端 `/api/files` 结合活跃会话策略进行二次拦截；剪贴板同步同样严格遵守 `disable_copy` 与 `disable_paste`。

---

## 7. 与当前仓库的代码级对接设计（最小侵入改动）

遵循仓库直接、清晰的工程风格，无需重构现有模块，所有扩展点如下：

### 7.1 数据库增量迁移（新增 `database/migrate_webrtc_streaming.sql`，UTF-8 无 BOM）

```sql
/*!40101 SET NAMES utf8mb4 */;

-- 1. remote_app 扩展流化引擎与 GPU 调度策略（默认完美兼容现有 guacamole 应用）
ALTER TABLE remote_app
    ADD COLUMN stream_engine        VARCHAR(20)  NOT NULL DEFAULT 'guacamole'
        COMMENT 'guacamole/webrtc/auto' AFTER protocol,
    ADD COLUMN gpu_policy           VARCHAR(20)  NOT NULL DEFAULT 'preferred'
        COMMENT 'required/preferred/none' AFTER stream_engine,
    ADD COLUMN allow_guac_fallback  TINYINT(1)   NOT NULL DEFAULT 1
        COMMENT 'WebRTC建连失败或Agent离线时是否自动回退Guacamole' AFTER gpu_policy,
    ADD COLUMN stream_agent_id      VARCHAR(64)  DEFAULT NULL
        COMMENT '关联的 worker_node.agent_id 或流化节点标识' AFTER allow_guac_fallback,
    ADD COLUMN max_fps              INT          NOT NULL DEFAULT 60
        COMMENT '目标最大帧率 (GPU默认60, CPU节点自动钳制为30)' AFTER stream_agent_id,
    ADD COLUMN color_sampling       VARCHAR(16)  NOT NULL DEFAULT 'auto'
        COMMENT 'auto/yuv444/yuv420' AFTER max_fps;

-- 2. active_session 记录当前会话实际命中的引擎与硬件档位（便于监控台直观展示）
ALTER TABLE active_session
    ADD COLUMN active_engine        VARCHAR(20)  NOT NULL DEFAULT 'guacamole'
        COMMENT 'guacamole/webrtc' AFTER queue_id,
    ADD COLUMN active_tier          VARCHAR(30)  DEFAULT NULL
        COMMENT 'GPU_HW_ZEROCOPY/GPU_RENDER_CPU_ENC/CPU_WARP_SOFT/GUACAMOLE_RDP_FALLBACK' AFTER active_engine;
```

*注：节点实时硬件能力直接复用现有 `worker_node.capabilities_json` 与 `worker_node.runtime_state_json` 字段存储，无需重复新建节点表！*

### 7.2 节点心跳能力上报结构（扩展现有 `worker_node.capabilities_json`）

```json
{
  "streaming_supported": true,
  "os_edition": "Windows Server 2022 Datacenter",
  "session_mode": "rdsh_multisession",
  "max_tier": "GPU_HW_ZEROCOPY",
  "gpu_adapters": [
    {
      "name": "NVIDIA RTX A4000",
      "is_software": false,
      "vram_total_mb": 16384,
      "vram_free_mb": 11200,
      "hw_encoders": ["h264_nvenc", "hevc_nvenc", "yuv444"],
      "nvenc_max_sessions": 999,
      "nvenc_active_sessions": 3
    }
  ],
  "cpu_fallback_ready": {
    "warp_dx12": true,
    "mesa_llvmpipe_gl45": true,
    "simd": ["AVX2", "AVX512"],
    "logical_cores": 32,
    "cpu_usage_percent": 28.5
  }
}
```
*(当某台纯 CPU Windows Server 上报时，`gpu_adapters` 为空数组，`max_tier` 自动为 `"CPU_WARP_SOFT"`，调度器一目了然。)*

### 7.3 后端与前端模块清单

| 文件路径 | 操作类型 | 核心职责 |
| :--- | :--- | :--- |
| `backend/resource_pool_service.py` | **增量修改** | 在 `prepare_launch()` 候选成员排序时引入异构算力评分：`gpu_policy='preferred'` 时，按 `Tier-0 (GPU空闲) > Tier-1 (GPU渲染+软编) > Tier-2 (纯CPU空闲)` 自动优选健康节点；`gpu_policy='required'` 时过滤纯 CPU 节点并在满载时入队。 |
| `backend/router.py` | **增量修改** | 在 `launch_app()` 分配节点后判断引擎：`webrtc` / `auto` 且目标节点 Agent 在线时，向节点下发会话预热指令并返回 `redirect_url = f"/stream.html?session_id={session_id}"`；若 Agent 离线且 `allow_guac_fallback=1`，自动走原 `guac_service.launch_connection()` 流程。 |
| `backend/webrtc_router.py` | **新增文件** | 提供浏览器与 Agent 的 WSS 信令交换、TURN 临时 HMAC 凭证签发（RFC 5389/TURN REST API）、以及 `POST /api/remote-apps/sessions/{sid}/fallback-guacamole` 自动回退接口。 |
| `frontend/stream.html` + `frontend/js/stream-client.js` | **新增文件** | 纯原生 JS（零构建步骤，符合仓库前端规范）实现 WebRTC `<video>` 播放器、Pointer Lock 3D 键鼠采集、HUD 延迟/档位显示、5 秒建连超时自动回退、以及内嵌悬浮文件传输抽屉。 |
| `frontend/js/admin-app-modal-ui.js` & `admin-monitor-ui.js` | **增量修改** | 管理后台新建/编辑应用弹窗增加“流化引擎（自动/WebRTC/Guacamole）”与“GPU 策略（优先/强制/仅CPU）”下拉框；实时监控面板显示当前会话命中的档位徽标（`GPU硬编` / `CPU加速` / `RDP兜底`）。 |
| `deploy/docker-compose.yml` & `deploy/nginx/conf.d/portal.conf` | **增量修改** | 增加轻量 `coturn/coturn` 服务容器；Nginx 增加 `/api/webrtc/ws` WebSocket Upgrade 路由代理（保持无 BOM UTF-8）。 |
| `stream-agent/` | **新增子工程** | Windows 端自研 Rust 组件：包含 `portal-host-service.exe`（Session 0 会话激活/硬件自检/SMB 挂载/Mesa 注入）与 `portal-stream-agent.exe`（用户会话内抓屏/硬软编码热切换/WebRTC 推流/键鼠注入）及 `portal-app-shell.exe`（无桌面单应用沙箱外壳）。 |

---

## 8. 未来 Linux 仿真节点无缝扩展预留

本方案的控制面信令协议（`webrtc_router.py`）、前端工作台（`stream.html`）与存储隔离约定对操作系统完全解耦。后续扩展 Ubuntu / Rocky Linux 求解与前后处理节点时：

1. **门户前后端代码 0 改动**：仅需新增 Linux 版 `portal-linux-stream-agent` 对接同一 WSS 信令协议。
2. **Linux GPU / 纯 CPU 同样支持自动分级**：
   - **有 NVIDIA/AMD GPU 的 Linux 节点**：使用 `Headless Xorg / Wayland` 绑定 `/dev/dri/renderD128`（配合 `EGL` / `VirtualGL`），通过 GStreamer `ximagesrc/pipewiresrc -> cudaconvert -> nvh264enc/vaapih264enc -> webrtcbin` 零拷贝推流。
   - **纯 CPU Linux 节点**：Xvfb / Sway headless 自动加载系统自带的 **Mesa `llvmpipe`** 软渲染，配合 GStreamer `x264enc tune=zerolatency speed-preset=ultrafast` 推流，与纯 CPU Windows Server 共享完全一致的动静双态降级体验。
3. **文件直通**：Linux 节点通过 NFSv4 或宿主机 Bind Mount 将 `/drive/portal_u{user_id}` 挂载至 `~/Workspace`，与门户个人空间天然合一。

---

## 9. 分阶段研发落地路线图与验收标准

### 阶段一：单节点流化闭环与 GPU/CPU 双档位原型验证（第 1 ~ 2 周）
- **交付物**：
  1. `stream-agent` MVP：打通 `WGC/DXGI 抓屏 -> NVENC 硬编 / x264 软编自动切换 -> WebRTC 视频与双 DataChannel 键鼠注入`；
  2. 纯 CPU 环境验证包：集成 Mesa3D `llvmpipe` 自动加载与交互动态分辨率（拖拽 `0.7x` / 静止 `150ms` 恢复 `1.0x` 高清帧）；
  3. 门户端 `backend/webrtc_router.py` 与 `frontend/stream.html` 基础播放与输入控制。
- **验收指标**：
  - 在有 GPU 机器上浏览器旋转百万面片 3D 模型：**稳定 60 FPS，内网端到端操作延迟 < 25 ms**，静止画面 1px 网格与文字无色度发虚；
  - 在拔掉显卡 / 禁用显卡驱动的 **纯 CPU Windows Server** 上打开 OpenGL/DirectX 3D 软件：**不报错、不白屏，旋转帧率 >= 25 FPS，松手 150ms 内恢复 1080p 原生清晰度，静止时 Agent CPU 占用 < 1%**。

### 阶段二：多用户多会话隔离与高速文件通道整合（第 3 ~ 4 周）
- **交付物**：
  1. Windows Server `PortalHostService`（Session 0 无头回环激活 + `PortalAppShell.exe` 无外壳沙箱 + 进程退出自动回收会话）；
  2. Windows 11 Pro `Hyper-V + GPU-PV + IddCx` 微虚机池一键初始化 PowerShell 脚本；
  3. SMB 3.1.1 每用户专属 `Z:\` 动态挂载 + `stream.html` 悬浮并发分片上传/X-Accel 下载抽屉 + `Z:\Output` 新结果弹窗提醒。
- **验收指标**：
  - 单台 Windows Server 或单台 Win11 Pro 宿主机支持 **4 ~ 16 名用户同时登录** 各自独立的 3D 仿真会话，弹窗 100% 可见，用户间进程与 `Z:\` 文件严格隔离；
  - 1 GB 网格/结果文件上传与下载速率跑满局域网带宽（千兆网 >= `95 MB/s`），传输期间 3D 视口旋转不掉帧。

### 阶段三：异构池智能调度、运行期自愈与生产上线（第 5 ~ 6 周）
- **交付物**：
  1. 执行 `database/migrate_webrtc_streaming.sql`，完成 `ResourcePoolService` 异构算力评分调度与 `router.py` 双引擎路由；
  2. 完成 NVENC 8 路并发耗尽自动转 `Tier 1` 软编、GPU 异常热切软编、ICE 建连失败 5 秒自动回退 `Guacamole` 的全链路容灾演练；
  3. 部署 `coturn` 容器，完善管理后台 `admin.html` 档位监控徽标与一键切换开关，联动 `viewer.html`（VTK.js）结果轻量化在线预览。
- **验收指标**：
  - 混合接入“带 GPU 的 WinServer + 纯 CPU 的 WinServer + Win11 Pro 工作站”组成同一资源池，模拟 GPU 节点满载、禁用 GPU、封禁 UDP 端口三种故障场景，系统 **100% 自动降级切换成功，零人工介入、零白屏中断**。
