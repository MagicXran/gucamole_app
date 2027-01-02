# 仿真 App 自定义上传、L1/L2 双层生命周期管控与双 SDK 中心详细设计及实施方案

> [!IMPORTANT]
> 本文档基于 2027-01-01 仓库实测基线编写，严格遵循 [PRINCIPLES.md](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/PRINCIPLES.md) 中的 `P1` 至 `P9` 约束与 [GOALS.md](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/GOALS.md) 中的 `G1` 至 `G5` 护栏。客户全程无需手写 `manifest.json`，统一由三卡片动态表单与后端自动探包机制驱动。落地后的真实落盘路径、解压缓存规则、多机五级调度与 `/remote-session/` 中性网关说明见 [2027-01-02-app-distribution-and-remote-session-architecture.md](2027-01-02-app-distribution-and-remote-session-architecture.md)。

## 1. 目标与总体变更概览

### 1.1 业务目标
将平台从“仅管理员手工配置固定商业软件的 RemoteApp 门户”，演进为支持工程师与合作方自主接入轻量化应用、统一管控任务生命周期的工业仿真应用平台：
1. **菜单与职责二分**：原“仿真工作台”更名为**仿真资源**，专职承载重型商业 CAE/CAD 软件与共享容量池；新增**仿真 App**一级菜单，专职承载用户自定义上传及第三方接入的应用；新增**仿真 SDK**菜单组，下设**平台 SDK**版本演进时间线与**仿真 App SDK**接入规范中心。
2. **零 `manifest.json` 的三卡片上传交互**：提供**仿真资源**、**仿真 App**、**仿真计算工具**三张上传入口大卡片，点击后按应用形态渲染动态弹窗表单，由平台自动扫描压缩包入口文件并生成底层运行描述。
3. **四类运行形态与两层接口契约**：统一支持纯前端页面包 `static_h5`、第三方独立 B/S 系统 `external_web`、Windows 可执行程序 `win_exe`、Linux 可执行程序 `linux_bin`；每类均支持 **L1 轻量打开层**（零代码改造直开或跳转）与 **L2 SDK 深度嵌入层**（身份免登、输入注入、进度与流式日志、主动取消、结果归档与 VTK 3D 预览联动）。
4. **管理员全局防重、禁多版本共存开关与七态生命周期**：在后台提供即时生效的防重名、防重复包哈希、禁止同一 App 多版本同时在线等开关，以及草稿、待审锁定、驳回、过审、已上架、主被动下架、归档七态完整闭环。

### 1.2 实施单元（PR）落地顺序与依赖拓扑

```mermaid
flowchart LR
    PR1["PR-1: Schema 演进与后台防重/版本全局策略"]
    PR2["PR-2: 导航重构、仿真资源剥离与双 SDK 中心 [Review Gate]"]
    PR3["PR-3: 三卡片免 manifest 上传探包与七态审核广场 [Review Gate]"]
    PR4["PR-4: H5 跨源沙箱、第三方 B/S 接入与 L2 SDK 网关 [Review Gate]"]
    PR5["PR-5: Windows .exe/.zip 通用受控宿主与 RemoteApp L1/L2"]
    PR6["PR-6: Linux AppImage/tar.gz/ELF 容器运行时与 VNC/SSH L1/L2"]

    PR1 --> PR2
    PR1 --> PR3
    PR2 --> PR3
    PR3 --> PR4
    PR4 --> PR5
    PR4 --> PR6
```

| 单元编号 | 交付主题 | 前置依赖 | 是否需人工交互评审 | 主要触达模块 |
| --- | --- | --- | --- | --- |
| `PR-1` | 数据库幂等迁移、Schema 就绪校验与管理员全局防重及版本共存策略接口/UI | 无，直接基于主干 | 否 | `database/`、`scripts/verify_portal_schema.py`、`backend/user_app_policy_service.py`、`portal_ui/src/modules/admin/` |
| `PR-2` | 导航树改版、“仿真资源”更名收敛、“平台 SDK 版本时间线”与“仿真 App SDK 规范中心” | `PR-1` | 是，菜单与双 SDK 页面交互变更 | `backend/identity_access.py`、`backend/sdk_center_*`、`portal_ui/src/modules/compute/`、`portal_ui/src/modules/sdk/` |
| `PR-3` | 三卡片弹窗动态表单、压缩包自动探包服务、七态审核上下架状态机与“仿真 App”管理广场 | `PR-1`、`PR-2` | 是，三卡片上传与审核后台交互变更 | `backend/user_app_*`、`backend/package_inspector.py`、`portal_ui/src/modules/apps/`、`portal_ui/src/modules/admin/` |
| `PR-4` | Nginx 独立 H5 沙箱源、第三方 B/S `launch_code` 单点免登、`/api/app-sdk/v1/*` 生命周期网关与 `nercar-app-sdk.js` | `PR-3` | 是，跨源沙箱与 L2 任务抽屉交互变更 | `deploy/`、`backend/app_sdk_gateway_*`、`portal_ui/public/sdk/`、`portal_ui/src/modules/apps/` |
| `PR-5` | Windows `.exe`/`.zip` 只读分发、`PortalUserAppLauncher.exe` Job Object 受控宿主与本地 Sidecar L2 管控 | `PR-4` | 否，但需 Windows 实机验收 | `scripts/windows/`、`backend/worker_agent.py`、`backend/launch_strategies.py`、`backend/router.py` |
| `PR-6` | Guacamole VNC/SSH 加密构造、Linux `AppImage`/`.tar.gz`/`ELF` 一次性容器调度与内部固定 VNC 路由代理 | `PR-4`，与 `PR-5` 并行 | 否，但需 Linux 容器宿主机实机验收 | `backend/guacamole_crypto.py`、`backend/linux_container_runtime.py`、`backend/vnc_proxy_router.py`、`deploy/` |

