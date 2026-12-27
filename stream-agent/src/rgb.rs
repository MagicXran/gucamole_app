const W: usize = 1920;
const H: usize = 1080;
const N: usize = W * H;
const LIMIT: usize = N * 17 / 4;

extern "C" {
    fn rgb_encode(src: *const u32, scratch: *mut u32, out: *mut u8, size: i32) -> i32;
    #[cfg(test)]
    fn rgb_decode(scratch: *mut u32, input: *mut u8, size: i32) -> i32;
    fn rgb_reference(src: *const u32, base: *const u32, out: *mut u8, size: i32) -> i32;
    #[cfg(feature = "rgb-lz4")]
    fn LZ4_compress_default(src: *const u8, dst: *mut u8, len: i32, cap: i32) -> i32;
    #[cfg(all(test, feature = "rgb-lz4"))]
    fn LZ4_decompress_safe(src: *const u8, dst: *mut u8, len: i32, cap: i32) -> i32;
}

pub struct Encoder {
    scratch: Vec<u32>,
    bytes: Vec<u8>,
    packed: Option<Vec<u8>>,
}

impl Encoder {
    pub fn new() -> Self {
        Self { scratch: vec![0; N + N / 4], bytes: vec![0; LIMIT], packed: None }
    }

    pub fn enable_lz4(&mut self) {
        assert!(cfg!(feature = "rgb-lz4"), "build with --features rgb-lz4");
        self.packed = Some(vec![0; LIMIT]);
    }

    #[cfg(any(test, feature = "rgb-timing"))]
    pub fn last_mode(&self) -> u8 { self.bytes[MODE_OFFSET] }

    pub fn packet(&mut self, id: u32, bgra: &[u8]) -> Result<Vec<u8>, String> {
        let len = self.encode(bgra)?.len();
        self.pack(id, len)
    }

    pub fn key_packet(&mut self, id: u32, src: &[u8]) -> Result<(Vec<u8>, bool), String> {
        if id == 0 { return Err("Invalid RGB key sequence".into()); }
        let len = self.encode(src)?.len();
        let lossless = self.bytes[MODE_OFFSET] == 132;
        if lossless {
            self.bytes[MODE_OFFSET] = if id == 1 { 135 } else { 136 };
            if id > 1 { self.bytes[..4].copy_from_slice(&id.to_le_bytes()); }
        }
        Ok((self.pack(id, len)?, lossless))
    }

    pub fn reference_packet(&mut self, id: u32, src: &[u8], key_id: u32, base: &[u8]) -> Result<Vec<u8>, String> {
        if src.len() != N*4 || base.len() != N*4 || key_id == 0 || id <= key_id {
            return Err("Invalid reference frame geometry or sequence".into());
        }
        if !src.as_ptr().cast::<u32>().is_aligned() || !base.as_ptr().cast::<u32>().is_aligned() {
            return Err("Unaligned BGRA reference".into());
        }
        let n = unsafe { rgb_reference(src.as_ptr().cast(), base.as_ptr().cast(),
            self.bytes.as_mut_ptr(), LIMIT as i32) };
        if n == 0 { return self.packet(id, src); }
        if !(1..=LIMIT as i32).contains(&n) { return Err("Reference encode failed".into()); }
        self.bytes[..4].copy_from_slice(&key_id.to_le_bytes());
        self.pack(id, n as usize)
    }

    fn pack(&mut self, id: u32, len: usize) -> Result<Vec<u8>, String> {
        let mut payload = &self.bytes[..len];
        #[cfg(feature = "rgb-lz4")]
        if let Some(out) = self.packed.as_mut() {
            out[..4].copy_from_slice(&(len as u32).to_le_bytes());
            let size = unsafe { LZ4_compress_default(self.bytes.as_ptr(), out[4..].as_mut_ptr(),
                len as i32, (LIMIT-4) as i32) };
            if size <= 0 { return Err("LZ4 exceeded the RGB frame limit".into()); }
            payload = &out[..4 + size as usize];
        }
        let mut packet = Vec::with_capacity(payload.len() + 4);
        packet.extend_from_slice(&id.to_le_bytes());
        packet.extend_from_slice(payload);
        Ok(packet)
    }

    fn encode(&mut self, bgra: &[u8]) -> Result<&[u8], String> {
        if bgra.len() != N * 4 { return Err("Expected 1920x1080 BGRA input".into()); }
        let (head, pixels, tail) = unsafe { bgra.align_to::<u32>() };
        if !head.is_empty() || !tail.is_empty() { return Err("Unaligned BGRA buffer".into()); }
        // rgb.c needs one full frame and one quarter frame of disjoint scratch,
        // plus at most 17 bytes per four pixels (including anchor groups).
        let n = unsafe { rgb_encode(pixels.as_ptr(), self.scratch.as_mut_ptr(),
            self.bytes.as_mut_ptr(), LIMIT as i32) };
        if !(1..=LIMIT as i32).contains(&n) { return Err(format!("RGB encode failed: {n}")); }
        Ok(&self.bytes[..n as usize])
    }
}

