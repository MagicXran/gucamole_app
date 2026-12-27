# 企业内网 Web RemoteApp 纯 CPU 流化架构完善与优化详细设计方案

> 创建日期：2026-12-22 ｜ 最近更新：2026-12-23（合入 `TailRemote` 复用方案、第一性原理 100× 瓶颈、多用户并发边界与 AI 交接总表）  
> 适用仓库：`gucamole_app`（FastAPI RemoteApp Portal + `stream-agent` Rust/C 数据面）；**线上 `20261219-webrtc` 权威源码工作树**：`C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app`（分支 `codex/rgb-portal-preflight-1215`）  
> 硬性约束：**服务端纯 CPU、无物理 GPU**；企业内网专用；严格应用级窗口隔离（禁止以整桌面裁剪冒充隔离）；不破坏现有 Guacamole / WebRTC 默认回退链路；**严禁回显 `password.txt` 凭据**。  
> 参考源边界：`kukuvm/kuku-remote` / `kukuvm/kuku-gfx` 仍严守洁净室（clean-room）自研重写，禁止复制其 `AGPL-3.0-only` 源码；**`LewisOrton/tailremote` 用户已确认获得作者授权可直接改写/复用，本文 §8 仅评估纯技术可行性与实效收益**（注：`libx264` 属独立第三方库，按技术方案单独评估）。

---

## 1. 设计目标与两个核心边界

### 1.1 打破误区：真实物理边界
1. **`kuku-remote` 的 144 FPS 不是纯 CPU 指标**：其源码 `crate/src/h264_vt.rs` 在硬件编码 MFT（NVENC/QSV/AMF/VideoToolbox）路径开放 `144 FPS / 100 Mbps`，但在软件 CPU MFT 路径（`CLSID_CMSH264EncoderMFT`）明确钳制为 **`60 FPS / 24–32 Mbps`**；且在纯软 WARP 服务器上主动跳过 WGC，避免 DWM 软合成与软编抢核。
2. **“优化 1000×”落在综合流媒体效率 $\eta$，而非无物理意义的 25,000 FPS**：

$$
\eta = \frac{\text{FPS}_{\text{eff}} \times Q_{\text{text}}}{\text{AvgBitrate} \times \text{CPU}_{\text{core}\cdot\text{s}} \times T_{\text{tail,P95}}}
$$

| 指标维度 | 改造前基线（仓库实测/源码） | 纯 CPU 目标（分场景） | 改善倍数 |
| :--- | :--- | :--- | ---: |
| 静止/阅读态码率与编码 CPU | 仍轮询 `PrintWindow` + 全帧 8.3 MB 对比 | 休眠 / 四相轻扫 → `0 Kbps` / `< 1%` 编码 CPU | **100×–∞** |
| 局部 UI/文字/菜单帧带宽 | `RGB-LZ4` 262 KB/帧；`JPEG XS 5bpp` 1.30 MB/帧 | `64×64` 无损 Tile（`Solid` 4 B = 4096×）+ 历史缓存 → 1.5–8 KB/帧 | **30×–800×** |
| 交互有效帧率 | Guacamole ~15 FPS；`RGB-LZ4` 12–21 FPS；H.264 24–36 FPS | 界面/2D：**60–120 FPS**；中等 3D：**45–60 FPS** | **2.5×–5×** |
| 尾延迟/卡顿尖峰 | SCTP RTO 冻结 **890–1341 ms**；`write→receipt` **73–98 ms（P95 630 ms）** | P95 帧间隔 **≤ 16.7–20 ms**，无 1 s RTO 冻结 | **45×–80×** |
| 浏览器端额外开销 | 主线程 `putImageData` 8.3 MB + `setTimeout` + 探针 7–18 ms | Worker 直绘 + 按实际窗口尺寸上传 + 无阻塞调度 | 省 **10–25 ms** |

---

## 2. 现状根因矩阵与辩证取舍

综合前期代码审计与三项核心优化方向（渲染链路 / 增量流化 / 浏览器低延迟呈现），再补齐此前遗漏的**传输层死穴**，形成完整的五层根因与优先级排序：

| 层次 | 实测耗时 / 关键缺陷（源码定位） | 辩证评估与设计决策 |
| :--- | :--- | :--- |
| **L4 传输层（此前漏项，P0 首杀）** | `webrtc = "0.17"` 单 SCTP 流（`RTO_MIN=1 s`、`INITIAL_MTU=1228`）；`rgb_channel.rs` `pending.len() < 2` 死窗锁死吞吐（利特尔法则 $2/0.098 \approx 20.4\text{ FPS}$）；H.264 `TrackLocalStaticSample::write_sample` 无包级平滑（夹具狂丢 3,451–6,425 包） | **必须补齐！** P0 立刻改 `TrackLocalStaticRTP` 包级 Pacer + 扩 RGB 动态窗口 + 解耦发送协程；P2 启用仓库已有 `wtransport`（QUIC/WebTransport）彻底消灭 1 s RTO 与队头阻塞 |
| **L2/L3 增量流化与编码（P0–P1，ROI 最高）** | `capture.rs` `stable` 仅维持 `80 ms` 导致低帧率触发双倍 `PrintWindow` 雪崩；`rgb_channel.rs` 参考帧仅认首帧 `id=1`（§7.48 实测 111 帧 0% 命中）；OpenH264 QP 变化竟重建编码器且默认 `SM_SINGLE_SLICE` 导致多线程失效；`resize_frame` 纯 `f32` 标量 | **高度合理，但避开“94% 像素=94% 瓦片”误区！** 必须实测 `64×64`/`32×32` 脏块率与全屏缩放最差工况；增量更新采用统一无损/精度，不违背整帧一致性红线，且反哺传输层大幅降低丢包 |
| **L5 浏览器接收与呈现（P0 除害 / P2 重构）** | `stream-rgb.js` 仅 1 Worker + 2 块缓冲，主线程 `putImageData(1920,1080)` 传满 8.3 MB，`playbackClock` 用 `setTimeout` 易漏 VSync，ACK 绑死在 `putImageData` 之后 | **值得顺手立刻做！** 但别指望它单独让 FPS 翻倍（解码提交中位仅 2.1–2.5 ms）。P0 立刻按实际尺寸局部上传 + 扩缓冲池 + 可选 0 等待直绘；P2 切 `OffscreenCanvas` + WebGL2/CAS + WebCodecs |
| **L1 纯 CPU 绘制与帧源（P0 调度 / P3 破壁）** | Bear4 探针 `Paint→Compose` **23.45 ms**（`19.87 ms` 在 `aboutToCompose` 前），Server 2019 `PrintWindow` 占 **41.01 ms**；隐藏 Guacamole RDP sidecar 施加 `waitable_object` 反压；2018 年旧 `d3d10warp.dll` | **决定重度 3D 终局天花板，但严守通用边界！** 先拆 `19.87 ms` 黑盒；优先动通用层（OS 1 ms 定时器/提权、去 RDP 反压、新版 NuGet WARP vs 多线程 LLVMpipe ABBA、进程级共享内存直出），最后才评估是否碰 Qt/Coin3D 双 pass |

---

## 3. 目标架构全景

```text
[浏览器端 (无插件)]
  ├─ WebCodecs VideoDecoder (桌面 in-flight <= 2, optimizeForLatency)
  ├─ WASM SIMD 洁净室 Tile 解码器 (64x64 无损 + 1024 槽历史缓存)
  └─ OffscreenCanvas + WebGL2 合成器
       ├─ 整数倍缩放 gl.NEAREST（保 CAD 1px 细线）/ 小数倍线性 + CAS 锐化
       ├─ Solid Tile 走 scissor + clearColor 快路径
       └─ 双态节拍：拖拽/输入期 0 ms 直绘；连续匀速动画可选 <= 1 VSync 微平滑

        ▲  [传输面双轨：P0 加固 WebRTC  →  P2 目标 WebTransport / QUIC]
        │  • 通道 1 (可靠高优): 按键 / 点击 / 滚轮 / 布局事务 / 帧确认
        │  • 通道 2 (不可靠):   高频鼠标位移 (Agent 按帧周期合并)
        │  • 通道 3 (独立流):   H.264 视频帧 (包级 Pacer, 长 GOP 8–10s, NACK 自愈)
        │  • 通道 4 (低优独立): 无损 Tile 增量与静止收敛 (<= 48 KiB/批, 可丢弃过期批)

[Windows RemoteApp 节点 (纯 CPU, 无 GPU, stream-agent)]
  ├─ OS 实时调度守卫 (RAII): timeBeginPeriod(1) + ABOVE_NORMAL + Win11 EcoQoS 豁免
  ├─ 帧源抽象 (严守进程组/授权窗口边界)
  │    ├─ P0 兼容: 缓存 PID + 修复 stable 双 PrintWindow + 复用 layer DIB
  │    └─ P3 目标: 脱离隐藏 RDP sidecar → 新 WARP / 多线程 LLVMpipe / 三槽无锁共享内存租约
  ├─ Depth-1 可覆盖最新帧槽 + BGRA 缓冲池复用 (零排队膨胀)
  ├─ portal_tile 洁净室差分与无损编码引擎 (64x64)
  │    ├─ 四相旋转差分 (RotatingQuarter, 屏蔽 alpha, 4 帧 100% 覆盖)
  │    ├─ 子带垂直滚动 / 2D 刚体平移检测 (MoveRectOp)
  │    ├─ 6/7 模式无损编码 (Solid / BiLevel / Palette16 / Palette256 / RLE-QOI+LZ4 / Raw)
  │    ├─ 微更新绕过 (<= 8% 脏块直发无损 Tile，跳过视频编码)
  │    └─ 热点抑制 + 工作单元令牌桶 + 过载熔断 (>= 15 次 > 5ms & > 450us/tile)
  └─ 低延迟视频编码器
       ├─ P0: OpenH264 (动态 SetOption 免重建 + SM_FIXEDSLCNUM_SLICE 真正多线程 + 长 GOP + RTP Pacer)
       └─ P1: 评估 x264 ultrafast zerolatency (sliced-threads, bframes=0, intra-refresh, 可选 high444)
```

---

## 4. 模块详细设计

### 模块 A：`portal_tile` 洁净室增量无损引擎（新增 `stream-agent/src/portal_tile.rs`）

1. **瓦片规格**：固定 `64×64` 逻辑网格（边界裁为实际 `tw×th`，`1..=64`），`1920×1080` 共 `30 × 17 = 510` 块。所有比较严格屏蔽 Alpha 字节（`px & 0x00ff_ffff`），杜绝 GDI/X11 未定义 Alpha 引发误判或黑屏。
2. **四相旋转差分（`RotatingQuarter`）**：
   - 第 $p \in \{0,1,2,3\}$ 帧扫描行 `y = 0`、`y = h - 1` 及满足 `(y & 3) == p` 的行，4 帧实现 100% 行覆盖；
   - `Exact` 模式用于关键帧校验、静止收敛前最终扫描与基准测试。
3. **无损编码模式（零堆分配热循环 + epoch 哈希表）**：
   - `Mode 0 Solid`：1 B 帧头 + 3 B RGB（`64×64` 压缩 **4096×**）；
   - `Mode 1 BiLevel`：2 色调色板 + 1 bit/像素位图（文字、线框、图标）；
   - `Mode 2 Palette16`：≤16 色调色板 + 4 bit/像素打包索引；
   - `Mode 3 Palette256`：≤256 色调色板 + 8 bit/像素索引；
   - `Mode 4 RgbRle`：帧内游程 + 字典索引（适合渐变 UI 与少量抗锯齿边）；
   - `Mode 5 Raw`：原始 RGB24（最坏情况有界兜底，不展开）。
   - P1 扩展：`QOI+LZ4`、`DedupRun`（帧内连续相同 Tile 引用）、`HistoryCacheRef`（1024 槽 `FNV-1a 64-bit & 1023` 跨帧 4 B 引用）、`MoveRectOp`（滚动与刚体拖动）。
4. **调度与保护策略（P1 接入数据面）**：
   - 脏块占比 `≤ 8%`：**Micro-Bypass** 直发无损 Tile，跳过视频编码器；
   - 脏块占比 `> 8%`：走视频编码器，附加 `R8UI` 脏位图；高频更新块（`> 5 Hz`）累积热度暂缓精修；
   - 静止持续 `150 ms`（高延迟链路 `300 ms`）：按确定性工作单元上限（`≤ 1536` 单元/tick、`≤ 48 KiB`/包）逐步将脏块收敛为误差 `0`；
   - 过载熔断：连续 15 tick 编码耗时 `> 5 ms` 且单块 `> 450 µs`，自动退回纯视频流。
