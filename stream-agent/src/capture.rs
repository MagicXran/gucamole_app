use openh264::formats::{BgraSliceU8, YUVBuffer, YUVSource};

pub struct CapturedFrame {
    pub width: usize,
    pub height: usize,
    pub bgra: Vec<u8>,
    pub source_width: usize,
    pub source_height: usize,
}

/// Zero-allocation reusable I420 planar buffer with parallel integer BT.601 BGRA->I420 conversion.
#[derive(Default)]
pub struct ReusableYuvBuffer {
    width: usize,
    height: usize,
    y: Vec<u8>,
    u: Vec<u8>,
    v: Vec<u8>,
}

impl ReusableYuvBuffer {
    pub fn fill_from_bgra(&mut self, frame: &CapturedFrame) {
        let w = (frame.width & !1).max(2);
        let h = (frame.height & !1).max(2);
        let y_len = w * h;
        let uv_len = (w / 2) * (h / 2);
        if self.width != w || self.height != h {
            self.width = w;
            self.height = h;
            self.y.resize(y_len, 16);
            self.u.resize(uv_len, 128);
            self.v.resize(uv_len, 128);
        }
        let src = &frame.bgra;
        let src_stride = frame.width * 4;
        let half_w = w / 2;
        let half_h = h / 2;

        #[inline(always)]
        fn convert_pair_scalar(
            s0: &[u8],
            s1: &[u8],
            x2: usize,
            y0_row: &mut [u8],
            y1_row: &mut [u8],
            u_row: &mut [u8],
            v_row: &mut [u8],
        ) {
            let x = x2 * 2;
            let o0 = x * 4;
            let b00 = s0[o0] as i32;
            let g00 = s0[o0 + 1] as i32;
            let r00 = s0[o0 + 2] as i32;
            let b01 = s0[o0 + 4] as i32;
            let g01 = s0[o0 + 5] as i32;
            let r01 = s0[o0 + 6] as i32;
            let b10 = s1[o0] as i32;
            let g10 = s1[o0 + 1] as i32;
            let r10 = s1[o0 + 2] as i32;
            let b11 = s1[o0 + 4] as i32;
            let g11 = s1[o0 + 5] as i32;
            let r11 = s1[o0 + 6] as i32;

            y0_row[x] = (((66 * r00 + 129 * g00 + 25 * b00 + 128) >> 8) + 16) as u8;
            y0_row[x + 1] = (((66 * r01 + 129 * g01 + 25 * b01 + 128) >> 8) + 16) as u8;
            y1_row[x] = (((66 * r10 + 129 * g10 + 25 * b10 + 128) >> 8) + 16) as u8;
            y1_row[x + 1] = (((66 * r11 + 129 * g11 + 25 * b11 + 128) >> 8) + 16) as u8;

            let r = (r00 + r01 + r10 + r11 + 2) >> 2;
            let g = (g00 + g01 + g10 + g11 + 2) >> 2;
            let b = (b00 + b01 + b10 + b11 + 2) >> 2;
            u_row[x2] = (((-38 * r - 74 * g + 112 * b + 128) >> 8) + 128) as u8;
            v_row[x2] = (((112 * r - 94 * g - 18 * b + 128) >> 8) + 128) as u8;
        }

        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        #[target_feature(enable = "avx2")]
        unsafe fn convert_row_pair_avx2(
            s0: &[u8],
            s1: &[u8],
            half_w: usize,
            y0_row: &mut [u8],
            y1_row: &mut [u8],
            u_row: &mut [u8],
            v_row: &mut [u8],
        ) {
            #[cfg(target_arch = "x86")]
            use std::arch::x86::*;
            #[cfg(target_arch = "x86_64")]
            use std::arch::x86_64::*;

            let mask_ff = _mm256_set1_epi32(0xff);
            let c66 = _mm256_set1_epi32(66);
            let c129 = _mm256_set1_epi32(129);
            let c25 = _mm256_set1_epi32(25);
            let cm38 = _mm256_set1_epi32(-38);
            let cm74 = _mm256_set1_epi32(-74);
            let c112 = _mm256_set1_epi32(112);
            let cm94 = _mm256_set1_epi32(-94);
            let cm18 = _mm256_set1_epi32(-18);
            let c128 = _mm256_set1_epi32(128);
            let c16 = _mm256_set1_epi32(16);
            let c2 = _mm256_set1_epi32(2);
            let pair_even = _mm256_setr_epi32(0, 2, 4, 6, 1, 3, 5, 7);

            let mut x2 = 0usize;
            while x2 + 4 <= half_w {
                let x = x2 * 2;
                let off = x * 4;
                let p0 = _mm256_loadu_si256(s0.as_ptr().add(off) as *const __m256i);
                let p1 = _mm256_loadu_si256(s1.as_ptr().add(off) as *const __m256i);

                let b0 = _mm256_and_si256(p0, mask_ff);
                let g0 = _mm256_and_si256(_mm256_srli_epi32(p0, 8), mask_ff);
                let r0 = _mm256_and_si256(_mm256_srli_epi32(p0, 16), mask_ff);

                let b1 = _mm256_and_si256(p1, mask_ff);
                let g1 = _mm256_and_si256(_mm256_srli_epi32(p1, 8), mask_ff);
                let r1 = _mm256_and_si256(_mm256_srli_epi32(p1, 16), mask_ff);

                let y0_i32 = _mm256_add_epi32(
                    _mm256_srli_epi32(
                        _mm256_add_epi32(
                            _mm256_add_epi32(_mm256_mullo_epi32(r0, c66), _mm256_mullo_epi32(g0, c129)),
                            _mm256_add_epi32(_mm256_mullo_epi32(b0, c25), c128),
                        ),
                        8,
                    ),
                    c16,
                );
                let y1_i32 = _mm256_add_epi32(
                    _mm256_srli_epi32(
                        _mm256_add_epi32(
                            _mm256_add_epi32(_mm256_mullo_epi32(r1, c66), _mm256_mullo_epi32(g1, c129)),
                            _mm256_add_epi32(_mm256_mullo_epi32(b1, c25), c128),
                        ),
                        8,
                    ),
                    c16,
                );

                // Split [0..4] and [4..8] directly so packus_epi32 yields [0,1,2,3,4,5,6,7] in exact order.
                let y0_u16 = _mm_packus_epi32(
                    _mm256_castsi256_si128(y0_i32),
                    _mm256_extracti128_si256(y0_i32, 1),
                );
                let y0_u8 = _mm_packus_epi16(y0_u16, _mm_setzero_si128());
                std::ptr::copy_nonoverlapping(
                    &y0_u8 as *const __m128i as *const u8,
                    y0_row.as_mut_ptr().add(x),
                    8,
                );
                let y1_u16 = _mm_packus_epi32(
                    _mm256_castsi256_si128(y1_i32),
                    _mm256_extracti128_si256(y1_i32, 1),
                );
                let y1_u8 = _mm_packus_epi16(y1_u16, _mm_setzero_si128());
                std::ptr::copy_nonoverlapping(
                    &y1_u8 as *const __m128i as *const u8,
                    y1_row.as_mut_ptr().add(x),
                    8,
                );

                // Wait: _mm256_permutevar8x32_epi32(v, [0,2,4,6,1,3,5,7]) puts even lanes in low 128, odd in high 128.
                let r_sum = _mm256_add_epi32(r0, r1);
                let g_sum = _mm256_add_epi32(g0, g1);
                let b_sum = _mm256_add_epi32(b0, b1);

                let rs = _mm256_permutevar8x32_epi32(r_sum, pair_even);
                let gs = _mm256_permutevar8x32_epi32(g_sum, pair_even);
                let bs = _mm256_permutevar8x32_epi32(b_sum, pair_even);

                let r_avg = _mm_srli_epi32(
                    _mm_add_epi32(_mm_add_epi32(_mm256_castsi256_si128(rs), _mm256_extracti128_si256(rs, 1)), _mm256_castsi256_si128(c2)),
                    2,
                );
                let g_avg = _mm_srli_epi32(
                    _mm_add_epi32(_mm_add_epi32(_mm256_castsi256_si128(gs), _mm256_extracti128_si256(gs, 1)), _mm256_castsi256_si128(c2)),
                    2,
                );
                let b_avg = _mm_srli_epi32(
                    _mm_add_epi32(_mm_add_epi32(_mm256_castsi256_si128(bs), _mm256_extracti128_si256(bs, 1)), _mm256_castsi256_si128(c2)),
                    2,
                );

                let u_i32 = _mm_add_epi32(
                    _mm_srai_epi32(
                        _mm_add_epi32(
                            _mm_add_epi32(
                                _mm_mullo_epi32(r_avg, _mm256_castsi256_si128(cm38)),
                                _mm_mullo_epi32(g_avg, _mm256_castsi256_si128(cm74)),
                            ),
                            _mm_add_epi32(
                                _mm_mullo_epi32(b_avg, _mm256_castsi256_si128(c112)),
                                _mm256_castsi256_si128(c128),
                            ),
                        ),
                        8,
                    ),
                    _mm256_castsi256_si128(c128),
                );
                let v_i32 = _mm_add_epi32(
                    _mm_srai_epi32(
                        _mm_add_epi32(
                            _mm_add_epi32(
                                _mm_mullo_epi32(r_avg, _mm256_castsi256_si128(c112)),
                                _mm_mullo_epi32(g_avg, _mm256_castsi256_si128(cm94)),
                            ),
                            _mm_add_epi32(
                                _mm_mullo_epi32(b_avg, _mm256_castsi256_si128(cm18)),
                                _mm256_castsi256_si128(c128),
                            ),
                        ),
                        8,
                    ),
                    _mm256_castsi256_si128(c128),
                );

                let u_u16 = _mm_packus_epi32(u_i32, _mm_setzero_si128());
                let u_u8 = _mm_packus_epi16(u_u16, _mm_setzero_si128());
                let v_u16 = _mm_packus_epi32(v_i32, _mm_setzero_si128());
                let v_u8 = _mm_packus_epi16(v_u16, _mm_setzero_si128());
                std::ptr::copy_nonoverlapping(
                    &u_u8 as *const __m128i as *const u8,
                    u_row.as_mut_ptr().add(x2),
                    4,
                );
                std::ptr::copy_nonoverlapping(
                    &v_u8 as *const __m128i as *const u8,
                    v_row.as_mut_ptr().add(x2),
                    4,
                );

                x2 += 4;
            }
            while x2 < half_w {
                convert_pair_scalar(s0, s1, x2, y0_row, y1_row, u_row, v_row);
                x2 += 1;
            }
        }

        let use_avx2 = {
            static AVX2_ENABLED: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
            *AVX2_ENABLED.get_or_init(|| {
                #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
                {
                    std::env::var("PORTAL_STREAM_YUV_SIMD").as_deref() != Ok("scalar")
                        && std::arch::is_x86_feature_detected!("avx2")
                }
                #[cfg(not(any(target_arch = "x86", target_arch = "x86_64")))]
                {
                    false
                }
            })
        };

        #[inline(always)]
        fn convert_band(
            src: &[u8],
            src_stride: usize,
            w: usize,
            half_w: usize,
            start_pair: usize,
            pair_count: usize,
            y_out: &mut [u8],
            u_out: &mut [u8],
            v_out: &mut [u8],
            use_avx2: bool,
        ) {
            for p in 0..pair_count {
                let row0_idx = (start_pair + p) * 2;
                let s0_base = row0_idx * src_stride;
                let s1_base = s0_base + src_stride;
                let y0_base = p * 2 * w;
                let uv_base = p * half_w;
                let s0 = &src[s0_base..s0_base + w * 4];
                let s1 = &src[s1_base..s1_base + w * 4];
                let (y0_row, y1_row) = y_out[y0_base..y0_base + 2 * w].split_at_mut(w);
                let u_row = &mut u_out[uv_base..uv_base + half_w];
                let v_row = &mut v_out[uv_base..uv_base + half_w];
                #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
                if use_avx2 {
                    unsafe {
                        convert_row_pair_avx2(s0, s1, half_w, y0_row, y1_row, u_row, v_row);
                    }
                    continue;
                }
                let _ = use_avx2;
                for x2 in 0..half_w {
                    convert_pair_scalar(s0, s1, x2, y0_row, y1_row, u_row, v_row);
                }
            }
        }

        // Measured on Xeon E5-2640 v4 (1080p): AVX2 1t (2.263 ms) beats scalar 4t (4.610 ms)
        // by 2.04x while saving 3 cores for Mesa/OpenH264; AVX2 4t only saves 0.35 ms more.
        let requested_threads = {
            static YUV_THREADS: std::sync::OnceLock<usize> = std::sync::OnceLock::new();
            *YUV_THREADS.get_or_init(|| {
                let default_threads = if use_avx2 { 1 } else { 4 };
                std::env::var("PORTAL_STREAM_YUV_THREADS")
                    .ok()
                    .and_then(|v| v.parse::<usize>().ok())
                    .filter(|&n| n >= 1)
                    .unwrap_or(default_threads)
            })
        };

        if w * h >= 640 * 360 && requested_threads > 1 {
            let stripes = requested_threads.min(half_h).max(1);
            let pairs_per_stripe = (half_h + stripes - 1) / stripes;
            std::thread::scope(|scope| {
                let mut y_rem = self.y.as_mut_slice();
                let mut u_rem = self.u.as_mut_slice();
                let mut v_rem = self.v.as_mut_slice();
                let mut start_pair = 0usize;
                while start_pair < half_h {
                    let count = pairs_per_stripe.min(half_h - start_pair);
                    let (y_chunk, y_next) = y_rem.split_at_mut(count * 2 * w);
                    let (u_chunk, u_next) = u_rem.split_at_mut(count * half_w);
                    let (v_chunk, v_next) = v_rem.split_at_mut(count * half_w);
                    y_rem = y_next;
                    u_rem = u_next;
                    v_rem = v_next;
                    let sp = start_pair;
                    scope.spawn(move || {
                        convert_band(src, src_stride, w, half_w, sp, count, y_chunk, u_chunk, v_chunk, use_avx2);
                    });
                    start_pair += count;
                }
            });
        } else {
            convert_band(src, src_stride, w, half_w, 0, half_h, &mut self.y, &mut self.u, &mut self.v, use_avx2);
        }
    }
}

