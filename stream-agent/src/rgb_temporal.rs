//! Independent per-session predictor for reliable ordered transport.
//! Select the newest raw image FIRST. Once encoded, a packet must be sent
//! or the stream terminated. V3 only advances its base after a validated ACK.
use super::{Bytes, Picture, MAX_BYTES};
use std::time::Instant;

const N: usize = 1920 * 1080;
const CAP: usize = N / 8 + N * 3;
const BLACK: u32 = 0xff000000;

extern "C" {
    #[link_name = "portal_mask_bgr3_pack"]
    fn mask_pack(src: *const u32, previous: *mut u32, packet: *mut u8) -> i32;
    fn BrotliEncoderCompress(
        quality: i32,
        window: i32,
        mode: i32,
        len: usize,
        src: *const u8,
        size: *mut usize,
        dst: *mut u8,
    ) -> i32;
}

// The duplicate check, latest-frame slot and encoder can all read the same
// capture. Only its last reader may return the allocation to this session.
struct CaptureLease {
    pixels: Vec<u8>,
    pool: std::sync::mpsc::SyncSender<Vec<u8>>,
}

impl AsRef<[u8]> for CaptureLease {
    fn as_ref(&self) -> &[u8] {
        &self.pixels
    }
}

impl Drop for CaptureLease {
    fn drop(&mut self) {
        // Full or closed: release the allocation rather than block the sender.
        let _ = self.pool.try_send(std::mem::take(&mut self.pixels));
    }
}

pub(super) fn share_capture(
    pixels: Vec<u8>,
    pool: &std::sync::mpsc::SyncSender<Vec<u8>>,
) -> Bytes {
    Bytes::from_owner(CaptureLease { pixels, pool: pool.clone() })
}

#[test]
fn capture_returns_to_its_pool_only_after_last_reader() {
    let (pool, spare) = std::sync::mpsc::sync_channel(1);
    let pixels = vec![73u8; 4096];
    let ptr = pixels.as_ptr();
    let slot = share_capture(pixels, &pool);
    assert_eq!(slot.as_ptr(), ptr);
    let reader = slot.clone();
    drop(slot);
    assert!(spare.try_recv().is_err());
    assert_eq!(reader[4095], 73);
    drop(reader);
    let recovered = spare.try_recv().unwrap();
    assert_eq!(recovered.as_ptr(), ptr);
    drop(share_capture(recovered, &pool));
    drop(share_capture(vec![0; 16], &pool));
    let returned = spare.try_recv().unwrap();
    assert_eq!(returned.as_ptr(), ptr);
    drop(spare);
    drop(share_capture(vec![0; 16], &pool));
}

// The LAN experiment spends more bytes on the same mask, never fewer colors.
// A failed fast attempt must not run mask_pack again: it already advanced the
// reference. Recompress the identical payload once using the normal setting.
fn compress_mask(raw: &[u8], output: &mut [u8], fast: bool) -> Result<usize, String> {
    let levels: &[i32] = if fast { &[1, 6] } else { &[6] };
    for &level in levels {
        let mut size = output.len();
        // SAFETY: the two slices are disjoint. The caller reserves the header
        // outside output; reset the capacity even if an earlier attempt failed.
        let ok = unsafe {
            BrotliEncoderCompress(
                level,
                22,
                0,
                raw.len(),
                raw.as_ptr(),
                &mut size,
                output.as_mut_ptr(),
            )
        };
        if ok == 1 && (1..=output.len()).contains(&size) {
            return Ok(size);
        }
        if level == 1 {
            tracing::debug!("Fast mask compression failed or exceeded budget; retrying at level 6");
        }
    }
    Err("Mask compression failed or exceeded the frame budget".into())
}

pub(super) struct MaskEncoder {
    previous: Vec<u32>,
    raw: Vec<u8>,
    scratch: Vec<u8>,
    fast_pack: bool,
    last: u32,
    confirmed: Option<References>,
}