5. **真实像素 vs 瓦片度量器（`TileStats`）**：本轮即内置统计 `unchanged_pixel_pct`、`dirty_tile_64_pct`、`dirty_tile_32_pct`、`encoded_bytes`、`mode_histogram`、`encode_us`，用于直接校验“94% 未变化像素”在真实抓帧样本上的实际瓦片收益率。

### 模块 B：OS 实时调度与采集止血（`os_tuning.rs`、`capture.rs`）

1. **RAII 实时守卫 `os_tuning::RealTimeGuard`**：
   - 仅在活跃推流线程内生效：`timeBeginPeriod(1)`（析构时 `timeEndPeriod(1)`）将 Windows 调度粒度从 15.625 ms 压至 1 ms；
   - `SetThreadPriority(THREAD_PRIORITY_ABOVE_NORMAL)`；
   - 动态加载 `kernel32.dll!SetProcessInformation(ProcessPowerThrottling)`，在 Win11/新内核上关闭 `EXECUTION_SPEED` 节流（Server 2019 不支持时静默忽略）。
2. **修复 `stable` 80 ms 触发的双倍 `PrintWindow` 雪崩**（`capture.rs`）：
   - 将原 `t.elapsed() < 80 ms` 改为 `2000 ms`（保持任何句柄/布局变更、最小化、窗口重建、读回失败立刻清空 `last_layout` 走双绘准备），避免 8–12 FPS 重模型下每帧白费 41 ms 预绘制。
3. **复用子图层 `DesktopCapture`**：移出每帧 `let mut layer = DesktopCapture::new()` 循环，消除反复分配/释放风险。
4. **定点整数双线性缩放**：将 `resize_frame` 的 `f32` 每通道乘加改为 `u32` 8-bit 定点整数插值（结果与浮点几乎一致，消除标量浮点转换停顿）。
5. **后续 P0.5 / P3 演进**：用 `SetWinEventHook` 替代每帧两次 `EnumWindows`；在独立进程内测 Mesa/DXGI 共享内存三槽原子租约以彻底消灭 `PrintWindow`。

### 模块 C：H.264 编码热调优与真包级 RTP Pacer（`webrtc_session.rs`）

1. **根治 OpenH264 两个隐藏性能炸弹**：
   - 原代码默认 `max_slice_len = None` → OpenH264 内部采用 `SM_SINGLE_SLICE`，**即使设了 `num_threads(2)` 也无法跨 slice 并行！** 现通过 `EncoderConfig::max_slice_len(1200)`（或在 `reinit` 参数上启用多 slice）配合 `num_threads(cpu_threads)`（按核数钳制 `2..=4`），既真正启用多线程又让单 NAL 贴合 MTU 防 IP 分片。
   - 取消 `qp != encoder_qp` 时销毁重建 `Encoder` 实例的做法（`webrtc_session.rs:637-648`），改用 `raw_api().set_option(ENCODER_OPTION_SVC_ENCODE_PARAM_EXT, ...)` 在线平滑调整 `iMinQp`/`iMaxQp`（失败才回退重建），消除无谓 IDR 尖峰与上下文抖动。
2. **真·包级 RTP Pacer（替换 `TrackLocalStaticSample`）**：
   - 切换为 `TrackLocalStaticRTP` + `H264Payloader` + `Sequencer`；
   - 按 `PORTAL_STREAM_PACING_WINDOW_MS`（默认 `10 ms`）和包数，将大帧（尤其 IDR）的 RTP 包**均匀分散发送**（`pacing_interval = target_window / packet_count`，单帧 `<= 4` 包直接发，无延迟惩罚），保留空闲期仅推进 RTP 时钟不发重复帧的既有契约！
3. **长 GOP 与 NACK 驱动退避**：
   - 运动期周期 IDR 由固定 `2 s` 改为 `PORTAL_STREAM_MOTION_IDR_SECONDS`（默认 `8 s`，钳制 `2..=30`）；
   - `VideoFeedback` 追踪滑动窗口 NACK 增量，持续丢包时自动温和提高 QP / 降码率并延长 IDR 冷却期（默认 `>= 500 ms` 抖动期，PLI 最快 `200 ms` 响应）。
4. **复用 `YUVBuffer` 预分配内存**：`bgra_to_yuv` 改为复用 `Vec<u8>` 奇数裁剪缓冲与预分配 I420 缓冲，消除每帧 3.1–8.3 MB 堆分配。

### 模块 D：RGB 传输窗口解锁与前端低延迟呈现（`rgb_channel.rs`、`stream-rgb.js`、`stream-rgb-worker.js`）

1. **打破 2 帧死窗（P0）**：
   - `rgb_channel.rs` 将 `pending.len() < 2` 升级为可配置窗口 `PORTAL_STREAM_RGB_MAX_PENDING`（默认 `4`，钳制 `2..=8`，同时受在途字节预算上限约束，默认 `3 MB`），在 30–50 ms RTT 下直接将理论吞吐上限翻倍以上。
   - **修复参考帧尺寸变更失活**：当 `use_reference` 开启且检测到窗口尺寸发生变化时，允许重新签发无损关键帧（保留既有 ACK 安全契约：`replacement_reference_requires_ack_even_when_a_key_is_skipped` 测试不变）。
   - **快路径 Alpha-Masked 判重**：替代 `p.bgra == image.bgra` 全量字节对比，避免无效 alpha 字节变化触发无意义全帧重编。
2. **浏览器端即刻止血（P0，保持既有单测 100% 兼容）**：
   - `free` 缓冲区池从 `2` 块扩至 `6` 块，匹配服务端新窗口，杜绝 `RGB decode queue overflow`；
   - `putImageData` 仅上传实际有效区域 `ctx.putImageData(img, 0, 0, 0, 0, picture.width, picture.height)`（小窗立省 50%–80% 上传字节）；
   - `stream-rgb-worker.js` 在 `width < 1920 || height < 1080` 时仅逐行拷贝有效矩形，避免搬运黑边填充像素；
   - 提供 `?rgb_clock=direct` / 默认低延迟开关：交互/拖拽期直接提交绕过 `setTimeout` 等待，消除错过 VSync 的 `16.67 ms` 额外跳帧（同时保留 `playbackClock` 导出与既有行为测试）。
3. **P2 演进（WebTransport + WebGL2 + WebCodecs）**：
   - 接入 `Cargo.toml` 已有 `wtransport = "0.7.2"`，通过 FastAPI `bootstrap` 下发短期证书指纹与一次性会话票据，彻底告别 `webrtc-rs 0.17` 的 `RTO_MIN=1 s`；
   - 前端将主线程 `<canvas>` 升级为 Worker `OffscreenCanvas` + WebGL2（`gl.NEAREST` / `CAS` / `scissor+clear`）+ WebCodecs `VideoDecoder`（`in-flight ≤ 2`）。

### 模块 E：纯 CPU 渲染破壁路线（P3，严格单变量 ABBA）

1. **拆解 `19.87 ms` post-scene 黑盒**：D3D12 异步 Timestamp Query + 检查隐性 MSAA / 透明双 pass / `glFinish`。
2. **三组零侵入通用对照**（同机、同模型、同 1080p）：
   - A：Server 2019 Build 17763 自带 `d3d10warp.dll`（基线）
   - B：隔离目录挂载新版微软官方 `Microsoft.Direct3D.WARP` NuGet `d3d10warp.dll`
   - C：启用 LLVM + AVX2/AVX-512 + Shader Cache 的多线程 Mesa `llvmpipe`（扫 `LP_NUM_THREADS ∈ {4, 6, 8, 12, 16}`，若胜出则直接从线性 CPU 帧缓冲出帧，砍掉 D3D12/DXGI/Readback 多层拷贝！）
3. **脱离隐藏 RDP 反压**：落地独立工作空间代理（`U:` 映射不再依赖 Guacamole RDPDR），验证无 `waitable_object` 限速的控制台/专用席位出帧上限。
4. **Server 2019 vs 2022/2025 决策门**：仅当脱离 RDP 后仍受制于缺少 `CreateForWindow` WGC 或需要 `IddCx 1.7` 远程虚拟显示器时，才立项升级 OS 池。

---

## 5. 验收指标与回滚策略

- **验收口径（最差链路 + P95/P99，不看单次峰值）**：
  - 静止/UI 场景：带宽 `< 1.5 Mbps`，编码 CPU `< 15%`（单核），误差 `0`；
  - 37 实体装配件（1080p）：P95 帧间隔 `≤ 20 ms`（目标 `45–60 FPS`），最长无变化 `< 750 ms`（含首尾 `leadingMs`/`trailingMs`），停止后 `≤ 300 ms` 像素无损收敛；
  - 153k 面轴承（1080p）：记录纯 CPU 物理上限（预期 20–35 FPS）；如无法破 16.67 ms 光栅墙，按实测决策转入服务器 GPU 或模式二/三协同渲染；
  - 回归门禁：`cargo test`、`node --test scripts/pde_wasm/*.test.js`、`pytest` 全绿；所有新开关保留环境变量回退（如 `PORTAL_STREAM_MOTION_IDR_SECONDS`、`PORTAL_STREAM_PACING_WINDOW_MS`、`PORTAL_STREAM_RGB_MAX_PENDING`、`?rgb_clock=smooth`）。
- **并发容量估算公式（64 物理核 / 128 GB / 1 Gbps 网卡，按 70% 水位）**：

$$
N_{\max} = \min\!\left(\left\lfloor \frac{0.75\, C_{\text{phys}}}{c_{\text{idle}} + \alpha_{\text{ui}} c_{\text{ui}} + \alpha_{\text{rot}} c_{\text{rot}}} \right\rfloor,\; \left\lfloor \frac{0.7\, B_{\text{nic}}}{b_{\text{avg}} + z \sqrt{p(1-p)}\, b_{\text{peak}}} \right\rfloor,\; \left\lfloor \frac{0.8\, M}{m_{\text{app+worker}}} \right\rfloor\right)
$$

---

## 6. 本次已落地执行清单与实测结果

| 阶段 | 文件 | 实际落地内容与状态 |
| :--- | :--- | :--- |
| P0 | `stream-agent/src/os_tuning.rs`（新增） | 1 ms 定时器 / `THREAD_PRIORITY_ABOVE_NORMAL` / 动态 EcoQoS 豁免 RAII 守卫；**已通过单测** |
| P0 | `stream-agent/src/capture.rs` | `stable` 窗口从 `80 ms` 提至 `2000 ms`（避免低帧率双倍 `PrintWindow` 雪崩）、复用子图层 `DesktopCapture`、定点整数双线性 `resize_frame`、复用 `YuvScratch` 裁剪缓冲；**已通过单测** |
| P0 | `stream-agent/src/webrtc_session.rs` | 接入 `RealTimeGuard`、OpenH264 多 slice（`max_slice_len(1200)`）+ 动态线程数（`2..=4`）、`TrackLocalStaticRTP` **微突发分组 Pacer**（`pacing_plan`，`>= 2 ms` 间隔规避 Windows 定时器量化）、可配码控上限（`PORTAL_STREAM_MAX_BITRATE_KBPS`）、可配长 GOP（`PORTAL_STREAM_MOTION_IDR_SECONDS`，默认 `8 s`）、NACK 退避冷却（`200 ms → 500 ms`）；**已通过单测与真机 VPN ABBA 实测**（注：`openh264 0.9.10` 未 re-export `ENCODER_OPTION_SVC_ENCODE_PARAM_EXT`，在线 `SetOption` 免重建 QP 留待引入 `openh264-sys2` 或迁移 `x264` 时落地） |
| P0 | `stream-agent/src/live_bench.rs`（新增，`#[cfg(test)]`） | 真机 CPU 与跨机 WebRTC ABBA 基准套件（不进入发布二进制）；**已在 `10.0.9.108` 完成实测** |
| P0 | `stream-agent/src/rgb_channel.rs` | 可配 BDP 窗口（`PORTAL_STREAM_RGB_MAX_PENDING` 默认 `4`，`PORTAL_STREAM_RGB_MAX_INFLIGHT_BYTES` 默认 `3 MB`）、Alpha-Masked 快速判重（`bgra_rgb_equal`）、接入 `RealTimeGuard`；**已通过单测**（单路尺寸变更参考帧重签发需联动前端协议握手，留待 P1 合并处理） |
| P0 | `frontend/js/stream-rgb.js` + `stream-rgb-worker.js` | 缓冲池 `2 → 6` 匹配服务端新窗口、按有效宽高 `putImageData` 局部上传、Worker 仅拷贝有效行、默认直绘（保留 `?rgb_clock=smooth` 回退与全部既有导出契约）；**已通过 16/16 Node 测试** |
| P1 基座 | `stream-agent/src/portal_tile.rs`（新增） | 洁净室 `64×64` 四相旋转差分 + 6 模式无损编码 + 真实抓帧统计基准；**已通过单测与本地 1080p 基准** |
| P1–P3 | 后续迭代 | `portal_tile` 接入数据面（叠加 `QOI+LZ4`、`HistoryCacheRef`、`MoveRectOp`、Hybrid 调度）、`x264 ultrafast` 评估、`wtransport` QUIC、`OffscreenCanvas`+WebGL2+WebCodecs、新 WARP vs 多线程 LLVMpipe ABBA、脱离 RDP sidecar |

