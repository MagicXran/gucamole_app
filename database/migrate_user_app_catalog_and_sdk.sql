-- 增量迁移：仿真 App 自定义上传目录、版本修订、SDK 凭证、一次性启动码、任务进度与平台版本时间线
-- 编码: UTF-8 无 BOM

/*!40101 SET NAMES utf8mb4 */;
/*!40101 SET CHARACTER_SET_CLIENT=utf8mb4 */;
/*!40101 SET CHARACTER_SET_RESULTS=utf8mb4 */;

SET @db_name = DATABASE();

-- 1. 扩展 catalog_app
SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'app_code') = 0,
    "ALTER TABLE catalog_app ADD COLUMN app_code VARCHAR(64) NOT NULL DEFAULT '' COMMENT '稳定短标识' AFTER app_key",
    "SELECT 'catalog_app.app_code already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'normalized_name') = 0,
    "ALTER TABLE catalog_app ADD COLUMN normalized_name VARCHAR(200) NOT NULL DEFAULT '' COMMENT '判重规范化名称' AFTER name",
    "SELECT 'catalog_app.normalized_name already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'business_category') = 0,
    "ALTER TABLE catalog_app ADD COLUMN business_category VARCHAR(40) NOT NULL DEFAULT 'simulation_app' COMMENT 'simulation_resource/simulation_app/compute_tool' AFTER app_kind",
    "SELECT 'catalog_app.business_category already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'runtime_kind') = 0,
    "ALTER TABLE catalog_app ADD COLUMN runtime_kind VARCHAR(40) NOT NULL DEFAULT 'static_h5' COMMENT 'static_h5/external_web/win_exe/linux_bin/remote_instance' AFTER business_category",
    "SELECT 'catalog_app.runtime_kind already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'integration_tier') = 0,
    "ALTER TABLE catalog_app ADD COLUMN integration_tier VARCHAR(20) NOT NULL DEFAULT 'tier1_launch' COMMENT 'tier1_launch/tier2_sdk' AFTER runtime_kind",
    "SELECT 'catalog_app.integration_tier already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'visibility') = 0,
    "ALTER TABLE catalog_app ADD COLUMN visibility VARCHAR(20) NOT NULL DEFAULT 'public' COMMENT 'private/department/public' AFTER integration_tier",
    "SELECT 'catalog_app.visibility already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'summary') = 0,
    "ALTER TABLE catalog_app ADD COLUMN summary VARCHAR(500) NOT NULL DEFAULT '' COMMENT '卡片简介' AFTER icon",
    "SELECT 'catalog_app.summary already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'published_version_id') = 0,
    "ALTER TABLE catalog_app ADD COLUMN published_version_id BIGINT DEFAULT NULL COMMENT '线上生效版本 ID' AFTER review_status",
    "SELECT 'catalog_app.published_version_id already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'editing_version_id') = 0,
    "ALTER TABLE catalog_app ADD COLUMN editing_version_id BIGINT DEFAULT NULL COMMENT '草稿或待审修订版本 ID' AFTER published_version_id",
    "SELECT 'catalog_app.editing_version_id already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'unpublished_by') = 0,
    "ALTER TABLE catalog_app ADD COLUMN unpublished_by VARCHAR(20) DEFAULT NULL COMMENT 'author/admin' AFTER editing_version_id",
    "SELECT 'catalog_app.unpublished_by already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'unpublished_reason') = 0,
    "ALTER TABLE catalog_app ADD COLUMN unpublished_reason VARCHAR(500) DEFAULT NULL COMMENT '下架原因' AFTER unpublished_by",
    "SELECT 'catalog_app.unpublished_reason already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT DATA_TYPE FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'icon') <> 'text',
    "ALTER TABLE catalog_app MODIFY COLUMN icon TEXT COLLATE utf8mb4_unicode_ci NULL COMMENT 'Lucide 图标名或净化 SVG'",
    "SELECT 'catalog_app.icon already text' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

UPDATE catalog_app
SET app_code = app_key
WHERE app_code = '';

