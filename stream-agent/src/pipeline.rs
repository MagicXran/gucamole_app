#[cfg(test)]
use crate::capabilities::{TIER_GPU_HW_ZEROCOPY, TIER_GPU_RENDER_CPU_ENC};
use crate::capabilities::TIER_CPU_WARP_SOFT;

pub const MOTION_THRESHOLD: f32 = 0.02;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FrameDecision {
    /// 画面无变化时跳过转换与编码，采集和检测仍消耗 CPU
    SkipStillFrame,
    /// 原生分辨率正常编码
    EncodeNative { width: u32, height: u32, qp: u8 },
    /// 纯 CPU 档位高速旋转降采样编码 (0.7x)
    EncodeDownscaled {
        width: u32,
        height: u32,
        scale_percent: u8,
        qp: u8,
    },
    /// 大幅变化停止后请求原生分辨率精修帧 (QP=16)
    EncodeStillRefinement { width: u32, height: u32, qp: u8 },
}

#[cfg(test)]
#[derive(Debug, Clone)]
pub struct TierChangeEvent {
    pub from_tier: String,
    pub to_tier: String,
    pub reason: String,
    pub target_fps: u32,
}

/// 动静双态分辨率与编码器热切换控制器
pub struct AdaptiveStreamPipeline {
    pub active_tier: String,
    lock_resolution: bool,
    pub base_width: u32,
    pub base_height: u32,
    pub consecutive_heavy_frames: u32,
    pub in_motion_downscale: bool,
    pub stillness_ms_accumulated: u64,
    pub needs_refinement: bool,
}

impl AdaptiveStreamPipeline {
    pub fn new(initial_tier: &str, width: u32, height: u32, lock_resolution: bool) -> Self {
        Self {
            active_tier: initial_tier.to_string(),
            lock_resolution,
            base_width: width & !1,
            base_height: height & !1,
            consecutive_heavy_frames: 0,
            in_motion_downscale: false,
            stillness_ms_accumulated: 0,
            needs_refinement: false,
        }
    }

    /// 根据编码器故障推进降级状态，实际切换耗时由调用方测量
    #[cfg(test)]
    pub fn on_hw_encoder_fault(&mut self, reason: &str) -> Option<TierChangeEvent> {
        if self.active_tier == TIER_GPU_HW_ZEROCOPY {
            let prev = self.active_tier.clone();
            self.active_tier = TIER_GPU_RENDER_CPU_ENC.to_string();
            return Some(TierChangeEvent {
                from_tier: prev,
                to_tier: self.active_tier.clone(),
                reason: reason.to_string(),
                target_fps: 45,
            });
        }
        if self.active_tier == TIER_GPU_RENDER_CPU_ENC {
            let prev = self.active_tier.clone();
            self.active_tier = TIER_CPU_WARP_SOFT.to_string();
            return Some(TierChangeEvent {
                from_tier: prev,
                to_tier: self.active_tier.clone(),
                reason: reason.to_string(),
                target_fps: 30,
            });
        }
        None
    }

    /// Only sustained processing overruns justify sacrificing text and line detail.
    /// Measure the slower stage, since capture and encoding overlap.
    pub fn record_native_cost(&mut self, dirty: f32, stage_ms: f64, budget_ms: f64) {
        // Keep the requested capture cadence, but prefer native resolution while
        // the pipeline can still sustain 30 fps (or the lower application cap).
        if dirty > MOTION_THRESHOLD && stage_ms > budget_ms.max(1000.0 / 30.0) {
            self.consecutive_heavy_frames = self.consecutive_heavy_frames.saturating_add(1);
        } else {
            self.consecutive_heavy_frames = 0;
        }
    }

    // Even at native resolution a final P-frame may retain quantization errors.
    // Wait for the application's full-detail redraw before sending one QP16 IDR.
    pub fn request_refinement(&mut self) {
        self.needs_refinement = true;
        self.stillness_ms_accumulated = 0;
    }

