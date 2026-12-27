//! Direct `openh264-sys2` H.264 encoder wrapper unlocking true CABAC
//! (`iEntropyCodingModeFlag = 1`), `SM_FIXEDSLCNUM_SLICE` multi-thread slicing
//! with load balancing, and safe `wels_set_bitrate` ordering — none of which
//! are exposed by the high-level `openh264 0.9.10` builder API.

use openh264::encoder::Profile;
use openh264::formats::YUVSource;
use openh264::OpenH264API;
use openh264_sys2::{
    API, CAMERA_VIDEO_REAL_TIME, CONSTANT_ID, DEBLOCKING_IDC_0, DEBLOCKING_IDC_1, DEBLOCKING_IDC_2,
    ENCODER_OPTION_BITRATE, ENCODER_OPTION_MAX_BITRATE, ENCODER_OPTION_SVC_ENCODE_PARAM_EXT,
    ENCODER_OPTION_TRACE_LEVEL, ISVCEncoderVtbl, LOW_COMPLEXITY, PRO_BASELINE, PRO_HIGH, PRO_MAIN,
    RC_BITRATE_MODE, RC_OFF_MODE, SCREEN_CONTENT_REAL_TIME, SBitrateInfo, SEncParamExt,
    SFrameBSInfo, SM_FIXEDSLCNUM_SLICE, SM_SINGLE_SLICE, SM_SIZELIMITED_SLICE, SSourcePicture,
    WELS_LOG_QUIET, videoFormatI420, videoFrameTypeIDR, videoFrameTypeSkip,
};
use std::ffi::c_void;

#[derive(Clone, Copy, Debug)]
pub struct TunedConfig {
    pub max_fps: f32,
    pub profile: Profile,
    pub cabac: bool,
    pub fixed_slices: u32,
    pub max_slice_len: Option<u32>,
    pub num_threads: u16,
    pub min_qp: u8,
    pub max_qp: u8,
    pub target_bitrate_bps: Option<u32>,
    pub skip_frames: bool,
    pub screen_content: bool,
    pub deblocking_idc: i32,
}

pub fn screen_content_enabled(env_override: Option<&str>) -> bool {
    matches!(
        env_override.map(|s| s.trim().to_ascii_lowercase()).as_deref(),
        Some("screen" | "1" | "true" | "on")
    )
}

/// Disabling in-loop deblocking (`1`) saves ~16% encode time and keeps 1px CAD lines/text sharp
/// with identical bitrate (measured on 1080p Main CABAC 4s4t).
pub fn deblocking_idc_for_build(os_build: u32, env_override: Option<&str>) -> i32 {
    match env_override.map(str::trim) {
        Some("0") => DEBLOCKING_IDC_0,
        Some("1") => DEBLOCKING_IDC_1,
        Some("2") => DEBLOCKING_IDC_2,
        _ if os_build >= 20348 => DEBLOCKING_IDC_1,
        _ => DEBLOCKING_IDC_0,
    }
}

pub fn cabac_enabled(profile: Profile, env_override: Option<&str>) -> bool {
    if matches!(profile, Profile::Baseline | Profile::Extended) {
        return false;
    }
    !matches!(
        env_override.map(|s| s.trim().to_ascii_lowercase()).as_deref(),
        Some("0" | "false" | "off")
    )
}

#[cfg(test)]
pub fn fixed_slice_count(
    os_build: u32,
    parallel: bool,
    logical_cores: u32,
    env_override: Option<&str>,
) -> u32 {
    adaptive_fixed_slice_count(os_build, parallel, logical_cores, 1, env_override)
}

/// Scales OpenH264 slice count down from 4 to 2 when concurrent agent sessions would
/// otherwise oversubscribe host cores (measured on 12C E5-2640 v4: 3x 1080p hits the
/// same 166.0 FPS at 70.1%/73.8% CPU with 2 slices vs 80.2%/87.9% CPU with 4 slices).
pub fn adaptive_fixed_slice_count(
    os_build: u32,
    parallel: bool,
    logical_cores: u32,
    active_agents: u32,
    env_override: Option<&str>,
) -> u32 {
    if let Some(raw) = env_override.map(str::trim).filter(|s| !s.is_empty()) {
        if let Ok(n) = raw.parse::<u32>() {
            return if n <= 1 { 1 } else { n.clamp(2, 8) };
        }
    }
    if !parallel {
        return 1;
    }
    let agents = active_agents.max(1);
    if os_build >= 20348 && logical_cores >= 8 {
        if agents.saturating_mul(4) < logical_cores {
            4
        } else {
            2
        }
    } else if logical_cores >= 4 {
        2
    } else {
        1
    }
}

