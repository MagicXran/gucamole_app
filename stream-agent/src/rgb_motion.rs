//! Lab-only split of reliable exact anchors and disposable motion deltas.
//! Only anchors earn feedback credit. No missing motion ID can block a later ID.
use super::{temporal::MaskEncoder, Feedback, Picture, RgbChannel, ACK_WAIT, CHUNK};
use bytes::{BufMut, Bytes, BytesMut};
use std::sync::{atomic::{AtomicBool, Ordering}, Arc};
use std::time::{Duration, Instant};
use tokio::{sync::watch, time::timeout};
use webrtc::data_channel::RTCDataChannel;

const PART: usize = 8192;
const IDLE: Duration = Duration::from_millis(80);
const ANCHOR: Duration = Duration::from_millis(300);
const QUEUE: usize = 128 * 1024;

pub(super) fn handshake(ready: Feedback) -> Result<Feedback, &'static str> {
    if ready != Feedback::Ack(u32::from_le_bytes(*b"MDL3")) {
        return Err("Both mask v3 lanes must be ready");
    }
    Ok(Feedback::Ack(u32::from_le_bytes(*b"MSK3")))
}

pub(super) fn crc32(packet: &[u8]) -> u32 {
    static TABLE: std::sync::OnceLock<[u32; 256]> = std::sync::OnceLock::new();
    let table = TABLE.get_or_init(|| std::array::from_fn(|i| {
        let mut x = i as u32;
        for _ in 0..8 { x = (x >> 1) ^ (0xedb88320 & 0u32.wrapping_sub(x & 1)); }
        x
    }));
    !packet.iter().fold(!0u32, |x, b| (x >> 8) ^ table[((x as u8) ^ b) as usize])
}

pub(super) fn fragment(packet: &[u8], index: usize, crc: u32) -> Bytes {
    let part = &packet[index * PART..packet.len().min((index + 1) * PART)];
    let mut out = BytesMut::with_capacity(24 + part.len());
    out.put_slice(b"MOV3");
    out.put_slice(&packet[..8]);
    out.put_u16_le(index as u16);
    out.put_u16_le(packet.len().div_ceil(PART) as u16);
    out.put_u32_le(packet.len() as u32);
    out.put_u32_le(crc);
    out.put_slice(part);
    out.freeze()
}

async fn write(lane: &RTCDataChannel, data: &Bytes, anchor: bool) -> Result<(), webrtc::Error> {
    if anchor {
        let mut header = BytesMut::with_capacity(8);
        header.put_u32_le(data.len() as u32);
        header.put_u16_le(1920);
        header.put_u16_le(1080);
        lane.send(&header.freeze()).await?;
        for pos in (0..data.len()).step_by(CHUNK) {
            lane.send(&data.slice(pos..data.len().min(pos + CHUNK))).await?;
        }
    } else {
        let crc = crc32(data);
        for index in 0..data.len().div_ceil(PART) {
            lane.send(&fragment(data, index, crc)).await?;
        }
    }
    Ok(())
}

pub(super) async fn stream(
    channel: &mut RgbChannel, motion: Arc<RTCDataChannel>,
    frames: &mut watch::Receiver<Option<Picture>>, stop: &AtomicBool,
) -> Result<(), String> {
    let mut encoder = MaskEncoder::for_channel(true);
    let mut pending: Option<(u32, Instant)> = None;
    let mut last_anchor: Option<Instant> = None;
    let mut final_edit: Option<(Picture, Instant)> = None;
    while !stop.load(Ordering::Acquire) {
        if pending.is_some_and(|(_, sent)| sent.elapsed() >= ACK_WAIT) {
            return Err("Reliable mask reference timeout".into());
        }
        let (image, anchor, idle) = tokio::select! {
            biased;
            event = channel.feedback.recv() => {
                let (ack, _) = event.ok_or("Motion feedback ended")??;
                let (expected, _) = pending.take().ok_or("Unsolicited anchor ACK")?;
                match ack {
                    Feedback::Ack(id) if id == expected => {
                        #[cfg(windows)]
                        if let Some(gate) = &channel.surface_guard { gate.submitted(); }
                    }
                    // Decoded, retained, but not displayed because a newer motion
                    // picture already won the race. Never open input on this ACK.
                    Feedback::Receipt(id) if id == expected && encoder.ready() => {}
                    _ => return Err("Wrong anchor ACK".into()),
                }
                encoder.submitted(expected)?;
                continue;
            }
            // webrtc-sctp 0.17.3 PendingQueue::peek prefers unordered messages.
            // Stop feeding that queue until the exact anchor is acknowledged.
            // Leave watch unread so the newest edit (including mouse-up) survives.
            result = frames.changed(), if pending.is_none() && encoder.ready() => {
                if result.is_err() { return Ok(()); }
                let Some(image) = frames.borrow_and_update().clone() else { continue; };
                let anchor = last_anchor.is_none_or(|sent| sent.elapsed() >= ANCHOR);
                (image, anchor, false)
            }
            _ = tokio::time::sleep(Duration::from_millis(10)) => {
                if pending.is_some() || !final_edit.as_ref().is_some_and(|(_, at)| at.elapsed() >= IDLE) { continue; }
                (final_edit.take().unwrap().0, true, true)
            }
        };
        if (image.width, image.height) != (1920, 1080) { return Err("Motion requires 1080p".into()); }
        // Reserve odd IDs for the reliable, exact terminal copy of a last edit.
        let id = image.id.checked_mul(2).filter(|id| *id < u32::MAX - 1).ok_or("Motion sequence exhausted")? + idle as u32;
        final_edit = (!anchor).then(|| (image.clone(), Instant::now()));
        if !anchor && motion.buffered_amount().await >= QUEUE {
            println!("PDE-MOTION-DROP {id} backlog");
            continue;
        }
        let start = Instant::now();
        let (next, packet) = tokio::task::spawn_blocking(move || {
            encoder.encode_frame(id, &image.bytes, anchor, anchor)
        }).await.map_err(|e| e.to_string())??;
        encoder = next;
        let encoded = start.elapsed().as_micros();
        let lane = if anchor { &channel.dc } else { &motion };
        let write_at = Instant::now();
        if anchor {
            pending = Some((id, write_at));
            last_anchor = Some(write_at);
        }
        timeout(ACK_WAIT, write(lane, &packet, anchor)).await
            .map_err(|_| "Motion write timeout")?.map_err(|e| e.to_string())?;
        println!("PDE-MOTION {id} {} {} {encoded} {}", anchor as u8, packet.len(), write_at.elapsed().as_micros());
    }
    Ok(())
}

#[test]
fn split_handshake_and_fragment_contract() {
    assert!(handshake(Feedback::Ack(u32::from_le_bytes(*b"MSK3"))).is_err());
    assert!(handshake(Feedback::Ack(u32::from_le_bytes(*b"MDL3"))).is_ok());
    assert_eq!(crc32(b"123456789"), 0xcbf43926);
    let data = vec![11; PART + 1];
    let last = fragment(&data, 1, 19);
    assert_eq!(&last[..4], b"MOV3");
    assert_eq!(&last[12..16], &[1,0,2,0]);
    assert_eq!(&last[20..], &[19,0,0,0,11]);
}