// Ordered transport makes the first packet under each base the candidate.
// Every other packet uses the same immutable base until that candidate's ACK.
struct References {
    active: Vec<u32>,
    base: u32,
    candidate: Vec<u32>,
    candidate_id: Option<u32>,
}

impl MaskEncoder {
    #[cfg(test)]
    pub(super) fn new() -> Self {
        Self::for_channel(false)
    }

    pub(super) fn for_channel(confirmed: bool) -> Self {
        Self {
            previous: vec![BLACK; N],
            raw: vec![0; CAP],
            scratch: vec![0; MAX_BYTES],
            fast_pack: std::env::var("PDE_RGB_MASK_FAST").as_deref() == Ok("1"),
            last: 0,
            confirmed: confirmed.then(|| References {
                active: vec![BLACK; N],
                base: 0,
                candidate: vec![BLACK; N],
                candidate_id: None,
            }),
        }
    }

    pub(super) fn ready(&self) -> bool {
        // Only the first packet may be based on black. Do not consume the
        // latest-frame notification until the initial submission is confirmed.
        self.confirmed.as_ref().is_none_or(|r| r.base != 0 || self.last == 0)
    }

    // Called only after delivery::Window and the pending FIFO validate both
    // feedback messages. ACKs of other packets never change either reference.
    pub(super) fn submitted(&mut self, id: u32) -> Result<(), &'static str> {
        if let Some(r) = self.confirmed.as_mut() {
            if id <= r.base || id > self.last || r.candidate_id.is_some_and(|c| id > c) {
                return Err("Invalid confirmed mask submission");
            }
            if r.candidate_id == Some(id) {
                std::mem::swap(&mut r.active, &mut r.candidate);
                r.base = id;
                r.candidate_id = None;
            }
        }
        Ok(())
    }

    // Consume state on error: never reuse a reference after a failed compression.
    fn encode(self, id: u32, image: &[u8]) -> Result<(Self, Bytes), String> {
        self.encode_frame(id, image, true, false)
    }

    pub(super) fn encode_frame(mut self, id: u32, image: &[u8], propose: bool, exact: bool) -> Result<(Self, Bytes), String> {
        if !self.ready() || id <= self.last
            || id == u32::MAX
            || image.len() != N * 4
            || !image.as_ptr().cast::<u32>().is_aligned()
        {
            return Err("Invalid mask source or sequence".into());
        }
        let base = if let Some(r) = &self.confirmed {
            // mask_pack updates its second argument in place. Never overwrite
            // the active reference, even when compression subsequently fails.
            self.previous.copy_from_slice(&r.active);
            r.base
        } else {
            self.last
        };
        // SAFETY: distinct aligned 1080p source and reference, CAP accounts for
        // one bit and up to three color bytes for every pixel.
        let len = if exact {
            // Reliable anchors and the final edit retain all 8 bits. The decoder
            // already accepts arbitrary BGR triples, not just lattice points.
            self.raw[..N / 8].fill(0);
            let mut pos = N / 8;
            for (i, (pixel, prior)) in image.chunks_exact(4).zip(&mut self.previous).enumerate() {
                let color = u32::from_le_bytes([pixel[0], pixel[1], pixel[2], 255]);
                if *prior != color {
                    self.raw[i / 8] |= 1 << (i % 8);
                    self.raw[pos..pos + 3].copy_from_slice(&pixel[..3]);
                    pos += 3;
                    *prior = color;
                }
            }
            pos
        } else {
            unsafe { mask_pack(
                image.as_ptr().cast(),
                self.previous.as_mut_ptr(),
                self.raw.as_mut_ptr(),
            ) as usize }
        };
        if !(N / 8..=CAP).contains(&len) {
            return Err("Invalid mask size".into());
        }
        let size = compress_mask(&self.raw[..len], &mut self.scratch[8..], self.fast_pack)?;
        self.scratch[..4].copy_from_slice(&id.to_le_bytes());
        self.scratch[4..8].copy_from_slice(&base.to_le_bytes());
        if let Some(r) = &mut self.confirmed {
            if propose && r.candidate_id.is_none() {
                std::mem::swap(&mut r.candidate, &mut self.previous);
                r.candidate_id = Some(id);
            }
        }
        self.last = id;
        let packet = Bytes::copy_from_slice(&self.scratch[..8 + size]);
        Ok((self, packet))
    }

    pub(super) async fn select(self, mut picture: Picture) -> Result<(Self, Picture), String> {
        tokio::task::spawn_blocking(move || {
            picture.times[2] = Instant::now();
            let (next, packet) = self.encode(picture.id, &picture.bytes)?;
            picture.bytes = packet;
            picture.times[3] = Instant::now();
            picture.mode = 137;
            Ok((next, picture))
        })
        .await
        .map_err(|e| e.to_string())?
    }
}

