use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::Duration;

use bytes::Bytes;
use openh264::encoder::{
    BitRate, Complexity, Encoder, EncoderConfig, FrameRate, FrameType, Profile, QpRange,
    RateControlMode, UsageType,
};
use openh264::{OpenH264API, Timestamp};
use serde_json::{json, Value};
use tokio::sync::mpsc;
use tracing::{error, info, warn};
use webrtc::api::interceptor_registry::register_default_interceptors;
use webrtc::api::media_engine::{MediaEngine, MIME_TYPE_H264};
use webrtc::api::setting_engine::SettingEngine;
use webrtc::api::APIBuilder;
use webrtc::data_channel::data_channel_init::RTCDataChannelInit;
use webrtc::data_channel::data_channel_message::DataChannelMessage;
use webrtc::ice_transport::ice_candidate::{RTCIceCandidate, RTCIceCandidateInit};
use webrtc::ice_transport::ice_server::RTCIceServer;
use webrtc::interceptor::registry::Registry;
use webrtc::peer_connection::configuration::RTCConfiguration;
use webrtc::peer_connection::peer_connection_state::RTCPeerConnectionState;
use webrtc::peer_connection::sdp::session_description::RTCSessionDescription;
use webrtc::rtcp::payload_feedbacks::{
    full_intra_request::FullIntraRequest, picture_loss_indication::PictureLossIndication,
};
use webrtc::rtcp::transport_feedbacks::transport_layer_nack::TransportLayerNack;
use webrtc::rtp::codecs::h264::H264Payloader;
use webrtc::rtp::packet::Packet as RtpPacket;
use webrtc::rtp::packetizer::{new_packetizer, Packetizer};
use webrtc::rtp::sequence::new_random_sequencer;
use webrtc::rtp_transceiver::rtp_codec::{RTCRtpCodecCapability, RTCRtpCodecParameters, RTPCodecType};
use webrtc::rtp_transceiver::RTCPFeedback;
use webrtc::rtp_transceiver::rtp_sender::RTCRtpSender;
use webrtc::track::track_local::track_local_static_rtp::TrackLocalStaticRTP;
use webrtc::track::track_local::{TrackLocal, TrackLocalWriter};

use crate::capabilities::TIER_CPU_WARP_SOFT;
use crate::capture::{dirty_area_lower_bound, resize_frame, DesktopCapture, ReusableYuvBuffer};
#[cfg(test)]
use crate::capture::bgra_to_yuv;
use crate::input::{inject_input_packet, parse_input_packet, InputPacket, StuckKeyGuard};
use crate::pipeline::{AdaptiveStreamPipeline, FrameDecision, MOTION_THRESHOLD};

const DEFAULT_RTP_OUTBOUND_MTU: usize = 1050;
const MIN_RTP_OUTBOUND_MTU: usize = 512;
const MAX_RTP_OUTBOUND_MTU: usize = 1200;
const DEFAULT_RTP_PACE_MBPS: f64 = 12.0;
const DEFAULT_TOTAL_RTP_PACE_MBPS: f64 = 16.0;
const MAX_RTP_PACE_MBPS: f64 = 200.0;
const PACE_BURST_BYTES: usize = 9 * 1024;
const PACE_BURST_BYTES_MULTI: usize = 4 * 1024;
const DEFAULT_MAX_QUEUE_PKTS: usize = 160;
const DEFAULT_IDLE_MAX_MS: u64 = 500;
const DEFAULT_TILE_THRESHOLD_PCT: f64 = 12.0;
const TILE_CHANNEL_LABEL: &str = "portal-tile-v1";
const TILE_CHUNK_BYTES: usize = 16 * 1024;
const TILE_FLAG_KEYFRAME: u16 = 1;
const TILE_FLAG_HIDE: u16 = 2;
const DEFAULT_IDLE_P_MS: u64 = 1000;
const MIN_IDLE_P_MS: u64 = 50;
const MAX_IDLE_P_MS: u64 = 2000;
#[cfg(feature = "rgb-lz4")]
const STILL_RGB_CHANNEL_LABEL: &str = "portal-still-rgb-v1";
#[cfg(feature = "rgb-lz4")]
const STILL_RGB_CHUNK_BYTES: usize = 16 * 1024;
#[cfg(feature = "rgb-lz4")]
const STILL_RGB_MAX_BYTES: usize = 1_458_333;
const PLI_FIRST_COOLDOWN: Duration = Duration::from_millis(250);
const PLI_BURST_COOLDOWN: Duration = Duration::from_millis(600);

fn idle_p_interval(setting: Option<&str>) -> Option<Duration> {
    let ms = setting
        .and_then(|s| s.parse::<u64>().ok())
        .unwrap_or(DEFAULT_IDLE_P_MS);
    (ms > 0).then(|| Duration::from_millis(ms.clamp(MIN_IDLE_P_MS, MAX_IDLE_P_MS)))
}

fn idle_capture_sleep(clean_frames: u32, since_input: Duration, base: Duration, max_idle: Duration) -> Duration {
    if max_idle <= base || since_input < Duration::from_millis(600) || clean_frames < 8 {
        return base;
    }
    let step = if clean_frames < 20 {
        Duration::from_millis(100)
    } else if clean_frames < 32 {
        Duration::from_millis(250)
    } else {
        max_idle
    };
    step.min(max_idle).max(base)
}

#[derive(Default)]
struct CaptureWake {
    origin: Option<std::time::Instant>,
    last_input_ms: AtomicU64,
    clean_streak: std::sync::atomic::AtomicU32,
    pending: Mutex<bool>,
    cv: Condvar,
}

impl CaptureWake {
    fn new(origin: std::time::Instant) -> Self {
        Self {
            origin: Some(origin),
            last_input_ms: AtomicU64::new(0),
            clean_streak: std::sync::atomic::AtomicU32::new(0),
            pending: Mutex::new(false),
            cv: Condvar::new(),
        }
    }

    fn elapsed_ms(&self) -> u64 {
        self.origin.map(|o| o.elapsed().as_millis() as u64).unwrap_or(0)
    }

    fn notify_input(&self) {
        self.last_input_ms.store(self.elapsed_ms(), Ordering::Relaxed);
        self.clean_streak.store(0, Ordering::Relaxed);
        if let Ok(mut guard) = self.pending.lock() {
            *guard = true;
            self.cv.notify_one();
        }
    }

    fn since_input(&self) -> Duration {
        let now = self.elapsed_ms();
        let last = self.last_input_ms.load(Ordering::Relaxed);
        Duration::from_millis(now.saturating_sub(last))
    }

    fn wait_sleep(&self, dur: Duration) -> bool {
        if dur.is_zero() {
            return false;
        }
        let Ok(guard) = self.pending.lock() else {
            std::thread::sleep(dur);
            return false;
        };
        let Ok((mut guard, _)) = self.cv.wait_timeout_while(guard, dur, |w| !*w) else {
            return false;
        };
        let woken = *guard;
        *guard = false;
        woken
    }
}

struct PacketSlotBudget {
    in_flight: std::sync::atomic::AtomicUsize,
    max_pkts: usize,
}

impl PacketSlotBudget {
    fn new(max_pkts: usize) -> Self {
        Self {
            in_flight: std::sync::atomic::AtomicUsize::new(0),
            max_pkts: max_pkts.max(16),
        }
    }

    fn can_admit(&self, need_pkts: usize, is_keyframe: bool) -> bool {
        if is_keyframe {
            return true;
        }
        let cur = self.in_flight.load(Ordering::Acquire);
        cur.saturating_add(need_pkts.max(1)) <= self.max_pkts
    }

    fn reserve(&self, pkts: usize) {
        self.in_flight.fetch_add(pkts, Ordering::Release);
    }

    fn release(&self, pkts: usize) {
        let _ = self.in_flight.try_update(Ordering::Release, Ordering::Relaxed, |cur| {
            Some(cur.saturating_sub(pkts))
        });
    }
}

fn encode_tile_header(total_bytes: usize, w: u16, h: u16, tile_count: u16, flags: u16) -> [u8; 16] {
    let mut hdr = [0u8; 16];
    hdr[0..4].copy_from_slice(b"PTL1");
    hdr[4..8].copy_from_slice(&(total_bytes as u32).to_le_bytes());
    hdr[8..10].copy_from_slice(&w.to_le_bytes());
    hdr[10..12].copy_from_slice(&h.to_le_bytes());
    hdr[12..14].copy_from_slice(&tile_count.to_le_bytes());
    hdr[14..16].copy_from_slice(&flags.to_le_bytes());
    hdr
}

fn encode_tile_batch(
    encoder: &mut crate::portal_tile::TileEncoder,
    prev: Option<&[u8]>,
    curr: &[u8],
    width: usize,
    height: usize,
    sample_mode: crate::portal_tile::SampleMode,
    force_all: bool,
    threshold_pct: f64,
    skip_compress: bool,
    out: &mut Vec<u8>,
) -> Result<Option<(u16, f64)>, &'static str> {
    use crate::portal_tile::{has_tile_changed, TILE_DIM};
    let total_tiles = width.div_ceil(TILE_DIM) * height.div_ceil(TILE_DIM);
    if total_tiles == 0 {
        return Ok(None);
    }
    let max_dirty = if force_all {
        total_tiles
    } else {
        ((total_tiles as f64) * threshold_pct / 100.0).floor().max(1.0) as usize
    };
    let mut dirty_coords: Vec<(usize, usize, usize, usize)> = Vec::new();
    for y0 in (0..height).step_by(TILE_DIM) {
        let h = (height - y0).min(TILE_DIM);
        for x0 in (0..width).step_by(TILE_DIM) {
            let w = (width - x0).min(TILE_DIM);
            let dirty = force_all
                || match prev {
                    None => true,
                    Some(p) => has_tile_changed(p, curr, width, x0, y0, w, h, sample_mode),
                };
            if dirty {
                dirty_coords.push((x0, y0, w, h));
                if !force_all && dirty_coords.len() > max_dirty {
                    let pct = dirty_coords.len() as f64 * 100.0 / total_tiles as f64;
                    return Ok(Some((u16::MAX, pct)));
                }
            }
        }
    }
    let dirty_pct = dirty_coords.len() as f64 * 100.0 / total_tiles as f64;
    if dirty_coords.is_empty() {
        return Ok(Some((0, 0.0)));
    }
    if skip_compress {
        return Ok(Some((dirty_coords.len() as u16, dirty_pct)));
    }
    out.clear();
    for (x0, y0, w, h) in &dirty_coords {
        out.extend_from_slice(&(*x0 as u16).to_le_bytes());
        out.extend_from_slice(&(*y0 as u16).to_le_bytes());
        encoder.encode_bgra_tile(curr, width, *x0, *y0, *w, *h, out)?;
    }
    Ok(Some((dirty_coords.len() as u16, dirty_pct)))
}

struct TileMsg {
    header: [u8; 16],
    payload: Vec<u8>,
}

fn spawn_tile_task(
    dc: Arc<webrtc::data_channel::RTCDataChannel>,
    ready_flag: Arc<AtomicBool>,
    mut rx: mpsc::Receiver<TileMsg>,
    stop: Arc<AtomicBool>,
    session_id: String,
) {
    let closed = Arc::new(AtomicBool::new(false));
    let closed_cb = Arc::clone(&closed);
    dc.on_close(Box::new(move || {
        closed_cb.store(true, Ordering::SeqCst);
        Box::pin(async {})
    }));
    let ready_cb = Arc::clone(&ready_flag);
    let sid_cb = session_id.clone();
    dc.on_message(Box::new(move |msg: DataChannelMessage| {
        let ready = Arc::clone(&ready_cb);
        let sid = sid_cb.clone();
        Box::pin(async move {
            if msg.data.len() == 4 && &msg.data[..] == b"PTL1" {
                ready.store(true, Ordering::SeqCst);
                info!(session_id = %sid, "portal-tile-v1 无损瓦片通道已握手就绪");
            }
        })
    }));
    tokio::spawn(async move {
        while !stop.load(Ordering::SeqCst) && !closed.load(Ordering::SeqCst) {
            let Some(msg) = rx.recv().await else {
                break;
            };
            if dc.send(&Bytes::copy_from_slice(&msg.header)).await.is_err() {
                break;
            }
            if !msg.payload.is_empty() {
                let mut ok = true;
                for chunk in msg.payload.chunks(TILE_CHUNK_BYTES) {
                    if stop.load(Ordering::SeqCst) || closed.load(Ordering::SeqCst) {
                        ok = false;
                        break;
                    }
                    if dc.send(&Bytes::copy_from_slice(chunk)).await.is_err() {
                        ok = false;
                        break;
                    }
                }
                if !ok {
                    break;
                }
            }
        }
        ready_flag.store(false, Ordering::SeqCst);
        let _ = dc.close().await;
    });
}

// A browser pause does not mean FreeCAD has stopped redrawing. Its camera can
// coast, and the final Draft pass starts 360 ms after the last camera change.
// Only the PRESENT2 hybrid path has this contract. Never delay the video track.
#[cfg(feature = "rgb-lz4")]
#[derive(Default)]
struct PresentStill {
    pending: bool,
    last_change: Duration,
}

#[cfg(feature = "rgb-lz4")]
impl PresentStill {
    fn ready(&mut self, now: Duration, requested: bool, changed: bool, replay: bool) -> bool {
        if requested {
            // A wheel event can still be queued on a busy FreeCAD GUI thread.
            self.last_change = now;
            self.pending = true;
        }
        if replay {
            return false; // A cached frame used for PLI recovery cannot prove quiescence.
        }
        if changed {
            // Also replace a previously shown still after a late redraw without input.
            self.last_change = now;
            self.pending = true;
        }
        if self.pending && now.saturating_sub(self.last_change) >= Duration::from_millis(550) {
            self.pending = false;
            return true;
        }
        false
    }
}

#[cfg(feature = "rgb-lz4")]
const STILL_RGB_READY_REUSE: u32 = 0x3254_5353; // "SST2"
#[cfg(feature = "rgb-lz4")]
const STILL_RGB_REUSE_ACK: u32 = 0xFFFF_FFFE;

#[cfg(feature = "rgb-lz4")]
fn hash_bgra_rgb(width: u16, height: u16, bgra: &[u8]) -> u64 {
    let mut h: u64 = 0xcbf2_9ce4_8422_2325u64;
    h ^= ((width as u64) << 16) | (height as u64);
    h = h.wrapping_mul(0x0000_0100_0000_01b3u64);
    let mask: u64 = 0x00ff_ffff_00ff_ffffu64;
    let mut chunks = bgra.chunks_exact(8);
    for c in &mut chunks {
        let v = u64::from_le_bytes([c[0], c[1], c[2], c[3], c[4], c[5], c[6], c[7]]) & mask;
        h ^= v;
        h = h.wrapping_mul(0x0000_0100_0000_01b3u64);
    }
    let rem = chunks.remainder();
    if rem.len() >= 3 {
        let v = u64::from(rem[0]) | (u64::from(rem[1]) << 8) | (u64::from(rem[2]) << 16);
        h ^= v;
        h = h.wrapping_mul(0x0000_0100_0000_01b3u64);
    }
    h
}

#[cfg(feature = "rgb-lz4")]
fn encode_still_rgb_header(len: usize, width: u16, height: u16) -> [u8; 8] {
    let mut header = [0u8; 8];
    header[..4].copy_from_slice(&(len as u32).to_le_bytes());
    header[4..6].copy_from_slice(&width.to_le_bytes());
    header[6..8].copy_from_slice(&height.to_le_bytes());
    header
}

#[cfg(feature = "rgb-lz4")]
fn pad_bgra_to_1080p(bgra: &[u8], width: usize, height: usize) -> Result<Vec<u8>, String> {
    if !(64..=1920).contains(&width) || !(64..=1080).contains(&height) {
        return Err("Still RGB dimensions exceed 1080p bounds".into());
    }
    if bgra.len() != width * height * 4 {
        return Err("Still RGB buffer size mismatch".into());
    }
    let mut padded = vec![0u8; 1920 * 1080 * 4];
    let row_bytes = width * 4;
    for y in 0..height {
        let src_off = y * row_bytes;
        let dst_off = y * 1920 * 4;
        padded[dst_off..dst_off + row_bytes].copy_from_slice(&bgra[src_off..src_off + row_bytes]);
    }
    Ok(padded)
}

