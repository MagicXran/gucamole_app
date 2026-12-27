//! Clean-room 64x64 lossless screen-tile codec, 4-phase rotating dirty detector,
//! and pixel-vs-tile telemetry analyzer for CPU-only enterprise RemoteApp streaming.
//!
//! No external C dependencies and no hot-loop heap allocations. Alpha bytes are
//! ignored during diffing and encoded as opaque 0xFF (GDI/X11 often leave alpha undefined).

use std::time::Instant;

pub const TILE_DIM: usize = 64;
pub const MAX_TILE_PIXELS: usize = TILE_DIM * TILE_DIM;
const HASH_SLOTS: usize = 512;
const HASH_MASK: usize = HASH_SLOTS - 1;
const RGB_MASK: u32 = 0x00ff_ffff;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SampleMode {
    /// Checks boundary rows plus 1/4 of interior rows per frame; 4 phases cover 100%.
    RotatingQuarter { phase: u8 },
    /// Checks every row of the tile.
    Exact,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[repr(u8)]
pub enum TileMode {
    Solid = 0,
    BiLevel = 1,
    Palette16 = 2,
    Palette256 = 3,
    RgbRle = 4,
    Raw = 5,
}

#[derive(Debug, Default, Clone)]
pub struct TileStats {
    pub width: usize,
    pub height: usize,
    pub unchanged_pixels: usize,
    pub total_pixels: usize,
    pub tiles_64_total: usize,
    pub tiles_64_dirty: usize,
    pub tiles_32_total: usize,
    pub tiles_32_dirty: usize,
    pub encoded_bytes: usize,
    pub encode_us: u128,
    pub mode_counts: [usize; 6],
}

impl TileStats {
    pub fn unchanged_pixel_pct(&self) -> f64 {
        if self.total_pixels == 0 {
            return 100.0;
        }
        self.unchanged_pixels as f64 * 100.0 / self.total_pixels as f64
    }

    pub fn dirty_tile_64_pct(&self) -> f64 {
        if self.tiles_64_total == 0 {
            return 0.0;
        }
        self.tiles_64_dirty as f64 * 100.0 / self.tiles_64_total as f64
    }

    pub fn dirty_tile_32_pct(&self) -> f64 {
        if self.tiles_32_total == 0 {
            return 0.0;
        }
        self.tiles_32_dirty as f64 * 100.0 / self.tiles_32_total as f64
    }
}

#[derive(Clone, Copy)]
struct ColorSlot {
    rgb: u32,
    epoch: u32,
    index: u8,
}

pub struct TileEncoder {
    pixels: Vec<u32>,
    indices: Vec<u8>,
    palette: [u32; 256],
    slots: [ColorSlot; HASH_SLOTS],
    epoch: u32,
    rle_scratch: Vec<u8>,
}

impl Default for TileEncoder {
    fn default() -> Self {
        Self::new()
    }
}

impl TileEncoder {
    pub fn new() -> Self {
        Self {
            pixels: vec![0u32; MAX_TILE_PIXELS],
            indices: vec![0u8; MAX_TILE_PIXELS],
            palette: [0u32; 256],
            slots: [ColorSlot {
                rgb: 0,
                epoch: 0,
                index: 0,
            }; HASH_SLOTS],
            epoch: 0,
            rle_scratch: Vec::with_capacity(MAX_TILE_PIXELS * 4),
        }
    }

    fn next_epoch(&mut self) -> u32 {
        self.epoch = self.epoch.wrapping_add(1);
        if self.epoch == 0 {
            for slot in &mut self.slots {
                slot.epoch = 0;
            }
            self.epoch = 1;
        }
        self.epoch
    }

    #[inline]
    fn hash_rgb(rgb: u32) -> usize {
        (rgb.wrapping_mul(2_654_435_761) >> 23) as usize & HASH_MASK
    }

    #[inline]
    fn write_rgb(dst: &mut Vec<u8>, bgrx: u32) {
        dst.push((bgrx >> 16) as u8);
        dst.push((bgrx >> 8) as u8);
        dst.push(bgrx as u8);
    }

    #[inline]
    fn write_header(dst: &mut Vec<u8>, mode: TileMode, w: usize, h: usize) {
        let is_full = w == TILE_DIM && h == TILE_DIM;
        let tag = (mode as u8) | if is_full { 0x80 } else { 0 };
        dst.push(tag);
        if !is_full {
            dst.push((w - 1) as u8);
            dst.push((h - 1) as u8);
        }
    }

    /// Encodes a BGRA sub-rectangle (`w <= 64, h <= 64`) losslessly into `out` (alpha normalized to 0xFF).
    pub fn encode_bgra_tile(
        &mut self,
        bgra: &[u8],
        frame_w: usize,
        x0: usize,
        y0: usize,
        w: usize,
        h: usize,
        out: &mut Vec<u8>,
    ) -> Result<TileMode, &'static str> {
        if w == 0 || h == 0 || w > TILE_DIM || h > TILE_DIM {
            return Err("invalid tile dimensions");
        }
        if x0 + w > frame_w || bgra.len() < ((y0 + h - 1) * frame_w + x0 + w) * 4 {
            return Err("tile exceeds source buffer");
        }
        let count = w * h;
        let epoch = self.next_epoch();
        let mut unique = 0usize;
        let mut overflow = false;
        let mut first_rgb = 0u32;
        let mut solid = true;

        for ry in 0..h {
            let row_start = ((y0 + ry) * frame_w + x0) * 4;
            let row = &bgra[row_start..row_start + w * 4];
            let base = ry * w;
            for rx in 0..w {
                let p = rx * 4;
                let bgrx = (row[p] as u32)
                    | ((row[p + 1] as u32) << 8)
                    | ((row[p + 2] as u32) << 16);
                self.pixels[base + rx] = bgrx;
                if ry == 0 && rx == 0 {
                    first_rgb = bgrx;
                } else if bgrx != first_rgb {
                    solid = false;
                }
                if !overflow {
                    let mut idx = Self::hash_rgb(bgrx);
                    loop {
                        let slot = &mut self.slots[idx];
                        if slot.epoch != epoch {
                            if unique >= 256 {
                                overflow = true;
                                break;
                            }
                            let color_id = unique as u8;
                            slot.epoch = epoch;
                            slot.rgb = bgrx;
                            slot.index = color_id;
                            self.palette[unique] = bgrx;
                            self.indices[base + rx] = color_id;
                            unique += 1;
                            break;
                        }
                        if slot.rgb == bgrx {
                            self.indices[base + rx] = slot.index;
                            break;
                        }
                        idx = (idx + 1) & HASH_MASK;
                    }
                }
            }
        }

        if solid {
            Self::write_header(out, TileMode::Solid, w, h);
            Self::write_rgb(out, first_rgb);
            return Ok(TileMode::Solid);
        }

        if !overflow && unique == 2 {
            Self::write_header(out, TileMode::BiLevel, w, h);
            Self::write_rgb(out, self.palette[0]);
            Self::write_rgb(out, self.palette[1]);
            let mut byte = 0u8;
            let mut bit = 0u8;
            for &idx in &self.indices[..count] {
                byte |= (idx & 1) << bit;
                bit += 1;
                if bit == 8 {
                    out.push(byte);
                    byte = 0;
                    bit = 0;
                }
            }
            if bit != 0 {
                out.push(byte);
            }
            return Ok(TileMode::BiLevel);
        }

        if !overflow && unique <= 16 {
            let pal_bytes = 1 + unique * 3 + count.div_ceil(2);
            if pal_bytes < count * 3 {
                Self::write_header(out, TileMode::Palette16, w, h);
                out.push((unique - 1) as u8);
                for &c in &self.palette[..unique] {
                    Self::write_rgb(out, c);
                }
                let mut i = 0;
                while i + 1 < count {
                    out.push((self.indices[i] & 0x0f) | ((self.indices[i + 1] & 0x0f) << 4));
                    i += 2;
                }
                if i < count {
                    out.push(self.indices[i] & 0x0f);
                }
                return Ok(TileMode::Palette16);
            }
        }

        if !overflow {
            let pal_bytes = 1 + unique * 3 + count;
            if pal_bytes < count * 3 {
                Self::write_header(out, TileMode::Palette256, w, h);
                out.push((unique - 1) as u8);
                for &c in &self.palette[..unique] {
                    Self::write_rgb(out, c);
                }
                out.extend_from_slice(&self.indices[..count]);
                return Ok(TileMode::Palette256);
            }
        }

        // Fast RGB RLE fallback when palette overflows but runs remain (gradients/edges).
        self.rle_scratch.clear();
        let mut i = 0;
        while i < count {
            let color = self.pixels[i];
            let mut run = 1usize;
            while i + run < count && run < 128 && self.pixels[i + run] == color {
                run += 1;
            }
            if run >= 2 {
                self.rle_scratch.push(0x80 | ((run - 1) as u8));
                Self::write_rgb(&mut self.rle_scratch, color);
                i += run;
            } else {
                let start = i;
                while i < count && i - start < 128 {
                    if i + 1 < count && self.pixels[i] == self.pixels[i + 1] {
                        break;
                    }
                    i += 1;
                }
                let lit = i - start;
                self.rle_scratch.push((lit - 1) as u8);
                for &c in &self.pixels[start..i] {
                    Self::write_rgb(&mut self.rle_scratch, c);
                }
            }
        }
        if self.rle_scratch.len() + 2 < count * 3 {
            Self::write_header(out, TileMode::RgbRle, w, h);
            let len = self.rle_scratch.len() as u16;
            out.extend_from_slice(&len.to_le_bytes());
            out.extend_from_slice(&self.rle_scratch);
            return Ok(TileMode::RgbRle);
        }

        Self::write_header(out, TileMode::Raw, w, h);
        for &c in &self.pixels[..count] {
            Self::write_rgb(out, c);
        }
        Ok(TileMode::Raw)
    }
}

