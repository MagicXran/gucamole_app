//! Optional whole-frame RGB carried by the same peer as the two input channels.
use crate::capture::DesktopCapture;
use crate::rgb::Encoder;
use bytes::Bytes;
use std::sync::{atomic::{AtomicBool, AtomicU32, Ordering}, Arc};
use std::time::{Duration, Instant};
use tokio::sync::{mpsc, watch};
use tokio::time::timeout;
use webrtc::data_channel::{data_channel_message::DataChannelMessage, RTCDataChannel};
use webrtc::data_channel::data_channel_init::RTCDataChannelInit;
use webrtc::peer_connection::RTCPeerConnection;

const CHUNK: usize = 16 * 1024;
const ACK_WAIT: Duration = Duration::from_secs(2);
const WINDOW_GRACE: Duration = Duration::from_millis(1000);

// A splash can disappear several seconds before the main client is created.
// Only extend a real window handover, not a failed read or a missing first frame.
#[derive(Default)]
struct WindowGap {
    since: Option<Instant>,
    handover: bool,
}

impl WindowGap {
    fn expired(&mut self, read: Instant, now: Instant, full: bool, first: Option<Instant>, error: &str) -> bool {
        let gap = now.duration_since(*self.since.get_or_insert(read));
        let startup = full && first.is_some_and(|t| now.duration_since(t) < Duration::from_secs(10));
        // The first PrintWindow can fail after the new HWND appears. Keep the
        // original deadline across that transition, never restart it per error.
        self.handover |= startup && error == crate::capture::NO_APP_WINDOW;
        gap >= if startup && self.handover { Duration::from_secs(5) } else { WINDOW_GRACE }
    }

    fn recovered(&mut self) -> bool {
        self.handover = false;
        self.since.take().is_some()
    }
}
const SHRINK_GRACE: Duration = Duration::from_millis(33);
const MAX_BYTES: usize = 1_458_333; // 700 Mbit/s of application payload at 60 Hz.
const REFERENCE_PROTOCOL: &str = "portal-rgb-ref-v1";
const REFERENCE_READY: u32 = 0x31464552; // "REF1", only before the first frame
const DUAL_PROTOCOL: &str = "portal-rgb-ref-dual-v1";
const DUAL_READY: u32 = 0x32464552; // "REF2"

fn use_wgc(setting: Option<&str>) -> Result<bool, String> {
    match setting {
        None | Some("window") => Ok(false),
        Some("wgc") if cfg!(all(windows, feature = "wgc-window")) => Ok(true),
        Some("wgc") => Err("WGC requires a Windows build with wgc-window".into()),
        _ => Err("Invalid PORTAL_STREAM_RGB_CAPTURE, expected window or wgc".into()),
    }
}

fn accept_ready(offered: bool, dual: bool, response: u32) -> Result<(bool, bool), String> {
    match response {
        0 => Ok((false, false)),
        REFERENCE_READY if offered => Ok((true, false)),
        DUAL_READY if offered && dual => Ok((true, true)),
        _ => Err("Unexpected RGB decoder response".into()),
    }
}

// A stable producer and sampler with the same cadence can straddle a redraw
// indefinitely. Move the next read away from that boundary once per streak.
#[derive(Default)]
struct MotionStreak(u8);

// Minimizing the main window can leave its dialog as the only visible
// surface for a frame. Do not reframe to that dialog during the transition.
#[derive(Default)]
struct WindowSize {
    area: usize,
    shrinking: Option<Instant>,
}

impl WindowSize {
    fn ready(&mut self, area: usize, now: Instant) -> bool {
        if area * 3 < self.area && now.duration_since(*self.shrinking.get_or_insert(now)) < SHRINK_GRACE {
            return false;
        }
        self.area = area;
        self.shrinking = None;
        true
    }
}

impl MotionStreak {
    fn observe(&mut self, duplicate: bool) -> bool {
        if duplicate {
            let moving = self.0 >= 3;
            self.0 = 0;
            moving
        } else {
            self.0 = self.0.saturating_add(1);
            false
        }
    }
}

#[path = "rgb_paths.rs"]
mod paths;
#[path = "rgb_credit.rs"]
mod rgb_credit;
#[cfg(feature = "rgb-timing")]
#[path = "rgb_transport_lab.rs"]
mod transport_lab;
#[cfg(feature = "rgb-temporal")]
#[path = "rgb_temporal.rs"]
mod temporal;
#[cfg(feature = "rgb-motion-lab")]
#[path = "rgb_motion.rs"]
mod motion;

#[path = "rgb_delivery.rs"]
mod delivery;
use delivery::Feedback;

const MASK_READY: u32 = u32::from_le_bytes(*b"MSK1");

fn negotiated(mask: bool, reference: bool, dual: bool, ready: u32) -> Result<(bool, bool), String> {
    if !mask { return accept_ready(reference, dual, ready); }
    if ready != MASK_READY || reference || dual { return Err("Mask decoder not negotiated".into()); }
    Ok((false, false))
}

#[test]
fn mask_requires_an_exclusive_two_way_handshake() {
    assert_eq!(negotiated(true, false, false, MASK_READY), Ok((false, false)));
    for message in [0, REFERENCE_READY, DUAL_READY, u32::MAX] {
        assert!(negotiated(true, false, false, message).is_err());
    }
    for (reference, dual) in [(false, false), (true, false), (true, true)] {
        assert!(negotiated(false, reference, dual, MASK_READY).is_err());
        if reference { assert!(negotiated(true, reference, dual, MASK_READY).is_err()); }
    }
}

