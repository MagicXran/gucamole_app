# Design Principles

Durable decision rules for resolving tradeoffs in this repository. Each rule picks a side instead of stating an aspiration.

## P1 — No browser input is not an idle simulation

**Rule:** When reclaiming quiet sessions conflicts with keeping long-running simulations alive, keep the session alive by default; only an explicit user close, an explicit admin reclaim, or an explicitly configured non-zero timeout may terminate a running session.

**Because:** CFD/FEA simulations (Fluent, FreeCAD, COMSOL) routinely run for hours or days with no mouse or keyboard input inside the browser tab, and silent reclamation discards active work.

**Example:** Standalone apps (`pool_id IS NULL`) default `orphan_idle_timeout_seconds` to `0` (never auto-close) instead of `3600`. Rejects: enabling an implicit non-zero idle timeout for unpooled apps.

## P2 — Keepalive and disconnect handling must not kill live compute

**Rule:** When browser background throttling, portal JWT expiry, or brief network drops conflict with fast slot release, preserve the live remote session and keep monitoring decoupled from hard termination; heartbeat timers must run off the throttled main thread, and Windows hosts must not log off disconnected sessions under a short timeout unless application exit is confirmed.

**Because:** Chrome throttles main-thread `setInterval` timers on background tabs (already observed at 60s alignment) and portal JWTs expire after 8 hours; killing compute on a missed beat or brief disconnect breaks overnight runs.

**Example:** Move the 30-second `/api/monitor/heartbeat` tick into a Web Worker, default `orphan_stale_timeout_seconds` to `0`, and set Windows `MaxDisconnectionTime=0` / `fResetBroken=0` on long-simulation hosts. Rejects: relying on a main-thread `setInterval` with a `120s` stale threshold or `MaxDisconnectionTime=60000` with `fResetBroken=1`.

## P3 — Reclamation policies must be explicit and match resource mode

**Rule:** When one global default conflicts with differences between queued resource pools and standalone/dedicated nodes, make retention timeouts explicitly configurable in the admin UI with immediate effect and default standalone apps (`pool_id IS NULL`) to unlimited (`0`); only enforce finite reclamation timeouts on pools with active queuing or when an administrator explicitly opts in.

**Because:** Administrators need to adjust how long windows stay valid without editing `.env` files or restarting containers, and dedicated nodes gain nothing from aggressive automatic reclamation.

**Example:** Store `orphan_idle_timeout_seconds` and `orphan_stale_timeout_seconds` in `portal_runtime_setting` and expose them on `/portal/admin/pools`. Rejects: hardcoding finite idle/stale timeouts in `.env` or code as invisible defaults for unpooled simulation software.

## P4 — 多标签会话连续性与主动失效优先于单次极简 token

**Rule:** 当“多标签连续性”与“每次启动签发最小权限新 token”冲突时，按 Portal 用户复用包含全部可用连接的单一 Guacamole token（内存与 `token_cache` 双层缓存），并在任何影响授权、应用参数或策略的变更后主动失效全部 session 缓存；账号密码、角色、启用状态变更或删除必须递增 `auth_version` 以作废旧 Portal JWT。

**Because:** Guacamole 前端把 `GUAC_AUTH` 存储在同源共享的 `localStorage` 中并监听 `storage` 事件，新 token 会覆盖旧会话并将其他标签页踢回登录页（BUG-001、BUG-014）。

**Example:** `backend/guacamole_service.py` 维护 `_SessionCache` 双层缓存，`backend/admin_router.py` 在应用/ACL/策略修改后调用 `invalidate_all_sessions()`，`backend/auth.py` 与 `backend/identity_access.py` 校验 `auth_version`。Rejects: 取消 `token_cache`、每次点击卡片仅打包当前 `app_id` 签发一次性 token，或新增改写 `remote_app` / ACL 接口却跳过缓存失效。

## P5 — 真实边界 Fail-Closed 优先于界面隐藏，当前维持“一般访问限制”

**Rule:** 当“放行便利性”与“强制边界”冲突时，授权、路径、参数与代理来源校验必须在服务端 fail-closed 执行；绝不把盘符隐藏、`U:` 盘符标签、前端隐藏卡片或 `remote-app-dir` 当成安全隔离。在共享 Windows 账号前提未改变前，本项目安全目标明确维持“一般访问限制”，绝不对外宣称多租户硬隔离。

