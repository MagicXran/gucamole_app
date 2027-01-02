# 仿真应用上传分发、多机调度与远程会话架构说明

> 本文档记录 2027-01-02 在分支 `feat/simulation-app-sdk-upload`（提交 `39315a8`）与生产节点 `10.0.9.93` 实际落地的架构、文件落盘与解压缓存规则、异构调度逻辑以及远程会话 URL 中性化规范。所有路径、参数与行为均核对自仓库源码与在线环境实测。

## 1. 总体架构

平台采用「中心不可变包仓库 + 按需校验拉取 + 多机五级选机调度 + 统一中性远程会话网关」架构：

```mermaid
flowchart LR
    Browser["浏览器\nPortal SPA / about:blank 弹窗壳"] --> Nginx["Nginx :80(8880) / :8881\n统一入口与跨源 H5 沙箱"]
    Nginx --> Backend["portal-backend (FastAPI)\n上传探包 / 调度 / SDK 网关 / 签名拉包"]
    Nginx --> Gateway["remote-session 网关\n(WEBAPP_CONTEXT=remote-session)"]
    Backend --> PkgStore["/data/nercar-portal/app_packages\n中心不可变包仓库"]
    Nginx -. "8881 跨源只读" .-> PkgStore
    Backend --> DockerSock["/var/run/docker.sock\nLinux 受限临时容器"]
    DockerSock --> LinuxTmp["/data/nercar-portal/linux_tmp\n运行期 tmp / output"]
    Gateway --> Guacd["guacd\nRDP / VNC / SSH 协议代理"]
    Guacd --> Win1["win-rds-01 (10.0.9.108:3389)\nPortalUserAppLauncher.exe"]
    Guacd --> Win2["win-rds-02 (10.0.3.31:7301)\nPortalUserAppLauncher.exe"]
    Win1 -. "首次按需 HTTP + HMAC + SHA-256" .-> Nginx
    Win2 -. "首次按需 HTTP + HMAC + SHA-256" .-> Nginx
    Guacd --> LinuxContainer["Linux 临时容器\n(gui_vnc / tui_ssh)"]
```

### 核心设计原则

1. **不做 SMB/WinRM 主动推送**：`10.0.9.93` 是唯一权威安装包源；Windows 执行节点首次启动时按需通过 HTTP 拉取，避免跨节点复制权限耦合与半成品覆盖。
2. **大包上传与探包解耦**：针对客户端到服务器链路带宽受限的场景，前端先做 4 KB 魔数预校验（PE/ZIP/ELF/gzip），再走 4 MB 分片续传（支持进度、速度、剩余时间、取消和秒传复用），后端采用流式 SHA-256 计算与零拷贝 `os.replace`。
3. **Fail-Closed 安全边界**：拉包凭证由 HMAC 绑定 `app_code`、`version`、`package_sha256` 和过期时间（`userapp-pkg-v1`）；应用下架、未过审或哈希不一致时直接返回 `403`。调度器无可用就绪节点时直接报错拒绝，绝不静默回退到未就绪节点。
4. **保持多标签会话复用（P4）**：同一门户用户仍复用单个远程会话令牌，系统为每个就绪 Windows 节点和交互式 Linux 应用预装独立连接键（如 `userapp_31_n1`、`userapp_31_n2`、`linuxapp_<id>`），多标签并发互不踢线。

## 2. 上传文件放哪里、解压到哪里、下次还需不需要解压

### 2.1 门户 Linux 主机（`10.0.9.93`）

容器挂载关系定义于 [deploy/docker-compose.yml](../deploy/docker-compose.yml)：
- 宿主机 `/data/nercar-portal/app_packages` 挂载到 `portal-backend` 的 `/app_packages`（读写）和 `nginx` 的 `/app_packages`（只读）。
- 宿主机 `/data/nercar-portal/linux_tmp` 挂载到 `portal-backend` 的 `/linux_tmp`（读写）。

具体路径与解压行为定义于 [backend/user_app_service.py](../backend/user_app_service.py) 与 [backend/package_inspector.py](../backend/package_inspector.py)：