#[derive(Clone)]
struct Picture {
    id: u32,
    key: bool,
    width: u16,
    height: u16,
    bytes: Bytes,
    #[cfg(any(test, feature = "rgb-timing"))]
    times: [Instant; 4],
    #[cfg(feature = "rgb-timing")]
    mode: u8,
    #[cfg(all(windows, feature = "rgb-timing"))]
    gdi: Option<crate::capture::GdiTiming>,
}

#[derive(Default)]
struct Reference {
    id: u32,
    size: (usize, usize),
    pixels: Vec<u8>,
    last_change: Option<Instant>,
}

impl Reference {
    fn encode(&mut self, encoder: &mut Encoder, id: u32, size: (usize, usize), pixels: &[u8],
              refresh: bool, confirmed: u32, captured: Instant) -> Result<(Vec<u8>, bool), String> {
        let resumed = self.last_change.replace(captured)
            .is_some_and(|last| captured.duration_since(last) >= Duration::from_millis(750));
        let valid = self.id != 0 && self.id == confirmed && self.size == size;
        // The latest-frame queue may skip a key. Re-offer a lossless image
        // after a bounded run of independent frames, never predict from an
        // unacknowledged image or an older key after proposing a new one.
        let retry = self.id != confirmed && id.saturating_sub(self.id) >= 12;
        if id == 1 || (refresh && (self.size != size || resumed || retry)) {
            let (packet, lossless) = encoder.key_packet(id, pixels)?;
            if lossless {
                self.pixels.clear();
                self.pixels.extend_from_slice(pixels);
                self.size = size;
                self.id = id;
            }
            return Ok((packet, lossless));
        }
        let packet = if valid {
            encoder.reference_packet(id, pixels, self.id, &self.pixels)?
        } else {
            encoder.packet(id, pixels)?
        };
        Ok((packet, false))
    }
}

fn native_pixels<'a>(frame: &'a crate::capture::CapturedFrame, padded: &'a mut Vec<u8>)
    -> Result<&'a [u8], String> {
    let (w, h) = (frame.width, frame.height);
    if !(64..=1920).contains(&w) || !(64..=1080).contains(&h)
        || (w, h) != (frame.source_width, frame.source_height) || frame.bgra.len() != w*h*4 {
        return Err("Invalid or scaled RGB window".into());
    }
    if (w, h) == (1920, 1080) { return Ok(&frame.bgra); }
    padded.resize(1920 * 1080 * 4, 0);
    for (y, row) in padded.chunks_exact_mut(1920 * 4).enumerate() {
        if y < h {
            row[..w*4].copy_from_slice(&frame.bgra[y*w*4..(y+1)*w*4]);
            row[w*4..].fill(0);
        } else { row.fill(0); }
    }
    Ok(padded)
}

pub struct RgbChannel {
    #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
    pub surface_guard: Option<Arc<crate::surface_guard::SurfaceGuard>>,
    dc: Arc<RTCDataChannel>,
    #[cfg(feature = "rgb-motion-lab")]
    motion: Option<Arc<RTCDataChannel>>,
    feedback: mpsc::Receiver<Result<(Feedback, Instant), &'static str>>,
    paths: paths::Parallel,
    reference_offered: bool,
    dual_offered: bool,
    mask: bool,
    receipts: bool,
    confirmed: bool,
    key_confirmed: Arc<AtomicU32>,
}

