# Project Goals

How success is measured, overall and per subsystem. Every goal has a metric, a baseline, a target, a guardrail, and a measurement method. Ordering equals priority when goals conflict. Decisions trace back to [PRINCIPLES.md](PRINCIPLES.md).

## Project goals

### G1 — 长时仿真会话零误杀与保活可控

- **Metric:** 非排队独立应用（`pool_id IS NULL`）因无键鼠输入或短暂后台节流被自动回收的会话数（次/月），以及目标 Windows 仿真主机断开重连保护基线（`MaxDisconnectionTime=0`、`fResetBroken=0`）合规率（%）。
- **Baseline:** 2026-12-31 实测：本地 `config/config.json` 与 `deploy/docker-compose.yml` 已对齐 `0 / 0`；远程 `http://10.0.9.93:8880` 实测 `GET /api/admin/pools/session-policy` 返回 `orphan_idle_timeout_seconds=0`、`orphan_stale_timeout_seconds=0`，且 Playwright 实测远程弹窗已启用 Web Worker 心跳（`workerActive=true`）。历史实机事故（见 `PRINCIPLES.md` Changelog）为 `freecad`（`app_7`）与 `Fluent 2021 R1 (2022)`（`app_12`）曾被 `3600s` 空闲超时回收，历史 `stale` 回收累计 44 会话。目标 Windows 主机 `MaxDisconnectionTime=0`/`fResetBroken=0` 实机巡检与 30 天连续观测待在生产周期内持续采集。
- **Target:** 下一生产发布起连续 30 天内，非排队独立应用的自动误回收数降至 `0`，目标 Windows 仿真主机 `MaxDisconnectionTime=0` / `fResetBroken=0` 合规率达 `100%`，管理员在 `/portal/admin/pools` 修改保留策略后立即生效（无需重启容器）。
- **Guardrail:** 排队资源池（管理员显式配置非零回收窗口的池）仍须按阈值回收过期占用，避免僵尸会话长期阻塞队首；多标签同用户 token 复用与 `auth_version` 作废机制不得退化（`P3`、`P4`）；`scripts/verify_portal_schema.py` 必须保持覆盖 `portal_runtime_setting` 表与 4 个核心列（已于 2026-12-31 补齐）。
- **Method:** 本地回归运行 `.\.venv\Scripts\python.exe -m pytest tests/test_session_policy.py tests/test_monitor_reclaim.py tests/test_session_cache_invalidation.py -q`；实机核查 `GET /api/admin/pools`（及 MySQL `portal_runtime_setting`、`active_session`、`audit_log` 中 `session_idle_reclaimed` / `session_reclaimed` 按 `pool_id IS NULL` 分组计数）；Windows 主机运行 `powershell -File scripts\configure-rds-remoteapp-host.ps1`（不带 `-Apply` 只读检查）。

### G2 — 核心自动化回归全绿且测试链路可信