impl YUVSource for ReusableYuvBuffer {
    fn dimensions(&self) -> (usize, usize) {
        (self.width, self.height)
    }

    fn strides(&self) -> (usize, usize, usize) {
        (self.width, self.width / 2, self.width / 2)
    }

    fn y(&self) -> &[u8] {
        &self.y
    }

    fn u(&self) -> &[u8] {
        &self.u
    }

    fn v(&self) -> &[u8] {
        &self.v
    }
}

/// 将 BGRA 帧转换为 OpenH264 所需的 I420 YUVBuffer（自动对齐偶宽高）
#[allow(dead_code)]
pub fn bgra_to_yuv(frame: &CapturedFrame) -> YUVBuffer {
    let w = frame.width & !1;
    let h = frame.height & !1;
    if w == frame.width && h == frame.height {
        let slice = BgraSliceU8::new(&frame.bgra, (w, h));
        return YUVBuffer::from_bgra8_source(slice);
    }
    let mut trimmed = vec![0u8; w * h * 4];
    for y in 0..h {
        let src_off = y * frame.width * 4;
        let dst_off = y * w * 4;
        trimmed[dst_off..dst_off + w * 4].copy_from_slice(&frame.bgra[src_off..src_off + w * 4]);
    }
    let slice = BgraSliceU8::new(&trimmed, (w, h));
    YUVBuffer::from_bgra8_source(slice)
}

/// 合成动态测试帧（当 Session 0 无交互桌面或采集失败时的兜底画面）
#[cfg(test)]
pub fn synthetic_frame(width: usize, height: usize, tick: u64) -> CapturedFrame {
    let w = (width.max(320)) & !1;
    let h = (height.max(240)) & !1;
    let mut bgra = vec![0u8; w * h * 4];
    let bar_x = ((tick * 12) as usize) % w;
    for y in 0..h {
        for x in 0..w {
            let idx = (y * w + x) * 4;
            let is_bar = (x + w - bar_x) % w < 48;
            if is_bar {
                bgra[idx] = 248; // B
                bgra[idx + 1] = 189; // G
                bgra[idx + 2] = 56; // R
                bgra[idx + 3] = 255;
            } else {
                bgra[idx] = (30 + (y * 60 / h)) as u8;
                bgra[idx + 1] = (23 + (x * 40 / w)) as u8;
                bgra[idx + 2] = 15;
                bgra[idx + 3] = 255;
            }
        }
    }
    CapturedFrame {
        width: w,
        height: h,
        source_width: w,
        source_height: h,
        bgra,
    }
}

/// A thread-owned DIB surface. Keep the selected bitmap and DC alive between frames.
#[cfg(windows)]
struct WindowDc(windows::Win32::Foundation::HWND, windows::Win32::Graphics::Gdi::HDC);

#[cfg(windows)]
impl WindowDc {
    fn acquire(window: windows::Win32::Foundation::HWND, pid: u32) -> Result<Self, String> {
        let owners = crate::app_window::owned_pids(pid);
        Self::acquire_with_owners(window, &owners)
    }

    fn acquire_with_owners(window: windows::Win32::Foundation::HWND, owners: &std::collections::HashSet<u32>) -> Result<Self, String> {
        use windows::Win32::Graphics::Gdi::GetDC;
        use windows::Win32::UI::WindowsAndMessaging::GetWindowThreadProcessId;
        let mut owner = 0;
        unsafe {
            if window.is_invalid() || owners.is_empty()
                || GetWindowThreadProcessId(window, Some(&mut owner)) == 0
                || !owners.contains(&owner) {
                return Err("Application window owner changed".into());
            }
            let dc = GetDC(window);
            if dc.is_invalid() { return Err("GetDC failed for application client area".into()); }
            Ok(Self(window, dc))
        }
    }
}