/// Safe bitrate update order copied from TailRemote (`wels_set_bitrate`):
/// raise max before target; lower target before max so `target <= max` holds at every step.
pub fn ordered_bitrate_updates(current_max: u32, target: u32, new_max: u32) -> [(bool, u32); 2] {
    let clamped_target = target.min(new_max);
    if new_max >= current_max {
        [(true, new_max), (false, clamped_target)]
    } else {
        [(false, clamped_target), (true, new_max)]
    }
}

pub struct TunedH264Encoder {
    api: OpenH264API,
    ptr: *mut *const ISVCEncoderVtbl,
    cfg: TunedConfig,
    dims: Option<(i32, i32)>,
    current_max_bps: u32,
    pending_idr: bool,
}

unsafe impl Send for TunedH264Encoder {}

impl TunedH264Encoder {
    pub fn new(cfg: TunedConfig) -> Result<Self, String> {
        let api = OpenH264API::from_source();
        let mut ptr: *mut *const ISVCEncoderVtbl = std::ptr::null_mut();
        let rc = unsafe { api.WelsCreateSVCEncoder(&mut ptr) };
        if rc != 0 || ptr.is_null() {
            return Err(format!("WelsCreateSVCEncoder failed: {rc}"));
        }
        let max_bps = cfg.target_bitrate_bps.unwrap_or(0);
        Ok(Self {
            api,
            ptr,
            cfg,
            dims: None,
            current_max_bps: max_bps,
            pending_idr: false,
        })
    }

    fn build_params(&self, width: i32, height: i32) -> Result<SEncParamExt, String> {
        let mut params = SEncParamExt::default();
        let rc = unsafe { ((**self.ptr).GetDefaultParams.ok_or("GetDefaultParams missing")?)(self.ptr, &mut params) };
        if rc != 0 {
            return Err(format!("GetDefaultParams failed: {rc}"));
        }
        let prof = match self.cfg.profile {
            Profile::Main => PRO_MAIN,
            Profile::High => PRO_HIGH,
            _ => PRO_BASELINE,
        };
        let cabac = i32::from(self.cfg.cabac && prof != PRO_BASELINE);

        params.iUsageType = if self.cfg.screen_content {
            SCREEN_CONTENT_REAL_TIME
        } else {
            CAMERA_VIDEO_REAL_TIME
        };
        params.iPicWidth = width;
        params.iPicHeight = height;
        params.fMaxFrameRate = self.cfg.max_fps.max(1.0);
        params.iComplexityMode = LOW_COMPLEXITY;
        params.eSpsPpsIdStrategy = CONSTANT_ID;
        params.iEntropyCodingModeFlag = cabac;
        params.bEnableFrameSkip = self.cfg.skip_frames;
        params.bEnableDenoise = false;
        params.bEnableBackgroundDetection = false;
        params.bEnableAdaptiveQuant = false;
        params.bEnableSceneChangeDetect = self.cfg.screen_content;
        params.bEnableLongTermReference = false;
        params.iLoopFilterDisableIdc = self.cfg.deblocking_idc.clamp(0, 2);
        params.iMinQp = i32::from(self.cfg.min_qp);
        params.iMaxQp = i32::from(self.cfg.max_qp.max(self.cfg.min_qp));
        params.iSpatialLayerNum = 1;
        params.iTemporalLayerNum = 1;
        params.iLtrMarkPeriod = 30;
        params.uiIntraPeriod = 0;

        if let Some(bps) = self.cfg.target_bitrate_bps.filter(|&v| v > 0) {
            let bps_i = bps.min(i32::MAX as u32) as i32;
            params.iRCMode = RC_BITRATE_MODE;
            params.iTargetBitrate = bps_i;
            params.iMaxBitrate = bps_i;
            params.sSpatialLayers[0].iSpatialBitrate = bps_i;
            params.sSpatialLayers[0].iMaxSpatialBitrate = bps_i;
        } else {
            params.iRCMode = RC_OFF_MODE;
        }

        params.sSpatialLayers[0].iVideoWidth = width;
        params.sSpatialLayers[0].iVideoHeight = height;
        params.sSpatialLayers[0].fFrameRate = params.fMaxFrameRate;
        params.sSpatialLayers[0].uiProfileIdc = prof;

        if let Some(max_len) = self.cfg.max_slice_len.filter(|&v| v >= 1024) {
            params.uiMaxNalSize = max_len;
            params.iMultipleThreadIdc = self.cfg.num_threads.max(1);
            params.bUseLoadBalancing = true;
            params.sSpatialLayers[0].sSliceArgument.uiSliceMode = SM_SIZELIMITED_SLICE;
            params.sSpatialLayers[0].sSliceArgument.uiSliceSizeConstraint = max_len;
        } else if self.cfg.fixed_slices >= 2 && (width * height) >= 960 * 540 {
            let s = self.cfg.fixed_slices.clamp(2, 8);
            params.iMultipleThreadIdc = self.cfg.num_threads.max(s as u16);
            params.bUseLoadBalancing = true;
            params.sSpatialLayers[0].sSliceArgument.uiSliceMode = SM_FIXEDSLCNUM_SLICE;
            params.sSpatialLayers[0].sSliceArgument.uiSliceNum = s;
        } else {
            params.iMultipleThreadIdc = 1;
            params.bUseLoadBalancing = false;
            params.sSpatialLayers[0].sSliceArgument.uiSliceMode = SM_SINGLE_SLICE;
            params.sSpatialLayers[0].sSliceArgument.uiSliceNum = 1;
        }
        Ok(params)
    }

