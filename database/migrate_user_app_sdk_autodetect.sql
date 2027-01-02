-- 迁移: 自研应用支持 SDK 自动识别与双态模型（sdk_mode / sdk_status / sdk_detection_source）
-- 幂等可重复执行；保留 integration_tier 字段以兼容现有查询与调度逻辑。

SET @db_name = DATABASE();

SET @sql_stmt = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'sdk_mode') = 0,
    "ALTER TABLE catalog_app ADD COLUMN sdk_mode VARCHAR(20) NOT NULL DEFAULT 'auto' COMMENT 'auto/disabled/enabled' AFTER integration_tier",
    "SELECT 1"
);
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql_stmt = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'sdk_status') = 0,
    "ALTER TABLE catalog_app ADD COLUMN sdk_status VARCHAR(20) NOT NULL DEFAULT 'l1_only' COMMENT 'l1_only/l2_detected/l2_verified' AFTER sdk_mode",
    "SELECT 1"
);
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @sql_stmt = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'sdk_detection_source') = 0,
    "ALTER TABLE catalog_app ADD COLUMN sdk_detection_source VARCHAR(32) NOT NULL DEFAULT 'none' COMMENT 'none/auto_inspect/manual/credentials/runtime' AFTER sdk_status",
    "SELECT 1"
);
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

UPDATE catalog_app
SET sdk_mode = 'enabled',
    sdk_status = 'l2_detected',
    sdk_detection_source = 'manual'
WHERE integration_tier = 'tier2_sdk'
  AND sdk_mode = 'auto'
  AND sdk_status = 'l1_only'
  AND business_category <> 'compute_tool';

UPDATE catalog_app
SET integration_tier = 'tier1_launch',
    sdk_mode = 'disabled',
    sdk_status = 'l1_only',
    sdk_detection_source = 'none'
WHERE business_category = 'compute_tool';
