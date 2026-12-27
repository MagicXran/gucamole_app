# Mesa 26.3.1 整窗呈现实验（RTC19Q / RTC19R）

这是两个**不自动应用**的实验补丁。只在独立目录、单进程、单窗口、无其他业务的测试副本上使用。不得替换系统库、正式软件或门户服务；没有硬编、桌面读回、窗口注入或静默回退。没有通过生产验收。

## 适用条件

- 原版 FreeCAD 1.1.1 是测试程序，不是算法输入。原生层只在本进程 GUI 线程登记的一个窗口、D3D12 WGL 双缓冲、1920×1080、BGRA8、单采样和 7680 字节行距上工作。单独的 Qt 测试发布器使用 FreeCAD 的应用目录；不是 ANSYS 适配器。
- 在独立的 Windows x64 测试目录解开 Mesa 官方 mesa-26.3.1.tar.xz，SHA-256 应为 `4e4e438eac7b840a9383988cbb7c08dad8041da544b9319fc26d319fa7348961`。保留全部原始许可。使用 DirectX-Headers v1.619.1（9e393d6d8a3b30dcc6f2806ef604ec16a27b0d7e）作为 Mesa 的 subprojects/DirectX-Headers-1.0，MSVC 14.44 x64、Meson 1.12.1、Ninja 1.13.2、win_flex_bison 2.5.26、Python 3.12、Mako、PyYAML、packaging 和 ply。
- 在另一独立目录导出包含本补丁与 PRESENT2 Reader 的同一项目版本。不要直接在工作区覆盖带有本地修改的宏。补丁以 LF 文本应用，若检出为 CRLF，可从 Git 对象读取补丁或用 Python 将补丁文本的换行归一后以字节传给 git apply。先 `git apply --check`。Mesa 源码根目录只应用 `mesa-26.3.1.patch`，项目导出根目录只应用 `qt-publisher.patch`。
- 本次构建命令（在独立目录运行，非系统安装）：

```powershell
meson setup build mesa-26.3.1 --buildtype=release --wrap-mode=nodownload -Db_ndebug=true -Dgallium-drivers=d3d12 -Dvulkan-drivers= -Dllvm=disabled -Dgallium-d3d12-video=disabled -Dgallium-mediafoundation=disabled -Dzlib=disabled -Dzstd=disabled -Dshader-cache=disabled -Dexpat=disabled -Dgles1=disabled -Dgles2=disabled -Degl=disabled -Dplatforms=windows
ninja -C build -j 10 src/gallium/targets/libgl-gdi/opengl32.dll src/gallium/targets/wgl/libgallium_wgl.dll
```

只在测试用 FreeCAD 副本的 bin 目录配套使用新构建的两个 DLL。启动时限定 `GALLIUM_DRIVER=d3d12`、`LIBGL_ALWAYS_SOFTWARE=1`、`D3D_ALWAYS_SOFTWARE=1`、`QT_ENABLE_HIGHDPI_SCALING=0`；必须核对实际 renderer 为 `D3D12 (Microsoft Basic Render Driver)`，否则排除。项目的独立 `rgb_peer` 交互测试使用编译时项目根目录下的 `output/pde-lan-1212/FreeCAD-lab`。本机源包中的 fixture.patch 只将这个测试位置指向独立副本，不是运行依赖。

## 测试约束

沿用 RTC19N/O 的单窗测试夹具和显式试验变量，包括 `PDE_CAD_PRESENT=1`、`PDE_RGB_MASK_FAST=1`，每轮新建专属测试目录和随机映射标识。不要跨会话共享映射。保持 Rust 端单一目标进程、窗口布局、尺寸和心跳检查。无头 Edge 只用于提交诊断，不能代替前台物理显示。固定相机、整图质量检查和离散姿态指令属于额外测试插桩，不在这两个补丁中；见本机 RTC19Q 源包。

