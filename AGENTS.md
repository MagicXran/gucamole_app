# AGENTS.md

This file guides Codex, Claude Code, and similar coding agents working in this repository. If a direct user instruction conflicts with anything here, follow the user.

## What This Repo Actually Is

This is not a blank project and not a generic Guacamole demo. It is a FastAPI-based RemoteApp portal in front of Apache Guacamole:

```text
Browser -> Nginx -> FastAPI portal + Vue 3 SPA (portal_ui/)
                 -> Guacamole web client
                 -> /internal-drive/ X-Accel download
                      -> guacd -> Windows RDP / RemoteApp host
                      -> MySQL 8.0 (Guacamole DB + portal DB)
```

Before making tradeoff decisions or starting optimization work, read [PRINCIPLES.md](PRINCIPLES.md) (`P1`–`P9`) and [GOALS.md](GOALS.md) (`G1`–`G5`).

The core promise is simple: users log into the portal, click an app card, and land in a Guacamole RemoteApp session without dealing with Guacamole login or navigation directly.

## Non-Negotiable Repo Rules

- This workspace is Windows-first. Save edited files with `CRLF`.
- Chinese content is normal here. Pick encoding per file type instead of blindly slapping BOM everywhere.
- Do not add BOM to `Dockerfile`, `*.yml`, `*.yaml`, `.env`, `nginx.conf`, or `*.sql`. Those files are easy to break.
- `config/config.json` is read with `utf-8-sig`, so BOM there is acceptable.
- For Markdown in this repo, use UTF-8 without BOM unless the user explicitly asks otherwise.
- Treat `deploy/backups/` as data, not source code. It currently contains dump artifacts and is untracked.

## Authoritative Startup Paths

Use these paths and commands unless the user explicitly wants something else:

- Python venv: `.\.venv\Scripts\python.exe`
- Install deps if needed: `.\.venv\Scripts\pip.exe install -r requirements.txt`
- Start backend only: `.\.venv\Scripts\python.exe backend\app.py`
- Start Guacamole/MySQL dependencies for local dev:
  - `cd deploy`
  - `docker compose up -d guacd guac-sql guac-web`
- Start the full stack:
  - `cd deploy`
  - `docker compose up -d --build`

Do not assume the root `docker-compose.yml` is current. It is an older, smaller Guacamole-only stack. The real deployment entry is `deploy/docker-compose.yml`.

## Project Map

### Backend

- `backend/app.py`: FastAPI entrypoint, router registration, stale-session cleanup loop, stale-upload cleanup loop, static frontend mount.
- `backend/auth.py`: JWT login, bearer auth, admin guard, in-memory IP rate limit.
- `backend/router.py`: user app list and RemoteApp launch flow.
- `backend/guacamole_crypto.py`: builds encrypted JSON auth payloads for Guacamole.
- `backend/guacamole_service.py`: token creation, validation, redirect URL assembly, session cache.
- `backend/admin_router.py`: app/user/ACL/audit admin APIs.
- `backend/monitor.py`: heartbeat, session-end, monitoring overview, stale-session cleanup.
- `backend/file_router.py`: personal-space quota, list, mkdir, resumable upload, X-Accel download, delete.
- `backend/dataset_router.py`: PoC dataset browser for `data/samples/`.
- `backend/database.py`: sync MySQL connection pool + env override loading.
- `backend/models.py`: Pydantic models shared across routers.

### Frontend

- `portal_ui/`: **sole** Vue 3 + TypeScript + Pinia + Vite frontend (built to `frontend/portal/` by `deploy/portal.Dockerfile`), including `/portal/login` (`LoginView.vue`) and lazy-loaded `/portal/viewer` (`ViewerView.vue` + `@kitware/vtk.js`).
- Legacy static pages (`frontend/index.html`, `frontend/login.html`, `frontend/admin.html`, `frontend/viewer.html`, `frontend/css/`, `frontend/js/`) and root `docker-compose.yml` have been retired; `/`, `/index.html`, `/admin.html`, `/login.html`, and `/viewer.html` redirect cleanly to `/portal/*` in `backend/app.py`.