impl RgbChannel {
    pub async fn offer(pc: &RTCPeerConnection) -> Result<Self, String> {
        let reference_offered = std::env::var("PORTAL_STREAM_RGB_REFERENCE").as_deref() == Ok("1");
        let dual_offered = reference_offered && std::env::var("PORTAL_STREAM_RGB_PATHS").as_deref() == Ok("2");
        let protocol = if dual_offered { DUAL_PROTOCOL } else { REFERENCE_PROTOCOL };
        let mask = cfg!(feature = "rgb-temporal") && std::env::var("PDE_RGB_MASK").as_deref() == Ok("1");
        if mask && (reference_offered || std::env::var_os("PDE_RGB_REPLAY").is_some()) {
            return Err("Mask mode requires a live single-path session".into());
        }
        let receipts = mask && std::env::var("PDE_RGB_RECEIPT").as_deref() == Ok("1");
        // Only the explicitly built, strict live PRESENT2 lab can offer v3.
        let confirmed = cfg!(feature = "rgb-confirmed-lab") && receipts
            && std::env::var("PORTAL_STREAM_REQUIRE_PRESENT_V2").as_deref() == Ok("1");
        let split = cfg!(feature = "rgb-motion-lab") && confirmed;
        let protocol = if split { "portal-mask-br-v3-dual" }
            else if confirmed { "portal-mask-br-v3" } else if receipts { "portal-mask-br-v2" }
            else if mask { "portal-mask-br-v1" } else { protocol };
        let init = (mask || reference_offered).then(|| RTCDataChannelInit {
            protocol: Some(protocol.to_owned()),
            ..Default::default()
        });
        let dc = pc.create_data_channel("portal-rgb-v1", init).await.map_err(|e| e.to_string())?;
        // Two ordered signals per frame, plus close, with a hard three-frame ceiling.
        let (tx, feedback) = mpsc::channel(if receipts { 8 } else { 4 });
        #[cfg(feature = "rgb-motion-lab")]
        let motion = if split {
            let options = RTCDataChannelInit {
                protocol: Some(protocol.to_owned()), ordered: Some(false), max_retransmits: Some(0),
                ..Default::default()
            };
            let lane = pc.create_data_channel("portal-motion-v3", Some(options)).await.map_err(|e| e.to_string())?;
            let error = tx.clone();
            lane.on_close(Box::new(move || {
                let _ = error.try_send(Err("RGB motion channel closed"));
                Box::pin(async {})
            }));
            Some(lane)
        } else { None };
        let (paths, negotiation) = paths::Parallel::new();
        let closed = tx.clone();
        #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
        let surface_guard = std::env::var_os("PORTAL_STREAM_REQUIRE_PRESENT_V2")
            .map(|_| Arc::new(crate::surface_guard::SurfaceGuard::default()));
        #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
        let close_guard = surface_guard.clone();
        dc.on_close(Box::new(move || {
            #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
            if let Some(gate) = &close_guard { gate.close(); }
            let _ = closed.try_send(Err("RGB data channel closed"));
            Box::pin(async {})
        }));
        dc.on_message(Box::new(move |message: DataChannelMessage| {
            if (dual_offered || cfg!(test)) && message.is_string && message.data.len() <= 16384 {
                let _ = negotiation.try_send(message.data);
                return Box::pin(async {});
            }
            let event = Feedback::parse(&message.data, message.is_string, receipts);
            let _ = tx.try_send(event.map(|event| (event, Instant::now())));
            Box::pin(async {})
        }));
        Ok(Self { dc, feedback, paths, dual_offered, mask, receipts, confirmed,
            #[cfg(feature = "rgb-motion-lab")]
            motion,
            #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
            surface_guard,
            reference_offered, key_confirmed: Arc::new(AtomicU32::new(0)) })
    }

    pub async fn run(mut self, stop: Arc<AtomicBool>, fps: u64) -> Result<(), String> {
        let result = self.stream(stop, fps).await;
        #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
        if let Some(gate) = &self.surface_guard { gate.close(); }
        #[cfg(test)]
        if let Err(err) = &result { println!("PDE-RGB-STOP {err}"); }
        self.paths.close().await;
        #[cfg(feature = "rgb-motion-lab")]
        if let Some(lane) = &self.motion { let _ = timeout(Duration::from_millis(500), lane.close()).await; }
        let _ = timeout(Duration::from_millis(500), self.dc.close()).await;
        result
    }

