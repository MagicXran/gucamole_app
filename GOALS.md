# Project Goals

How success is measured, overall and per subsystem. Every goal has a metric, a baseline, a target, a guardrail, and a measurement method. Ordering equals priority when goals conflict. Decisions trace back to [PRINCIPLES.md](PRINCIPLES.md).

## Project goals

### G1 — 长时仿真会话零误杀与保活可控

- **Metric:** 非排队独立应用（`pool_id IS NULL`）因无键鼠输入或短暂后台节流被自动回收的会话数（次/月），以及目标 Windows 仿真主机断开重连保护基线（`MaxDisconnectionTime=0`、`fResetBroken=0`）合规率（%）。
- **Baseline:** 2026-12-31 代码基线已将 `config/config.json` 与 `deploy/docker-compose.yml` 的 `orphan_idle_timeout_seconds`、`orphan_stale_timeout_seconds` 对齐为 `0`，且 `portal_runtime_setting` 在线配置已入库逻辑；历史实机事故（见 `PRINCIPLES.md` Changelog）为 `freecad`（`app_7`）与 `Fluent 2021 R1 (2022)`（`app_12`）曾被 `3600s` 空闲超时回收，历史 `stale` 回收累计 44 会话。2026-12-31 当前会话未在运行中 Docker/Windows 主机采集实机误回收数与后台节流心跳数据。
- **Target:** 下一生产发布起连续 30 天内，非排队独立应用的自动误回收数降至 `0`，目标 Windows 仿真主机 `MaxDisconnectionTime=0` / `fResetBroken=0` 合规率达 `100%`，管理员在 `/portal/admin/pools` 修改保留策略后立即生效（无需重启容器）。
- **Guardrail:** 排队资源池（管理员显式配置非零回收窗口的池）仍须按阈值回收过期占用，避免僵尸会话长期阻塞队首；多标签同用户 token 复用与 `auth_version` 作废机制不得退化（`P3`、`P4`）；`scripts/verify_portal_schema.py` 必须保持覆盖 `portal_runtime_setting` 表与 4 个核心列（已于 2026-12-31 补齐）。
- **Method:** 本地回归运行 `.\.venv\Scripts\python.exe -m pytest tests/test_session_policy.py tests/test_monitor_reclaim.py tests/test_session_cache_invalidation.py -q`；实机核查 `GET /api/admin/pools`（及 MySQL `portal_runtime_setting`、`active_session`、`audit_log` 中 `session_idle_reclaimed` / `session_reclaimed` 按 `pool_id IS NULL` 分组计数）；Windows 主机运行 `powershell -File scripts\configure-rds-remoteapp-host.ps1`（不带 `-Apply` 只读检查）。

### G2 — 核心自动化回归全绿且测试链路可信

