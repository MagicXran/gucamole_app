-- 迁移: 整体移除 VSCode 受控策略功能（vscode_control_profile 表与 remote_app.vscode_control_profile_id 列）
-- 幂等可重复执行；保留 restricted_remoteapp、controlled_launcher、admin_desktop 及现有商业/自研应用。

UPDATE remote_app
SET security_mode = 'restricted_remoteapp'
WHERE security_mode = 'restricted_vscode';

SET @fk_exists = (
    SELECT COUNT(*)
    FROM information_schema.TABLE_CONSTRAINTS
    WHERE CONSTRAINT_SCHEMA = DATABASE()
      AND TABLE_NAME = 'remote_app'
      AND CONSTRAINT_NAME = 'fk_remote_app_vscode_control_profile'
      AND CONSTRAINT_TYPE = 'FOREIGN KEY'
);
SET @sql_drop_fk = IF(
    @fk_exists > 0,
    'ALTER TABLE remote_app DROP FOREIGN KEY fk_remote_app_vscode_control_profile',
    'SELECT 1'
);
PREPARE stmt FROM @sql_drop_fk;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @col_exists = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'remote_app'
      AND COLUMN_NAME = 'vscode_control_profile_id'
);
SET @sql_drop_col = IF(
    @col_exists > 0,
    'ALTER TABLE remote_app DROP COLUMN vscode_control_profile_id',
    'SELECT 1'
);
PREPARE stmt FROM @sql_drop_col;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

DROP TABLE IF EXISTS vscode_control_profile;
