-- 动态门户运行时配置表（支持在管理页面修改独立应用窗口保持时长，保存即生效）
CREATE TABLE IF NOT EXISTS portal_runtime_setting (
    setting_key   VARCHAR(64)  PRIMARY KEY,
    setting_value TEXT         NOT NULL,
    updated_by    VARCHAR(100) DEFAULT NULL,
    updated_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO portal_runtime_setting (setting_key, setting_value, updated_by)
VALUES
    ('orphan_idle_timeout_seconds', '0', 'migration'),
    ('orphan_stale_timeout_seconds', '0', 'migration');