UPDATE catalog_app
SET normalized_name = LOWER(TRIM(name))
WHERE normalized_name = '';

UPDATE catalog_app
SET business_category = 'simulation_resource',
    runtime_kind = 'remote_instance'
WHERE app_kind = 'simulation_runtime'
  AND (business_category = 'simulation_app' OR runtime_kind = 'static_h5');

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND INDEX_NAME = 'idx_catalog_app_code') = 0,
    "ALTER TABLE catalog_app ADD INDEX idx_catalog_app_code (app_code)",
    "SELECT 'idx_catalog_app_code already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND INDEX_NAME = 'idx_catalog_app_category_status') = 0,
    "ALTER TABLE catalog_app ADD INDEX idx_catalog_app_category_status (business_category, review_status, is_active)",
    "SELECT 'idx_catalog_app_category_status already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'catalog_app' AND INDEX_NAME = 'idx_catalog_app_normalized_name') = 0,
    "ALTER TABLE catalog_app ADD INDEX idx_catalog_app_normalized_name (normalized_name)",
    "SELECT 'idx_catalog_app_normalized_name already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 2. 新增 catalog_app_version
CREATE TABLE IF NOT EXISTS catalog_app_version (
    id                   BIGINT PRIMARY KEY AUTO_INCREMENT,
    app_id               BIGINT        NOT NULL,
    version              VARCHAR(64)   NOT NULL,
    review_status        VARCHAR(30)   NOT NULL DEFAULT 'draft' COMMENT 'draft/pending_review/rejected/approved/published/archived',
    package_rel_path     VARCHAR(1000) DEFAULT NULL,
    package_sha256       CHAR(64)      DEFAULT NULL,
    package_size_bytes   BIGINT        DEFAULT NULL,
    normalized_entry_url VARCHAR(1000) DEFAULT NULL,
    entry_file           VARCHAR(500)  DEFAULT NULL,
    form_config_json     JSON          DEFAULT NULL,
    manual_md            MEDIUMTEXT    DEFAULT NULL,
    submit_at            DATETIME      DEFAULT NULL,
    reviewed_by          BIGINT        DEFAULT NULL,
    reviewed_at          DATETIME      DEFAULT NULL,
    reject_reason        VARCHAR(1000) DEFAULT NULL,
    purge_pending        TINYINT(1)    NOT NULL DEFAULT 0,
    purged_at            DATETIME      DEFAULT NULL,
    created_at           DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_cav_app_status (app_id, review_status, id),
    INDEX idx_cav_sha256 (package_sha256),
    INDEX idx_cav_entry_url (normalized_entry_url(255)),
    INDEX idx_cav_purge_pending (purge_pending, purged_at),
    FOREIGN KEY (app_id) REFERENCES catalog_app(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. 新增 app_sdk_credential
CREATE TABLE IF NOT EXISTS app_sdk_credential (
    id                 BIGINT PRIMARY KEY AUTO_INCREMENT,
    app_id             BIGINT       NOT NULL,
    client_id          VARCHAR(64)  NOT NULL,
    secret_hash        CHAR(64)     NOT NULL,
    signing_secret_enc VARCHAR(500) NOT NULL DEFAULT '',
    status             VARCHAR(20)  NOT NULL DEFAULT 'active' COMMENT 'active/revoked',
    last_used_at       DATETIME     DEFAULT NULL,
    created_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_app_sdk_client_id (client_id),
    INDEX idx_app_sdk_cred_app (app_id, status),
    FOREIGN KEY (app_id) REFERENCES catalog_app(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. 新增一次性 launch_code 表（L2 第三方免登单次消费）
CREATE TABLE IF NOT EXISTS app_launch_code (
    code_hash   CHAR(64)     PRIMARY KEY,
    app_id      BIGINT       NOT NULL,
    user_id     BIGINT       NOT NULL,
    username    VARCHAR(64)  NOT NULL,
    department  VARCHAR(100) NOT NULL DEFAULT '',
    task_id     VARCHAR(64)  DEFAULT NULL,
    expires_at  DATETIME     NOT NULL,
    consumed_at DATETIME     DEFAULT NULL,
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_app_launch_code_expires (expires_at),
    INDEX idx_app_launch_code_app_user (app_id, user_id),
    FOREIGN KEY (app_id) REFERENCES catalog_app(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. 扩展 platform_task（L2 进度与阶段）
SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'platform_task' AND COLUMN_NAME = 'progress_percent') = 0,
    "ALTER TABLE platform_task ADD COLUMN progress_percent INT NOT NULL DEFAULT 0 COMMENT '0-100 任务进度' AFTER cancel_requested",
    "SELECT 'platform_task.progress_percent already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'platform_task' AND COLUMN_NAME = 'stage_label') = 0,
    "ALTER TABLE platform_task ADD COLUMN stage_label VARCHAR(200) NOT NULL DEFAULT '' COMMENT '当前计算阶段描述' AFTER progress_percent",
    "SELECT 'platform_task.stage_label already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 6. 扩展 sdk_version（平台版本演进时间线）
SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'sdk_version' AND COLUMN_NAME = 'change_tags_json') = 0,
    "ALTER TABLE sdk_version ADD COLUMN change_tags_json JSON DEFAULT NULL COMMENT '变更分类标签数组' AFTER release_notes",
    "SELECT 'sdk_version.change_tags_json already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

SET @sql = IF(
    (SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db_name AND TABLE_NAME = 'sdk_version' AND COLUMN_NAME = 'is_current_platform') = 0,
    "ALTER TABLE sdk_version ADD COLUMN is_current_platform TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否当前生产运行版本' AFTER change_tags_json",
    "SELECT 'sdk_version.is_current_platform already exists' AS info"
);
PREPARE stmt FROM @sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;

-- 7. 预置仿真 App 全局管控策略（即时生效）
INSERT IGNORE INTO portal_runtime_setting (setting_key, setting_value, updated_by)
VALUES
    ('app_disallow_duplicate_name', '1', 'init'),
    ('app_duplicate_name_scope', 'global', 'init'),
    ('app_disallow_duplicate_artifact', '1', 'init'),
    ('app_version_coexistence_mode', 'single_replace', 'init'),
    ('app_auto_purge_superseded_packages', '1', 'init'),
    ('app_private_h5_auto_publish', '0', 'init');

-- 8. 幂等预置平台 SDK 与仿真 App SDK 基础条目
INSERT INTO sdk_package (package_kind, name, summary, homepage_url, is_active, sort_order)
SELECT 'cloud_platform', '仿真云平台迭代日志与 SDK', '记录平台每次版本升级的能力演进、接口变更与客户端配套资产。', '', 1, 10
WHERE NOT EXISTS (
    SELECT 1 FROM sdk_package WHERE package_kind = 'cloud_platform'
);

INSERT INTO sdk_package (package_kind, name, summary, homepage_url, is_active, sort_order)
SELECT 'simulation_app', '仿真 App 接入 SDK', '面向 H5、第三方 B/S、Windows 可执行程序与 Linux 可执行程序的 L1/L2 标准接入包与模板。', '', 1, 10
WHERE NOT EXISTS (
    SELECT 1 FROM sdk_package WHERE package_kind = 'simulation_app'
);

INSERT INTO sdk_version (package_id, version, release_notes, change_tags_json, is_current_platform, released_at, is_active, sort_order)
SELECT p.id, '2.0.0', '建立仿真资源与仿真 App 分离架构，支持三卡片免 manifest 上传、七态审核上下架及 L1/L2 统一任务生命周期管控。', JSON_ARRAY('新增能力', 'SDK 协议', '架构升级'), 1, '2027-01-01 00:00:00', 1, 100
FROM sdk_package p
WHERE p.package_kind = 'cloud_platform'
  AND NOT EXISTS (
      SELECT 1 FROM sdk_version v WHERE v.package_id = p.id
  )
LIMIT 1;