- **Metric:** 后端 `pytest` 通过率（%）、前端 `portal_ui` `typecheck` 与 `vitest` 通过率（%）、14 个独立 `node --test` 脚本通过率（%）、以及 `tests/test_file_router.py` 可被 pytest 正常收集运行状态。
- **Baseline:** 2027-01-01 实测：全量后端 `pytest` 达到 **`215/215` 100% 通过（`31.42s`，含修复 `dataset_preview_service.py` 的 Windows `\\?\` 扩展路径并发竞态，以及新增 `test_ocp_architecture.py`、`test_booking_calendar_service.py` 共 11 项测试）**；`portal_ui` `typecheck` 退出码 `0`、`vitest` 达到 **`44/44` 文件 `131/131` 用例 passed**、`vite build` 退出码 `0`（移除未使用的 `element-plus`、合并去重 7 处 `admin-ops.css` 并拆分管理端/SDK 懒加载路由后，首屏主入口未压缩 **`380.10 KB`** ≪ `494 KB` 上限，3D 查看器懒加载拆分 `1420.76 KB`）；3 个 Node 部署/Docker 契约测试 **`22/22` passed**；Playwright 无头 Edge 9 视图视觉实测 `CONSOLE_ERRORS=0`、`PAGE_ERRORS=0`；`elemental.py check .` 退出码 `0`。
- **Target:** 下一稳定性里程碑（v1.x 收口）完成时，全量 `pytest`（消除上述 Windows `\\?\` 并发竞态）、`portal_ui` `typecheck` + `vitest` + `build`、3 个 Node 契约测试均保持 `100%` 稳定通过且零超时；`elemental.py check .` 退出码为 `0`（零 ERROR）。
- **Guardrail:** 不得通过扩大 `--ignore`、删减断言、跳过失败用例或盲目调大全局 `testTimeout` 凑绿；全量 `pytest` 单次耗时不得超过 `150s`（基线 `99.51s` 的约 1.5 倍）；禁止为提速绕过真实鉴权、策略或配置边界。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/ -q --tb=short`；`npm --prefix portal_ui run typecheck`、`npm --prefix portal_ui test`、`npm --prefix portal_ui run build`；`node --test tests/test_backup_env_aliases.mjs tests/test_deploy_env_aliases.mjs tests/test_portal_dockerfile_build.mjs`；`python C:\Users\ZDxia\.gemini\config\skills\project-goals\scripts\elemental.py check .`。

### G3 — 安全边界 Fail-Closed 与“一般访问限制”真实可证