### 6.1 本地 1080p 真实抓帧实测（`portal_tile`，Release，单线程无 LZ4 / 历史缓存）

直接在本机 `output/pde-lan-1212/{gui,field}.rgb` 上实测验证了“**像素未变化率 ≠ 瓦片未变化率**”与“**必须走 Hybrid、不能纯无损 Tile 独扛**”：

| 场景 (`1920×1080`) | 未变化像素 | `64×64` 脏瓦片 | `32×32` 脏瓦片 | 裸编码字节 | 编码耗时 | 模式分布 `[Solid, Bi, P16, P256, RLE, Raw]` |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| `gui` 首帧全量 | — | 100.00% (510/510) | 100.00% (2040/2040) | 715,166 B | 3.49 ms | `[205, 67, 156, 82, 0, 0]` |
| `gui` 帧间 `0→1` | **98.02%** | **30.98% (158/510)** | **25.34% (517/2040)** | 310,834 B | 3.90 ms | 增量 |
| `gui` 帧间 `1→2` | **98.04%** | **30.00% (153/510)** | **24.95% (509/2040)** | 305,802 B | 3.66 ms | 增量 |
| `gui` 帧间 `2→3` | **98.04%** | **30.39% (155/510)** | **25.29% (516/2040)** | 307,350 B | 3.66 ms | 增量 |
| `field` 首帧全量 | — | 100.00% (510/510) | 100.00% (2040/2040) | 6,098,613 B | 9.53 ms | `[0, 0, 0, 0, 510, 0]` |
| `field` 帧间 `0→1` | **1.40%** | **100.00% (510/510)** | **100.00% (2040/2040)** | 6,095,783 B | 9.47 ms | 极端最差工况 |

**结论**：
1. `gui` 场景未变化像素达 **98.04%**，但散落变化打脏了 **~30% 的 `64×64` 瓦片（放大约 15×）**；好在 `Solid + BiLevel + Palette` 覆盖 **100%** 工程图瓦片（`RLE/Raw = 0`），叠加 LZ4 / 历史缓存 / 帧间 XOR 后可继续大幅压缩。
2. `field` 连续彩色场下 `dirty64 = 100%`，裸无损瓦片达 **6.10 MB/帧（60 FPS ≈ 2.93 Gbps）**，证实高熵大运动必须切低延迟视频编码，静止后再无损收敛。

### 6.2 自动化验证汇总

- `node --test scripts/pde_wasm/peer.test.js scripts/pde_wasm/receive.test.js`：**16 passed, 0 failed**
- `pytest tests/test_webrtc_streaming.py tests/test_webrtc_frame_report.py -v`：**38 passed, 0 failed**
- `cargo test --manifest-path stream-agent/Cargo.toml`：**19 passed, 0 failed, 5 ignored**
- `cargo test --manifest-path stream-agent/Cargo.toml --features rgb-lz4`：**35 passed, 0 failed, 8 ignored**
- `cargo test --release --manifest-path stream-agent/Cargo.toml -- portal_tile::tests::benchmark_local_captures --ignored`：**1 passed, 0 failed**
- `cargo test --release --manifest-path stream-agent/Cargo.toml -- portal_tile::tests::benchmark_cad_captures --ignored`：**1 passed, 0 failed**
- `cargo test --manifest-path stream-agent/Cargo.toml --features rgb-lz4`（NASM 2.16.03 启用 `SSE2/SSE4.2/quant.o`）：**35 passed, 0 failed, 11 ignored**
- 发布构建 `portal-stream-agent.exe`（`--release --locked --features rgb-lz4` + NASM 2.16.03）：SHA-256 前缀 `6B92CCCC0345`

### 6.3 真机实测（`10.0.9.108` Server 2019 Build 17763 / 32 核 KVM 纯 CPU）

> 说明：隔离目录 `D:\PortalStreamBench-1222\` 运行，测毕已清理；未改动生产文件（`C:\ProgramData\NercarPortal\portal-stream-agent.exe` 与 `D:\PortalRtcApps\freecad\portal-stream-agent.exe` 哈希保持不变）。本轮验证范围覆盖纯 CPU 编码/缩放/瓦片内核及 `10.0.9.108 → 本机 Edge` 真实 VPN 媒体链路（未登录交互式 RDP 会话复测 FreeCAD `PrintWindow` 端到端链路）。

#### 环境与网络关键发现（直接影响 2×–4× 算力与选型）
1. **KVM 虚拟 CPU 缺失 AVX/AVX2/AVX-512**：`10.0.9.108`（`Common KVM processor`，32 核 @ 2.394 GHz，`Microsoft Basic Display Adapter`）实测 `SSE2=true, SSE3=true, AVX=false, AVX2=false, AVX512F=false`。将宿主机 CPU 模式切为 `-cpu host` 可零代码改造成倍释放 WARP / LLVMpipe / OpenH264 / x264 / LZ4 向量吞吐。
2. **OpenH264 构建陷阱**：构建环境无 `nasm.exe` 时 `openh264-sys2` 静默回退纯 C（`SSE2=false, SSE42=false, quant.o=false`）；本轮已挂载便携版 NASM 2.16.03 校验启用 x64 汇编（`SSE2=true, SSE42=true, quant.o=true`）。
3. **老旧软件渲染库**：系统 `d3d10warp.dll` 为 `10.0.17763.9020`（2018）；`libgallium_wgl.dll` 仅含 `d3d12`（`has_llvmpipe=false`）；`opengl32sw.dll` 为 `Mesa 12.0.0-rc2`（2016）。
4. **双网络物理上限（381× 带宽差 / 51× 延迟差）**：
   - 内网 LAN（`10.0.9.108 → 10.0.9.93`）：RTT **`0.47 ms`**，TCP 实测 **`4,026.99 Mbps`**（`4.03 Gbps`）。
   - 远端 iNode VPN（`10.0.9.108 → 本机 192.168.100.28`）：RTT **`24 ms`**，TCP 实测 **`10.58 Mbps`**。
5. **Windows 调度器粒度**：PowerShell `Thread.Sleep(1)` 在 `timeBeginPeriod(1)` 前中位 **`15.625 ms`（P95 `15.673 ms`）**，启用后 **`2.001 ms`（P95 `2.017 ms`）**（**7.8×**）。

#### 真机 CPU 内核对照（`1920×1080`，32 核 KVM SSE2-only）
- **`resize_frame`（`1920×1080 → 1280×720`）**：旧 `f32` 标量 **`75.758 ms`（P95 `76.189 ms`）** → 新 `u32` 定点整数 **`7.811 ms`（P95 `7.978 ms`）**（**9.7× 提速**）。
- **`bgra_to_yuv`（`YuvScratch`）**：`2.193–2.331 ms`（P95 `2.407–2.628 ms`）。
- **`bgra_rgb_equal` vs 原始 `==`**：`1.119 ms` vs `0.636 ms`（屏蔽 Alpha 误判；后续可用 SSE2 对齐至 `0.6 ms`）。
- **OpenH264（NASM 汇编，`QP=23`）**：

| 场景 (`1920×1080`) | 旧单 slice 2t | 新 `slice=1200` 2t | 新 `slice=1200` 4t | 探测 8t | 4t 提速比 | 对比 `RGB-LZ4` key |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `assembly37`（真实 37 实体） | 24.364 ms (41.0 FPS) | 21.138 ms | **18.847 ms (53.1 FPS)** | 19.025 ms | **1.29×** | 3.238 ms (219.5 KB) |
| `bearing153k`（真实 153k 轴承） | 21.750 ms (46.0 FPS) | 20.273 ms | **16.833 ms (59.4 FPS)** | 16.818 ms | **1.29×** | 3.821 ms (283.2 KB) |
| `gui`（工程 UI） | 50.011 ms (20.0 FPS) | 33.269 ms | **25.321 ms (39.5 FPS)** | 25.732 ms | **1.98×** | **2.516 ms (74.4 KB, 10× 快)** |
| `field`（连续彩色场） | 18.664 ms (53.6 FPS) | 10.584 ms | **6.157 ms (162.4 FPS)** | 6.965 ms | **3.03×** | 5.725 ms (133.7 KB) |

#### 真实 FreeCAD 3D 运动帧 `portal_tile` 基准（跨 50 帧大位移，裸无损未叠加 LZ4/历史缓存）
- `assembly37`（13 对）：`unchanged_px = 88.33%–94.53%`，`dirty64 = 9.61%–16.27%`（49–83/510），`dirty32 = 7.55%–13.82%`，裸编码 `147–276 KB`，`Raw = 0`。
- `bearing153k`（4 对）：`unchanged_px = 87.59%–92.67%`，`dirty64 = 12.35%–22.55%`（63–115/510），`dirty32 = 9.46%–18.04%`，裸编码 `178–310 KB`，`Raw = 0`。

#### 跨机真实 iNode VPN（`10.58 Mbps / 24 ms`）→ 本机 Edge 1080p ABBA 实测

| 场景 | 模式 | 发送 FPS | Edge 解码 / rVFC | 接收 FPS | 帧间隔 med / P95 | 丢包 / 总包 | NACK / PLI | 冻结 / 最长停顿 | 平均 Mbps |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `assembly37` | `h264_old`（无平滑/单 slice/2t/IDR 2s/无码控） | 41.97 | **0 / 0** | **0.00** | — | **4,310 / 8,616 (50.0%)** | 426 / 54 | — | 8.42 |
| `assembly37` | `h264_old`（复测） | 41.57 | **0 / 0** | **0.00** | — | **1,407 / 8,997 (15.6%)** | 291 / 48 | — | 8.35 |
| `assembly37` | `h264_new` 初版（逐包 `sleep 0.35ms` 量化至 2ms） | 11.21 | 112 / 112 | 11.43 | 84.8 / 109.0 ms | **0 / 3,334 (0.0%)** | 0 / 0 | 0 / 169 ms | 2.55 |
| `assembly37` | `h264_new` 分组 `pacing_plan`（无码控） | 34.85 | 25 / 21 | 21.03 | 36.5 / 102.7 ms | 412 / 9,973 (4.1%) | 229 / 6 | 0 / 158 ms | 7.63 |
| **`assembly37`** | **`h264_new` + `pacing_plan` + `3 Mbps` 码控** | **54.50** | **545 / 509** | **51.49** | **18.2 / 25.8 ms** | **0 / 6,020 (0.0%)** | **0 / 0** | **0 / 152 ms** | **4.06** |
| `assembly37` | `h264_new` + `pacing_plan` + `5 Mbps` 码控 | 36.56 | 367 / 354 | 35.78 | 24.4 / 38.7 ms | **0 / 4,403 (0.0%)** | 0 / 0 | 0 / 144 ms | 2.96 |
| `bearing153k` | `h264_old` | 42.36 | **0 / 0** | **0.00** | — | **1,265 / 8,619 (14.7%)** | 318 / 48 | — | 7.92 |
| **`bearing153k`** | **`h264_new` + `pacing_plan` + `3 Mbps` 码控** | **54.53** | **547 / 509** | **51.40** | **18.2 / 30.4 ms** | **0 / 5,479 (0.0%)** | **0 / 0** | **0 / 164 ms** | **3.57** |
| `field` | `h264_new` + `pacing_plan` + `3 Mbps` 码控（`skip_frames=false`） | 56.80 | 112 / 110 | 11.08 | 18.2 / 24.2 ms | 508 / 9,275 (5.5%) | 145 / 5 | 0 / 7,944 ms | 7.04 |
| `assembly37` | `rgb_old`（`pending=2`） | 3.25 | 32 帧 | 3.57 | 258.7 / 522.8 ms | SCTP ACK 463.2 / P95 837.2 ms | — | max 572.7 ms | 6.26 |
| `assembly37` | `rgb_new`（`pending=4`） | 3.72 | 37 帧 | **4.43 (+24%)** | **207.4 / 324.9 ms (-38%)** | SCTP ACK 380.9 / P95 895.0 ms | — | max 506.0 ms | 7.19 |
| `gui` | `rgb_old`（`pending=2`） | 13.39 | 134 帧 | 13.46 | 52.4 / 103.6 ms | SCTP ACK 97.2 / P95 454.3 ms | — | **max 1,183.7 ms** | 7.97 |
| `gui` | `rgb_new`（`pending=4`） | 8.55 | 84 帧 | 8.36 | 74.2 / 311.6 ms | SCTP ACK 263.1 / P95 1,706.2 ms | — | **max 1,336.9 ms** | 5.09 |

**真机结论与下一步优先级**：
1. 实机捕获并修复了 P0 逐包 `sleep` 在 Windows 定时器下的 `2 ms` 量化 Bug：改为 `pacing_plan`（`>= 2 ms` 微突发分组）并新增 `PORTAL_STREAM_MAX_BITRATE_KBPS` 后，同条 `10.58 Mbps` VPN 上 `assembly37` 与 `bearing153k` 从 **0.00 FPS / 15%–50% 丢包** 跃升至 **`51.40–51.49 FPS` / `0.0%` 丢包 / `0` NACK / `0` PLI / `0` 冻结 / `18.2 ms` 中位帧间隔**。
2. OpenH264 警告 `bEnableFrameSkip = 0` 下码率上限无法硬钳制极端彩色场（`field` 冲至 `7.04 Mbps`），下一轮应在码控启用时联动 `skip_frames(true)` 或动态 GCC/NACK 降码率。
3. `rgb_old/rgb_new` 在 `10.58 Mbps` VPN 上精准复现 RTC22B 的 `1,183.7–1,336.9 ms` `webrtc-rs 0.17` SCTP 1 s RTO 停顿，确认 `pending=4` 仅在低丢包 LAN 有益，VPN 场景必须推进 **P1 `portal_tile` + `QOI+LZ4` 瘦身** 与 **P2 `wtransport`（QUIC/WebTransport）**。
4. 宿主机开启 **KVM `-cpu host`（解锁 AVX2/AVX-512）** 与 **新版 NuGet WARP vs 现代 LLVMpipe ABBA**（替换 2018 旧 WARP 与 2016 Mesa 12）是突破重度 3D 渲染墙的最高性价比动作。

### 6.4 真实浏览器多应用端到端实测（线上 `http://10.0.9.93:8880`，「高清交互」自研模式）