**Because:** 共享 Windows 账号共享 SID、access token、HKCU、Temp 和命名管道，UI 限制挡不住文件 API、子进程或插件访问；配置异常若静默回退，会放大为完整桌面暴露或伪造客户端 IP。

**Example:** `backend/router.py` 在 SQL 层过滤 `admin_desktop` 并在受限模式缺少 `remote_app` 时拒绝回退完整桌面；`backend/request_utils.py` 对不可信代理和畸形 `X-Forwarded-For` 回退 `direct_ip`；`backend/vscode_policy_service.py` 拒绝 `*` 通配与任意根目录。Rejects: 仅在前端隐藏管理员桌面、受限应用空 `remote_app` 时回退完整桌面、将 `FORWARDED_ALLOW_IPS` 放宽为 `*`，或宣称 `UserSpace` / `U:` 已实现多租户硬隔离。

## P6 — 协议兼容与最新 ASCII 基线优先于中文标签及强制 UNC 默认

**Rule:** 当“中文展示美观/统一自动 UNC 目录”与“RDPDR、guacd、Windows ANSI 或 CAE 软件兼容性”冲突时，以最新代码为标准：协议层固定使用短 ASCII 组合 `client-name=Workspace` 与 `drive-name=UserSpace`（底层隔离路径固定为 `/drive/portal_u{user_id}`），不再将 `\\tsclient\*` 强制作为所有应用工作目录；主机脚本沿用 `EnableLinkedConnections=1` 与 `U:` 盘映射以兼容提权/自绘对话框的 CAE 软件（同时记录其 UAC 盘符可见性权衡），特殊软件通过受控 Launcher 或按用户独立参数隔离。

**Because:** 中文标签与强制 UNC 工作目录曾导致原生对话框乱码、Fluent 拒绝启动与自绘 `Select File` 看不到用户目录（BUG-022），Electron 单实例命名管道也会跨会话冲突（BUG-020）。