- **Metric:** 安全与权限负向回归通过率（%）、仓库及部署配置中的明文/默认密钥风险项数（处）、以及文档/验收报告误将共享 Windows 账号称为“硬隔离”的违规条数（处）。
- **Baseline:** 2026-12-31 实测：本地安全回归全绿；`deploy/docker-compose.yml` 中 `PORTAL_JWT_SECRET` 硬编码 fallback 已从 `1` 处清零为 `0`（由 `tests/test_deploy_env_aliases.mjs` `14/14` 验证）；根目录未跟踪明文凭据文件 `password.txt` 已从 `1` 处清零为 `0`；远程 `http://10.0.9.93:8880` 实机验证普通临时账号访问 `/api/admin/users` 与 `/api/admin/pools/session-policy` 均返回 `403`、用户 B 看不到用户 A 上传文件且 `../portal_u18` 穿越返回 `400`、删除临时账号后旧 JWT 立即返回 `401`（`auth_version` 实机生效）、IP 登录限流（5 次/分钟）实机触发 `429`；`deploy/docker-compose.yml` 保持 `BAN_ENABLED: "false"` 且 `guac-web` 未挂载 `/drive`。
- **Target:** 持续保持根目录明文凭据文件与 `PORTAL_JWT_SECRET` 硬编码 fallback 为 `0` 处；受限模式防完整桌面回退、`admin_desktop` SQL/ACL 过滤、`auth_version` 作废、可信代理 IP Fail-Closed 与 VSCode 白名单拒绝 `*` 的负向测试保持 `100%` 通过；新增文档与验收结论中虚假“硬隔离”表述保持 `0` 处（`P5`）。
- **Guardrail:** 遵守 `P7`（选项 B），不得在 `backend/router.py` 重新强制覆盖关闭 `restricted_remoteapp` 的按应用剪贴板开关；不得将 `FORWARDED_ALLOW_IPS` 放宽为 `*`、不得开启 `BAN_ENABLED=true`、不得允许策略白名单使用 `*` 或任意本地根目录；`EnableLinkedConnections=1` 的 UAC 盘符可见性权衡必须在主机基线文档中持续明示（`P6`）。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_auth_version_and_proxy_ip.py tests/test_router_drive_transfer_policy.py tests/test_vscode_policy_service.py tests/test_identity_access_menu.py -q`；`git status -sb` 核查无未跟踪明文凭据文件；`Select-String -Path deploy\docker-compose.yml -Pattern 'PORTAL_JWT_SECRET|BAN_ENABLED|guacd_drive'` 核查默认值与挂载边界；审阅对外/验收文档确认仅使用“一般访问限制”。

### G4 — 单一权威架构收敛与遗留代码/文档下线

- **Metric:** 遗留 `frontend/`（不含 `frontend/portal/`）文件数、`portal_ui` 对 `frontend/js/` 运行时依赖数、剪贴板粘贴桥接独立实现份数、旧根 `docker-compose.yml` 残留数、以及活跃规范/文档中与最新代码（`UserSpace`、`portal_ui/`、`P7` 选项 B）冲突的旧标签/旧结构命中数。
- **Baseline:** 2026-12-31 实测：已完成旧前端与旧部署文件彻底下线——`frontend/` 非 `portal/` 文件数由 `28` 降至 `0`（`login.html` 与 `viewer.html` 已迁入 `portal_ui` `/portal/login` 与懒加载 `/portal/viewer`，`backend/app.py` 保留旧路径 307 兼容跳转）；`portal_ui/src/` 对 `/js/` 或 `frontend/` 引用为 `0`；剪贴板粘贴桥接收敛为 `1` 份（仅 `launch.ts`）；根目录旧 `docker-compose.yml` 与 `scripts/build-viewer-bundle.mjs` 已删除（仅剩权威 `deploy/docker-compose.yml`）；`deploy/portal.Dockerfile` 不再复制旧 `frontend/`；`.trellis/spec/backend/` 旧标签命中由 `13` 降至 `7`（仅历史兼容与未迁移的 `PortalFreeCADLauncher.cs` 实情），`AGENTS.md`/`CLAUDE.md` 与 `README.md` 核心章节已同步。
- **Target:** 持续保持单一主线零回流（`frontend/` 非 `portal/` 文件数 = `0`、粘贴桥接 = `1`、compose = `1`），并在下次 Windows 实机窗口期完成 `PortalFreeCADLauncher.cs` 向 `\\tsclient\UserSpace` 迁移及 `README.md` 剩余旧示例清理。
- **Guardrail:** 保持 `/portal/login`、`/portal/viewer`、`/login.html` 与 `/viewer.html?path=...` 跳转回归测试全绿；不得回引入第二套静态前端或第二份根目录 compose；历史 `issue_log.md` / `debug-notebook.md` 保留原貌作为排障档案。
- **Method:** `(Get-ChildItem frontend -Recurse -File | Where-Object { $_.FullName -notmatch '\\portal\\' }).Count`；`Test-Path docker-compose.yml`；`node --test tests/test_portal_dockerfile_build.mjs`；`.\.venv\Scripts\python.exe -m pytest tests/test_app_portal_fallback.py tests/test_portal_ui_spa_fallback.py -q`；`npm --prefix portal_ui test`。

### G5 — RemoteApp 启动体验、数据面卸载与生产可运维性

- **Metric:** 生产 `/health/ready` schema 就绪通过率（%）、RemoteApp 启动至 Guacamole `CONNECTED` 的实机 p95 耗时（秒，待实机校准的标准）、`frontend/portal` 未压缩构建产物总大小（KB）、大文件下载走 Nginx `X-Accel-Redirect` 比例（%）、以及关键实机冒烟通过率（多标签存活、HTTP 直接 `Ctrl+V` 无重复、`U:\` 映射与双用户隔离）。
- **Baseline:** 2027-01-01 实测：新版（提交 `6834ed0`）已部署至远程生产服务器 `http://10.0.9.93:8880`（发布目录 `/data/nercar-portal/releases/20270101-0925-platform-ocp-ui`，软链 `/data/nercar-portal/current` 已切换，镜像标签 `platform-ocp-ui`，回滚标签 `backup-20270101-pre-platform-ocp`，迁移前表备份 `/data/nercar-portal/backups/pre-platform-ocp-20270101/booking_register_before.sql`），首屏主入口未压缩 **`380.10 KB`**（`index-Da7S5XWe.js` `294.81 KB` + `index-9eoyAdX8.css` `84.83 KB` + `index.html` `0.46 KB`，远低于 `494 KB` 上限），管理端/SDK 路由与 3D 查看器（`1420.76 KB`）均按需懒加载。部署后真机全链路验收通过：`/health/ready` `200`（`problem_count=0`）、`guacamole_portal_db.booking_register` 两次执行 `migrate_booking_calendar.sql` 幂等通过、`/login.html` 与 `/viewer.html?path=...` 307 跳转正常、`/internal-drive/` `404`、双用户 `4+4` 菜单树（管理员 8 项/工程师 4 项）、`/api/admin/launch-modes`、`/api/admin/pools/session-policy`（`0 / 0`）、普通用户 `403` 防护、跨用户预约日历双色区分与隐私备注脱敏、越权取消 `403`、删号后旧 JWT 立即 `401`；Playwright 无头 Edge 直连 `http://10.0.9.93:8880` 实测登录、工作台、`Ctrl+K` 命令面板、周/日/月预约日历、懒加载 `/portal/admin/resources`、浅色蓝图引导与退出流程全绿（`console_errors=0`、`page_errors=0`、`http_5xx=0`），所有临时冒烟账号与记录已自动彻底清除。历史双标签 RemoteApp 计时基线（2026-12-31）：`lsrun` `3.90s`、`ElmerGUI` `3.69s`（第一标签保持 `CONNECTED`，`pasteBound=true`/`workerActive=true`）。
- **Target:** 每次生产发布 `/health/ready` 返回 HTTP `200` 且 `problem_count=0`，并完成新会话最小冒烟零关键故障；补齐实机计时后保持启动耗时 p95 `< 10s`（当前标为待实机校准的标准）；`frontend/portal` 未压缩产物体积控制在不高于 `494 KB`（基线 `429.3 KB` 的 1.15 倍，除非书面记录新增依赖收益）；大文件下载 `100%` 经 Nginx `X-Accel-Redirect` 输出。
- **Guardrail:** 不得为优化体验重新引入遮挡窗口关闭按钮的常驻悬浮粘贴按钮（BUG-021）、不得强制将 `\\tsclient\*` 设为所有 CAE 软件工作目录（`P6`）、不得将文件下载改回 FastAPI 内存中转、不得跳过 `verify_portal_schema.py` 就绪校验或禁用 `config_loader.py` 环境变量覆盖，也不得把 TCP 3389 可达当成应用与凭据验收通过（`P9`）。
- **Method:** `Get-ChildItem frontend\portal -Recurse -File | Measure-Object -Property Length -Sum`；`.\.venv\Scripts\python.exe -m pytest tests/test_guacamole_crypto.py tests/test_verify_portal_schema.py tests/test_health_readiness.py -q`；部署环境执行 `curl -sf http://<PORTAL_HOST>:<PORTAL_PORT>/health/ready` 与 `Select-String -Path deploy\nginx\conf.d\portal.conf -Pattern 'internal-drive|client_max_body_size'`；在目标 Windows 主机与 Edge/Chromium 执行多标签 + `Ctrl+V` + `U:\` 双用户冒烟并记录端到端耗时。

## Subsystem goals

### 认证、权限与会话缓存（auth / identity_access / guacamole_service） → serves G3

- **Metric:** JWT `auth_version` 校验、不可信代理 IP Fail-Closed、普通用户过滤 `admin_desktop`、以及管理变更后全量 `invalidate_all_sessions()` 的测试通过率（%）。
- **Baseline:** 2026-12-31 实测：`test_auth_version_and_proxy_ip.py`、`test_session_cache_invalidation.py`、`test_identity_access_menu.py` 均随全量 `pytest` 163/163 通过；`backend/admin_router.py` 已在应用/ACL/策略变更路径调用 `invalidate_all_sessions()`（7 处），密码/角色/状态/删除路径已递增 `auth_version`。
- **Target:** 下一发布周期内上述契约回归保持 `100%` 通过，且新增任何写 `remote_app`、`remote_app_acl`、`vscode_control_profile` 或 `portal_user` 鉴权字段的接口都同步接入缓存失效或 `auth_version` 递增。
- **Guardrail:** 无状态变更的 `is_admin` / `is_active` 幂等保存不得多余递增 `auth_version` 把在线用户踢下线；不得为简化代码删除双层 `token_cache`（`P4`）。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_auth_version_and_proxy_ip.py tests/test_session_cache_invalidation.py tests/test_identity_access_menu.py -q` 与 `Select-String -Path backend\admin_router.py -Pattern 'invalidate_all_sessions|bump_auth_version'`。