- **Metric:** 后端 `pytest` 通过率（%）、前端 `portal_ui` `typecheck` 与 `vitest` 通过率（%）、14 个独立 `node --test` 脚本通过率（%）、以及 `tests/test_file_router.py` 可被 pytest 正常收集运行状态。
- **Baseline:** 2026-12-31 实测：`pytest tests/`（含 `tests/test_file_router.py` 40/40，无需 `--ignore`）为 `203/203` passed（耗时 `99.51s`）；`portal_ui` `typecheck` 退出码 `0`；`portal_ui` `vitest` 为 `37/37` 文件、`113/113` 用例 passed（耗时 `29.71s`）；`admin-vscode-policies-view.spec.ts` 通过把组件加载移出第一个用例，测试耗时由 `3425ms`（并发高负载曾超时 `5000ms`）降至 `291ms`（达成 `< 2500ms` 目标）；14 个 `node --test` 脚本为 `79` 项 passed（含 `tests/test_deploy_env_aliases.mjs` `14/14`）。`AGENTS.md` / `CLAUDE.md` 中关于 `tests/test_file_router.py` 失效的过时说明已同步修正。
- **Target:** 下一稳定性里程碑（v1.x 收口）完成时，全量 `pytest`、`portal_ui` `typecheck` + `vitest`、14 个 `node --test` 均保持 `100%` 通过且零超时；`admin-vscode-policies-view.spec.ts` 单用例耗时压至 `2500ms` 以内；`elemental.py check .` 退出码为 `0`（零 ERROR）。
- **Guardrail:** 不得通过扩大 `--ignore`、删减断言、跳过失败用例或盲目调大全局 `testTimeout` 凑绿；全量 `pytest` 单次耗时不得超过 `150s`（基线 `99.51s` 的约 1.5 倍）；禁止为提速绕过真实鉴权、策略或配置边界。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/ -q --tb=short`；`npm --prefix portal_ui run typecheck` 与 `npm --prefix portal_ui test`；`node --test tests/test_admin_acl_ui.mjs tests/test_admin_app_transfer_controls.mjs tests/test_admin_audit_ui.mjs tests/test_admin_monitor_ui.mjs tests/test_admin_user_ui.mjs tests/test_admin_worker_guidance.mjs tests/test_backup_env_aliases.mjs tests/test_deploy_env_aliases.mjs tests/test_portal_dockerfile_build.mjs tests/test_portal_file_browser.mjs tests/test_portal_queue_ui.mjs tests/test_portal_session_control.mjs tests/test_portal_task_stall_ui.mjs tests/test_viewer_bundle_build.mjs`；`python C:\Users\ZDxia\.gemini\config\skills\project-goals\scripts\elemental.py check .`。

### G3 — 安全边界 Fail-Closed 与“一般访问限制”真实可证

- **Metric:** 安全与权限负向回归通过率（%）、仓库及部署配置中的明文/默认密钥风险项数（处）、以及文档/验收报告误将共享 Windows 账号称为“硬隔离”的违规条数（处）。
- **Baseline:** 2026-12-31 实测：`test_auth_version_and_proxy_ip.py`、`test_router_drive_transfer_policy.py`、`test_vscode_policy_service.py`、`test_identity_access_menu.py` 均随全量 `pytest` `203/203` 通过；`deploy/docker-compose.yml` 中 `PORTAL_JWT_SECRET` 硬编码 fallback 已从 `1` 处清零为 `0`（改为 `:?PORTAL_JWT_SECRET must be set`，并由 `tests/test_deploy_env_aliases.mjs` `14/14` 验证）；仓库根目录仍存在 `1` 个未跟踪 `password.txt`（122 字节，未读取内容、未提交）；`deploy/docker-compose.yml` 保持 `BAN_ENABLED: "false"` 且 `guac-web` 未挂载 `/drive`。
- **Target:** 生产发布前根目录明文凭据文件（`password.txt`）经人工核实后清零（`0` 处）；受限模式防完整桌面回退、`admin_desktop` SQL/ACL 过滤、`auth_version` 作废、可信代理 IP Fail-Closed 与 VSCode 白名单拒绝 `*` 的负向测试保持 `100%` 通过；新增文档与验收结论中虚假“硬隔离”表述保持 `0` 处（`P5`）。
- **Guardrail:** 遵守 `P7`（选项 B），不得在 `backend/router.py` 重新强制覆盖关闭 `restricted_remoteapp` 的按应用剪贴板开关；不得将 `FORWARDED_ALLOW_IPS` 放宽为 `*`、不得开启 `BAN_ENABLED=true`、不得允许策略白名单使用 `*` 或任意本地根目录；`EnableLinkedConnections=1` 的 UAC 盘符可见性权衡必须在主机基线文档中持续明示（`P6`）。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_auth_version_and_proxy_ip.py tests/test_router_drive_transfer_policy.py tests/test_vscode_policy_service.py tests/test_identity_access_menu.py -q`；`git status -sb` 核查无未跟踪明文凭据文件；`Select-String -Path deploy\docker-compose.yml -Pattern 'PORTAL_JWT_SECRET|BAN_ENABLED|guacd_drive'` 核查默认值与挂载边界；审阅对外/验收文档确认仅使用“一般访问限制”。

### G4 — 单一权威架构收敛与遗留代码/文档下线