    fn ensure_dims(&mut self, width: i32, height: i32) -> Result<(), String> {
        if self.dims == Some((width, height)) {
            return Ok(());
        }
        if width.max(height) > 3840 || width.min(height) > 2160 || width < 2 || height < 2 {
            return Err(format!("Encoder dimensions out of bounds: {width}x{height}"));
        }
        let mut params = self.build_params(width, height)?;
        unsafe {
            let vt = &**self.ptr;
            if self.dims.is_none() {
                let rc = (vt.InitializeExt.ok_or("InitializeExt missing")?)(self.ptr, &params);
                if rc != 0 {
                    return Err(format!("InitializeExt failed: {rc}"));
                }
                let mut lvl = WELS_LOG_QUIET;
                if let Some(set_opt) = vt.SetOption {
                    let _ = set_opt(self.ptr, ENCODER_OPTION_TRACE_LEVEL, (&mut lvl as *mut _) as *mut c_void);
                }
            } else {
                let rc = (vt.SetOption.ok_or("SetOption missing")?)(
                    self.ptr,
                    ENCODER_OPTION_SVC_ENCODE_PARAM_EXT,
                    (&mut params as *mut _) as *mut c_void,
                );
                if rc != 0 {
                    return Err(format!("SetOption(EXT) failed: {rc}"));
                }
                self.pending_idr = true;
            }
        }
        self.dims = Some((width, height));
        Ok(())
    }

    pub fn current_bitrate_bps(&self) -> u32 {
        self.current_max_bps
    }

    pub fn set_qp_range(&mut self, min_qp: u8, max_qp: u8) -> Result<(), String> {
        let clamped_min = min_qp.clamp(1, 51);
        let clamped_max = max_qp.max(clamped_min).clamp(1, 51);
        if self.cfg.min_qp == clamped_min && self.cfg.max_qp == clamped_max {
            return Ok(());
        }
        let prev_min = self.cfg.min_qp;
        let prev_max = self.cfg.max_qp;
        self.cfg.min_qp = clamped_min;
        self.cfg.max_qp = clamped_max;
        let Some((w, h)) = self.dims else {
            return Ok(());
        };
        let mut params = match self.build_params(w, h) {
            Ok(p) => p,
            Err(err) => {
                self.cfg.min_qp = prev_min;
                self.cfg.max_qp = prev_max;
                return Err(err);
            }
        };
        let rc = unsafe {
            let set_opt = (**self.ptr).SetOption.ok_or("SetOption missing")?;
            set_opt(
                self.ptr,
                ENCODER_OPTION_SVC_ENCODE_PARAM_EXT,
                (&mut params as *mut _) as *mut c_void,
            )
        };
        if rc != 0 {
            self.cfg.min_qp = prev_min;
            self.cfg.max_qp = prev_max;
            return Err(format!("SetOption(qp) failed: {rc}"));
        }
        Ok(())
    }

