//! Only for the isolated rgb-timing build. Drive the actual sender from
//! rgb_replay --export, without capturing a window or timing the encoder.
use super::{Bytes, Duration, Instant, MAX_BYTES};
use std::io::{self, Read};

const COUNT: usize = 300;
const BUDGET: usize = 128 * 1024 * 1024;

/// Pace fragments, not frames: keep the existing reliable message boundaries.
/// No accumulated credit after idle, and no catch-up bursts after a blocked write.
pub(super) struct Pacer {
    next: Instant,
    mbps: u64,
}

impl Pacer {
    pub(super) fn configured() -> Result<Option<Self>, String> {
        let Some(value) = std::env::var_os("PDE_RGB_PACE_MBPS") else { return Ok(None) };
        let mbps = value.to_str().and_then(|s| s.parse::<u64>().ok())
            .filter(|v| (8..=700).contains(v)).ok_or("Expected PDE_RGB_PACE_MBPS in 8..700")?;
        Ok(Some(Self { next: Instant::now(), mbps }))
    }

    fn charge(&mut self, now: Instant, bytes: usize) {
        self.next = now + Duration::from_nanos((bytes as u64 * 8000).div_ceil(self.mbps));
    }

    pub(super) async fn wait(&mut self, bytes: usize) {
        if let Some(delay) = self.next.checked_duration_since(Instant::now()) {
            tokio::time::sleep(delay).await;
        }
        self.charge(Instant::now(), bytes);
    }
}

#[test]
fn pacing_charges_actual_bytes_and_does_not_bank_idle_credit() {
    let now = Instant::now();
    let mut pacer = Pacer { next: now, mbps: 10 };
    pacer.charge(now, 16384);
    assert_eq!(pacer.next - now, Duration::from_nanos(13_107_200));
    let later = now + Duration::from_secs(1);
    pacer.charge(later, 1000);
    assert_eq!(pacer.next - later, Duration::from_micros(800));
}

pub(super) fn read(mut input: impl Read) -> io::Result<Vec<Bytes>> {
    let mut remaining = BUDGET;
    let mut frames = Vec::with_capacity(COUNT);
    for seq in 1..=COUNT {
        let mut header = [0; 4];
        input.read_exact(&mut header)?;
        let size = u32::from_le_bytes(header) as usize;
        if !(9..=MAX_BYTES.min(remaining)).contains(&size) {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "RGB replay size"));
        }
        remaining -= size;
        let mut frame = vec![0; size];
        input.read_exact(&mut frame)?;
        if frame[..4] != (seq as u32).to_le_bytes() {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "RGB replay order"));
        }
        // Same bounds as rgb_replay::verify for the 1080p predictor.
        const PIXELS: usize = 1920 * 1080;
        let unpacked = u32::from_le_bytes(frame[4..8].try_into().unwrap()) as usize;
        if !(PIXELS / 16 + 1..=PIXELS * 17 / 4).contains(&unpacked) {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "RGB replay unpacked size"));
        }
        frames.push(Bytes::from(frame));
    }
    if input.read(&mut [0])? != 0 {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "RGB replay trailer"));
    }
    Ok(frames)
}

// Supply paced independent frames. Never catch up by bursting old pictures.
// Multiple laps are for throughput testing, NOT application frame counts.
pub(super) fn play(frames: Vec<Bytes>, fps: u64, mut publish: impl FnMut(u32, Bytes, Instant) -> bool) {
    let start = Instant::now();
    let mut next = 0;
    while next < 120 * fps {
        let due = start + Duration::from_nanos(next * 1_000_000_000 / fps);
        if due > Instant::now() {
            std::thread::sleep(due.saturating_duration_since(Instant::now()));
        }
        let now = Instant::now();
        let slot = next.max(((now - start).as_nanos() * fps as u128 / 1_000_000_000) as u64);
        let id = slot as u32 + 1;
        let mut packet = frames[slot as usize % COUNT].to_vec();
        packet[..4].copy_from_slice(&id.to_le_bytes());
        if !publish(id, Bytes::from(packet), now) { break; }
        next = slot + 1;
    }
}

#[test]
fn rejects_truncated_oversized_reordered_and_trailing_data() {
    let mut data = Vec::new();
    for id in 1..=COUNT as u32 {
        data.extend(9u32.to_le_bytes());
        data.extend(id.to_le_bytes());
        data.extend(129601u32.to_le_bytes());
        data.push(0);
    }
    assert_eq!(read(&data[..]).unwrap().len(), COUNT);
    assert!(read(&data[..data.len() - 1]).is_err());
    data.push(0);
    assert!(read(&data[..]).is_err());
    data.pop();
    data[8..12].copy_from_slice(&129600u32.to_le_bytes()); // 129600 bytes: no predictor tag.
    assert!(read(&data[..]).is_err());
    data[8..12].copy_from_slice(&129601u32.to_le_bytes());
    data[4] = 2;
    assert!(read(&data[..]).is_err());
    data[..4].copy_from_slice(&u32::MAX.to_le_bytes());
    assert!(read(&data[..]).is_err());
}