| 场景 / 运行形态 | 门户落盘路径 | 解压与保留策略 | 下次打开是否还要解压 |
| --- | --- | --- | --- |
| 上传暂存区 | `/data/nercar-portal/app_packages/_staging/`（`<upload_id>.part`、`.meta`、`<token>.<ext>`） | Nginx `8881` 端口显式 `deny all`（`403`）；`cleanup_stale_staging_files(max_age_hours=24)` 定时清理过期残留 | 不涉及（提交后转入正式目录） |
| `static_h5`（`.zip`） | `/data/nercar-portal/app_packages/<app_code>/v<version>/` | `safe_extract_zip()` 解压后删除原 `.zip`；多工具聚合模式自动生成 `_portal_hub.html`；由 Nginx `8881` 跨源沙箱直接静态返回 | 否 |
| `win_exe`（单 `.exe`） | `/data/nercar-portal/app_packages/<app_code>/v<version>/<entry_file>` | `os.replace` 直接落盘，不解压 | 否 |
| `win_exe`（`.zip` 便携包） | `/data/nercar-portal/app_packages/<app_code>/v<version>/` | 解压到版本目录，**同时**将原压缩包保留为 `.portal_bundle.zip` 供 Windows 节点单文件拉取 | 门户侧不用；Windows 节点仅首次拉取时解压一次 |
| `linux_bin`（`.tar.gz` / `.tgz`） | `/data/nercar-portal/app_packages/<app_code>/v<version>/` | `safe_extract_tar_gz()` 拦截 ZipSlip 与符号链接后解压，入口 `chmod 0755`，删除原压缩包 | 否，容器直接以 `/app_pkg:ro` 只读绑定挂载 |
| `linux_bin`（单 ELF / AppImage） | `/data/nercar-portal/app_packages/<app_code>/v<version>/<entry_file>` | 直接移入并 `chmod 0755` | 否 |
| `external_web` / `remote_instance` | 无磁盘安装包 | 仅在 MySQL `catalog_app` / `catalog_app_version` 保存元数据与目标地址 | 无 |
| Linux 容器运行期目录 | `/data/nercar-portal/linux_tmp/<task_id>/` 或 `ui_<user_id>_<app_id>/` | 内含 `tmp/` 与 `output/`；`headless_batch` 退出后自动 `shutil.rmtree`，产出归档至用户空间 `Output/<task_id>/` | 不涉及 |

### 2.2 Windows RDS 节点（`10.0.9.108`、`10.0.3.31`）

启动器源码见 [scripts/windows/PortalUserAppLauncher.cs](../scripts/windows/PortalUserAppLauncher.cs)，由 [scripts/windows/install-portal-userapp-launcher.ps1](../scripts/windows/install-portal-userapp-launcher.ps1) 编译并注册为 RemoteApp 别名 `portal-userapp-runner`（`CommandLineSetting=1`）：