### Deploy / Infra

- `deploy/docker-compose.yml`: authoritative full-stack deployment.
- `deploy/nginx/conf.d/portal.conf`: reverse proxy, WebSocket upgrade, upload streaming, X-Accel download.
- `deploy/portal.Dockerfile`: backend image.
- `deploy/guac-web.Dockerfile`: Guacamole web image with branding JAR.
- `branding/`: branding source assets.
- `deploy/branding/portal-branding.jar`: packaged branding extension used in deploy image.

### Data / SQL

- `config/config.json`: main config, env-overridable.
- `database/init.sql`: baseline portal schema and seed data.
- `deploy/initdb/01-portal-init.sql`: deploy-time init SQL copy with monitor table included.
- `database/migrate_*.sql`: manual incremental migrations.

## Stable API Prefixes

Frontend code assumes these paths. Do not rename them casually:

- `/api/auth`
- `/api/remote-apps`
- `/api/admin`
- `/api/monitor`
- `/api/admin/monitor`
- `/api/files`
- `/api/datasets`
- `/api/user-apps`
- `/api/app-sdk/v1`
- `/remote-session/` (neutral gateway prefix, replacing `/guacamole/`; see [docs/2027-01-02-app-distribution-and-remote-session-architecture.md](docs/2027-01-02-app-distribution-and-remote-session-architecture.md))
- `/internal-drive/`

## Critical Design Constraints

### 1. Per-user token reuse is deliberate

`backend/router.py` does not build a token for only one app. It packages all connections the user can access into one payload, then `backend/guacamole_service.py` reuses a cached auth token per portal user.

Reason: Guacamole stores auth in localStorage. If every launch creates a fresh token, opening a second tab trashes the first session. Do not "simplify" this away.

### 2. Cache invalidation is part of correctness

When app definitions or ACLs change, cached Guacamole sessions become stale. That is why `backend/admin_router.py` calls `guac_service.invalidate_all_sessions()` after app and ACL mutations. Keep that behavior.

### 3. External Guacamole URL is request-sensitive

Launch flow rebuilds the external Guacamole base URL from proxy headers when possible. This avoids redirecting users to the wrong host. Hardcoding localhost here is a rookie mistake.

### 4. File downloads depend on Nginx, not FastAPI streaming

`backend/file_router.py` returns `X-Accel-Redirect`, and `deploy/nginx/conf.d/portal.conf` serves `/internal-drive/` from `/drive/`. If you break that contract, downloads break.

### 5. Drive isolation is per user, labels are ASCII `Workspace` / `UserSpace`

The redirected drive path is `/drive/portal_u{user_id}` with fixed ASCII `client-name=Workspace` and `drive-name=UserSpace` (`P6`). Do not force `\\tsclient\*` as `remote_app_dir` for every app; Fluent and similar CAE software use local CWDs (e.g. `C:\Users\Public\Documents`) and map `U:` via host scripts (`EnableLinkedConnections=1` tradeoff documented in `PRINCIPLES.md`). Keep per-user isolation and Windows filename restrictions in place. Under a shared Windows account, security scope is explicitly **一般访问限制**, never multi-tenant hard isolation (`P5`).

### 6. `restricted_remoteapp` clipboard policy is Option B (`P7`)

`backend/router.py` respects per-app `disable_copy` / `disable_paste` flags in `restricted_remoteapp` mode (while still forcing browser upload/download, printing, and audio input off). Over plain HTTP, the popup injects a window-capture paste bridge with `writer.onack` and `normalize-clipboard=windows`.

### 7. Long-running simulation protection (`P1`–`P3`)