#[test]
fn confirmed_uses_only_submitted_reconstructions_and_keeps_old_base_until_ack() {
    let mut image = vec![0u8; N * 4];
    let mut enc = MaskEncoder::for_channel(true);
    enc.fast_pack = true;
    for (id, base, ack) in [(3, 0, 3), (8, 3, 0), (10, 3, 0), (15, 3, 8),
                            (17, 8, 10), (20, 8, 15), (24, 8, 17), (26, 17, 20)] {
        image[..4].copy_from_slice(&[id as u8, 128, 254, 1]);
        let (mut next, packet) = enc.encode(id, &image).unwrap();
        assert_eq!(u32::from_le_bytes(packet[4..8].try_into().unwrap()), base);
        assert_eq!(next.ready(), id != 3);
        if id == 3 {
            assert!(next.submitted(4).is_err());
            assert!(!next.ready());
        }
        if ack != 0 { next.submitted(ack).unwrap(); }
        let refs = next.confirmed.as_ref().unwrap();
        let expected = if id < 15 { 3 } else if id < 24 { 8 } else { 17 };
        assert_eq!(refs.base, expected);
        assert_eq!(refs.active[0], 0xffff8200 | ((expected + 2) / 5 * 5));
        enc = next;
    }
    assert!(enc.submitted(17).is_err());
}

#[test]
fn confirmed_requires_initial_ack_and_rejects_oversized_mask() {
    let image = vec![0u8; N * 4];
    let (first, _) = MaskEncoder::for_channel(true).encode(1, &image).unwrap();
    assert!(first.encode(2, &image).is_err());
    let mut capped = MaskEncoder::for_channel(true);
    capped.scratch.truncate(9);
    assert!(capped.encode(1, &image).is_err());
}

// No capture, user data or application dependencies. Emit real v3 packets
// for the browser contract test. Each frame restores the previous stripe.
#[test]
#[ignore = "requires an unused PDE_CONFIRMED_FIXTURE file for the browser test"]
fn export_confirmed_contract() {
    use std::io::Write;
    let path = std::env::var_os("PDE_CONFIRMED_FIXTURE").unwrap();
    let mut output = std::fs::File::create_new(path).unwrap();
    let mut encoder = MaskEncoder::for_channel(true);
    encoder.fast_pack = true;
    let mut image = vec![0u8; N * 4];
    for (id, ack) in [(3u32, 3), (8, 0), (10, 0), (15, 8), (17, 10), (20, 15), (24, 17), (26, 20)] {
        for (i, pixel) in image.chunks_exact_mut(4).enumerate() {
            let x = i % 1920;
            let y = i / 1920;
            let moving = (x + id as usize * 31) % 1920 < 48 || i == N - 1;
            let v = if moving { id as usize * 13 } else { 0 };
            pixel.copy_from_slice(&[(x + v) as u8, (y + v) as u8, (x + y + v) as u8, 255]);
        }
        let (mut next, packet) = encoder.encode(id, &image).unwrap();
        output.write_all(&(packet.len() as u32).to_le_bytes()).unwrap();
        output.write_all(&packet).unwrap();
        if ack != 0 { next.submitted(ack).unwrap(); }
        encoder = next;
    }
}