| 目录 / 文件 | 用途 | 权限与清理 |
| --- | --- | --- |
| `C:\ProgramData\NercarPortal\PortalUserAppLauncher.exe` | 通用受控启动器（WinForms 进度窗、SHA-256 校验、Job Object 生命周期与取消） | 安装脚本编译部署 |
| `C:\PortalUserApps\<app_code>\v<version>\<entry>` | 人工预同步目录（**查找优先级最高**） | 标准用户只读执行（`RX`） |
| `C:\ProgramData\NercarPortal\cache\_downloads\` | 下载临时目录（`<guid>.part` 及 `.zip` 解压中转 `ext_<guid>`） | `finally` 块自动删除 |
| `C:\ProgramData\NercarPortal\cache\<app_code>\v<version>\` | 持久化本地缓存目录，同级写入 `.verified.sha256` 标记 | 标准用户组可读写（`M`） |
| `C:\ProgramData\NercarPortal\logs\` | 启动、拉包、缓存命中、退出码与异常日志 | 标准用户组可读写（`M`） |
| `C:\ProgramData\NercarPortal\tmp\<task_id>` | 单次会话独立的 `TEMP` / `TMP` | 退出后删除 |
| `C:\ProgramData\NercarPortal\output\<task_id>` | 单次会话本地输出目录 | 退出后拷回 `U:\Output\<task_id>` 或 `C:\Users\Public\Documents\Output\<task_id>` |

### 2.3 下次打开缓存判定与并发去重

- **单 `.exe`**：不重新下载，也不由启动器解压；`IsCacheValid()` 检查文件与 `.verified.sha256` 存在并重算本地 `.exe` SHA-256。
  - **PyInstaller 单文件打包例外**：类似 `MaterialHardenability.exe` 这类 PyInstaller 单文件程序，每次启动时**程序自身**会把内置 Python/Qt 运行时释放到 `TEMP` 目录（被启动器隔离在 `C:\ProgramData\NercarPortal\tmp\<task_id>` 并随退出清理）。这是 PyInstaller 的自身机制，不是平台重复解压安装包。
- **`.zip` 便携包**：不重新下载，也不重新解压；`IsCacheValid()` 检查入口 `.exe` 存在且 `.verified.sha256` 与期望哈希一致。
- **并发互斥**：同一 Windows 主机多用户同时首次打开同一应用版本时，通过命名互斥锁 `Local\NercarPortalPkg_<app_code>_<version>` 串行化拉取，后续会话直接命中缓存。
- **失效触发**：仅当应用升级版本号或包哈希变化时才会触发重新拉取与覆盖。

## 3. 多机异构五级调度与 Linux 受限容器

### 3.1 五级纯函数选机调度器

实现于 [backend/execution_node_service.py](../backend/execution_node_service.py) 的 `select_execution_node()`：

1. **硬约束过滤**：匹配 OS（`windows` / `linux`）、`status == "active"`、`runner_ready == True`、`last_health_status != "unreachable"`、架构（`x64` / `arm64`）与全部能力标签。
2. **钉选约束**：`placement_mode == "pinned_node"` 时仅保留 `target_node_id` 对应节点。
3. **并发容量门禁**：同时检查应用自身并发上限与节点 `active_userapp_sessions < max_concurrent_sessions`。
4. **评分排序**：按 `slot_ratio + min(0.5, commercial_active_sessions * 0.08) - warm_bonus` 升序排序（命中温缓存加分 `0.05`，商业软件活跃会话越多惩罚越高），再按权重降序、节点 ID 升序打破平局。
5. **连接键生成**：为选定节点生成专属连接键（如 `userapp_<app_id>_n<node_id>`），记录租约 `app_execution_lease`。

管理入口位于后台 `/portal/admin/resources?tab=execution-nodes`（支持节点 CRUD、TCP/Docker 探活与 `runner_ready` 开关）。

### 3.2 Linux 本机受限容器执行器

实现于 [backend/linux_container_runner.py](../backend/linux_container_runner.py)，通过 `httpx` Unix Socket 直连 `/var/run/docker.sock`（零额外 SDK 依赖）：

- **硬配额夹紧**：默认单容器上限为 `PORTAL_LINUX_MAX_CPU_CORES=2`、`PORTAL_LINUX_MAX_MEMORY_MB=2048`、`MemorySwap=Memory`、`PidsLimit=256`、`CapDrop=ALL`。
- **三种运行模式**：`headless_batch`（离线批处理，结束收集多路复用日志与 `/output`）、`gui_vnc`（上游 `5900`）与 `tui_ssh`（上游 `2222`）。交互模式经 `backend/vnc_proxy_router.py` 的固定槽位 TCP 代理接入，使用 HMAC 派生的会话密码。

## 4. 远程会话 URL 中性化与地址栏保护规范

### 4.1 统一入口与命名规范

- 全部门户业务接口保持技术中性前缀：`/api/auth`、`/api/remote-apps`、`/api/user-apps`、`/api/app-sdk/v1`、`/api/files`、`/api/datasets`、`/api/monitor`、`/api/tasks`、`/api/sdks`、`/api/admin/*`、`/portal/`。
- 远程会话网关由历史 `/guacamole/` 统一规范为 **`/remote-session/`**：
  - `deploy/docker-compose.yml`：`WEBAPP_CONTEXT: "remote-session"`、`GUACAMOLE_INTERNAL_URL: http://guac-web:8080/remote-session`、`GUACAMOLE_EXTERNAL_URL: http://.../remote-session`。
  - `deploy/nginx/conf.d/portal.conf`：`upstream remote_session_backend` 与 `location /remote-session/`（移除 `/guacamole/` 路由，实测返回 `404`）。
  - `backend/router.py` 提供 `resolve_remote_session_external_url()`，与 `backend/user_app_router.py` 共用单一路径来源。
  - 后端错误码 `guacamole_launch_failed` 改为 `remote_session_launch_failed`；FastAPI OpenAPI `info.title` / `description` 与管理端说明文案同步去技术名。

### 4.2 空白壳弹窗保护地址栏

- [portal_ui/src/modules/compute/services/launch.ts](../portal_ui/src/modules/compute/services/launch.ts) 导出 `renderGuacamoleWindow(popup, appName, redirectUrl, sessionId = '')`，先开 `window.open('', '_blank')` 空白页再写入全屏 `<iframe id="remote-session-frame">`。
- 商业仿真资源（`launchRemoteApp`）与自研应用（[SimulationAppsHubView.vue](../portal_ui/src/modules/apps/views/SimulationAppsHubView.vue)、[WebAppHostView.vue](../portal_ui/src/modules/apps/views/WebAppHostView.vue)）统一复用该壳页，因此浏览器地址栏保持 `about:blank`（空白），不会暴露 `/remote-session/#/client/...?token=...`。
- 自研应用未传 `sessionId` 时自动跳过 `/api/monitor/heartbeat`、`/api/monitor/activity` 与 `/api/monitor/session-end` 上报，但保留焦点接管、HTTP Option B 粘贴桥接与断线遮罩提示。

### 4.3 已知边界与残留项

以下两项受上游镜像或既有后台 API 契约限制，刻意未做破坏性修改：

1. **上游前端资源文件名**：官方 `guacamole/guacamole:1.6.0` WAR 内自带 `guacamole.<hash>.js`、`1.guacamole.<hash>.css` 和 `guacamole-common-js/all.min.js`，打开 F12 Network 仍可见这些静态文件名，彻底消除需从上游源码重编译打包。
2. **后台策略 schema 内部字段**：`openapi.json` 的 `components.schemas` 中仍保留 `backend/models.py:398` 的 `guacamole: dict[str, bool]`（对应管理员 VSCode 策略表单字段契约）。对外 `info` 与全部 API 路径均不含 `guacamole`。
