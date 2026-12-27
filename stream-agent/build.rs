fn main() {
    #[cfg(feature = "rgb-temporal")]
    build_temporal();
    #[cfg(any(feature = "jpeg-xs", feature = "rgb-lz4"))]
    use std::{env, path::PathBuf};
    #[cfg(any(feature = "jpeg-xs", feature = "rgb-lz4"))]
    {
        println!("cargo:rerun-if-changed=native/rgb.c");
        cc::Build::new().file("native/rgb.c").compile("portal_rgb_lab");
        #[cfg(feature = "rgb-lz4")]
        {
            println!("cargo:rerun-if-env-changed=PDE_LZ4_DIR");
            let dir = PathBuf::from(env::var_os("PDE_LZ4_DIR").expect("Set PDE_LZ4_DIR to lz4-1.10.0/lib"));
            println!("cargo:rerun-if-changed={}", dir.join("lz4.c").display());
            println!("cargo:rerun-if-changed={}", dir.join("lz4.h").display());
            cc::Build::new().file(dir.join("lz4.c")).compile("portal_lz4_lab");
        }
    }
    #[cfg(feature = "jpeg-xs")]
    {
        println!("cargo:rerun-if-env-changed=SVT_JXS_INCLUDE");
        println!("cargo:rerun-if-env-changed=SVT_JXS_LIB");
        println!("cargo:rerun-if-changed=native/jpeg_xs.c");
        let include = PathBuf::from(env::var_os("SVT_JXS_INCLUDE").expect("Set SVT_JXS_INCLUDE"));
        let lib = PathBuf::from(env::var_os("SVT_JXS_LIB").expect("Set SVT_JXS_LIB"));
        println!("cargo:rerun-if-changed={}", include.display());
        println!("cargo:rerun-if-changed={}", lib.join("SvtJpegxs.lib").display());
        cc::Build::new().file("native/jpeg_xs.c").include(include).compile("portal_xs");
        println!("cargo:rustc-link-search=native={}", lib.display());
        println!("cargo:rustc-link-lib=static=SvtJpegxs");
    }
}

#[cfg(feature = "rgb-temporal")]
fn build_temporal() {
    use std::{env, fs, path::PathBuf};
    println!("cargo:rerun-if-env-changed=PDE_BROTLI_DIR");
    let root = PathBuf::from(env::var_os("PDE_BROTLI_DIR").expect("Set PDE_BROTLI_DIR to Brotli 1.2.0/c"));
    let mask = "../scripts/pde_wasm/temporal_mask.c";
    println!("cargo:rerun-if-changed={mask}");
    println!("cargo:rerun-if-changed={}", root.display());
    let mut build = cc::Build::new();
    build.include(root.join("include")).file(mask);
    for dir in ["common", "enc"] {
        let mut sources: Vec<_> = fs::read_dir(root.join(dir)).expect("Brotli sources missing")
            .map(|entry| entry.expect("Brotli file").path())
            .filter(|path| path.extension().is_some_and(|e| e == "c")).collect();
        sources.sort();
        build.files(sources);
    }
    build.compile("portal_temporal");
}
