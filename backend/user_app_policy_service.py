"""仿真 App 全局管控策略服务（持久化于 portal_runtime_setting，保存即时生效）。"""

from __future__ import annotations

from typing import Any, Literal

DuplicateNameScope = Literal["global", "category"]
VersionCoexistenceMode = Literal["single_replace", "strict_overwrite", "multi_active"]

POLICY_KEY_DISALLOW_DUPLICATE_NAME = "app_disallow_duplicate_name"
POLICY_KEY_DUPLICATE_NAME_SCOPE = "app_duplicate_name_scope"
POLICY_KEY_DISALLOW_DUPLICATE_ARTIFACT = "app_disallow_duplicate_artifact"
POLICY_KEY_VERSION_COEXISTENCE_MODE = "app_version_coexistence_mode"
POLICY_KEY_AUTO_PURGE_SUPERSEDED = "app_auto_purge_superseded_packages"
POLICY_KEY_PRIVATE_H5_AUTO_PUBLISH = "app_private_h5_auto_publish"

ALL_POLICY_KEYS = (
    POLICY_KEY_DISALLOW_DUPLICATE_NAME,
    POLICY_KEY_DUPLICATE_NAME_SCOPE,
    POLICY_KEY_DISALLOW_DUPLICATE_ARTIFACT,
    POLICY_KEY_VERSION_COEXISTENCE_MODE,
    POLICY_KEY_AUTO_PURGE_SUPERSEDED,
    POLICY_KEY_PRIVATE_H5_AUTO_PUBLISH,
)

VALID_DUPLICATE_NAME_SCOPES = frozenset({"global", "category"})
VALID_VERSION_COEXISTENCE_MODES = frozenset({"single_replace", "strict_overwrite", "multi_active"})

DEFAULT_APP_POLICIES: dict[str, Any] = {
    "disallow_duplicate_name": True,
    "duplicate_name_scope": "global",
    "disallow_duplicate_artifact": True,
    "version_coexistence_mode": "single_replace",
    "auto_purge_superseded_packages": True,
    "private_h5_auto_publish": False,
}


def _parse_flag(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return default


def _format_flag(value: bool) -> str:
    return "1" if value else "0"


def _format_timestamp(value: Any) -> str | None:
    if value is None:
        return None
    return value.strftime("%Y-%m-%d %H:%M:%S") if hasattr(value, "strftime") else str(value)


class UserAppPolicyService:
    """读取、校验与更新仿真 App 防重与版本共存全局策略。"""

    def __init__(self, db: Any):
        self._db = db

    def get_policies(self) -> dict[str, Any]:
        result = dict(DEFAULT_APP_POLICIES)
        updated_by: str | None = None
        updated_at: str | None = None
        try:
            rows = self._db.execute_query(
                """
                /* app_policy:list_settings */
                SELECT setting_key, setting_value, updated_by, updated_at
                FROM portal_runtime_setting
                WHERE setting_key IN (
                    'app_disallow_duplicate_name',
                    'app_duplicate_name_scope',
                    'app_disallow_duplicate_artifact',
                    'app_version_coexistence_mode',
                    'app_auto_purge_superseded_packages',
                    'app_private_h5_auto_publish'
                )
                """
            ) or []
        except Exception:
            return {**result, "updated_by": None, "updated_at": None}

        latest_ts: str | None = None
        for row in rows:
            key = str(row.get("setting_key") or "")
            value = row.get("setting_value")
            if key == POLICY_KEY_DISALLOW_DUPLICATE_NAME:
                result["disallow_duplicate_name"] = _parse_flag(value, True)
            elif key == POLICY_KEY_DUPLICATE_NAME_SCOPE:
                candidate = str(value or "").strip().lower()
                if candidate in VALID_DUPLICATE_NAME_SCOPES:
                    result["duplicate_name_scope"] = candidate
            elif key == POLICY_KEY_DISALLOW_DUPLICATE_ARTIFACT:
                result["disallow_duplicate_artifact"] = _parse_flag(value, True)
            elif key == POLICY_KEY_VERSION_COEXISTENCE_MODE:
                candidate = str(value or "").strip().lower()
                if candidate in VALID_VERSION_COEXISTENCE_MODES:
                    result["version_coexistence_mode"] = candidate
            elif key == POLICY_KEY_AUTO_PURGE_SUPERSEDED:
                result["auto_purge_superseded_packages"] = _parse_flag(value, True)
            elif key == POLICY_KEY_PRIVATE_H5_AUTO_PUBLISH:
                result["private_h5_auto_publish"] = _parse_flag(value, False)

            ts = _format_timestamp(row.get("updated_at"))
            if ts and (latest_ts is None or ts > latest_ts):
                latest_ts = ts
                updated_at = ts
                updated_by = str(row.get("updated_by") or "") or None

        return {**result, "updated_by": updated_by, "updated_at": updated_at}

    @staticmethod
    def validate_policy_payload(payload: dict[str, Any]) -> dict[str, Any]:
        scope = str(payload.get("duplicate_name_scope") or "").strip().lower()
        if scope not in VALID_DUPLICATE_NAME_SCOPES:
            raise ValueError("duplicate_name_scope 必须是 global 或 category")
        coexistence = str(payload.get("version_coexistence_mode") or "").strip().lower()
        if coexistence not in VALID_VERSION_COEXISTENCE_MODES:
            raise ValueError("version_coexistence_mode 必须是 single_replace、strict_overwrite 或 multi_active")
        return {
            "disallow_duplicate_name": bool(payload.get("disallow_duplicate_name", True)),
            "duplicate_name_scope": scope,
            "disallow_duplicate_artifact": bool(payload.get("disallow_duplicate_artifact", True)),
            "version_coexistence_mode": coexistence,
            "auto_purge_superseded_packages": bool(payload.get("auto_purge_superseded_packages", True)),
            "private_h5_auto_publish": bool(payload.get("private_h5_auto_publish", False)),
        }

    def update_policies(self, payload: dict[str, Any], *, updated_by: str) -> dict[str, Any]:
        validated = self.validate_policy_payload(payload)
        db_pairs = (
            (POLICY_KEY_DISALLOW_DUPLICATE_NAME, _format_flag(validated["disallow_duplicate_name"])),
            (POLICY_KEY_DUPLICATE_NAME_SCOPE, validated["duplicate_name_scope"]),
            (POLICY_KEY_DISALLOW_DUPLICATE_ARTIFACT, _format_flag(validated["disallow_duplicate_artifact"])),
            (POLICY_KEY_VERSION_COEXISTENCE_MODE, validated["version_coexistence_mode"]),
            (POLICY_KEY_AUTO_PURGE_SUPERSEDED, _format_flag(validated["auto_purge_superseded_packages"])),
            (POLICY_KEY_PRIVATE_H5_AUTO_PUBLISH, _format_flag(validated["private_h5_auto_publish"])),
        )
        for key, value in db_pairs:
            self._db.execute_update(
                """
                INSERT INTO portal_runtime_setting (setting_key, setting_value, updated_by)
                VALUES (%(setting_key)s, %(setting_value)s, %(updated_by)s)
                ON DUPLICATE KEY UPDATE
                    setting_value = VALUES(setting_value),
                    updated_by = VALUES(updated_by),
                    updated_at = CURRENT_TIMESTAMP
                """,
                {
                    "setting_key": key,
                    "setting_value": value,
                    "updated_by": updated_by,
                },
            )
        return self.get_policies()