/// Decodes a single tile produced by [`TileEncoder::encode_bgra_tile`] into BGRA (alpha = 0xFF).
pub fn decode_bgra_tile(input: &[u8]) -> Result<(usize, usize, Vec<u8>, usize), &'static str> {
    if input.is_empty() {
        return Err("empty tile");
    }
    let tag = input[0];
    let mode_bits = tag & 0x7f;
    let is_full = (tag & 0x80) != 0;
    let mut pos = 1usize;
    let (w, h) = if is_full {
        (TILE_DIM, TILE_DIM)
    } else {
        if input.len() < 3 {
            return Err("truncated tile dimensions");
        }
        let dims = (input[1] as usize + 1, input[2] as usize + 1);
        pos = 3;
        if dims.0 > TILE_DIM || dims.1 > TILE_DIM {
            return Err("tile dimension overflow");
        }
        dims
    };
    let count = w * h;
    let mut out = vec![0u8; count * 4];
    let put_px = |dst: &mut [u8], idx: usize, rgb: &[u8]| {
        let o = idx * 4;
        dst[o] = rgb[2];
        dst[o + 1] = rgb[1];
        dst[o + 2] = rgb[0];
        dst[o + 3] = 0xff;
    };

    match mode_bits {
        0 => {
            if input.len() < pos + 3 {
                return Err("truncated solid");
            }
            let rgb = &input[pos..pos + 3];
            pos += 3;
            for i in 0..count {
                put_px(&mut out, i, rgb);
            }
        }
        1 => {
            let need_bits = count.div_ceil(8);
            if input.len() < pos + 6 + need_bits {
                return Err("truncated bilevel");
            }
            let pal = [&input[pos..pos + 3], &input[pos + 3..pos + 6]];
            pos += 6;
            for i in 0..count {
                let bit = (input[pos + (i / 8)] >> (i & 7)) & 1;
                put_px(&mut out, i, pal[bit as usize]);
            }
            pos += need_bits;
        }
        2 => {
            if input.len() < pos + 1 {
                return Err("truncated palette16 count");
            }
            let entries = input[pos] as usize + 1;
            pos += 1;
            if entries > 16 || input.len() < pos + entries * 3 + count.div_ceil(2) {
                return Err("truncated palette16");
            }
            let pal_start = pos;
            pos += entries * 3;
            for i in 0..count {
                let b = input[pos + i / 2];
                let idx = if i & 1 == 0 { b & 0x0f } else { b >> 4 } as usize;
                if idx >= entries {
                    return Err("palette16 index OOB");
                }
                put_px(&mut out, i, &input[pal_start + idx * 3..pal_start + idx * 3 + 3]);
            }
            pos += count.div_ceil(2);
        }
        3 => {
            if input.len() < pos + 1 {
                return Err("truncated palette256 count");
            }
            let entries = input[pos] as usize + 1;
            pos += 1;
            if input.len() < pos + entries * 3 + count {
                return Err("truncated palette256");
            }
            let pal_start = pos;
            pos += entries * 3;
            for i in 0..count {
                let idx = input[pos + i] as usize;
                if idx >= entries {
                    return Err("palette256 index OOB");
                }
                put_px(&mut out, i, &input[pal_start + idx * 3..pal_start + idx * 3 + 3]);
            }
            pos += count;
        }
        4 => {
            if input.len() < pos + 2 {
                return Err("truncated rle length");
            }
            let rle_len = u16::from_le_bytes([input[pos], input[pos + 1]]) as usize;
            pos += 2;
            let end = pos + rle_len;
            if input.len() < end {
                return Err("truncated rle body");
            }
            let mut dst = 0usize;
            while pos < end {
                let ctrl = input[pos];
                pos += 1;
                if ctrl & 0x80 != 0 {
                    let run = (ctrl & 0x7f) as usize + 1;
                    if pos + 3 > end || dst + run > count {
                        return Err("corrupt rle run");
                    }
                    let rgb = &input[pos..pos + 3];
                    pos += 3;
                    for _ in 0..run {
                        put_px(&mut out, dst, rgb);
                        dst += 1;
                    }
                } else {
                    let lit = ctrl as usize + 1;
                    if pos + lit * 3 > end || dst + lit > count {
                        return Err("corrupt rle literal");
                    }
                    for _ in 0..lit {
                        put_px(&mut out, dst, &input[pos..pos + 3]);
                        pos += 3;
                        dst += 1;
                    }
                }
            }
            if dst != count {
                return Err("rle pixel count mismatch");
            }
        }
        5 => {
            if input.len() < pos + count * 3 {
                return Err("truncated raw tile");
            }
            for i in 0..count {
                put_px(&mut out, i, &input[pos + i * 3..pos + i * 3 + 3]);
            }
            pos += count * 3;
        }
        _ => return Err("unknown tile mode"),
    }
    Ok((w, h, out, pos))
}