#[cfg(windows)]
impl Drop for WindowDc {
    fn drop(&mut self) {
        unsafe { windows::Win32::Graphics::Gdi::ReleaseDC(self.0, self.1); }
    }
}

#[cfg(any(windows, feature = "rgb-lz4"))]
pub const NO_APP_WINDOW: &str = "Target application window is unavailable";

#[cfg(all(windows, feature = "rgb-timing"))]
#[derive(Default, Clone, Copy)]
pub struct GdiTiming {
    pub layers: u32,
    pub prints: u32,
    pub redraw: std::time::Duration,
    pub composite: std::time::Duration,
    pub copy: std::time::Duration,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaptureBackendHint {
    Unknown,
    WindowDcFast,
    FallbackNeeded,
}

const WINDOW_DC_FAST_MAX_MS: f64 = 20.0;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum LayerCaptureMode {
    PrintClient,
    PrintFull,
    WindowDc,
}

#[derive(Debug, Clone, Copy)]
struct LayerProbe {
    mode: LayerCaptureMode,
    fallback_print: LayerCaptureMode,
    dc_tested: bool,
    dc_rejected: bool,
    frames_since_verify: u32,
}

const WINDOW_DC_VERIFY_EVERY_FRAMES: u32 = 600;

fn auto_capture_enabled() -> bool {
    if std::env::var("PORTAL_STREAM_PRINT_FULL").as_deref() == Ok("1") {
        return false;
    }
    !matches!(
        std::env::var("PORTAL_STREAM_AUTO_CAPTURE").as_deref(),
        Ok("0") | Ok("false") | Ok("off")
    )
}

/// Samples every 8th pixel across rows and cols (RGB only, ignores alpha) for fast parity checks.
fn sample_rgb_grid(bgra: &[u8], width: usize, height: usize) -> (Vec<u8>, f32) {
    let step = 8usize;
    let mut samples = Vec::with_capacity((width / step + 1) * (height / step + 1) * 3);
    let mut total = 0u32;
    let mut non_black = 0u32;
    for y in (0..height).step_by(step) {
        let row = y * width * 4;
        for x in (0..width).step_by(step) {
            let off = row + x * 4;
            if off + 3 <= bgra.len() {
                let (b, g, r) = (bgra[off], bgra[off + 1], bgra[off + 2]);
                samples.extend_from_slice(&[b, g, r]);
                total += 1;
                if b > 4 || g > 4 || r > 4 {
                    non_black += 1;
                }
            }
        }
    }
    let nb_pct = if total > 0 { non_black as f32 * 100.0 / total as f32 } else { 0.0 };
    (samples, nb_pct)
}

fn sample_diff_pct(a: &[u8], b: &[u8]) -> f32 {
    let n = a.len().min(b.len()) / 3;
    if n == 0 {
        return 100.0;
    }
    let mut diff = 0u32;
    for i in 0..n {
        let o = i * 3;
        if a[o].abs_diff(b[o]) > 8 || a[o + 1].abs_diff(b[o + 1]) > 8 || a[o + 2].abs_diff(b[o + 2]) > 8 {
            diff += 1;
        }
    }
    diff as f32 * 100.0 / n as f32
}

fn choose_print_mode(client_ms: f64, full_ms: f64, client_nb: f32, full_nb: f32, diff_pct: f32) -> LayerCaptureMode {
    // Reject black/scrollbar-only captures when the sibling PrintWindow mode captures much more content.
    if full_nb > client_nb + 15.0 {
        return LayerCaptureMode::PrintFull;
    }
    if client_nb > full_nb + 15.0 {
        return LayerCaptureMode::PrintClient;
    }
    if full_ms + 2.0 < client_ms && (diff_pct <= 5.0 || full_nb >= client_nb * 0.9) {
        LayerCaptureMode::PrintFull
    } else {
        LayerCaptureMode::PrintClient
    }
}

fn accept_window_dc(
    dc_ms: f64,
    ref_ms: f64,
    dc_nb: f32,
    ref_nb: f32,
    diff_pct: f32,
    scene_animating: bool,
) -> bool {
    if dc_ms * 2.0 >= ref_ms || dc_nb < (ref_nb * 0.90).max(0.5) {
        return false;
    }
    if diff_pct <= 3.0 || ((dc_nb - ref_nb).abs() <= 5.0 && diff_pct <= 15.0) {
        return true;
    }
    // PrintClient/PrintFull can span 40-90 ms on software-rendered windows; during active
    // motion, compare content coverage instead of rejecting a fast live DC for temporal shift.
    scene_animating && (dc_nb - ref_nb).abs() <= 8.0
}

fn should_demote_window_dc(
    dc_nb: f32,
    ref_nb: f32,
    diff_before: f32,
    diff_after: Option<f32>,
    dc_self_diff: Option<f32>,
) -> bool {
    if dc_nb < (ref_nb * 0.5).max(0.5) {
        return true;
    }
    if diff_before > 15.0 {
        if dc_self_diff.is_some_and(|d| d > 1.0) && (dc_nb - ref_nb).abs() <= 10.0 {
            return false;
        }
        return diff_after.is_some_and(|after| after > 15.0);
    }
    false
}

#[cfg(windows)]
fn is_transparent_or_layered(hwnd: windows::Win32::Foundation::HWND) -> bool {
    use windows::Win32::UI::WindowsAndMessaging::{
        GetWindowLongW, GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT,
    };
    let ex = unsafe { GetWindowLongW(hwnd, GWL_EXSTYLE) } as u32;
    (ex & (WS_EX_LAYERED.0 | WS_EX_TRANSPARENT.0)) != 0
}

#[cfg(windows)]
pub struct DesktopCapture {
    #[cfg(feature = "present-lab")]
    present: Option<Result<present_lab::Reader, String>>,
    #[cfg(feature = "rgb-timing")]
    pub timing: GdiTiming,
    memory: windows::Win32::Graphics::Gdi::HDC,
    bitmap: windows::Win32::Graphics::Gdi::HBITMAP,
    previous: windows::Win32::Graphics::Gdi::HGDIOBJ,
    pixels: *mut std::ffi::c_void,
    width: i32,
    height: i32,
    print_flags: windows::Win32::Storage::Xps::PRINT_WINDOW_FLAGS,
    auto_capture: bool,
    allow_occluded_dc: bool,
    // Comparison only. Always enumerate and validate the current handles again.
    last_layout: Option<(crate::app_window::AppWindows, std::time::Instant)>,
    // Reused child-layer DIB surface avoids reallocating GDI objects per frame.
    layer: Option<Box<DesktopCapture>>,
    // Per-(hwnd, w, h) auto-probed capture backend (generic across all apps).
    probes: std::collections::HashMap<(isize, i32, i32), LayerProbe>,
    backend_hint: CaptureBackendHint,
    main_hint_hwnd: isize,
    frame_counter: u64,
}

#[cfg(windows)]
impl DesktopCapture {
    pub fn new() -> Self {
        use windows::Win32::Storage::Xps::{PRINT_WINDOW_FLAGS, PW_CLIENTONLY};
        let full = std::env::var("PORTAL_STREAM_PRINT_FULL").as_deref() == Ok("1");
        #[cfg(test)]
        let full = full || std::env::var_os("PDE_PRINT_FULL").is_some();
        let print_flags = if full {
            PRINT_WINDOW_FLAGS(PW_CLIENTONLY.0 | windows::Win32::UI::WindowsAndMessaging::PW_RENDERFULLCONTENT)
        } else { PW_CLIENTONLY };
        let present = {
            #[cfg(feature = "present-lab")]
            {
                std::env::var_os("PORTAL_PRESENT_LAB").map(present_lab::Reader::open)
            }
            #[cfg(not(feature = "present-lab"))]
            {
                ()
            }
        };
        Self {
            #[cfg(feature = "present-lab")]
            present,
            #[cfg(feature = "rgb-timing")]
            timing: GdiTiming::default(),
            memory: Default::default(),
            bitmap: Default::default(),
            previous: Default::default(),
            pixels: std::ptr::null_mut(),
            width: 0,
            height: 0,
            print_flags,
            auto_capture: auto_capture_enabled(),
            // Verified on Server 2022 (20348): under DWM composition BitBlt(GetDC(hwnd)) reads
            // the window's own redirection surface and does not leak overlapping foreign windows.
            // accept_window_dc/should_demote_window_dc still verify content against PrintWindow.
            allow_occluded_dc: std::env::var("PORTAL_STREAM_ALLOW_OCCLUDED_DC").as_deref() != Ok("0")
                && crate::capabilities::supports_wgc_borderless(crate::capabilities::windows_build_number()),
            last_layout: None,
            layer: None,
            probes: std::collections::HashMap::new(),
            backend_hint: CaptureBackendHint::Unknown,
            main_hint_hwnd: 0,
            frame_counter: 0,
        }
    }

    pub fn backend_hint(&self) -> (CaptureBackendHint, isize) {
        (self.backend_hint, self.main_hint_hwnd)
    }

    #[cfg(all(feature = "present-lab", feature = "rgb-temporal"))]
    pub fn published_window(&self) -> Option<u64> {
        self.present.as_ref()?.as_ref().ok()?.published_window()
    }