#[test]
fn mask_pack_matches_scalar_rounding_for_every_channel_value() {
    let mut image = vec![BLACK; N];
    let mut previous = vec![BLACK; N];
    let mut raw = vec![0; CAP];
    // Complementary channels force even 0, 1 and 2 to be emitted on a black base.
    for v in 0..=255u8 {
        image[v as usize] = u32::from_le_bytes([v, 255 - v, v.rotate_left(3), v]);
    }
    // SAFETY: separate complete surfaces and maximum-sized output.
    let size = unsafe { mask_pack(image.as_ptr(), previous.as_mut_ptr(), raw.as_mut_ptr()) };
    assert_eq!(size as usize, N / 8 + 256 * 3);
    for i in 0..256 {
        let [b, g, r, _] = image[i].to_le_bytes();
        let [b, g, r] = [b, g, r].map(|v| (((v as u16 + 2) / 5) * 5) as u8);
        let start = N / 8 + 3 * i;
        assert_eq!(raw[start..start + 3], [b, g, r]);
        assert_eq!(previous[i].to_le_bytes(), [b, g, r, 255]);
    }
}

#[test]
fn sparse_and_dense_groups_emit_the_same_channel_values_at_unaligned_offsets() {
    let mut image = vec![BLACK; N];
    let mut previous = vec![BLACK; N];
    let mut raw = vec![0xa5; CAP + 1];
    let mut expected = vec![0u8; N / 8];
    // One sparse pixel followed by eight dense pixels advances the next
    // triple by 27 bytes. Exercise every byte alignment and all channel values.
    for group in 0..256usize {
        let lane = group % 8;
        let start = group * 16;
        expected[start / 8] = 1 << lane;
        expected[start / 8 + 1] = 255;
        for offset in std::iter::once(lane).chain(8..16) {
            let v = (group + offset - lane) as u8;
            let color = [v, v.rotate_left(3), 255 - v];
            image[start + offset] = u32::from_le_bytes([color[0], color[1], color[2], v]);
            expected.extend(color.map(|x| (((x as u16 + 2) / 5) * 5) as u8));
        }
    }
    // SAFETY: distinct complete surfaces and a CAP-byte output plus sentinel.
    let len = unsafe { mask_pack(image.as_ptr(), previous.as_mut_ptr(), raw.as_mut_ptr()) } as usize;
    assert_eq!(len, expected.len());
    assert!(raw[..len] == expected);
    assert_eq!(raw[len], 0xa5);
    for (src, pixel) in image.iter().zip(previous).take(256 * 16) {
        let [b, g, r, _] = src.to_le_bytes();
        let rounded = [b, g, r, 255].map(|x| (((x as u16 + 2) / 5) * 5) as u8);
        assert_eq!(pixel.to_le_bytes(), rounded);
    }
}