- **Metric:** 遗留 `frontend/`（不含 `frontend/portal/`）文件数、`portal_ui` 对 `frontend/js/` 运行时依赖数、剪贴板粘贴桥接独立实现份数、旧根 `docker-compose.yml` 残留数、以及活跃规范/文档中与最新代码（`UserSpace`、`portal_ui/`、`P7` 选项 B）冲突的旧标签/旧结构命中数。
- **Baseline:** 2026-12-31 实测：`frontend/` 非 `portal/` 共有 `28` 个文件（`login.html` 与 `viewer.html` 仍被 `portal_ui` 引用，暂不可删；`index.html`/`admin.html` 仍被 4 个旧 Node 契约测试引用）；`portal_ui/src/` 对 `/js/` 或 `frontend/` 的运行时引用已从 `1` 降至 `0`（已将会话回收控制迁入 `portal_ui/src/modules/compute/services/sessionControl.ts`）；剪贴板粘贴桥接在 `launch.ts` 与冻结的 `frontend/js/portal-launch.js` 仍存 `2` 份；根目录旧 `docker-compose.yml` 仍存在（共 `2` 份 compose）；`.trellis/spec/backend/` 旧标签命中由 `13` 降至 `7`（剩余均为历史兼容说明或尚未迁移的 `PortalFreeCADLauncher.cs` 实情记录），`README.md` 由 `40` 降至 `37`（核心章节 2/8.1/8.2/9 已同步，`AGENTS.md`/`CLAUDE.md` 已同步；`README.md` 其余为 FreeCAD 实情与历史架构章），`backend/router.py` `5`、`backend/vscode_policy_service.py` `2`、`backend/identity_access.py` `1`（中文菜单标题）。
- **Target:** 遗留清理里程碑完成时：剪贴板桥接实现收敛为 `1` 份、`portal_ui` 对 `frontend/js/` 运行时依赖降至 `0`、遗留静态页（`index.html`/`login.html`/`admin.html`）与根目录旧 `docker-compose.yml` 完成下线归档、`.trellis/spec/backend/` 现行规范与 `README.md`/`AGENTS.md`/`CLAUDE.md` 与最新代码（`UserSpace`、`portal_ui/`、`P7` 选项 B）对齐率达 `100%`（仅保留明确标注为历史兼容映射的常量与历史故障记录）。
- **Guardrail:** 迁移或删除 `frontend/` 前，`/viewer.html` 3D 查看器与 `portal-session-control.js` 会话回收/断连提示能力必须已在 `portal_ui/` 等价接管并通过回归验证；不得破坏 `tests/test_viewer_bundle_build.mjs`、`tests/test_portal_dockerfile_build.mjs` 与 `tests/test_portal_session_control.mjs`；历史 `issue_log.md` / `debug-notebook.md` 条目保留原貌作为排障档案，不篡改历史事实。
- **Method:** `(Get-ChildItem frontend -Recurse -File | Where-Object { $_.FullName -notmatch '\\portal\\' }).Count`；`Test-Path docker-compose.yml`；`Select-String -Path backend\app.py,deploy\portal.Dockerfile,portal_ui\src\modules\compute\services\launch.ts,frontend\js\portal-launch.js -Pattern 'portal-session-control|viewer\.html|__portal-paste-sink|frontend/'`；`Select-String -Path backend\*.py,.trellis\spec\backend\*.md,README.md,AGENTS.md,CLAUDE.md -Pattern 'UserFiles|GuacDrive|用户空间|用户数据目录'`。

### G5 — RemoteApp 启动体验、数据面卸载与生产可运维性