    #[cfg(all(feature = "present-lab", feature = "rgb-temporal"))]
    pub fn capture_present_since(&mut self, bgra: &mut Vec<u8>, delivered: Option<u64>)
        -> Result<Option<(u64, CapturedFrame)>, String> {
        let pid = crate::app_window::target_pid().ok_or("Application capture requires a target PID")?;
        let reader = self.present.as_mut().ok_or("No present source")?
            .as_mut().map_err(|e| e.clone())?;
        reader.read_since(pid, None, bgra, delivered)
    }

    #[cfg(all(feature = "present-lab", feature = "rgb-temporal"))]
    pub fn present_lock_timeout(&self) -> bool {
        matches!(&self.present, Some(Ok(reader)) if reader.lock_timeout)
    }

    #[cfg(all(feature = "present-lab", feature = "rgb-temporal"))]
    pub fn has_present_source(&self) -> bool {
        self.present.is_some()
    }

    #[cfg(all(feature = "present-lab", feature = "rgb-temporal"))]
    pub fn wait_for_rgb_present(&mut self, delivered: Option<u64>) -> Result<bool, String> {
        let reader = self.present.as_mut().ok_or("No present source")?
            .as_mut().map_err(|e| e.clone())?;
        reader.wait_since(delivered)
    }

    #[cfg(feature = "present-lab")]
    pub fn wait_for_present(&self) -> Result<bool, String> {
        match &self.present {
            None => Ok(false),
            Some(Err(e)) => Err(e.clone()),
            Some(Ok(reader)) => reader.wait(),
        }
    }

    #[cfg(feature = "present-lab")]
    pub fn present_clean_sequence(&self) -> Option<u64> {
        match &self.present {
            Some(Ok(reader)) => reader.clean_sequence(),
            _ => None,
        }
    }

    fn release(&mut self) {
        use windows::Win32::Graphics::Gdi::{DeleteDC, DeleteObject, SelectObject};
        unsafe {
            if !self.memory.is_invalid() {
                let _ = SelectObject(self.memory, self.previous);
            }
            if !self.bitmap.is_invalid() {
                let _ = DeleteObject(self.bitmap);
            }
            if !self.memory.is_invalid() {
                let _ = DeleteDC(self.memory);
            }
        }
        self.memory = Default::default();
        self.bitmap = Default::default();
        self.previous = Default::default();
        self.pixels = std::ptr::null_mut();
        self.width = 0;
        self.height = 0;
    }

    fn ensure_surface(&mut self, width: i32, height: i32, source: windows::Win32::Graphics::Gdi::HDC) -> Result<(), String> {
        use windows::Win32::Foundation::HANDLE;
        use windows::Win32::Graphics::Gdi::{
            CreateCompatibleDC, CreateDIBSection, SelectObject, SetStretchBltMode,
            BITMAPINFO, BITMAPINFOHEADER, BI_RGB, COLORONCOLOR, DIB_RGB_COLORS,
        };
        if self.width == width && self.height == height { return Ok(()); }
        self.release();
        unsafe {
            self.memory = CreateCompatibleDC(source);
            if self.memory.is_invalid() {
                return Err("CreateCompatibleDC failed".into());
            }
            let info = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: width,
                    biHeight: -height,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            self.bitmap = CreateDIBSection(
                source, &info, DIB_RGB_COLORS, &mut self.pixels, HANDLE::default(), 0,
            ).map_err(|err| format!("CreateDIBSection failed: {err}"))?;
            self.previous = SelectObject(self.memory, self.bitmap);
            if self.previous.is_invalid() || self.pixels.is_null() {
                return Err("SelectObject failed for capture surface".into());
            }
            let _ = SetStretchBltMode(self.memory, COLORONCOLOR);
        }
        self.width = width;
        self.height = height;
        Ok(())
    }

    pub fn capture_reusing(&mut self, max_width: usize, target_height: Option<usize>,
                           bgra: Vec<u8>) -> Result<CapturedFrame, String> {
        let pid = crate::app_window::target_pid().ok_or("Application capture requires a target PID")?;
        self.capture_into(pid, max_width, target_height, bgra)
    }

    #[cfg(test)]
    fn capture_application(&mut self, pid: u32, max_width: usize, target_height: Option<usize>) -> Result<CapturedFrame, String> {
        self.capture_into(pid, max_width, target_height, Vec::new())
    }

    fn capture_into(&mut self, pid: u32, max_width: usize, target_height: Option<usize>,
                    bgra: Vec<u8>) -> Result<CapturedFrame, String> {
        self.read_surface(pid, Some((max_width, target_height)), bgra)
    }

    #[cfg(feature = "rgb-lz4")]
    pub fn capture_native(&mut self, bgra: Vec<u8>) -> Result<CapturedFrame, String> {
        let pid = crate::app_window::target_pid().ok_or("Application capture requires a target PID")?;
        self.read_surface(pid, None, bgra)
    }