Standalone apps (`pool_id IS NULL`) default `orphan_idle_timeout_seconds=0` and `orphan_stale_timeout_seconds=0` in `config/config.json`, `deploy/docker-compose.yml`, and `portal_runtime_setting` (editable on `/portal/admin/pools` with immediate effect). Heartbeat runs in a Web Worker inside the launch popup.

## Important Tables

Portal-side tables you will touch most often:

- `remote_app`
- `remote_app_acl`
- `portal_user` (includes `auth_version` for JWT invalidation)
- `portal_runtime_setting` (live `orphan_idle_timeout_seconds` / `orphan_stale_timeout_seconds`)
- `token_cache`
- `active_session`
- `audit_log`
- `resource_pool`, `resource_pool_member`, `launch_queue`, `app_execution_node`, `app_execution_lease`

Seed dev users from init SQL:

- `admin / admin123`
- `test / test123`

## Config Rules

- `backend/database.py` loads `config/config.json` first, then overrides selected values from env vars.
- Do not remove env override behavior just because local defaults work on your machine.
- `GUACAMOLE_INTERNAL_URL` is backend-to-Guacamole.
- `GUACAMOLE_EXTERNAL_URL` is browser-facing fallback, but launch flow may replace it dynamically from the request host.

## Known Gotchas

- Guacamole brute-force protection must stay disabled in Docker deployment: `BAN_ENABLED=false`. Behind the reverse proxy, otherwise one container IP can lock out everyone.
- `disable-gfx: true` is intentional. It works around Guacamole RemoteApp refresh issues.
- Chinese paths in `X-Accel-Redirect` must be URL-encoded segment by segment because HTTP headers are Latin-1 only.
- Hiding the Guacamole side menu requires JavaScript enforcement, not just CSS.
- Build branding JARs with Python `zipfile`, not PowerShell `Compress-Archive`. The latter writes bad archive paths for Guacamole.
- Use `mysql --default-character-set=utf8mb4` for manual SQL imports, or you will produce garbage Chinese text.
- The root `docker-compose.yml` is older and incomplete for this portal. Prefer `deploy/docker-compose.yml`.

## Test Reality

Verified on 2027-01-02:

- `.\.venv\Scripts\python.exe -m pytest tests/ -q --tb=short` passes **246/246**.
- `npm --prefix portal_ui run typecheck`, `npm --prefix portal_ui test` (`49` files, `143` tests), and `npm --prefix portal_ui run build` (lazy-splits `ViewerView` + VTK.js).
- `node --test tests/test_backup_env_aliases.mjs tests/test_deploy_env_aliases.mjs tests/test_portal_dockerfile_build.mjs` covers the 3 active standalone Node deploy/Docker contract tests (`22/22`).
- `deploy/docker-compose.yml` requires `PORTAL_JWT_SECRET` explicitly (no hardcoded fallback); verified by `tests/test_deploy_env_aliases.mjs`.
- `scripts/verify_portal_schema.py` checks `portal_runtime_setting` alongside the rest of the required schema.

## Practical Agent Guidance

- Prefer editing existing files over adding layers. This repo is intentionally direct.
- Stick to FastAPI + Vue 3 (`portal_ui/`) + mysql-connector unless the user explicitly asks for a stack change. Do not add new features to legacy `frontend/index.html` or `frontend/admin.html` (`P8`).
- If you touch auth, keep JWT payload keys stable: `user_id`, `username`, `display_name`, `is_admin`, `auth_version`, `exp`.
- If you touch launch flow, preserve multi-tab behavior, Web Worker heartbeat, and `portal_ui`'s self-contained `sessionControl.ts` (do not re-introduce `/js/portal-session-control.js`).
- If you touch admin app/ACL/policy code, think about session cache invalidation (`invalidate_all_sessions()`) and `auth_version` bumps first.
- If you touch file APIs, preserve path traversal defenses and Windows reserved-name checks.
- If you touch deploy files, keep them BOM-free and do not re-add hardcoded secret fallbacks.