#[cfg(feature = "rgb-lz4")]
fn spawn_still_rgb_task(
    dc: Arc<webrtc::data_channel::RTCDataChannel>,
    mut rx: tokio::sync::watch::Receiver<Option<(Vec<u8>, u16, u16)>>,
    stop: Arc<AtomicBool>,
    session_id: String,
) {
    let (ack_tx, mut ack_rx) = mpsc::channel::<u32>(8);
    let closed = Arc::new(AtomicBool::new(false));
    let closed_cb = Arc::clone(&closed);
    dc.on_close(Box::new(move || {
        closed_cb.store(true, Ordering::SeqCst);
        Box::pin(async {})
    }));
    dc.on_message(Box::new(move |msg: DataChannelMessage| {
        let tx = ack_tx.clone();
        Box::pin(async move {
            if !msg.is_string && msg.data.len() == 4 {
                let code = u32::from_le_bytes([msg.data[0], msg.data[1], msg.data[2], msg.data[3]]);
                let _ = tx.try_send(code);
            }
        })
    }));
    tokio::spawn(async move {
        // Wait for ready handshake from stream-rgb.js (0 = legacy, SST2 = supports 8-byte reuse).
        let supports_reuse = loop {
            if stop.load(Ordering::SeqCst) || closed.load(Ordering::SeqCst) {
                return;
            }
            match tokio::time::timeout(Duration::from_millis(500), ack_rx.recv()).await {
                Ok(Some(0)) => break false,
                Ok(Some(STILL_RGB_READY_REUSE)) => break true,
                Ok(Some(_)) => continue,
                Ok(None) => return,
                Err(_) => continue,
            }
        };
        info!(session_id = %session_id, supports_reuse, "动静双模静止 RGB 通道已握手就绪");
        let encoder = Arc::new(Mutex::new({
            let mut enc = crate::rgb::Encoder::new();
            enc.enable_lz4();
            enc
        }));
        let mut next_id: u32 = 1;
        let mut last_sent: Option<(u16, u16, u64)> = None;
        let mut reused_count: u64 = 0;
        let mut pending = rx.borrow_and_update().clone();
        loop {
            if stop.load(Ordering::SeqCst) || closed.load(Ordering::SeqCst) {
                break;
            }
            let Some((bgra, width, height)) = pending.take() else {
                if rx.changed().await.is_err() {
                    break;
                }
                pending = rx.borrow_and_update().clone();
                continue;
            };
            let id = next_id;
            let enc_ref = Arc::clone(&encoder);
            let prev_key = last_sent;
            let encoded = tokio::task::spawn_blocking(move || {
                let hash = hash_bgra_rgb(width, height, &bgra);
                if supports_reuse && prev_key == Some((width, height, hash)) {
                    return Ok::<(u64, Option<Vec<u8>>), String>((hash, None));
                }
                let mut enc = enc_ref.lock().map_err(|_| "still RGB encoder poisoned".to_string())?;
                let pkt = if width == 1920 && height == 1080 {
                    enc.packet(id, &bgra)
                } else {
                    let padded = pad_bgra_to_1080p(&bgra, width as usize, height as usize)?;
                    enc.packet(id, &padded)
                }?;
                Ok((hash, Some(pkt)))
            })
            .await;
            let (hash, maybe_packet) = match encoded {
                Ok(Ok((hash, None))) => (hash, None),
                Ok(Ok((hash, Some(pkt)))) if pkt.len() >= 9 && pkt.len() <= STILL_RGB_MAX_BYTES => (hash, Some(pkt)),
                Ok(Ok((_, Some(pkt)))) => {
                    warn!(session_id = %session_id, id, bytes = pkt.len(), "静止 RGB 帧超出包上限，跳过");
                    continue;
                }
                Ok(Err(err)) => {
                    warn!(session_id = %session_id, id, %err, "静止 RGB 编码失败，跳过");
                    continue;
                }
                Err(err) => {
                    warn!(session_id = %session_id, id, %err, "静止 RGB 编码任务中断");
                    break;
                }
            };
            let expected_ack = match maybe_packet {
                None => {
                    let header = encode_still_rgb_header(0, width, height);
                    if dc.send(&Bytes::copy_from_slice(&header)).await.is_err() {
                        break;
                    }
                    reused_count += 1;
                    if reused_count == 1 || reused_count % 10 == 0 {
                        info!(session_id = %session_id, reused_count, width, height, "复用上一帧静止 RGB 精修缓存");
                    }
                    STILL_RGB_REUSE_ACK
                }
                Some(packet) => {
                    let header = encode_still_rgb_header(packet.len(), width, height);
                    if dc.send(&Bytes::copy_from_slice(&header)).await.is_err() {
                        break;
                    }
                    let mut send_ok = true;
                    for chunk in packet.chunks(STILL_RGB_CHUNK_BYTES) {
                        if stop.load(Ordering::SeqCst) || closed.load(Ordering::SeqCst) {
                            send_ok = false;
                            break;
                        }
                        if dc.send(&Bytes::copy_from_slice(chunk)).await.is_err() {
                            send_ok = false;
                            break;
                        }
                    }
                    if !send_ok {
                        break;
                    }
                    next_id = next_id.wrapping_add(1).max(1);
                    if next_id >= STILL_RGB_REUSE_ACK {
                        next_id = 1;
                    }
                    info!(session_id = %session_id, id, bytes = packet.len(), "已下发动静双模静止 RGB 精修帧");
                    id
                }
            };
            // Wait for canvas commit/reuse ACK (up to 5s) before sending another still frame.
            let ack_deadline = tokio::time::Instant::now() + Duration::from_secs(5);
            let mut acked = false;
            loop {
                let Some(rem) = ack_deadline.checked_duration_since(tokio::time::Instant::now()) else {
                    warn!(session_id = %session_id, expected_ack, "静止 RGB 帧等待 ACK 超时");
                    break;
                };
                match tokio::time::timeout(rem, ack_rx.recv()).await {
                    Ok(Some(code)) if code == expected_ack => {
                        acked = true;
                        break;
                    }
                    Ok(Some(_)) => continue,
                    Ok(None) | Err(_) => break,
                }
            }
            if expected_ack != STILL_RGB_REUSE_ACK {
                last_sent = acked.then_some((width, height, hash));
            } else if !acked {
                last_sent = None;
            }
        }
        let _ = dc.close().await;
    });
}

fn rtp_pace_bytes_per_sec(setting: Option<&str>) -> Option<f64> {
    let mbps = setting
        .and_then(|s| s.parse::<f64>().ok())
        .filter(|v| v.is_finite() && *v >= 0.0)
        .unwrap_or(DEFAULT_RTP_PACE_MBPS)
        .clamp(0.0, MAX_RTP_PACE_MBPS);
    (mbps > 0.0).then_some(mbps * 125_000.0)
}

fn total_rtp_pace_bytes_per_sec(setting: Option<&str>) -> Option<f64> {
    let mbps = setting
        .and_then(|s| s.parse::<f64>().ok())
        .filter(|v| v.is_finite() && *v >= 0.0)
        .unwrap_or(DEFAULT_TOTAL_RTP_PACE_MBPS)
        .clamp(0.0, MAX_RTP_PACE_MBPS);
    (mbps > 0.0).then_some(mbps * 125_000.0)
}

fn effective_pace_bytes_per_sec(
    per_stream_bps: Option<f64>,
    total_bps: Option<f64>,
    active_agents: u32,
) -> Option<f64> {
    let base = per_stream_bps?;
    let Some(total) = total_bps else {
        return Some(base);
    };
    let share = total / active_agents.max(1) as f64;
    Some(base.min(share.max(125_000.0)))
}

fn effective_pace_burst_bytes(active_agents: u32) -> usize {
    if active_agents >= 2 {
        PACE_BURST_BYTES_MULTI
    } else {
        PACE_BURST_BYTES
    }
}

fn session_idr_phase_offset(session_id: &str, interval: Duration) -> Duration {
    let total_ms = interval.as_millis() as u64;
    let span_ms = total_ms.saturating_sub(2000);
    if span_ms == 0 {
        return Duration::ZERO;
    }
    // FNV-1a 64-bit hash spreads concurrent sessions uniformly across [2s, interval]
    // so 3-4 simultaneous apps never emit full IDRs on the exact same millisecond.
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for b in session_id.bytes() {
        hash ^= b as u64;
        hash = hash.wrapping_mul(0x0100_0000_01b3);
    }
    Duration::from_millis(hash % (span_ms + 1))
}

fn rtp_pace_delay(bytes: usize, bytes_per_sec: f64) -> Duration {
    Duration::from_secs_f64((bytes as f64) / bytes_per_sec)
}

#[cfg(windows)]
struct TimerResolutionGuard;

#[cfg(windows)]
impl TimerResolutionGuard {
    fn new() -> Self {
        #[link(name = "winmm")]
        extern "system" {
            fn timeBeginPeriod(uperiod: u32) -> u32;
        }
        unsafe { timeBeginPeriod(1); }
        Self
    }
}

#[cfg(windows)]
impl Drop for TimerResolutionGuard {
    fn drop(&mut self) {
        #[link(name = "winmm")]
        extern "system" {
            fn timeEndPeriod(uperiod: u32) -> u32;
        }
        unsafe { timeEndPeriod(1); }
    }
}

fn rtp_outbound_mtu(setting: Option<&str>) -> usize {
    setting
        .and_then(|s| s.parse::<usize>().ok())
        .map(|v| v.clamp(MIN_RTP_OUTBOUND_MTU, MAX_RTP_OUTBOUND_MTU))
        .unwrap_or(DEFAULT_RTP_OUTBOUND_MTU)
}

fn h264_rtcp_feedback() -> Vec<RTCPFeedback> {
    vec![
        RTCPFeedback { typ: "nack".to_owned(), parameter: String::new() },
        RTCPFeedback { typ: "nack".to_owned(), parameter: "pli".to_owned() },
        RTCPFeedback { typ: "ccm".to_owned(), parameter: "fir".to_owned() },
    ]
}

fn packetize_h264_frame(
    packetizer: &mut dyn Packetizer,
    nal_bytes: &Bytes,
    sample_duration: Duration,
) -> Result<Vec<RtpPacket>, webrtc::rtp::Error> {
    if !sample_duration.is_zero() {
        let samples = (sample_duration.as_secs_f64() * 90_000.0) as u32;
        if samples > 0 {
            packetizer.skip_samples(samples);
        }
    }
    packetizer.packetize(nal_bytes, 0)
}

#[derive(Debug, Clone, PartialEq, Eq)]
enum ControlAction {
    RequestKeyframe,
    RequestStillRgb,
    Resize {
        width: u32,
        height: u32,
        mode: Option<String>,
    },
    Visibility {
        visible: bool,
    },
    Focus {
        focused: bool,
    },
}

fn parse_control_action(text: &str) -> Option<ControlAction> {
    let val: Value = serde_json::from_str(text).ok()?;
    match val.get("type").and_then(Value::as_str)? {
        "request_keyframe" => Some(ControlAction::RequestKeyframe),
        "request_still_rgb" => Some(ControlAction::RequestStillRgb),
        "visibility" => {
            let visible = val.get("visible").and_then(Value::as_bool)?;
            Some(ControlAction::Visibility { visible })
        }
        "focus" => {
            let focused = val.get("focused").and_then(Value::as_bool)?;
            Some(ControlAction::Focus { focused })
        }
        "resize" => {
            let width = val.get("width").and_then(Value::as_u64)? as u32;
            let height = val.get("height").and_then(Value::as_u64)? as u32;
            if !(320..=7680).contains(&width) || !(240..=4320).contains(&height) {
                return None;
            }
            let mode = val.get("mode").and_then(Value::as_str).map(str::to_owned);
            Some(ControlAction::Resize { width, height, mode })
        }
        _ => None,
    }
}

fn resolve_encode_target(source_w: u32, source_h: u32, requested_w: u32, requested_h: u32) -> (u32, u32) {
    let sw = source_w.max(64) & !1;
    let sh = source_h.max(64) & !1;
    if requested_w == 0 || requested_h == 0 || (requested_w >= sw && requested_h >= sh) {
        return (sw, sh);
    }
    let scale = (requested_w as f64 / sw as f64)
        .min(requested_h as f64 / sh as f64)
        .min(1.0);
    let w = ((sw as f64 * scale).round() as u32).clamp(320, sw) & !1;
    let h = ((sh as f64 * scale).round() as u32).clamp(240, sh) & !1;
    (w.max(64), h.max(64))
}

fn pack_encode_target(mode: Option<&str>, width: u32, height: u32) -> (u64, u32, u32, &'static str) {
    match mode {
        Some("540p") => (((960u64) << 32) | 540, 960, 540, "540p"),
        Some("720p") => (((1280u64) << 32) | 720, 1280, 720, "720p"),
        Some("1080p") | Some("auto") | Some("native") => (0, 1920, 1080, "1080p"),
        _ => {
            let rw = width.clamp(640, 3840) & !1;
            let rh = height.clamp(360, 2160) & !1;
            if rw >= 1920 && rh >= 1080 {
                (0, 1920, 1080, "1080p")
            } else {
                (((rw as u64) << 32) | rh as u64, rw, rh, "custom")
            }
        }
    }
}

#[derive(Default)]
struct VideoFeedback {
    refresh: AtomicU64,
    nack: AtomicU64,
    wake: Mutex<Option<Arc<Condvar>>>,
}

impl VideoFeedback {
    fn attach_wake(&self, cv: Arc<Condvar>) {
        if let Ok(mut guard) = self.wake.lock() {
            *guard = Some(cv);
        }
    }

    fn wake_only(&self) {
        let cv = self.wake.lock().ok().and_then(|g| g.clone());
        if let Some(cv) = cv {
            cv.notify_one();
        }
    }

    fn request_refresh(&self) -> u64 {
        let next = self.refresh.fetch_add(1, Ordering::Relaxed) + 1;
        self.wake_only();
        next
    }

    fn has_pending(&self, handled: u64) -> bool {
        self.refresh.load(Ordering::Relaxed) != handled
    }

    // Poll the primary sender so the registered NACK responder can resend cached RTP.
    // PLI/FIR require a fresh picture from our external encoder, not just a retransmit.
    async fn read(&self, sender: &RTCRtpSender, stop: &AtomicBool) {
        while !stop.load(Ordering::SeqCst) {
            let packets = match sender.read_rtcp().await {
                Ok((packets, _)) => packets,
                Err(err) => {
                    if !stop.load(Ordering::SeqCst) {
                        warn!(?err, "Video RTCP reader stopped");
                    }
                    break;
                }
            };
            for packet in packets {
                let p = packet.as_any();
                if p.is::<PictureLossIndication>() || p.is::<FullIntraRequest>() {
                    let count = self.request_refresh();
                    info!(rtcp_refresh = count, "收到 RTCP PLI/FIR 关键帧请求");
                } else if p.is::<TransportLayerNack>() {
                    self.nack.fetch_add(1, Ordering::Relaxed);
                }
            }
        }
    }

    // Snapshot the request generation. Only acknowledge it after queuing an actual IDR.
    // First recovery after a normal IDR runs with minimal cooldown (20 ms); repeated
    // recovery bursts are throttled (120 ms) to avoid flooding the link with IDRs.
    fn refresh_due(&self, handled: u64, age: Duration, last_was_recovery: bool) -> Option<u64> {
        let pending = self.refresh.load(Ordering::Relaxed);
        let cooldown = if last_was_recovery { PLI_BURST_COOLDOWN } else { PLI_FIRST_COOLDOWN };
        (pending != handled && age >= cooldown).then_some(pending)
    }
}

pub struct WebRtcSessionHandle {
    pub signal_tx: mpsc::UnboundedSender<Value>,
    pub stop_flag: Arc<AtomicBool>,
}

impl WebRtcSessionHandle {
    pub fn stop(&self) {
        self.stop_flag.store(true, Ordering::SeqCst);
        let _ = self.signal_tx.send(json!({"type": "stop_session"}));
    }
}

fn should_gather_ice_ip(ip: std::net::IpAddr, allow_ipv6: bool) -> bool {
    match ip {
        std::net::IpAddr::V4(v4) => !v4.is_loopback() && !v4.is_link_local() && !v4.is_unspecified(),
        std::net::IpAddr::V6(v6) => {
            allow_ipv6
                && !v6.is_loopback()
                && !v6.is_unspecified()
                && (v6.segments()[0] & 0xffc0) != 0xfe80
        }
    }
}

fn parse_ice_servers(val: Option<&Value>) -> Vec<RTCIceServer> {
    let mut servers = Vec::new();
    let Some(arr) = val.and_then(Value::as_array) else {
        return servers;
    };
    for item in arr {
        let mut urls = Vec::new();
        if let Some(u) = item.get("urls") {
            if let Some(s) = u.as_str() {
                urls.push(s.to_string());
            } else if let Some(list) = u.as_array() {
                for entry in list {
                    if let Some(s) = entry.as_str() {
                        urls.push(s.to_string());
                    }
                }
            }
        }
        if urls.is_empty() {
            continue;
        }
        let username = item
            .get("username")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let credential = item
            .get("credential")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        servers.push(RTCIceServer {
            urls,
            username,
            credential,
        });
    }
    servers
}

fn cpu_frame_rate(start_msg: &Value, temporal_rgb: bool) -> u64 {
    // Allow explicit PORTAL_STREAM_MAX_FPS (up to 120 Hz) for high-refresh CPU streaming experiments,
    // while retaining the verified 60 Hz default ceiling for OpenH264 unless opted in.
    let env_cap = std::env::var("PORTAL_STREAM_MAX_FPS")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
        .map(|v| v.clamp(5, 144));
    let ceiling = if temporal_rgb { 120 } else { env_cap.unwrap_or(60) };
    let default_fps = env_cap.unwrap_or(60);
    start_msg.pointer("/app_launch/max_fps").and_then(Value::as_u64)
        .unwrap_or(default_fps).clamp(5, ceiling)
}

fn adaptive_max_bitrate_bps(setting: Option<&str>) -> Option<u32> {
    match setting.map(str::trim).filter(|s| !s.is_empty()) {
        Some("0") | Some("off") | Some("none") => None,
        Some(raw) => raw
            .parse::<u32>()
            .ok()
            .filter(|&kbps| kbps > 0)
            .map(|kbps| kbps.clamp(500, 100_000).saturating_mul(1000)),
        None => Some(6_000_000),
    }
}

fn area_scaled_bitrate_bps(base_1080p_bps: u32, width: u32, height: u32) -> u32 {
    let pixels = (width as u64).saturating_mul(height as u64);
    let ref_pixels = 1920u64 * 1080u64;
    let scaled = (base_1080p_bps as u64).saturating_mul(pixels) / ref_pixels;
    (scaled as u32).clamp(1_200_000, base_1080p_bps.max(1_200_000))
}

fn should_skip_frames_for_rc(_max_bitrate_bps: Option<u32>, env_override: Option<&str>) -> bool {
    // OpenH264's internal frame skipper silently drops ~45% of active motion frames on real CAD
    // scenes (measured v9: 205/460 skipped). Keep it opt-in only; RTP pacer + NACK AIMD + QP=40
    // cap bound bursts smoothly without starving motion FPS.
    matches!(env_override.map(str::trim), Some("1" | "true" | "on"))
}

fn stream_profile(setting: Option<&str>) -> (Profile, &'static str) {
    match setting.map(str::trim).map(str::to_ascii_lowercase).as_deref() {
        Some("main") => (Profile::Main, "4d002a"),
        Some("high") => (Profile::High, "64002a"),
        _ => (Profile::Baseline, "42e02a"),
    }
}