    fn read_surface(&mut self, pid: u32, scaled: Option<(usize, Option<usize>)>,
                    mut bgra: Vec<u8>) -> Result<CapturedFrame, String> {
        // Explicit present-lab source: never silently degrade into slow GDI PrintWindow.
        #[cfg(feature = "present-lab")]
        if let Some(reader_res) = self.present.as_mut() {
            let reader = reader_res.as_mut().map_err(|e| e.clone())?;
            return reader.read(pid, scaled, bgra);
        }
        use windows::Win32::Graphics::Gdi::{BitBlt, GdiFlush, PatBlt, StretchBlt, BLACKNESS, SRCCOPY};
        use windows::Win32::Storage::Xps::PrintWindow;
        let active_print_flags = self.print_flags;
        #[cfg(feature = "rgb-timing")]
        let mut timing = GdiTiming::default();
        let _pixels = crate::app_window::PhysicalPixels::enter().ok_or("Cannot use physical capture coordinates")?;
        let previous = self.last_layout.take();
        let t_enum1 = std::time::Instant::now();
        let mut owners = crate::app_window::owned_pids(pid);
        let windows = match crate::app_window::for_process_with_owners(&owners) {
            Some(w) => w,
            None => {
                owners = crate::app_window::owned_pids_fresh(pid);
                crate::app_window::for_process_with_owners(&owners).ok_or(NO_APP_WINDOW)?
            }
        };
        let enum1_ms = t_enum1.elapsed().as_secs_f64() * 1000.0;
        // Keep single-pass steady state across slow software renders (up to 2 s);
        // any handle/layout change, minimize, or capture error clears last_layout immediately.
        let stable = previous.as_ref().is_some_and(|(layout, t)|
            layout == &windows && t.elapsed() < std::time::Duration::from_millis(2000));
        let bounds = windows.rect;
        let sw = bounds.right - bounds.left;
        let sh = bounds.bottom - bounds.top;
        if sw < 64 || sh < 64 { return Err("Application dimensions unavailable".into()); }
        let (width, height) = if let Some((max_width, target_height)) = scaled {
            let w = (sw as usize).min(max_width).max(2) as i32 & !1;
            let h = target_height.unwrap_or_else(||
                (sh as i64 * w as i64 / sw as i64) as usize
            ).max(2) as i32 & !1;
            (w, h)
        } else {
            if sw > 1920 || sh > 1080 { return Err("Window exceeds native RGB bounds".into()); }
            (sw, sh)
        };
        if !(2..=16384).contains(&height) || width > 16384 || i64::from(width) * i64::from(height) > 33_554_432 {
            return Err("Application capture surface too large".into());
        }
        let map = |v: i32, src: i32, dst: i32| {
            if (0..=1).contains(&(src - dst)) { v.min(dst) }
            else { (i64::from(v) * i64::from(dst) / i64::from(src)) as i32 }
        };
        let mut layer = self.layer.take().unwrap_or_else(|| Box::new(DesktopCapture::new()));
        let t_layers = std::time::Instant::now();
        let loop_res = (|| -> Result<(), String> {
        for (index, (hwnd, r)) in windows.back_to_front().enumerate() {
            let dc = WindowDc::acquire_with_owners(hwnd, &owners)?;
            if index == 0 {
                self.ensure_surface(width, height, dc.1)?;
                let full_opaque_overwrite = (r.right - r.left, r.bottom - r.top) == (width, height)
                    && self.auto_capture && stable;
                if !full_opaque_overwrite
                    && !unsafe { PatBlt(self.memory, 0, 0, width, height, BLACKNESS) }.as_bool()
                {
                    return Err("Failed to clear application canvas".into());
                }
            }
            let is_overlay = hwnd != windows.main;
            if is_overlay && unsafe {
                let mut cls = [0u16; 64];
                let len = windows::Win32::UI::WindowsAndMessaging::GetClassNameW(hwnd, &mut cls);
                len > 0 && String::from_utf16_lossy(&cls[..len as usize]) == "SysShadow"
            } {
                continue;
            }
            let x = map(r.left - bounds.left, sw, width);
            let y = map(r.top - bounds.top, sh, height);
            let w = map(r.right - bounds.left, sw, width) - x;
            let h = map(r.bottom - bounds.top, sh, height) - y;
            if w == 0 || h == 0 { continue; }
            let (rw, rh) = (r.right - r.left, r.bottom - r.top);
            if rw > 16384 || rh > 16384 || i64::from(rw) * i64::from(rh) > 33_554_432 {
                return Err("Application layer too large".into());
            }
            unsafe {
                let direct = index == 0 && (rw, rh) == (width, height);
                #[cfg(test)]
                if direct && stable && std::env::var_os("PDE_STABLE_DC").is_some() {
                    BitBlt(self.memory, x, y, w, h, dc.1, 0, 0, SRCCOPY)
                        .map_err(|err| format!("Stable client read failed: {err}"))?;
                    if !GdiFlush().as_bool() { return Err("GdiFlush failed".into()); }
                    continue;
                }
                // Never use a screen-derived surface during a transition.
                let dst = if direct { self.memory } else {
                    layer.ensure_surface(rw, rh, dc.1)?;
                    if !PatBlt(layer.memory, 0, 0, rw, rh, BLACKNESS).as_bool() {
                        return Err("Failed to clear application layer".into());
                    }
                    layer.memory
                };
                #[cfg(feature = "rgb-timing")]
                let print_start = std::time::Instant::now();
                let print_flags_for = |mode: LayerCaptureMode| {
                    use windows::Win32::Storage::Xps::{PRINT_WINDOW_FLAGS, PW_CLIENTONLY};
                    use windows::Win32::UI::WindowsAndMessaging::PW_RENDERFULLCONTENT;
                    match mode {
                        LayerCaptureMode::PrintFull => PRINT_WINDOW_FLAGS(PW_CLIENTONLY.0 | PW_RENDERFULLCONTENT),
                        _ => PW_CLIENTONLY,
                    }
                };
                let (buf_ptr, buf_w, buf_h) = if direct {
                    (self.pixels.cast::<u8>(), width as usize, height as usize)
                } else {
                    (layer.pixels.cast::<u8>(), rw as usize, rh as usize)
                };
                let raw_occluded = windows.is_occluded_by_foreign(hwnd);
                let occluded = raw_occluded && !self.allow_occluded_dc;
                let layered = is_transparent_or_layered(hwnd);
                let key = (hwnd.0 as isize, rw, rh);
                let verified_window_dc = self.auto_capture
                    && stable
                    && !layered
                    && !occluded
                    && self
                        .probes
                        .get(&key)
                        .is_some_and(|p| p.mode == LayerCaptureMode::WindowDc && !p.dc_rejected && p.frames_since_verify + 1 < WINDOW_DC_VERIFY_EVERY_FRAMES);
                // Only ping the UI thread with SendMessageTimeoutW when we may call synchronous
                // PrintWindow. Skipping it on verified WindowDc avoids stalling behind busy OnPaint.
                let hung = !verified_window_dc && crate::app_window::is_window_hung(hwnd);
                let mut used_fast_dc = false;
                let mut flushed_in_branch = false;
                if hung {
                    // Never invoke synchronous PrintWindow on a hung UI thread (can block 20-30 s
                    // while heavy CAE apps load). Read DWM's redirected DC asynchronously if valid.
                    if !occluded && !layered && BitBlt(dst, 0, 0, rw, rh, dc.1, 0, 0, SRCCOPY).is_ok()
                        && GdiFlush().as_bool()
                    {
                        used_fast_dc = true;
                        flushed_in_branch = true;
                    } else {
                        return Err("Application UI thread busy".into());
                    }
                } else if self.auto_capture && stable && !layered {
                    if self.probes.len() > 16 && !self.probes.contains_key(&key) {
                        self.probes.clear();
                    }
                    if let Some(mut probe) = self.probes.get(&key).copied() {
                        if !probe.dc_tested && !occluded && !probe.dc_rejected {
                            // A transient foreign window occluded the initial probe; test WindowDc now.
                            let t_ref = std::time::Instant::now();
                            let ok_ref = PrintWindow(hwnd, dst, print_flags_for(probe.fallback_print)).as_bool()
                                && GdiFlush().as_bool();
                            let ref_ms = t_ref.elapsed().as_secs_f64() * 1000.0;
                            let (ref_s, ref_nb) = if ok_ref {
                                sample_rgb_grid(std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4), buf_w, buf_h)
                            } else {
                                (Vec::new(), 0.0)
                            };
                            probe.dc_tested = true;
                            if ok_ref {
                                let t_dc = std::time::Instant::now();
                                if BitBlt(dst, 0, 0, rw, rh, dc.1, 0, 0, SRCCOPY).is_ok() && GdiFlush().as_bool() {
                                    let dc_ms = t_dc.elapsed().as_secs_f64() * 1000.0;
                                    let (d_s, d_nb) = sample_rgb_grid(
                                        std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4), buf_w, buf_h,
                                    );
                                    let diff_dc = sample_diff_pct(&d_s, &ref_s);
                                    let scene_animating = if diff_dc > 15.0 && (d_nb - ref_nb).abs() <= 8.0 {
                                        if PrintWindow(hwnd, dst, print_flags_for(probe.fallback_print)).as_bool()
                                            && GdiFlush().as_bool()
                                        {
                                            let (ref2_s, _) = sample_rgb_grid(
                                                std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4), buf_w, buf_h,
                                            );
                                            sample_diff_pct(&ref_s, &ref2_s) > 1.0
                                        } else {
                                            false
                                        }
                                    } else {
                                        false
                                    };
                                    if accept_window_dc(dc_ms, ref_ms, d_nb, ref_nb, diff_dc, scene_animating) {
                                        probe.mode = LayerCaptureMode::WindowDc;
                                        if hwnd == windows.main {
                                            self.main_hint_hwnd = key.0;
                                            self.backend_hint = if dc_ms <= WINDOW_DC_FAST_MAX_MS {
                                                CaptureBackendHint::WindowDcFast
                                            } else {
                                                CaptureBackendHint::FallbackNeeded
                                            };
                                        }
                                        tracing::info!(hwnd = key.0, rw, rh, ref_ms, dc_ms, diff_dc, scene_animating, "auto_capture_promoted_window_dc");
                                    } else {
                                        probe.dc_rejected = true;
                                        if hwnd == windows.main {
                                            self.main_hint_hwnd = key.0;
                                            self.backend_hint = CaptureBackendHint::FallbackNeeded;
                                        }
                                    }
                                } else {
                                    probe.dc_rejected = true;
                                    if hwnd == windows.main {
                                        self.main_hint_hwnd = key.0;
                                        self.backend_hint = CaptureBackendHint::FallbackNeeded;
                                    }
                                }
                            } else {
                                probe.dc_rejected = true;
                                if hwnd == windows.main {
                                    self.main_hint_hwnd = key.0;
                                    self.backend_hint = CaptureBackendHint::FallbackNeeded;
                                }
                            }
                            self.probes.insert(key, probe);
                            if probe.mode != LayerCaptureMode::WindowDc && !ok_ref {
                                return Err("Application client rendering failed".into());
                            }
                            if probe.mode != LayerCaptureMode::WindowDc {
                                if !PrintWindow(hwnd, dst, print_flags_for(probe.fallback_print)).as_bool() {
                                    return Err("Application client rendering failed".into());
                                }
                            } else {
                                flushed_in_branch = true;
                            }
                            used_fast_dc = true;
                        } else if probe.mode == LayerCaptureMode::WindowDc && !occluded && !probe.dc_rejected {
                            let ok = BitBlt(dst, 0, 0, rw, rh, dc.1, 0, 0, SRCCOPY).is_ok()
                                && GdiFlush().as_bool();
                            if ok {
                                used_fast_dc = true;
                                flushed_in_branch = true;
                                probe.frames_since_verify = probe.frames_since_verify.saturating_add(1);
                                if probe.frames_since_verify >= WINDOW_DC_VERIFY_EVERY_FRAMES {
                                    probe.frames_since_verify = 0;
                                    let dc_slice = std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4);
                                    let (dc_s, dc_nb) = sample_rgb_grid(dc_slice, buf_w, buf_h);
                                    if PrintWindow(hwnd, dst, print_flags_for(probe.fallback_print)).as_bool()
                                        && GdiFlush().as_bool()
                                    {
                                        let ref_slice = std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4);
                                        let (ref_s, ref_nb) = sample_rgb_grid(ref_slice, buf_w, buf_h);
                                        let diff_before = sample_diff_pct(&dc_s, &ref_s);
                                        // Confirm with a fresh DC read when the UI changed mid-frame
                                        // so active animation or menus do not falsely demote WindowDc.
                                        let (diff_after, dc_self_diff) = if diff_before > 15.0 {
                                            if BitBlt(dst, 0, 0, rw, rh, dc.1, 0, 0, SRCCOPY).is_ok()
                                                && GdiFlush().as_bool()
                                            {
                                                let after_slice = std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4);
                                                let (after_s, _) = sample_rgb_grid(after_slice, buf_w, buf_h);
                                                (Some(sample_diff_pct(&after_s, &ref_s)), Some(sample_diff_pct(&dc_s, &after_s)))
                                            } else {
                                                (None, None)
                                            }
                                        } else {
                                            (None, None)
                                        };
                                        if should_demote_window_dc(dc_nb, ref_nb, diff_before, diff_after, dc_self_diff) {
                                            tracing::info!(hwnd = key.0, rw, rh, dc_nb, ref_nb, diff_before, ?diff_after, ?dc_self_diff, "auto_capture_demote_window_dc");
                                            probe.dc_rejected = true;
                                            probe.mode = probe.fallback_print;
                                            if hwnd == windows.main {
                                                self.main_hint_hwnd = key.0;
                                                self.backend_hint = CaptureBackendHint::FallbackNeeded;
                                            }
                                        }
                                    }
                                }
                                self.probes.insert(key, probe);
                            } else {
                                probe.dc_rejected = true;
                                probe.mode = probe.fallback_print;
                                self.probes.insert(key, probe);
                            }
                        } else if !PrintWindow(hwnd, dst, print_flags_for(probe.fallback_print)).as_bool() {
                            return Err("Application client rendering failed".into());
                        } else {
                            used_fast_dc = true;
                        }
                    } else {
                        // One-time per-(HWND, size) auto-probe across PrintClient, PrintFull, and WindowDc.
                        let t0 = std::time::Instant::now();
                        let ok_c = PrintWindow(hwnd, dst, print_flags_for(LayerCaptureMode::PrintClient)).as_bool()
                            && GdiFlush().as_bool();
                        let c_ms = t0.elapsed().as_secs_f64() * 1000.0;
                        let (c_s, c_nb) = if ok_c {
                            sample_rgb_grid(std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4), buf_w, buf_h)
                        } else {
                            (Vec::new(), 0.0)
                        };