    pub fn set_dims_and_qp(
        &mut self,
        width: i32,
        height: i32,
        min_qp: u8,
        max_qp: u8,
        target_bitrate_bps: Option<u32>,
    ) -> Result<(), String> {
        if width.max(height) > 3840 || width.min(height) > 2160 || width < 2 || height < 2 {
            return Err(format!("Encoder dimensions out of bounds: {width}x{height}"));
        }
        let clamped_min = min_qp.clamp(1, 51);
        let clamped_max = max_qp.max(clamped_min).clamp(1, 51);
        let dims_changed = self.dims != Some((width, height));
        let prev = (self.cfg.min_qp, self.cfg.max_qp, self.cfg.target_bitrate_bps, self.current_max_bps);
        self.cfg.min_qp = clamped_min;
        self.cfg.max_qp = clamped_max;
        self.cfg.target_bitrate_bps = target_bitrate_bps;
        self.current_max_bps = target_bitrate_bps.unwrap_or(0);
        if self.dims.is_none() {
            return self.ensure_dims(width, height);
        }
        let mut params = match self.build_params(width, height) {
            Ok(p) => p,
            Err(err) => {
                (self.cfg.min_qp, self.cfg.max_qp, self.cfg.target_bitrate_bps, self.current_max_bps) = prev;
                return Err(err);
            }
        };
        let rc = unsafe {
            let set_opt = (**self.ptr).SetOption.ok_or("SetOption missing")?;
            set_opt(
                self.ptr,
                ENCODER_OPTION_SVC_ENCODE_PARAM_EXT,
                (&mut params as *mut _) as *mut c_void,
            )
        };
        if rc != 0 {
            (self.cfg.min_qp, self.cfg.max_qp, self.cfg.target_bitrate_bps, self.current_max_bps) = prev;
            return Err(format!("SetOption(dims+qp) failed: {rc}"));
        }
        self.dims = Some((width, height));
        if dims_changed {
            self.pending_idr = true;
        }
        Ok(())
    }

    pub fn force_intra_frame(&mut self) {
        self.pending_idr = true;
    }

    pub fn set_bitrate_bps(&mut self, target_bps: u32, max_bps: u32) -> Result<(), String> {
        if self.dims.is_none() {
            self.cfg.target_bitrate_bps = Some(target_bps);
            self.current_max_bps = max_bps;
            return Ok(());
        }
        let set_opt = unsafe { (**self.ptr).SetOption.ok_or("SetOption missing")? };
        for (is_max, value) in ordered_bitrate_updates(self.current_max_bps, target_bps, max_bps) {
            let mut info = SBitrateInfo {
                iLayer: 0,
                iBitrate: value.min(i32::MAX as u32) as i32,
            };
            let opt = if is_max { ENCODER_OPTION_MAX_BITRATE } else { ENCODER_OPTION_BITRATE };
            let rc = unsafe { set_opt(self.ptr, opt, (&mut info as *mut _) as *mut c_void) };
            if rc != 0 {
                return Err(format!("SetOption(bitrate max={is_max}) failed: {rc}"));
            }
        }
        self.current_max_bps = max_bps;
        self.cfg.target_bitrate_bps = Some(target_bps.min(max_bps));
        Ok(())
    }

