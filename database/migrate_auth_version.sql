/*!40101 SET NAMES utf8mb4 */;

-- JWT 失效版本字段：改密/禁用/权限变更后旧 token 立即失效
DELIMITER $$
DROP PROCEDURE IF EXISTS _migrate_add_auth_version$$
CREATE PROCEDURE _migrate_add_auth_version()
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'portal_user'
          AND COLUMN_NAME = 'auth_version'
    ) THEN
        ALTER TABLE portal_user
            ADD COLUMN auth_version INT NOT NULL DEFAULT 1 AFTER is_admin;
    END IF;
END$$
DELIMITER ;
CALL _migrate_add_auth_version();
DROP PROCEDURE IF EXISTS _migrate_add_auth_version;