    async fn stream(&mut self, stop: Arc<AtomicBool>, fps: u64) -> Result<(), String> {
        let (ready, _) = timeout(ACK_WAIT, self.feedback.recv()).await
            .map_err(|_| "RGB decoder timeout")?.ok_or("RGB decoder unavailable")??;
        let mask = self.mask;
        #[cfg(feature = "rgb-motion-lab")]
        let ready = if self.motion.is_some() { motion::handshake(ready)? } else { ready };
        let ready = ready.handshake(self.receipts, self.confirmed)?;
        let (use_reference, dual) = negotiated(mask, self.reference_offered, self.dual_offered, ready)?;
        #[cfg(test)]
        println!("PDE-REFERENCE {use_reference}");
        self.paths.setup(&self.dc, dual).await?;
        #[cfg(feature = "rgb-timing")]
        if let Some(path) = std::env::var_os("PDE_RGB_REPLAY") {
            if self.reference_offered || !(1..=60).contains(&fps) {
                return Err("RGB replay needs independent frames at 1..60 Hz".into());
            }
            let hz = std::env::var("PDE_RGB_RATE").unwrap_or_else(|_| fps.to_string())
                .parse::<u64>().map_err(|_| "Invalid RGB replay rate")?;
            if hz == 0 || hz > fps { return Err("RGB replay rate outside session limit".into()); }
            let packets = tokio::task::spawn_blocking(move || {
                transport_lab::read(std::fs::File::open(path)?)
            }).await.map_err(|e| e.to_string())?.map_err(|e| format!("RGB replay: {e}"))?;
            let (tx, mut frames) = watch::channel(None);
            let source = tokio::task::spawn_blocking(move || {
                transport_lab::play(packets, hz, |id, bytes, now| tx.send(Some(Picture {
                    id, key: false, width: 1920, height: 1080, bytes, times: [now; 4],
                    mode: 0, // replay, no encoder measurement
                    #[cfg(windows)]
                    gdi: None,
                })).is_ok());
            });
            let result = self.send_frames(&mut frames, &stop).await;
            drop(frames);
            source.await.map_err(|e| e.to_string())?;
            return result;
        }
        let refresh = dual && self.paths.refresh;
        let (raw_tx, mut raw_rx) = mpsc::channel(1);
        let (recycle, spare) = std::sync::mpsc::sync_channel(3);
        let (tx, mut frames) = watch::channel(None);
        #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
        let gate = self.surface_guard.clone();
        let stopped = stop.clone();
        // Closing just RGB must wake an idle producer without stopping the
        // shared peer. No further WGC frames may arrive to unblock the encoder.
        let (rgb_alive, rgb_closed) = std::sync::mpsc::channel::<()>();
        let shift = Arc::new(AtomicBool::new(false));
        let phase = shift.clone();
        let capture = tokio::task::spawn_blocking(move || {
            let mut surface = DesktopCapture::new();
            let setting = std::env::var_os("PORTAL_STREAM_RGB_CAPTURE");
            let _wgc_enabled = use_wgc(setting.as_ref().map(|s| s.to_str().unwrap_or("")))?;
            #[cfg(all(windows, feature = "wgc-window"))]
            let mut wgc = if _wgc_enabled {
                Some(crate::capture::wgc::WindowReader::open().map_err(|err| format!("WGC: {err}"))?)
            } else { None };
            #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
            let present_events = mask && !_wgc_enabled && surface.has_present_source()
                && std::env::var("PDE_RGB_PRESENT_EVENTS").as_deref() == Ok("1");
            #[cfg(not(all(windows, feature = "present-lab", feature = "rgb-temporal")))]
            let present_events = false;
            // Never speed up polling or WGC when the app allows faster publications.
            let fps = if present_events { fps } else { fps.min(60) };
            #[cfg(test)]
            let fps = if std::env::var("PDE_SAMPLE_TWICE").as_deref() == Ok("1") { 2*fps } else { fps };
            let period = Duration::from_secs_f64(1. / fps as f64);
            let mut next = Instant::now();
            let mut unavailable = WindowGap::default();
            let mut first_frame: Option<Instant> = None;
            let full = !_wgc_enabled && std::env::var("PORTAL_STREAM_PRINT_FULL").as_deref() == Ok("1");
            let mut size = WindowSize::default();
            let mut buffer = Vec::new();
            #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
            let mut delivered = None;
            #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
            let mut confirm_present = false;
            #[cfg(test)]
            let trace = std::env::var_os("PDE_TEST_LAYERS").map(|_| Instant::now());
            while !stopped.load(Ordering::Acquire) && !raw_tx.is_closed()
                && matches!(rgb_closed.try_recv(), Err(std::sync::mpsc::TryRecvError::Empty)) {
                #[cfg(all(windows, feature = "wgc-window"))]
                let event_driven = wgc.as_ref().is_some_and(|reader| reader.wait());
                // An event publishes the newest complete slot. Wait *before* timing
                // the copy, with a bounded idle timeout for heartbeat/stop checks.
                #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
                let notified = present_events && (std::mem::take(&mut confirm_present)
                    || (gate.is_some() && unavailable.since.is_some())
                    || surface.wait_for_rgb_present(delivered)?);
                #[cfg(not(all(windows, feature = "present-lab", feature = "rgb-temporal")))]
                let notified = false;
                if notified {
                    if stopped.load(Ordering::Acquire) || raw_tx.is_closed() { break; }
                    if let Some(delay) = next.checked_duration_since(Instant::now()) {
                        std::thread::sleep(delay);
                    }
                }
                let read = Instant::now();
                if buffer.is_empty() { buffer = spare.try_recv().unwrap_or_default(); }
                #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
                let mut sequence = None;
                let mut native = |buffer: &mut Vec<u8>| {
                    #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
                    if present_events && gate.is_some() {
                        let frame = surface.capture_present_since(buffer, delivered)?;
                        return Ok(frame.map(|(seq, image)| {
                            sequence = Some(seq);
                            image
                        }));
                    }
                    surface.capture_native(std::mem::take(buffer)).map(Some)
                };
                #[cfg(all(windows, feature = "wgc-window"))]
                let result = if let Some(source) = wgc.as_mut() {
                    match source.read(std::mem::take(&mut buffer)).map_err(|err| format!("WGC read: {err}"))? {
                        Some(frame) => Ok(Some(frame)),
                        None => {
                            if event_driven { continue; }
                            std::thread::sleep(Duration::from_millis(1));
                            next = Instant::now();
                            continue;
                        }
                    }
                } else { native(&mut buffer) };
                #[cfg(not(all(windows, feature = "wgc-window")))]
                let result = native(&mut buffer);
                // Only startup and a timed-out publication lock may retry.
                // A dialog cannot be drawn by this single-window publisher.
                #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
                if let Some(gate) = &gate {
                    match &result {
                        Ok(_) if !gate.bind(surface.published_window().unwrap_or(0)) =>
                            return Err("Strict surface changed or input invalidated".into()),
                        Err(err) if first_frame.is_some() && !surface.present_lock_timeout() => {
                            gate.close();
                            return Err(err.clone());
                        }
                        _ => {}
                    }
                }
                let image = match result {
                    Ok(Some(image)) => image,
                    Ok(None) => {
                        // The validated heartbeat is not a new frame. Keep the
                        // buffer, clear any lock gap and reserve no motion slot.
                        unavailable.recovered();
                        continue;
                    }
                    Err(err) => {
                        size.shrinking = None;
                        // The application can replace its main window or change
                        // dialogs during a read. Never send a partially read surface.
                        if unavailable.expired(read, Instant::now(), full, first_frame, &err) {
                            let elapsed = unavailable.since.unwrap_or(read).elapsed();
                            return Err(format!("Native window unavailable for {} ms: {err}", elapsed.as_millis()));
                        }
                        std::thread::sleep(period.min(Duration::from_millis(25)));
                        next = Instant::now();
                        continue;
                    }
                };
                #[cfg(all(test, windows))]
                if (image.width, image.height) == (1920, 1080) {
                    println!("PDE-READ {}", crate::capture::window_capture_test::motion_id(&image).unwrap_or(0));
                }
                // A restored window can report valid bounds before repainting.
                // Resume only after a second successful read on the next tick.
                let restored = unavailable.recovered();
                first_frame.get_or_insert(read);
                #[cfg(test)]
                if let Some(epoch) = trace {
                    println!("PDE-BOUNDS {} {} {} {} {}", epoch.elapsed().as_millis(), image.width,
                        image.height, image.bgra[image.bgra.len()-2], restored as u8);
                }
                // An interrupted publication can be the final edit. Confirm it
                // on the next tick rather than waiting for a 110 ms idle timeout.
                #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
                if restored && sequence.is_some() {
                    buffer = image.bgra;
                    confirm_present = true;
                    next = read + period;
                    continue;
                }
                if !restored && size.ready(image.width * image.height, read) {
                    #[cfg(all(test, windows, feature = "wgc-lab"))]
                    let sample = wgc.as_ref().and_then(|source| source.main_sample());
                    #[cfg(not(all(test, windows, feature = "wgc-lab")))]
                    let sample = ();
                    #[cfg(all(windows, feature = "rgb-timing"))]
                    let sample = (sample, (!_wgc_enabled).then_some(surface.timing));
                    let raw = (image, read, Instant::now(), sample);
                    // Preserve the last update of event-driven sources. The mask
                    // staging thread only publishes raw pixels and never waits on IO.
                    if mask {
                        if raw_tx.blocking_send(raw).is_err() { break; }
                        // A recovery probe is deliberately not queued. Its last
                        // edit must still be readable even without another event.
                        #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
                        { delivered = sequence; }
                    } else { match raw_tx.try_send(raw) {
                        Ok(()) => (),
                        Err(mpsc::error::TrySendError::Closed(_)) => break,
                        Err(mpsc::error::TrySendError::Full(_)) => {
                            #[cfg(test)]
                            println!("PDE-FULL");
                        }
                    }}
                }
                #[cfg(all(windows, feature = "wgc-window"))]
                if event_driven && fps >= 60 { continue; }
                if present_events {
                    // An idle heartbeat is not a frame: it must not reserve the
                    // next motion slot or shift the phase by an entire period.
                    if notified { next = next_publication(next, read, period); }
                    continue;
                }
                next += period;
                if fps == 60 && phase.swap(false, Ordering::Relaxed) {
                    next += period / 3;
                }
                let now = Instant::now();
                if next > now { std::thread::sleep(next - now); } else { next = now; }
            }
            Ok::<_, String>(())
        });
        let key_confirmed = self.key_confirmed.clone();
        let encode = tokio::task::spawn_blocking(move || {
            // Temporal pictures bypass the legacy encoder and its three large buffers.
            let mut legacy = None;
            let mut previous: Option<crate::capture::CapturedFrame> = None;
            #[cfg(feature = "rgb-temporal")]
            let mut last_full: Option<Bytes> = None;
            let mut padded = Vec::new();
            let mut id = 0u32;
            let mut motion = MotionStreak::default();
            let mut reference = Reference::default();
            #[cfg(all(test, windows))]
            let quality = std::env::var_os("PDE_CAD_QUALITY")
                .and_then(|_| std::env::var_os("PORTAL_CPU_TEST_DIR")).map(std::path::PathBuf::from);
            while let Some((image, _read, _captured, _sample)) = raw_rx.blocking_recv() {
                if tx.is_closed() { break; }
                let duplicate = previous.as_ref().is_some_and(|p| p.width == image.width
                    && p.height == image.height && p.bgra == image.bgra);
                #[cfg(feature = "rgb-temporal")]
                let duplicate = duplicate || ((image.width, image.height) == (1920, 1080)
                    && last_full.as_ref().is_some_and(|p| p.as_ref() == image.bgra.as_slice()));
                if motion.observe(duplicate) { shift.store(true, Ordering::Relaxed); }
                if duplicate {
                    #[cfg(test)]
                    println!("PDE-DUPLICATE");
                    let _ = recycle.try_send(image.bgra);
                    continue;
                }
                id = id.checked_add(1).filter(|i| *i < u32::MAX).ok_or("RGB sequence exhausted")?;
                #[cfg(all(windows, feature = "rgb-timing"))]
                let (_sample, gdi) = _sample;
                #[cfg(all(test, windows, feature = "wgc-lab"))]
                if let Some((fetched, age)) = _sample {
                    println!("PDE-WGC-FRAME {id} {age} {}", (_captured - fetched).as_micros());
                }
                #[cfg(all(test, windows))]
                if (image.width, image.height) == (1920, 1080) {
                    println!("PDE-ENCODE {id} {}", crate::capture::window_capture_test::motion_id(&image).unwrap_or(0));
                }
                #[cfg(any(test, feature = "rgb-timing"))]
                let start = Instant::now();
                let pixels = native_pixels(&image, &mut padded)?;
                let geometry = (image.width, image.height);
                #[cfg(feature = "rgb-temporal")]
                if mask {
                    // native_pixels validated size and stride above. Partial windows
                    // need independent padding; never compare across a size change.
                    let bytes = if geometry == (1920, 1080) {
                        if let Some(old) = previous.take() { let _ = recycle.try_send(old.bgra); }
                        let shared = temporal::share_capture(image.bgra, &recycle);
                        last_full = Some(shared.clone());
                        shared
                    } else {
                        last_full = None;
                        let bytes = Bytes::copy_from_slice(pixels);
                        if let Some(old) = previous.replace(image) { let _ = recycle.try_send(old.bgra); }
                        bytes
                    };
                    if tx.send(Some(Picture {
                        id, key: false, width: geometry.0 as u16, height: geometry.1 as u16, bytes,
                        times: [_read, _captured, start, Instant::now()], mode: 137,
                        #[cfg(windows)]
                        gdi,
                    })).is_err() { break; }
                    continue;
                }
                #[cfg(all(test, windows))]
                if let Some(dir) = quality.as_ref().filter(|_| id <= 800 && id % 50 == 0) {
                    use std::io::Write;
                    if geometry != (1920, 1080) { return Err("Unexpected quality sample dimensions".into()); }
                    std::fs::File::create_new(dir.join(format!("source-{id}.bgra")))
                        .and_then(|mut file| file.write_all(pixels))
                        .map_err(|e| format!("Cannot save quality frame {id}: {e}"))?;
                }
                let encoder = legacy.get_or_insert_with(|| {
                    let mut encoder = Encoder::new();
                    encoder.enable_lz4();
                    encoder
                });
                let (packet, key) = if use_reference {
                    reference.encode(encoder, id, geometry, pixels, refresh,
                        key_confirmed.load(Ordering::Acquire), _captured)?
                } else {
                    (encoder.packet(id, pixels)?, false)
                };
                let (width, height) = (image.width as u16, image.height as u16);
                if let Some(old) = previous.replace(image) { let _ = recycle.try_send(old.bgra); }
                if packet.len() > MAX_BYTES { return Err("RGB frame exceeds LAN budget".to_owned()); }
                if tx.send(Some(Picture {
                    id, key, width, height, bytes: Bytes::from(packet),
                    #[cfg(any(test, feature = "rgb-timing"))]
                    times: [_read, _captured, start, Instant::now()],
                    #[cfg(feature = "rgb-timing")]
                    mode: encoder.last_mode(),
                    #[cfg(all(windows, feature = "rgb-timing"))]
                    gdi,
                })).is_err() { break; }
            }
            Ok::<_, String>(())
        });
        let result = self.send_frames(&mut frames, &stop).await;
        drop(rgb_alive);
        drop(frames);
        let encoder_result = encode.await.map_err(|e| e.to_string())?;
        let capture_result = capture.await.map_err(|e| e.to_string())?;
        capture_result.and(encoder_result).and(result)
    }