fn default_profile_for_build(os_build: u32, setting: Option<&str>) -> (Profile, &'static str) {
    if setting.is_some_and(|s| !s.trim().is_empty()) {
        return stream_profile(setting);
    }
    if os_build >= 20348 {
        (Profile::Main, "4d002a")
    } else {
        (Profile::Baseline, "42e02a")
    }
}

fn resolve_session_profile(
    os_build: u32,
    env_override: Option<&str>,
    start_msg: &Value,
) -> (Profile, &'static str, bool) {
    let client_cpu_only = start_msg
        .pointer("/client_hints/cpu_only")
        .and_then(Value::as_bool)
        .unwrap_or(false);
    if env_override.is_some_and(|s| !s.trim().is_empty()) {
        let (p, id) = stream_profile(env_override);
        return (p, id, client_cpu_only);
    }
    if let Some(hint) = start_msg
        .pointer("/client_hints/profile")
        .and_then(Value::as_str)
    {
        if hint.eq_ignore_ascii_case("baseline") {
            return (Profile::Baseline, "42e02a", true);
        }
        if hint.eq_ignore_ascii_case("main") {
            return (Profile::Main, "4d002a", client_cpu_only);
        }
        if hint.eq_ignore_ascii_case("high") {
            return (Profile::High, "64002a", client_cpu_only);
        }
    }
    if client_cpu_only {
        return (Profile::Baseline, "42e02a", true);
    }
    let (p, id) = default_profile_for_build(os_build, None);
    (p, id, false)
}

fn periodic_idr_enabled(setting: Option<&str>) -> bool {
    !matches!(setting.map(str::trim), Some("0" | "false" | "off"))
}

fn screen_codec_config(config: EncoderConfig, profile: Profile) -> EncoderConfig {
    // Denoise defaults to false in openh264 0.9.10 and has no public builder.
    // Disable OpenH264's internal frame skipper here so adaptive=false never stalls at 2.5 FPS.
    config
        .profile(profile)
        .adaptive_quantization(false)
        .background_detection(false)
        .scene_change_detect(false)
        .skip_frames(false)
}

fn screen_config(config: EncoderConfig, qp: u8, parallel: bool, profile: Profile) -> EncoderConfig {
    let max_bitrate = adaptive_max_bitrate_bps(
        std::env::var("PORTAL_STREAM_MAX_BITRATE_KBPS").ok().as_deref(),
    );
    let skip_frames = should_skip_frames_for_rc(
        max_bitrate,
        std::env::var("PORTAL_STREAM_RC_SKIP_FRAMES").ok().as_deref(),
    );
    let config = screen_codec_config(config, profile)
        .usage_type(UsageType::CameraVideoRealTime)
        .complexity(Complexity::Low)
        .skip_frames(skip_frames);
    let config = if let Some(bps) = max_bitrate {
        config
            .rate_control_mode(RateControlMode::Bitrate)
            .bitrate(BitRate::from_bps(bps))
            .qp(QpRange::new(qp, qp.max(40)))
    } else {
        config
            .rate_control_mode(RateControlMode::Off)
            .qp(QpRange::new(qp, qp))
    };
    // Default to clean SM_SINGLE_SLICE so hardware decoders (e.g. Intel D3D11)
    // do not drop/reset on SM_SIZELIMITED_SLICE multi-slice IDRs. Opt-in via env.
    let slice_len = std::env::var("PORTAL_STREAM_MAX_SLICE_LEN")
        .ok()
        .and_then(|s| s.parse::<u32>().ok())
        .filter(|&v| v >= 1024);
    if parallel {
        let cfg = config.num_threads(4);
        if let Some(len) = slice_len { cfg.max_slice_len(len) } else { cfg }
    } else {
        config.num_threads(2)
    }
}

// Keep at most one inactive encoder on this session's encoding thread.
// A returning encoder must never predict from its pre-switch picture.
#[cfg(test)]
fn switch_h264_qp(
    active: &mut Encoder,
    spare: &mut Option<(u8, Encoder)>,
    from: u8,
    to: u8,
    reuse: bool,
    make: impl FnOnce(u8) -> Result<Encoder, openh264::Error>,
) -> Result<(), openh264::Error> {
    if !reuse {
        *active = make(to)?;
        return Ok(());
    }
    let next = match spare.take() {
        Some((qp, encoder)) if qp == to => encoder,
        _ => make(to)?,
    };
    *spare = Some((from, std::mem::replace(active, next)));
    active.force_intra_frame();
    Ok(())
}

fn tuned_threads(fixed_slices: u32) -> u16 {
    // fixed_slice_count bounds the session setting to 1..=8.
    (fixed_slices as u16).max(1)
}

#[test]
fn tuned_threads_follow_slice_count() {
    for (slices, threads) in [(0, 1), (1, 1), (2, 2), (4, 4), (8, 8)] {
        assert_eq!(tuned_threads(slices), threads);
    }
}

fn motion_qp_for_build(setting: Option<&str>, hybrid: bool, os_build: u32) -> u8 {
    setting
        .and_then(|s| s.parse::<u8>().ok())
        .filter(|qp| (16..=42).contains(qp))
        .unwrap_or(if hybrid { 28 } else if os_build >= 20348 { 26 } else { 20 })
}

fn motion_idr_interval(setting: Option<&str>) -> Duration {
    Duration::from_secs(setting.and_then(|s| s.parse().ok())
        .filter(|n| (2..=10).contains(n)).unwrap_or(2))
}

fn needs_idr(
    age: Duration,
    motion_gap: Option<Duration>,
    interval: Duration,
    periodic: bool,
    requested: bool,
) -> bool {
    // Respect configured GOP interval even when idle to avoid 2 s IDR CPU/bandwidth storms
    // across multi-open sessions; RTCP PLI/FIR still triggers immediate recovery.
    let _moving = motion_gap.is_some_and(|gap| gap < Duration::from_millis(250));
    requested || (periodic && age >= interval)
}

#[test]
fn ice_ip_filter_skips_loopback_apipa_and_default_ipv6() {
    use std::net::IpAddr;
    assert!(should_gather_ice_ip("10.0.3.31".parse::<IpAddr>().unwrap(), false));
    assert!(should_gather_ice_ip("192.168.100.1".parse::<IpAddr>().unwrap(), false));
    assert!(!should_gather_ice_ip("169.254.68.94".parse::<IpAddr>().unwrap(), false));
    assert!(!should_gather_ice_ip("127.0.0.1".parse::<IpAddr>().unwrap(), false));
    assert!(!should_gather_ice_ip("fe80::1".parse::<IpAddr>().unwrap(), true));
    assert!(!should_gather_ice_ip("2001:db8::1".parse::<IpAddr>().unwrap(), false));
    assert!(should_gather_ice_ip("2001:db8::1".parse::<IpAddr>().unwrap(), true));
}

#[test]
fn longer_motion_gop_never_delays_feedback_or_idle_recovery() {
    let two = Duration::from_secs(2);
    for value in [None, Some("0"), Some("11"), Some("bad")] {
        assert_eq!(motion_idr_interval(value), two);
    }
    let interval = motion_idr_interval(Some("8"));
    let moving = Some(Duration::from_millis(35));
    assert!(!needs_idr(two, moving, interval, true, false));
    assert!(needs_idr(two, moving, interval, true, true));
    assert!(needs_idr(interval, moving, interval, true, false));
    assert!(!needs_idr(two, None, interval, true, false));
    assert!(needs_idr(interval, None, interval, true, false));
    assert!(!needs_idr(two, Some(Duration::from_millis(250)), interval, true, false));
    assert!(needs_idr(two, moving, two, true, false));
    assert!(!needs_idr(Duration::from_secs(60), moving, interval, false, false));
    assert!(needs_idr(Duration::from_secs(60), moving, interval, false, true));
}

