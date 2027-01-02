-- 迁移: 整体移除未使用的旧脚本 Worker 节点体系（worker_* 表、remote_app_script_profile 及相关外键列）
-- 幂等可重复执行；保留 platform_task / platform_task_log / platform_task_artifact（供 L2 SDK 与 Linux 批处理任务使用）及 app_execution_node 多机执行调度体系。

DELETE FROM app_binding WHERE binding_kind = 'worker_script';

-- 1. 移除 app_binding.worker_group_id 外键、索引与列
SET @fk_ab_wg = (
    SELECT CONSTRAINT_NAME
    FROM information_schema.KEY_COLUMN_USAGE
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'app_binding'
      AND COLUMN_NAME = 'worker_group_id'
      AND REFERENCED_TABLE_NAME IS NOT NULL
    LIMIT 1
);
SET @sql_stmt = IF(@fk_ab_wg IS NOT NULL, CONCAT('ALTER TABLE app_binding DROP FOREIGN KEY `', @fk_ab_wg, '`'), 'SELECT 1');
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @idx_ab_wg = (
    SELECT COUNT(*)
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'app_binding'
      AND INDEX_NAME = 'idx_app_binding_group_enabled'
);
SET @sql_stmt = IF(@idx_ab_wg > 0, 'ALTER TABLE app_binding DROP INDEX idx_app_binding_group_enabled', 'SELECT 1');
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @col_ab_wg = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'app_binding'
      AND COLUMN_NAME = 'worker_group_id'
);
SET @sql_stmt = IF(@col_ab_wg > 0, 'ALTER TABLE app_binding DROP COLUMN worker_group_id', 'SELECT 1');
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- 2. 移除 platform_task.worker_group_id 与 platform_task.worker_node_id 外键、索引与列
SET @fk_pt_wg = (
    SELECT CONSTRAINT_NAME
    FROM information_schema.KEY_COLUMN_USAGE
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'platform_task'
      AND COLUMN_NAME = 'worker_group_id'
      AND REFERENCED_TABLE_NAME IS NOT NULL
    LIMIT 1
);
SET @sql_stmt = IF(@fk_pt_wg IS NOT NULL, CONCAT('ALTER TABLE platform_task DROP FOREIGN KEY `', @fk_pt_wg, '`'), 'SELECT 1');
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @fk_pt_wn = (
    SELECT CONSTRAINT_NAME
    FROM information_schema.KEY_COLUMN_USAGE
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'platform_task'
      AND COLUMN_NAME = 'worker_node_id'
      AND REFERENCED_TABLE_NAME IS NOT NULL
    LIMIT 1
);
SET @sql_stmt = IF(@fk_pt_wn IS NOT NULL, CONCAT('ALTER TABLE platform_task DROP FOREIGN KEY `', @fk_pt_wn, '`'), 'SELECT 1');
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @idx_pt_wn = (
    SELECT COUNT(*)
    FROM information_schema.STATISTICS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'platform_task'
      AND INDEX_NAME = 'idx_platform_task_worker'
);
SET @sql_stmt = IF(@idx_pt_wn > 0, 'ALTER TABLE platform_task DROP INDEX idx_platform_task_worker', 'SELECT 1');
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @col_pt_wg = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'platform_task'
      AND COLUMN_NAME = 'worker_group_id'
);
SET @sql_stmt = IF(@col_pt_wg > 0, 'ALTER TABLE platform_task DROP COLUMN worker_group_id', 'SELECT 1');
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

SET @col_pt_wn = (
    SELECT COUNT(*)
    FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE()
      AND TABLE_NAME = 'platform_task'
      AND COLUMN_NAME = 'worker_node_id'
);
SET @sql_stmt = IF(@col_pt_wn > 0, 'ALTER TABLE platform_task DROP COLUMN worker_node_id', 'SELECT 1');
PREPARE stmt FROM @sql_stmt;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- 3. 删除旧 Worker 与脚本预设表
DROP TABLE IF EXISTS worker_auth_token;
DROP TABLE IF EXISTS worker_enrollment;
DROP TABLE IF EXISTS worker_node;
DROP TABLE IF EXISTS worker_group;
DROP TABLE IF EXISTS remote_app_script_profile;