    pub fn encode_at(&mut self, yuv: &impl YUVSource, ts_ms: u64) -> Result<(Vec<u8>, bool), String> {
        let (w, h) = yuv.dimensions();
        self.ensure_dims(w as i32, h as i32)?;
        let (sy, su, sv) = yuv.strides();
        let mut pic = SSourcePicture::default();
        pic.iPicWidth = w as i32;
        pic.iPicHeight = h as i32;
        pic.iColorFormat = videoFormatI420;
        pic.iStride = [sy as i32, su as i32, sv as i32, 0];
        pic.pData = [
            yuv.y().as_ptr() as *mut u8,
            yuv.u().as_ptr() as *mut u8,
            yuv.v().as_ptr() as *mut u8,
            std::ptr::null_mut(),
        ];
        pic.uiTimeStamp = ts_ms as i64;

        unsafe {
            let vt = &**self.ptr;
            if self.pending_idr {
                self.pending_idr = false;
                if let Some(force) = vt.ForceIntraFrame {
                    let _ = force(self.ptr, true);
                }
            }
            let mut info = SFrameBSInfo::default();
            let rc = (vt.EncodeFrame.ok_or("EncodeFrame missing")?)(self.ptr, &pic, &mut info);
            if rc != 0 {
                return Err(format!("EncodeFrame failed: {rc}"));
            }
            if info.eFrameType == videoFrameTypeSkip {
                return Ok((Vec::new(), false));
            }
            let is_idr = info.eFrameType == videoFrameTypeIDR;
            let mut total = 0usize;
            for l in 0..info.iLayerNum as usize {
                let layer = &info.sLayerInfo[l];
                for n in 0..layer.iNalCount as usize {
                    total += (*layer.pNalLengthInByte.add(n)) as usize;
                }
            }
            let mut out = Vec::with_capacity(total);
            for l in 0..info.iLayerNum as usize {
                let layer = &info.sLayerInfo[l];
                let mut offset = 0usize;
                for n in 0..layer.iNalCount as usize {
                    let sz = (*layer.pNalLengthInByte.add(n)) as usize;
                    out.extend_from_slice(std::slice::from_raw_parts(layer.pBsBuf.add(offset), sz));
                    offset += sz;
                }
            }
            Ok((out, is_idr))
        }
    }
}