    pub fn evaluate_frame(&mut self, dirty_area_ratio: f32, elapsed_ms: u64) -> FrameDecision {
        // A caret blink or status-bar update should not postpone HD recovery.
        if dirty_area_ratio <= MOTION_THRESHOLD {
            self.stillness_ms_accumulated = self.stillness_ms_accumulated.saturating_add(elapsed_ms);
            if self.stillness_ms_accumulated >= 100 {
                self.consecutive_heavy_frames = 0;
                if self.needs_refinement {
                    self.in_motion_downscale = false;
                    self.needs_refinement = false;
                    return FrameDecision::EncodeStillRefinement {
                        width: self.base_width,
                        height: self.base_height,
                        qp: 16,
                    };
                }
            }
            if dirty_area_ratio == 0.0 {
                return FrameDecision::SkipStillFrame;
            }
        } else {
            self.stillness_ms_accumulated = 0;
        }

        // Three slow captures can be a single ~100 ms scheduling hiccup.
        // Require at least six over-budget updates before reducing CAD detail.
        if !self.lock_resolution && self.active_tier == TIER_CPU_WARP_SOFT
            && (self.in_motion_downscale
                || (dirty_area_ratio > MOTION_THRESHOLD && self.consecutive_heavy_frames >= 6))
        {
            self.in_motion_downscale = true;
            self.needs_refinement = true;
            return FrameDecision::EncodeDownscaled {
                width: ((self.base_width * 7 / 10) & !1).max(2),
                height: ((self.base_height * 7 / 10) & !1).max(2),
                scale_percent: 70,
                qp: 26,
            };
        }

        FrameDecision::EncodeNative {
            width: self.base_width,
            height: self.base_height,
            qp: 20,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_cpu_dynamic_downscale_and_stillness_refinement() {
        let mut pipe = AdaptiveStreamPipeline::new(TIER_CPU_WARP_SOFT, 1920, 1080, false);
        // 静止帧跳过
        assert_eq!(pipe.evaluate_frame(0.0, 33), FrameDecision::SkipStillFrame);
        // Sustained motion alone, or an isolated slow keyframe, must stay sharp.
        for cost in [18., 19., 20., 40., 42., 39., 5., 35., 36., 40., 37., 39., 38.] {
            assert!(matches!(pipe.evaluate_frame(0.5, 33), FrameDecision::EncodeNative { .. }));
            pipe.record_native_cost(0.5, cost, 16.67);
        }
        assert_eq!(
            pipe.evaluate_frame(0.5, 33),
            FrameDecision::EncodeDownscaled {
                width: 1344,
                height: 756,
                scale_percent: 70,
                qp: 26,
            }
        );
        assert_eq!(pipe.evaluate_frame(0.0, 80), FrameDecision::SkipStillFrame);
        assert_eq!(
            pipe.evaluate_frame(0.005, 20),
            FrameDecision::EncodeStillRefinement {
                width: 1920,
                height: 1080,
                qp: 16,
            }
        );
    }

    #[test]
    fn locked_resolution_keeps_motion_detail_even_after_overruns_and_tier_changes() {
        let mut pipe = AdaptiveStreamPipeline::new(TIER_GPU_HW_ZEROCOPY, 1920, 1080, true);
        pipe.on_hw_encoder_fault("test");
        pipe.on_hw_encoder_fault("test");
        for _ in 0..120 {
            pipe.record_native_cost(0.5, 50., 16.67);
            assert_eq!(pipe.evaluate_frame(0.5, 50), FrameDecision::EncodeNative {
                width: 1920, height: 1080, qp: 20,
            });
        }
        assert!(!pipe.in_motion_downscale);
        // A narrow partial edge tile may be smaller than 0.01% of a 1080p window.
        assert!(matches!(pipe.evaluate_frame(0.00001, 16), FrameDecision::EncodeNative { .. }));
        pipe.request_refinement();
        assert_eq!(pipe.evaluate_frame(0., 100), FrameDecision::EncodeStillRefinement {
            width: 1920, height: 1080, qp: 16,
        });
        assert_eq!(pipe.evaluate_frame(0., 100), FrameDecision::SkipStillFrame);
    }

    #[test]
    fn native_release_waits_for_redraw_and_refines_once() {
        let mut pipe = AdaptiveStreamPipeline::new(TIER_CPU_WARP_SOFT, 1296, 838, false);
        pipe.evaluate_frame(0., 1000);
        pipe.request_refinement();
        assert_eq!(pipe.evaluate_frame(0., 50), FrameDecision::SkipStillFrame);
        pipe.request_refinement();
        assert!(matches!(pipe.evaluate_frame(0.15, 60), FrameDecision::EncodeNative { .. }));
        assert_eq!(pipe.evaluate_frame(0., 90), FrameDecision::SkipStillFrame);
        assert_eq!(pipe.evaluate_frame(0., 10), FrameDecision::EncodeStillRefinement {
            width: 1296, height: 838, qp: 16,
        });
        assert_eq!(pipe.evaluate_frame(0., 250), FrameDecision::SkipStillFrame);
    }

    #[test]
    fn test_mid_session_hw_encoder_hotswap() {
        let mut pipe = AdaptiveStreamPipeline::new(TIER_GPU_HW_ZEROCOPY, 1920, 1080, false);
        let ev = pipe
            .on_hw_encoder_fault("nvenc_concurrency_limit_reached")
            .unwrap();
        assert_eq!(ev.from_tier, TIER_GPU_HW_ZEROCOPY);
        assert_eq!(ev.to_tier, TIER_GPU_RENDER_CPU_ENC);
        assert_eq!(ev.target_fps, 45);
        assert_eq!(ev.reason, "nvenc_concurrency_limit_reached");
    }
}