### RemoteApp 启动、剪贴板桥接与 RDP 标签（router / guacamole_crypto / launch） → serves G5

- **Metric:** 加密连接参数契约（ASCII `Workspace` / `UserSpace`、`disable-gfx=true`、`normalize-clipboard=windows`、不强制 UNC CWD、按应用剪贴板开关）通过率（%），以及实机 HTTP 直接 `Ctrl+V` 重复/失效次数。
- **Baseline:** 2026-12-31 实测：`test_guacamole_crypto.py`、`test_router_drive_transfer_policy.py`、`test_config_loader_rdp_labels.py`、`test_neutral_rdp_label_deploy.py`、`test_guacd_rdpdr_patch.py` 均随 `pytest` 163/163 通过；2026-12-31 当前会话未实机抓取 `Ctrl+V` 报文（历史记录见 `docs/debug-notebook.md` BUG-021：2026-12-29 `LS-Run 2022 R2` 连按两次无重复）。
- **Target:** 下一发布周期内参数契约测试保持 `100%` 通过；在 HTTP 部署地址实机验收时直接按 `Ctrl+V` 重复粘贴与按键泄露次数为 `0`；Fluent 等 CAE 软件工作目录不触发 UNC 报错且 `U:\` 可用。
- **Guardrail:** 不得在 `router.py` 重新强关普通 RemoteApp 的按应用剪贴板开关（`P7`）；`disable_paste=1` 时 `guacd` 拒绝写入剪贴板必须显式报错提示，不得静默吞错；不得重新把 `\\tsclient\*` 强塞为所有应用默认 `remote_app_dir`（`P6`）。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_guacamole_crypto.py tests/test_router_drive_transfer_policy.py tests/test_config_loader_rdp_labels.py tests/test_neutral_rdp_label_deploy.py tests/test_guacd_rdpdr_patch.py -q` 与实机 Edge/Chromium 抓包校验 `guacd` 日志中 `Clipboard line ending normalization: Windows (CRLF)`。