/// Fast alpha-masked RGB frame equality check (avoids false positives on undefined GDI alpha).
pub fn bgra_rgb_equal(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    let (ah, au, at) = unsafe { a.align_to::<u32>() };
    let (bh, bu, bt) = unsafe { b.align_to::<u32>() };
    if ah.is_empty() && bh.is_empty() && at.is_empty() && bt.is_empty() {
        for (&pa, &pb) in au.iter().zip(bu.iter()) {
            if (pa ^ pb) & RGB_MASK != 0 {
                return false;
            }
        }
        return true;
    }
    a.chunks_exact(4)
        .zip(b.chunks_exact(4))
        .all(|(pa, pb)| pa[..3] == pb[..3])
}

/// Checks whether a tile changed between `prev` and `curr`, ignoring alpha.
pub fn has_tile_changed(
    prev: &[u8],
    curr: &[u8],
    frame_w: usize,
    x0: usize,
    y0: usize,
    w: usize,
    h: usize,
    mode: SampleMode,
) -> bool {
    let phase = match mode {
        SampleMode::Exact => None,
        SampleMode::RotatingQuarter { phase } => Some((phase & 3) as usize),
    };
    let row_differs = |y: usize| {
        let start = ((y0 + y) * frame_w + x0) * 4;
        let end = start + w * 4;
        !bgra_rgb_equal(&prev[start..end], &curr[start..end])
    };
    match phase {
        None => (0..h).any(row_differs),
        Some(p) => {
            if row_differs(0) || (h > 1 && row_differs(h - 1)) {
                return true;
            }
            let mut y = p;
            while y < h {
                if y != 0 && y != h - 1 && row_differs(y) {
                    return true;
                }
                y += 4;
            }
            false
        }
    }
}

