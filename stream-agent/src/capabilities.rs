use serde::{Deserialize, Serialize};

pub const TIER_GPU_HW_ZEROCOPY: &str = "GPU_HW_ZEROCOPY";
pub const TIER_GPU_RENDER_CPU_ENC: &str = "GPU_RENDER_CPU_ENC";
pub const TIER_CPU_WARP_SOFT: &str = "CPU_WARP_SOFT";

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct GpuAdapterInfo {
    pub name: String,
    pub vendor_id: u32,
    pub is_software: bool,
    pub vram_total_mb: u64,
    pub vram_free_mb: u64,
    pub hw_encoders: Vec<String>,
    pub nvenc_max_sessions: u32,
    pub nvenc_active_sessions: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CpuFallbackCapabilities {
    pub warp_dx12: bool,
    pub mesa_llvmpipe_gl45: bool,
    pub simd: Vec<String>,
    pub logical_cores: u32,
    pub cpu_usage_percent: f32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct NodeCapabilities {
    pub streaming_supported: bool,
    pub os_edition: String,
    #[serde(default)]
    pub os_build: u32,
    pub session_mode: String,
    pub max_tier: String,
    #[serde(default)]
    pub wgc_window_supported: bool,
    #[serde(default)]
    pub wgc_borderless_supported: bool,
    #[serde(default)]
    pub recommended_capture_backend: String,
    #[serde(default)]
    pub recommended_mesa_threads: u32,
    pub gpu_adapters: Vec<GpuAdapterInfo>,
    pub cpu_fallback_ready: CpuFallbackCapabilities,
}

pub fn supports_wgc_window(build: u32) -> bool {
    build >= 18362
}

pub fn supports_wgc_cursor_toggle(build: u32) -> bool {
    build >= 19041
}

pub fn supports_wgc_borderless(build: u32) -> bool {
    build >= 20348
}

/// Select the preferred window capture backend for video/hybrid streaming.
/// `auto` enables WindowDc -> WGC -> PrintClient/Full probing only on Windows Server 2022+ (`>= 20348`)
/// builds compiled with `wgc-window`, keeping Server 2019 (`17763`) on the verified GDI fallback.
pub fn recommended_capture_backend(
    build: u32,
    wgc_compiled: bool,
    env_override: Option<&str>,
) -> &'static str {
    match env_override.map(|s| s.trim().to_ascii_lowercase()).as_deref() {
        Some("gdi") | Some("window") => "gdi",
        Some("wgc") if wgc_compiled && supports_wgc_window(build) => "wgc",
        Some("wgc") => "gdi",
        _ if wgc_compiled && supports_wgc_borderless(build) => "auto",
        _ => "gdi",
    }
}

/// Reserves 2 logical cores for capture/encode/OS scheduling before dividing the rest across sessions.
pub fn recommended_mesa_threads(logical_cores: u32, active_sessions: u32) -> u32 {
    let budget = logical_cores.saturating_sub(2).max(1);
    compute_mesa_thread_quota(budget, active_sessions)
}

#[cfg(windows)]
pub fn windows_build_number() -> u32 {
    #[repr(C)]
    struct OsVersionInfoW {
        os_version_info_size: u32,
        major_version: u32,
        minor_version: u32,
        build_number: u32,
        platform_id: u32,
        csd_version: [u16; 128],
    }
    #[link(name = "ntdll")]
    extern "system" {
        fn RtlGetVersion(lp_version_information: *mut OsVersionInfoW) -> i32;
    }
    let mut info = OsVersionInfoW {
        os_version_info_size: std::mem::size_of::<OsVersionInfoW>() as u32,
        major_version: 0,
        minor_version: 0,
        build_number: 0,
        platform_id: 0,
        csd_version: [0; 128],
    };
    unsafe {
        if RtlGetVersion(&mut info) == 0 {
            info.build_number
        } else {
            0
        }
    }
}

#[cfg(not(windows))]
pub fn windows_build_number() -> u32 {
    0
}

/// 计算纯 CPU 节点 Mesa llvmpipe 单会话安全线程数：min(8, 逻辑核数 / 并发会话数)，至少为 1。
pub fn compute_mesa_thread_quota(logical_cores: u32, active_sessions: u32) -> u32 {
    let sessions = active_sessions.max(1);
    let per_session = (logical_cores.max(1)) / sessions;
    per_session.clamp(1, 8)
}

/// 根据探测到的物理 GPU 与硬件编码器槽位判定节点最高运行档位。
pub fn determine_max_tier(adapters: &[GpuAdapterInfo]) -> String {
    let mut has_hw_gpu = false;
    let mut has_hw_enc_slot = false;
    for adapter in adapters {
        if adapter.is_software {
            continue;
        }
        has_hw_gpu = true;
        if !adapter.hw_encoders.is_empty()
            && (adapter.nvenc_max_sessions == 0
                || adapter.nvenc_active_sessions < adapter.nvenc_max_sessions)
        {
            has_hw_enc_slot = true;
        }
    }
    if has_hw_gpu && has_hw_enc_slot {
        TIER_GPU_HW_ZEROCOPY.to_string()
    } else if has_hw_gpu {
        TIER_GPU_RENDER_CPU_ENC.to_string()
    } else {
        TIER_CPU_WARP_SOFT.to_string()
    }
}

// Some Server 2019 RDS sessions expose WARP without DXGI_ADAPTER_FLAG_SOFTWARE.
fn is_basic_render_driver(vendor: u32, name: &str) -> bool {
    vendor == 0x1414 && name.trim().eq_ignore_ascii_case("Microsoft Basic Render Driver")
}

#[cfg(windows)]
pub fn probe_host_capabilities(mesa_dir: Option<&std::path::Path>) -> NodeCapabilities {
    use std::ffi::OsStr;
    use std::os::windows::ffi::OsStrExt;
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::FreeLibrary;
    use windows::Win32::Graphics::Dxgi::{
        CreateDXGIFactory1, IDXGIFactory1, DXGI_ADAPTER_FLAG_SOFTWARE,
    };
    use windows::Win32::System::LibraryLoader::LoadLibraryW;

    fn dll_available(name: &str) -> bool {
        let wide: Vec<u16> = OsStr::new(name).encode_wide().chain(Some(0)).collect();
        unsafe {
            if let Ok(hmod) = LoadLibraryW(PCWSTR(wide.as_ptr())) {
                let _ = FreeLibrary(hmod);
                true
            } else {
                false
            }
        }
    }

    let has_nvenc = dll_available("nvEncodeAPI64.dll");
    let has_amf = dll_available("amfrt64.dll");
    let has_qsv = dll_available("libmfxhw64.dll") || dll_available("libvpl.dll");
    let has_warp = dll_available("d3d10warp.dll");

    let mut adapters = Vec::new();
    unsafe {
        if let Ok(factory) = CreateDXGIFactory1::<IDXGIFactory1>() {
            let mut idx = 0u32;
            while let Ok(adapter) = factory.EnumAdapters1(idx) {
                idx += 1;
                if let Ok(desc) = adapter.GetDesc1() {
                    let is_software = (desc.Flags & (DXGI_ADAPTER_FLAG_SOFTWARE.0 as u32)) != 0;
                    if is_software {
                        continue;
                    }
                    let end = desc
                        .Description
                        .iter()
                        .position(|&c| c == 0)
                        .unwrap_or(desc.Description.len());
                    let name = String::from_utf16_lossy(&desc.Description[..end]);
                    if is_basic_render_driver(desc.VendorId, &name) {
                        continue;
                    }
                    let vram_total_mb = (desc.DedicatedVideoMemory as u64) / (1024 * 1024);

                    let mut hw_encoders = Vec::new();
                    let mut nvenc_max = 0u32;
                    match desc.VendorId {
                        0x10DE if has_nvenc => {
                            hw_encoders.push("h264_nvenc".to_string());
                            hw_encoders.push("hevc_nvenc".to_string());
                            hw_encoders.push("yuv444".to_string());
                            // 消费级 GeForce 默认 8 路硬编上限；工作站/数据中心卡无限制 (999)
                            let lower = name.to_ascii_lowercase();
                            nvenc_max = if lower.contains("geforce") {
                                8
                            } else {
                                999
                            };
                        }
                        0x1002 if has_amf => {
                            hw_encoders.push("h264_amf".to_string());
                            hw_encoders.push("hevc_amf".to_string());
                        }
                        0x8086 if has_qsv => {
                            hw_encoders.push("h264_qsv".to_string());
                        }
                        _ => {}
                    }

                    adapters.push(GpuAdapterInfo {
                        name,
                        vendor_id: desc.VendorId,
                        is_software: false,
                        vram_total_mb,
                        vram_free_mb: vram_total_mb,
                        hw_encoders,
                        nvenc_max_sessions: nvenc_max,
                        nvenc_active_sessions: 0,
                    });
                }
            }
        }
    }

    let logical_cores = std::thread::available_parallelism()
        .map(|n| n.get() as u32)
        .unwrap_or(4);

    let mut simd = Vec::new();
    #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
    {
        if std::arch::is_x86_feature_detected!("avx2") {
            simd.push("AVX2".to_string());
        }
        if std::arch::is_x86_feature_detected!("avx512f") {
            simd.push("AVX512".to_string());
        }
    }

    let mesa_ready = mesa_dir
        .map(|d| d.join("opengl32.dll").exists())
        .unwrap_or(false);
    let max_tier = determine_max_tier(&adapters);

    let os_build = windows_build_number();
    let wgc_compiled = cfg!(all(windows, feature = "wgc-window"));
    let capture_backend = recommended_capture_backend(
        os_build,
        wgc_compiled,
        std::env::var("PORTAL_STREAM_CAPTURE").ok().as_deref(),
    );
    let mesa_threads = recommended_mesa_threads(logical_cores, 1);

    NodeCapabilities {
        streaming_supported: true,
        os_edition: "Windows".to_string(),
        os_build,
        session_mode: "rdsh_multisession".to_string(),
        max_tier,
        wgc_window_supported: supports_wgc_window(os_build),
        wgc_borderless_supported: supports_wgc_borderless(os_build),
        recommended_capture_backend: capture_backend.to_string(),
        recommended_mesa_threads: mesa_threads,
        gpu_adapters: adapters,
        cpu_fallback_ready: CpuFallbackCapabilities {
            warp_dx12: has_warp,
            mesa_llvmpipe_gl45: mesa_ready,
            simd,
            logical_cores,
            cpu_usage_percent: 0.0,
        },
    }
}

#[cfg(not(windows))]
pub fn probe_host_capabilities(_mesa_dir: Option<&std::path::Path>) -> NodeCapabilities {
    let logical_cores = std::thread::available_parallelism()
        .map(|n| n.get() as u32)
        .unwrap_or(4);
    NodeCapabilities {
        streaming_supported: true,
        os_edition: "Linux".to_string(),
        os_build: 0,
        session_mode: "headless_xorg".to_string(),
        max_tier: TIER_CPU_WARP_SOFT.to_string(),
        wgc_window_supported: false,
        wgc_borderless_supported: false,
        recommended_capture_backend: "x11".to_string(),
        recommended_mesa_threads: recommended_mesa_threads(logical_cores, 1),
        gpu_adapters: vec![],
        cpu_fallback_ready: CpuFallbackCapabilities {
            warp_dx12: false,
            mesa_llvmpipe_gl45: true,
            simd: vec![],
            logical_cores,
            cpu_usage_percent: 0.0,
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn basic_render_driver_is_not_a_hardware_slot() {
        assert!(is_basic_render_driver(5140, "Microsoft Basic Render Driver"));
        assert!(!is_basic_render_driver(5140, "Microsoft other adapter"));
        assert!(!is_basic_render_driver(0x10de, "Microsoft Basic Render Driver"));
    }

    #[test]
    fn test_determine_max_tier_cpu_only() {
        assert_eq!(determine_max_tier(&[]), TIER_CPU_WARP_SOFT);
    }

    #[test]
    fn test_determine_max_tier_nvenc_cap_overflow() {
        let adapter = GpuAdapterInfo {
            name: "NVIDIA GeForce RTX 4090".into(),
            vendor_id: 0x10DE,
            is_software: false,
            vram_total_mb: 24576,
            vram_free_mb: 16000,
            hw_encoders: vec!["h264_nvenc".into()],
            nvenc_max_sessions: 8,
            nvenc_active_sessions: 8,
        };
        assert_eq!(determine_max_tier(&[adapter]), TIER_GPU_RENDER_CPU_ENC);
    }

    #[test]
    fn test_mesa_thread_quota() {
        assert_eq!(compute_mesa_thread_quota(32, 2), 8);
        assert_eq!(compute_mesa_thread_quota(16, 4), 4);
        assert_eq!(compute_mesa_thread_quota(4, 8), 1);
        // 12-core Server 2022 reserves 2 cores for capture/encode.
        assert_eq!(recommended_mesa_threads(12, 1), 8);
        assert_eq!(recommended_mesa_threads(12, 2), 5);
        assert_eq!(recommended_mesa_threads(12, 3), 3);
    }

    #[test]
    fn test_os_build_capture_dispatch() {
        assert!(!supports_wgc_window(17763));
        assert!(supports_wgc_window(18362));
        assert!(!supports_wgc_borderless(17763));
        assert!(supports_wgc_borderless(20348));
        assert_eq!(recommended_capture_backend(17763, true, None), "gdi");
        assert_eq!(recommended_capture_backend(20348, true, None), "auto");
        assert_eq!(recommended_capture_backend(20348, false, None), "gdi");
        assert_eq!(recommended_capture_backend(20348, true, Some("gdi")), "gdi");
        assert_eq!(recommended_capture_backend(20348, true, Some("auto")), "auto");
        assert_eq!(recommended_capture_backend(17763, true, Some("wgc")), "gdi");
        assert_eq!(recommended_capture_backend(19041, true, Some("wgc")), "wgc");
    }
}