- native 补丁在 DXGI Present 前直接从当前后缓冲提交一次整图复制，两个固定槽，原始资源状态恢复后才提交显示。不是零拷贝。读取线程等完成事件，使用 portal_lab_take_top 从最近已完成的槽连续复制到顶朝上 PRESENT2 共享表面。旧 portal_lab_take 仍按 PRESENT1 底朝上复制，新 Reader 兼容两种格式。新发布器必须配合新库和新 Reader；缺失符号或格式不支持即失败。同一映射不得更换窗口或行序、倒退序号或复用相同序号换槽。WebRTC 协议和排队额度不变。
- `present.json` 的 counts 下标 0/1/2 是完整窗口、交换链路径和其他路径次数；3/4/5/6 是成功呈现次数、呈现与等待累计纳秒、等待异常数；7/8 是已存在 CPU 显示复制次数和累计步长；9/10/11 为额外提交累计纳秒、失败数和格式编号累加。reads 每条为读取序号、读时已提交序号和本地读取发布毫秒。第三项不包含等待画面、网络和显示。closed 必须为 1。
- 出现 error.json、worker-error.json、缺失退出记录、异常窗口、超限、旧帧倒退或最后一张不一致必须判失败。单窗测试不支持菜单和子窗口，不能移除窗口数量校验。首次调整尺寸时必须在正确尺寸恢复后重启心跳。

### 双槽读回与发布（RTC20Q）

注册锁保护读者与窗口的生命周期。生产端按 `access → target.pin` 提交；消费端按 `consumer → access → completed.pin` 取得已完成槽和提交序号快照，再释放 `access` 并持槽锁执行 Map、复制及 Unmap。持槽锁期间不可回取 `access`。只有消费端更新已读序号。保持两个槽、原 fence 检查和行序不变；不会让下一次提交覆盖正在读取的数据。

在 MSVC x64 开发者命令行运行 `python -m pytest -q -s tests/test_mesa_present_slots.py`。测试从补丁提取同步与复制代码，用 CPU 缓冲和模拟 fence 暂停一个读者，检查异槽推进、同槽保护、失败重试和行序；没有 cl 时跳过。不能由此推算真实 D3D12 完成时间或门户帧率。
- 局限：应用内命令不是远程输入；当前读取与交换共用短临界区；没有验证设备移除、长时间无响应、关闭与窗口重建竞态。故障应由隔离测试进程终止并回收，不能直接常驻生产。保留原始负例，不以均值代替最低滑动秒。

## 批量核对短测（RTC19S）

从仓库根目录运行，例如：

    python -m scripts.mesa_present_lab.check_series output/rtc19r/brepoldA output/rtc19r/breptopB output/rtc19r/breptopC output/rtc19r/brepoldD

每个路径是一轮完整的本机诊断输出。校验单窗口、采集关闭、原生交换、整帧通道及浏览器时间线，跨轮核对相机、模型、视口、时间等，并从原始数据重算指标。不要把不同软件、不同视口或离散与连续动作拼成一组。遇到失败须保留原始数据并记录原因。该脚本不能证明实际构建相同、运动中每张画面的误差、显示器呈现或操作响应；另行核对构建哈希、像素和现场记录。

## RTC19T：整帧通道与门户页面联调

只为一次性隔离实验编译启动器，符号为 `PRESENT_RGB_LAB`，可与 `MANAGED_APP` 同用。不要替换正式启动器。需要原应用副本自身初始化上述发布器；仅传环境变量不会启用发布。本实验仍由测试宏初始化，未验证普通应用开机路径。缺少有效请求、未发布首帧等启动错误会关闭本次启动的应用进程，不得用于有未保存工作的会话。普通编译不启用该行为。

- Worker 构建特性为 `rgb-temporal,present-lab`。按会话启动、指定目标 PID；启动器只等待自己分配的随机事件，首次通知在交接前放回，最长等待约 30 秒。事件不作为身份凭证，Reader 仍独立检查进程、窗口、布局、心跳和序号。强制路径只收 PRESENT2；普通实验 Reader 仍兼容 PRESENT1。必须禁用该测试应用的 Guacamole 回退。
- 门户资源为 `frontend/js/stream-mask-worker.js`、`mask-br.js`、`mask-br.wasm` 和 `mask-br-LICENSE.txt`。用 `scripts/pde_wasm/build_temporal.ps1`、Emscripten 4.0.15 和 Brotli 1.2.0 在空目录复建，再核对 WASM 和归一换行后的文本；不要改写二进制换行。运行 `python -m pytest tests/test_present_rgb_lab.py` 检查编译、事件交接和真实 Worker 解码。需要本机 Edge、Playwright 和 .NET Framework 编译器。
- 在页面中点击「全屏」后，整帧通道收起工具栏，Esc 退出或媒体丢失时恢复。只有物理可用区域足够大才能 1:1；响应式缩小不算通过。断流不主动结束用户的原应用，显式结束和门户回收仍由既有逻辑管理。
- 本地验证用了项目真实信令路由、标准非测试 Worker 和门户静态页面。隔离夹具预建临时会话，替代了数据库、门户登录、RDS 引导、启动请求文件、用户盘和监控持久化。没有用正式账号、外部 TURN 或生产门户。现场部署仍需另验。