#[test]
fn mask_pack_preserves_bit_order_and_reference_for_all_16_pixel_patterns() {
    // 65,536 groups fit in one real 1080p surface. Alpha alone must not mark a change.
    let mut image = vec![0x0002_0100u32; N];
    let mut previous = vec![BLACK; N];
    let mut raw = vec![0xa5; CAP + 1];
    let mut expected = vec![0u8; N / 8];
    for bits in 0..=u16::MAX {
        let offset = bits as usize * 16;
        expected[offset / 8..offset / 8 + 2].copy_from_slice(&bits.to_le_bytes());
        for lane in 0..16 {
            if bits & (1 << lane) != 0 {
                let blue = (lane * 5 + 3) as u8;
                image[offset + lane] = u32::from_le_bytes([blue, 127, 253, 17]);
                expected.extend_from_slice(&[blue + 2, 125, 255]);
            }
        }
    }
    // Also exercise the very last packet byte, then a duplicate and a dense change.
    image[N - 1] = 0x0003_0201;
    expected[N / 8 - 1] = 128;
    expected.extend_from_slice(&[0, 0, 5]);
    let pack = |src: &[u32], reference: &mut [u32], output: &mut [u8]| {
        assert_eq!((src.len(), reference.len()), (N, N));
        assert!(output.len() >= CAP);
        // SAFETY: separate full-sized slices, aligned by their respective element types.
        unsafe { mask_pack(src.as_ptr(), reference.as_mut_ptr(), output.as_mut_ptr()) as usize }
    };
    let len = pack(&image, &mut previous, &mut raw);
    assert_eq!(len, expected.len());
    assert!(raw[..len] == expected);
    assert_eq!(raw[len], 0xa5);
    assert_eq!(previous[N - 1], 0xff05_0000);
    assert_eq!(pack(&image, &mut previous, &mut raw), N / 8);
    assert!(raw[..N / 8].iter().all(|&b| b == 0));
    image.fill(0xfffa_fafa);
    assert_eq!(pack(&image, &mut previous, &mut raw), CAP);
    assert!(raw[..N / 8].iter().all(|&b| b == 255));
    assert!(raw[N / 8..CAP].iter().all(|&b| b == 250));
    assert_eq!(raw[CAP], 0xa5);
}

#[test]
fn fast_pack_retries_same_mask_with_original_capacity() {
    let raw = vec![0; N / 8];
    let mut normal = vec![0; 4096];
    let mut fast = vec![0; normal.len()];
    let size = compress_mask(&raw, &mut normal, false).unwrap();
    let fast_size = compress_mask(&raw, &mut fast, true).unwrap();
    assert!(fast_size > size);
    // Force the fast attempt to exceed the budget, leaving room for level 6.
    let mut bounded = vec![0x7f; size + 8];
    assert_eq!(compress_mask(&raw, &mut bounded[8..], true), Ok(size));
    assert_eq!(&bounded[..8], &[0x7f; 8]);
    assert_eq!(&bounded[8..], &normal[..size]);
    assert!(compress_mask(&raw, &mut bounded[8..9], true).is_err());
}

#[test]
fn fast_pack_preserves_prediction_across_alternating_changes() {
    let mut fast = MaskEncoder::new();
    let mut normal = MaskEncoder::new();
    normal.fast_pack = false;
    fast.fast_pack = true;
    let mut image = vec![0; N * 4];
    for id in [1, 3, 10, 17] {
        for pixel in image.chunks_exact_mut(4).skip(id as usize).step_by(41) {
            pixel.copy_from_slice(&[id as u8, 253, 128, 9]);
        }
        let (next_fast, a) = fast.encode(id, &image).unwrap();
        let (next_normal, b) = normal.encode(id, &image).unwrap();
        assert_eq!(&a[..8], &b[..8]);
        assert_eq!(next_fast.previous, next_normal.previous);
        assert!(a.len() <= MAX_BYTES);
        fast = next_fast;
        normal = next_normal;
    }
}

#[test]
fn selected_frames_name_last_sent_not_previous_capture() {
    let mut enc = MaskEncoder::new();
    let image = vec![0; N * 4];
    let mut last = 0;
    for i in 0..=60 {
        let id = 3 + i as u32 * 7;
        let (next, packet) = enc.encode(id, &image).unwrap();
        let base: u32 = last;
        assert_eq!(&packet[..4], &id.to_le_bytes());
        assert_eq!(&packet[4..8], &base.to_le_bytes());
        enc = next;
        last = id;
    }
    assert!(enc.encode(last, &image).is_err());
    assert!(MaskEncoder::new().encode(1, &image[1..]).is_err());
    let (_, fresh) = MaskEncoder::new().encode(last + 1, &image).unwrap();
    assert_eq!(&fresh[4..8], &0u32.to_le_bytes());
}

