-- 增量迁移：资源预约支持日/周/月时间区间视图、软件池关联与跨用户排班查询
-- 编码: UTF-8 无 BOM

SET @db_name = DATABASE();

SET @has_start_at = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db_name
      AND TABLE_NAME = 'booking_register'
      AND COLUMN_NAME = 'start_at'
);
SET @sql = IF(
    @has_start_at = 0,
    "ALTER TABLE booking_register ADD COLUMN start_at DATETIME DEFAULT NULL COMMENT '预约开始时间' AFTER scheduled_for",
    "SELECT 'booking_register.start_at already exists' AS info"
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @has_end_at = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db_name
      AND TABLE_NAME = 'booking_register'
      AND COLUMN_NAME = 'end_at'
);
SET @sql = IF(
    @has_end_at = 0,
    "ALTER TABLE booking_register ADD COLUMN end_at DATETIME DEFAULT NULL COMMENT '预约结束时间' AFTER start_at",
    "SELECT 'booking_register.end_at already exists' AS info"
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @has_pool_id = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db_name
      AND TABLE_NAME = 'booking_register'
      AND COLUMN_NAME = 'pool_id'
);
SET @sql = IF(
    @has_pool_id = 0,
    "ALTER TABLE booking_register ADD COLUMN pool_id BIGINT DEFAULT NULL COMMENT '关联资源池 ID' AFTER app_name",
    "SELECT 'booking_register.pool_id already exists' AS info"
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @has_app_id = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = @db_name
      AND TABLE_NAME = 'booking_register'
      AND COLUMN_NAME = 'app_id'
);
SET @sql = IF(
    @has_app_id = 0,
    "ALTER TABLE booking_register ADD COLUMN app_id BIGINT DEFAULT NULL COMMENT '关联应用 ID' AFTER pool_id",
    "SELECT 'booking_register.app_id already exists' AS info"
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

UPDATE booking_register
SET start_at = scheduled_for
WHERE start_at IS NULL;

UPDATE booking_register
SET end_at = DATE_ADD(COALESCE(start_at, scheduled_for), INTERVAL 2 HOUR)
WHERE end_at IS NULL;

SET @has_window_idx = (
    SELECT COUNT(*)
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = @db_name
      AND TABLE_NAME = 'booking_register'
      AND INDEX_NAME = 'idx_booking_window'
);
SET @sql = IF(
    @has_window_idx = 0,
    "ALTER TABLE booking_register ADD INDEX idx_booking_window (status, start_at, end_at)",
    "SELECT 'idx_booking_window already exists' AS info"
);
PREPARE stmt FROM @sql;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