## RTC20R 隔离门户启动 FreeCAD

仅在一次性测试目录中使用。编译时同时定义 `MANAGED_APP`、`PRESENT_RGB_LAB` 和 `FREECAD_PRESENT_LAB`。普通构建不启用。测试启动器同级放置本轮的 `portal-stream-agent.exe`、`stream-portal-url.txt` 和 `FreeCAD-lab` 应用副本。不得指向正式安装、用户可写的程序目录或目录链接。

在测试服务器上将 `$lab` 指向已备好上述文件的独立目录，再执行下列命令。构建只生成启动器，不注册 RDS。省略 `-FreeCadPresentLab` 会构建普通版，不可用于此实验。

```powershell
.\scripts\windows\build-published-launcher.ps1 -Alias portal-lab -OutputDirectory $lab -Executable (Join-Path $lab 'FreeCAD-lab\bin\FreeCAD.exe') -FreeCadPresentLab
```

启动器仅为该子进程指定 `QT_OPENGL_DLL` 为副本内 `opengl32.dll` 的绝对路径。只加载发布器 DLL 不能证明 Qt 正在使用同一渲染库。仍须检查实际上下文、完整首帧和交互会话；Session 0 的窗口测试不能替代门户启动。

- `PublishedApplication.Executable` 指向同级 `FreeCAD-lab\bin\FreeCAD.exe` 的完整路径。在该 bin 目录中配套放置 `portal_present.FCMacro`、已按上文在独立导出目录应用补丁的 `qt_present_lab.py` 和两份实验 DLL。
- 使用独立的已授权别名，例如 `portal-lab`，对应 `U:\.portal-stream\portal-lab\`。在隔离门户将其加入 `remoteapp_sidecar_aliases`，启用 `remoteapp_sidecar_enabled`，禁止回退。不要复用 `portal-freecad`，该别名使用不同的请求目录。此构建不创建发布项。
- 仅在没有活动文档时创建空文档。宏不加载模型、不产生运动，要求一个可见的 OpenGL 控件和 1:1 的 1920×1080 应用区。首帧前检查呈现上下文中的 CPU renderer。启动器直接等待首帧事件，最长 30 秒。还需现场确认用户盘挂载、应用启动与 ICE 协商总计能在门户 45 秒内完成。
- 启动测试运行 `python -m pytest -q tests/test_portal_present_startup.py tests/test_present_rgb_lab.py tests/test_webrtc_streaming.py`。本轮在 Server 2019 的 FreeCAD 内置 Python 中验证了 Qt 导入、库加载和共享对象开关。真实应用启动、窗口切换、模型操作与帧率尚待门户联测。此宏只适配 FreeCAD。

## RTC19W：在应用生成绘制命令之前复用几何

仅在一次性 FreeCAD 基准进程中设置 `PDE_FREECAD_TEST=1`。另设 `PDE_CAD_RENDER_CACHE=baseline` 记录对象根节点原值，或 `PDE_CAD_RENDER_CACHE=on` 强制启用 Coin 渲染缓存。未设置时不读写节点。每次新启动，检查 `roots.json` 的类型和前后值。只改变当前测试文档的显示节点，不缓存画面，不改用户配置。对其他软件必须独立验证，不在通用 Agent 中假设有相同接口。

用 `check_series` 对照连续旋转。画质另起进程，以固定相机依次旋转 20 次（每次 11°），再改色、恢复、隐藏、显示、选中、取消选择、改半径、撤销、重做、撤销。对照两个目录：

    python -m scripts.mesa_present_lab.check_poses output/rtc19w/meshchecksamescreenA output/rtc19w/meshrootchecksamescreenB

检查器针对 RTC19W 画质夹具，不会启动服务。除原有指标还需要全屏 bounds、roots、moments、present.reference、source、browser.checks 和 30 份 poseNN.z（应用独立读回的顶朝上完整 BGRA，zlib 压缩）。先验证每个参考画面等于发布槽，再独立量化并按顺序核对 Canvas 的 RGBA 哈希，最后要求两次实验原图逐张相同。只在合成测试模型上保留图像，不能归档业务窗口。离散读回会扰动时序，不得拿本轮耗时验收操作延迟或持续帧率。

### RTC20A：复算浏览器指针至整窗 Canvas 的延迟

    python -O -m scripts.mesa_present_lab.check_inputs output/rtc20a/meshrootscreenTriA output/rtc20a/breprootscreenTriA

仅离线读取本轮隔离探针的目录和同级同名 `.log` 退出记录，不启动应用。要求原版 FreeCAD 测试文档、绘制缓存开启、1920×1080 全屏、DPR 1、每类 20 次。按 `input_plan` 的顺序核对 167 个浏览器事件、229 条 Agent 输入记录及实际相机和选择状态。不可靠移动是独立事件；按下和滚轮在可靠通道各带一个定位包。测试 Agent 不操作系统鼠标，改由隔离窗口内的 Qt 事件入口派发。

- `events.json` 的 swaps 关联应用输入序号和发布序号；`timing.txt` 的 `PDE-SOURCE <编码候选号> <发布序号>` 由实验构建在判重后记录。此短测要求每个候选均发出，不适用于会主动丢弃旧候选的连续运动压测。核对发送、接收、提交、ACK 顺序和 `browser.json` 的逐帧 ACK。错误、缺失、错序均拒绝整轮。
- `present.json` 和 `browser.json` 保存相同网格的 R/G/B 三个平面，各 150×80 点，从 (480,240) 起步长 8。源按最近的 5 的倍数量化，逐点对应 Canvas 的输入图像。额外核对中央模型范围（网格列 40～109）变化，排除任务面板单独刷新。仅用于测量，整帧照常传输，不是全像素误差证明。
- 从浏览器事件到首次提交与该事件最终稳定网格一致的画面，同一浏览器时钟计时。点击从按下计，另列松开计时；每轮前后各 15 次读时钟约束跨进程归因。不把模型仍在悬停色的过渡画面算成选中。该口径可能晚于首个可辨识结果，不能代替系统输入、物理显示或持续帧率验收。

### RTC20D：验证解码线程直绘

仅在隔离测试门户的播放页查询串追加 `&rgbDraw=worker`，不改变会话权限或服务器协商。要求 1920×1080、`portal-mask-br-v2`、支持 Canvas 控制权转移。未指定此参数继续走原始页面绘制。指定后若解码器、画布或媒体通道不可用，须停止并显示错误，不切到视频或 RDP。

- `python -m pytest -q tests/test_present_rgb_lab.py`：用 Edge 和项目 WASM，检查握手、三张连续提交时的接收与绘制回执、已转移画布和尺寸改变后的退出。
- `checkTemporal(bytes, true, true, expected)` 的第四个参数是独立算出的 300 个 RGBA SHA-256 小写十六进制字符串。此检查在发送下一张之前读回页面画布并核对，含三连发后的末帧、错基准和损坏包。仅用于正确性回归；解码返回、页面画布内容与物理显示是三个不同的观测点。

### RTC20F：把 Worker 确认与页面读回分开

`python -m scripts.mesa_present_lab.check_inputs --require-readback DIR` 要求这一轮的 browser.json 有非空 reads；不加开关时仍可复算旧记录。有 reads 时始终严格检查。每条为 [通道帧号, 读前毫秒, 读后毫秒, 尝试次数, 不匹配通道数, 是否前台全屏且 1:1, 实际读回 RGB 网格的 Base64]。须使用同一页面时钟和 RTC20A 相同的采样点及通道顺序。

- 实验页在收到绘制结果后请求动画回调，从页面占位画布读回独立采样；若画布尚未更新最多等待八次，若有后续提交则停止等待旧帧。采样仅用于核验，不改变流分辨率。编码序号关联实际源发布序号，不能按连续源序号推算。
- `operations` 是原提交口径，`page_readback.operations` 用独立读回完成时间重算。未读到的中间帧不补值；错误像素、操作没有对应画面、时间错序或缺少最终读回即拒绝。读回自身耗时计入后者；两者均不能替代用户屏幕显示或现场验收。

### RTC20G / RTC20X：隔离复建整帧掩码解码器

使用 Brotli 1.2.0 源码的 c 目录和 Emscripten 4.0.15。将 `$candidate` 指向已创建的空目录，不直接覆盖门户资产。

```powershell
& ./scripts/pde_wasm/build_temporal.ps1 -Sdk $sdk -Brotli $br -Destination $candidate -SparseWords
Get-FileHash "$candidate/mask-br.wasm", "frontend/js/mask-br.wasm"
```

RTC20X 起，默认和 `-SparseWords` 均按 32 位掩码先校验颜色数量，再按置位次序直接从 BGR 复原 RGBA。该开关保留拒绝覆盖已有 JS 或 WASM 的行为。以上工具链的 WASM SHA-256 为 `5b03233d92c6976646cf396eddfd9ac655d74457be7cbd482d3b6afae2595fd8`。对照旧包用 `78c0e89` 的独立导出，不要在当前工作目录切换或替换文件。

旧实现收到错误的重置包时会先清空参考再报错。现实现先校验，失败时保留原参考及序号；播放器仍然停流，不复用失败的解码会话。浏览器回归见 `tests/test_present_rgb_lab.py`。组包至画布提交用时不代表实际屏幕帧率或操作延迟。

### RTC20H：分离射线相交和拾取详情构造（仅限隔离副本）

目标是测量重复拾取成本，而非缓存或代替原版选择。仅适用于 Coin 4.0.3 的 SoIndexedFaceSet；不是通用发布器，不能解决其他图形库的帧率。原始 src/shapenodes/SoIndexedFaceSet.cpp 按 LF 计算 SHA-256 为 1816d86a08c041dfce82745f2c0b9f9975ae89ed2d4434dc2166ec38b1fc6f19。不要在已安装软件或线上替换 DLL。

1. 在隔离目录用同一套 MSVC x64、CMake、Ninja 和 Boost 1.85 头文件编译未修改的 Coin 4.0.3，使用 Release、COIN_BUILD_TESTS=OFF，保留 build/bin/Coin4.dll 到空对照目录。CMake 4 需把 '-DCMAKE_POLICY_VERSION_MINIMUM=3.5' 整体传入。
2. 在干净源码根目录用 Python 将补丁按 LF 输入 git apply，避免工作树 CRLF 与归档 LF 冲突。重新构建，确认 SoIndexedFaceSet.cpp 实际重编，保留新 DLL 到另一空目录。两份 DLL 的哈希必须不同。
3. 用同一份探针分别输出全部射线结果。示例中 $lab 指向本仓库 scripts/mesa_present_lab，control 与 candidate 位于当前目录，分别仅有各自构建的 Coin4.dll。

```powershell
# 步骤 2，在未打补丁的 Coin 源码树执行，构建目录为 build。
python -c "import pathlib,subprocess,sys;subprocess.run(['git','apply','-'],input=pathlib.Path(sys.argv[1]).read_text(encoding='utf8').encode(),check=True)" "$lab/coin-4.0.3-pick.patch"
cmake --build build
if ($LASTEXITCODE) { throw 'Coin build failed' }
Copy-Item build/bin/Coin4.dll candidate
cl /nologo /std:c++17 /MD /O2 /W4 /EHsc /DCOIN_DLL /Ibuild/include /Iinclude "$lab/check_coin_pick.cpp" build/lib/Coin4.lib
if ($LASTEXITCODE) { throw 'probe build failed' }
if ((Get-FileHash control/Coin4.dll).Hash -eq (Get-FileHash candidate/Coin4.dll).Hash) { throw 'same library' }
foreach ($case in 'control','candidate') {
    Copy-Item check_coin_pick.exe $case
    & "./$case/check_coin_pick.exe" > "$case/hits.txt"
    if ($LASTEXITCODE -or (Get-Content "$case/hits.txt").Count -ne 14850) { throw 'invalid probe' }
}
if ((Get-FileHash control/hits.txt).Hash -ne (Get-FileHash candidate/hits.txt).Hash) { throw 'different picks' }
```

探针覆盖 25 种材质与法线绑定组合、最近命中与全部命中、重叠深度、共享边、退化图元及夹在三角形中的四边形。只对无纹理函数的三维三角形普通射线动作预判未命中，命中走原代码；不更改显示网格或省略实际输入。另需在真实应用上单测交互，不可把探针当作屏幕验证。