### 资源池、调度队列与会话监控回收（resource_pool_service / monitor） → serves G1

- **Metric:** 运行时策略（`orphan_idle_timeout_seconds`、`orphan_stale_timeout_seconds`）默认值合规率（%）、排队状态机与回收回归通过率（%），以及 `verify_portal_schema.py` 对 `portal_runtime_setting` 的覆盖状态。
- **Baseline:** 2026-12-31 实测：`config/config.json` 与 `deploy/docker-compose.yml` 默认值均为 `0`；`test_session_policy.py`、`test_monitor_reclaim.py`、`test_verify_portal_schema.py` 均随 `pytest` `203/203` 通过；`scripts/verify_portal_schema.py` 已补齐 `portal_runtime_setting` 表与 4 个核心列校验（从 `0` 增至完整覆盖）。
- **Target:** 保持策略、队列与 schema 校验回归 `100%` 通过，并在目标 Docker 环境启动后验证 `/health/ready` 与管理台修改保留策略立即生效。
- **Guardrail:** 队列放行与超时回收不得误删未达到管理员显式阈值的活跃仿真会话；`launch_queue` 状态流转与同用户并发限制不得出现死锁或双占（`P1`、`P2`、`P3`）。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_session_policy.py tests/test_monitor_reclaim.py -q`；`node --test tests/test_portal_queue_ui.mjs`；`Select-String -Path scripts\verify_portal_schema.py -Pattern 'portal_runtime_setting'`。

### VSCode 受控策略与 Windows 原生 Launcher（vscode_policy_service / scripts/windows） → serves G3

- **Metric:** 策略白名单校验、双用户独立 `C:\PortalProfiles\{user_id}` / `C:\PortalExtensions\{user_id}` 展开与 FreeCAD Launcher 完整性检查通过率（%）。
- **Baseline:** 2026-12-31 实测：`test_vscode_policy_service.py`、`test_windows_freecad_launcher.py`、`test_windows_filespace_label_migration.py` 均随 `pytest` `203/203` 通过；`portal_ui` 中 `admin-vscode-policies-view.spec.ts` 优化后独跑耗时由 `3425ms` 降至 `291ms`。
- **Target:** 每次策略或 Launcher 变更后上述 Python/前端测试 `100%` 通过，且在实机核验双用户 `Win32_Process.CommandLine` 不含字面量 `{user_id}`、Launcher 源码/EXE/manifest 哈希一致。
- **Guardrail:** 不得在前端维护第二份硬编码控制项列表（`P8`）；不得放行 `*` 通配、任意根目录或接受外部参数的 Launcher；不得把 `U:` 友好盘符写成 Windows SID 隔离（`P5`）。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_vscode_policy_service.py tests/test_windows_freecad_launcher.py tests/test_windows_filespace_label_migration.py -q`；`npm --prefix portal_ui test -- tests/unit/admin-vscode-policies-view.spec.ts`；Windows 主机执行 `powershell -File scripts\windows\install-portal-freecad-launcher.ps1 -PlanOnly`。