// Opt-in: both files contain private application images. Never write to a
// pre-existing path. Use nonconsecutive source IDs to exercise frame selection.
#[test]
#[ignore = "requires local rgb_replay export and new private output path"]
fn export_temporal_fixture() {
    use std::fs::File;
    use std::io::Write;
    extern "C" {
        fn LZ4_decompress_safe(src: *const u8, dst: *mut u8, len: i32, cap: i32) -> i32;
        fn rgb_decode(dst: *mut u32, raw: *mut u8, len: i32) -> i32;
    }
    let input = File::open(std::env::var_os("PDE_RGB_FIXTURE").unwrap()).unwrap();
    let frames = super::transport_lab::read(input).unwrap();
    let mut out = File::create_new(std::env::var_os("PDE_MASK_OUTPUT").unwrap()).unwrap();
    let mut enc = MaskEncoder::new();
    let mut raw = vec![0u8; N * 17 / 4];
    let mut rgba = vec![0u32; N * 5 / 4];
    let mut bgra = vec![0u8; N * 4];
    for (index, packet) in frames.iter().enumerate() {
        let size = u32::from_le_bytes(packet[4..8].try_into().unwrap()) as i32;
        // SAFETY: transport_lab::read validates both sizes; rgb_decode
        // requires N pixels and N/4 additional words of scratch.
        unsafe {
            assert_eq!(
                LZ4_decompress_safe(
                    packet[8..].as_ptr(),
                    raw.as_mut_ptr(),
                    (packet.len() - 8) as i32,
                    size
                ),
                size
            );
            assert_eq!(rgb_decode(rgba.as_mut_ptr(), raw.as_mut_ptr(), size), 0);
        }
        for (p, color) in bgra.chunks_exact_mut(4).zip(&rgba) {
            let [r, g, b, a] = color.to_le_bytes();
            p.copy_from_slice(&[b, g, r, a]);
        }
        let start = Instant::now();
        let (next, compressed) = enc.encode(1 + 3 * index as u32, &bgra).unwrap();
        println!("MASK-ENCODE {index} {} {}", start.elapsed().as_micros(), compressed.len());
        out.write_all(&(compressed.len() as u32).to_le_bytes())
            .unwrap();
        out.write_all(&compressed).unwrap();
        enc = next;
    }
}

#[cfg(feature = "rgb-motion-lab")]
#[test]
fn motion_does_not_claim_or_promote_a_reference() {
    let mut enc = MaskEncoder::for_channel(true);
    enc.fast_pack = true;
    let mut image = vec![0u8; N * 4];
    let mut fixture = std::env::var_os("PDE_MOTION_FIXTURE").map(|file| std::fs::File::create_new(file).unwrap());
    for (id, anchor, base, ack) in [(2u32, true, 0, 2), (4, false, 2, 0), (6, false, 2, 0),
                                   (8, true, 2, 0), (10, false, 2, 8), (12, false, 8, 0), (13, true, 8, 13)] {
        for (i, pixel) in image.chunks_exact_mut(4).enumerate() {
            let v = ((i % 251) as u8).wrapping_add(id as u8);
            pixel.copy_from_slice(&[v, ((i / 251 % 37) * 6) as u8, 252 - id as u8, 255]);
        }
        let (mut next, packet) = enc.encode_frame(id, &image, anchor, anchor).unwrap();
        assert_eq!(u32::from_le_bytes(packet[4..8].try_into().unwrap()), base);
        let r = next.confirmed.as_ref().unwrap();
        if anchor {
            assert_eq!(r.candidate_id, Some(id));
            assert_eq!(r.candidate[0].to_le_bytes(), image[..4]);
        } else if id != 10 { assert_eq!(r.candidate_id, None); }
        if let Some(out) = &mut fixture {
            use std::io::Write;
            out.write_all(&(packet.len() as u32).to_le_bytes()).unwrap();
            out.write_all(&packet).unwrap();
            if !anchor {
                let crc = super::motion::crc32(&packet);
                for i in 0..packet.len().div_ceil(8192) {
                    out.write_all(&super::motion::fragment(&packet, i, crc)).unwrap();
                }
            }
        }
        if ack > 0 { next.submitted(ack).unwrap(); }
        enc = next;
    }
}