const MODE_OFFSET: usize = N / 64 * 4;

#[cfg(test)]
fn verify(src: &[u8], bytes: &mut [u8]) {
    let mut scratch = vec![0u32; N + N / 4];
    let tolerance = if bytes[MODE_OFFSET] == 132 { 0 } else { 2 };
    let n = bytes.len() as i32;
    let mut decode = |n| unsafe { rgb_decode(scratch.as_mut_ptr(), bytes.as_mut_ptr(), n) };
    assert!(decode(n - 1) < 0);
    assert_eq!(decode(n), 0);
    for (i, (pixel, expected)) in scratch[..N].iter().zip(src.chunks_exact(4)).enumerate() {
        let rgba = pixel.to_le_bytes();
        assert!(rgba[3] == 255 && (0..3).all(|c| rgba[c].abs_diff(expected[2-c]) <= tolerance),
            "bad reconstruction at pixel {i}: {rgba:?} from {expected:?}");
    }
}

#[test]
fn legacy_cubic_and_compact_wide_decode_neutral_residuals() {
    let mut src = vec![0u8; N * 4];
    for px in src.chunks_exact_mut(4) { px.copy_from_slice(&[12, 32, 56, 255]); }
    for mode in [131, 133] {
        let mut bytes = vec![0u8; MODE_OFFSET];
        let stride = if mode == 131 { 4 } else { 3 };
        for px in bytes.chunks_exact_mut(stride).take(N / 64) {
            px.copy_from_slice(&src[..stride]);
        }
        bytes.push(mode);
        let groups = (N - N / 64) / 4;
        bytes.extend(std::iter::repeat(127).take(groups / 128));
        if groups % 128 > 0 { bytes.push((groups % 128 - 1) as u8); }
        verify(&src, &mut bytes);
    }
}

#[test]
fn runs_keep_rgb_across_short_long_and_dictionary_boundaries() {
    let mut src = vec![0u8; 4 * N];
    let mut pos = 0;
    for (i, count) in [1, 2, 125, 126, 127, 128, 65661, 65662, 65663].into_iter().enumerate() {
        for pixel in src[4*pos..4*(pos+count)].chunks_exact_mut(4) {
            pixel[..3].copy_from_slice(&[9, (i % 2) as u8, 203]);
        }
        pos += count;
    }
    src[4*N-4..4*N-1].copy_from_slice(&[222, 111, 1]);
    for (i, pixel) in src.chunks_exact_mut(4).enumerate() { pixel[3] = i as u8; }
    let mut encoder = Encoder::new();
    let mut bytes = encoder.encode(&src).unwrap().to_vec();
    assert_eq!(bytes[MODE_OFFSET], 132);
    verify(&src, &mut bytes);
}

#[test]
fn runs_reject_invalid_packets() {
    let mut encoder = Encoder::new();
    let frame = encoder.encode(&vec![0; 4*N]).unwrap().to_vec();
    assert_eq!(frame[MODE_OFFSET], 132);
    let mut scratch = vec![0u32; N + N/4];
    let mut reject = |packet: &mut [u8]| {
        assert!(unsafe { rgb_decode(scratch.as_mut_ptr(), packet.as_mut_ptr(), packet.len() as i32) } < 0);
    };
    for &tag in &[0, 127, 128, 253, 255] {
        let mut packet = frame.clone();
        packet[MODE_OFFSET+1] = tag;
        reject(&mut packet);
    }
    for n in MODE_OFFSET..frame.len() { reject(&mut frame[..n].to_vec()); }
    let mut extra = frame.clone();
    extra.push(128);
    reject(&mut extra);
    // Replace the final run by a full-length one, not just a trailing byte.
    let mut overflow = frame;
    let n = overflow.len();
    assert_eq!(overflow[n-3], 253);
    overflow[n-2..].fill(255);
    reject(&mut overflow);
}

#[test]
fn runs_fall_back_on_expansion() {
    let mut src = vec![0; 4*N];
    for (i, pixel) in src.chunks_exact_mut(4).enumerate() {
        // Flat samples on a highly varying background defeat the sparse selector.
        if (i/W) % 32 != 4 { pixel[..3].copy_from_slice(&(i as u32).to_le_bytes()[..3]); }
    }
    let mut encoder = Encoder::new();
    let mut bytes = encoder.encode(&src).unwrap().to_vec();
    assert!(bytes[MODE_OFFSET] <= 130);
    verify(&src, &mut bytes);
}

