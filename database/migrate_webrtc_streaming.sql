/*!40101 SET NAMES utf8mb4 */;

-- WebRTC 3D 仿真流化引擎与异构 GPU/CPU 调度增量迁移
-- 兼容现有 guacamole 应用，所有新增列均带安全默认值

ALTER TABLE remote_app
    ADD COLUMN stream_engine        VARCHAR(20)  NOT NULL DEFAULT 'guacamole'
        COMMENT 'guacamole/webrtc/auto' AFTER protocol,
    ADD COLUMN gpu_policy           VARCHAR(20)  NOT NULL DEFAULT 'preferred'
        COMMENT 'required/preferred/none' AFTER stream_engine,
    ADD COLUMN allow_guac_fallback  TINYINT(1)   NOT NULL DEFAULT 1
        COMMENT 'WebRTC 建连失败或 Agent 离线时自动回退 Guacamole' AFTER gpu_policy,
    ADD COLUMN stream_agent_id      VARCHAR(64)  DEFAULT NULL
        COMMENT '关联的流化节点 agent_id' AFTER allow_guac_fallback,
    ADD COLUMN max_fps              INT          NOT NULL DEFAULT 60
        COMMENT '目标最大帧率 (GPU 默认 60, CPU 节点自动钳制为 30)' AFTER stream_agent_id,
    ADD COLUMN color_sampling       VARCHAR(16)  NOT NULL DEFAULT 'auto'
        COMMENT 'auto/yuv444/yuv420' AFTER max_fps;

ALTER TABLE active_session
    ADD COLUMN active_engine        VARCHAR(20)  NOT NULL DEFAULT 'guacamole'
        COMMENT 'guacamole/webrtc' AFTER queue_id,
    ADD COLUMN active_tier          VARCHAR(30)  DEFAULT NULL
        COMMENT 'GPU_HW_ZEROCOPY/GPU_RENDER_CPU_ENC/CPU_WARP_SOFT/GUACAMOLE_RDP_FALLBACK' AFTER active_engine;