    async fn send_frames(&mut self, frames: &mut watch::Receiver<Option<Picture>>,
                         stop: &AtomicBool) -> Result<(), String> {
        #[cfg(feature = "rgb-motion-lab")]
        if let Some(lane) = self.motion.clone() {
            return motion::stream(self, lane, frames, stop).await;
        }
        #[cfg(feature = "rgb-temporal")]
        let mut predictor = self.mask.then(|| temporal::MaskEncoder::for_channel(self.confirmed));
        let paced = !self.mask && !self.reference_offered
            && std::env::var("PORTAL_STREAM_RGB_CREDIT").as_deref() == Ok("1");
        #[cfg(feature = "rgb-timing")]
        let mut pacer = if self.reference_offered { None } else { transport_lab::Pacer::configured()? };
        let mut credit = rgb_credit::Credit::default();
        let mut window = delivery::Window::new(self.receipts);
        let mut pending = std::collections::VecDeque::<(u32, Instant, usize, bool)>::new();
        #[cfg(test)]
        let trace_tabs = std::env::var_os("PDE_CAD_TABS").is_some();
        let chunk = CHUNK;
        #[cfg(test)]
        let chunk = if std::env::var("PDE_FRAGMENT_KIB").as_deref() == Ok("60") { 60 * 1024 } else { chunk };
        while !stop.load(Ordering::Acquire) {
            #[cfg(feature = "rgb-temporal")]
            let base_ready = predictor.as_ref().is_none_or(|state| state.ready());
            #[cfg(not(feature = "rgb-temporal"))]
            let base_ready = true;
            tokio::select! {
                biased;
                ack = self.feedback.recv() => {
                    let (event, arrived) = ack.ok_or("RGB feedback ended")??;
                    match event {
                        Feedback::Receipt(id) => {
                            let next = pending.get(window.received()).ok_or("Unexpected RGB receipt")?;
                            window.receive(id, next.0, arrived)?;
                            #[cfg(feature = "rgb-timing")]
                            println!("PDE-RECEIPT {id} {}", arrived.duration_since(next.1).as_micros());
                        }
                        Feedback::Ack(id) => {
                            let receipt = window.submitted()?;
                            let (seq, _sent, bytes, key) = pending.pop_front().ok_or("Unexpected RGB feedback")?;
                            if seq != id {
                                return Err("RGB decoder stopped or ACK out of order".into());
                            }
                            #[cfg(feature = "rgb-temporal")]
                            if let Some(state) = predictor.as_mut() { state.submitted(id)?; }
                            if key { self.key_confirmed.store(id, Ordering::Release); }
                            #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
                            if let Some(gate) = &self.surface_guard { gate.submitted(); }
                            window.record_submission(arrived, arrived.duration_since(_sent), receipt);
                            if paced { credit.release(bytes, arrived.duration_since(_sent)); }
                            #[cfg(feature = "rgb-timing")]
                            println!("PDE-FEEDBACK {id} {} {}", arrived.duration_since(_sent).as_micros(),
                                arrived.elapsed().as_micros());
                            #[cfg(any(test, feature = "rgb-timing"))]
                            println!("PDE-ACK {id} {}", _sent.elapsed().as_micros());
                        }
                    }
                }
                _ = tokio::time::sleep(Duration::from_millis(50)) => {}
                changed = frames.changed(), if base_ready && window.ready(pending.len()) && (!paced || credit.ready(pending.len())) => {
                    if changed.is_err() { return Ok(()); }
                    if window.needs_permit(pending.len()) {
                        let buffered = self.dc.buffered_amount().await;
                        let now = Instant::now();
                        let oldest = now.duration_since(pending[0].1);
                        if !window.take_permit(now, oldest, pending[0].2 + pending[1].2, buffered) {
                            // Keep the latest image (including a final edit) for the next receipt.
                            frames.mark_changed();
                            continue;
                        }
                    }
                    let Some(picture) = frames.borrow_and_update().clone() else { continue; };
                    if paced && !credit.reserve(picture.bytes.len(), pending.front().map(|p| p.1.elapsed())) {
                        // changed() consumed this update. Re-arm even if the app is now idle.
                        frames.mark_changed();
                        continue;
                    }
                    // watch may discard raw images; never discard a compressed delta.
                    #[cfg(feature = "rgb-temporal")]
                    let picture = if let Some(state) = predictor.take() {
                        let (next, encoded) = state.select(picture).await?;
                        predictor = Some(next);
                        encoded
                    } else { picture };
                    let frame = picture.bytes;
                    let write = Instant::now();
                    #[cfg(test)]
                    if trace_tabs {
                        let sent = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_micros();
                        let captured = sent - (write-picture.times[1]).as_micros();
                        println!("PDE-TAB-FRAME {} {captured} {sent}", picture.id);
                    }
                    pending.push_back((picture.id, write, frame.len(), picture.key));
                    // Reliable ordered messages: separate length header, then bounded fragments.
                    timeout(ACK_WAIT, async {
                        if !self.paths.channels.is_empty() {
                            return self.paths.write(picture.id, picture.width, picture.height, &frame, chunk).await;
                        }
                        let mut header = [0u8; 8];
                        header[..4].copy_from_slice(&(frame.len() as u32).to_le_bytes());
                        header[4..6].copy_from_slice(&picture.width.to_le_bytes());
                        header[6..].copy_from_slice(&picture.height.to_le_bytes());
                        self.dc.send(&Bytes::copy_from_slice(&header)).await?;
                        for pos in (0..frame.len()).step_by(chunk) {
                            let part = frame.slice(pos..(pos + chunk).min(frame.len()));
                            #[cfg(feature = "rgb-timing")]
                            if let Some(pacer) = pacer.as_mut() { pacer.wait(part.len()).await; }
                            self.dc.send(&part).await?;
                        }
                        Ok::<_, webrtc::Error>(())
                    }).await.map_err(|_| "RGB write timeout")?.map_err(|e| e.to_string())?;
                    #[cfg(any(test, feature = "rgb-timing"))]
                    {
                        let [read, captured, start, encoded] = picture.times;
                        println!("PDE-WRITE {} {} {} {} {} {} {}", picture.id, frame.len(),
                            (captured-read).as_micros(), (start-captured).as_micros(),
                            (encoded-start).as_micros(), (write-encoded).as_micros(), write.elapsed().as_micros());
                        #[cfg(feature = "rgb-timing")]
                        println!("PDE-CREDIT {} {} {} {}", picture.id, paced as u8, pending.len(),
                            self.dc.buffered_amount().await);
                        #[cfg(feature = "rgb-timing")]
                        println!("PDE-MODE {} {} {} {}", picture.id, picture.mode, picture.width, picture.height);
                        #[cfg(all(windows, feature = "rgb-timing"))]
                        if let Some(gdi) = picture.gdi {
                            println!("PDE-GDI {} {} {} {} {} {}", picture.id, gdi.layers, gdi.prints,
                                gdi.redraw.as_micros(), gdi.composite.as_micros(), gdi.copy.as_micros());
                        }
                    }
                }
            }
            if pending.front().is_some_and(|(_, time, _, _)| time.elapsed() > ACK_WAIT) {
                return Err("RGB decoder ACK timeout".into());
            }
        }
        Ok(())
    }
}