impl Drop for TunedH264Encoder {
    fn drop(&mut self) {
        if !self.ptr.is_null() {
            unsafe {
                if let Some(uninit) = (**self.ptr).Uninitialize {
                    let _ = uninit(self.ptr);
                }
                self.api.WelsDestroySVCEncoder(self.ptr);
            }
            self.ptr = std::ptr::null_mut();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::capture::{CapturedFrame, ReusableYuvBuffer};
    use openh264::decoder::Decoder;

    #[test]
    #[ignore = "CPU encoder frontier sweep (1080p)"]
    fn bench_openh264_frontier_1080p() {
        use openh264_sys2::{
            CAMERA_VIDEO_REAL_TIME, DEBLOCKING_IDC_0, DEBLOCKING_IDC_1, DEBLOCKING_IDC_2,
            ENCODER_OPTION_TRACE_LEVEL, PRO_BASELINE, PRO_MAIN, RC_OFF_MODE,
            SCREEN_CONTENT_REAL_TIME, SM_FIXEDSLCNUM_SLICE, WELS_LOG_QUIET,
        };
        let (w, h) = (1920usize, 1080usize);
        let mut yuvs = Vec::with_capacity(45);
        for t in 0..45usize {
            let mut bgra = vec![244u8; w * h * 4];
            let cx = 1120isize + (((t as f64 * 0.14).sin() * 260.0) as isize);
            let cy = 540isize + (((t as f64 * 0.09).cos() * 140.0) as isize);
            for y in 0..h {
                let row = y * w * 4;
                let in_y = (y as isize) >= cy - 210 && (y as isize) < cy + 210;
                for x in 0..w {
                    let off = row + x * 4;
                    if x < 320 {
                        bgra[off] = 242; bgra[off + 1] = 235; bgra[off + 2] = 230;
                    } else if in_y && (x as isize) >= cx - 310 && (x as isize) < cx + 310 {
                        if ((x as isize - cx) + (y as isize - cy)).abs() < 4 {
                            bgra[off] = 255; bgra[off + 1] = 255; bgra[off + 2] = 245;
                        } else {
                            bgra[off] = 196; bgra[off + 1] = 118; bgra[off + 2] = 35;
                        }
                    } else if x % 64 == 0 || y % 64 == 0 {
                        bgra[off] = 210; bgra[off + 1] = 198; bgra[off + 2] = 190;
                    }
                    bgra[off + 3] = 255;
                }
            }
            let mut yuv = ReusableYuvBuffer::default();
            yuv.fill_from_bgra(&CapturedFrame { width: w, height: h, source_width: w, source_height: h, bgra });
            yuvs.push(yuv);
        }
        let api = OpenH264API::from_source();
        let cases = [
            ("cam_cabac_d0_4s4t_q28", CAMERA_VIDEO_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_0, 4u32, 4u16, 28i32),
            ("cam_cabac_d1_4s4t_q28", CAMERA_VIDEO_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_1, 4u32, 4u16, 28i32),
            ("cam_cabac_d2_4s4t_q28", CAMERA_VIDEO_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_2, 4u32, 4u16, 28i32),
            ("scr_cabac_d0_4s4t_q28", SCREEN_CONTENT_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_0, 4u32, 4u16, 28i32),
            ("scr_cabac_d1_4s4t_q28", SCREEN_CONTENT_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_1, 4u32, 4u16, 28i32),
            ("scr_cavlc_d1_4s4t_q28", SCREEN_CONTENT_REAL_TIME, PRO_BASELINE, 0, DEBLOCKING_IDC_1, 4u32, 4u16, 28i32),
            ("cam_cavlc_d1_4s4t_q28", CAMERA_VIDEO_REAL_TIME, PRO_BASELINE, 0, DEBLOCKING_IDC_1, 4u32, 4u16, 28i32),
            ("scr_cabac_d1_6s6t_q28", SCREEN_CONTENT_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_1, 6u32, 6u16, 28i32),
            ("scr_cabac_d1_8s8t_q28", SCREEN_CONTENT_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_1, 8u32, 8u16, 28i32),
            ("scr_cabac_d1_2s2t_q28", SCREEN_CONTENT_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_1, 2u32, 2u16, 28i32),
            ("scr_cabac_d1_4s4t_q30", SCREEN_CONTENT_REAL_TIME, PRO_MAIN, 1, DEBLOCKING_IDC_1, 4u32, 4u16, 30i32),
        ];
        for (name, usage, prof, cabac, deblock, slices, threads, qp) in cases {
            unsafe {
                let mut ptr: *mut *const ISVCEncoderVtbl = std::ptr::null_mut();
                assert_eq!(api.WelsCreateSVCEncoder(&mut ptr), 0);
                let vt = &**ptr;
                let mut p = SEncParamExt::default();
                assert_eq!((vt.GetDefaultParams.unwrap())(ptr, &mut p), 0);
                p.iUsageType = usage;
                p.iPicWidth = w as i32;
                p.iPicHeight = h as i32;
                p.fMaxFrameRate = 60.0;
                p.iComplexityMode = LOW_COMPLEXITY;
                p.eSpsPpsIdStrategy = CONSTANT_ID;
                p.iEntropyCodingModeFlag = cabac;
                p.bEnableFrameSkip = false;
                p.bEnableDenoise = false;
                p.bEnableBackgroundDetection = false;
                p.bEnableAdaptiveQuant = false;
                p.bEnableSceneChangeDetect = false;
                p.bEnableLongTermReference = false;
                p.iLoopFilterDisableIdc = deblock;
                p.iRCMode = RC_OFF_MODE;
                p.iMinQp = qp;
                p.iMaxQp = qp;
                p.iSpatialLayerNum = 1;
                p.iTemporalLayerNum = 1;
                p.iMultipleThreadIdc = threads;
                p.bUseLoadBalancing = true;
                p.sSpatialLayers[0].iVideoWidth = w as i32;
                p.sSpatialLayers[0].iVideoHeight = h as i32;
                p.sSpatialLayers[0].fFrameRate = 60.0;
                p.sSpatialLayers[0].uiProfileIdc = prof;
                p.sSpatialLayers[0].sSliceArgument.uiSliceMode = SM_FIXEDSLCNUM_SLICE;
                p.sSpatialLayers[0].sSliceArgument.uiSliceNum = slices;
                let rc = (vt.InitializeExt.unwrap())(ptr, &p);
                if rc != 0 {
                    println!("{name:<24} INIT_ERR={rc}");
                    api.WelsDestroySVCEncoder(ptr);
                    continue;
                }
                let mut lvl = WELS_LOG_QUIET;
                let _ = (vt.SetOption.unwrap())(ptr, ENCODER_OPTION_TRACE_LEVEL, (&mut lvl as *mut _) as *mut c_void);
                let mut ms = Vec::with_capacity(yuvs.len() - 1);
                let mut p_bytes = 0usize;
                for (i, yuv) in yuvs.iter().enumerate() {
                    let (sy, su, sv) = yuv.strides();
                    let mut pic = SSourcePicture::default();
                    pic.iPicWidth = w as i32; pic.iPicHeight = h as i32; pic.iColorFormat = videoFormatI420;
                    pic.iStride = [sy as i32, su as i32, sv as i32, 0];
                    pic.pData = [yuv.y().as_ptr() as *mut u8, yuv.u().as_ptr() as *mut u8, yuv.v().as_ptr() as *mut u8, std::ptr::null_mut()];
                    pic.uiTimeStamp = (i * 16) as i64;
                    let mut info = SFrameBSInfo::default();
                    let t0 = std::time::Instant::now();
                    assert_eq!((vt.EncodeFrame.unwrap())(ptr, &pic, &mut info), 0);
                    let dt = t0.elapsed().as_secs_f64() * 1000.0;
                    if i > 0 {
                        ms.push(dt);
                        for l in 0..info.iLayerNum as usize {
                            let layer = &info.sLayerInfo[l];
                            for n in 0..layer.iNalCount as usize {
                                p_bytes += (*layer.pNalLengthInByte.add(n)) as usize;
                            }
                        }
                    }
                }
                let _ = (vt.Uninitialize.unwrap())(ptr);
                api.WelsDestroySVCEncoder(ptr);
                ms.sort_by(|a, b| a.total_cmp(b));
                let med = ms[ms.len() / 2];
                let p95 = ms[(ms.len() * 95) / 100];
                let avg_b = p_bytes as f64 / ms.len() as f64;
                let mbps60 = avg_b * 8.0 * 60.0 / 1_000_000.0;
                println!("{name:<24} med={med:5.2}ms p95={p95:5.2}ms max_fps={:5.1} avg_B={avg_b:7.0} mbps@60={mbps60:5.2}", 1000.0 / med);
            }
        }
    }

    #[test]
    fn ordered_bitrate_updates_never_invert_target_and_max() {
        assert_eq!(ordered_bitrate_updates(2_000, 3_000, 4_000), [(true, 4_000), (false, 3_000)]);
        assert_eq!(ordered_bitrate_updates(4_000, 3_000, 2_000), [(false, 2_000), (true, 2_000)]);
    }

    #[test]
    fn cabac_and_fixed_slices_gates_match_verified_defaults() {
        assert!(!cabac_enabled(Profile::Baseline, Some("1")));
        assert!(cabac_enabled(Profile::Main, None));
        assert!(!cabac_enabled(Profile::Main, Some("0")));
        assert_eq!(fixed_slice_count(17763, true, 32, None), 2);
        assert_eq!(fixed_slice_count(20348, true, 12, None), 4);
        assert_eq!(adaptive_fixed_slice_count(20348, true, 12, 2, None), 4);
        assert_eq!(adaptive_fixed_slice_count(20348, true, 12, 3, None), 2);
        assert_eq!(adaptive_fixed_slice_count(20348, true, 24, 5, None), 4);
        assert_eq!(adaptive_fixed_slice_count(20348, true, 24, 6, None), 2);
        assert_eq!(adaptive_fixed_slice_count(20348, true, 12, 4, Some("4")), 4);
        assert_eq!(fixed_slice_count(20348, true, 12, Some("1")), 1);
        assert_eq!(fixed_slice_count(20348, false, 12, None), 1);
    }

    #[test]
    fn main_cabac_4s4t_decodes_cleanly_and_cuts_bitrate_vs_baseline_cavlc() {
        // 1280x720 crosses the 960x540 multi-slice threshold and mirrors real RemoteApp CAD frames.
        let (w, h) = (1280usize, 720usize);
        let mut yuvs = Vec::new();
        for t in 0..8usize {
            let mut bgra = vec![240u8; w * h * 4];
            for y in 0..h {
                for x in 0..w {
                    let off = (y * w + x) * 4;
                    if x >= 160 + t * 18 && x < 700 + t * 18 && y >= 120 && y < 520 {
                        bgra[off] = (70 + (x & 127)) as u8;
                        bgra[off + 1] = (120 + (y & 127)) as u8;
                        bgra[off + 2] = 190u8.wrapping_sub(((x + y) & 63) as u8);
                    } else if x % 48 == 0 || y % 48 == 0 {
                        bgra[off] = 210;
                        bgra[off + 1] = 214;
                        bgra[off + 2] = 220;
                    }
                    bgra[off + 3] = 255;
                }
            }
            let mut yuv = ReusableYuvBuffer::default();
            yuv.fill_from_bgra(&CapturedFrame { width: w, height: h, source_width: w, source_height: h, bgra });
            yuvs.push(yuv);
        }

        let run = |profile, cabac, slices, threads| {
            let mut enc = TunedH264Encoder::new(TunedConfig {
                max_fps: 30.0,
                profile,
                cabac,
                fixed_slices: slices,
                max_slice_len: None,
                num_threads: threads,
                min_qp: 28,
                max_qp: 28,
                target_bitrate_bps: None,
                skip_frames: false,
                screen_content: false,
                deblocking_idc: DEBLOCKING_IDC_1,
            }).unwrap();
            let mut dec = Decoder::new().unwrap();
            let mut p_bytes = 0usize;
            for (i, yuv) in yuvs.iter().enumerate() {
                let (bytes, is_idr) = enc.encode_at(yuv, (i * 33) as u64).unwrap();
                assert!(!bytes.is_empty());
                if i == 0 {
                    assert!(is_idr);
                } else {
                    p_bytes += bytes.len();
                }
                let img = dec.decode(&bytes).unwrap().expect("decoder must output picture");
                assert_eq!(img.dimensions(), (w, h));
            }
            p_bytes
        };

        let base_1s = run(Profile::Baseline, false, 1, 1);
        let cabac_1s = run(Profile::Main, true, 1, 1);
        let base_4s = run(Profile::Baseline, false, 4, 4);
        let cabac_4s = run(Profile::Main, true, 4, 4);
        assert!(
            cabac_1s < (base_1s * 85) / 100,
            "Expected Main+CABAC 1s ({cabac_1s}) to beat Baseline+CAVLC 1s ({base_1s}) by >=15%"
        );
        assert!(
            cabac_4s < (base_4s * 90) / 100,
            "Expected Main+CABAC 4s ({cabac_4s}) to beat Baseline+CAVLC 4s ({base_4s}) by >=10%"
        );
    }

    #[test]
    fn online_qp_and_dims_update_without_encoder_rebuild_decodes_cleanly() {
        let make_yuv = |w: usize, h: usize, t: usize| {
            let mut bgra = vec![235u8; w * h * 4];
            for y in 0..h {
                for x in 0..w {
                    let off = (y * w + x) * 4;
                    if x >= 80 + t * 14 && x < 420 + t * 14 && y >= 60 && y < 300 {
                        bgra[off] = 60;
                        bgra[off + 1] = 140;
                        bgra[off + 2] = 210;
                    } else if x % 32 == 0 || y % 32 == 0 {
                        bgra[off] = 195;
                        bgra[off + 1] = 200;
                        bgra[off + 2] = 205;
                    }
                    bgra[off + 3] = 255;
                }
            }
            let mut yuv = ReusableYuvBuffer::default();
            yuv.fill_from_bgra(&CapturedFrame { width: w, height: h, source_width: w, source_height: h, bgra });
            yuv
        };

        let mut enc = TunedH264Encoder::new(TunedConfig {
            max_fps: 60.0,
            profile: Profile::Baseline,
            cabac: false,
            fixed_slices: 2,
            max_slice_len: None,
            num_threads: 2,
            min_qp: 28,
            max_qp: 40,
            target_bitrate_bps: Some(3_000_000),
            skip_frames: false,
            screen_content: false,
            deblocking_idc: DEBLOCKING_IDC_1,
        }).unwrap();
        let mut dec = Decoder::new().unwrap();
        for (i, qp) in [28u8, 28, 16, 16, 28, 16].into_iter().enumerate() {
            if i > 0 {
                enc.set_qp_range(qp, qp.max(40)).unwrap();
            }
            let yuv = make_yuv(1280, 720, i);
            let (bytes, is_idr) = enc.encode_at(&yuv, (i * 16) as u64).unwrap();
            assert!(!bytes.is_empty());
            if i == 0 {
                assert!(is_idr);
            } else {
                assert!(!is_idr, "QP-only switch at frame {i} must not force an IDR");
            }
            let img = dec.decode(&bytes).unwrap().expect("decoded frame");
            assert_eq!(img.dimensions(), (1280, 720));
        }
        // Online resolution change via SetOption triggers a single IDR and resizes cleanly.
        enc.set_dims_and_qp(960, 540, 28, 40, Some(1_800_000)).unwrap();
        let yuv_small = make_yuv(960, 540, 7);
        let (bytes, is_idr) = enc.encode_at(&yuv_small, 128).unwrap();
        assert!(is_idr);
        let img = dec.decode(&bytes).unwrap().expect("decoded resized frame");
        assert_eq!(img.dimensions(), (960, 540));
    }
}