> 测试环境：本机可见 Edge（`1600×900`）经真实 iNode VPN（`10.58 Mbps / 24 ms`）访问线上门户 `20261219-webrtc` 发布版；远端计算节点为 `10.0.9.108`（未部署本轮新编译的 `stream-agent`，生产哈希保持 `AAE3F22F9E1D` / `CC1BC78AF193` 不变）。全部 3D 交互结果均经拖拽前/中/后截图肉眼核验确认画面实际运动；临时测试模型测毕已清理。严守通用 RemoteApp 视角，拒绝针对单一软件（如 FreeCAD）的特殊适配作为主路线。

#### 通用四应用空载基线（100% 静态界面）

| 应用 | 采集路径 | 分辨率 | 首帧耗时 | 解码 FPS | rVFC med / P95 | 码率 / 丢包 / RTT | Agent 采集占比（`stream_metrics`） |
| :--- | :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| `lsrun` | 通用 `PrintWindow` | `1920×1036` | 13,235 ms | 6.41 | 163.5 / 187.9 ms | 0.26 Mbps / 0% / 27 ms | **92.7%**（`9,346.4 ms / 10.09 s`） |
| `ElmerGUI` | 通用 `PrintWindow` | `1920×1056` | 8,453–9,328 ms | ~5.8–6.4 | 157.6 / 200.4 ms | 0.07 Mbps / 0% / 26 ms | **89.6%**（空载 `33.6 ms/次`） |
| `Fluent 2022 R2` | 通用 `PrintWindow` | `1920×1056` | 38,484 ms | 5.46 | 187.9 / 200.1 ms | 0.17 Mbps / 0% / 25 ms | **87.8%**（`8,819.7 ms / 10.04 s`） |
| `freecad` | 定制 `PRESENT2` 钩子 | `1920×1080` | 13,266 ms | 5.84 | 205.9 / 248.4 ms | 0.14 Mbps / 0% / 55 ms | **4.9%–5.5%**（`1.7 ms/次`，仍空发 5 FPS 重复帧） |

> 注：`lsrun`、`freecad`、`Fluent 2022 R2` 空载指标来自 `browser_test_hd/results.json`；`ElmerGUI` 空载采集占比来自同机 `elmer_vtk` 会话前段日志（`20→25 s`）。

#### 真实 3D 交互 / 仿真播放实测（三套独立图形引擎对照）

| 应用与模型（引擎 / 采集） | 操作与画面变化核验 | 解码 FPS | rVFC med / P95 / max | 码率 / 丢包 / NACK | Agent 采集 vs 编码单帧耗时 |
| :--- | :--- | ---: | ---: | ---: | :--- |
| **`FreeCAD` + `bear.fcstd`**（153.6k 面，Qt+Coin3D / `PRESENT2`） | `middle+left` 10s 旋转（`10.37%`） | **34.8**（0 丢帧） | 24.4 / 48.4 / 194.0 ms | 3.82 Mbps / 0.0% / 5 | 采集等待 `23.5–24.7 ms/f`（75.7%–85.7%），转换 `2.1 ms/f`，编码 `10.4–10.8 ms/f` |
| **`FreeCAD` + `t50k.stl`**（50.4k 面环形结，Qt+Coin3D / `PRESENT2`） | `middle+left` 10s 旋转（`12.06%`） | **36.8**（15 丢帧） | 24.2 / 54.8 / 315.2 ms | 2.64 Mbps / 0.5% / 14 | 采集等待 `21.2 ms/f`（80.1%），转换 `2.2 ms/f`，编码 `10.5 ms/f`，`backpressure_skips` `1→10` |
| **`ElmerGUI` + `mesh.msh`**（2.63 MB 有限元网格，Qt+VTK / `PrintWindow`） | `left` 10s 旋转（`9.70%`） | **8.6**（0 丢帧） | 115.1 / 206.0 / 357.5 ms | **5.66 Mbps** / 0.2% / **64** | **采集 `108.8 ms/f`（94.6%）**，转换 `2.4 ms/f`，编码 **`14.5 ms/f`** |
| **`lsrun` → `LS-PrePost 4.8` + `d3plot`**（子进程，32 步 FEA / `PrintWindow`） | 点击 `Play ▶` 播放（`State 2→18`，`0.51%`） | **1.89**（0 丢帧） | 387.5 / 969.5 / 975.6 ms | 0.32 Mbps / 0.0% / 0 | 三窗叠加（`lsrun` + `LS-PrePost` + `Helpful Hints`） |
| **`lsrun` → `LS-PrePost 4.8` + `d3plot`**（子进程，32 步 FEA / `PrintWindow`） | 播放中 `Shift+left` 旋转（`23.54%`） | **0.62**（2 丢帧） | 242.4 / **3,048.1 / 3,048.1 ms** | 0.57 Mbps / 0.0% / 2 | **采集 `700.8 ms/f`**（跨周期累计 `6,307 ms / 9` 帧），编码 `15.5 ms/f`，`idr +4` |

#### 真实浏览器暴露的 7 个通用架构瓶颈（非单软件问题）
1. **通用采集墙（`PrintWindow` 差 4×–56×）**：编码耗时各应用仅 `10.4–15.5 ms/f`（具备 65–95 FPS 能力），但未挂定制钩子的通用软件全被 `PrintWindow` 卡死：`ElmerGUI` 空载占 `89.6%`、旋转飙至 `108.8 ms/f`（`8.6 FPS`）；`LS-PrePost` 子进程三窗叠加飙至 `700.8 ms/f`（`0.62 FPS`、3 s 冻结）。线上仍运行旧 `stable=80 ms` 逻辑，加剧慢帧双倍 `PrintWindow` 雪崩。
2. **全应用空载重复帧与无损精修风暴**：即使 `freecad` 走 `PRESENT2` 几乎零采集开销，空载仍以 `5.0 FPS` 重复编码静止帧（`unchanged_video_frames 82→107`）；所有四款软件静态界面均周期性走 `portal-still-rgb-v1` 发送精修包。
3. **退出必现进程与 RDP 会话泄漏（4/4 复现）**：点击 `#btn-exit` 后应用、`portal-rtc-*` 启动器与断开的 RDP 会话均滞留；叠合 `MaxDisconnectionTime=0`、`fSingleSessionPerUser=1` 与 Server 2019 默认 2 会话上限，连开两次即锁死后续用户并表现为空等 45 s 后黑屏。
4. **多 HWND 原生对话框与多进程窗口撕裂**：`ElmerGUI` 打开 Windows 原生文件对话框出现大块白盒裁切与漂移缩放角标；`LS-PrePost` 子窗口与底层 `lsrun`、启动弹窗叠加产生残留与白边。
5. **远端输入修饰键竞态与组合键丢失**：`ElmerGUI` 键入 `u:\mesh.msh` 丢失 `Shift` 变为 `u;`；Qt 对话框内 `Ctrl+A` 失效。
6. **生产版仍缺本轮限速与微突发 Pacer**：`ElmerGUI` 仅 `8.6 FPS` 即冲出 `5.66 Mbps` 与 `64` NACK；而本轮已在 `10.0.9.108` VPN ABBA 验证微突发 `pacing_plan` + `3 Mbps` 码控可将 3D 推至 `51.4–51.5 FPS / 0 丢包 / 0 NACK`。
7. **纯 CPU 渲染固定开销主导（SSE2-only KVM）**：`freecad` 下 `t50k.stl`（50.4k 面）与 `bear.fcstd`（153.6k 面）三角形数相差 **3×**，但帧率仅差 **`2.0 FPS`（`36.8` vs `34.8`）**，证明瓶颈在后处理 / FBO 读回 / 旧 WARP 固定成本与缺少 AVX2。

#### 面向通用 RemoteApp 的下一步架构优先级
1. **P0 通用生命周期与输入止血（零特定软件耦合）**：
   - 将所有会话纳入可销毁 `Job Object`（`KILL_ON_JOB_CLOSE`），`#btn-exit` 强杀整棵进程树并主动 `logoff` 会话，配置 `MaxDisconnectionTime` 兜底，RDP 席位不足时前端立即明文报错（废除 45 s 静默转圈）。
   - 修复 `stream-client.js` / `input.rs` 的修饰键同步顺序（保证 `Shift`/`Ctrl` 状态在字符/组合键前落盘并防丢）。
   - 静止态改为 **Dirty→Still 单次无损收敛**，彻底停止 `5 FPS` 重复视频编码与周期精修风暴。
   - 立即将本轮已验证的 `pacing_plan` + `PORTAL_STREAM_MAX_BITRATE_KBPS`（补 `skip_frames(true)`）+ `NASM` x64 SIMD + `stable=2000 ms` 合入生产发布包（直接修掉 `ElmerGUI` 高 NACK 和双倍 `PrintWindow` 雪崩）。