                        let t1 = std::time::Instant::now();
                        let ok_f = PrintWindow(hwnd, dst, print_flags_for(LayerCaptureMode::PrintFull)).as_bool()
                            && GdiFlush().as_bool();
                        let f_ms = t1.elapsed().as_secs_f64() * 1000.0;
                        let (f_s, f_nb) = if ok_f {
                            sample_rgb_grid(std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4), buf_w, buf_h)
                        } else {
                            (Vec::new(), 0.0)
                        };
                        if !ok_c && !ok_f {
                            return Err("Application client rendering failed".into());
                        }
                        let diff_cf = if ok_c && ok_f { sample_diff_pct(&c_s, &f_s) } else { 0.0 };
                        let fallback_print = if !ok_c {
                            LayerCaptureMode::PrintFull
                        } else if !ok_f {
                            LayerCaptureMode::PrintClient
                        } else {
                            choose_print_mode(c_ms, f_ms, c_nb, f_nb, diff_cf)
                        };
                        let (ref_s, ref_nb, ref_ms) = if fallback_print == LayerCaptureMode::PrintFull {
                            (&f_s, f_nb, f_ms)
                        } else {
                            (&c_s, c_nb, c_ms)
                        };
                        let mut chosen = fallback_print;
                        let dc_tested = !occluded;
                        let mut dc_rejected = false;
                        let mut dc_ms = -1.0;
                        let mut diff_dc = -1.0;
                        let scene_animating = ok_c && ok_f && diff_cf > 1.0 && (c_nb - f_nb).abs() <= 8.0;
                        if !occluded {
                            let t2 = std::time::Instant::now();
                            if BitBlt(dst, 0, 0, rw, rh, dc.1, 0, 0, SRCCOPY).is_ok() && GdiFlush().as_bool() {
                                dc_ms = t2.elapsed().as_secs_f64() * 1000.0;
                                let (d_s, d_nb) = sample_rgb_grid(
                                    std::slice::from_raw_parts(buf_ptr, buf_w * buf_h * 4), buf_w, buf_h,
                                );
                                diff_dc = sample_diff_pct(&d_s, ref_s);
                                if accept_window_dc(dc_ms, ref_ms, d_nb, ref_nb, diff_dc, scene_animating) {
                                    chosen = LayerCaptureMode::WindowDc;
                                } else {
                                    dc_rejected = true;
                                }
                            } else {
                                dc_rejected = true;
                            }
                        }
                        tracing::info!(
                            hwnd = key.0, rw, rh, ?chosen, ?fallback_print,
                            c_ms, f_ms, dc_ms, diff_cf, diff_dc, scene_animating,
                            occluded, raw_occluded, occ_total = windows.occluded_count(),
                            "auto_capture_selected"
                        );
                        if hwnd == windows.main {
                            self.main_hint_hwnd = key.0;
                            self.backend_hint = if chosen == LayerCaptureMode::WindowDc && dc_ms <= WINDOW_DC_FAST_MAX_MS {
                                CaptureBackendHint::WindowDcFast
                            } else {
                                CaptureBackendHint::FallbackNeeded
                            };
                        }
                        self.probes.insert(key, LayerProbe {
                            mode: chosen,
                            fallback_print,
                            dc_tested,
                            dc_rejected,
                            frames_since_verify: 0,
                        });
                        if chosen != LayerCaptureMode::WindowDc {
                            if !PrintWindow(hwnd, dst, print_flags_for(fallback_print)).as_bool() {
                                return Err("Application client rendering failed".into());
                            }
                        } else {
                            flushed_in_branch = true;
                        }
                        used_fast_dc = true;
                    }
                }
                if self.auto_capture && stable && layered && hwnd == windows.main {
                    self.main_hint_hwnd = hwnd.0 as isize;
                    self.backend_hint = CaptureBackendHint::FallbackNeeded;
                }
                if !used_fast_dc {
                    if !stable {
                        // The first render after restore can be an unpainted surface.
                        if !PrintWindow(hwnd, dst, active_print_flags).as_bool() ||
                            !PatBlt(dst, 0, 0, rw, rh, BLACKNESS).as_bool() {
                            return Err("Application surface preparation failed".into());
                        }
                    }
                    if !PrintWindow(hwnd, dst, active_print_flags).as_bool() {
                        return Err("Application client rendering failed".into());
                    }
                }
                #[cfg(feature = "rgb-timing")]
                let composite_start = {
                    let end = std::time::Instant::now();
                    timing.layers += 1;
                    timing.prints += if stable { 1 } else { 2 };
                    timing.redraw += end - print_start;
                    end
                };
                if !direct && is_overlay && !layer.pixels.is_null() {
                    let slice = std::slice::from_raw_parts(layer.pixels.cast::<u8>(), rw as usize * rh as usize * 4);
                    let mut non_black = 0usize;
                    let mut sampled = 0usize;
                    let step_x = (rw as usize / 32).max(1);
                    let step_y = (rh as usize / 32).max(1);
                    let mut py = 2usize;
                    while py + 2 < rh as usize {
                        let mut px = 2usize;
                        while px + 2 < rw as usize {
                            let off = (py * rw as usize + px) * 4;
                            sampled += 1;
                            if slice[off] != 0 || slice[off + 1] != 0 || slice[off + 2] != 0 {
                                non_black += 1;
                            }
                            px += step_x;
                        }
                        py += step_y;
                    }
                    if sampled > 0 && non_black * 100 < sampled * 2 {
                        continue;
                    }
                }
                if !direct && (0..=1).contains(&(rw - w)) && (0..=1).contains(&(rh - h)) {
                    BitBlt(self.memory, x, y, w, h, dst, 0, 0, SRCCOPY)
                        .map_err(|err| format!("Application BitBlt failed: {err}"))?;
                } else if !direct && !StretchBlt(self.memory, x, y, w, h, dst, 0, 0, rw, rh, SRCCOPY).as_bool() {
                    return Err(format!("Application StretchBlt failed: {}", windows::core::Error::from_win32()));
                }
                if !(direct && flushed_in_branch) && !GdiFlush().as_bool() { return Err("GdiFlush failed".into()); }
                #[cfg(feature = "rgb-timing")]
                { timing.composite += composite_start.elapsed(); }
            }
        }
        Ok(())
        })();
        self.layer = Some(layer);
        let layers_ms = t_layers.elapsed().as_secs_f64() * 1000.0;
        loop_res?;
        let t_enum2 = std::time::Instant::now();
        if crate::app_window::for_process_with_owners(&owners).as_ref() != Some(&windows) {
            return Err("Application windows changed during capture".into());
        }
        let enum2_ms = t_enum2.elapsed().as_secs_f64() * 1000.0;
        self.last_layout = Some((windows, std::time::Instant::now()));
        let t_copy = std::time::Instant::now();
        #[cfg(feature = "rgb-timing")]
        let copy_start = std::time::Instant::now();
        bgra.clear();
        bgra.extend_from_slice(unsafe {
            std::slice::from_raw_parts(self.pixels.cast::<u8>(), width as usize * height as usize * 4)
        });
        let copy_ms = t_copy.elapsed().as_secs_f64() * 1000.0;
        self.frame_counter = self.frame_counter.wrapping_add(1);
        if self.frame_counter == 60 || self.frame_counter % 300 == 0 {
            tracing::info!(
                frame = self.frame_counter, enum1_ms, layers_ms, enum2_ms, copy_ms,
                width, height, "gdi_capture_breakdown"
            );
        }
        #[cfg(feature = "rgb-timing")]
        {
            timing.copy = copy_start.elapsed();
            self.timing = timing;
        }
        Ok(CapturedFrame {
            width: width as usize, height: height as usize, bgra,
            source_width: sw as usize, source_height: sh as usize,
        })
    }
}