#[test]
#[cfg(feature = "rgb-lz4")]
fn reference_frames_are_independent_of_skipped_ids() {
    let mut encoder = Encoder::new();
    encoder.enable_lz4();
    let src = [17u8, 43, 83, 0].repeat(N);
    let mut changed = src.clone();
    for i in (0..N).step_by(127) {
        changed[i*4..i*4+4].copy_from_slice(&[191, 22, 168, 57]);
    }
    let (key, lossless) = encoder.key_packet(1, &src).unwrap();
    assert!(lossless);
    assert!(encoder.reference_packet(1, &changed, 1, &src).is_err());
    assert!(encoder.reference_packet(2, &changed[4..], 1, &src).is_err());
    let delta = encoder.reference_packet(7, &changed, 1, &src).unwrap();
    assert_eq!(encoder.bytes[MODE_OFFSET], 134);
    assert_eq!(&encoder.bytes[..4], &1u32.to_le_bytes());
    let n = u32::from_le_bytes(delta[4..8].try_into().unwrap()) as usize;
    let mut runs = encoder.bytes[..n].to_vec();
    runs[MODE_OFFSET] = 132;
    let difference: Vec<_> = src.iter().zip(&changed).map(|(a,b)| a ^ b).collect();
    verify(&difference, &mut runs);
    encoder.bytes[0] = 2;
    let wrong = encoder.pack(8, n).unwrap();
    assert!(encoder.key_packet(0, &changed).is_err());
    let (refresh, lossless) = encoder.key_packet(12, &changed).unwrap();
    assert!(lossless);
    assert_eq!(encoder.bytes[MODE_OFFSET], 136);
    assert_eq!(&encoder.bytes[..4], &12u32.to_le_bytes());
    assert!(encoder.reference_packet(12, &src, 12, &changed).is_err());
    assert!(encoder.reference_packet(16, &src, 0, &changed).is_err());
    let refreshed = encoder.reference_packet(16, &src, 12, &changed).unwrap();
    assert_eq!(encoder.bytes[MODE_OFFSET], 134);
    assert_eq!(&encoder.bytes[..4], &12u32.to_le_bytes());
    if let Some(path) = std::env::var_os("PDE_REFERENCE_FIXTURES") {
        let root = std::path::PathBuf::from(path);
        std::fs::write(root.join("key.rgbpkt"), key).unwrap();
        std::fs::write(root.join("delta.rgbpkt"), delta).unwrap();
        std::fs::write(root.join("wrong.rgbpkt"), wrong).unwrap();
        std::fs::write(root.join("refresh.rgbpkt"), refresh).unwrap();
        std::fs::write(root.join("refreshed.rgbpkt"), refreshed).unwrap();
    }
}

#[test]
fn bounded_rgb() {
    let mut encoder = Encoder::new();
    let mut src = vec![0u8; 4 * N];
    let mut seed = 13u32;
    for kind in 0..3 {
        for (i, b) in src.iter_mut().enumerate() {
            seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            *b = match kind {
                0 => 255,
                1 => if i / 4 % 11 == 0 { 255 } else { 0 },
                _ => (seed >> 24) as u8,
            };
        }
        verify(&src, &mut encoder.encode(&src).unwrap().to_vec());
        #[cfg(feature = "rgb-lz4")]
        {
            encoder.enable_lz4();
            let packet = encoder.packet(17, &src).unwrap();
            let n = u32::from_le_bytes(packet[4..8].try_into().unwrap()) as usize;
            let mut plain = vec![0; n];
            let read = unsafe { LZ4_decompress_safe(packet[8..].as_ptr(), plain.as_mut_ptr(),
                (packet.len()-8) as i32, n as i32) };
            assert_eq!(read, n as i32);
            assert_eq!(plain, encoder.bytes[..n]);
        }
    }
}

#[test]
#[cfg(feature = "rgb-lz4")]
fn run_boundaries_preserve_rgb_and_ignore_alpha() {
    let mut encoder = Encoder::new();
    let base = [9u8, 7, 33, 255].repeat(N);
    let mut frame = base.clone();
    for (i, pixel) in frame.chunks_exact_mut(4).enumerate() { pixel[3] = i as u8; }
    let mut offset = 0;
    for length in [1, 3, 4, 5, 15, 16, 17, 19, 20, 21, 125, 126, 127, 65661] {
        for lane in 0..16 {
            offset += length + lane;
            frame[4*offset + lane%3] ^= 0x80;
        }
    }
    frame[4*N-2] = 0;
    let mut key = encoder.encode(&frame).unwrap().to_vec();
    assert_eq!(key[MODE_OFFSET], 132);
    verify(&frame, &mut key);
    let delta = encoder.reference_packet(2, &frame, 1, &base).unwrap();
    let mut runs = delta[4..].to_vec();
    assert_eq!(runs[MODE_OFFSET], 134);
    runs[MODE_OFFSET] = 132;
    let difference: Vec<_> = base.iter().zip(frame).map(|(a,b)| a ^ b).collect();
    verify(&difference, &mut runs);
}