2. **P1 彻底淘汰 `PrintWindow` 的通用窗口/进程组采集层**：
   - 评估 **OS 池升级至 Server 2022/2025** 以启用官方 `WGC CreateForWindow`（按授权进程组捕获，免整桌裁剪、不撕裂原生对话框、不卡 `WM_PRINT`），并配合 `SetWinEventHook` 做真实脏事件驱动（静止态 0 轮询 CPU）。
   - 若短期停留在 Server 2019，则探索**通用进程组级**渲染拦截（DXGI/WGL/Vulkan `Present`/`SwapBuffers` 无侵入层）或隔离会话内 `IddCx` / 专用虚拟显示器 + 严格 HWND 掩码合成，取代软件定制 `PRESENT2` 钩子。
3. **P2 宿主机算力与现代软件渲染栈**：
   - KVM 宿主机切换 `-cpu host` 释放 AVX2/AVX-512；同机 ABBA 实测新版 NuGet `d3d10warp.dll` 与多线程 LLVM+AVX2 Mesa `llvmpipe`，一并惠及全部 OpenGL/Direct3D 工业软件。
4. **P3 数据面协议与混合无损编码演进**：
   - 将 `portal_tile` + `QOI+LZ4` + `HistoryCacheRef` 接入数据面（UI/文字/菜单帧比 H.264 快 **10×** 且像素无损），并用 `wtransport 0.7.2`（QUIC/WebTransport）替换 `webrtc-rs 0.17` SCTP，彻底消除 VPN 上 `1.2–1.3 s` RTO 卡顿。

### 6.5 P0 通用合入与按 HWND 自探测混合采集实测（`v4`，哈希 `A0190670115F`）

> 本轮修复全部基于通用平台机制（零单软件特化），并在 `10.0.9.108` 隔离目录 `D:\PortalStreamBench-1222\` 配合无窗口启动器 `RunHidden.exe`（消除控制台遮挡）及本地精简 WebRTC 接收页完成真机实测（测毕已清理，生产哈希未变）。

#### 落地代码与关键修复
- **`stream-agent/src/webrtc_session.rs` + `live_bench.rs`**：启用 `PORTAL_STREAM_MAX_BITRATE_KBPS` 时联动 `.skip_frames(true)`（修复 OpenH264 警告及码率失控）；静止画面超过 `idr_interval` 不再主动重复编码 IDR（仅首帧、运动期间、PLI/FIR 时触发）。
- **`frontend/js/stream-client.js`**：补齐 `syncModifiersForKeyEvent()` 修饰键对齐、过滤修饰键 `repeat`、`visibilitychange` 隐藏时释放全部按键（5/5 行为单测通过）。
- **`scripts/windows/PortalFreeCADLauncher.cs`**：新增 Win32 `ProcessJob`（`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`），主进程与 `streamWorker` 均纳入作业对象（传统 + `MANAGED_APP` 双模式编译通过，x64 实测 `sz=144, assigned=True, killed=True`）。
- **`stream-agent/src/app_window.rs` + `Cargo.toml`**：新增 `DWMWA_CLOAKED` 过滤（同时剔除系统隐藏壳窗口和被 DWM 隐藏的自有幽灵窗），并在既有 `EnumWindows` 遍览中记录前排外部窗口遮挡状态 `is_occluded_by_foreign()`（fail-closed）。
- **`stream-agent/src/capture.rs`**：新增通用 **按 `(HWND, w, h)` 自探测混合采集器**（支持 `PORTAL_STREAM_AUTO_CAPTURE=0` 一键回滚）：
  1. 在 `PrintWindow(PW_CLIENTONLY)` 与 `PrintWindow(PW_RENDERFULLCONTENT)` 间实测择优，若一方非黑像素多出 `> 15%` 则无条件选内容更全的一方；
  2. 仅在**无外部窗口遮挡、非 `WS_EX_LAYERED | WS_EX_TRANSPARENT`、采样与 `PrintWindow` 对齐且快 `≥ 2×`** 时启用 `BitBlt(GetDC(hwnd))`；
  3. **延迟补测晋升**：启动首帧若被临时外部窗口遮挡，不再永久禁用 `WindowDc`，待无遮挡首帧自动补测晋升；
  4. **防误降级复核**：每 120 帧与 `PrintWindow` 核验时，若差异 `> 15%` 则再做一次 `BitBlt(GetDC)` 复核，避免 UI 加载突变引发误降级；
  5. 跳过纯黑（`non_black <= 0.1%`）的次级 `WS_EX_TOOLWINDOW` 幽灵子层。

#### 真机采集方法微基准与三款真实 3D 应用实测

| 目标应用与场景（`10.0.9.108`） | `PrintClient` | `PrintFull` | `BitBlt(GetDC)` | 自探测决策与实测效果 |
| :--- | ---: | ---: | ---: | :--- |
| `LS-PrePost 4.8`（`d3plot` 动画+旋转，`1142×810`） | 141.31 ms | **15.57 ms** | **0.92 ms** | **`PrintFull` 快 `9.1×`；`WindowDc` 快 `153.6×`**，2.5 s 后实拍确认仿真步实时推进（`Time 99.997→29.983`） |
| `ElmerGUI`（`1920×1057` 实测） | 13.10–30.51 ms | 26.66–30.48 ms | **1.37–2.46 ms** | **`WindowDc` 快 `5.3×–22.3×`**；`v3` 稳态 `59.3 FPS` 循环（`47.6%` 墙钟，较旧版 `89.6%` 显著下降），**中央 `WS_EX_TOOLWINDOW` 黑框彻底消失**，静止 `0.05 Mbps` |
| `Ansys Fluent 2022 R2`（`cx2220` 主界面） | 12.84–22.05 ms | 28.52–34.65 ms | **1.43–1.63 ms** | `v4` 实证延迟晋升 **`auto_capture_promoted_window_dc`（`21.35→1.63 ms` = `13.1×`，弹窗 `3.76→0.16 ms` = `23.9×`）**，稳态 `58.2 FPS` 循环，零误降级 |
| `FreeCAD`（`Start` / `ArchDetail.FCStd` / `EngineBlock.FCStd`） | 14.43–**4,257.2 ms** | **30.74–42.11 ms** | 全黑（拒绝） | 自动拒绝黑屏 `WindowDc`；`ArchDetail` 自动避开 `4,257 ms` 异常 `PrintClient` 选 **`PrintFull`（`42.1 ms`，快 `101×`）**；`EngineBlock` 3D 旋转核验 `20.49%` 画面变化（`11.3 FPS`、`0` 丢帧、`0.0%` 丢包、`0.74 Mbps`） |

#### 额外发现的真实平台问题
1. **`Fluent 2022 R2` 启动器交接 Bug**：线上点击 `Fluent Launcher` 的 `Start` 后，`Launcher` 退出码 `0` 拉起 `cx2220.exe`，导致线上启动器误发 `application_exited` 并**直接关闭浏览器标签页**。应改用作业对象或子进程树存活判定替代仅监视启动器 PID。
2. **`10.0.9.108` 未安装 `RDS-RD-Server`**：处于默认 2 会话远程管理模式（`Policy MaxDisconnectionTime = 600000`、`fSingleSessionPerUser = 1`），且线上启动器未开启 `DISPOSABLE_JOB` 编译开关。
3. **Server 2019 未绘制 `1920×1080` 弹出层异常**：`ElmerGUI` 曾出现 `PrintWindow(PW_CLIENTONLY)` 对未绘制弹出窗返回底层残留像素的现象。

#### 验证汇总与上线建议
- `cargo test --manifest-path stream-agent/Cargo.toml --features rgb-lz4`：**`37 passed, 0 failed, 11 ignored`**（Release SHA-256：`A0190670115F9312A0CC050FA8D44E5DAACF350C1CF281BD3E875B6D29F3FE43`）。
- 建议下一步：**先将 `v4` 补丁对齐线上 `20261219-webrtc` 源码分支（保留其既有子进程捕获与 `PRESENT2` 能力，同时合入 `DISPOSABLE_JOB` + `Fluent` 启动器子进程树跟踪），在真实门户 `stream.html` 页面做灰度回归**；随后推进 P1 `portal_tile` + `QOI+LZ4` 混合数据面与 KVM `-cpu host`（AVX2/AVX-512）。
### 6.6 合入线上同源分支（`1d8d`）并灰度实测结果（`v5 → v8`，哈希 `65C6DDFC2314`）

> 关键对齐：确认线上门户 `20261219-webrtc`（`http://10.0.9.93:8880` 及 `.108` 旧代理 `AAE3F22F9E1D` / `CC1BC78AF193`）的权威源码位于工作树 `C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app`（`codex/rgb-portal-preflight-1215`），且已包含 `PRESENT2`/`PRESENT3`、4 线程零分配 `BGRA→I420`、`portal-still-rgb-v1` 及 12 月 20 日未上线的 FreeCAD 静止精修防抖修复。本轮直接基于 `1d8d` 合入 `v4` 通用优化并发布至真实门户完成可见 Edge 端到端验证。

#### 备份与上线版本（可一键回滚）
- **`.93` 备份**：`/data/nercar-portal/backups/pre-v5-20261222/`（`release/` + `container/`）；容器与发行目录同步更新 `stream.html`（`0b73b97d60a7`）、`stream-client.js`（`501e07924232`）、`stream-hybrid.js`（`0a44f449e897`），缓存版本号更新为 `?v=auto1222`。
- **`.108` 备份**：`D:\PortalRtcApps-backup-20261222\`（完整保存原两份代理、4 个启动器、宏与构建脚本）；双处代理更新为 **`65C6DDFC2314`**（NASM 2.16.03 校验 `sse2=True, sse42=True, quant_o=True`），`portal_present.FCMacro` 更新为 **`6452903EA19A`**，4 个启动器均以 `-SupervisedReclaim -DisposableJob` 重编（`freecad=EEAF6E52451A`、`elmer=F7FE3F6304CA`、`fluent=B5950E79E2D6`、`lsrun=3EE000B74157`）。

#### 真实线上 `stream.html`（`1600×900` Edge + `10.58 Mbps / 24 ms` VPN）连续演进实测

| 应用与阶段 | 旧线上（`AAE3F22F9E1D`） | `v5`（`WindowDc` 首版） | `v6`（+ `250 ms` PID 缓存） | **`v8`（+ 内核 Job PID 管道）** |
| :--- | ---: | ---: | ---: | ---: |
| **`Fluent Launcher` 采集占比** | `87.8%`（`8,819.7 ms / 10.04 s`） | `80.9%`（`15.6 ms/次`） | `30.9%`（`5.37 ms/次`） | **`29.9%`（`2,991 ms / 10.00 s`，`5.09 ms/次`）** |
| **`Fluent Launcher → cx2220.exe` 交接** | 点击 `Start` 直接误关标签页 | 标签存活但断流（`owned_pids` 丢子进程） | 15 s 无窗口硬超时断流 | **全链路实时打通！`cx2220` 主窗 `50.2→2.02 ms`（`24.9×`）、弹窗 `0.05–0.36 ms`，`0` 丢帧 / `0.0%` 丢包 / `0` NACK / `22 ms` RTT** |
| **`ElmerGUI`（`1920×1057`）采集占比** | `89.6%`（空载 `33.6 ms/次`，旋转 `108.8 ms/次`，`64` NACK） | `85.5%`（`27.2 ms/次`） | `44.1%`（`7.77 ms/次`） | **`44.7%`（`58.3 FPS` 采集循环），主窗 `14.7→2.29 ms`、菜单 `0.16 ms`、`0` 丢帧 / `0` NACK / 无黑框** |
| **`FreeCAD`（`PRESENT2`）** | 刷 21 条 SWIG 警告 | `capture_total_ms=93.88 ms` | **SWIG 告警清零，`11.06 ms`（`8.5×`），`0` NACK** | 同源保留 `PRESENT2` 与 12 月 20 日防抖 |

#### 本轮真实线上排查新增并已修复的 4 个根因
1. **`CreateToolhelp32Snapshot` 单次 `8.914 ms`（`.108` 137 进程）**：旧 `capture.rs` 每帧调 3–4 次 `owned_pids()`，吞掉 `WindowDc` `85%–92%` 的收益 → 改为 `250 ms` TTL + `GetProcessTimes` 校验 + `for_process_with_owners`/`acquire_with_owners`，再由启动器通过私有 `stdin` 匿名管道直传 `JobObjectBasicProcessIdList`（`owned_pids:...`），稳态快照开销降为 **`0 ms`**。
2. **`Fluent 2022 R2` 多跳短命启动器交接（`fluent 3624 → 中间进程 4068 → cx2220 12152 → fl2220 11836`）**：旧方案既误关标签页又漏掉 `4068` 跳板，且 `15 s` 无窗口硬超时在 `cx2220` 启动途中切回 RDP 回退 → 改为 **Job Object 活跃进程保活 + `stdin` 管道权威 PID 列表 + 子进程存活期 `60 s` 宽限**（通用机制，惠及所有带启动器交接的重型 CAE 软件）。
3. **`FreeCAD` `portal_present.FCMacro` SWIG 告警**：无 Pivy 绑定时 `view.getCameraNode()` 连续刷 21 条告警 → 补 `view.getCamera()` 纯文本解析回退并去重。
4. **已定位但暂未盲改的平台阻断项**：`.93` `config.json` 中 `managed_reclaim_aliases` 为 `None`（故 `#btn-exit` 仍未下发 `4410 rds_reclaim:{pid}`），但 `backend/remoteapp_reclaim.py` 强依赖 `/run/portal-seat-proof` 宿主机外部见证文件；若在无见证服务时直接开启该配置，数据库行会滞留在 `reclaim_pending` 状态。需先部署宿主机离席见证或同步改造回收确认状态机后统一开启。