/// Measures exact pixel unchanged %, 64x64 dirty tile %, 32x32 dirty tile %, and encoded bytes.
pub fn analyze_and_encode_diff(
    encoder: &mut TileEncoder,
    prev: Option<&[u8]>,
    curr: &[u8],
    width: usize,
    height: usize,
    out: &mut Vec<u8>,
) -> Result<TileStats, &'static str> {
    let started = Instant::now();
    let mut stats = TileStats {
        width,
        height,
        total_pixels: width * height,
        tiles_64_total: width.div_ceil(TILE_DIM) * height.div_ceil(TILE_DIM),
        tiles_32_total: width.div_ceil(32) * height.div_ceil(32),
        ..Default::default()
    };

    if let Some(prev) = prev {
        for (pa, pb) in prev.chunks_exact(4).zip(curr.chunks_exact(4)) {
            if pa[..3] == pb[..3] {
                stats.unchanged_pixels += 1;
            }
        }
        for y0 in (0..height).step_by(32) {
            let h = (height - y0).min(32);
            for x0 in (0..width).step_by(32) {
                let w = (width - x0).min(32);
                if has_tile_changed(prev, curr, width, x0, y0, w, h, SampleMode::Exact) {
                    stats.tiles_32_dirty += 1;
                }
            }
        }
    }

    let start_len = out.len();
    for y0 in (0..height).step_by(TILE_DIM) {
        let h = (height - y0).min(TILE_DIM);
        for x0 in (0..width).step_by(TILE_DIM) {
            let w = (width - x0).min(TILE_DIM);
            let dirty = match prev {
                None => true,
                Some(p) => has_tile_changed(p, curr, width, x0, y0, w, h, SampleMode::Exact),
            };
            if dirty {
                stats.tiles_64_dirty += 1;
                let mode = encoder.encode_bgra_tile(curr, width, x0, y0, w, h, out)?;
                stats.mode_counts[mode as usize] += 1;
            }
        }
    }
    stats.encoded_bytes = out.len() - start_len;
    stats.encode_us = started.elapsed().as_micros();
    Ok(stats)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn roundtrip_check(tile: &[u8], w: usize, h: usize, expected_mode: TileMode) {
        let mut enc = TileEncoder::new();
        let mut wire = Vec::new();
        let mode = enc.encode_bgra_tile(tile, w, 0, 0, w, h, &mut wire).unwrap();
        assert_eq!(mode, expected_mode);
        let (dw, dh, decoded, consumed) = decode_bgra_tile(&wire).unwrap();
        assert_eq!((dw, dh, consumed), (w, h, wire.len()));
        for (a, b) in tile.chunks_exact(4).zip(decoded.chunks_exact(4)) {
            assert_eq!(&a[..3], &b[..3]);
            assert_eq!(b[3], 0xff);
        }
    }

    #[test]
    fn lossless_roundtrip_all_modes_and_odd_edges() {
        // Solid 64x64 -> 4 bytes total
        let mut solid = [10u8, 20, 30, 0].repeat(64 * 64);
        solid[3] = 123;
        let mut enc = TileEncoder::new();
        let mut wire = Vec::new();
        assert_eq!(
            enc.encode_bgra_tile(&solid, 64, 0, 0, 64, 64, &mut wire).unwrap(),
            TileMode::Solid
        );
        assert_eq!(wire.len(), 4);
        roundtrip_check(&solid, 64, 64, TileMode::Solid);

        // BiLevel odd edge 37x19
        let mut bilevel = vec![0u8; 37 * 19 * 4];
        for (i, px) in bilevel.chunks_exact_mut(4).enumerate() {
            px.copy_from_slice(if i % 3 == 0 { &[255, 255, 255, 0] } else { &[1, 2, 3, 99] });
        }
        roundtrip_check(&bilevel, 37, 19, TileMode::BiLevel);

        // Palette16
        let mut p16 = vec![0u8; 64 * 64 * 4];
        for (i, px) in p16.chunks_exact_mut(4).enumerate() {
            let v = (i % 12) as u8 * 20;
            px.copy_from_slice(&[v, v.wrapping_add(5), 100, 0]);
        }
        roundtrip_check(&p16, 64, 64, TileMode::Palette16);

        // Palette256
        let mut p256 = vec![0u8; 64 * 64 * 4];
        for (i, px) in p256.chunks_exact_mut(4).enumerate() {
            let v = (i % 200) as u8;
            px.copy_from_slice(&[v, v.wrapping_mul(3), v ^ 0x55, 17]);
        }
        roundtrip_check(&p256, 64, 64, TileMode::Palette256);

        // RgbRle
        let mut rle = vec![0u8; 64 * 64 * 4];
        for (i, px) in rle.chunks_exact_mut(4).enumerate() {
            let c = (i / 10) as u32;
            px.copy_from_slice(&[(c & 0xff) as u8, ((c >> 4) & 0xff) as u8, (c.wrapping_mul(7) & 0xff) as u8, 0]);
        }
        roundtrip_check(&rle, 64, 64, TileMode::RgbRle);

        // Raw fallback (pseudo-random noise)
        let mut raw = vec![0u8; 64 * 64 * 4];
        let mut seed = 0x1234_5678u32;
        for px in raw.chunks_exact_mut(4) {
            seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            px.copy_from_slice(&[seed as u8, (seed >> 8) as u8, (seed >> 16) as u8, (seed >> 24) as u8]);
        }
        roundtrip_check(&raw, 64, 64, TileMode::Raw);
    }

    #[test]
    fn rotating_quarter_covers_every_row_and_ignores_alpha() {
        let base = [5u8, 6, 7, 0].repeat(64 * 64);
        let mut alpha_only = base.clone();
        for px in alpha_only.chunks_exact_mut(4) {
            px[3] = 255;
        }
        assert!(bgra_rgb_equal(&base, &alpha_only));
        assert!(!has_tile_changed(&base, &alpha_only, 64, 0, 0, 64, 64, SampleMode::Exact));
        for y in 0..64 {
            let mut changed = base.clone();
            changed[(y * 64 + 17) * 4] ^= 1;
            let seen = (0..4u8).any(|phase| {
                has_tile_changed(
                    &base,
                    &changed,
                    64,
                    0,
                    0,
                    64,
                    64,
                    SampleMode::RotatingQuarter { phase },
                )
            });
            assert!(seen, "row {y} missed across 4 rotating phases");
        }
    }

    #[test]
    #[ignore = "reads local captured frames in output/pde-lan-1212"]
    fn benchmark_local_captures() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap().join("output/pde-lan-1212");
        let mut enc = TileEncoder::new();
        let mut wire = Vec::with_capacity(4 * 1024 * 1024);

        for scene in ["gui", "field"] {
            let path = root.join(format!("{scene}.rgb"));
            let Ok(data) = std::fs::read(&path) else {
                println!("SKIP missing {}", path.display());
                continue;
            };
            let (w, h) = (1920usize, 1080usize);
            let n = w * h;
            let frames: Vec<Vec<u8>> = data
                .chunks_exact(3 * n)
                .map(|p| {
                    let mut bgra = vec![0u8; n * 4];
                    for i in 0..n {
                        bgra[i * 4] = p[2 * n + i];
                        bgra[i * 4 + 1] = p[n + i];
                        bgra[i * 4 + 2] = p[i];
                        bgra[i * 4 + 3] = 255;
                    }
                    bgra
                })
                .collect();
            wire.clear();
            let full = analyze_and_encode_diff(&mut enc, None, &frames[0], w, h, &mut wire).unwrap();
            println!(
                "TILE-FULL scene={scene} bytes={} modes={:?} encode_ms={:.2}",
                full.encoded_bytes,
                full.mode_counts,
                full.encode_us as f64 / 1000.0
            );
            for i in 1..frames.len() {
                wire.clear();
                let diff = analyze_and_encode_diff(&mut enc, Some(&frames[i - 1]), &frames[i], w, h, &mut wire).unwrap();
                println!(
                    "TILE-DIFF scene={scene} pair={}->{} unchanged_px={:.2}% dirty64={:.2}% ({}/{}) dirty32={:.2}% ({}/{}) bytes={} encode_ms={:.2}",
                    i - 1,
                    i,
                    diff.unchanged_pixel_pct(),
                    diff.dirty_tile_64_pct(),
                    diff.tiles_64_dirty,
                    diff.tiles_64_total,
                    diff.dirty_tile_32_pct(),
                    diff.tiles_32_dirty,
                    diff.tiles_32_total,
                    diff.encoded_bytes,
                    diff.encode_us as f64 / 1000.0
                );
            }
        }
    }

    #[test]
    #[ignore = "reads real FreeCAD motion frames in output/pde-lan-1212/wasm/*.cad"]
    fn benchmark_cad_captures() {
        let wasm_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .unwrap()
            .join("output/pde-lan-1212/wasm");
        let scenes = [
            ("assembly37", "peer-1797146636818822600.cad"),
            ("bearing153k", "peer-1797146684033476000.cad"),
        ];
        let (w, h) = (1920usize, 1080usize);
        let expected_len = w * h * 4;
        let mut enc = TileEncoder::new();
        let mut wire = Vec::with_capacity(4 * 1024 * 1024);

        for (label, folder) in scenes {
            let dir = wasm_dir.join(folder);
            let Ok(entries) = std::fs::read_dir(&dir) else {
                println!("SKIP missing {}", dir.display());
                continue;
            };
            let mut frames: Vec<(usize, std::path::PathBuf)> = entries
                .filter_map(|e| e.ok())
                .filter_map(|e| {
                    let name = e.file_name().to_string_lossy().into_owned();
                    let num = name.strip_prefix("source-")?.strip_suffix(".bgra")?;
                    Some((num.parse::<usize>().ok()?, e.path()))
                })
                .collect();
            frames.sort_by_key(|(n, _)| *n);
            if frames.len() < 2 {
                println!("SKIP fewer than 2 frames in {}", dir.display());
                continue;
            }
            let mut prev: Option<Vec<u8>> = None;
            let mut prev_id = 0usize;
            for (idx, (id, path)) in frames.iter().enumerate() {
                let raw = std::fs::read(path).unwrap();
                let data = if raw.len() == expected_len + 8 {
                    &raw[8..]
                } else {
                    &raw[..]
                };
                if data.len() != expected_len {
                    println!("SKIP unexpected len {} in {}", raw.len(), path.display());
                    continue;
                }
                wire.clear();
                if idx == 0 {
                    let full = analyze_and_encode_diff(&mut enc, None, data, w, h, &mut wire).unwrap();
                    println!(
                        "CAD-FULL scene={label} frame={id} bytes={} modes={:?} encode_ms={:.2}",
                        full.encoded_bytes,
                        full.mode_counts,
                        full.encode_us as f64 / 1000.0
                    );
                } else if let Some(ref p) = prev {
                    let diff = analyze_and_encode_diff(&mut enc, Some(p), data, w, h, &mut wire).unwrap();
                    println!(
                        "CAD-DIFF scene={label} pair={prev_id}->{id} unchanged_px={:.2}% dirty64={:.2}% ({}/{}) dirty32={:.2}% ({}/{}) bytes={} modes={:?} encode_ms={:.2}",
                        diff.unchanged_pixel_pct(),
                        diff.dirty_tile_64_pct(),
                        diff.tiles_64_dirty,
                        diff.tiles_64_total,
                        diff.dirty_tile_32_pct(),
                        diff.tiles_32_dirty,
                        diff.tiles_32_total,
                        diff.encoded_bytes,
                        diff.mode_counts,
                        diff.encode_us as f64 / 1000.0
                    );
                }
                prev = Some(data.to_vec());
                prev_id = *id;
            }
        }
    }
}