#[test]
fn h264_profile_selection_defaults_safely_and_idr_switch_is_opt_in() {
    assert_eq!(stream_profile(None).1, "42e02a");
    assert_eq!(stream_profile(Some("baseline")).1, "42e02a");
    assert_eq!(stream_profile(Some("MAIN")).1, "4d002a");
    assert_eq!(stream_profile(Some("high")).1, "64002a");
    assert!(periodic_idr_enabled(None));
    assert!(periodic_idr_enabled(Some("1")));
    assert!(!periodic_idr_enabled(Some("0")));
    assert!(!periodic_idr_enabled(Some("off")));
    // Pure-CPU clients negotiate Baseline CAVLC even on Server 2022 unless overridden.
    let cpu_hint = json!({"client_hints":{"profile":"baseline","cpu_only":true}});
    let (p1, id1, cpu1) = resolve_session_profile(20348, None, &cpu_hint);
    assert!(matches!(p1, Profile::Baseline) && id1 == "42e02a" && cpu1);
    let gpu_hint = json!({"client_hints":{"profile":"main","cpu_only":false}});
    let (p2, id2, cpu2) = resolve_session_profile(20348, None, &gpu_hint);
    assert!(matches!(p2, Profile::Main) && id2 == "4d002a" && !cpu2);
    let (p3, id3, cpu3) = resolve_session_profile(20348, Some("high"), &cpu_hint);
    assert!(matches!(p3, Profile::High) && id3 == "64002a" && cpu3);
    // Bitrate defaults to bounded 6 Mbps at 1080p, area-scaled down, with skip_frames opt-in only.
    assert_eq!(adaptive_max_bitrate_bps(None), Some(6_000_000));
    assert_eq!(adaptive_max_bitrate_bps(Some("0")), None);
    assert_eq!(adaptive_max_bitrate_bps(Some("4500")), Some(4_500_000));
    assert_eq!(area_scaled_bitrate_bps(6_000_000, 1920, 1080), 6_000_000);
    assert_eq!(area_scaled_bitrate_bps(6_000_000, 960, 540), 1_500_000);
    assert!(!should_skip_frames_for_rc(Some(6_000_000), None));
    assert!(should_skip_frames_for_rc(Some(6_000_000), Some("1")));
    assert_eq!(parse_control_action(r#"{"type":"visibility","visible":false}"#), Some(ControlAction::Visibility { visible: false }));
    assert_eq!(parse_control_action(r#"{"type":"focus","focused":true}"#), Some(ControlAction::Focus { focused: true }));
}

#[test]
fn cpu_frame_rate_honours_app_and_codec_limits() {
    for (requested, expected) in [(1, 5), (15, 15), (30, 30), (60, 60), (120, 60)] {
        assert_eq!(cpu_frame_rate(&json!({"app_launch":{"max_fps":requested}}), false), expected);
    }
    assert_eq!(cpu_frame_rate(&json!({}), false), 60);
}

#[test]
fn temporal_rate_requires_explicit_headroom() {
    for (requested, expected) in [(1, 5), (30, 30), (60, 60), (72, 72), (90, 90), (121, 120)] {
        let msg = json!({"app_launch":{"max_fps":requested}});
        assert_eq!(cpu_frame_rate(&msg, true), expected);
    }
    for msg in [json!({}), json!({"app_launch":{"max_fps":"90"}})] {
        assert_eq!(cpu_frame_rate(&msg, true), 60);
    }
}

// A dedicated launcher opts in for the entire lifetime of one scoped worker.
// Reject inconsistent deployments before creating a peer or accepting input.
fn check_present_v2(
    scoped: bool,
    compiled: bool,
    get: impl Fn(&str) -> Option<std::ffi::OsString>,
) -> Result<(), String> {
    let Some(required) = get("PORTAL_STREAM_REQUIRE_PRESENT_V2") else { return Ok(()) };
    if required != "1" || !scoped || !compiled {
        return Err("Required RGB v2 needs a scoped Windows present-lab + rgb-temporal worker".into());
    }
    let tag = get("PORTAL_PRESENT_LAB");
    if !tag.as_ref().and_then(|v| v.to_str()).is_some_and(|id|
        id.len() == 32 && id.bytes().all(|b| b.is_ascii_hexdigit()))
        || get("PDE_RGB_REPLAY").is_some()
    {
        return Err("Required RGB v2 needs a live application mapping".into());
    }
    for (key, expected) in [
        ("PDE_RGB_MASK", "1"), ("PDE_RGB_RECEIPT", "1"), ("PDE_RGB_PRESENT_EVENTS", "1"),
        ("PDE_RGB_MASK_FAST", "1"), ("PORTAL_STREAM_RGB_CAPTURE", "window"),
        ("PORTAL_STREAM_RGB_REFERENCE", "0"), ("PORTAL_STREAM_RGB", "1"),
        ("PORTAL_STREAM_RGB_PATHS", "1"), ("PORTAL_STREAM_PRINT_FULL", "0"),
    ] {
        if get(key).as_deref() != Some(std::ffi::OsStr::new(expected)) {
            return Err(format!("Required RGB v2: conflicting setting {key}"));
        }
    }
    Ok(())
}

pub fn validate_worker(scoped: bool) -> Result<(), String> {
    check_present_v2(scoped && crate::app_window::target_pid().is_some(),
        cfg!(all(windows, feature = "present-lab", feature = "rgb-temporal")),
        |key| std::env::var_os(key))
}

#[test]
fn required_live_rgb_rejects_incomplete_profiles_and_replay() {
    use std::ffi::OsString;
    let profile = |key: &str| Some(OsString::from(match key {
        "PORTAL_STREAM_RGB_CAPTURE" => "window",
        "PORTAL_STREAM_RGB_REFERENCE" | "PORTAL_STREAM_PRINT_FULL" => "0",
        "PORTAL_PRESENT_LAB" => "0123456789abcdef0123456789abcdef",
        "PDE_RGB_REPLAY" => return None,
        _ => "1",
    }));
    assert!(check_present_v2(false, false, |_| None).is_ok());
    assert!(check_present_v2(true, true, profile).is_ok());
    assert!(check_present_v2(false, true, profile).is_err());
    assert!(check_present_v2(true, false, profile).is_err());
    for bad in ["PORTAL_STREAM_REQUIRE_PRESENT_V2", "PORTAL_STREAM_RGB_CAPTURE", "PORTAL_PRESENT_LAB",
                "PDE_RGB_MASK", "PDE_RGB_RECEIPT", "PDE_RGB_PRESENT_EVENTS", "PDE_RGB_REPLAY"] {
        assert!(check_present_v2(true, true, |key| if key == bad {
            Some(OsString::from("invalid"))
        } else { profile(key) }).is_err(), "{bad}");
    }
}

pub async fn spawn_webrtc_session(
    session_id: String,
    start_msg: Value,
    outbound_ws_tx: mpsc::UnboundedSender<String>,
) -> Result<WebRtcSessionHandle, String> {
    let required_present = std::env::var_os("PORTAL_STREAM_REQUIRE_PRESENT_V2").is_some();
    if required_present && (start_msg["app_launch"]["remoteapp_sidecar"] != true
        || start_msg["app_launch"]["allow_guac_fallback"] != false)
    {
        return Err("Required RGB v2 needs a RemoteApp sidecar with automatic fallback disabled".into());
    }
    #[cfg(not(all(windows, feature = "present-lab")))]
    if std::env::var_os("PORTAL_PRESENT_LAB").is_some() {
        return Err("Application frames requested but this build lacks Windows present-lab".into());
    }
    let os_build = crate::capabilities::windows_build_number();
    let (selected_profile, profile_level_id, client_cpu_only) = resolve_session_profile(
        os_build,
        std::env::var("PORTAL_STREAM_PROFILE").ok().as_deref(),
        &start_msg,
    );
    info!(
        session_id = %session_id,
        os_build,
        profile_level_id,
        client_cpu_only,
        "已确定会话 H.264 Profile"
    );
    let mut media_engine = MediaEngine::default();
    let h264_cap = RTCRtpCodecCapability {
        mime_type: MIME_TYPE_H264.to_owned(),
        clock_rate: 90000,
        channels: 0,
        sdp_fmtp_line: format!(
            "level-asymmetry-allowed=1;packetization-mode=1;profile-level-id={profile_level_id}"
        ),
        rtcp_feedback: h264_rtcp_feedback(),
    };
    // Register our preferred H.264 profile FIRST on a free payload type (106)
    // so register_default_codecs()'s PT 125 (42e01f) never shadows 4d002a/42e02a.
    media_engine
        .register_codec(
            RTCRtpCodecParameters {
                capability: h264_cap.clone(),
                payload_type: 106,
                ..Default::default()
            },
            RTPCodecType::Video,
        )
        .map_err(|e| format!("register H264 {profile_level_id} codec failed: {e}"))?;
    media_engine
        .register_default_codecs()
        .map_err(|e| format!("register_default_codecs failed: {e}"))?;

    let mut registry = Registry::new();
    registry = register_default_interceptors(registry, &mut media_engine)
        .map_err(|e| format!("register_default_interceptors failed: {e}"))?;

    let allow_ipv6 = std::env::var("PORTAL_STREAM_ALLOW_IPV6").as_deref() == Ok("1");
    let mut setting_engine = SettingEngine::default();
    if !allow_ipv6 {
        setting_engine.set_network_types(vec![webrtc::ice::network_type::NetworkType::Udp4]);
    }
    setting_engine.set_ip_filter(Box::new(move |ip| should_gather_ice_ip(ip, allow_ipv6)));

    let api = APIBuilder::new()
        .with_media_engine(media_engine)
        .with_interceptor_registry(registry)
        .with_setting_engine(setting_engine)
        .build();

    let ice_servers = parse_ice_servers(start_msg.get("ice_servers"));
    let config = RTCConfiguration {
        ice_servers,
        ..Default::default()
    };

    let pc = Arc::new(
        api.new_peer_connection(config)
            .await
            .map_err(|e| format!("new_peer_connection failed: {e}"))?,
    );

    // 添加 H.264 视频轨道（Constrained Baseline Level 4.2 42e02a，适配 1080p60，
    // 显式声明 NACK/PLI/FIR 反馈，并通过 TrackLocalStaticRTP 使用可配安全 MTU）
    let rtp_mtu = rtp_outbound_mtu(std::env::var("PORTAL_STREAM_RTP_MTU").ok().as_deref());
    let video_track = Arc::new(TrackLocalStaticRTP::new(
        h264_cap,
        "video".to_owned(),
        "portal-stream".to_owned(),
    ));
    let video_sender = pc.add_track(Arc::clone(&video_track) as Arc<dyn TrackLocal + Send + Sync>)
        .await
        .map_err(|e| format!("add_track failed: {e}"))?;

    // 创建双 DataChannel：input-unreliable (鼠标高频移动) + input-reliable (按键/点击/控制)
    let key_guard = Arc::new(Mutex::new(StuckKeyGuard::default()));
    let dc_unreliable = pc
        .create_data_channel(
            "input-unreliable",
            Some(RTCDataChannelInit {
                ordered: Some(false),
                max_retransmits: Some(0),
                ..Default::default()
            }),
        )
        .await
        .map_err(|e| format!("create_data_channel(unreliable) failed: {e}"))?;

    let dc_reliable = pc
        .create_data_channel("input-reliable", None)
        .await
        .map_err(|e| format!("create_data_channel(reliable) failed: {e}"))?;

    // This diagnostic source must never accept input or fall back to screen capture.
    let replay = cfg!(feature = "rgb-timing") && std::env::var_os("PDE_RGB_REPLAY").is_some();
    let mask = std::env::var("PDE_RGB_MASK").as_deref() == Ok("1");
    if mask && (!cfg!(feature = "rgb-temporal") || crate::app_window::target_pid().is_none()) {
        return Err("Mask mode requires rgb-temporal and a target application".into());
    }
    #[cfg(feature = "rgb-lz4")]
    let rgb = if replay || ((mask || std::env::var("PORTAL_STREAM_RGB").as_deref() == Ok("1"))
        && crate::app_window::target_pid().is_some()) {
        match crate::rgb_channel::RgbChannel::offer(&pc).await {
            Ok(channel) => Some(channel),
            Err(err) if mask || replay => return Err(format!("Required RGB channel unavailable: {err}")),
            Err(err) => { warn!(%err, "RGB unavailable; retaining H.264"); None }
        }
    } else { None };

    #[cfg(feature = "rgb-lz4")]
    let still_rgb_dc = if std::env::var("PORTAL_STREAM_HYBRID_RGB").as_deref() == Ok("1")
        && !mask
        && !replay
        && rgb.is_none()
    {
        match pc.create_data_channel(STILL_RGB_CHANNEL_LABEL, None).await {
            Ok(dc) => Some(dc),
            Err(err) => {
                warn!(session_id = %session_id, %err, "创建动静双模静止 RGB 通道失败，继续纯 H.264");
                None
            }
        }
    } else {
        None
    };

    // Default OFF: uncompressed DataChannel tiles flooded SCTP (40 MB / 16.4 Mbps) on real CAD
    // menus and dialogs while starving <video> (triggering PLI storms). Opt in only via env = 1.
    let tiles_enabled_env = std::env::var("PORTAL_STREAM_TILES").as_deref() == Ok("1");
    let has_still_rgb = {
        #[cfg(feature = "rgb-lz4")]
        { still_rgb_dc.is_some() }
        #[cfg(not(feature = "rgb-lz4"))]
        { false }
    };
    let tile_dc = if tiles_enabled_env && !has_still_rgb && !mask && !replay {
        match pc.create_data_channel(TILE_CHANNEL_LABEL, None).await {
            Ok(dc) => Some(dc),
            Err(err) => {
                warn!(session_id = %session_id, %err, "创建 portal-tile-v1 通道失败，继续纯 H.264");
                None
            }
        }
    } else {
        None
    };
    let capture_wake = Arc::new(CaptureWake::new(std::time::Instant::now()));

    #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
    if required_present {
        let gate = rgb.as_ref().and_then(|c| c.surface_guard.clone())
            .ok_or("Missing required RGB input guard")?;
        key_guard.lock().map_err(|_| "Input guard unavailable")?.surface = Some(gate);
    }
    let guard_for_moves = Arc::clone(&key_guard);
    let wake_for_moves = Arc::clone(&capture_wake);
    dc_unreliable.on_message(Box::new(move |msg: DataChannelMessage| {
        let guard = Arc::clone(&guard_for_moves);
        let wake = Arc::clone(&wake_for_moves);
        Box::pin(async move {
            if !replay && !msg.is_string {
                if let Some(pkt) = parse_input_packet(&msg.data) {
                    wake.notify_input();
                    if let Ok(mut g) = guard.lock() {
                        g.dispatch_native(false, pkt);
                    }
                }
            }
        })
    }));

    let feedback = Arc::new(VideoFeedback::default());
    let feedback_for_ctrl = Arc::clone(&feedback);
    let guard_for_rel = Arc::clone(&key_guard);
    let wake_for_rel = Arc::clone(&capture_wake);
    // Coalesce releases of the two CAD rotation buttons into one refinement.
    let release_pending = Arc::new(AtomicBool::new(false));
    let still_rgb_requested = Arc::new(AtomicBool::new(false));
    let client_visible = Arc::new(AtomicBool::new(true));
    let client_focused = Arc::new(AtomicBool::new(true));
    // Packed (target_w << 32) | target_h for encoder-side resolution presets (0 = native source).
    let encode_target_dims = Arc::new(AtomicU64::new(0));
    let release_for_input = Arc::clone(&release_pending);
    let still_for_ctrl = Arc::clone(&still_rgb_requested);
    let enc_target_for_ctrl = Arc::clone(&encode_target_dims);
    let visible_for_ctrl = Arc::clone(&client_visible);
    let focused_for_ctrl = Arc::clone(&client_focused);
    let dc_rel_for_reply = Arc::clone(&dc_reliable);
    let sid_for_rel = session_id.clone();
    dc_reliable.on_message(Box::new(move |msg: DataChannelMessage| {
        let guard = Arc::clone(&guard_for_rel);
        let wake = Arc::clone(&wake_for_rel);
        let release = Arc::clone(&release_for_input);
        let still = Arc::clone(&still_for_ctrl);
        let enc_target = Arc::clone(&enc_target_for_ctrl);
        let vis = Arc::clone(&visible_for_ctrl);
        let foc = Arc::clone(&focused_for_ctrl);
        let dc_reply = Arc::clone(&dc_rel_for_reply);
        let fb = Arc::clone(&feedback_for_ctrl);
        let sid = sid_for_rel.clone();
        Box::pin(async move {
            if replay { return; }
            wake.notify_input();
            if msg.is_string {
                if let Ok(mut g) = guard.lock() { g.cancel_anchor(); }
                if let Ok(text) = std::str::from_utf8(&msg.data) {
                    #[cfg(all(test, windows, feature = "rgb-lz4"))]
                    crate::capture::window_capture_test::echo_control(text);
                    match parse_control_action(text) {
                        Some(ControlAction::RequestKeyframe) => {
                            let count = fb.request_refresh();
                            info!(session_id = %sid, refresh = count, "收到控制通道关键帧请求");
                        }
                        Some(ControlAction::RequestStillRgb) => {
                            release.store(true, Ordering::Relaxed);
                            still.store(true, Ordering::Relaxed);
                            fb.wake_only();
                            info!(session_id = %sid, "收到动静双模静止精修请求");
                        }
                        Some(ControlAction::Visibility { visible }) => {
                            let prev = vis.swap(visible, Ordering::Relaxed);
                            if visible && !prev {
                                fb.request_refresh();
                                wake.notify_input();
                            }
                            info!(session_id = %sid, visible, "前端标签可见性变化");
                        }
                        Some(ControlAction::Focus { focused }) => {
                            foc.store(focused, Ordering::Relaxed);
                        }
                        Some(ControlAction::Resize { width, height, mode }) => {
                            // Never mutate the target application window at runtime.
                            // Switch H.264 encoder output dimensions cleanly while keeping
                            // the application window and PRESENT2 capture surface stable.
                            let (packed, applied_w, applied_h, norm_mode) =
                                pack_encode_target(mode.as_deref(), width, height);
                            let prev = enc_target.swap(packed, Ordering::Relaxed);
                            if prev != packed {
                                still.store(true, Ordering::Relaxed);
                                fb.request_refresh();
                                info!(
                                    session_id = %sid,
                                    mode = norm_mode,
                                    width = applied_w,
                                    height = applied_h,
                                    "已切换编码侧推流清晰度（应用窗口保持不变）"
                                );
                            }
                            let reply = json!({
                                "type": "resolution_applied",
                                "mode": norm_mode,
                                "width": applied_w,
                                "height": applied_h,
                                "clamped": false,
                                "scaling": "encoder",
                            });
                            let _ = dc_reply.send_text(reply.to_string()).await;
                        }
                        None => info!(session_id = %sid, control = %text, "收到可靠通道控制指令"),
                    }
                }
                return;
            }
            if let Some(pkt) = parse_input_packet(&msg.data) {
                #[cfg(all(test, windows, feature = "rgb-lz4"))]
                if matches!(pkt, InputPacket::KeyScanCode { scancode: 15, is_down: true, .. })
                    && std::env::var_os("PDE_CAD_TABS").is_some() {
                    println!("PDE-TAB {}", std::time::SystemTime::now()
                        .duration_since(std::time::UNIX_EPOCH).unwrap().as_micros());
                }
                if let Ok(mut g) = guard.lock() {
                    let released = matches!(pkt, InputPacket::MouseButton { is_down: false, .. });
                    if !g.dispatch_native(true, pkt) {
                        warn!(session_id = %sid, "未投递可靠输入");
                    } else if released {
                        release.store(true, Ordering::Relaxed);
                    }
                }
            } else if let Ok(mut g) = guard.lock() {
                g.cancel_anchor();
            }
        })
    }));

    // Trickle ICE: 将本地 Candidate 通过门户信令发送给浏览器
    let sid_for_ice = session_id.clone();
    let ws_for_ice = outbound_ws_tx.clone();
    pc.on_ice_candidate(Box::new(move |cand: Option<RTCIceCandidate>| {
        let sid = sid_for_ice.clone();
        let ws_tx = ws_for_ice.clone();
        Box::pin(async move {
            if let Some(c) = cand {
                if let Ok(init) = c.to_json() {
                    let payload = json!({
                        "type": "ice_candidate",
                        "session_id": sid,
                        "candidate": init,
                    });
                    let _ = ws_tx.send(payload.to_string());
                }
            }
        })
    }));

    let stop_flag = Arc::new(AtomicBool::new(false));
    let connected_flag = Arc::new(AtomicBool::new(false));

    let stop_on_state = Arc::clone(&stop_flag);
    let conn_on_state = Arc::clone(&connected_flag);
    let guard_on_state = Arc::clone(&key_guard);
    let sid_on_state = session_id.clone();
    pc.on_peer_connection_state_change(Box::new(move |state: RTCPeerConnectionState| {
        let stop = Arc::clone(&stop_on_state);
        let conn = Arc::clone(&conn_on_state);
        let guard = Arc::clone(&guard_on_state);
        let sid = sid_on_state.clone();
        Box::pin(async move {
            info!(session_id = %sid, state = ?state, "WebRTC PeerConnection 状态变化");
            match state {
                RTCPeerConnectionState::Connected => {
                    conn.store(true, Ordering::SeqCst);
                }
                RTCPeerConnectionState::Failed
                | RTCPeerConnectionState::Closed => {
                    stop.store(true, Ordering::SeqCst);
                    if let Ok(mut g) = guard.lock() {
                        for release_pkt in g.drain_release_packets() {
                            inject_input_packet(&release_pkt, None);
                        }
                    }
                }
                RTCPeerConnectionState::Disconnected => {
                    if let Ok(mut g) = guard.lock() {
                        for release_pkt in g.drain_release_packets() { inject_input_packet(&release_pkt, None); }
                    }
                }
                _ => {}
            }
        })
    }));

    // 创建 SDP Offer 并通过信令发往浏览器
    let offer = pc
        .create_offer(None)
        .await
        .map_err(|e| format!("create_offer failed: {e}"))?;
    pc.set_local_description(offer.clone())
        .await
        .map_err(|e| format!("set_local_description failed: {e}"))?;

    let offer_msg = json!({
        "type": "offer",
        "session_id": session_id,
        "sdp": offer.sdp,
    });
    let _ = outbound_ws_tx.send(offer_msg.to_string());
    info!(session_id = %session_id, "已向浏览器发送 SDP Offer");

    // 启动信令接收任务（处理浏览器 Answer 和 ICE Candidate）
    let (signal_tx, mut signal_rx) = mpsc::unbounded_channel::<Value>();
    let pc_for_sig = Arc::clone(&pc);
    let stop_for_sig = Arc::clone(&stop_flag);
    let sid_for_sig = session_id.clone();
    let reader = Arc::clone(&feedback);
    let reader_stop = Arc::clone(&stop_flag);
    let rtcp_task = tokio::spawn(async move {
        reader.read(&video_sender, &reader_stop).await;
    });
    tokio::spawn(async move {
        let mut pending_candidates: Vec<RTCIceCandidateInit> = Vec::new();
        let mut remote_desc_set = false;

        loop {
            let msg = tokio::select! {
                message = signal_rx.recv() => match message {
                    Some(message) => message,
                    None => break,
                },
                _ = tokio::time::sleep(Duration::from_millis(100)) => {
                    if stop_for_sig.load(Ordering::SeqCst) { break; }
                    continue;
                }
            };
            if stop_for_sig.load(Ordering::SeqCst) {
                break;
            }
            let mtype = msg.get("type").and_then(Value::as_str).unwrap_or("");
            match mtype {
                "answer" => {
                    if let Some(sdp) = msg.get("sdp").and_then(Value::as_str) {
                        match RTCSessionDescription::answer(sdp.to_string()) {
                            Ok(desc) => {
                                if let Err(err) = pc_for_sig.set_remote_description(desc).await {
                                    error!(session_id = %sid_for_sig, ?err, "set_remote_description 失败");
                                } else {
                                    remote_desc_set = true;
                                    info!(session_id = %sid_for_sig, "已设置浏览器 SDP Answer");
                                    for cand in pending_candidates.drain(..) {
                                        let _ = pc_for_sig.add_ice_candidate(cand).await;
                                    }
                                }
                            }
                            Err(err) => {
                                error!(session_id = %sid_for_sig, ?err, "解析 SDP Answer 失败");
                            }
                        }
                    }
                }
                "ice_candidate" => {
                    if let Some(cand_val) = msg.get("candidate") {
                        if let Ok(init) =
                            serde_json::from_value::<RTCIceCandidateInit>(cand_val.clone())
                        {
                            if remote_desc_set {
                                if let Err(err) = pc_for_sig.add_ice_candidate(init).await {
                                    warn!(session_id = %sid_for_sig, ?err, "add_ice_candidate 失败");
                                }
                            } else {
                                pending_candidates.push(init);
                            }
                        }
                    }
                }
                _ => {}
            }
        }
        rtcp_task.abort();
        let _ = rtcp_task.await;
        let _ = pc_for_sig.close().await;
    });

    // 启动采集 + OpenH264 编码 + RTP 推流循环
    let target_fps = cpu_frame_rate(&start_msg, false);
    #[cfg(feature = "rgb-lz4")]
    let rgb_fps = cpu_frame_rate(&start_msg, mask);
    // Keep the low-latency encoder, idle suppression and release refinement even
    // when the operator disallows motion downscaling. The width cap still applies.
    let lock_resolution = std::env::var("PORTAL_STREAM_LOCK_RESOLUTION").as_deref() == Ok("1");
    let parallel = lock_resolution &&
        std::env::var("PORTAL_STREAM_PARALLEL_H264").as_deref() == Ok("1");
    let idr_interval = motion_idr_interval(
        std::env::var("PORTAL_STREAM_MOTION_IDR_SECONDS").ok().filter(|_| lock_resolution).as_deref()
    );
    let periodic_idr = periodic_idr_enabled(
        std::env::var("PORTAL_STREAM_IDR_PERIODIC").ok().as_deref(),
    );
    let adaptive = lock_resolution || std::env::var("PORTAL_STREAM_ADAPTIVE").as_deref() == Ok("1");
    let max_width = std::env::var("PORTAL_STREAM_MAX_WIDTH")
        .ok()
        .and_then(|v| v.parse::<usize>().ok())
        // A 1280-wide client plus window borders otherwise forces a full
        // StretchBlt on every frame and blurs small labels.
        .unwrap_or(if adaptive { 1920 } else { 1280 })
        .clamp(320, 3840);
    let stop_for_media = Arc::clone(&stop_flag);
    let conn_for_media = Arc::clone(&connected_flag);
    let sid_for_media = session_id.clone();
    tokio::spawn(async move {
        // 等待连接建立（最多 15 秒）
        let mut wait_ticks = 0u32;
        while !conn_for_media.load(Ordering::SeqCst) && !stop_for_media.load(Ordering::SeqCst) {
            tokio::time::sleep(Duration::from_millis(50)).await;
            wait_ticks += 1;
            if wait_ticks > 300 {
                warn!(session_id = %sid_for_media, "等待 WebRTC 连接超时，退出推流");
                stop_for_media.store(true, Ordering::SeqCst);
                return;
            }
        }
        if stop_for_media.load(Ordering::SeqCst) {
            return;
        }

        #[cfg(feature = "rgb-lz4")]
        if let Some(channel) = rgb {
            if let Err(err) = channel.run(stop_for_media.clone(), rgb_fps).await {
                warn!(session_id = %sid_for_media, %err, "RGB stopped");
            }
            if required_present {
                if !stop_for_media.swap(true, Ordering::SeqCst) {
                    let _ = outbound_ws_tx.send(json!({
                        "type": "error", "session_id": sid_for_media, "code": "present_rgb_stopped",
                        "message": "整窗 RGB 画面已中断，未切换其他图像来源。"
                    }).to_string());
                }
                return;
            }
            if stop_for_media.load(Ordering::Acquire) { return; }
        }
        if replay || mask { return; }
        info!(session_id = %sid_for_media, fps = target_fps, lock_resolution, parallel, max_width,
              "WebRTC 通道就绪，开始采集与 H.264 推流");
        let frame_interval = Duration::from_secs_f64(1.0 / target_fps as f64);
        let idle_p_every = idle_p_interval(std::env::var("PORTAL_STREAM_IDLE_P_MS").ok().as_deref());
        let idle_backoff_enabled = std::env::var("PORTAL_STREAM_IDLE_BACKOFF").as_deref() != Ok("0");
        let idle_max_ms = std::env::var("PORTAL_STREAM_IDLE_MAX_MS")
            .ok()
            .and_then(|v| v.parse::<u64>().ok())
            .unwrap_or(DEFAULT_IDLE_MAX_MS)
            .clamp(50, 2000);
        let idle_max_sleep = Duration::from_millis(idle_max_ms);
        let tile_threshold_pct = std::env::var("PORTAL_STREAM_TILE_THRESHOLD_PCT")
            .ok()
            .and_then(|v| v.parse::<f64>().ok())
            .filter(|v| v.is_finite())
            .unwrap_or(DEFAULT_TILE_THRESHOLD_PCT)
            .clamp(1.0, 50.0);
        let max_queue_pkts = std::env::var("PORTAL_STREAM_MAX_QUEUE_PKTS")
            .ok()
            .and_then(|v| v.parse::<usize>().ok())
            .unwrap_or(DEFAULT_MAX_QUEUE_PKTS)
            .clamp(16, 1024);
        let pkt_budget = Arc::new(PacketSlotBudget::new(max_queue_pkts));
        let pkt_budget_for_enc = Arc::clone(&pkt_budget);
        let tile_ready = Arc::new(AtomicBool::new(false));
        let tile_tx = tile_dc.map(|dc| {
            let (tx, rx) = mpsc::channel::<TileMsg>(8);
            spawn_tile_task(dc, Arc::clone(&tile_ready), rx, Arc::clone(&stop_for_media), sid_for_media.clone());
            tx
        });
        let tile_ready_for_enc = Arc::clone(&tile_ready);
        #[cfg(feature = "rgb-lz4")]
        let still_rgb_tx = still_rgb_dc.map(|dc| {
            let (tx, rx) = tokio::sync::watch::channel::<Option<(Vec<u8>, u16, u16)>>(None);
            spawn_still_rgb_task(dc, rx, Arc::clone(&stop_for_media), sid_for_media.clone());
            tx
        });
        #[cfg(feature = "rgb-lz4")]
        let hybrid_active = still_rgb_tx.is_some();
        #[cfg(not(feature = "rgb-lz4"))]
        let hybrid_active = false;
        let lock_resolution = lock_resolution || hybrid_active;
        let motion_qp = motion_qp_for_build(
            std::env::var("PORTAL_STREAM_MOTION_QP").ok().as_deref(),
            hybrid_active,
            os_build,
        );
        let idr_interval = if hybrid_active && std::env::var("PORTAL_STREAM_MOTION_IDR_SECONDS").is_err() {
            Duration::from_secs(6)
        } else {
            idr_interval
        };
        let queue_depth = frame_queue_depth_for_stream(
            std::env::var("PORTAL_STREAM_QUEUE_DEPTH").ok().as_deref(),
            lock_resolution,
            target_fps,
        );
        let live_agents = Arc::new(std::sync::atomic::AtomicU32::new(
            crate::app_window::count_running_agent_processes(),
        ));
        let live_agents_for_enc = Arc::clone(&live_agents);
        let sid_for_enc = sid_for_media.clone();
        let (frame_tx, mut frame_rx) = mpsc::channel::<(Vec<u8>, Duration, usize)>(queue_depth);
        let stop_enc = Arc::clone(&stop_for_media);
        #[cfg(windows)]
        let _timer_guard = TimerResolutionGuard::new();

        // One replaceable raw frame overlaps readback with conversion/encoding.
        // Encoded H.264 samples remain ordered because later frames depend on them.
        type RawFrame = (crate::capture::CapturedFrame, Option<u64>, std::time::Instant, f64, u64, u64);
        let raw_slot = Arc::new(Mutex::new(None::<RawFrame>));
        let raw_wake = Arc::new(Condvar::new());
        feedback.attach_wake(Arc::clone(&raw_wake));
        let raw_frame = Arc::new((Arc::clone(&raw_slot), Arc::clone(&raw_wake)));
        // Recycle only within this session. An unused 1080p buffer is ~8 MiB;
        // never wait for one or let the pool become a frame queue.
        let (recycle, recycled) = std::sync::mpsc::sync_channel::<Vec<u8>>(1);
        let capture_size = Arc::new(AtomicU64::new((max_width as u64) << 32));
        let size_for_capture = Arc::clone(&capture_size);
        let enc_target_for_encode = Arc::clone(&encode_target_dims);
        let enc_target_for_capture = Arc::clone(&encode_target_dims);
        let visible_for_capture = Arc::clone(&client_visible);
        let focused_for_capture = Arc::clone(&client_focused);
        let raw_for_capture = Arc::clone(&raw_frame);
        let stop_capture = Arc::clone(&stop_for_media);
        let wake_for_capture = Arc::clone(&capture_wake);
        let wake_for_encode = Arc::clone(&capture_wake);
        let focus_frame_interval = Duration::from_secs_f64(1.0 / (target_fps.min(30) as f64));
        std::thread::spawn(move || {
            let _rt_guard = crate::os_tuning::RealTimeGuard::enter_thread();
            let mut capture = DesktopCapture::new();
            let os_build = crate::capabilities::windows_build_number();
            let logical_cores = std::thread::available_parallelism()
                .map(|n| n.get() as u32)
                .unwrap_or(4);
            let mesa_threads = crate::capabilities::recommended_mesa_threads(logical_cores, 1);
            let selected_capture = crate::capabilities::recommended_capture_backend(
                os_build,
                cfg!(all(windows, feature = "wgc-window")),
                std::env::var("PORTAL_STREAM_CAPTURE").ok().as_deref(),
            );
            let use_present = std::env::var_os("PORTAL_PRESENT_LAB").is_some();
            // Explicit "wgc" opens WGC immediately; "auto" probes WindowDc FIRST
            // (avoiding Server 2022 WGC's ~67% DWM core overhead) and promotes to WGC
            // only if WindowDc is blank/occluded/layered/slow.
            #[cfg(all(windows, feature = "wgc-window"))]
            let mut wgc_reader: Option<crate::capture::wgc::WindowReader> = if selected_capture == "wgc" && !use_present {
                match crate::capture::wgc::WindowReader::open_video() {
                    Ok(reader) => {
                        info!(os_build, mesa_threads, "已启用显式 WGC 窗口采集路径");
                        Some(reader)
                    }
                    Err(err) => {
                        warn!(os_build, %err, "WGC 初始化失败，自动回退 GDI 混合采集");
                        None
                    }
                }
            } else {
                None
            };
            #[cfg(all(windows, feature = "wgc-window"))]
            let mut wgc_attempted_hwnd: isize = 0;
            info!(os_build, selected_capture, mesa_threads, idle_backoff_enabled, idle_max_ms, "采集策略已选定");
            let mut spare = None;
            let mut overwritten = 0u64;
            let mut failure_since: Option<std::time::Instant> = None;
            let mut next_frame = std::time::Instant::now();
            let mut last_agent_check = std::time::Instant::now() - Duration::from_secs(10);
            let mut cached_agents = 1u32;
            #[cfg(windows)]
            let auto_maximize = std::env::var("PORTAL_STREAM_AUTO_MAXIMIZE").as_deref() != Ok("0");
            #[cfg(windows)]
            let mut maximized_hwnds = std::collections::HashSet::<isize>::new();
            #[cfg(windows)]
            let target_pid = crate::app_window::target_pid();
            while !stop_capture.load(Ordering::SeqCst) {
                if !visible_for_capture.load(Ordering::Relaxed) {
                    // Hidden browser tab: pause capture and encode completely (0 CPU, 0 bps).
                    wake_for_capture.wait_sleep(Duration::from_millis(120));
                    next_frame = std::time::Instant::now();
                    continue;
                }
                if last_agent_check.elapsed() >= Duration::from_secs(2) {
                    cached_agents = crate::app_window::count_running_agent_processes();
                    last_agent_check = std::time::Instant::now();
                }
                let active_interval = if client_cpu_only
                    && cached_agents > 1
                    && !focused_for_capture.load(Ordering::Relaxed)
                {
                    frame_interval.max(focus_frame_interval)
                } else {
                    frame_interval
                };
                #[cfg(windows)]
                if auto_maximize && !use_present {
                    let req_w = (enc_target_for_capture.load(Ordering::Relaxed) >> 32) as u32;
                    let tiled_viewport = req_w > 0 && req_w < 1600;
                    if !tiled_viewport {
                        if let Some(pid) = target_pid {
                            if crate::app_window::auto_maximize_once(pid, &mut maximized_hwnds) {
                                info!(pid, "已自动最大化应用主窗口以适配 1080p 画面");
                            }
                        }
                    }
                }
                let clean_streak = wake_for_capture.clean_streak.load(Ordering::Relaxed);
                let backoff_sleep = if idle_backoff_enabled && !use_present {
                    idle_capture_sleep(clean_streak, wake_for_capture.since_input(), active_interval, idle_max_sleep)
                } else {
                    active_interval
                };
                let in_idle_backoff = backoff_sleep > active_interval;
                #[cfg(all(windows, feature = "wgc-window"))]
                let wgc_wait = if let Some(reader) = wgc_reader.as_ref() {
                    if in_idle_backoff {
                        // Do not spin on Server 2022 WGC duplicate FrameArrived ticks while idle;
                        // wake immediately on user input or at the bounded idle probe interval.
                        wake_for_capture.wait_sleep(backoff_sleep);
                        reader.drain_notifications();
                        crate::capture::wgc::WaitOutcome::Arrived
                    } else {
                        reader.wait_timeout(Duration::from_millis(25))
                    }
                } else {
                    crate::capture::wgc::WaitOutcome::Polling
                };
                #[cfg(all(windows, feature = "present-lab"))]
                let woke_from_present = if !matches!(wgc_wait, crate::capture::wgc::WaitOutcome::Polling) {
                    false
                } else {
                    match capture.wait_for_present() {
                        Ok(woke) => woke,
                        Err(err) => {
                            error!(%err, "Application frame provider unavailable");
                            break;
                        }
                    }
                };
                #[cfg(not(all(windows, feature = "present-lab")))]
                let woke_from_present = false;
                let started = std::time::Instant::now();
                let requested_size = size_for_capture.load(Ordering::Relaxed);
                let requested_width = (requested_size >> 32) as usize;
                let requested_height = (requested_size & 0xffff_ffff) as usize;
                let buffer = spare.take().or_else(|| recycled.try_recv().ok()).unwrap_or_default();
                #[cfg(all(windows, feature = "wgc-window"))]
                let capture_result = if let Some(reader) = wgc_reader.as_mut() {
                    match reader.read_for(buffer, wgc_wait) {
                        Ok(Some(frame)) => {
                            let target_w = requested_width;
                            let target_h = (requested_height != 0).then_some(requested_height);
                            if target_w > 0 && frame.width > target_w {
                                let scaled_h = target_h.unwrap_or_else(|| (frame.height * target_w / frame.width).max(2) & !1);
                                Ok(resize_frame(&frame, target_w & !1, scaled_h & !1))
                            } else {
                                Ok(frame)
                            }
                        }
                        Ok(None) => {
                            if stop_capture.load(Ordering::SeqCst) {
                                break;
                            }
                            continue;
                        }
                        Err(err) => {
                            warn!(os_build, %err, "WGC 采集中断，自动回退 GDI 混合采集");
                            wgc_reader = None;
                            capture.capture_reusing(requested_width, (requested_height != 0).then_some(requested_height), Vec::new())
                        }
                    }
                } else {
                    capture.capture_reusing(requested_width, (requested_height != 0).then_some(requested_height), buffer)
                };
                #[cfg(all(windows, feature = "wgc-window"))]
                if selected_capture == "auto" && !use_present && wgc_reader.is_none() {
                    let (hint, hwnd_key) = capture.backend_hint();
                    if hint == crate::capture::CaptureBackendHint::FallbackNeeded
                        && hwnd_key != 0
                        && wgc_attempted_hwnd != hwnd_key
                    {
                        wgc_attempted_hwnd = hwnd_key;
                        match crate::capture::wgc::WindowReader::open_video() {
                            Ok(reader) => {
                                info!(os_build, hwnd = hwnd_key, "WindowDc 不适用/偏慢/被遮挡，自动晋升至 WGC");
                                wgc_reader = Some(reader);
                            }
                            Err(err) => {
                                info!(os_build, hwnd = hwnd_key, %err, "WGC 晋升失败，保留 GDI PrintClient/Full 兜底");
                            }
                        }
                    }
                }
                #[cfg(not(all(windows, feature = "wgc-window")))]
                let capture_result = capture.capture_reusing(requested_width, (requested_height != 0).then_some(requested_height), buffer);
                match capture_result {
                    Ok(frame) => {
                        failure_since = None;
                        let capture_ms = started.elapsed().as_secs_f64() * 1000.0;
                        #[cfg(all(windows, feature = "present-lab"))]
                        let present_seq = capture.present_clean_sequence();
                        #[cfg(not(all(windows, feature = "present-lab")))]
                        let present_seq = None;
                        let (slot, ready) = &*raw_for_capture;
                        let Ok(mut pending) = slot.lock() else { break; };
                        if let Some((old, ..)) = pending.take() {
                            spare = Some(old.bgra);
                            overwritten += 1;
                        }
                        *pending = Some((frame, present_seq, started, capture_ms, requested_size, overwritten));
                        ready.notify_one();
                    }
                    Err(err) => {
                        let failure = failure_since.get_or_insert_with(std::time::Instant::now);
                        // Heavy CAE solvers (e.g. Fluent cx2220) can spend 20-45 s loading after
                        // their launcher exits before showing the main GUI window.
                        #[cfg(windows)]
                        let wait_limit = if (err == crate::capture::NO_APP_WINDOW
                            || err == "Application UI thread busy")
                            && target_pid.is_some_and(|p| !crate::app_window::owned_pids(p).is_empty())
                        {
                            Duration::from_secs(60)
                        } else {
                            Duration::from_secs(15)
                        };
                        #[cfg(not(windows))]
                        let wait_limit = Duration::from_secs(15);
                        if failure.elapsed() >= wait_limit {
                            error!(%err, wait_s = wait_limit.as_secs(), "Desktop capture unavailable, ending stream");
                            break;
                        }
                        std::thread::sleep(Duration::from_millis(100));
                    }
                }
                // When PRESENT2 already woke on a fresh swap, hand off immediately with
                // zero artificial sleep unless the app exceeds the target_fps cap.
                let now = std::time::Instant::now();
                if in_idle_backoff {
                    #[cfg(all(windows, feature = "wgc-window"))]
                    let already_slept = wgc_reader.is_some();
                    #[cfg(not(all(windows, feature = "wgc-window")))]
                    let already_slept = false;
                    if !already_slept {
                        let remaining = backoff_sleep.saturating_sub(now.duration_since(started));
                        if !remaining.is_zero() {
                            wake_for_capture.wait_sleep(remaining);
                        }
                    }
                    next_frame = std::time::Instant::now();
                } else if woke_from_present {
                    let min_next = started + active_interval;
                    if let Some(remaining) = min_next.checked_duration_since(now) {
                        std::thread::sleep(remaining);
                    }
                    next_frame = std::time::Instant::now();
                } else {
                    next_frame += active_interval;
                    if let Some(remaining) = next_frame.checked_duration_since(now) {
                        wake_for_capture.wait_sleep(remaining);
                    } else {
                        next_frame = now;
                    }
                }
            }
            stop_capture.store(true, Ordering::SeqCst);
            raw_for_capture.1.notify_one();
        });
        std::thread::spawn(move || {
            let _rt_guard = crate::os_tuning::RealTimeGuard::enter_thread();
            enum SessionEncoder {
                Stock(Encoder),
                Tuned(crate::openh264_tuned::TunedH264Encoder),
            }
            impl SessionEncoder {
                fn is_tuned(&self) -> bool {
                    matches!(self, Self::Tuned(_))
                }
                fn set_qp_range(&mut self, min_qp: u8, max_qp: u8) -> Result<(), String> {
                    match self {
                        Self::Stock(_) => Err("Stock encoder lacks online QP update".into()),
                        Self::Tuned(enc) => enc.set_qp_range(min_qp, max_qp),
                    }
                }
                fn set_dims_and_qp(
                    &mut self,
                    width: u32,
                    height: u32,
                    min_qp: u8,
                    max_qp: u8,
                    target_bps: Option<u32>,
                ) -> Result<(), String> {
                    match self {
                        Self::Stock(_) => Err("Stock encoder lacks online dims update".into()),
                        Self::Tuned(enc) => enc.set_dims_and_qp(width as i32, height as i32, min_qp, max_qp, target_bps),
                    }
                }
                fn set_bitrate_bps(&mut self, target_bps: u32, max_bps: u32) -> Result<(), String> {
                    match self {
                        Self::Stock(_) => Ok(()),
                        Self::Tuned(enc) => enc.set_bitrate_bps(target_bps, max_bps),
                    }
                }
                fn current_bitrate_bps(&self) -> u32 {
                    match self {
                        Self::Stock(_) => 0,
                        Self::Tuned(enc) => enc.current_bitrate_bps(),
                    }
                }
                fn force_intra_frame(&mut self) {
                    match self {
                        Self::Stock(enc) => enc.force_intra_frame(),
                        Self::Tuned(enc) => enc.force_intra_frame(),
                    }
                }
                fn encode_yuv(&mut self, yuv: &ReusableYuvBuffer, ts_ms: u64) -> Result<(Vec<u8>, bool), String> {
                    match self {
                        Self::Stock(enc) => enc
                            .encode_at(yuv, Timestamp::from_millis(ts_ms))
                            .map(|bs| (bs.to_vec(), bs.frame_type() == FrameType::IDR))
                            .map_err(|e| format!("{e:?}")),
                        Self::Tuned(enc) => enc.encode_at(yuv, ts_ms),
                    }
                }
            }
            let logical_cores = std::thread::available_parallelism()
                .map(|n| n.get() as u32)
                .unwrap_or(4);
            let cabac = crate::openh264_tuned::cabac_enabled(
                selected_profile,
                std::env::var("PORTAL_STREAM_CABAC").ok().as_deref(),
            );
            let active_agents = crate::app_window::count_running_agent_processes();
            let fixed_slices = crate::openh264_tuned::adaptive_fixed_slice_count(
                os_build,
                parallel,
                logical_cores,
                active_agents,
                std::env::var("PORTAL_STREAM_FIXED_SLICES").ok().as_deref(),
            );
            let max_bitrate_bps = adaptive_max_bitrate_bps(
                std::env::var("PORTAL_STREAM_MAX_BITRATE_KBPS").ok().as_deref(),
            );
            let skip_frames = should_skip_frames_for_rc(
                max_bitrate_bps,
                std::env::var("PORTAL_STREAM_RC_SKIP_FRAMES").ok().as_deref(),
            );
            let slice_len = std::env::var("PORTAL_STREAM_MAX_SLICE_LEN")
                .ok()
                .and_then(|s| s.parse::<u32>().ok())
                .filter(|&v| v >= 1024);
            let num_threads = tuned_threads(fixed_slices);
            let screen_content = crate::openh264_tuned::screen_content_enabled(
                std::env::var("PORTAL_STREAM_USAGE").ok().as_deref(),
            );
            let deblocking_idc = crate::openh264_tuned::deblocking_idc_for_build(
                os_build,
                std::env::var("PORTAL_STREAM_DEBLOCKING").ok().as_deref(),
            );
            let use_tuned = cabac || fixed_slices >= 2;
            info!(
                os_build,
                profile_level_id,
                cabac,
                active_agents,
                fixed_slices,
                motion_qp,
                queue_depth,
                screen_content,
                deblocking_idc,
                target_fps,
                tuned_threads = ?use_tuned.then_some(num_threads),
                use_tuned,
                ?max_bitrate_bps,
                skip_frames,
                "H.264 编码器策略已选定"
            );
            let make_encoder = |qp: u8| -> Result<SessionEncoder, String> {
                if use_tuned {
                    let (min_qp, max_qp) = if adaptive {
                        if max_bitrate_bps.is_some() {
                            (qp, qp.max(40))
                        } else {
                            (qp, qp)
                        }
                    } else {
                        (0, 51)
                    };
                    return crate::openh264_tuned::TunedH264Encoder::new(
                        crate::openh264_tuned::TunedConfig {
                            max_fps: target_fps as f32,
                            profile: selected_profile,
                            cabac,
                            fixed_slices,
                            max_slice_len: slice_len,
                            num_threads,
                            min_qp,
                            max_qp,
                            target_bitrate_bps: if adaptive { max_bitrate_bps } else { None },
                            skip_frames: adaptive && skip_frames,
                            screen_content,
                            deblocking_idc,
                        },
                    )
                    .map(SessionEncoder::Tuned);
                }
                let config = EncoderConfig::new().max_frame_rate(FrameRate::from_hz(target_fps as f32));
                let config = if adaptive {
                    screen_config(config, qp, parallel, selected_profile)
                } else {
                    screen_codec_config(config, selected_profile)
                };
                Encoder::with_api_config(OpenH264API::from_source(), config)
                    .map(SessionEncoder::Stock)
                    .map_err(|e| format!("{e:?}"))
            };
            let reuse_qp = cfg!(feature = "present-lab") && parallel && lock_resolution
                && std::env::var("PORTAL_STREAM_REUSE_H264_QP").as_deref() == Ok("1");
            let mut spare_encoder = None;
            let mut encoder_qp = if adaptive { motion_qp } else { 23 };
            let mut encoder_dims: (u32, u32) = (0, 0);
            let mut last_target_packed: u64 = 0;
            let mut yuv_buf = ReusableYuvBuffer::default();
            let mut prev_present_seq: Option<u64> = None;
            let mut encoder = match make_encoder(encoder_qp) {
                Ok(enc) => enc,
                Err(err) => {
                    error!(?err, "初始化 OpenH264 编码器失败");
                    stop_enc.store(true, Ordering::SeqCst);
                    return;
                }
            };
            let mut tick: u64 = 0;
            let mut previous = None;
            let mut pipeline = None;
            let origin = std::time::Instant::now();
            let mut previous_capture = origin;
            let mut previous_sample = origin;
            let mut last_keyframe = origin;
            let initial_idr_phase = session_idr_phase_offset(&sid_for_enc, idr_interval);
            let mut periodic_idr_staggered = false;
            let mut last_motion = None;
            let mut handled_refresh = 0;
            let mut last_idr_was_recovery = false;
            let mut last_overwritten = 0u64;
            let mut idr_count = 0u64;
            let mut pending_refinement = false;
            #[cfg(feature = "rgb-lz4")]
            let mut present_still = std::env::var_os("PORTAL_PRESENT_LAB").map(|_| PresentStill::default());
            let mut last_observed_seq = None;
            let mut source_updates = 0u64;
            let mut unchanged_video_frames = 0u64;
            let mut still_queued = 0u64;
            let mut encoded_count = 0u64;
            let mut dirty_frames = 0u64;
            let mut openh264_skips = 0u64;
            let mut skipped_count = 0u64;
            let mut backpressure_skips = 0u64;
            let mut report_at = origin;
            let mut bwe_at = origin;
            let mut agents_at = origin;
            let mut last_bwe_nack = 0u64;
            let mut last_nack_at = origin;
            let mut capture_total = 0.0;
            let mut conversion_total = 0.0;
            let mut encode_total = 0.0;
            let mut tile_encoder = crate::portal_tile::TileEncoder::new();
            let mut tile_wire = Vec::with_capacity(256 * 1024);
            let mut tile_mode_active = false;
            let mut tile_phase: u8 = 0;
            let mut small_tile_streak: u32 = 0;
            let mut motion_tile_cooldown: u8 = 0;
            // ~160 ms at 60 Hz prevents slow-orbit dips from thrashing lossless tile keyframes,
            // while idle settle enters lossless tile mode quickly after interaction stops.
            const TILE_ENTER_STREAK: u32 = 10;
            let mut tile_frames = 0u64;
            let mut tile_bytes = 0u64;
            let mut pkt_admission_skips = 0u64;
            let mut ema_p_bytes: usize = 8 * 1024;
            while !stop_enc.load(Ordering::SeqCst) {
                let (slot, ready) = &*raw_frame;
                let Ok(pending) = slot.lock() else { break; };
                let Ok((mut pending, _)) = ready.wait_timeout_while(
                    pending, Duration::from_millis(50), |frame| {
                        frame.is_none()
                            && (tile_mode_active || !feedback.has_pending(handled_refresh))
                            && !stop_enc.load(Ordering::SeqCst)
                    },
                ) else { break; };
                let taken = pending.take();
                drop(pending);
                let (frame, present_seq, started, capture_ms, requested_size, overwritten, is_idle_replay) =
                    if let Some((f, pseq, s, c, rs, ov)) = taken {
                        last_overwritten = ov;
                        (f, pseq, s, c, rs, ov, false)
                    } else if (enc_target_for_encode.load(Ordering::Relaxed) != last_target_packed
                        || (!tile_mode_active && feedback.refresh_due(handled_refresh, last_keyframe.elapsed(), last_idr_was_recovery).is_some()))
                        && previous.is_some()
                    {
                        (
                            previous.take().unwrap(),
                            prev_present_seq,
                            std::time::Instant::now(),
                            0.0,
                            capture_size.load(Ordering::Relaxed),
                            last_overwritten,
                            true,
                        )
                    } else {
                        continue;
                    };
                // A frame already in flight can use the old surface after a size request.
                // Discard it so dimension changes do not look like renewed motion.
                if requested_size != capture_size.load(Ordering::Relaxed) {
                    continue;
                }
                // Count distinct clean publications observed at the encoder input,
                // even if this sample is subsequently dropped under backpressure.
                if !is_idle_replay && present_seq.is_some() && present_seq != last_observed_seq {
                    last_observed_seq = present_seq;
                    source_updates += 1;
                }
                // Single producer: only the network consumer can change capacity
                // until our next send. Discard raw work before advancing H.264
                // references, consuming release/PLI state or changing the RTP clock.
                if lock_resolution && frame_tx.capacity() == 0 {
                    if frame_tx.is_closed() { break; }
                    if is_idle_replay {
                        previous = Some(frame);
                    } else {
                        backpressure_skips += 1;
                        let _ = recycle.try_send(frame.bgra);
                    }
                    continue;
                }
                capture_total += capture_ms;
                let elapsed_ms = started.duration_since(previous_capture).as_millis() as u64;
                previous_capture = started;
                let tiles_live = tile_tx.is_some() && tile_ready_for_enc.load(Ordering::Relaxed);
                let target_packed_now = enc_target_for_encode.load(Ordering::Relaxed);
                let mut tile_pct_hint: Option<f64> = None;
                let mut skipped_probe_in_motion = false;
                if tiles_live && !is_idle_replay && target_packed_now == last_target_packed {
                    let prev_bgra = previous.as_ref()
                        .filter(|p| p.width == frame.width && p.height == frame.height)
                        .map(|p| p.bgra.as_slice());
                    // During sustained H.264 motion, skip redundant full-frame tile scanning for
                    // 3 frames at a time and use RotatingQuarter sampling when probing so tile
                    // fallback adds near-zero CPU overhead.
                    let skip_probe = !tile_mode_active && prev_bgra.is_some() && motion_tile_cooldown > 0;
                    if skip_probe {
                        motion_tile_cooldown -= 1;
                        skipped_probe_in_motion = true;
                    } else {
                    let use_exact = prev_bgra.is_none()
                        || (tile_mode_active && wake_for_encode.clean_streak.load(Ordering::Relaxed) >= 15);
                    let sample_mode = if use_exact {
                        crate::portal_tile::SampleMode::Exact
                    } else {
                        let p = tile_phase;
                        tile_phase = (tile_phase + 1) & 3;
                        crate::portal_tile::SampleMode::RotatingQuarter { phase: p }
                    };
                    let force_all = !tile_mode_active && prev_bgra.is_none();
                    let can_compress_now = tile_mode_active
                        || prev_bgra.is_none()
                        || small_tile_streak.saturating_add(1) >= TILE_ENTER_STREAK;
                    if let Ok(Some((count, pct))) = encode_tile_batch(
                        &mut tile_encoder,
                        prev_bgra,
                        &frame.bgra,
                        frame.width,
                        frame.height,
                        sample_mode,
                        force_all,
                        tile_threshold_pct,
                        !can_compress_now,
                        &mut tile_wire,
                    ) {
                        tile_pct_hint = Some(pct);
                        let is_small_update = count != u16::MAX && pct <= tile_threshold_pct;
                        if count == 0 {
                            small_tile_streak = small_tile_streak.saturating_add(1);
                            motion_tile_cooldown = 0;
                            wake_for_encode.clean_streak.fetch_add(1, Ordering::Relaxed);
                        } else if is_small_update {
                            small_tile_streak = small_tile_streak.saturating_add(1);
                            motion_tile_cooldown = 0;
                            if small_tile_streak >= TILE_ENTER_STREAK
                                && wake_for_encode.since_input() >= Duration::from_millis(600)
                            {
                                // Sustained background small-area ticks (e.g. 1 Hz counters/status)
                                // stay at 10 Hz instead of bursting 60 Hz; a transient motion dip (<10 frames)
                                // must never trigger idle backoff or flap into lossless tile keyframes.
                                wake_for_encode.clean_streak.store(12, Ordering::Relaxed);
                            } else {
                                wake_for_encode.clean_streak.store(0, Ordering::Relaxed);
                            }
                        } else {
                            small_tile_streak = 0;
                            motion_tile_cooldown = 3;
                            wake_for_encode.clean_streak.store(0, Ordering::Relaxed);
                        }
                        if count == 0 && tile_mode_active {
                            skipped_count += 1;
                            let _ = recycle.try_send(frame.bgra);
                            if report_at.elapsed() >= Duration::from_secs(5) {
                                info!(
                                    adaptive, lock_resolution, encoded_count, dirty_frames,
                                    openh264_skips, source_updates, unchanged_video_frames,
                                    still_queued, skipped_count, overwritten, backpressure_skips,
                                    pkt_admission_skips, tile_frames, tile_bytes, tile_mode_active,
                                    idr_count, motion_idr_seconds = idr_interval.as_secs(),
                                    rtcp_nack = feedback.nack.load(Ordering::Relaxed),
                                    rtcp_refresh = feedback.refresh.load(Ordering::Relaxed),
                                    handled_refresh, capture_total_ms = capture_total,
                                    conversion_total_ms = conversion_total, parallel,
                                    encode_total_ms = encode_total, elapsed_s = origin.elapsed().as_secs_f64(),
                                    "stream_metrics"
                                );
                                report_at = std::time::Instant::now();
                            }
                            continue;
                        }
                        let may_enter_tile = tile_mode_active
                            || prev_bgra.is_none()
                            || small_tile_streak >= TILE_ENTER_STREAK;
                        let settle_lossless = count == 0 && !tile_mode_active && small_tile_streak >= TILE_ENTER_STREAK;
                        if (is_small_update || settle_lossless) && may_enter_tile {
                            let enter_tile = !tile_mode_active;
                            if enter_tile && prev_bgra.is_some() {
                                let _ = encode_tile_batch(
                                    &mut tile_encoder, None, &frame.bgra, frame.width, frame.height,
                                    crate::portal_tile::SampleMode::Exact, true, 100.0, false, &mut tile_wire,
                                );
                            }
                            let mut payload = std::mem::take(&mut tile_wire);
                            let payload_len = payload.len();
                            let total_tiles = (frame.width.div_ceil(64) * frame.height.div_ceil(64)) as u16;
                            let send_count = if enter_tile { total_tiles } else { count };
                            let flags = if enter_tile { TILE_FLAG_KEYFRAME } else { 0 };
                            let hdr = encode_tile_header(payload_len, frame.width as u16, frame.height as u16, send_count, flags);
                            if let Some(ref tx) = tile_tx {
                                if tx.try_send(TileMsg { header: hdr, payload: std::mem::take(&mut payload) }).is_ok() {
                                    tile_mode_active = true;
                                    tile_frames += 1;
                                    tile_bytes += (hdr.len() + payload_len) as u64;
                                    dirty_frames += 1;
                                    if let Some(old) = previous.replace(frame) {
                                        let _ = recycle.try_send(old.bgra);
                                    }
                                    continue;
                                }
                            }
                            tile_wire = payload;
                        } else if !is_small_update && tile_mode_active {
                            tile_mode_active = false;
                            let hdr = encode_tile_header(0, frame.width as u16, frame.height as u16, 0, TILE_FLAG_HIDE);
                            if let Some(ref tx) = tile_tx {
                                let _ = tx.try_send(TileMsg { header: hdr, payload: Vec::new() });
                            }
                        }
                    }
                    }
                }
                let dirty = if is_idle_replay {
                    0.0
                } else if let Some(pct) = tile_pct_hint {
                    (pct / 100.0) as f32
                } else if skipped_probe_in_motion {
                    // Within the 3-frame cooldown after >tile_threshold_pct motion, skip
                    // scanning 8.3 MB via dirty_area_lower_bound; frame 4 re-probes automatically.
                    1.0
                } else if lock_resolution && present_seq.is_some() && prev_present_seq.is_some() {
                    // PRESENT2 sequence directly tracks genuine FreeCAD swaps without
                    // scanning 8.3 MB of BGRA memory on every frame.
                    if present_seq == prev_present_seq { 0.0 } else { 1.0 }
                } else if adaptive {
                    dirty_area_lower_bound(&frame, previous.as_ref(), MOTION_THRESHOLD)
                } else {
                    1.0
                };
                if !is_idle_replay {
                    if tile_pct_hint.is_none() {
                        if dirty == 0.0 {
                            wake_for_encode.clean_streak.fetch_add(1, Ordering::Relaxed);
                        } else {
                            wake_for_encode.clean_streak.store(0, Ordering::Relaxed);
                        }
                    }
                    prev_present_seq = present_seq;
                }
                let (base_width, base_height) = if lock_resolution {
                    // Follow live window and popup geometry, not the previous height.
                    (frame.width as u32, frame.height as u32)
                } else {
                    let width = frame.source_width.min(max_width).max(2) & !1;
                    (width as u32, (frame.source_height * width / frame.source_width) as u32 & !1)
                };
                let new_pipeline = || {
                    AdaptiveStreamPipeline::new(
                        TIER_CPU_WARP_SOFT,
                        base_width,
                        base_height,
                        lock_resolution,
                    )
                };
                let controller = pipeline.get_or_insert_with(new_pipeline);
                if controller.base_width != base_width
                    || controller.base_height != base_height
                {
                    spare_encoder = None;
                    pending_refinement = false;
                    *controller = new_pipeline();
                }
                if adaptive && release_pending.swap(false, Ordering::Relaxed) {
                    #[cfg(feature = "rgb-lz4")]
                    let skip_h264_still = still_rgb_tx.is_some();
                    #[cfg(not(feature = "rgb-lz4"))]
                    let skip_h264_still = false;
                    if !skip_h264_still {
                        controller.request_refinement();
                    }
                }
                let force_still = still_rgb_requested.swap(false, Ordering::Relaxed);
                let mut handled_by_still_rgb = false;
                #[cfg(feature = "rgb-lz4")]
                if let Some(ref tx) = still_rgb_tx {
                    let valid = (64..=1920).contains(&frame.width)
                        && (64..=1080).contains(&frame.height)
                        && frame.bgra.len() == frame.width * frame.height * 4;
                    if valid && !tx.is_closed() {
                        // A deferred request belongs to RGB. It must not trigger a
                        // second H.264 QP switch/IDR while the camera is moving.
                        handled_by_still_rgb = force_still;
                        let ready = match &mut present_still {
                            Some(gate) => gate.ready(started.duration_since(origin), force_still,
                                dirty > 0.0, is_idle_replay),
                            None => force_still || (still_queued == 0 && encoded_count == 0),
                        };
                        if ready && tx.send(Some((
                            frame.bgra.clone(),
                            frame.width as u16,
                            frame.height as u16,
                        ))).is_ok() {
                            still_queued += 1;
                        }
                    }
                }
                let decision = if (force_still && !handled_by_still_rgb) || (adaptive && pending_refinement) {
                    FrameDecision::EncodeStillRefinement { width: base_width, height: base_height, qp: 16 }
                } else if adaptive {
                    controller.evaluate_frame(dirty, elapsed_ms)
                } else {
                    FrameDecision::EncodeNative {
                        width: frame.width as u32,
                        height: frame.height as u32,
                        qp: 23,
                    }
                };
                // Also recover during sustained motion. A feedback request must override
                // dirty-frame suppression, without forcing a resize or a QP change.
                let age = last_keyframe.elapsed();
                let requested = feedback.refresh_due(handled_refresh, age, last_idr_was_recovery);
                if dirty > MOTION_THRESHOLD {
                    last_motion = Some(std::time::Instant::now());
                }
                let target_packed = enc_target_for_encode.load(Ordering::Relaxed);
                let target_changed = target_packed != last_target_packed;
                last_target_packed = target_packed;
                let target_req_w = (target_packed >> 32) as u32;
                let target_req_h = (target_packed & 0xffff_ffff) as u32;
                let effective_idr_interval = if !periodic_idr_staggered && idr_count >= 1 {
                    idr_interval.saturating_sub(initial_idr_phase).max(Duration::from_secs(2))
                } else {
                    idr_interval
                };
                let keepalive = target_changed
                    || needs_idr(age, last_motion.map(|t| t.elapsed()), effective_idr_interval,
                        periodic_idr, requested.is_some());
                let idle_p = idle_p_every.is_some_and(|iv| encoded_count > 0 && previous_sample.elapsed() >= iv);
                let mut queued = false;
                if !matches!(decision, FrameDecision::SkipStillFrame) || keepalive || idle_p {
                    let (raw_w, raw_h, qp) = match decision {
                        FrameDecision::EncodeNative { width, height, qp } => {
                            (width, height, if adaptive || hybrid_active { motion_qp } else { qp })
                        }
                        FrameDecision::EncodeDownscaled {
                            width, height, qp, ..
                        }
                        | FrameDecision::EncodeStillRefinement { width, height, qp } => {
                            (width, height, qp)
                        }
                        FrameDecision::SkipStillFrame => {
                            (frame.width as u32, frame.height as u32, encoder_qp)
                        }
                    };
                    let (width, height) = resolve_encode_target(raw_w, raw_h, target_req_w, target_req_h);
                    if adaptive && !lock_resolution && target_req_w == 0 {
                        // Capture motion frames directly at encoding size only when no fixed
                        // encoder-side preset is active. A refinement waits for a fresh native
                        // capture, so a low-resolution frame is never upscaled as HD.
                        capture_size.store(((width as u64) << 32) | height as u64, Ordering::Relaxed);
                        if matches!(decision, FrameDecision::EncodeStillRefinement { .. }) {
                            pending_refinement = frame.width != width as usize || frame.height != height as usize;
                            if pending_refinement {
                                previous = Some(frame);
                                continue;
                            }
                            controller.consecutive_heavy_frames = 0;
                        }
                    }
                    let dims_changed = encoder_dims != (0, 0) && encoder_dims != (width, height);
                    let switching = adaptive && qp != encoder_qp;
                    let target_bps_for_dims = if adaptive {
                        max_bitrate_bps.map(|base| area_scaled_bitrate_bps(base, width, height))
                    } else {
                        None
                    };
                    let mut qp_updated_online = false;
                    if dims_changed {
                        let (min_qp, max_qp) = if target_bps_for_dims.is_some() {
                            (qp, qp.max(40))
                        } else {
                            (qp, qp)
                        };
                        let inline_res = encoder.set_dims_and_qp(width, height, min_qp, max_qp, target_bps_for_dims);
                        if inline_res.is_ok() {
                            encoder_qp = qp;
                            encoder_dims = (width, height);
                            encoder.force_intra_frame();
                            qp_updated_online = true;
                            info!(width, height, qp, ?target_bps_for_dims, "在线调整 H.264 分辨率（零重建）");
                        } else {
                            spare_encoder = None;
                            match make_encoder(qp) {
                                Ok(enc) => {
                                    encoder = enc;
                                    encoder_qp = qp;
                                    encoder_dims = (width, height);
                                    if let Some(bps) = target_bps_for_dims {
                                        let _ = encoder.set_bitrate_bps(bps, bps);
                                    }
                                    encoder.force_intra_frame();
                                    info!(width, height, qp, "分辨率变更，已重建 H.264 编码器");
                                }
                                Err(err) => {
                                    error!(?err, width, height, qp, "重建 H.264 编码器失败");
                                    break;
                                }
                            }
                        }
                    } else if switching {
                        let max_qp = if target_bps_for_dims.is_some() { qp.max(40) } else { qp };
                        if encoder.is_tuned() && encoder.set_qp_range(qp, max_qp).is_ok() {
                            // Zero-rebuild online QP change: emit a crisp P-frame instead of
                            // destroying the thread pool and spamming oversized IDRs.
                            encoder_qp = qp;
                            qp_updated_online = true;
                        } else {
                            let switch_res: Result<(), String> = if !reuse_qp {
                                make_encoder(qp).map(|enc| {
                                    encoder = enc;
                                })
                            } else {
                                let next = match spare_encoder.take() {
                                    Some((saved_qp, enc)) if saved_qp == qp => Ok(enc),
                                    _ => make_encoder(qp),
                                };
                                next.map(|enc| {
                                    spare_encoder = Some((encoder_qp, std::mem::replace(&mut encoder, enc)));
                                    encoder.force_intra_frame();
                                })
                            };
                            if let Err(err) = switch_res {
                                error!(%err, encoder_qp, qp, "切换 H.264 编码器失败");
                                break;
                            }
                            encoder_qp = qp;
                        }
                    }
                    if encoder_dims == (0, 0) {
                        encoder_dims = (width, height);
                        if let Some(bps) = target_bps_for_dims {
                            let _ = encoder.set_bitrate_bps(bps, bps);
                        }
                    }
                    if agents_at.elapsed() >= Duration::from_secs(2) {
                        live_agents_for_enc.store(
                            crate::app_window::count_running_agent_processes(),
                            Ordering::Relaxed,
                        );
                        agents_at = std::time::Instant::now();
                    }
                    // Lightweight NACK-driven AIMD bitrate controller for shared VPN multi-open.
                    if encoder.is_tuned() && bwe_at.elapsed() >= Duration::from_millis(500) {
                        if let Some(cap_bps) = target_bps_for_dims {
                            let cur_nack = feedback.nack.load(Ordering::Relaxed);
                            let delta_nack = cur_nack.saturating_sub(last_bwe_nack);
                            last_bwe_nack = cur_nack;
                            let cur_bps = encoder.current_bitrate_bps().max(800_000);
                            let floor_bps = (cap_bps / 3).max(800_000);
                            if delta_nack >= 3 {
                                last_nack_at = std::time::Instant::now();
                                let factor = if delta_nack >= 15 { 0.72 } else { 0.85 };
                                let next_bps = ((cur_bps as f64 * factor) as u32).max(floor_bps);
                                if next_bps < cur_bps {
                                    let _ = encoder.set_bitrate_bps(next_bps, next_bps);
                                }
                            } else if cur_bps < cap_bps && last_nack_at.elapsed() >= Duration::from_secs(6) {
                                let next_bps = ((cur_bps as f64 * 1.05) as u32).min(cap_bps);
                                if next_bps > cur_bps {
                                    let _ = encoder.set_bitrate_bps(next_bps, next_bps);
                                }
                            }
                        }
                        bwe_at = std::time::Instant::now();
                    }
                    let is_refinement = matches!(decision, FrameDecision::EncodeStillRefinement { .. });
                    let will_force_idr = keepalive || (is_refinement && !(qp_updated_online || (encoder.is_tuned() && !dims_changed)));
                    let est_pkts = ema_p_bytes.div_ceil(rtp_mtu).max(1);
                    if !will_force_idr && !dims_changed && !switching && !pkt_budget_for_enc.can_admit(est_pkts, false) {
                        pkt_admission_skips += 1;
                        let _ = recycle.try_send(frame.bgra);
                        continue;
                    }
                    if will_force_idr {
                        encoder.force_intra_frame();
                    }
                    let encode_started = std::time::Instant::now();
                    let scaled;
                    let selected =
                        if width as usize != frame.width || height as usize != frame.height {
                            scaled = resize_frame(&frame, width as usize, height as usize);
                            &scaled
                        } else {
                            &frame
                        };
                    yuv_buf.fill_from_bgra(selected);
                    conversion_total += encode_started.elapsed().as_secs_f64() * 1000.0;
                    if !is_idle_replay && dirty > 0.0 {
                        dirty_frames += 1;
                    }
                    match encoder.encode_yuv(&yuv_buf, origin.elapsed().as_millis() as u64) {
                        Ok((nal_bytes, idr)) => {
                            if switching && reuse_qp && (nal_bytes.is_empty() || !idr) {
                                error!(qp, "切换 H.264 编码器后缺少独立关键帧，停止推流");
                                break;
                            }
                            let encode_ms = encode_started.elapsed().as_secs_f64() * 1000.0;
                            encode_total += encode_ms;
                            if adaptive && matches!(decision, FrameDecision::EncodeNative { .. }) {
                                controller.record_native_cost(
                                    dirty, capture_ms.max(encode_ms), frame_interval.as_secs_f64() * 1000.0,
                                );
                            }
                            let duration = if encoded_count == 0 {
                                Duration::ZERO
                            } else {
                                started.duration_since(previous_sample)
                            };
                            if !nal_bytes.is_empty() {
                                if !idr {
                                    ema_p_bytes = (ema_p_bytes * 3 + nal_bytes.len()) / 4;
                                }
                                let pkt_count = nal_bytes.len().div_ceil(rtp_mtu).max(1);
                                pkt_budget_for_enc.reserve(pkt_count);
                                if frame_tx.blocking_send((nal_bytes, duration, pkt_count)).is_err() {
                                    pkt_budget_for_enc.release(pkt_count);
                                    break;
                                }
                                if idr {
                                    if !periodic_idr_staggered && requested.is_none() && idr_count >= 1 {
                                        periodic_idr_staggered = true;
                                    }
                                    last_keyframe = std::time::Instant::now();
                                    idr_count += 1;
                                    last_idr_was_recovery = requested.is_some();
                                    if let Some(generation) = requested {
                                        handled_refresh = generation;
                                    }
                                }
                                previous_sample = started;
                                encoded_count += 1;
                                if dirty == 0.0 {
                                    unchanged_video_frames += 1;
                                }
                                queued = true;
                            } else {
                                openh264_skips += 1;
                            }
                        }
                        Err(err) => {
                            error!(?err, "H.264 编码失败");
                            break;
                        }
                    }
                    if adaptive
                        && (tick % 30 == 0
                            || matches!(decision, FrameDecision::EncodeStillRefinement { .. }))
                    {
                        info!(width, height, qp, dirty_lower_bound = dirty, ?decision, "CPU adaptive frame");
                    }
                } else {
                    skipped_count += 1;
                }
                // Slow changes must accumulate against the last queued picture.
                let unused = if is_idle_replay || (adaptive && queued) { previous.replace(frame) } else { Some(frame) };
                if let Some(old) = unused {
                    let _ = recycle.try_send(old.bgra);
                }
                tick = tick.wrapping_add(1);
                if report_at.elapsed() >= Duration::from_secs(5) {
                    info!(
                        adaptive,
                        lock_resolution,
                        encoded_count,
                        dirty_frames,
                        openh264_skips,
                        source_updates,
                        unchanged_video_frames,
                        still_queued,
                        skipped_count,
                        overwritten,
                        backpressure_skips,
                        pkt_admission_skips,
                        tile_frames,
                        tile_bytes,
                        tile_mode_active,
                        idr_count,
                        motion_idr_seconds = idr_interval.as_secs(),
                        live_agents = live_agents_for_enc.load(Ordering::Relaxed),
                        queue_depth,
                        rtcp_nack = feedback.nack.load(Ordering::Relaxed),
                        rtcp_refresh = feedback.refresh.load(Ordering::Relaxed),
                        handled_refresh,
                        capture_total_ms = capture_total,
                        conversion_total_ms = conversion_total,
                        parallel,
                        encode_total_ms = encode_total,
                        elapsed_s = origin.elapsed().as_secs_f64(),
                        "stream_metrics"
                    );
                    report_at = std::time::Instant::now();
                }
            }
            stop_enc.store(true, Ordering::SeqCst);
        });

        let mut sent_frames: u64 = 0;
        let per_stream_pace_bps = rtp_pace_bytes_per_sec(std::env::var("PORTAL_STREAM_RTP_PACE_MBPS").ok().as_deref());
        let total_pace_bps = total_rtp_pace_bytes_per_sec(std::env::var("PORTAL_STREAM_TOTAL_PACE_MBPS").ok().as_deref());
        let init_agents = live_agents.load(Ordering::Relaxed);
        let init_pace_bps = effective_pace_bytes_per_sec(per_stream_pace_bps, total_pace_bps, init_agents);
        let mut packetizer = new_packetizer(
            rtp_mtu,
            0,
            0,
            Box::new(H264Payloader::default()),
            Box::new(new_random_sequencer()),
            90_000,
        );
        info!(
            session_id = %sid_for_media,
            rtp_mtu,
            active_agents = init_agents,
            pace_mbps = init_pace_bps.map(|b| b / 125_000.0).unwrap_or(0.0),
            total_pace_mbps = total_pace_bps.map(|b| b / 125_000.0).unwrap_or(0.0),
            "H.264 RTP 打包器已初始化"
        );
        let mut next_send_at = tokio::time::Instant::now();
        while !stop_for_media.load(Ordering::SeqCst) {
            match frame_rx.recv().await {
                Some((nal_bytes, sample_duration, pkt_count)) => {
                    let cur_agents = live_agents.load(Ordering::Relaxed);
                    let pace_bps = effective_pace_bytes_per_sec(per_stream_pace_bps, total_pace_bps, cur_agents);
                    let burst_bytes = effective_pace_burst_bytes(cur_agents);
                    let bytes = Bytes::from(nal_bytes);
                    let packets = match packetize_h264_frame(&mut packetizer, &bytes, sample_duration) {
                        Ok(pkts) => pkts,
                        Err(err) => {
                            pkt_budget.release(pkt_count);
                            warn!(session_id = %sid_for_media, ?err, "H.264 RTP 打包失败，结束推流");
                            break;
                        }
                    };
                    let mut failed = false;
                    let mut batch_bytes = 0usize;
                    let now = tokio::time::Instant::now();
                    if now > next_send_at {
                        next_send_at = now;
                    }
                    for pkt in packets {
                        let wire_bytes = pkt.payload.len() + 40;
                        if let Err(err) = video_track.write_rtp(&pkt).await {
                            warn!(session_id = %sid_for_media, ?err, "写入 H.264 RTP 包失败，结束推流");
                            failed = true;
                            break;
                        }
                        if let Some(bps) = pace_bps {
                            batch_bytes += wire_bytes;
                            if batch_bytes >= burst_bytes {
                                next_send_at += rtp_pace_delay(batch_bytes, bps);
                                batch_bytes = 0;
                                tokio::time::sleep_until(next_send_at).await;
                            }
                        }
                    }
                    pkt_budget.release(pkt_count);
                    if let Some(bps) = pace_bps {
                        if batch_bytes > 0 {
                            next_send_at += rtp_pace_delay(batch_bytes, bps);
                        }
                    }
                    if failed {
                        break;
                    }
                    sent_frames += 1;
                    if sent_frames == 1 || sent_frames % 100 == 0 {
                        info!(session_id = %sid_for_media, sent_frames, "H.264 推流正常");
                    }
                }
                None => break,
            }
        }
        stop_for_media.store(true, Ordering::SeqCst);
        info!(session_id = %sid_for_media, sent_frames, "WebRTC 推流任务已退出");
    });

    Ok(WebRtcSessionHandle {
        signal_tx,
        stop_flag,
    })
}

#[test]
fn qp_switch_reuses_only_the_session_spare_and_restarts_decoding() {
    use openh264::{decoder::Decoder, formats::YUVSource};
    for reuse in [false, true] {
        let mut created = 0;
        let mut make = |qp| {
            created += 1;
            let config = screen_config(EncoderConfig::new(), qp, true, Profile::Baseline)
                .max_slice_len(32768);
            Encoder::with_api_config(OpenH264API::from_source(), config)
        };
        let mut active = make(20).unwrap();
        let mut spare = None;
        let mut current = 20;
        let mut decoder = Decoder::new().unwrap();
        for (i, qp) in [20, 20, 16, 20, 20, 16, 20].into_iter().enumerate() {
            let switched = qp != current;
            if switched {
                switch_h264_qp(&mut active, &mut spare, current, qp, reuse, &mut make).unwrap();
                current = qp;
            }
            let yuv = bgra_to_yuv(&crate::capture::synthetic_frame(640, 360, i as u64));
            let stream = active.encode_at(&yuv, Timestamp::from_millis(i as u64 * 20)).unwrap();
            let bytes = stream.to_vec();
            let image = decoder.decode(&bytes).unwrap().unwrap();
            assert_eq!(image.dimensions(), (640, 360));
            if switched {
                assert_eq!(stream.frame_type(), FrameType::IDR);
                let mut independent = Decoder::new().unwrap();
                let fresh = independent.decode(&bytes).unwrap().unwrap();
                assert_eq!((image.y(), image.u(), image.v()), (fresh.y(), fresh.u(), fresh.v()));
            }
        }
        assert_eq!(created, if reuse { 2 } else { 5 });
        assert_eq!(spare.is_some(), reuse);
    }
}

#[test]
fn parallel_h264_keeps_one_decodable_hd_picture_per_sample() {
    use openh264::{decoder::Decoder, formats::YUVSource};
    let config = EncoderConfig::new().max_frame_rate(FrameRate::from_hz(60.0));
    let mut encoder = Encoder::with_api_config(OpenH264API::from_source(),
        screen_config(config, 20, true, Profile::Baseline)).unwrap();
    let mut decoder = Decoder::new().unwrap();
    for tick in 0..3 {
        let frame = crate::capture::synthetic_frame(1920, 1080, tick);
        let yuv = bgra_to_yuv(&frame);
        if tick == 2 { encoder.force_intra_frame(); }
        let encoded = encoder.encode_at(&yuv, Timestamp::from_millis(tick * 17)).unwrap();
        if tick != 1 { assert_eq!(encoded.frame_type(), FrameType::IDR); }
        let bytes = encoded.to_vec();
        let image = decoder.decode(&bytes).unwrap().expect("missing complete picture");
        assert_eq!(image.dimensions(), (1920, 1080));
        // Check both ends of the moving bar, not just the first slice.
        for y in [3, 1076] {
            let x = tick as usize * 12 + 20;
            assert!(image.y()[image.strides().0 * y + x] > 100);
        }
    }
}

#[test]
fn recovery_coalesces_requests_without_losing_late_feedback() {
    let feedback = VideoFeedback::default();
    feedback.nack.store(3, Ordering::Relaxed);
    assert_eq!(feedback.refresh_due(0, Duration::from_secs(1), false), None);
    feedback.refresh.store(7, Ordering::Relaxed);
    // First recovery after a normal IDR uses 250 ms cooldown.
    assert_eq!(feedback.refresh_due(0, Duration::from_millis(249), false), None);
    let snapshot = feedback.refresh_due(0, Duration::from_millis(250), false).unwrap();
    assert_eq!(snapshot, 7);
    assert_eq!(feedback.refresh_due(0, Duration::from_millis(250), false), Some(7)); // No IDR queued yet.
    // Subsequent PLI burst after a recovery IDR uses 600 ms cooldown to avoid IDR storms.
    feedback.refresh.fetch_add(1, Ordering::Relaxed);
    assert_eq!(feedback.refresh_due(snapshot, Duration::from_millis(599), true), None);
    assert_eq!(feedback.refresh_due(snapshot, Duration::from_millis(600), true), Some(8));
    assert_eq!(feedback.refresh_due(8, Duration::from_secs(1), true), None);
}

#[test]
fn rtp_pacing_config_and_delay_match_budget() {
    assert_eq!(rtp_pace_bytes_per_sec(Some("0")), None);
    assert_eq!(rtp_pace_bytes_per_sec(None), Some(DEFAULT_RTP_PACE_MBPS * 125_000.0));
    assert_eq!(rtp_pace_bytes_per_sec(Some("999")), Some(200.0 * 125_000.0));
    assert_eq!(rtp_pace_bytes_per_sec(Some("16")), Some(2_000_000.0));
    assert_eq!(rtp_pace_delay(10_000, 2_000_000.0), Duration::from_millis(5));
}

#[test]
fn rtp_mtu_clamps_and_packetizer_respects_vpn_safe_budget() {
    use webrtc::rtp::sequence::new_fixed_sequencer;
    assert_eq!(rtp_outbound_mtu(None), DEFAULT_RTP_OUTBOUND_MTU);
    assert_eq!(rtp_outbound_mtu(Some("invalid")), DEFAULT_RTP_OUTBOUND_MTU);
    assert_eq!(rtp_outbound_mtu(Some("200")), MIN_RTP_OUTBOUND_MTU);
    assert_eq!(rtp_outbound_mtu(Some("1500")), MAX_RTP_OUTBOUND_MTU);
    assert_eq!(rtp_outbound_mtu(Some("1000")), 1000);

    let mut packetizer = new_packetizer(
        1050, 96, 1, Box::new(H264Payloader::default()), Box::new(new_fixed_sequencer(1)), 90_000,
    );
    let mut big_nalu = vec![0x65u8];
    big_nalu.resize(40_000, 0xAB);
    let pkts = packetize_h264_frame(&mut packetizer, &Bytes::from(big_nalu), Duration::ZERO).unwrap();
    assert!(pkts.len() >= 38);
    assert!(pkts.iter().all(|p| p.payload.len() <= 1050));

    let next = packetize_h264_frame(
        &mut packetizer,
        &Bytes::from_static(&[0x41, 1, 2, 3]),
        Duration::from_secs(2),
    ).unwrap();
    assert_eq!(next[0].header.timestamp.wrapping_sub(pkts[0].header.timestamp), 180_000);
    assert_eq!(next[0].header.sequence_number, pkts.last().unwrap().header.sequence_number + 1);
}

#[test]
fn h264_feedback_advertises_nack_pli_fir_and_parses_control_actions() {
    let fb = h264_rtcp_feedback();
    assert!(fb.iter().any(|f| f.typ == "nack" && f.parameter.is_empty()));
    assert!(fb.iter().any(|f| f.typ == "nack" && f.parameter == "pli"));
    assert!(fb.iter().any(|f| f.typ == "ccm" && f.parameter == "fir"));
    assert_eq!(parse_control_action(r#"{"type":"request_keyframe"}"#), Some(ControlAction::RequestKeyframe));
    assert_eq!(parse_control_action(r#"{"type":"request_still_rgb"}"#), Some(ControlAction::RequestStillRgb));
    assert_eq!(
        parse_control_action(r#"{"type":"resize","width":1920,"height":1028,"mode":"auto"}"#),
        Some(ControlAction::Resize { width: 1920, height: 1028, mode: Some("auto".to_owned()) })
    );
    assert_eq!(parse_control_action(r#"{"type":"resize","width":1920}"#), None);
    assert_eq!(parse_control_action("not-json"), None);
    assert_eq!(resolve_encode_target(1920, 1080, 0, 0), (1920, 1080));
    assert_eq!(resolve_encode_target(1920, 1080, 1920, 1080), (1920, 1080));
    assert_eq!(resolve_encode_target(1920, 1080, 2560, 1440), (1920, 1080));
    assert_eq!(resolve_encode_target(1920, 1080, 1280, 720), (1280, 720));
    assert_eq!(resolve_encode_target(1920, 1080, 960, 540), (960, 540));
    assert_eq!(pack_encode_target(Some("720p"), 1280, 720), ((1280u64 << 32) | 720, 1280, 720, "720p"));
    assert_eq!(pack_encode_target(Some("540p"), 960, 540), ((960u64 << 32) | 540, 960, 540, "540p"));
    assert_eq!(pack_encode_target(Some("1080p"), 1920, 1080), (0, 1920, 1080, "1080p"));
    assert_eq!(pack_encode_target(Some("auto"), 1920, 1028), (0, 1920, 1080, "1080p"));
    assert_eq!(motion_qp_for_build(None, false, 17763), 20);
    assert_eq!(motion_qp_for_build(None, false, 20348), 26);
    assert_eq!(motion_qp_for_build(Some("20"), false, 20348), 20);
    assert_eq!(motion_qp_for_build(None, true, 20348), 28);
    assert_eq!(motion_qp_for_build(Some("30"), true, 20348), 30);
    assert_eq!(motion_qp_for_build(Some("99"), true, 20348), 28);
}

fn frame_queue_depth(setting: Option<&str>, locked: bool) -> usize {
    match setting {
        Some("1") => 1,
        Some("2") => 2,
        Some("3") => 3,
        Some("4") => 4,
        _ if locked => 1,
        _ => 2,
    }
}

fn frame_queue_depth_for_stream(setting: Option<&str>, locked: bool, target_fps: u64) -> usize {
    if matches!(setting, Some("1" | "2" | "3" | "4")) {
        return frame_queue_depth(setting, locked);
    }
    if locked && target_fps >= 45 {
        // Depth 2 absorbs 1080p IDR/pacer wakeup jitter at 60 Hz (+16.7 ms max)
        // without dropping live encoded frames into backpressure_skips.
        2
    } else {
        frame_queue_depth(setting, locked)
    }
}

#[test]
fn queue_depth_is_bounded_and_preserves_resolution_defaults() {
    assert_eq!(frame_queue_depth(None, true), 1);
    assert_eq!(frame_queue_depth(None, false), 2);
    assert_eq!(frame_queue_depth(Some("2"), true), 2);
    assert_eq!(frame_queue_depth(Some("1"), false), 1);
    assert_eq!(frame_queue_depth(Some("0"), true), 1);
    assert_eq!(frame_queue_depth(Some("3"), false), 3);
    assert_eq!(frame_queue_depth_for_stream(None, true, 60), 2);
    assert_eq!(frame_queue_depth_for_stream(None, true, 30), 1);
    assert_eq!(frame_queue_depth_for_stream(Some("1"), true, 60), 1);
}

#[test]
fn multi_agent_pace_budget_and_idr_stagger() {
    let single = effective_pace_bytes_per_sec(Some(12.0 * 125_000.0), Some(16.0 * 125_000.0), 1);
    let four = effective_pace_bytes_per_sec(Some(12.0 * 125_000.0), Some(16.0 * 125_000.0), 4);
    assert_eq!(single, Some(12.0 * 125_000.0));
    assert_eq!(four, Some(4.0 * 125_000.0));
    assert_eq!(effective_pace_bytes_per_sec(Some(12.0 * 125_000.0), None, 4), Some(12.0 * 125_000.0));
    assert_eq!(effective_pace_burst_bytes(1), PACE_BURST_BYTES);
    assert_eq!(effective_pace_burst_bytes(2), PACE_BURST_BYTES_MULTI);
    let iv = Duration::from_secs(6);
    let o0 = session_idr_phase_offset("s0", iv);
    let o1 = session_idr_phase_offset("s1", iv);
    let o2 = session_idr_phase_offset("s2", iv);
    let o3 = session_idr_phase_offset("s3", iv);
    assert!(o0 < iv && o1 < iv && o2 < iv && o3 < iv);
    assert!(!(o0 == o1 && o1 == o2 && o2 == o3));
}

#[test]
fn h264_experimental_profiles_encode_and_decode_with_screen_tuning() {
    use openh264::{decoder::Decoder, formats::YUVSource};
    for profile in [Profile::Baseline, Profile::Main, Profile::High] {
        let config = EncoderConfig::new().max_frame_rate(FrameRate::from_hz(30.0));
        let mut encoder = Encoder::with_api_config(
            OpenH264API::from_source(),
            screen_config(config, 24, false, profile),
        ).unwrap();
        let mut decoder = Decoder::new().unwrap();
        let yuv = bgra_to_yuv(&crate::capture::synthetic_frame(640, 360, 0));
        let encoded = encoder.encode_at(&yuv, Timestamp::from_millis(0)).unwrap();
        assert_eq!(encoded.frame_type(), FrameType::IDR);
        let decoded = decoder.decode(&encoded.to_vec()).unwrap().unwrap();
        assert_eq!(decoded.dimensions(), (640, 360));
    }
}

#[test]
fn idle_gap_advances_rtp_clock_without_sending_a_duplicate_frame() {
    use webrtc::rtp::{
        codecs::h264::H264Payloader,
        packetizer::{new_packetizer, Packetizer},
        sequence::new_fixed_sequencer,
    };
    let mut packetizer = new_packetizer(
        1200, 96, 1, Box::new(H264Payloader::default()), Box::new(new_fixed_sequencer(1)), 90_000,
    );
    let frame = Bytes::from_static(&[0x65, 1, 2]);
    let first = packetizer.packetize(&frame, 0).unwrap()[0].header.clone();
    assert!(packetizer.packetize(&Bytes::new(), 180_000).unwrap().is_empty());
    let next = packetizer.packetize(&frame, 0).unwrap()[0].header.clone();
    assert_eq!(next.timestamp.wrapping_sub(first.timestamp), 180_000);
    assert_eq!(next.sequence_number, first.sequence_number + 1);
}

#[test]
fn idle_p_interval_defaults_disables_and_clamps() {
    assert_eq!(idle_p_interval(None), Some(Duration::from_millis(1000)));
    assert_eq!(idle_p_interval(Some("bad")), Some(Duration::from_millis(1000)));
    assert_eq!(idle_p_interval(Some("0")), None);
    assert_eq!(idle_p_interval(Some("10")), Some(Duration::from_millis(50)));
    assert_eq!(idle_p_interval(Some("5000")), Some(Duration::from_millis(2000)));
    assert_eq!(idle_p_interval(Some("250")), Some(Duration::from_millis(250)));
}

#[test]
fn idle_backoff_and_packet_admission_and_tile_batch_work_correctly() {
    let base = Duration::from_millis(16);
    let max_i = Duration::from_millis(500);
    assert_eq!(idle_capture_sleep(100, Duration::from_millis(100), base, max_i), base);
    assert_eq!(idle_capture_sleep(6, Duration::from_secs(5), base, max_i), base);
    assert_eq!(idle_capture_sleep(12, Duration::from_secs(5), base, max_i), Duration::from_millis(100));
    assert_eq!(idle_capture_sleep(24, Duration::from_secs(5), base, max_i), Duration::from_millis(250));
    assert_eq!(idle_capture_sleep(40, Duration::from_secs(5), base, max_i), max_i);

    let budget = PacketSlotBudget::new(32);
    assert!(budget.can_admit(20, false));
    budget.reserve(20);
    assert!(!budget.can_admit(20, false));
    assert!(budget.can_admit(50, true));
    budget.release(20);
    assert!(budget.can_admit(20, false));

    let (w, h) = (256usize, 128usize);
    let prev = vec![240u8; w * h * 4];
    let mut curr = prev.clone();
    // Modify a single pixel in tile (64, 64)
    let off = (70 * w + 70) * 4;
    curr[off] = 10;
    let mut enc = crate::portal_tile::TileEncoder::new();
    let mut wire = Vec::new();
    let res = encode_tile_batch(
        &mut enc, Some(&prev), &curr, w, h,
        crate::portal_tile::SampleMode::Exact, false, 15.0, false, &mut wire,
    ).unwrap().unwrap();
    assert_eq!(res.0, 1);
    assert!(!wire.is_empty());
    let hdr = encode_tile_header(wire.len(), w as u16, h as u16, res.0, 0);
    assert_eq!(&hdr[0..4], b"PTL1");
}

#[test]
fn adaptive_max_bitrate_enables_skip_frames_and_clamps() {
    assert_eq!(adaptive_max_bitrate_bps(None), Some(6_000_000));
    assert_eq!(adaptive_max_bitrate_bps(Some("0")), None);
    assert_eq!(adaptive_max_bitrate_bps(Some("bad")), None);
    assert_eq!(adaptive_max_bitrate_bps(Some("100")), Some(500_000));
    assert_eq!(adaptive_max_bitrate_bps(Some("4500")), Some(4_500_000));
    assert_eq!(adaptive_max_bitrate_bps(Some("200000")), Some(100_000_000));
    assert!(!should_skip_frames_for_rc(None, None));
    assert!(!should_skip_frames_for_rc(Some(4_500_000), None));
    assert!(!should_skip_frames_for_rc(Some(4_500_000), Some("0")));
    assert!(should_skip_frames_for_rc(Some(4_500_000), Some("1")));
    assert!(should_skip_frames_for_rc(None, Some("1")));
}

#[cfg(feature = "rgb-lz4")]
#[test]
fn present_still_waits_for_the_last_real_redraw_in_each_session() {
    let ms = Duration::from_millis;
    let mut arch = PresentStill::default();
    let mut engine = PresentStill::default();
    assert!(!engine.ready(ms(0), false, true, false));
    // 5 fps source, repeated 120 ms browser pauses, then the full-detail redraw.
    for t in (0..1000).step_by(200) {
        assert!(!arch.ready(ms(t), false, true, false));
        assert!(!arch.ready(ms(t + 120), true, false, false));
    }
    assert!(engine.ready(ms(600), false, false, false));
    assert!(!arch.ready(ms(1300), false, true, false));
    assert!(!arch.ready(ms(1849), false, false, false));
    assert!(!arch.ready(ms(1850), false, false, true));
    assert!(arch.ready(ms(1860), false, false, false));
    assert!(!arch.ready(ms(2200), false, false, false));
    assert!(!arch.ready(ms(2300), true, false, false));
    assert!(!arch.ready(ms(2400), false, true, false));
    assert!(arch.ready(ms(3000), false, false, false));
}

#[cfg(feature = "rgb-lz4")]
#[test]
fn still_rgb_header_matches_stream_rgb_receiver_layout() {
    let hdr = encode_still_rgb_header(123_456, 1920, 1080);
    assert_eq!(u32::from_le_bytes([hdr[0], hdr[1], hdr[2], hdr[3]]), 123_456);
    assert_eq!(u16::from_le_bytes([hdr[4], hdr[5]]), 1920);
    assert_eq!(u16::from_le_bytes([hdr[6], hdr[7]]), 1080);

    let sub = vec![0x5Au8; 1280 * 720 * 4];
    let padded = pad_bgra_to_1080p(&sub, 1280, 720).unwrap();
    assert_eq!(padded.len(), 1920 * 1080 * 4);
    assert_eq!(&padded[0..4], &[0x5A, 0x5A, 0x5A, 0x5A]);
    assert_eq!(&padded[1280 * 4..1280 * 4 + 4], &[0, 0, 0, 0]);
    assert_eq!(&padded[720 * 1920 * 4..720 * 1920 * 4 + 4], &[0, 0, 0, 0]);
    assert!(pad_bgra_to_1080p(&sub, 1922, 720).is_err());

    let a = vec![0x11u8; 64 * 64 * 4];
    let mut b = a.clone();
    for px in b.chunks_exact_mut(4) {
        px[3] = 0xFF;
    }
    assert_eq!(hash_bgra_rgb(64, 64, &a), hash_bgra_rgb(64, 64, &b));
    b[0] ^= 1;
    assert_ne!(hash_bgra_rgb(64, 64, &a), hash_bgra_rgb(64, 64, &b));
    assert_eq!(encode_still_rgb_header(0, 1920, 1057)[..4], [0, 0, 0, 0]);
}