#### 测试与待续项
- 自动化校验：`1d8d` `cargo test --offline --features present-lab,rgb-temporal --bins` **`94 passed, 0 failed`**、`node --test tests/test_stream_hybrid.mjs` **`6/6`**、修饰键同步单测 **`5/5`**、`PortalFreeCADLauncher.cs` 三种宏组合编译 **`EXIT=0`**。
- 下一步最高收益项：
  1. 补测 `ElmerGUI`（双击 `U:\tube.stl` 避开自动补全）、`Fluent cx2220`（载入 `bench_duct.msh`）与 `FreeCAD`（`EngineBlock` / `ArchDetail`）在 `v8` 下的 10 s 真实 3D 旋转帧率，并实测 `stream-max-bitrate-kbps.txt`（`4500`）与 `stream-max-slice-len.txt` 对高熵场及 VPN NACK 的钳制效果；
  2. 完成 `/run/portal-seat-proof` 宿主见证或无 deadlock 回收闭环后开启 `managed_reclaim_aliases`（彻底消灭 `.108` 2 席位泄漏）；
  3. 推进 P1 **`portal_tile` + `QOI+LZ4` 混合数据面**（将 `5 FPS` 静止维持与高熵 UI 切换进一步瘦身至近零）与宿主机 **KVM `-cpu host`（解锁 AVX2/AVX-512）**。

### 6.7 `v9` 码率控制扫频、静止 RGB 去重（`SST2`）与三款真实 3D 旋转实测（哈希 `DB8B443F2087`）

> 本轮基于 `1d8d` 完成 4 项通用修复并全量发布至 `.93` + `.108`：
> 1. **`webrtc_session.rs`**：修复非 `rgb-temporal` 构建下 `FreeCAD` 被误自动最大化的 `use_present` 门控（`std::env::var_os("PORTAL_PRESENT_LAB").is_some()`）；
> 2. **`webrtc_session.rs` + `PortalFreeCADLauncher.cs`**：新增 `PORTAL_STREAM_RC_SKIP_FRAMES`（`stream-rc-skip-frames.txt`）与 `PORTAL_STREAM_MOTION_QP`（`stream-motion-qp.txt`，上限放宽至 `42`）零重编调参开关，并在 `stream_metrics` 中新增 `dirty_frames`、`openh264_skips`；
> 3. **`webrtc_session.rs` + `stream-rgb.js`**：为 `portal-still-rgb-v1` 增加 `SST2`（`0x32545353`）向后兼容握手与 64 位 RGB（忽略 Alpha）哈希去重；重复静止帧跳过 padding/LZ4 编码，仅发送 **8 字节**复用头并等待 `0xFFFFFFFE` ACK（较 `70,483 B` 重复包缩小 **`8,810×`**）；
> 4. **全量产物哈希**：代理双处 **`DB8B443F2087`**、`PortalFreeCADLauncher.cs` **`843B1A7D39B2`**、前端 `stream-rgb.js` **`cf64fa3522ce`**；4 个启动器均以 `-SupervisedReclaim -DisposableJob` 重编（`freecad=2520273DFAF8`、`elmer=92956242B491`、`fluent=E6995859D8E2`、`lsrun=6219FB1B2A13`）。

#### `ElmerGUI + c_mesh.msh`（`1920×1056` 线框 3D，10 s 连续旋转，`10.58 Mbps / 24 ms` VPN）受控对比

| 版本与参数 | 解码 FPS | 中位间隔 | P95 间隔 | 最大卡顿 | 丢包率 | NACK | PLI | 码率 | `diff (0→1 / 1→2 / 0→2)` |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| `v8` `Off / QP=28 / pace 12` | `2.20` | 54.6 ms | 254.5 ms | `2,460.3 ms` | **`53.98%`** | **`562`** | **`10`** | 8.60 Mbps | `12.09 / 0.00 / 12.09%` |
| `v8` `RC 3500 / pace 6 / skip=1` | `5.70` | 212.1 ms | 230.3 ms | 285.0 ms | `0.00%` | `1` | `0` | 0.90 Mbps | `28.90 / 23.93 / 22.10%` |
| `v9` `Off / QP=34 / pace 7` | `10.50` | 96.9 ms | 170.5 ms | 200.1 ms | `0.00%` | `7` | `0` | 6.66 Mbps | `9.83 / 10.57 / 11.76%` |
| `v9` `RC 6500 / pace 7 / skip=1` | `20.67` | 48.5 ms | 91.0 ms | 218.1 ms | `0.00%` | `18` | `0` | 4.57 Mbps | `13.06 / 10.96 / 13.17%` |
| `v9` `RC 4500 / pace 6 / skip=0` | `25.38` | 36.3 ms | 66.6 ms | 194.2 ms | `0.00%` | `1` | `0` | 5.13 Mbps | `13.06 / 11.17 / 12.92%` |
| `v9` `RC 7500 / pace 8 / skip=0` | `25.72` | 36.4 ms | 84.8 ms | 242.3 ms | `0.00%` | `15` | `0` | 5.04 Mbps | `11.57 / 10.67 / 12.52%` |
| **`v9` `RC 6500 / pace 7 / skip=0`（线上默认）** | **`27.36`** | **`36.3 ms`** | **`66.7 ms`** | **`200.0 ms`** | **`0.00%`** | **`2`** | **`0`** | **`5.51 Mbps`** | `11.74 / 11.80 / 13.25%` |
| `v9` `RC 8000 / pace 9 / skip=0 / QP=30` | **`28.06`** | **`36.3 ms`** | **`67.3 ms`** | **`187.4 ms`** | **`0.00%`** | **`1`** | **`0`** | **`5.43 Mbps`** | `11.84 / 10.61 / 12.92%` |

- **根因实锤**：`rc6500_p7_skip1` 日志显示 `dirty_frames=460` 中 **`openh264_skips=205`（`44.6%`）**；关闭 `skip_frames` 后 `openh264_skips=0`，相对 `v8` 默认未限速（`2.2 FPS / 53.98% 丢包 / 2,460 ms 卡顿`）提升 **`12.4×` 解码 FPS、`12.3×` 更低最大卡顿、`281×` 更少 NACK、零丢包零 PLI**。
- **当前默认保留**：`C:\ProgramData\NercarPortal\` 保留 `stream-max-bitrate-kbps.txt=6500`、`stream-rtp-pace-mbps.txt=7`、`stream-rc-skip-frames.txt=0`、`stream-motion-qp.txt=28`（在 `10.58 Mbps` VPN 上保留约 `3.5–5 Mbps` 余量）。

#### `v9` 线上默认档（`6500 / 7 / 0 / 28`）多软件真实交互验证

| 应用与场景 | 分辨率 / 模式 | 解码 FPS | 中位 / P95 | 丢包 / NACK / PLI | 码率 / RTT | 备注 |
| :--- | :--- | ---: | ---: | ---: | ---: | :--- |
| **`FreeCAD + d_bear.fcstd`（`153.6k` 三角面）** | `1920×1080` `PRESENT2` | **`36.34`** | `24.3 / 48.5 ms` | `0.00% / 0 / 0` | `2.55 Mbps / 26 ms` | `use_present` 修复后零崩溃，目视轴承模型完整旋转 |
| **`FreeCAD + g_arch.fcstd`（`A4` 工程图纸）** | `1920×1080` `PRESENT2` | `12.88` | `66.7 / 224.2 ms` | `0.00% / 0 / 0` | `1.95 Mbps / 24 ms` | `41.14%` 大幅面变化，文字锐利清晰 |
| **`Fluent cx2220`（框选拖拽交互）** | `1920×1056` `WindowDc` | **`34.44`** | `24.4 / 54.6 ms` | `0.00% / 0 / 0` | `0.50 Mbps / 21 ms` | 实测日志验证 `supports_reuse=true` 与 `reused_count=10`（`SST2` 8 B 复用生效） |

#### 验证结论、已知待查与下一步优先级
- **自动化测试**：`1d8d` `cargo test --offline --features present-lab,rgb-temporal --bins` **`94 passed; 0 failed; 10 ignored`**；`tests/test_stream_hybrid.mjs` **`6/6`**；`stream-rgb.js` `SST2` 复用与旧端拒绝单测通过；`PortalFreeCADLauncher.cs` 三种宏组合编译通过（`EXIT=0`）；测毕已清理 `.93:/data/nercar-portal/drive/portal_u1/` 7 个临时测试模型与 Fluent 日志，`.108` `qwinsta` 无残留用户会话。
- **已知待查项**：
  1. **`Fluent cx2220` `Key Behavioral Changes` 弹窗（`600×280`）白框残留**：实测 `File -> Import` 菜单与点击 `OK` 后，该弹窗位置出现纯 `#FFFFFF` 矩形（`587×274` 缩放后），需下轮以 `stream-auto-capture.txt=0` 对照验证是否由子窗 `WindowDc` 采样差异引起并修复；
  2. **`Fluent` 3D 网格加载未闭环**：`b_duct.msh` 在 Fluent 中报 `Build Grid: Aborted due to critical error`，后续需使用标准 Fluent ASCII `.msh` 或 STL 导入并在 `Rotate` 模式下实测 3D 网格旋转帧率。
- **后续高收益路线**：
  1. 宿主机 **KVM `-cpu host`（解锁 AVX2/AVX-512）** + `d3d10warp.dll` / LLVM+AVX2 Mesa `llvmpipe` ABBA 实测；
  2. 部署 `/run/portal-seat-proof` 宿主机离席见证后开启 `managed_reclaim_aliases`（根除 `.108` 2 席位泄漏），并规划 `RDS-RD-Server` + CAL；
  3. 接入 `portal_tile.rs`（`64×64` 无损 6 模式 + `QOI+LZ4` + `HistoryCacheRef`）并评估 `wtransport 0.7.2`（QUIC/WebTransport）。

---

## 7. 当前进展总览（AI 接手速读快照，2026-12-23）

> **状态声明**：自 `v9`（`DB8B443F2087`）部署并完成 §6.7 基准后，**本轮未修改任何业务代码**（仅完成第一性原理审计、多用户并发核验、`TailRemote` 源码审计，并更新本设计文档）。下一位接手 AI 可直接依据 §7–§10 执行，不必重复摸底。

### 7.1 权威源码树、构建环境与线上部署清单

- **权威开发工作树**：`C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app`（含 `v5 → v9` 全部未提交改动 + 12 月 19–20 日既有改动）。主仓库 `d:\Nercar\NanGang\PSD\Apps\gucamole_app` 仅同步了设计文档与洁净室 `stream-agent/src/portal_tile.rs`（817 行，**尚未接入 `1d8d`**）。
- **离线 Rust/NASM 构建环境变量（构建 `1d8d` 必备）**：
  - `PDE_LZ4_DIR=D:\Nercar\NanGang\PSD\Apps\gucamole_app\output\pde-lan-1212\lz4-1.10.0\lib`
  - `PDE_BROTLI_DIR=C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app\output\rtc19i\brotli-1.2.0\c`
  - `CARGO_TARGET_DIR=C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app\output\rtc23f\target`
  - `PATH` 前置 `C:\Users\ZDxia\.codex\worktrees\1d8d\gucamole_app\output\rtc22a\tools\nasm-2.16.03`
  - 单测：`cargo test --offline --manifest-path "$wt\stream-agent\Cargo.toml" --features present-lab,rgb-temporal --bins`（当前 **`94 passed; 0 failed; 10 ignored`**；`webrtc_session.rs:2018` 有 1 个无害 `unused_mut` 警告）
  - 发布：`cargo build --offline --locked --release --manifest-path "$wt\stream-agent\Cargo.toml" --features present-lab,rgb-lz4`