// Keep the configured rate ceiling. Absorb small scheduling jitter without
// accumulating timer drift or earning a burst of credit during a long pause.
fn next_publication(previous: Instant, read: Instant, period: Duration) -> Instant {
    if read.duration_since(previous) >= period { read + period } else { previous + period }
}

#[test]
fn publication_cadence_preserves_rate_and_discards_idle_credit() {
    let start = Instant::now();
    let period = Duration::from_millis(40);
    let at = |n| start + Duration::from_millis(n);
    assert_eq!(next_publication(start, at(2), period), at(40));
    assert_eq!(next_publication(at(40), at(41), period), at(80));
    assert_eq!(next_publication(at(80), at(120), period), at(160));
    assert_eq!(next_publication(at(160), at(1000), period), at(1040));
}

#[test]
fn wgc_is_opt_in_and_fails_closed_on_unsupported_builds() {
    assert_eq!(use_wgc(None), Ok(false));
    assert_eq!(use_wgc(Some("window")), Ok(false));
    assert!(use_wgc(Some("desktop")).is_err());
    assert!(use_wgc(Some("")).is_err());
    assert_eq!(use_wgc(Some("wgc")) == Ok(true), cfg!(all(windows, feature = "wgc-window")));
}

#[test]
fn startup_grace_is_limited_to_full_window_handover() {
    let missing = crate::capture::NO_APP_WINDOW;
    let start = Instant::now();
    let first = Some(start);
    let at = |ms| start + Duration::from_millis(ms);
    let mut gap = WindowGap::default();
    assert!(!gap.expired(at(500), at(2600), true, first, missing));
    assert!(!gap.expired(at(2600), at(2816), true, first, "Application surface preparation failed"));
    assert!(gap.expired(at(5400), at(5500), true, first, missing));
    assert!(gap.recovered());
    assert!(!gap.recovered());
    assert!(gap.expired(at(6000), at(7000), true, first, "PrintWindow failed"));
    assert!(WindowGap::default().expired(at(9000), at(10000), true, first, missing));
    assert!(WindowGap::default().expired(start, at(1000), false, first, missing));
    assert!(WindowGap::default().expired(start, at(1000), true, None, missing));
}

