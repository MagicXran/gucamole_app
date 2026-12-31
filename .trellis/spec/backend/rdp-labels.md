# RDP Label Contract

> Aligned with [PRINCIPLES.md](../../../PRINCIPLES.md) (`P6`) and latest code (`c8a6a8e`, `0654474`, `a086873`).

## Scenario: Stable ASCII user-space labels for all RemoteApp connections

### 1. Runtime Values

```text
client-name: Workspace
drive-name: UserSpace
drive-path: /drive/portal_u{user_id}
automatic remote-app-dir: "" (do not force UNC CWD; CAE apps use local CWDs such as C:\Users\Public\Documents)
native Windows label: Workspace 上的 UserSpace
```

### 2. Contracts

- `client-name` must be short ASCII. The fixed value is `Workspace`; empty values and the legacy Chinese value `用户空间` normalize to `Workspace` before JSON Auth generation.
- `drive-name` is fixed to ASCII `UserSpace` (legacy `用户空间` normalizes to `UserSpace` in `backend/router.py`). `deploy/docker-compose.yml` currently still builds `nercar-portal-guacd:1.6.0-user-space` (with the UTF-8 byte-length patch) for backwards compatibility; ASCII `UserSpace` works with both patched and unpatched guacd.
- `remote_app_dir` is no longer forced to `\\tsclient\*` for all apps, because Fluent and other CAE tools reject UNC CWDs or pollute the shared drive. Historical auto UNC values normalize to `""` unless explicitly set to `\\tsclient\UserSpace` or an app-specific local directory.
- On RDS hosts configured via `scripts/configure-rds-remoteapp-host.ps1 -EnableDriveMappingTask`, `U:` is mapped to `\\tsclient\UserSpace` with `EnableLinkedConnections=1` so elevated/custom-dialog CAE apps can browse it (tradeoff: mapped drives are shared across standard and elevated UAC tokens).
- The label and `U:` mapping are not authorization boundaries. Per-user storage isolation remains `/drive/portal_u{user_id}`.
- Changing either label requires recreating `portal-backend`, clearing `token_cache`, ending old Windows sessions, and validating a newly generated JSON Auth payload.

### 3. Required Tests

- Config and environment defaults produce `Workspace` plus `UserSpace`.
- Router normalization converts empty, unsafe Unicode, and legacy Chinese client/drive names to `Workspace` / `UserSpace` while preserving valid ASCII overrides and length limits (`31` / `64`).
- JSON Auth connection defaults contain `Workspace`, `UserSpace`, `disable-gfx=true`, `normalize-clipboard=windows` (when paste is allowed), and per-user `drive-path`.
- Compose and environment examples use the same defaults.
- A real new Windows session shows `Workspace 上的 UserSpace`, can browse `\\tsclient\UserSpace` (or mapped `U:\`), and does not expose another Portal user's directory.