**Example:** `backend/config_loader.py`、`backend/guacamole_crypto.py`、`backend/router.py` 与 `deploy/docker-compose.yml` 统一使用 `Workspace` / `UserSpace`；`guacamole_crypto.py` 固定 `disable-gfx=true` 与 `normalize-clipboard=windows`；`scripts/configure-rds-remoteapp-host.ps1` 配置 `EnableLinkedConnections=1` 与轮询挂载 `U:`；FreeCAD 使用无外部参数并校验源码/EXE 哈希的 `PortalFreeCADLauncher.exe`。Rejects: 将用户姓名/中文写入 `client-name` 或 `drive-name`、给所有 CAE 软件统一强制 `remote_app_dir=\\tsclient\...`，或对整个 `C:\` 设置递归 Deny ACL。

## P7 — 普通 RemoteApp 剪贴板按业务效率优先，由应用开关控制

**Rule:** 当“一刀切封禁旁路通道”与“内网业务粘贴效率”冲突时，选择选项 B（业务效率优先）：在 `restricted_remoteapp` 模式下保留管理员按应用单独开关 `disable_copy` / `disable_paste` 的能力，在纯 HTTP 非安全上下文下通过无遮挡的 `window` 捕获层粘贴桥接打通直接 `Ctrl+V`（若部署启用 HTTPS，则可由安全上下文原生剪贴板替代桥接）；浏览器上传/下载、打印和麦克风仍保持强制关闭。

**Because:** 内网工程师在 CAE 与业务软件之间高频复制粘贴文本，完全封禁会导致流程阻塞；且在 HTTP 下直接 `Ctrl+V` 曾因 `Guacamole.Keyboard` 抢先拦截导致失效与双倍粘贴（BUG-021）。

**Example:** `backend/router.py` 在 `restricted_remoteapp` 分支不再硬覆盖 `disable_copy` / `disable_paste`；`backend/guacamole_crypto.py` 启用 `normalize-clipboard=windows`；粘贴桥接使用 `iframe.contentWindow` 捕获阶段与 `writer.onack` 避免双倍粘贴。Rejects: 在 `router.py` 中再次无条件硬编码 `disable_copy=True` / `disable_paste=True` 覆盖管理员开关，或重新加上遮挡窗口关闭按钮的常驻悬浮粘贴按钮。

## P8 — 单一权威架构与数据面卸载优先于复制粘贴及旧栈并存

**Rule:** 当“就近复制一份逻辑/保留双套前端或 compose”与“单一权威来源和生产拓扑解耦”冲突时，只维护 `portal_ui/` 与 `deploy/docker-compose.yml` 作为唯一主线，遗留 `frontend/` 静态页与根目录旧 `docker-compose.yml` 进入冻结与下线路径（不新增功能、不继续双端同步）；大文件下载必须经 Nginx `X-Accel-Redirect` 从只读 `/internal-drive/` 分流，`guac-web` 不直接挂载 `/drive`，`BAN_ENABLED` 保持 `false`，外部 Guacamole URL 随代理头动态重建并使用 `about:blank` + `iframe` 隐藏，配置加载保持惰性且允许环境变量覆盖。

**Because:** 跨 FastAPI、MySQL、Vue、遗留 JS、Nginx、Docker 和 Windows PowerShell 的双份副本极易漂移（如 `portal-launch.js` 与 `launch.ts` 重复维护粘贴桥接，文档与代码严重脱节），且 Docker 反代下打开 `BAN_ENABLED` 会误封整个后端容器导致全员瘫痪（BUG-013、BUG-019）。

**Example:** `deploy/portal.Dockerfile` 构建 `portal_ui/`，`deploy/nginx/conf.d/portal.conf` 承接 `/internal-drive/` 与流式上传，`vscode_policy_service.py` 作为前端策略目录唯一权威源，`backend/config_loader.py` 实现无 DB 副作用的惰性加载。Rejects: 继续往根目录 `docker-compose.yml` 加服务、在 `frontend/` 与 `portal_ui/` 双端开发新功能、把大文件下载改为 FastAPI 内存中转、硬编码 `localhost:8080` 跳转或开启 `BAN_ENABLED=true`。

## P9 — 代码与实机证据优先于设计文档和历史经验

**Rule:** 当“文档、调试笔记或历史口头印象”与“当前代码、自动化测试及实机观测”冲突时，以代码与实机证据为准；涉及连接参数、token 缓存、数据库结构、RDP 标签或 Windows 策略的变更，必须同时核对运行时产物和真实会话行为，不能只凭数据库字段或容器健康状态宣告生效。

**Because:** `ISSUE-001` 正是因为把 `docs/debug-notebook.md` 中未落地的拟议代码误当成既有实现，导致 `{user_id}` 长期未展开；BUG-021 与 BUG-022 也依赖实机抓包和远端主机注册表检查才定位根因。

**Example:** `/health/ready` 调用 `scripts/verify_portal_schema.py` 校验真实数据库表结构；Launcher 安装器同时校验源码和 EXE 的 SHA-256 与完整 alias 属性。Rejects: 只改 DB 字段或只看到 TCP 3389 端口连通就宣称 RemoteApp、凭据和业务功能已验收通过，或未核查代码直接照搬过期 `README.md` 结论。

## Changelog

- 2026-12-31 — Added P1–P3 after `freecad` (`app_7`) and `Fluent 2021 R1 (2022)` (`app_12`) were reclaimed by `PORTAL_ORPHAN_IDLE_TIMEOUT_SECONDS=3600`, historical `stale` reclaims hit 44 sessions, and Windows hosts carried `MaxDisconnectionTime=60000` / `fResetBroken=1`. Approved by user.
- 2026-12-31 — Appended P4–P9 preserving existing P1–P3 untouched: codified per-user token reuse and `auth_version` (P4), fail-closed boundaries with general access restriction scope (P5), latest ASCII `UserSpace` and `EnableLinkedConnections=1` baseline (P6), per-app clipboard Option B (P7), single authoritative `portal_ui/` + `deploy/docker-compose.yml` with legacy deprecation and Nginx data-plane offload (P8), and code/runtime evidence over stale docs (P9). Approved by user.