#[test]
#[cfg(feature = "rgb-lz4")]
#[ignore = "requires two local 1080p application captures"]
fn reference_capture_benchmark() {
    fn read(name: &str) -> Vec<u8> {
        let file = std::fs::read(std::env::var_os(name).expect(name)).unwrap();
        assert_eq!(file.len(), 8 + 4*N);
        assert_eq!(&file[..4], &(W as u32).to_le_bytes());
        assert_eq!(&file[4..8], &(H as u32).to_le_bytes());
        file[8..].to_vec()
    }
    let base = read("PDE_BENCH_BASE");
    let image = read("PDE_BENCH_FRAME");
    assert_ne!(base, image);
    let mut encoder = Encoder::new();
    encoder.enable_lz4();
    assert!(encoder.key_packet(1, &base).unwrap().1);
    let expected = encoder.reference_packet(2, &image, 1, &base).unwrap();
    assert_eq!(encoder.bytes[MODE_OFFSET], 134);
    let n = u32::from_le_bytes(expected[4..8].try_into().unwrap()) as usize;
    let mut runs = encoder.bytes[..n].to_vec();
    runs[MODE_OFFSET] = 132;
    verify(&base.iter().zip(&image).map(|(a,b)| a ^ b).collect::<Vec<_>>(), &mut runs);
    let mut times = Vec::new();
    for i in 0..320 {
        let start = std::time::Instant::now();
        let packet = encoder.reference_packet(2, &image, 1, &base).unwrap();
        let us = start.elapsed().as_micros();
        assert_eq!(packet, expected);
        if i >= 20 { times.push(us); }
    }
    times.sort_unstable();
    println!("PDE-REFERENCE bytes={} median_us={} p95_us={}", expected.len(), times[149], times[284]);
    if let Some(path) = std::env::var_os("PDE_BENCH_PACKET") {
        use std::io::Write;
        std::fs::File::create_new(path).unwrap().write_all(&expected).unwrap();
    }
}

#[test]
#[ignore = "requires four 1080p planar images per scene"]
fn samples() {
    use std::time::Instant;
    let dir = std::path::PathBuf::from(std::env::var_os("PDE_RGB_LAB").unwrap());
    let mut encoder = Encoder::new();
    for scene in ["gui", "field"] {
        let data = std::fs::read(dir.join(format!("{scene}.rgb"))).unwrap();
        assert_eq!(data.len(), 4 * 3 * N);
        let mut frames = Vec::new();
        let mut total = 0;
        for (index, planes) in data.chunks_exact(3 * N).enumerate() {
            let mut bgra = vec![0; N * 4];
            for (i, p) in bgra.chunks_exact_mut(4).enumerate() {
                p.copy_from_slice(&[planes[2*N+i], planes[N+i], planes[i], 255]);
            }
            let mut bytes = encoder.encode(&bgra).unwrap().to_vec();
            verify(&bgra, &mut bytes);
            total += bytes.len();
            std::fs::write(dir.join(format!("{scene}-{index}.pde")), bytes).unwrap();
            #[cfg(feature = "rgb-lz4")]
            {
                encoder.enable_lz4();
                let packed = encoder.packet(index as u32, &bgra).unwrap();
                std::fs::write(dir.join(format!("{scene}-{index}.lz4")), &packed[4..]).unwrap();
                let mut block = vec![0; LIMIT];
                let mut recovered = vec![0; 4*N];
                let before = Instant::now();
                let n = unsafe { LZ4_compress_default(bgra.as_ptr(), block.as_mut_ptr(),
                    bgra.len() as i32, block.len() as i32) };
                let us = before.elapsed().as_micros();
                assert!(n > 0);
                let read = unsafe { LZ4_decompress_safe(block.as_ptr(), recovered.as_mut_ptr(), n, (4*N) as i32) };
                assert_eq!(read as usize, bgra.len());
                assert_eq!(recovered, bgra);
                println!("{scene}/{index}: direct={n} bytes ({us} us), predicted={} bytes", packed.len()-4);
            }
            frames.push(bgra);
        }
        let mut times = Vec::new();
        for frame in frames.iter().cycle().take(120) {
            let start = Instant::now();
            std::hint::black_box(encoder.encode(frame).unwrap());
            times.push(start.elapsed().as_secs_f64() * 1000.);
        }
        times.sort_by(f64::total_cmp);
        println!("PDE {scene} average_bytes={} encode50={:.3} encode95={:.3}",
            total/4, times[59], times[113]);
    }
}