#[cfg(windows)]
impl Drop for DesktopCapture {
    fn drop(&mut self) {
        self.release();
    }
}

#[cfg(not(windows))]
pub struct DesktopCapture;

#[cfg(not(windows))]
impl DesktopCapture {
    pub fn new() -> Self { Self }
    #[cfg(feature = "rgb-lz4")]
    pub fn capture_native(&mut self, _bgra: Vec<u8>) -> Result<CapturedFrame, String> {
        Err("Application capture requires Windows".into())
    }
    pub fn capture_reusing(&mut self, _max_width: usize, _target_height: Option<usize>,
                           _bgra: Vec<u8>) -> Result<CapturedFrame, String> {
        Err("Desktop capture requires Windows".into())
    }
}

/// Lower bound on the fraction of changed 32x32 blocks. Once the motion
/// threshold is exceeded no pipeline decision depends on the exact ratio.
/// Ignore alpha: GDI does not guarantee its value.
pub fn dirty_area_lower_bound(
    frame: &CapturedFrame, previous: Option<&CapturedFrame>, motion_threshold: f32,
) -> f32 {
    let Some(previous) = previous else {
        return 1.0;
    };
    if frame.width != previous.width || frame.height != previous.height {
        return 1.0;
    }
    let total = (frame.width * frame.height).max(1) as f32;
    let mut changed_pixels = 0usize;
    for top in (0..frame.height).step_by(32) {
        let bottom = (top + 32).min(frame.height);
        // Large unmodified toolbars and panels are a single contiguous compare.
        let strip = (top * frame.width * 4)..(bottom * frame.width * 4);
        if frame.bgra[strip.clone()] == previous.bgra[strip] {
            continue;
        }
        for left in (0..frame.width).step_by(32) {
            let right = (left + 32).min(frame.width);
            let changed = (top..bottom).any(|y| {
                // Most scanlines of toolbars, panels and the viewport background are
                // identical. Only inspect individual RGB channels on a mismatch.
                let row = (y * frame.width + left) * 4..(y * frame.width + right) * 4;
                if frame.bgra[row.clone()] == previous.bgra[row] {
                    return false;
                }
                (left..right).any(|x| {
                    let offset = (y * frame.width + x) * 4;
                    frame.bgra[offset..offset + 3]
                        .iter()
                        .zip(&previous.bgra[offset..offset + 3])
                        .any(|(a, b)| a.abs_diff(*b) > 2)
                })
            });
            if changed {
                changed_pixels += (bottom - top) * (right - left);
                let fraction = changed_pixels as f32 / total;
                if fraction > motion_threshold {
                    return fraction;
                }
            }
        }
    }
    changed_pixels as f32 / total
}

/// Fast integer BGRA resampling for encoder-side resolution presets (e.g. 1080p -> 720p / 540p).
pub fn resize_frame(frame: &CapturedFrame, width: usize, height: usize) -> CapturedFrame {
    let width = width.max(2);
    let height = height.max(2);
    if frame.width == width && frame.height == height {
        return CapturedFrame {
            width,
            height,
            bgra: frame.bgra.clone(),
            source_width: frame.source_width,
            source_height: frame.source_height,
        };
    }
    let mut bgra = vec![0u8; width * height * 4];
    let src = &frame.bgra;
    let sw = frame.width;
    let sh = frame.height;
    let src_stride = sw * 4;
    let dst_stride = width * 4;

    // Exact 2x2 box downscale fast path (e.g. 1920x1080 -> 960x540).
    if sw == width * 2 && sh == height * 2 {
        for y in 0..height {
            let row0 = (y * 2) * src_stride;
            let row1 = row0 + src_stride;
            let dst_row = y * dst_stride;
            for x in 0..width {
                let s0 = row0 + x * 8;
                let s1 = row1 + x * 8;
                let d = dst_row + x * 4;
                bgra[d] = ((src[s0] as u32 + src[s0 + 4] as u32 + src[s1] as u32 + src[s1 + 4] as u32 + 2) >> 2) as u8;
                bgra[d + 1] = ((src[s0 + 1] as u32 + src[s0 + 5] as u32 + src[s1 + 1] as u32 + src[s1 + 5] as u32 + 2) >> 2) as u8;
                bgra[d + 2] = ((src[s0 + 2] as u32 + src[s0 + 6] as u32 + src[s1 + 2] as u32 + src[s1 + 6] as u32 + 2) >> 2) as u8;
                bgra[d + 3] = 255;
            }
        }
        return CapturedFrame {
            width,
            height,
            bgra,
            source_width: frame.source_width,
            source_height: frame.source_height,
        };
    }

    // General Q8 fixed-point bilinear resampling with precomputed X lookup table.
    let x_lut: Vec<(usize, usize, u32, u32)> = (0..width)
        .map(|x| {
            let sx_fp = ((x as u64 * sw as u64) << 8) / width as u64;
            let x0 = (sx_fp >> 8) as usize;
            let x1 = (x0 + 1).min(sw - 1);
            let fx = (sx_fp & 0xff) as u32;
            (x0 * 4, x1 * 4, 256 - fx, fx)
        })
        .collect();

    for y in 0..height {
        let sy_fp = ((y as u64 * sh as u64) << 8) / height as u64;
        let y0 = (sy_fp >> 8) as usize;
        let y1 = (y0 + 1).min(sh - 1);
        let fy = (sy_fp & 0xff) as u32;
        let inv_fy = 256 - fy;
        let row0 = &src[y0 * src_stride..(y0 + 1) * src_stride];
        let row1 = &src[y1 * src_stride..(y1 + 1) * src_stride];
        let dst_row = &mut bgra[y * dst_stride..(y + 1) * dst_stride];
        for (x, &(o0, o1, inv_fx, fx)) in x_lut.iter().enumerate() {
            let d = x * 4;
            let b0 = row0[o0] as u32 * inv_fx + row0[o1] as u32 * fx;
            let b1 = row1[o0] as u32 * inv_fx + row1[o1] as u32 * fx;
            dst_row[d] = ((b0 * inv_fy + b1 * fy + 32768) >> 16) as u8;

            let g0 = row0[o0 + 1] as u32 * inv_fx + row0[o1 + 1] as u32 * fx;
            let g1 = row1[o0 + 1] as u32 * inv_fx + row1[o1 + 1] as u32 * fx;
            dst_row[d + 1] = ((g0 * inv_fy + g1 * fy + 32768) >> 16) as u8;

            let r0 = row0[o0 + 2] as u32 * inv_fx + row0[o1 + 2] as u32 * fx;
            let r1 = row1[o0 + 2] as u32 * inv_fx + row1[o1 + 2] as u32 * fx;
            dst_row[d + 2] = ((r0 * inv_fy + r1 * fy + 32768) >> 16) as u8;

            dst_row[d + 3] = 255;
        }
    }
    CapturedFrame {
        width,
        height,
        bgra,
        source_width: frame.source_width,
        source_height: frame.source_height,
    }
}

#[cfg(test)]
#[cfg(windows)]
#[path = "window_capture_test.rs"]
pub(crate) mod window_capture_test;

#[cfg(all(windows, feature = "present-lab"))]
#[path = "present_lab.rs"]
mod present_lab;

#[cfg(all(windows, feature = "wgc-window"))]
#[path = "wgc.rs"]
pub(crate) mod wgc;

#[cfg(test)]
mod change_tests {
    use super::*;

    #[test]
    fn motion_shortcut_preserves_idle_small_and_moving_decisions() {
        let (w, h) = (646, 366);
        let image = || CapturedFrame {
            width: w, height: h, source_width: w, source_height: h,
            bgra: vec![0; w * h * 4],
        };
        let base = image();
        let mut frame = image();
        let limit = crate::pipeline::MOTION_THRESHOLD;
        // A partial corner, then progressively more 32x32 blocks. No sampling:
        // even the very last pixel must be detected, but alpha is not a change.
        frame.bgra[w * h * 4 - 1] = 255;
        assert_eq!(dirty_area_lower_bound(&frame, Some(&base), limit), 0.);
        frame.bgra[w * h * 4 - 4] = 4;
        assert_eq!(dirty_area_lower_bound(&frame, Some(&base), limit), 84. / (w * h) as f32);
        for x in (0..w).step_by(32) {
            frame.bgra[x * 4] = 100;
            let full = dirty_area_lower_bound(&frame, Some(&base), 1.);
            let fast = dirty_area_lower_bound(&frame, Some(&base), limit);
            assert!(fast <= full);
            if full <= limit { assert_eq!(fast, full); }
            else { assert!(fast > limit); }
        }
    }