- **双机线上资产与 SHA-256 前 12 位（凭据仅存于 `password.txt`，严禁输出）**：
  - **`10.0.9.93:8880`（CentOS 7，8 vCPU KVM，暴露 `avx2 fma bmi2 avx512f/bw/vl/vbmi`）**：
    - `nercar-portal-portal-backend-1` 叠加目录 `/data/nercar-portal/releases/20261219-webrtc/`（注：`/app/frontend/` 与 `/app/config/` 在**容器内部**，非宿主机挂载，发布前端时须双处同步）。
    - 前端：`stream.html` `0b73b97d60a7`、`stream-client.js` `501e07924232`、`stream-hybrid.js` `0a44f449e897`、`stream-rgb.js` `cf64fa3522ce`（已支持 `SST2` 8 B 去重）。
    - 数据库应用：`id=4 lsrun`、`id=5 ElmerGUI`、`id=6 Fluent 2022 R2`、`id=7 freecad`（均 `stream_engine='auto'`、`max_fps=60`、`allow_guac_fallback=1`）；**`resource_pool` 当前为空 `[]`**。
    - 备份：`/data/nercar-portal/backups/pre-v5-20261222/`；驱动测试目录 `/data/nercar-portal/drive/portal_u1/` **已清理干净**（仅留 `.portal-stream`）。
  - **`10.0.9.108`（Windows Server 2019 Build `17763`，32 vCPU `Common KVM processor` / `i440FX`，仅 SSE2/SSE3 无 AVX/AVX2/AVX-512，32 GB RAM，非 RDS 仅 2 会话上限）**：
    - 代理双处：`C:\ProgramData\NercarPortal\portal-stream-agent.exe` 与 `D:\PortalRtcApps\freecad\portal-stream-agent.exe`，均为 **`DB8B443F2087`**（15,866,880 B）。
    - 启动器（`-SupervisedReclaim -DisposableJob`）：`freecad=2520273DFAF8`、`elmer=92956242B491`、`fluent=E6995859D8E2`、`lsrun=6219FB1B2A13`；`PortalFreeCADLauncher.cs` `843B1A7D39B2`；`portal_present.FCMacro` `6452903EA19A`。
    - 当前生效配置（`C:\ProgramData\NercarPortal\`）：`stream-portal-url.txt=ws://10.0.9.93:8880`、`stream-max-bitrate-kbps.txt=6500`、`stream-rtp-pace-mbps.txt=7`、`stream-rc-skip-frames.txt=0`、`stream-motion-qp.txt=28`（**关键缺项：`stream-mesa-threads.txt` 不存在 → `LP_NUM_THREADS` 默认回退至 `30`！**）。
    - 图形栈：`HKLM\...\OpenGLDrivers\MSOGL` 指向 `mesadrv.dll`（Mesa `26.1.3.0`，61.57 MB）；`d3d10warp.dll` 为 `10.0.17763.9020`；`opengl32.dll` 为 `10.0.17763.1`。
    - 备份：`D:\PortalRtcApps-backup-20261222\`；`qwinsta` 当前**无残留用户会话**。
- **网络基线**：`.108 → .93` LAN 为 `4,026.99 Mbps / 0.47 ms`；`.108 → 测试 PC` iNode VPN 为 `10.58 Mbps / 24 ms`（**尚待实测确认是单用户独享还是多用户共享出口**）。

### 7.2 当前线上 `v9` 基准与未决问题

- **线上 `v9` 默认档（`6500 / 7 / skip=0 / QP=28`）真实浏览器成绩**：
  - `ElmerGUI + c_mesh.msh`（`1920×1056` 10 s 旋转）：**`27.36 FPS`**, `36.3 / 66.7 / 200.0 ms`, `0.00%` 丢包, `2` NACK, `0` PLI, `5.51 Mbps`（`RC 8000 / pace 9 / QP=30` 可达 `28.06 FPS / 5.43 Mbps / 1 NACK`）。
  - `FreeCAD + d_bear.fcstd`（`153.6k` 面，`PRESENT2`）：**`36.34 FPS`**, `24.3 / 48.5 / 236.3 ms`, `0.00%` 丢包, `0` NACK, `2.55 Mbps`。
  - `FreeCAD + g_arch.fcstd`（`A4` 工程图，41.14% 变化）：`12.88 FPS`, `66.7 / 224.2 ms`, `0.00%` 丢包, `1.95 Mbps`。
  - `Fluent cx2220`（框选拖拽，`WindowDc`）：**`34.44 FPS`**, `24.4 / 54.6 ms`, `0.00%` 丢包, `0.50 Mbps`（日志实证 `SST2` `reused_count=10`）。
- **未决项（勿遗忘）**：
  1. `Fluent cx2220` `Key Behavioral Changes`（`600×280`）弹窗纯 `#FFFFFF` 白框残留：待用 `stream-auto-capture.txt=0` 对照定位是否为 `WindowDc` 采样偏移。
  2. `Fluent` 测试网格 `b_duct.msh` 报 `Build Grid: Aborted due to critical error`：需换合法 Fluent ASCII `.msh` 或 STL 在 `Rotate` 模式补测 3D 旋转 FPS。
  3. `.93` `config.json` 未开启 `managed_reclaim_aliases`：须先部署 `/run/portal-seat-proof` 宿主机离席见证（配套 `scripts/windows/Observe-PortalSeat.ps1`）再开启，否则 DB 会话行会卡在 `reclaim_pending`。
  4. `stream-agent/src/webrtc_session.rs:2018` 的 `unused_mut` 警告及若干既有 `dead_code` 警告（其中 `capabilities.rs:39` 的 `compute_mesa_thread_quota` 仅被单测引用，生产未接线）。

---

## 8. `TailRemote`（`LewisOrton/tailremote`）技术复用与改写方案

> 结论先行：**不建议第一天就把 `webrtc-rs 0.17` 整栈换成 `TailRTC`**；最高 ROI 是按 **P0 → P1 → P2** 分批复用它已经验证成熟的编码参数、前端防抖/自愈 JS、包级准入、拥塞控制与文件让路状态机。

### 8.1 可复用清单（按技术可行性与实效 ROI 排序）

| 优先级 | `TailRemote` 源模块 | 咱们 `1d8d` 现网实锤缺口（精确位置） | 复用/改写方案 | 预期效果与风险控制 |
| :--- | :--- | :--- | :--- | :--- |
| **P0-1** | `linux/src/encoder/tr_encoder_sw.c`（L431–483, L609–620） | `webrtc_session.rs:585-615` 未关 `adaptive_quantization` 与 `background_detection`（`openh264-0.9.10` 默认均为 `true`）；`webrtc_session.rs:779` 锁死 `profile-level-id=42e02a`（Baseline/CAVLC）；`needs_idr`（L656）与编码循环默认每 `2 s`（混合模式 `6 s`）强插 IDR，覆盖了 `uiIntraPeriod=0` | `openh264-0.9.10` 已暴露对应 API：关闭 AQ/背景检测/降噪/场景切换检测；保持 `skip_frames(false)`（印证 `v9` 结论）；增加开关取消周期 IDR（仅首帧/PLI/FIR/尺寸变化插 IDR）；新增环境变量 A/B 测试 **`Main(4d002a)` / `High(64002a)` + CABAC**（初始化失败自动回退 Baseline `66`）；动态调码率严守**升先 `MAX` 后 `TARGET`、降先 `TARGET` 后 `MAX`** | CAD 细线（`ElmerGUI`）预计省 **15–25%** 码率并消除 `2 s / 6 s` IDR 毛刺；需在 `.108` SSE2 上实测 CABAC CPU 增量与浏览器 SDP 协商兼容性 |
| **P0-2** | `web/codec.js`（L39–63, L375–420） | `stream-client.js:596` 硬编码 `playoutDelayHint = 0`、`jitterBufferTarget = 0`，在 `21–31 ms` VPN 上易微卡/抖动 | 零构建原生 JS 直接改写接入 `createJitterBufferController`：按 `candidate-pair.currentRoundTripTime` 分档（`<3 ms → 0`、`<15 ms → null`、`>=20 ms → 30 ms`、`>=80 ms → 50 ms`；`400 ms / 900 ms / 5 s` 探测）；并用 `localStorage`（`tr.mc.v1`）按 UA 缓存 `mediaCapabilities.decodingInfo` | 降低 VPN 端播放微卡与抖动；LAN（`<3 ms`）仍维持 `0 ms` 无额外延迟 |
| **P0-3** | `web/presentation-watchdog.js`（全 185 行纯 JS） | `stream-client.js:613`（`maybeRequestKeyframeOnStall`）仅在鼠标拖拽停住 `>=700 ms` 时才发 `request_keyframe`，解码器静默卡死会永久冻帧 | 直接复用两阶段自愈：监控 `framesDecoded` 递增（`>=10`）但 `requestVideoFrameCallback` 为 `0` → Stage 1 执 `srcObject = null` 并在下一帧 rAF 重绑 + 请求关键帧；Stage 2 自动重连/回退。**必须通过 `isSuppressed` 在 `still-rgb` 显示、`rdpActive` 或页面隐藏时暂停检测，防误报** | 消除浏览器解码管线偶发静默冻帧，零额外服务端开销 |
| **P1-1** | `tailrtc/src/tailrtc_send.c`（L81–170） | `webrtc_session.rs:1436` 只检查帧队列 `capacity() == 0`，L1650 入队后才在发包协程切包推送，超大 IDR 易打爆发送端 | 移植 `need_pkts` 预估逻辑至 Rust 发送前：若 `need_pkts > free_slots`，整帧丢弃并置 `kf_pending`；若单帧超槽位上限则触发降码率/降分辨率 | 消除半帧碎片发送引发的 NACK/PLI 雪崩，收紧尾延迟 |
| **P1-2** | `linux/src/encoder/tr_encoder_sw.c`（L220–278） | 当前仅支持 `OpenH264`，缺少更强软件 VBV/CABAC 备选后端 | 改用 `LoadLibraryA("libx264.dll")` 动态加载（`ultrafast` + `zerolatency` + `keyint=infinite` + `scenecut=0` + `bframes=0` + `vbv-bufsize=kbps/2`）；**必须先在 `.108` SSE2 上与 OpenH264 实测 CPU ms/帧 + 码率 + 清晰度对比**（`libx264` 属独立第三方依赖；`-cpu host` 开启 AVX2/AVX-512 后收益会进一步放大） | 评估是否突破 `OpenH264` 在低码率细线与复杂 3D 下的码控与画质天花板 |
| **P1-3** | `shared/transfer_pacer.h`（全 71 行） | `/api/files` 走 **浏览器 ↔ Nginx ↔ FastAPI HTTP**，完全绕过 `stream-agent`，在共享 `10.58 Mbps` VPN 上上传/下载会直接抢占视频带宽 | 架构适配后复用其 AIMD 状态机（视频 BWE/码率跌 `>=5%` → 文件限速减半、最低 `512 KiB/s`、冷却 `500 ms`；安静 `2 s` 后每秒 `×1.5` 恢复）：由 `stream-agent`/前端上报实时丢包/NACK/BWE 遥测至后端，再限速 FastAPI 分片上传与下载（`X-Accel-Limit-Rate` 或按块令牌桶） | 多用户/单用户传大网格文件时保护 3D 交互帧率不断流 |
| **P2a** | `tailrtc/src/bwe.c`（L262–340 等，共 910 行） | `webrtc_session.rs:480-498` **无任何 TWCC/GCC BWE 闭环**，全靠 `.108` 静态 `6500 kbps / 7 Mbps` 文件硬扛 | 轻量化方案：仅将 Trendline GCC + `bwe_is_idle_alr`（防止空闲→突然拖拽被误判拥塞而降速）移植为 Rust 模块，接 `webrtc-rs` TWCC 回调动态调 `OpenH264`/`x264` 码率与 Pacer 速率 | 不动 DTLS/SCTP 即获自适应带宽控制，兼顾多用户共享 VPN 公平性 |
| **P2b** | `TailRTC` 整栈（C11，含 `slab.c`、`bwe.c`、`RFC 4588 RTX`、`sctp.c` `rto_ms=200`） | `webrtc-rs 0.17` 缺 RTX、缺 BWE 闭环且 SCTP 存在 1 s RTO 冻结 | `tailrtc/CMakeLists.txt:110-147` 已原生支持 MSVC（`/experimental:c11atomics`、`ws2_32`、`bcrypt`、`cng_alt.c`、`ecp_p256_alt.c`）。接入 `stream-agent` C FFI 前需补齐 **3 个缺口**（见 §8.2）；**应与 `str0m`（Rust Sans-I/O）及 `wtransport`（QUIC/WebTransport）做单变量 PoC 对比后定型** | 零 malloc 1024 槽发包环 + 真 RTX + 低 RTO SCTP（注：其 README 中 `1440p60` P95 降 92% 为 Apple M3 Pro 硬编数据，纯 CPU 收益须另测） |