---

## 2. 详细架构设计

### 2.1 导航菜单树与路由重构规范

修改 [identity_access.py](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/backend/identity_access.py#L12-L35) 与 [navigation.ts](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/portal_ui/src/stores/navigation.ts)，形成三大分组结构，所有新增前端页面均采用路由级 `() => import(...)` 懒加载以守住首屏未压缩产物体积 `< 494 KB` 的 `G5` 护栏：

1. **工作台**（`key: "workbench"`，全体登录用户可见）：
   - **仿真资源**（`path: "/compute"`）：由原“仿真工作台”更名；仅展示 `remote_app` / `resource_pool` 商业软件与已过审上架的 `simulation_resource` 资源，移除原 `simulation_app` 页内分类签。
   - **仿真 App**（`path: "/apps"`，原 `/compute/simulation` 307/路由重定向至此）：包含“应用广场”、“我的应用与上传”以及“运行中任务”三大视图区。
   - **用户空间**（`path: "/my/workspace"`）：保持不变。
   - **资源预约**（`path: "/my/bookings"`）：保持不变。
   - **算例库**（`path: "/cases"`）：保持不变。
2. **仿真 SDK**（`key: "sdk"`，全体登录用户可见）：
   - **平台 SDK**（`path: "/sdk/platform"`，原 `/sdk/cloud` 自动重定向至此）：展示平台每次版本迭代的纵向时间线、变更分类标签、详细说明及对应版本客户端/CLI 资产下载。
   - **仿真 App SDK**（`path: "/sdk/simulation-app"`）：展示四类 App 接入标准、L1/L2 接口协议文档、环境变量约定、多语言 SDK 与示例工程下载、以及在线握手自检器。
3. **系统管理**（`key: "admin"`，仅管理员可见）：
   - 保持现有 4 项顶层菜单不变；在 [AdminResourcesView.vue](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/portal_ui/src/modules/admin/views/AdminResourcesView.vue) 内扩展 `自研 App 审核与全局策略` 与 `平台版本与 SDK 发布` 两个懒加载子页签。

### 2.2 三卡片免 `manifest.json` 上传交互与动态字段契约

用户在 `/apps` 切换到**我的应用与上传**页签时，顶部呈现三张上传卡片：**仿真资源**、**仿真 App**、**仿真计算工具**。点击卡片后打开统一动态表单弹窗：

#### 公共字段（全部卡片统一校验）
- `business_category`：`simulation_resource` | `simulation_app` | `compute_tool`，由所点卡片带入。
- `name`：必填，2 至 64 字符；失焦与提交时按管理员判重策略校验规范化名称 `LOWER(TRIM(name))`。
- `app_code`：2 至 48 位小写字母、数字与连字符 `^[a-z0-9][a-z0-9-]{1,47}$`，首次创建可由名称自动生成，落库后不可更改。
- `version`：必填，语义化版本 `^\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?$`。
- `icon`：支持内置仿真图标枚举值或上传 `<= 512 KB` 的 PNG/WebP/净化后无脚本 SVG（服务端剥离 `<script>` 与 `on*` 事件属性防存储型 XSS）。
- `visibility`：`private`（仅自己） | `department`（同 `portal_user.department`） | `public`（全员）。
- `summary`（必填，200 字内）与 `manual_md`（选填，10000 字内，渲染时禁用原始 HTML）。
- `runtime_kind` 与 `integration_tier`（`tier1_launch` | `tier2_sdk`）。

#### 技术运行形态动态字段与自动探包规则

| `runtime_kind` | 允许归属卡片 | 上传物与后端自动探包动作 | 表单动态必填/选填项 |
| --- | --- | --- | --- |
| `static_h5` | `simulation_app`、`compute_tool` | 分片上传 `.zip`；后端 `package_inspector.py` 不落地执行，仅流式读取归档目录树，拦截 `..` 与绝对路径/符号链接（防 ZipSlip），提取全部 `.html` 相对路径返回前端下拉框 | `entry_file`（下拉选 `.html`，默认 `index.html`）、`open_mode`（`embedded` 或 `new_tab`）；L2 增选允许的桥接权限（`workspace_read`、`workspace_write`、`task_lifecycle`） |
| `external_web` | 三类卡片均可选 | 无二进制上传；后端解析 URL，强制 `http/https`，解析 DNS 并拒绝 `127.0.0.0/8`、`::1`、`169.254.0.0/16`、Docker 服务名（`guac-sql`、`guac-web`、`guacd`、`portal-backend`）及容器网段（防 SSRF） | `entry_url`、`open_mode`（`embedded` 或 `new_tab`）、选填 `health_url`；L2 选择 `callback_mode`（平台签发 `client_id/secret` 由第三方主动上报，或配置第三方 `submit_url`、`status_url`、`cancel_webhook_url`） |
| `win_exe` | `simulation_app`、`compute_tool` | 分片上传单 `.exe` 或便携目录 `.zip`；后端读取文件头校验 PE 魔数 `MZ` 与 `PE\0\0` 及 Machine 字段（x64 `0x8664` / x86 `0x014c`）；`.zip` 自动列出所有 `.exe` 相对路径供下拉选择 | `entry_file`（入口 `.exe`）、选填 `safe_args_template`（仅放行安全字符及 `{workspace_dir}`、`{output_dir}`）、`max_concurrent`、`auto_maximize`；L2 选 `sidecar_mode`（`output_dir_auto` 或 `local_http_sdk`）与结果预览后缀 |
| `linux_bin` | `simulation_app`、`compute_tool` | 分片上传 `.AppImage`、`.tar.gz` 或单 `ELF`；校验 `\x7fELF` 64-bit 头，解包时对入口二进制自动补 `0755` 权限，在运行底座镜像执行只读无执行预检（`objdump -p` / 受限 `ldd` 解析 `NEEDED` 动态库列表），缺失 `.so` 直接返回具体库名 | `entry_file`、`ui_mode`（`gui_vnc`、`tui_ssh`、`headless_batch`）、容器配额 `cpu_cores`（1~8）与 `memory_mb`（512~16384）；L2 选 `/output` 自动归档或 HTTP SDK 上报 |
| `remote_instance` | 仅 `simulation_resource` | 无安装包上传；申报既有远程 Windows RDP 或 Linux VNC/SSH 节点软件环境 | 目标主机 `hostname`、`port`、协议、应用路径或别名、建议并发上限；管理员过审后自动映射创建受管 `remote_app` 与 `resource_pool` |

### 2.3 管理员全局管控策略开关（`portal_runtime_setting`）

复用 `portal_runtime_setting` 表新增 6 个策略键，保存后立即对全站接口生效：

| `setting_key` | 默认值 | 可选值 | 服务端强制行为 |
| --- | --- | --- | --- |
| `app_disallow_duplicate_name` | `1` | `0` / `1` | 为 `1` 时，在 `GET_LOCK('catalog_app:dedup', 5)` 保护下拒绝任何非 `archived` 状态应用的规范化重名创建或改名 |
| `app_duplicate_name_scope` | `global` | `global` / `category` | 控制重名校验范围为全站唯一或同 `business_category` 唯一 |
| `app_disallow_duplicate_artifact` | `1` | `0` / `1` | 为 `1` 时，校验 `package_sha256` 或规范化 `entry_url` 不可与其它非归档应用重复 |
| `app_version_coexistence_mode` | `single_replace` | `single_replace` / `strict_overwrite` / `multi_active` | `single_replace`：同一 App 线上最多 1 个 `published` 版本，新修订过审上架时原子替换并将旧版置为 `archived`；`strict_overwrite`：编辑直接原位覆盖原记录并退回 `pending_review`；`multi_active`：允许同一 App 多个 `published` 版本并存 |
| `app_auto_purge_superseded_packages` | `1` | `0` / `1` | 为 `1` 时，旧版本归档后进入待清理队列；后台任务确认引用该版本的活跃会话与 `platform_task` 数为 `0` 后物理删除旧包目录（遵守 `P1` 优雅排空） |
| `app_private_h5_auto_publish` | `0` | `0` / `1` | 默认 `0` 全量强制管理员审核；仅当设为 `1` 且应用为 `visibility='private'` 加 `runtime_kind='static_h5'` 时允许提交后自动上架 |

### 2.4 七态完整生命周期状态机

为防止“上架后利用编辑功能把已过审程序偷换成恶意程序”的绕审漏洞，`catalog_app` 维护 `published_version_id`（线上生效快照，只读不可原地改包）与 `editing_version_id`（当前草稿或待审修订快照）：

```mermaid
stateDiagram-v2
    [*] --> draft: "新建保存草稿"
    draft --> draft: "作者自由编辑 / 重传包 / 沙箱自测"
    draft --> pending_review: "提交审核 [冻结表单与 SHA-256]"
    pending_review --> draft: "作者主动撤回审核"
    pending_review --> rejected: "管理员驳回 [必填原因]"
    rejected --> draft: "作者修改修订稿"
    pending_review --> approved: "管理员仅过审暂缓上架"
    pending_review --> published: "管理员通过并立即上架 [原子替换旧版]"
    approved --> published: "管理员点击上架"
    published --> published: "作者点升级修订 [派生新 draft 槽位]"
    published --> unpublished: "作者主动下架 或 管理员强制下架"
    unpublished --> published: "作者重新上架 [仅限作者自下架且未改包]"
    unpublished --> pending_review: "强制下架后整改重提 或 改包后重提"
    published --> archived: "被新过审版本替换下线"
    unpublished --> archived: "软删除归档"
```

> [!WARNING]
> **权限与缓存红线**：当 `unpublished_by = 'admin'` 时，服务端强制拒绝作者调用直接上架接口，必须重新经管理员审批。任何改变 `win_exe`、`linux_bin`、`remote_instance` 在线可见状态的跃迁，在数据库事务提交后必须通过 `domain_event_bus` 调用 `guac_service.invalidate_all_sessions()`（遵守 `P4`），并完整记录 `audit_log`。

### 2.5 四类运行时隔离拓扑与 L1 / L2 接口协议规范

```mermaid
flowchart TD
    Browser["浏览器门户壳 :8880"]
    SandboxNginx["Nginx 跨源 H5 静态沙箱 :8881"]
    ExtWeb["第三方独立 B/S 系统"]
    PortalAPI["FastAPI portal-backend :8000 /api/app-sdk/v1"]
    Guac["guac-web + guacd RDP/VNC/SSH"]
    WinHost["Windows 节点 ||portal-userapp-runner + Job Object + Sidecar"]
    VncProxy["内部固定端口 VNC/SSH 路由代理"]
    LinuxCnt["Linux 单次隔离容器 Xvfb + openbox + x11vnc + /workspace"]

    Browser -->|"跨源 iframe 或 新标签"| SandboxNginx
    Browser -->|"postMessage 桥接"| PortalAPI
    Browser -->|"launch_code 跳转 或 iframe"| ExtWeb
    ExtWeb <-->|"REST + HMAC Webhook"| PortalAPI
    Browser -->|"Guacamole WebSocket"| Guac
    Guac -->|"RDP RAIL"| WinHost
    WinHost -->|"本地 Sidecar 上报日志/进度/产物"| PortalAPI
    Guac -->|"固定连接参数 保 P4 缓存"| VncProxy
    VncProxy -->|"动态路由"| LinuxCnt
    LinuxCnt -->|"上报状态 或 直写 /output"| PortalAPI
```

#### L2 统一任务生命周期开放网关（`/api/app-sdk/v1`）
全部 L2 应用共用一套任务表 `platform_task`、`platform_task_log`、`platform_task_artifact`：

1. **单点握手换取会话令牌**：`POST /api/app-sdk/v1/auth/exchange`
   - 请求：`client_id`、`timestamp`、HMAC 签名及一次性 `launch_code`（有效期 60 秒，单次消费作废）。
   - 响应：签发短期 `app_session_token`（含 `user_id`、`username`、`department`、`app_id`、允许读写的相对工作区范围）。
2. **注册或认领计算任务**：`POST /api/app-sdk/v1/tasks`
   - 创建 `platform_task`（`task_kind = 'app_sdk_task'` 或 `'external_app_task'`），返回平台 `task_id`。
3. **上报阶段与百分比进度**：`POST /api/app-sdk/v1/tasks/{task_id}/progress`
   - 请求：`{"status": "preparing|running|uploading", "progress_percent": 45, "stage_label": "网格剖分与矩阵装配"}`。
   - 响应：`{"ok": true, "cancel_requested": false}`（心跳顺带捎回取消标志，免额外轮询）。
4. **流式追加计算日志**：`POST /api/app-sdk/v1/tasks/{task_id}/logs`
   - 幂等按 `seq_no` 批量写入 `platform_task_log`。
5. **归档结果产物**：`POST /api/app-sdk/v1/tasks/{task_id}/artifacts`
   - 支持直接上传文件落入用户 `/drive/portal_u{user_id}/Output/{task_id}/`，或登记第三方结果详情链接 `external_link`；若产物包含 `.vtk` / `.vtp`，门户任务面板直接展示**3D 云图预览**按钮跳转 `/portal/viewer?path=...`。
6. **任务完成与失败结项**：`POST /api/app-sdk/v1/tasks/{task_id}/complete` 与 `.../fail`。
7. **平台主动取消下发**：
   - 用户在门户任务抽屉点**取消**或管理员强制下架勾选终止任务时，置位 `cancel_requested = 1`：
   - 对 `static_h5`：门户宿主通过 `postMessage` 发送 `nercar:task:cancel` 事件。
   - 对 `external_web`：若配置了 `cancel_webhook_url`，带 `X-Nercar-Signature` 异步推送取消请求，同时在下次进度上报响应中返回 `cancel_requested: true`。
   - 对 `win_exe`：Windows Sidecar 向进程组发 `CTRL_BREAK_EVENT`，宽限期超时关闭 Win32 Job Object 句柄彻底终止整棵子进程树。
   - 对 `linux_bin`：容器调度器向容器发 `SIGTERM`，10 秒宽限后强毁容器。

### 2.6 数据库增量 Schema 设计

新增幂等迁移文件 `database/migrate_user_app_catalog_and_sdk.sql`，并同步写入 `database/init.sql`、`deploy/initdb/01-portal-init.sql` 与 `scripts/verify_portal_schema.py`：

1. **扩展 `catalog_app` 表**：
   - 新增或规范化列：`app_code VARCHAR(64) NOT NULL`、`business_category VARCHAR(40) NOT NULL DEFAULT 'simulation_app'`、`runtime_kind VARCHAR(40) NOT NULL DEFAULT 'static_h5'`、`integration_tier VARCHAR(20) NOT NULL DEFAULT 'tier1_launch'`、`visibility VARCHAR(20) NOT NULL DEFAULT 'public'`、`summary VARCHAR(500) NOT NULL DEFAULT ''`、`published_version_id BIGINT DEFAULT NULL`、`editing_version_id BIGINT DEFAULT NULL`、`unpublished_by VARCHAR(20) DEFAULT NULL`、`unpublished_reason VARCHAR(500) DEFAULT NULL`、`normalized_name VARCHAR(200) NOT NULL DEFAULT ''`。
2. **新增 `catalog_app_version` 表**：
   - 字段：`id`、`app_id`、`version`、`review_status`（`draft/pending_review/rejected/approved/published/archived`）、`package_rel_path`、`package_sha256`、`package_size_bytes`、`normalized_entry_url`、`entry_file`、`form_config_json`（保存由动态表单录入的强类型结构）、`manual_md`、`submit_at`、`reviewed_by`、`reviewed_at`、`reject_reason`、`purge_pending TINYINT(1) DEFAULT 0`、`purged_at`、`created_at`。
3. **新增 `app_sdk_credential` 表**：
   - 字段：`id`、`app_id`、`client_id VARCHAR(64) UNIQUE`、`secret_hash CHAR(64)`、`signing_secret_enc VARCHAR(500)`、`status VARCHAR(20) DEFAULT 'active'`、`last_used_at`、`created_at`。
4. **扩展 `platform_task` 表**：
   - 新增列：`progress_percent INT NOT NULL DEFAULT 0`、`stage_label VARCHAR(200) NOT NULL DEFAULT ''`。
5. **扩展 `sdk_version` 表（支撑“平台 SDK”版本时间线）**：
   - 新增列：`change_tags_json JSON DEFAULT NULL`（如 `["新增能力", "SDK 协议"]`）、`is_current_platform TINYINT(1) NOT NULL DEFAULT 0`。

---

## 3. 分阶段可独立验证实施清单（Checklist）

每个 PR 单元必须同时勾选 **Unit（自动化单测）**、**Live（真实界面与服务验收场景）**、**Perf（基于 2027-01-01 主干实测基线的性能红线）** 三项后方可进入下一阶段。
当前主干实测基线（来自 [GOALS.md](file:///d:/Nercar/NanGang/PSD/Apps/gucamole_app/GOALS.md#L18-L55)）：后端 `pytest` 215/215 耗时 `31.42s`（上限 `150s`）；前端首屏主入口未压缩体积 `380.10 KB`（上限 `494 KB`）。

### PR-1：Schema 演进与管理员全局防重/版本共存策略底座

- [ ] **前置依赖**：无，基于主干 `main` 直接切出。
- [ ] **涉及文件**：
  - `database/migrate_user_app_catalog_and_sdk.sql`（新建幂等迁移脚本，UTF-8 无 BOM，CRLF）
  - `database/init.sql` 与 `deploy/initdb/01-portal-init.sql`
  - `scripts/verify_portal_schema.py`
  - `backend/user_app_policy_service.py` 与 `backend/admin_app_policy_router.py`（挂载于 `/api/admin/app-policies`）
  - `portal_ui/src/modules/admin/components/AdminUserAppPolicyCard.vue` 与 `portal_ui/src/modules/admin/views/AdminResourcesView.vue`
  - `tests/test_user_app_policy_and_schema.py`、`portal_ui/tests/unit/admin-user-app-policy.spec.ts`
- [ ] **核心变更**：完成上述五组表结构扩展与 `/health/ready` Schema 校验覆盖；实现防重名、防重复包哈希、版本共存模式与旧包自动清理开关的读写接口及管理端策略卡片。
- [ ] **可见结果**：管理员打开 `/portal/admin/resources` 可查看并即时切换防重与禁多版本共存开关，刷新页面持久化保留。
- [ ] **Unit 验证**：`.\.venv\Scripts\python.exe -m pytest tests/test_verify_portal_schema.py tests/test_user_app_policy_and_schema.py -q` 与 `npm --prefix portal_ui test -- tests/unit/admin-user-app-policy.spec.ts` 退出码为 `0`。
- [ ] **Live 验证**：对测试 MySQL 连续执行两次 `migrate_user_app_catalog_and_sdk.sql` 均零报错（验证幂等），请求 `GET /health/ready` 返回 HTTP `200` 且 `problem_count=0`；普通用户请求 `PUT /api/admin/app-policies` 返回 `403`。
- [ ] **Perf 验证**：运行 `npm --prefix portal_ui run build` 并统计首屏入口 JS+CSS+HTML 未压缩体积，须保持 `<= 400 KB`（管理端卡片走懒加载，主入口零增长；超过 `494 KB` 判定失败）。

### PR-2：导航重构、“仿真资源”剥离与双 SDK 中心（平台版本时间线 + App 接入规范） [Review Gate]

- [ ] **前置依赖**：`PR-1`。
- [ ] **涉及文件**：
  - `backend/identity_access.py`、`backend/sdk_center_service.py`、`backend/sdk_center_router.py`、`backend/admin_sdk_router.py`
  - `portal_ui/src/stores/navigation.ts`、`portal_ui/src/shell/PortalSidebar.vue`、`portal_ui/src/shell/QuickCommandPalette.vue`
  - `portal_ui/src/modules/compute/views/ComputeHubView.vue`、`portal_ui/src/modules/compute/routes.ts`
  - `portal_ui/src/modules/sdk/routes.ts`、`portal_ui/src/modules/sdk/views/PlatformSdkTimelineView.vue`、`portal_ui/src/modules/sdk/views/SimulationAppSdkView.vue`
  - `portal_ui/src/modules/admin/components/AdminPlatformTimelinePanel.vue`
  - `tests/test_identity_access_menu.py`、`tests/test_sdk_timeline.py`、`portal_ui/tests/unit/sdk-timeline-and-spec.spec.ts`
- [ ] **核心变更**：侧边栏工作台首项更名为**仿真资源**并移出页内 `simulation_app` 分类签；新增**仿真 App**导航入口与**仿真 SDK**菜单组（含**平台 SDK**与**仿真 App SDK**）；落地纵向平台版本时间线与管理端发版录入功能；落地结构化 L1/L2 四类应用接入规范文档视图与模板包下载。
- [ ] **可见结果**：侧边栏呈现清晰的三组菜单；访问 `/portal/sdk/platform` 看到带版本标签与资产下载的演进时间线；访问 `/portal/sdk/simulation-app` 看到完整的四类应用 L1/L2 接入规范手册。
- [ ] **Unit 验证**：`.\.venv\Scripts\python.exe -m pytest tests/test_identity_access_menu.py tests/test_sdk_timeline.py -q`、`npm --prefix portal_ui run typecheck`、`npm --prefix portal_ui test` 全部通过。
- [ ] **Live 验证**：使用无头浏览器登录普通工程师与管理员双账号，验证菜单项数量与旧路径 `/portal/sdk/cloud`、`/portal/compute/simulation` 跳转正确，管理员新建一条 `v2.1.0` 时间线记录后工程师刷新立即可见，全程 `console_errors=0`。
- [ ] **Perf 验证**：`portal_ui` 懒加载切分 `/sdk/*` 与 `/apps/*` chunk，首屏主入口未压缩体积 `<= 395 KB`（红线 `494 KB`）。
- [ ] **人工评审门禁**：暂停等待你确认新菜单命名、版本时间线排版以及《仿真 App SDK》页面展示的接口规范表达无误后，再合并进入 `PR-3`。

### PR-3：三卡片免 `manifest` 上传自动探包、七态审核状态机与“仿真 App”管理广场 [Review Gate]

- [ ] **前置依赖**：`PR-1`、`PR-2`。
- [ ] **涉及文件**：
  - `backend/package_inspector.py`（ZipSlip 防护、`.html`/`.exe` 目录扫描、PE 头校验、ELF 头校验与 `0755` 赋权及动态库解析、SVG 图标脚本清洗、URL SSRF 校验）
  - `backend/user_app_repository.py`、`backend/user_app_service.py`、`backend/user_app_router.py`（`/api/user-apps/*` 含分片上传、探包、草稿保存、提交/撤回审核、编辑派生修订、主动下架）
  - `backend/admin_user_app_router.py`（`/api/admin/user-apps/*` 含审核队列、Diff 对比、通过/驳回、强制下架与旧包延迟排空清理定时任务）
  - `portal_ui/src/modules/apps/`（`SimulationAppsHubView.vue`、三卡片上传组件 `AppUploadCategoryCards.vue`、动态表单弹窗 `AppUploadFormModal.vue`、我的应用状态列表 `MyAppsManagePanel.vue`）
  - `portal_ui/src/modules/admin/components/AdminUserAppReviewPanel.vue`
  - `tests/test_package_inspector.py`、`tests/test_user_app_lifecycle.py`、`portal_ui/tests/unit/user-app-upload-modal.spec.ts`
- [ ] **核心变更**：完整打通三卡片弹窗动态表单、上传压缩包自动识别入口下拉框、`GET_LOCK` 并发防重、禁多版本共存自动替换逻辑，以及七态状态机与管理员审核台。
- [ ] **可见结果**：工程师无需编写任何 `manifest.json`，点击三类卡片即可上传包并点选探测出的入口文件，走完“草稿 -> 待审 -> 驳回修改 -> 过审上架 -> 在线升级修订自动替换旧版 -> 主被动下架”全闭环。
- [ ] **Unit 验证**：单测覆盖同名拦截、同 SHA-256 拦截、ZipSlip `../` 攻击拒绝、恶意 `<script>` SVG 清洗、`pending_review` 锁定防篡改、管理员强制下架后作者越权自上架返回 `403`、以及单版本替换事务原子性。
- [ ] **Live 验证**：模拟用户 A 上传 `.zip` 自动识别出 `index.html` 并提交审核；用户 B 尝试上传同名或同文件均被实时拦截；管理员驳回一次后再批准上架，随后用户 A 提交 `1.1.0` 修订过审后，验证广场仅保留 `1.1.0` 单卡片且 `1.0.0` 自动转入 `archived`。
- [ ] **Perf 验证**：构造含 2000 个文件的 100 MB 测试 `.zip` 包，探包扫描耗时 `< 500ms`，内存峰值增量 `< 32 MB`（流式读取目录头，不把整包读入内存）；全量 `pytest` 耗时 `< 90s`（红线 `150s`）。
- [ ] **人工评审门禁**：暂停请你体验三卡片弹窗表单字段与审核上下架交互。

### PR-4：Web 系运行时落地（`static_h5` 跨源沙箱 + `external_web` 单点握手 + L2 SDK 生命周期网关） [Review Gate]

- [ ] **前置依赖**：`PR-3`。
- [ ] **涉及文件**：
  - `deploy/docker-compose.yml` 与 `deploy/nginx/conf.d/portal.conf`（新增跨源静态沙箱 server 监听 `:8881` 只读映射 `/app_packages`，配置严格沙箱响应头，无 BOM）
  - `backend/app_sdk_gateway_router.py` 与 `backend/app_sdk_gateway_service.py`（`/api/app-sdk/v1/*` 鉴权交换、任务进度、日志、产物写回 `UserSpace/Output/{task_id}/`、取消标志与 HMAC Webhook）
  - `portal_ui/public/sdk/nercar-app-sdk.js`（前端 `postMessage` SDK）
  - `portal_ui/src/modules/apps/views/WebAppHostView.vue` 与 `AppTaskLifecycleDrawer.vue`（宿主桥接页与实时进度/日志/取消/3D 预览抽屉）
  - `tests/test_app_sdk_gateway.py`、`tests/test_deploy_env_aliases.mjs`
- [ ] **核心变更**：打通 `static_h5` 与 `external_web` 的 L1 直开及 L2 全生命周期管控，实现跨源安全隔离与结果直连 `/portal/viewer` 3D 查看器。
- [ ] **可见结果**：上传纯前端 H5 应用或接入第三方 B/S 系统后，不仅能安全打开，L2 应用还能免登读取用户空间文件、在门户侧实时跳动进度条和计算日志、支持一键取消任务并在算完后一键打开 VTK 3D 预览。
- [ ] **Unit 验证**：测试 `launch_code` 重放攻击返回 `401`、非法 HMAC 签名拒绝、跨用户越权写产物拒绝、SSRF 内网地址 `http://guac-sql:3306` 拒绝、以及 `node --test` 部署配置契约测试全绿。
- [ ] **Live 验证**：在跨源沙箱 `:8881` 运行一段尝试读取 `window.parent.localStorage` 的测试 H5 脚本，验证浏览器同源策略严格阻断读取门户 JWT；再运行接入 `nercar-app-sdk.js` 的示例 H5 计算器，走完“创建任务 -> 进度 0% 到 100% -> 产出 `.vtp` 文件 -> 门户点击预览渲染 3D 模型”，以及中途点取消立即停止计算两个完整场景。
- [ ] **Perf 验证**：L2 进度与日志上报接口单次处理 P95 `< 25ms`；首屏主包体积继续保持 `< 494 KB`。
- [ ] **人工评审门禁**：暂停请你审阅 L2 任务生命周期抽屉与第三方 B/S 联调体验。

### PR-5：Windows `.exe` / `.zip` 通用受控宿主与 Guacamole RemoteApp L1 / L2 接入

- [ ] **前置依赖**：`PR-4`。
- [ ] **涉及文件**：
  - `scripts/windows/PortalUserAppLauncher.cs` 与 `scripts/windows/install-portal-userapp-launcher.ps1`（预注册 `||portal-userapp-runner`，实现签名运行票据校验、Win32 Job Object 进程树托管、独立临时目录、本地 Sidecar 进度/输出目录归档及 `CTRL_BREAK_EVENT` 优雅取消）
  - `backend/worker_agent.py`（拉取已上架 `win_exe` 包至 `C:\PortalUserApps\{app_code}\v{ver}\` 并设只读 ACL）
  - `backend/launch_strategies.py`、`backend/router.py`
  - `tests/test_windows_userapp_launcher.py`、`tests/test_userapp_remoteapp_strategy.py`
- [ ] **核心变更**：无需动态修改 Windows 注册表白名单，通过单一预注册受控宿主安全拉起任意过审 `.exe` 或便携目录包，并同时支持 L1 窗口即开即用与 L2 输出目录自动归档及取消管控。
- [ ] **可见结果**：用户上传一个 C++/C#/PyInstaller Windows GUI 或求解 `.exe` 过审后，点击卡片即在浏览器内通过 Guacamole RemoteApp 无缝打开，关闭程序窗口或门户点取消后整棵子进程树干净退出、结果自动回到 `UserSpace/Output/`。
- [ ] **Unit 验证**：校验票据防伪造、非法参数字符拦截、SHA-256 一致性校验、上下架触发 `guac_service.invalidate_all_sessions()`，回归既有 `test_session_cache_invalidation.py` 与 `test_router_drive_transfer_policy.py` 100% 通过。
- [ ] **Live 验证**：在 Windows RDS 宿主机部署 `||portal-userapp-runner`，双标签同时打开原有商业软件与新上传的自研 `.exe`，验证第一标签商业软件不断线（守住 `P4`），关闭自研 `.exe` 主窗口后子进程 3 秒内清零且会话自动注销，结果文件成功归档。
- [ ] **Perf 验证**：已缓存到本地 SSD 的自研 `.exe` 从点击启动至 Guacamole `CONNECTED` 端到端耗时 P95 `< 10s`（对齐 `G5` 目标）。

### PR-6：Linux `AppImage` / `.tar.gz` / `ELF` 容器化运行时与 Guacamole VNC / SSH L1 / L2 接入

- [ ] **前置依赖**：`PR-4`（可与 `PR-5` 并行实施）。
- [ ] **涉及文件**：
  - `backend/guacamole_crypto.py`（新增 `build_vnc_connection` 与 `build_ssh_connection`）
  - `backend/linux_container_runtime.py`（按会话拉起受限容器，`--cpus` / `--memory` 限额，只读挂载应用包、读写挂载 `/drive/portal_u{uid}:/workspace` 与专属 `/output`，支持 `Xvfb + openbox + x11vnc` GUI 模式与受限 SSH/批处理模式）
  - `backend/vnc_proxy_router.py` 或内部 TCP 路由代理服务（对外向 `guacd` 暴露恒定内部端口与连接标识，动态桥接至该用户当前容器端口，避免动态端口刷新 `token_cache`）
  - `deploy/linux-app-base.Dockerfile`（含基础 X11/OpenGL/Qt 运行库与容器入口 Sidecar 脚本）
  - `tests/test_guacamole_vnc_ssh_crypto.py`、`tests/test_linux_container_runtime.py`
- [ ] **核心变更**：打通 Linux 三种推荐格式（`AppImage` 免 FUSE 解包、自包含 `.tar.gz`、预检通过的静态 `ELF`）在浏览器内的图形界面与终端打开，以及 L2 任务生命周期与 `/output` 自动归档。
- [ ] **可见结果**：用户上传 Linux Qt/X11 `AppImage` 或 Fortran/C++ `.tar.gz` 工具过审后，在网页内一键打开 Linux 图形窗口并直接读写 `/workspace` 下的个人空间文件；门户点取消或关闭窗口后容器自动销毁回收资源。
- [ ] **Unit 验证**：验证 VNC/SSH Guacamole JSON 加密载荷与官方规范一致、容器挂载路径越界防护、缺动态库 ELF 在上传探包阶段被准确拦截、同用户开启第二个 Linux 容器时不踢掉已打开的 Windows RemoteApp 标签页。
- [ ] **Live 验证**：在 Linux 宿主机上传一个真实 `AppImage` 图形工具和一个静态 `ELF` 求解器，验证 Web VNC 画面流畅交互、`/workspace` 与门户“用户空间”文件双向实时可见、任务取消后 10 秒内容器进程彻底清理且无僵尸容器残留。
- [ ] **Perf 验证**：热镜像下 Linux 容器拉起至 Guacamole VNC `CONNECTED` 耗时 P95 `< 8s`，容器退出后资源回收延迟 `< 5s`。

---

## 4. 当前尚未实机证实的前提与最快验证动作

以下两项基础设施前提尚未在 `10.0.9.93` 生产机及 Windows RDS 主机上执行实测，将在对应阶段开工前第一时间核验：
1. **跨源沙箱端口可达性（影响 `PR-4`）**：需确认生产服务器防火墙是否允许新增开放一个静态沙箱端口（如 `8881`），或内网 DNS 是否支持泛解析子域名 `*.apps.<portal-domain>`；最快验证方式是在部署机检查安全组/防火墙放行列表。
2. **Linux 容器运行节点选址（影响 `PR-6`）**：需确认 Linux 自上传应用容器是直接调度在当前部署门户的 Linux 宿主机独立 Docker Engine / 隔离网络上，还是调度到另一台独立的 Linux 计算工作站；最快验证方式是检查 `10.0.9.93` 宿主机剩余 CPU/内存余量或独立计算节点清单。