    #[test]
    fn detects_rgb_changes_but_ignores_alpha() {
        let original = CapturedFrame {
            width: 64,
            height: 64,
            source_width: 64,
            source_height: 64,
            bgra: vec![0; 64 * 64 * 4],
        };
        let mut next = CapturedFrame {
            width: 64,
            height: 64,
            source_width: 64,
            source_height: 64,
            bgra: original.bgra.clone(),
        };
        next.bgra[3] = 255;
        assert_eq!(dirty_area_lower_bound(&next, Some(&original), 0.02), 0.0);
        next.bgra[0] = 255;
        assert_eq!(dirty_area_lower_bound(&next, Some(&original), 0.02), 0.25);
        assert_eq!(dirty_area_lower_bound(&next, None, 0.02), 1.0);
        next.bgra[64 * 64 * 4 - 2] = 255;
        // Exact threshold is still a small update, so the last block matters.
        assert_eq!(dirty_area_lower_bound(&next, Some(&original), 0.25), 0.5);
        assert_eq!(dirty_area_lower_bound(&next, Some(&original), 0.02), 0.25);
        let resized = resize_frame(&original, 32, 32);
        assert_eq!(
            (resized.width, resized.height, resized.bgra.len()),
            (32, 32, 4096)
        );
    }

    #[test]
    fn fast_resize_preserves_colors_for_2x2_and_1080p_to_720p() {
        // Exact 2x2 box downscale: 4 pixels averaging to (40, 80, 120, 255).
        let mut src = CapturedFrame {
            width: 4,
            height: 4,
            source_width: 4,
            source_height: 4,
            bgra: vec![0; 4 * 4 * 4],
        };
        for y in 0..4 {
            for x in 0..4 {
                let off = (y * 4 + x) * 4;
                src.bgra[off] = 40;
                src.bgra[off + 1] = 80;
                src.bgra[off + 2] = 120;
                src.bgra[off + 3] = 255;
            }
        }
        let half = resize_frame(&src, 2, 2);
        assert_eq!((half.width, half.height), (2, 2));
        for px in half.bgra.chunks_exact(4) {
            assert_eq!(px, &[40, 80, 120, 255]);
        }

        // Fixed-point bilinear 1920x1080 -> 1280x720 solid color check.
        let mut hd = CapturedFrame {
            width: 1920,
            height: 1080,
            source_width: 1920,
            source_height: 1080,
            bgra: vec![0; 1920 * 1080 * 4],
        };
        for px in hd.bgra.chunks_exact_mut(4) {
            px[0] = 33;
            px[1] = 144;
            px[2] = 221;
            px[3] = 255;
        }
        let down = resize_frame(&hd, 1280, 720);
        assert_eq!((down.width, down.height, down.bgra.len()), (1280, 720, 1280 * 720 * 4));
        for px in [0, 640 * 360 * 4, (1280 * 720 - 1) * 4] {
            assert_eq!(&down.bgra[px..px + 4], &[33, 144, 221, 255]);
        }

        // Reusable parallel BGRA->I420 conversion matches studio-swing BT.601 across all 4 stripes.
        let mut yuv = ReusableYuvBuffer::default();
        let black = CapturedFrame {
            width: 1920,
            height: 1080,
            source_width: 1920,
            source_height: 1080,
            bgra: vec![0; 1920 * 1080 * 4],
        };
        yuv.fill_from_bgra(&black);
        assert_eq!(yuv.dimensions(), (1920, 1080));
        assert_eq!(yuv.strides(), (1920, 960, 960));
        assert!(yuv.y().iter().all(|&v| v == 16));
        assert!(yuv.u().iter().all(|&v| v == 128));
        assert!(yuv.v().iter().all(|&v| v == 128));

        let white = CapturedFrame {
            width: 1920,
            height: 1080,
            source_width: 1920,
            source_height: 1080,
            bgra: vec![255; 1920 * 1080 * 4],
        };
        yuv.fill_from_bgra(&white);
        assert!(yuv.y().iter().all(|&v| v == 235));
        assert!(yuv.u().iter().all(|&v| v == 128));
        assert!(yuv.v().iter().all(|&v| v == 128));
    }

    #[test]
    fn avx2_bgra_to_i420_matches_scalar_bit_exact_and_tail_safe() {
        // 30x14 exercises both 8-pixel AVX2 chunks and odd-pair scalar tail (<4 pairs).
        let (w, h) = (30usize, 14usize);
        let mut bgra = vec![0u8; w * h * 4];
        for y in 0..h {
            for x in 0..w {
                let off = (y * w + x) * 4;
                bgra[off] = ((x * 37 + y * 91 + 13) & 0xff) as u8;
                bgra[off + 1] = ((x * 113 + y * 29 + 77) & 0xff) as u8;
                bgra[off + 2] = ((x * 197 + y * 53 + 211) & 0xff) as u8;
                bgra[off + 3] = 255;
            }
        }
        let frame = CapturedFrame { width: w, height: h, source_width: w, source_height: h, bgra };
        let mut yuv_avx = ReusableYuvBuffer::default();
        yuv_avx.fill_from_bgra(&frame);
        let mut expected_y = vec![0u8; w * h];
        let mut expected_u = vec![0u8; (w / 2) * (h / 2)];
        let mut expected_v = vec![0u8; (w / 2) * (h / 2)];
        let src = &frame.bgra;
        for y2 in 0..(h / 2) {
            for x2 in 0..(w / 2) {
                let x = x2 * 2;
                let s0 = (y2 * 2 * w + x) * 4;
                let s1 = ((y2 * 2 + 1) * w + x) * 4;
                let (b00, g00, r00) = (src[s0] as i32, src[s0 + 1] as i32, src[s0 + 2] as i32);
                let (b01, g01, r01) = (src[s0 + 4] as i32, src[s0 + 5] as i32, src[s0 + 6] as i32);
                let (b10, g10, r10) = (src[s1] as i32, src[s1 + 1] as i32, src[s1 + 2] as i32);
                let (b11, g11, r11) = (src[s1 + 4] as i32, src[s1 + 5] as i32, src[s1 + 6] as i32);
                expected_y[y2 * 2 * w + x] = (((66 * r00 + 129 * g00 + 25 * b00 + 128) >> 8) + 16) as u8;
                expected_y[y2 * 2 * w + x + 1] = (((66 * r01 + 129 * g01 + 25 * b01 + 128) >> 8) + 16) as u8;
                expected_y[(y2 * 2 + 1) * w + x] = (((66 * r10 + 129 * g10 + 25 * b10 + 128) >> 8) + 16) as u8;
                expected_y[(y2 * 2 + 1) * w + x + 1] = (((66 * r11 + 129 * g11 + 25 * b11 + 128) >> 8) + 16) as u8;
                let r = (r00 + r01 + r10 + r11 + 2) >> 2;
                let g = (g00 + g01 + g10 + g11 + 2) >> 2;
                let b = (b00 + b01 + b10 + b11 + 2) >> 2;
                expected_u[y2 * (w / 2) + x2] = (((-38 * r - 74 * g + 112 * b + 128) >> 8) + 128) as u8;
                expected_v[y2 * (w / 2) + x2] = (((112 * r - 94 * g - 18 * b + 128) >> 8) + 128) as u8;
            }
        }
        assert_eq!(yuv_avx.y(), expected_y.as_slice());
        assert_eq!(yuv_avx.u(), expected_u.as_slice());
        assert_eq!(yuv_avx.v(), expected_v.as_slice());
    }

    #[test]
    fn auto_capture_selection_handles_opengl_and_black_swapchain() {
        assert_eq!(choose_print_mode(141.3, 15.6, 85.0, 85.0, 0.5), LayerCaptureMode::PrintFull);
        assert_eq!(choose_print_mode(22.0, 34.0, 90.0, 90.0, 0.2), LayerCaptureMode::PrintClient);
        assert_eq!(choose_print_mode(14.0, 42.0, 2.5, 92.0, 90.0), LayerCaptureMode::PrintFull);
        assert_eq!(choose_print_mode(42.0, 14.0, 92.0, 2.5, 90.0), LayerCaptureMode::PrintClient);
        assert!(accept_window_dc(1.4, 21.0, 88.0, 88.0, 0.5, false));
        assert!(!accept_window_dc(1.0, 30.0, 0.0, 88.0, 88.0, true));
        assert!(!accept_window_dc(12.0, 20.0, 88.0, 88.0, 0.0, false));
        assert!(!accept_window_dc(1.4, 21.0, 50.0, 88.0, 40.0, true));
        // Active motion spanning PrintClient/PrintFull (40-90 ms) keeps fast WindowDc when coverage matches.
        assert!(accept_window_dc(5.9, 23.0, 99.0, 98.5, 24.0, true));
        assert!(!accept_window_dc(5.9, 23.0, 99.0, 98.5, 24.0, false));
        assert!(!should_demote_window_dc(85.0, 85.0, 45.3, Some(0.4), Some(45.0)));
        assert!(should_demote_window_dc(85.0, 85.0, 45.3, Some(42.0), Some(0.2)));
        assert!(!should_demote_window_dc(99.0, 98.0, 22.0, Some(21.0), Some(5.2)));
        assert!(should_demote_window_dc(0.0, 85.0, 85.0, None, None));
    }
}