#[test]
fn transient_popup_does_not_reframe_the_main_window() {
    let mut size = WindowSize::default();
    let now = Instant::now();
    assert!(size.ready(320 * 160, now));
    assert!(!size.ready(120 * 80, now));
    assert!(!size.ready(120 * 80, now + Duration::from_millis(24)));
    assert!(size.ready(240 * 160, now + Duration::from_millis(25)));
    assert!(!size.ready(120 * 80, now + Duration::from_millis(30)));
    assert!(size.ready(120 * 80, now + Duration::from_millis(63)));
    assert!(size.ready(120 * 80, now + Duration::from_millis(64)));
}

#[test]
fn replacement_reference_requires_ack_even_when_a_key_is_skipped() {
    let mut encoder = Encoder::new();
    encoder.enable_lz4();
    let mut reference = Reference::default();
    let start = Instant::now();
    let splash = (640, 360);
    let main = (1920, 1080);
    let mut pixels = vec![0; 1920 * 1080 * 4];
    let mut encode = |id, size, refresh, ack, ms| {
        pixels[0] = id as u8;
        let (_, key) = reference.encode(&mut encoder, id, size, &pixels, refresh, ack,
            start + Duration::from_millis(ms)).unwrap();
        (key, encoder.last_mode())
    };
    assert_eq!(encode(1, splash, true, 0, 0), (true, 135));
    assert_eq!(encode(2, main, false, 1, 10), (false, 132)); // legacy
    assert_eq!(encode(3, main, true, 1, 20), (true, 136));
    assert_eq!(encode(4, main, true, 1, 30), (false, 132));
    assert_eq!(encode(15, main, true, 1, 180), (true, 136));
    assert_eq!(encode(16, main, true, 3, 190), (false, 132)); // delayed ACK for old key
    assert_eq!(encode(17, main, true, 15, 200), (false, 134));
    assert_eq!(encode(18, main, true, 15, 1000), (true, 136));
    assert_eq!(encode(19, main, true, 18, 1010), (false, 134));
}

