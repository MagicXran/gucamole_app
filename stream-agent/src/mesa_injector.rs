#[cfg(test)]
use std::collections::BTreeMap;
#[cfg(test)]
use std::path::Path;

#[cfg(test)]
use crate::capabilities::{recommended_mesa_threads, TIER_CPU_WARP_SOFT};

/// 为纯 CPU Windows Server 上的 OpenGL CAE 应用生成 Mesa3D llvmpipe 注入环境变量
#[cfg(test)]
pub fn build_app_launch_env(
    effective_tier: &str,
    logical_cores: u32,
    active_sessions: u32,
    mesa_dir: Option<&Path>,
    existing_path: &str,
) -> BTreeMap<String, String> {
    let mut env = BTreeMap::new();
    if effective_tier != TIER_CPU_WARP_SOFT {
        return env;
    }
    let threads = recommended_mesa_threads(logical_cores, active_sessions);
    env.insert("GALLIUM_DRIVER".to_string(), "llvmpipe".to_string());
    env.insert("LP_NUM_THREADS".to_string(), threads.to_string());
    env.insert("MESA_GL_VERSION_OVERRIDE".to_string(), "4.5".to_string());
    env.insert("MESA_GLSL_VERSION_OVERRIDE".to_string(), "450".to_string());
    if let Some(dir) = mesa_dir {
        let dir_str = dir.to_string_lossy();
        if !dir_str.is_empty() {
            env.insert("PATH".to_string(), format!("{};{}", dir_str, existing_path));
        }
    }
    env
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::capabilities::TIER_GPU_HW_ZEROCOPY;

    #[test]
    fn test_gpu_tier_does_not_inject_mesa() {
        let env = build_app_launch_env(TIER_GPU_HW_ZEROCOPY, 16, 1, Some(Path::new("C:\\Mesa")), "C:\\Windows");
        assert!(env.is_empty());
    }

    #[test]
    fn test_cpu_tier_injects_mesa_llvmpipe() {
        let env = build_app_launch_env(TIER_CPU_WARP_SOFT, 16, 4, Some(Path::new("C:\\Mesa")), "C:\\Windows");
        assert_eq!(env.get("GALLIUM_DRIVER").map(String::as_str), Some("llvmpipe"));
        // Reserves 2 cores for capture/encode: (16 - 2) / 4 = 3
        assert_eq!(env.get("LP_NUM_THREADS").map(String::as_str), Some("3"));
        assert!(env.get("PATH").unwrap().starts_with("C:\\Mesa;"));
        let env12 = build_app_launch_env(TIER_CPU_WARP_SOFT, 12, 2, None, "C:\\Windows");
        assert_eq!(env12.get("LP_NUM_THREADS").map(String::as_str), Some("5"));
    }
}