### 个人文件空间与 Nginx 数据面卸载（file_router / drive_quota / nginx） → serves G5

- **Metric:** 文件路径防穿越/Windows 保留名/配额缓存测试可用率（%），以及下载路径使用 Nginx `X-Accel-Redirect` 的合规率（%）。
- **Baseline:** 2026-12-31 实测：`tests/test_file_router.py` 已是正常可收集的 pytest 文件（`40/40` passed，`0.58s`），与 `test_file_usage_cache.py`、`test_object_storage.py` 均随全量 `pytest` `203/203` 通过；`test_portal_file_browser.mjs` 已随 `node --test` 通过；`deploy/nginx/conf.d/portal.conf` 已配置 `/internal-drive/` 与流式上传。
- **Target:** 持续保持 `tests/test_file_router.py` 及文件配额/对象存储测试 `100%` 通过（覆盖越界 `..`、中文分段 URL 编码、`X-Accel-Redirect` 头与 Windows 保留名拒绝）；下载请求 `100%` 走 `/internal-drive/`，并清理 `AGENTS.md` 中的过时失败说明。
- **Guardrail:** 不得破坏 `/drive/portal_u{user_id}` 按用户目录隔离与中文路径逐段 URL 编码；不得改为 FastAPI 直接读取并流式吐出业务大文件（`P5`、`P8`）。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_file_router.py tests/test_file_usage_cache.py tests/test_object_storage.py -q`；`node --test tests/test_portal_file_browser.mjs`；检查 `deploy/nginx/conf.d/portal.conf`。

### 前端门户 portal_ui（portal_ui） → serves G4

- **Metric:** `portal_ui` 类型检查错误数、单测通过率（%）、未压缩构建体积（KB）、以及对遗留 `frontend/` 文件的运行时引用数（处）。
- **Baseline:** 2027-01-01 实测：`typecheck` 错误 `0`；`vitest` `44/44` 文件、`131/131` 用例通过；`vite build` 成功，移除未使用依赖 `element-plus`、删除死文件 `AdminPlaceholderView.vue`、消除 `admin-ops.css` 全局 `button` 样式泄漏与 6 份重复打包，并对 15 个管理端路由与 2 个 SDK 路由实施懒加载拆分，同时落地 `Ctrl+K` 全局命令面板、统一非阻塞通知中心 `UiToastRegion`、工作台收藏置顶/容量条/KPI 概览、预约日历实时「现在」标记与 `.ics` 导出及窄屏侧边栏抽屉；首屏主入口未压缩体积由 `491.46 KB` 降至 **`380.10 KB`**（`-111.36 KB` / `-22.7%`，远低于 `494 KB` 上限），懒加载 `ViewerView` 独立拆分 `1420.76 KB`；Playwright 无头 Edge 9 视图实测 `0` 报错；`portal_ui/src/` 对旧 `/js/` 或 `frontend/` 引用为 `0`；旧静态 `frontend/` 残留 `0`。
- **Target:** 持续保持 `typecheck` `0` 错误、`vitest` `100%` 通过、主入口产物体积不超过 `494 KB`、零回流旧目录依赖。
- **Guardrail:** 禁止为清理速度删掉 `launch-focus.spec.ts`、`admin-vscode-policies-view.spec.ts` 或会话回收提示功能；禁止在 `portal_ui` 与 `frontend/` 双端并行新增需求（`P8`）。
- **Method:** `npm --prefix portal_ui run typecheck`；`npm --prefix portal_ui test`；`Get-ChildItem frontend\portal -Recurse -File | Measure-Object -Property Length -Sum`；`Get-ChildItem portal_ui\src -Recurse -File | Select-String -Pattern '/js/|frontend/'`。

### 脚本任务与 Windows Worker 平面（task_* / worker_*） → serves G2

- **Metric:** 任务快照、脚本 profile 与 Worker 离线/卡死协调的单元测试通过率（%），以及实机 Worker 故障恢复覆盖状态。
- **Baseline:** 2026-12-31 实测：`test_worker_task_resilience.py`、`test_task_service_snapshot.py`、`test_script_profiles.py` 均随 `pytest` 163/163 通过，`test_portal_task_stall_ui.mjs` 与 `test_admin_worker_guidance.mjs` 均随 `node --test` 78/78 通过；2026-12-31 当前会话未在真实 Windows Worker 节点测量任务吞吐、排队延迟与断线恢复耗时。
- **Target:** 下一发布周期保持上述任务与 Worker 单测 `100%` 通过，并在启用脚本任务平面的生产环境前补齐至少 1 次真实 Worker 离线/超时回收演练基线。
- **Guardrail:** 脚本任务平面任何异常或 Worker 离线不得阻塞 GUI RemoteApp 启动平面（两者解耦）；不得为缩短测试跳过输入快照或结果归档校验。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_worker_task_resilience.py tests/test_task_service_snapshot.py tests/test_script_profiles.py -q` 与 `node --test tests/test_portal_task_stall_ui.mjs tests/test_admin_worker_guidance.mjs`。