#[test]
fn reference_requires_offer_and_decoder_support() {
    for (reference, dual) in [(false, false), (true, false), (true, true)] {
        assert_eq!(accept_ready(reference, dual, 0), Ok((false, false)));
        assert_eq!(accept_ready(reference, dual, REFERENCE_READY).is_ok(), reference);
        assert_eq!(accept_ready(reference, dual, DUAL_READY).is_ok(), dual);
    }
    assert_eq!(accept_ready(true, true, REFERENCE_READY), Ok((true, false)));
    assert_eq!(accept_ready(true, true, DUAL_READY), Ok((true, true)));
    for ack in [1, 42, u32::MAX] {
        assert!(accept_ready(true, true, ack).is_err());
    }
}

#[test]
fn recenter_only_once_after_sustained_motion() {
    let mut motion = MotionStreak::default();
    for duplicate in [true, false, true, false, false, true] {
        assert!(!motion.observe(duplicate));
    }
    for _ in 0..300 { assert!(!motion.observe(false)); }
    assert!(motion.observe(true));
    for _ in 0..100 { assert!(!motion.observe(true)); }
}

#[test]
fn padding_preserves_odd_edges_and_clears_previous_window() {
    let mut scratch = vec![255u8; 1920 * 1080 * 4];
    let mut frame = crate::capture::CapturedFrame {
        width: 1297, height: 839, source_width: 1297, source_height: 839, bgra: vec![74; 1297*839*4],
    };
    let pixels = native_pixels(&frame, &mut scratch).unwrap();
    for (y, row) in pixels.chunks_exact(1920*4).enumerate() {
        let n = if y < 839 { 1297*4 } else { 0 };
        assert!(row[..n].iter().all(|v| *v == 74));
        assert!(row[n..].iter().all(|v| *v == 0));
    }
    frame.source_height += 1;
    assert!(native_pixels(&frame, &mut scratch).is_err());
    frame.source_height -= 1;
    frame.bgra.pop();
    assert!(native_pixels(&frame, &mut scratch).is_err());
}
