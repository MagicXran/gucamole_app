//! Offline independent-frame benchmark: 300 headerless 1920x1080 BGRA frames
//! in display order (top row first). No capture, network or display in timing.
//! cargo run --release --features rgb-lz4 --example rgb_replay -- motion.bgra
//! Add --bottom-up for GL rows, then optionally --export FILE to create a
//! private replay (u32 LE length + actual packet, repeated 300 times).

#[cfg(not(feature = "rgb-lz4"))]
fn main() {
    eprintln!("Enable rgb-lz4 for this experiment");
    std::process::exit(2);
}

#[cfg(feature = "rgb-lz4")]
#[path = "../src/rgb.rs"]
#[allow(dead_code)]
mod rgb;

#[cfg(feature = "rgb-lz4")]
fn main() -> Result<(), Box<dyn std::error::Error>> {
    use std::{
        env, fs,
        io::{Read, Write},
        time::Instant,
    };
    let mut args = env::args_os().skip(1).peekable();
    let mut input = fs::File::open(args.next().ok_or("expected motion.bgra")?)?;
    let flip = args.next_if(|s| s == "--bottom-up").is_some();
    let path = if args.next_if(|s| s == "--export").is_some() {
        Some(args.next().ok_or("missing export path")?)
    } else {
        None
    };
    if args.next().is_some() {
        return Err("unexpected argument".into());
    }
    if input.metadata()?.len() != (FRAME * 300) as u64 {
        return Err("expected 300 complete BGRA frames".into());
    }
    let mut frames = vec![0u8; FRAME * 300];
    input.read_exact(&mut frames)?;
    if flip {
        for frame in frames.chunks_exact_mut(FRAME) {
            let (top, bottom) = frame.split_at_mut(FRAME / 2);
            for (a, b) in top
                .chunks_exact_mut(1920 * 4)
                .zip(bottom.rchunks_exact_mut(1920 * 4))
            {
                a.swap_with_slice(b);
            }
        }
    }
    let mut previous = None;
    let mut repeats = 0;
    for frame in frames.chunks_exact(FRAME) {
        if previous == Some(frame) {
            repeats += 1;
        }
        previous = Some(frame);
    }
    println!("{{\"frames\":300,\"identical_adjacent_bgra\":{repeats}}}");
    let mut encoder = rgb::Encoder::new();
    encoder.enable_lz4();
    let mut failed = repeats > 0;
    let mut export = path.map(fs::File::create_new).transpose()?;
    let mut max_error = 0;
    let mut sizes = Vec::new();
    for (i, frame) in frames.chunks_exact(FRAME).enumerate() {
        let packet = encoder.packet((i + 1) as u32, frame)?;
        let error = verify(&packet, frame, i + 1)?;
        max_error = max_error.max(error);
        if let Some(file) = &mut export {
            file.write_all(&(packet.len() as u32).to_le_bytes())?;
            file.write_all(&packet)?;
        }
        sizes.push(packet.len());
    }
    drop(export);
    let over = sizes.iter().filter(|&&n| n > 1_458_333).count();
    let mean = sizes.iter().sum::<usize>() as f64 / 300.0;
    sizes.sort_unstable();
    println!(
        "{}",
        serde_json::json!({
            "reference":false, "max_rgb_error":max_error, "bottom_up_input":flip,
            "oversize":over,
            "payload_mbps_at_60":mean*8.0*60.0/1e6,
            "bytes_p95":sizes[284],"bytes_p99":sizes[296],"bytes_max":sizes[299]
        })
    );
    failed |= max_error > 2 || over > 0;
    for run in 1..=3 {
        let mut times = Vec::with_capacity(300);
        let start = Instant::now();
        for (i, frame) in frames.chunks_exact(FRAME).enumerate() {
            let t = Instant::now();
            let packet = encoder.packet((i + 1) as u32, frame)?;
            std::hint::black_box(packet);
            times.push(t.elapsed().as_secs_f64() * 1000.0);
        }
        let fps = 300.0 / start.elapsed().as_secs_f64();
        times.sort_unstable_by(f64::total_cmp);
        let ok = times[284] <= 10.0 && times[296] <= 1000.0 / 60.0 && fps >= 70.0;
        failed |= !ok;
        println!(
            "{}",
            serde_json::json!({
                "reference":false,"run":run,"fps":fps,"p50_ms":times[149],
                "p95_ms":times[284],"p99_ms":times[296],"max_ms":times[299],"timing_pass":ok
            })
        );
    }
    if failed {
        return Err("repeated input or failed offline threshold; inspect JSON results".into());
    }
    Ok(())
}

#[cfg(feature = "rgb-lz4")]
const FRAME: usize = 1920 * 1080 * 4;

// Check the actual packed bytes outside the timed pass.
#[cfg(feature = "rgb-lz4")]
fn verify(packet: &[u8], frame: &[u8], id: usize) -> Result<u8, &'static str> {
    extern "C" {
        fn LZ4_decompress_safe(src: *const u8, dst: *mut u8, len: i32, cap: i32) -> i32;
        fn rgb_decode(scratch: *mut u32, input: *mut u8, size: i32) -> i32;
    }
    const MODE: usize = FRAME / 64;
    if packet.len() < 9
        || packet.len() > i32::MAX as usize
        || packet[..4] != (id as u32).to_le_bytes()
    {
        return Err("bad frame header");
    }
    let len = u32::from_le_bytes(packet[4..8].try_into().unwrap()) as usize;
    if !(MODE + 1..=FRAME / 16 * 17).contains(&len) {
        return Err("invalid unpacked size");
    }
    let mut raw = vec![0u8; len];
    // SAFETY: both buffers are disjoint and their checked lengths fit in i32.
    let n = unsafe {
        LZ4_decompress_safe(
            packet[8..].as_ptr(),
            raw.as_mut_ptr(),
            (packet.len() - 8) as i32,
            len as i32,
        )
    };
    if n != len as i32 {
        return Err("decompression failed");
    }
    let mut rgba = vec![0u32; FRAME / 4 * 5 / 4];
    // SAFETY: the native decoder uses N pixels plus N/4 scratch pixels.
    if unsafe { rgb_decode(rgba.as_mut_ptr(), raw.as_mut_ptr(), n) } != 0 {
        return Err("native decoder failed");
    }
    let mut error = 0;
    for (pixel, src) in rgba.iter().zip(frame.chunks_exact(4)) {
        let rgb = pixel.to_le_bytes();
        for c in 0..3 {
            error = error.max(rgb[2 - c].abs_diff(src[c]));
        }
    }
    Ok(error)
}

#[cfg(all(test, feature = "rgb-lz4"))]
#[test]
fn check_sequence_and_rgb_after_packing() {
    let mut encoder = rgb::Encoder::new();
    encoder.enable_lz4();
    let mut bgra = [21, 45, 230, 255].repeat(FRAME / 4);
    let packet = encoder.packet(7, &bgra).unwrap();
    assert_eq!(verify(&packet, &bgra, 7), Ok(0));
    assert_eq!(verify(&packet, &bgra, 6), Err("bad frame header"));
    assert!(verify(&packet[..8], &bgra, 7).is_err());
    bgra[FRAME - 4] += 3;
    assert_eq!(verify(&packet, &bgra, 7), Ok(3));
}