### 8.2 `TailRTC` 整栈替换前必须补齐的 3 个 API 缺口（实查 `tailrtc/include/tailrtc.h`）

1. **多 DataChannel 与不可靠模式**：公开回调 `on_datachannel_message(user_data, data, len)` 无 `label`/通道 ID，且仅提供可靠有序发送 `tailrtc_send_datachannel*`。咱们协议依赖 `input-unreliable`（无序 + `maxRetransmits=0`）、`input-reliable` 与 `portal-still-rgb-v1` / `portal-rgb-v1` / `portal-motion-v3`，需改造 `sctp.c`/`sctp_data.c`。
2. **Offer/Answer 方向相反**：`tailrtc_handle_offer()` 为**浏览器 Offer → 宿主 Answer**；咱们现网由 `stream-agent` 主动 `create_offer()`，需同步翻转信令握手角色。
3. **无 TURN / STUN 中继**：仅支持直连 host candidate（LAN/VPN UDP 直通无碍，若存在严格 NAT 需走 TCP/TURN 则不适用），并需为 `.108` 离线构建链准备 Mbed TLS 3.6 或 OpenSSL 3。

### 8.3 明确**不建议复用**的模块（避免走弯路）

- **`windows/host/media/*`**：`WGC` 在 Server 2019 Build `17763` 不具备可用窗口捕获能力；`DXGI` 采全屏会破坏多用户 RemoteApp 隔离；`WMF`（`Encoder.cpp`）依赖硬编，在纯 CPU 节点无效。
- **`TailRemote` 不解决咱们三大系统级主瓶颈**：它本身**无 RemoteApp 窗口隔离、无多用户 RDS 会话编排、不支持 4:4:4**，不会自动消除 §9 列出的冷启动/DLL 探测/33 s 空等与 CPU 指令集屏蔽问题。

---

## 9. 第一性原理 100× 系统级瓶颈与多用户并发保障

### 9.1 已实证的 5 大系统级主瓶颈（连接速度 + 算力 + 带宽）

1. **寄生 Guacamole + `guacd` + 冷 RDP 登录（`ElmerGUI` `10.9 s` 首帧中约 `9.1 s` 消耗在此 + 双流抢带宽）**：`backend/webrtc_router.py:381-423` 在 bootstrap 阶段构造加密连接并落盘 `.request` 文件；`frontend/js/stream-client.js:169-186` 挂载隐藏 `1920×1080` `visibility:hidden` Guacamole `iframe`，后台持续运行 RDP/`guacd` 与 WebRTC 争抢 `10.58 Mbps` VPN。
2. **`WorkingDirectory = @"U:\"` 触发 `29,803` 次跨网络 DLL 失败探测**：`PortalFreeCADLauncher.cs:17,252,261` 将进程工作目录设为映射盘 `U:\`，导致 Windows 加载器跨 `guacd` RDPDR 频繁探测 `\libmmd.dll`、`\mpi_wrapper.dll`、`\python37.dll` 等（近期 `guacd` 日志 2,000 行中占 1,931 行 = **`96.55%`**）。**改法**：进程 `WorkingDirectory` 切回本地目录，仅保留文件对话框默认路径在 `U:\`。
3. **`Fluent` 启动器固定浪费 `32.988 s` 死等**：`PortalFreeCADLauncher.cs:538-544` 循环 `300 × 100 ms` 等待 `fluent.exe` 自身的 `MainWindowHandle`（恒为 `0`），实测日志 `child_started → worker_started` 整整耗时 `32.988 s`。
4. **KVM 屏蔽 `.108` 的 `AVX2/AVX-512`**：同集群 `.93` 已暴露完整 `avx2/fma/bmi2/avx512*`，而 `.108`（`i440FX`）仅见 SSE2/SSE3；一旦宿主机切 `-cpu host`，即可同机 ABBA 对比 `mesadrv.dll`（Mesa `26.1.3`）与 `d3d10warp.dll` 的真实矢量提速倍数。
5. **全帧 4:2:0 编码 + 空载 `5 FPS` 重复 P 帧 + 周期 `6 s` IDR**：`Fluent` 日志实测 `314/481`（`65.3%`）为空载重复帧，3D 旋转实际像素变化仅 `8%–13%`，后续须结合 P0-1 去周期 IDR + `portal_tile.rs` 增量无损引擎。

### 9.2 多用户并发硬结论（纠正与红线）

- **明确废弃 `CreateDesktopW (HDESK)` 单会话塞多用户方案**：`stream-agent/src/input.rs:232-301` 依赖 `GetForegroundWindow` / `SetForegroundWindow` / `GetCursorPos` / `SendInput`，后者**仅作用于单一活动输入桌面**；且同在 `Session 1` 内共享 `HKCU`、`%APPDATA%`、`%TEMP%`、`U:` 与进程可见性。Windows 真正多用户并发隔离**必须走 `1 用户 = 1 RDS 会话`（`RDS-RD-Server` + CAL）**（Linux 原生应用如 FreeCAD/ElmerGUI 可另评估容器 + Xvfb/Mesa）。
- **`.108`（`32 vCPU / 32 GB RAM`）诚实并发上限**：不触发页面文件抖动的安全容量为 **`~10–14` 轻/中量 CAD** 或 **`~5–7` 重度 `Fluent cx2220` + 求解**并发用户（非 24 路重度并发）。
- **现网已查实的 4 个噪声邻居缺陷（多用户必踩）**：
  1. `C:\ProgramData\NercarPortal\stream-mesa-threads.txt` 缺失，`PortalFreeCADLauncher.cs:185-195`（`MesaThreadCount()`）将 `LP_NUM_THREADS` 默认设为 **`30`**；
  2. `stream-agent/src/capabilities.rs:39-43` `compute_mesa_thread_quota(cores, active_sessions)`（钳制 `1..=8`）**未被生产逻辑调用**（仅在 L255–257 测试中出现）；
  3. `webrtc_session.rs:614` 硬编码 `OpenH264` `.num_threads(4)`；
  4. DB `resource_pool` 为空且 `same_user_same_app_limit = 0`，同时 `.108` `stream-max-bitrate-kbps.txt=6500` 为静态值——若 `10.58 Mbps` VPN 为多用户共享出口，2 路并发 `ElmerGUI`（`~11 Mbps`）即打满出口。

---

## 10. 下一步可执行路线图（供其他 AI 直接按序推进）

> **执行原则**：一次只推进一个可回滚阶段；每次变更在 `ElmerGUI + c_mesh.msh`（对比 `v9` 基线 **`27.36 FPS / 5.51 Mbps / 0% 丢包`**）上做真机单变量 A/B；未获用户确认前不盲改生产基础设施（如 `RDS`、KVM `-cpu host`、`managed_reclaim_aliases`）。

| 阶段 | 具体任务与改动范围（权威树 `1d8d`） | 最小验证方式与通过门禁 | 回滚开关 |
| :--- | :--- | :--- | :--- |
| **Phase A（建议首选）：`TailRemote` P0 三件套** | 1. `webrtc_session.rs`：`screen_config()` 关 `adaptive_quantization`/`background_detection`/`enable_denoise`，保持 `skip_frames(false)`；加 env 控制取消定时 IDR 及 A/B `Main/High(CABAC)` vs `42e02a`（失败回退 Baseline `66`）；顺手修 L2018 `unused_mut`。<br>2. `stream-client.js`：接入 `createJitterBufferController`（RTT 自适应 `playoutDelayHint`/`jitterBufferTarget`）+ `decodingInfo` `localStorage` 缓存 + `presentation-watchdog` 两阶段自愈（`still-rgb`/`rdpActive` 时 suppress）。<br>3. （可选同期）`webrtc_session.rs` 补 `need_pkts` 包级准入控制（P1-1）。 | `cargo test`、`node --test`、双端发布后在 `.93:8880` 跑 `ElmerGUI + c_mesh.msh` 10 s 旋转 + `FreeCAD + d_bear.fcstd`；对比 `v9`：码率降 `>=10%` 或尾延迟/NACK 不劣于基线且无 SDP 失败/冻帧误报 | `PORTAL_STREAM_PROFILE` / `PORTAL_STREAM_IDR_PERIODIC` / 前端 URL 参数回退 |
| **Phase B：双用户并发基线（零代码可先测）** | 利用 `.108` 现有 2 个席位，同时用 `admin` 与 `test` 登录运行 `ElmerGUI + c_mesh.msh` + `FreeCAD + d_bear.fcstd`（或双 `ElmerGUI`）同步旋转 10 s；随后下发 `stream-mesa-threads.txt=4` 复测并接线 `compute_mesa_thread_quota` | 记录单用户 FPS/P95/丢包/NACK/CPU/RAM，**实证 `10.58 Mbps` VPN 是单用户独享还是共享出口**，验证 `LP_NUM_THREADS=30 → 4` 的去抖收益 | 删除 `stream-mesa-threads.txt` |
| **Phase C：三大百倍级启动/负载止血** | 1. 移除 `PortalFreeCADLauncher.cs:538-544` `33 s` `MainWindowHandle` 空等循环。<br>2. 将进程 `WorkingDirectory` 移出 `U:\` 至本地目录（保留对话框默认目录在 `U:\`）。<br>3. 设计预热会话与直连拉起 PoC，摆脱隐藏 Guacamole `iframe` 与冷 RDP（目标点击→首帧 `< 200 ms`）。 | 核对 `portal-rtc-fluent-launcher.log` 的 `child_started → worker_started` 耗时降至 `< 2 s`；核对 `guacd` 日志跨网 DLL 失败探测清零 | 保留 `D:\PortalRtcApps-backup-20261222\` 启动器备份 |
| **Phase D：P1 编码/限流 + 开放 Bug 闭环** | 1. A/B `libx264.dll`（`ultrafast/zerolatency/vbv-bufsize=kbps/2`）vs `OpenH264`。<br>2. 将 `transfer_pacer.h` AIMD 状态机适配至 `backend/file_router.py` / Nginx。<br>3. 用 `stream-auto-capture.txt=0` 排查 `Fluent cx2220` 白框；换标准 Fluent ASCII `.msh` / STL 补测 3D 旋转。 | 同模型对比 CPU ms/帧、码率与画质；并发下载大文件时视频 FPS 不雪崩 | 编码后端与限流均保留 env 开关 |
| **Phase E：基础设施与数据面终局演进** | 1. 宿主机开启 KVM `-cpu host`（AVX2/AVX-512），ABBA 实测 `mesadrv.dll` vs `d3d10warp.dll`。<br>2. 确认 `RDS-RD-Server` + CAL，部署 `/run/portal-seat-proof` 宿主见证并开启 `managed_reclaim_aliases` + 配置 `resource_pool` 内存权重准入。<br>3. 将 `portal_tile.rs` 接入 `1d8d`（+ `QOI+LZ4` / `HistoryCacheRef`）；对比 PoC：**P2a（移植 `bwe.c` 到 `webrtc-rs`）** vs **P2b（改造 `TailRTC` C FFI）** vs **`str0m`** vs **`wtransport`（QUIC/WebTransport）**。 | 多用户压测 + 弱网阶梯（`20→4→15 Mbps`）P95/丢包/冻结全面收敛 | 全部走独立特性开关/灰度节点 |
