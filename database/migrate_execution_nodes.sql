-- 多机异构执行节点注册表、运行租约与自研 App 调度钉选迁移（幂等可重复执行）

CREATE TABLE IF NOT EXISTS app_execution_node (
    id                      BIGINT PRIMARY KEY AUTO_INCREMENT,
    node_key                VARCHAR(64)  NOT NULL COMMENT '稳定短标识，如 win-rds-01 / linux-portal-local',
    display_name            VARCHAR(128) NOT NULL COMMENT '节点展示名',
    os_type                 VARCHAR(16)  NOT NULL COMMENT 'windows / linux',
    arch                    VARCHAR(16)  NOT NULL DEFAULT 'x64' COMMENT 'x64 / arm64',
    host                    VARCHAR(255) NOT NULL COMMENT '目标主机地址',
    port                    INT          NOT NULL DEFAULT 3389 COMMENT 'RDP 或服务端口',
    protocol                VARCHAR(20)  NOT NULL DEFAULT 'rdp' COMMENT 'rdp / docker_local / docker_remote',
    rdp_template_app_id     BIGINT       DEFAULT NULL COMMENT '复用 remote_app 凭据与安全模板的 ID',
    runner_ready            TINYINT(1)   NOT NULL DEFAULT 0 COMMENT '是否已安装并验收执行宿主',
    capabilities_json       JSON         DEFAULT NULL COMMENT '能力标签列表',
    max_concurrent_sessions INT          NOT NULL DEFAULT 8 COMMENT '节点并发会话硬上限',
    weight                  INT          NOT NULL DEFAULT 100 COMMENT '调度权重（越高越优先）',
    status                  VARCHAR(20)  NOT NULL DEFAULT 'active' COMMENT 'active / draining / offline',
    notes                   VARCHAR(500) NOT NULL DEFAULT '' COMMENT '运维备注与资源护栏说明',
    last_health_status      VARCHAR(20)  NOT NULL DEFAULT 'unknown' COMMENT 'healthy / unreachable / unknown',
    last_health_message     VARCHAR(300) DEFAULT NULL,
    last_health_check_at    DATETIME     DEFAULT NULL,
    created_at              DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at              DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uk_exec_node_key (node_key),
    INDEX idx_exec_node_os_status (os_type, status, runner_ready)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS app_execution_lease (
    id              BIGINT PRIMARY KEY AUTO_INCREMENT,
    node_id         BIGINT       NOT NULL,
    app_id          BIGINT       NOT NULL,
    version         VARCHAR(64)  NOT NULL DEFAULT '',
    package_sha256  VARCHAR(64)  DEFAULT NULL,
    user_id         BIGINT       NOT NULL,
    task_id         VARCHAR(64)  DEFAULT NULL,
    container_name  VARCHAR(128) DEFAULT NULL,
    ui_mode         VARCHAR(32)  NOT NULL DEFAULT 'remoteapp',
    status          VARCHAR(20)  NOT NULL DEFAULT 'running' COMMENT 'running / released / failed',
    created_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    ended_at        DATETIME     DEFAULT NULL,
    INDEX idx_lease_node_status (node_id, status),
    INDEX idx_lease_app_status (app_id, status),
    INDEX idx_lease_warm_cache (node_id, app_id, package_sha256),
    INDEX idx_lease_task (task_id),
    FOREIGN KEY (node_id) REFERENCES app_execution_node(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

DROP PROCEDURE IF EXISTS _nercar_add_exec_node_cols;
DELIMITER //
CREATE PROCEDURE _nercar_add_exec_node_cols()
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'placement_mode'
    ) THEN
        ALTER TABLE catalog_app
            ADD COLUMN placement_mode VARCHAR(20) NOT NULL DEFAULT 'auto' COMMENT 'auto / pinned_node / label_match' AFTER visibility;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'target_node_id'
    ) THEN
        ALTER TABLE catalog_app
            ADD COLUMN target_node_id BIGINT DEFAULT NULL COMMENT '钉选目标执行节点 ID' AFTER placement_mode;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'catalog_app' AND COLUMN_NAME = 'required_capabilities_json'
    ) THEN
        ALTER TABLE catalog_app
            ADD COLUMN required_capabilities_json JSON DEFAULT NULL COMMENT '运行所需节点能力标签' AFTER target_node_id;
    END IF;
END //
DELIMITER ;
CALL _nercar_add_exec_node_cols();
DROP PROCEDURE IF EXISTS _nercar_add_exec_node_cols;

-- 从现有启用的 Windows RDP remote_app 自动补齐默认执行节点种子（不覆盖管理员已有改动）
INSERT IGNORE INTO app_execution_node (
    node_key, display_name, os_type, arch, host, port, protocol,
    rdp_template_app_id, runner_ready, capabilities_json,
    max_concurrent_sessions, weight, status, notes
)
SELECT
    CONCAT('win-rds-', LPAD(t.rn, 2, '0')) AS node_key,
    CONCAT('Windows RDS #', t.rn, ' (', t.hostname, ':', t.port, ')') AS display_name,
    'windows' AS os_type,
    'x64' AS arch,
    t.hostname AS host,
    t.port AS port,
    'rdp' AS protocol,
    t.template_app_id AS rdp_template_app_id,
    CASE WHEN t.rn = 1 THEN 1 ELSE 0 END AS runner_ready,
    JSON_ARRAY('win_exe') AS capabilities_json,
    CASE WHEN t.rn = 1 THEN 10 ELSE 8 END AS max_concurrent_sessions,
    CASE WHEN t.rn = 1 THEN 100 ELSE 80 END AS weight,
    'active' AS status,
    CASE
        WHEN t.rn = 1 THEN '默认主力 Windows RemoteApp 节点'
        ELSE '第二 Windows RemoteApp 节点，安装 PortalUserAppLauncher 后开启 runner_ready 即可参与调度'
    END AS notes
FROM (
    SELECT
        hostname,
        port,
        MIN(id) AS template_app_id,
        ROW_NUMBER() OVER (ORDER BY MIN(id) ASC) AS rn
    FROM remote_app
    WHERE is_active = 1 AND (protocol IS NULL OR LOWER(protocol) = 'rdp')
    GROUP BY hostname, port
) t;

-- 登记门户本机轻量 Linux 容器执行节点（硬限 2 并发 / 单容器 2C 2G / 临时目录落 /data）
INSERT IGNORE INTO app_execution_node (
    node_key, display_name, os_type, arch, host, port, protocol,
    rdp_template_app_id, runner_ready, capabilities_json,
    max_concurrent_sessions, weight, status, notes
)
VALUES (
    'linux-portal-local',
    'Linux 本机容器节点 (portal-host)',
    'linux',
    'x64',
    '127.0.0.1',
    0,
    'docker_local',
    NULL,
    0,
    JSON_ARRAY('linux_bin', 'gui_vnc', 'tui_ssh', 'headless_batch'),
    2,
    50,
    'active',
    '门户宿主轻量 Linux 容器节点（单容器硬限 2C/2G，最大并发 2，临时目录落 /data 防止撑爆根分区）'
);