- **Metric:** 生产 `/health/ready` schema 就绪通过率（%）、RemoteApp 启动至 Guacamole `CONNECTED` 的实机 p95 耗时（秒，待实机校准的标准）、`frontend/portal` 未压缩构建产物总大小（KB）、大文件下载走 Nginx `X-Accel-Redirect` 比例（%）、以及关键实机冒烟通过率（多标签存活、HTTP 直接 `Ctrl+V` 无重复、`U:\` 映射与双用户隔离）。
- **Baseline:** 2026-12-31 实测：本地 `frontend/portal` 为 `3` 个文件、`429.3 KB`（未压缩）；远程 `http://10.0.9.93:8880` 无登录实测通过：`/health` `200`（`259ms`）、`/health/ready` 连续 5 次 `200`（`63–69ms`，`problem_count=0`）、`/portal` `200`（资源总计 `428.9 KB`）、`/login.html` `200`、`/guacamole/` `200`、`/internal-drive/portal_u1/test.txt` `404`（内部路径未外露）、`/` `/index.html` `/admin.html` `/viewer.html` 均 `307`、`/api/admin/pools/session-policy` 与 `/api/remote-apps/` 均 `401`（已部署且受鉴权保护）。需登录态的实机启动耗时 p95、多标签存活、HTTP `Ctrl+V` 抓包与双用户 `U:\` 隔离本次未测（无账号且不读取 `password.txt`；历史记录见 `docs/debug-notebook.md` 2026-12-29）。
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
- **Baseline:** 2026-12-31 实测：`typecheck` 错误 `0`；`vitest` `37/37` 文件、`113/113` 用例通过（`29.71s`）；`frontend/portal` 未压缩体积 `429.3 KB`；`portal_ui/src/` 对遗留 `/js/` 与 `frontend/` 运行时引用已从 `1` 降至 `0`（已迁入 `sessionControl.ts`）；与冻结 `frontend/js/portal-launch.js` 并存的粘贴桥接仍为 `1` 处待旧页下线后自然消除。
- **Target:** 遗留前端下线里程碑完成时，运行时依赖 `frontend/` 引用降至 `0`、重复粘贴桥接降至 `0` 份、3D 查看器与会话回收控制全部收拢进 `portal_ui/`，`typecheck` 保持 `0` 错误且 `vitest` 保持 `100%` 通过，产物控制在 `494 KB` 以内。
- **Guardrail:** 禁止为清理速度删掉 `launch-focus.spec.ts`、`admin-vscode-policies-view.spec.ts` 或会话回收提示功能；禁止在 `portal_ui` 与 `frontend/` 双端并行新增需求（`P8`）。
- **Method:** `npm --prefix portal_ui run typecheck`；`npm --prefix portal_ui test`；`Get-ChildItem frontend\portal -Recurse -File | Measure-Object -Property Length -Sum`；`Get-ChildItem portal_ui\src -Recurse -File | Select-String -Pattern '/js/|frontend/'`。

### 脚本任务与 Windows Worker 平面（task_* / worker_*） → serves G2

- **Metric:** 任务快照、脚本 profile 与 Worker 离线/卡死协调的单元测试通过率（%），以及实机 Worker 故障恢复覆盖状态。
- **Baseline:** 2026-12-31 实测：`test_worker_task_resilience.py`、`test_task_service_snapshot.py`、`test_script_profiles.py` 均随 `pytest` 163/163 通过，`test_portal_task_stall_ui.mjs` 与 `test_admin_worker_guidance.mjs` 均随 `node --test` 78/78 通过；2026-12-31 当前会话未在真实 Windows Worker 节点测量任务吞吐、排队延迟与断线恢复耗时。
- **Target:** 下一发布周期保持上述任务与 Worker 单测 `100%` 通过，并在启用脚本任务平面的生产环境前补齐至少 1 次真实 Worker 离线/超时回收演练基线。
- **Guardrail:** 脚本任务平面任何异常或 Worker 离线不得阻塞 GUI RemoteApp 启动平面（两者解耦）；不得为缩短测试跳过输入快照或结果归档校验。
- **Method:** `.\.venv\Scripts\python.exe -m pytest tests/test_worker_task_resilience.py tests/test_task_service_snapshot.py tests/test_script_profiles.py -q` 与 `node --test tests/test_portal_task_stall_ui.mjs tests/test_admin_worker_guidance.mjs`。

## Met goals

<!-- Move achieved goals here with the date and final number. Don't delete
     them; they are the evidence the system works. -->