### 资源预约日历与后端开闭原则扩展底座（booking / launch_strategies / domain_events） → serves G5

- **Metric:** 跨用户日/周/月排班查询与隐私隔离测试通过率（%）、连接策略注册表与领域事件总线 OCP 回归通过率（%）、以及旧库无 `start_at`/`end_at` 字段时的兼容降级通过率（%）。
- **Baseline:** 2027-01-01 实测：`tests/test_ocp_architecture.py`（5/5）、`tests/test_booking_calendar_service.py`（5/5）、`tests/test_identity_access_menu.py`（2/2）与前端 `booking-register-view.spec.ts`、`booking-calendar-utils.spec.ts`、`compute-hub-view.spec.ts`、`admin-consolidated-views.spec.ts` 全部 100% 通过；生产库 `10.0.9.93` `guacamole_portal_db.booking_register` 已幂等执行 `database/migrate_booking_calendar.sql`（新增 `start_at`/`end_at`/`pool_id`/`app_id` 与 `idx_booking_window`），并在 `http://10.0.9.93:8880` 真机实测双用户日/周/月双色排班、他人备注脱敏、越权取消 `403` 与 OCP `/api/admin/launch-modes` 全部通过。
- **Target:** 持续保持上述 OCP 与日/周/月预约本地回归与生产验收标准 `100%` 通过，并在后续新增连接策略或后台定时任务时全部通过注册表接入。
- **Guardrail:** 预约继续保持协同排班与软冲突提示，不得硬锁死实时 RemoteApp 槽位（`P1`–`P3`）；新增连接策略或后台任务必须通过 `launch_policy_registry` / `BackgroundJobScheduler` / `domain_event_bus` 注册，不得回退到 `router.py` 硬编码分支或跳过 `invalidate_all_sessions()`（`P4`）。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_ocp_architecture.py tests/test_booking_calendar_service.py tests/test_identity_access_menu.py -q` 与 `npm --prefix portal_ui test -- tests/unit/booking-register-view.spec.ts tests/unit/booking-calendar-utils.spec.ts tests/unit/compute-hub-view.spec.ts tests/unit/admin-consolidated-views.spec.ts`。

## Met goals

<!-- Move achieved goals here with the date and final number. Don't delete
     them; they are the evidence the system works. -->

- 2026-12-31 — `G2` 单用例提速子目标达成：`admin-vscode-policies-view.spec.ts` 由 `3425ms`（并发曾超时 `5000ms`）降至 `291ms`（目标 `< 2500ms`）。
- 2026-12-31 — `G3` 部署密钥去默认回退与根目录明文凭据清理达成：`deploy/docker-compose.yml` 硬编码 `PORTAL_JWT_SECRET` fallback `1 → 0`（`test_deploy_env_aliases.mjs` `14/14` 通过），根目录未跟踪 `password.txt` 清理 `1 → 0`。
- 2026-12-31 — `G4` 遗留前端与旧根目录 compose 下线达成：`frontend/` 非 `portal/` 文件 `28 → 0`、粘贴桥接 `2 → 1`、`portal_ui` 旧引用 `1 → 0`、根目录旧 `docker-compose.yml` 删除（`2 → 1`），`portal_ui` 主入口 `435.4 KB` ≤ `494 KB`。
- 2026-12-31 — `G5` 远程发布与新版全链路冒烟达成：部署至 `10.0.9.93:8880`（`20261231-2258-vue-login-viewer`），`/health/ready` 200（`problem_count=0`），Vue `/portal/login` 与懒加载 `/portal/viewer`（真实 `.vtp` 渲染）及双标签 RemoteApp（`lsrun` `3.90s`、`ElmerGUI` `3.69s`，零旧 JS 请求、零控制台报错）全绿通过。
- 2027-01-01 — `G2` 全量 `pytest` 100% 稳定通过达成：在 `backend/dataset_preview_service.py` 消除 Windows `\\?\` 并发竞态，全量后端回归达到 `215/215` passed（`54.33s` ≤ `150s` 护栏），前端 `43/43` 文件 `128/128` passed，Node 契约 `22/22` passed。
- 2027-01-01 — `G4` / `G5` 通用仿真平台 4+4 导航瘦身、后端 OCP 底座（策略注册表 + 领域事件总线 + 周期任务调度器）、原生现代组件与去 AI 味智能引导、以及日/周/月双色资源预约日历重构达成；卸载未使用 `element-plus`，主包未压缩 `491.46 KB` ≤ `494 KB` 护栏。
- 2027-01-01 — `G4` / `G5` 前端体验与性能二次打磨达成：消除 `admin-ops.css` 全局 `button` 泄漏与 6 次重复打包、拆分管理端/SDK 懒加载路由，首屏主入口未压缩 `491.46 KB → 380.10 KB`（`-22.7%`）；上线 `Ctrl+K` 命令面板、`UiToastRegion` 通知中心、工作台常用收藏/容量进度条/KPI 概览、预约日历 `.ics` 导出与窄屏侧边栏抽屉，Playwright 无头 Edge 9 页真实渲染验收 `0` 报错。
- 2027-01-01 — `G5` 生产发布（`20270101-0925-platform-ocp-ui` / `6834ed0`）与 `10.0.9.93:8880` 真机全链路双用户验收达成：`guacamole_portal_db.booking_register` 两次幂等迁移通过，`/health/ready` `200 (problem_count=0)`、`0/0` 保活策略保持、4+4 导航、OCP 策略注册接口、双用户日/周/月双色预约与隐私脱敏、越权 `403`、删号立即 `401`、以及 Playwright 直连生产环境实测全部 `0` 报错通过。
