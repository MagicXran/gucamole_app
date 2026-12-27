//! Real-machine CPU and cross-host WebRTC ABBA benchmarks (`#[cfg(test)]` only).
//! Zero impact on the shipped `portal-stream-agent` binary.

use std::path::Path;
use std::time::{Duration, Instant};

use openh264::encoder::{Complexity, Encoder, EncoderConfig, FrameRate, QpRange, RateControlMode, UsageType};
use openh264::formats::{YUVBuffer, YUVSource};
use openh264::OpenH264API;

use crate::capture::{bgra_to_yuv, resize_frame, CapturedFrame, ReusableYuvBuffer};
use crate::os_tuning::RealTimeGuard;
use crate::portal_tile::{analyze_and_encode_diff, bgra_rgb_equal, TileEncoder};

fn percentile_ms(samples: &mut [f64], pct: f64) -> f64 {
    if samples.is_empty() {
        return 0.0;
    }
    samples.sort_by(|a, b| a.total_cmp(b));
    let idx = ((samples.len() as f64 - 1.0) * pct).round() as usize;
    samples[idx.min(samples.len() - 1)]
}

fn load_rgb_sequence(dir: &Path, scene: &str, w: usize, h: usize) -> Vec<Vec<u8>> {
    let path = dir.join(format!("{scene}.rgb"));
    let Ok(data) = std::fs::read(&path) else {
        return Vec::new();
    };
    let n = w * h;
    data.chunks_exact(3 * n)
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
        .collect()
}

fn load_bgra_sequence(dir: &Path, prefix: &str, expected_len: usize) -> Vec<Vec<u8>> {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut files: Vec<(usize, std::path::PathBuf)> = entries
        .filter_map(|e| e.ok())
        .filter_map(|e| {
            let name = e.file_name().to_string_lossy().into_owned();
            let rest = name.strip_prefix(prefix)?.strip_suffix(".bgra")?;
            Some((rest.parse::<usize>().ok()?, e.path()))
        })
        .collect();
    files.sort_by_key(|(id, _)| *id);
    files
        .into_iter()
        .filter_map(|(_, path)| {
            let raw = std::fs::read(path).ok()?;
            let slice = if raw.len() == expected_len + 8 {
                &raw[8..]
            } else {
                &raw[..]
            };
            (slice.len() == expected_len).then(|| slice.to_vec())
        })
        .collect()
}

fn old_resize_frame_f32(frame: &CapturedFrame, width: usize, height: usize) -> CapturedFrame {
    let mut bgra = vec![0u8; width * height * 4];
    let sx = frame.width as f32 / width as f32;
    let sy = frame.height as f32 / height as f32;
    for y in 0..height {
        let src_y = (y as f32 * sy).min((frame.height - 1) as f32);
        let y0 = src_y.floor() as usize;
        let y1 = (y0 + 1).min(frame.height - 1);
        let fy = src_y - y0 as f32;
        for x in 0..width {
            let src_x = (x as f32 * sx).min((frame.width - 1) as f32);
            let x0 = src_x.floor() as usize;
            let x1 = (x0 + 1).min(frame.width - 1);
            let fx = src_x - x0 as f32;
            let dst = (y * width + x) * 4;
            for ch in 0..4 {
                let p00 = frame.bgra[(y0 * frame.width + x0) * 4 + ch] as f32;
                let p10 = frame.bgra[(y0 * frame.width + x1) * 4 + ch] as f32;
                let p01 = frame.bgra[(y1 * frame.width + x0) * 4 + ch] as f32;
                let p11 = frame.bgra[(y1 * frame.width + x1) * 4 + ch] as f32;
                let top = p00 + (p10 - p00) * fx;
                let bot = p01 + (p11 - p01) * fx;
                bgra[dst + ch] = (top + (bot - top) * fy).round().clamp(0.0, 255.0) as u8;
            }
        }
    }
    CapturedFrame {
        width,
        height,
        bgra,
        source_width: frame.source_width,
        source_height: frame.source_height,
    }
}

fn load_scenes(dir: &Path, w: usize, h: usize) -> Vec<(String, Vec<Vec<u8>>)> {
    let expected = w * h * 4;
    let mut out = Vec::new();
    for name in ["assembly37", "bearing153k"] {
        let frames = load_bgra_sequence(dir, &format!("{name}-"), expected);
        if frames.len() >= 2 {
            out.push((name.to_string(), frames));
        }
    }
    for name in ["gui", "field"] {
        let frames = load_rgb_sequence(dir, name, w, h);
        if frames.len() >= 2 {
            out.push((name.to_string(), frames));
        }
    }
    out
}

#[test]
#[ignore = "runs real-machine CPU benchmark using BENCH_FRAMES_DIR"]
fn bench_cpu_suite() {
    let dir_str = std::env::var("BENCH_FRAMES_DIR").unwrap_or_else(|_| "frames".into());
    let dir = Path::new(&dir_str);
    let (w, h) = (1920usize, 1080usize);
    let scenes = load_scenes(dir, w, h);
    assert!(!scenes.is_empty(), "No frames found in {}", dir.display());
    println!("BENCH_HOST_CPUS={}", std::thread::available_parallelism().map(|n| n.get()).unwrap_or(0));

    // 1. Sleep(1) resolution before/after RealTimeGuard
    let mut s_before = Vec::with_capacity(20);
    for _ in 0..20 {
        let t = Instant::now();
        std::thread::sleep(Duration::from_millis(1));
        s_before.push(t.elapsed().as_secs_f64() * 1000.0);
    }
    let guard = RealTimeGuard::enter_thread();
    let mut s_after = Vec::with_capacity(20);
    for _ in 0..20 {
        let t = Instant::now();
        std::thread::sleep(Duration::from_millis(1));
        s_after.push(t.elapsed().as_secs_f64() * 1000.0);
    }
    println!(
        "TIMER sleep1_before_med_ms={:.3} p95_ms={:.3} sleep1_after_med_ms={:.3} p95_ms={:.3}",
        percentile_ms(&mut s_before, 0.5),
        percentile_ms(&mut s_before, 0.95),
        percentile_ms(&mut s_after, 0.5),
        percentile_ms(&mut s_after, 0.95),
    );

    // 2. resize_frame old f32 vs new fixed-point u32
    let src = CapturedFrame {
        width: w,
        height: h,
        source_width: w,
        source_height: h,
        bgra: scenes[0].1[0].clone(),
    };
    let mut old_rs = Vec::new();
    let mut new_rs = Vec::new();
    for _ in 0..10 {
        let t0 = Instant::now();
        let a = old_resize_frame_f32(&src, 1280, 720);
        old_rs.push(t0.elapsed().as_secs_f64() * 1000.0);
        std::hint::black_box(a.bgra[0]);
        let t1 = Instant::now();
        let b = resize_frame(&src, 1280, 720);
        new_rs.push(t1.elapsed().as_secs_f64() * 1000.0);
        std::hint::black_box(b.bgra[0]);
    }
    println!(
        "RESIZE 1920x1080->1280x720 old_f32_med_ms={:.3} p95_ms={:.3} new_u32_med_ms={:.3} p95_ms={:.3}",
        percentile_ms(&mut old_rs, 0.5),
        percentile_ms(&mut old_rs, 0.95),
        percentile_ms(&mut new_rs, 0.5),
        percentile_ms(&mut new_rs, 0.95),
    );

    // 3. bgra_rgb_equal vs naive slice ==
    let f0 = &scenes[0].1[0];
    let f0_copy = f0.clone();
    let mut eq_old = Vec::new();
    let mut eq_new = Vec::new();
    for _ in 0..20 {
        let t0 = Instant::now();
        let r0 = f0 == &f0_copy;
        eq_old.push(t0.elapsed().as_secs_f64() * 1000.0);
        std::hint::black_box(r0);
        let t1 = Instant::now();
        let r1 = bgra_rgb_equal(f0, &f0_copy);
        eq_new.push(t1.elapsed().as_secs_f64() * 1000.0);
        std::hint::black_box(r1);
    }
    println!(
        "EQUAL 1080p_same raw_eq_med_ms={:.3} alpha_masked_med_ms={:.3}",
        percentile_ms(&mut eq_old, 0.5),
        percentile_ms(&mut eq_new, 0.5),
    );

    // 4. OpenH264 OLD (single-slice, 2t) vs NEW P0 (max_slice_len=1200, 2t/4t/8t)
    let mut reusable_yuv = ReusableYuvBuffer::default();
    for (name, frames) in &scenes {
        let yuvs: Vec<YUVBuffer> = frames
            .iter()
            .map(|bgra| {
                let cf = CapturedFrame {
                    width: w,
                    height: h,
                    source_width: w,
                    source_height: h,
                    bgra: bgra.clone(),
                };
                bgra_to_yuv(&cf)
            })
            .collect();
        let mut yuv_ms = Vec::new();
        for _ in 0..10 {
            let cf = CapturedFrame {
                width: w,
                height: h,
                source_width: w,
                source_height: h,
                bgra: frames[0].clone(),
            };
            let t = Instant::now();
            reusable_yuv.fill_from_bgra(&cf);
            yuv_ms.push(t.elapsed().as_secs_f64() * 1000.0);
            std::hint::black_box(reusable_yuv.y().len());
        }
        println!(
            "YUV scene={name} med_ms={:.3} p95_ms={:.3}",
            percentile_ms(&mut yuv_ms, 0.5),
            percentile_ms(&mut yuv_ms, 0.95),
        );

        let configs: [(&str, Option<u32>, u16, u8); 4] = [
            ("old_single_2t_qp23", None, 2, 23),
            ("new_slice1200_2t_qp23", Some(1200), 2, 23),
            ("new_slice1200_4t_qp23", Some(1200), 4, 23),
            ("probe_slice1200_8t_qp23", Some(1200), 8, 23),
        ];
        for (label, max_slice, threads, qp) in configs {
            let mut cfg = EncoderConfig::new()
                .max_frame_rate(FrameRate::from_hz(60.0))
                .usage_type(UsageType::ScreenContentRealTime)
                .complexity(Complexity::Low)
                .num_threads(threads)
                .skip_frames(false)
                .rate_control_mode(RateControlMode::Off)
                .qp(QpRange::new(qp, qp));
            if let Some(ms) = max_slice {
                cfg = cfg.max_slice_len(ms);
            }
            let mut enc = Encoder::with_api_config(OpenH264API::from_source(), cfg).unwrap();
            let mut times = Vec::with_capacity(40);
            let mut bytes = 0usize;
            let mut max_bytes = 0usize;
            // Warmup 4 frames
            for i in 0..4 {
                let _ = enc.encode(&yuvs[i % yuvs.len()]).unwrap();
            }
            let rounds = 40usize;
            for i in 0..rounds {
                let t = Instant::now();
                let bs = enc.encode(&yuvs[i % yuvs.len()]).unwrap();
                times.push(t.elapsed().as_secs_f64() * 1000.0);
                let sz = bs.to_vec().len();
                bytes += sz;
                max_bytes = max_bytes.max(sz);
            }
            let med = percentile_ms(&mut times, 0.5);
            let p95 = percentile_ms(&mut times, 0.95);
            println!(
                "H264 scene={name} cfg={label} med_ms={med:.3} p95_ms={p95:.3} avg_bytes={} max_bytes={} est_fps={:.1}",
                bytes / rounds,
                max_bytes,
                1000.0 / med.max(0.001)
            );
        }

        // 5. portal_tile full + diff
        let mut tile_enc = TileEncoder::new();
        let mut wire = Vec::with_capacity(4 * 1024 * 1024);
        wire.clear();
        let full = analyze_and_encode_diff(&mut tile_enc, None, &frames[0], w, h, &mut wire).unwrap();
        wire.clear();
        let diff = analyze_and_encode_diff(&mut tile_enc, Some(&frames[0]), &frames[1], w, h, &mut wire).unwrap();
        println!(
            "TILE scene={name} full_bytes={} full_ms={:.2} diff_unchanged={:.2}% dirty64={:.2}% dirty32={:.2}% diff_bytes={} diff_ms={:.2} modes={:?}",
            full.encoded_bytes,
            full.encode_us as f64 / 1000.0,
            diff.unchanged_pixel_pct(),
            diff.dirty_tile_64_pct(),
            diff.dirty_tile_32_pct(),
            diff.encoded_bytes,
            diff.encode_us as f64 / 1000.0,
            diff.mode_counts
        );

        // 6. RGB-LZ4 full + reference
        #[cfg(feature = "rgb-lz4")]
        {
            let mut rgb_enc = crate::rgb::Encoder::new();
            rgb_enc.enable_lz4();
            let mut kt = Vec::new();
            let mut kbytes = 0usize;
            for i in 0..8 {
                let t = Instant::now();
                let (pkt, _lossless) = rgb_enc.key_packet(1, &frames[i % frames.len()]).unwrap();
                kt.push(t.elapsed().as_secs_f64() * 1000.0);
                kbytes = pkt.len();
            }
            let mut rt = Vec::new();
            let mut rbytes = 0usize;
            for i in 0..8 {
                let t = Instant::now();
                let pkt = rgb_enc
                    .reference_packet(2 + i as u32, &frames[(i + 1) % frames.len()], 1, &frames[0])
                    .unwrap();
                rt.push(t.elapsed().as_secs_f64() * 1000.0);
                rbytes = pkt.len();
            }
            println!(
                "RGB_LZ4 scene={name} key_med_ms={:.3} key_bytes={kbytes} ref_med_ms={:.3} ref_bytes={rbytes}",
                percentile_ms(&mut kt, 0.5),
                percentile_ms(&mut rt, 0.5),
            );
        }
    }
    drop(guard);
}

#[test]
#[ignore = "cross-host live WebRTC sender driven by BENCH_* env vars"]
fn bench_webrtc_sender() {
    use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
    use std::sync::Arc;
    use futures_util::{SinkExt, StreamExt};
    use serde_json::{json, Value};
    use tokio_tungstenite::tungstenite::Message;
    use webrtc::api::interceptor_registry::register_default_interceptors;
    use webrtc::api::media_engine::{MediaEngine, MIME_TYPE_H264};
    use webrtc::api::APIBuilder;
    use webrtc::data_channel::data_channel_init::RTCDataChannelInit;
    use webrtc::ice_transport::ice_candidate::RTCIceCandidateInit;
    use webrtc::interceptor::registry::Registry;
    use webrtc::media::Sample;
    use webrtc::peer_connection::configuration::RTCConfiguration;
    use webrtc::peer_connection::sdp::session_description::RTCSessionDescription;
    use webrtc::rtp::codecs::h264::H264Payloader;
    use webrtc::rtp::packet::Packet;
    use webrtc::rtp::packetizer::Payloader;
    use webrtc::rtp::sequence::{new_random_sequencer, Sequencer};
    use webrtc::rtp_transceiver::rtp_codec::RTCRtpCodecCapability;
    use webrtc::track::track_local::track_local_static_rtp::TrackLocalStaticRTP;
    use webrtc::track::track_local::track_local_static_sample::TrackLocalStaticSample;
    use webrtc::track::track_local::{TrackLocal, TrackLocalWriter};

    let ws_url = std::env::var("BENCH_SIGNAL_URL").expect("BENCH_SIGNAL_URL required");
    let mode = std::env::var("BENCH_MODE").unwrap_or_else(|_| "h264_new".into());
    let scene = std::env::var("BENCH_SCENE").unwrap_or_else(|_| "assembly37".into());
    let dir_str = std::env::var("BENCH_FRAMES_DIR").unwrap_or_else(|_| "frames".into());
    let seconds: u64 = std::env::var("BENCH_SECONDS").ok().and_then(|s| s.parse().ok()).unwrap_or(12);
    let target_fps: u64 = std::env::var("BENCH_FPS").ok().and_then(|s| s.parse().ok()).unwrap_or(60);

    let (w, h) = (1920usize, 1080usize);
    let dir = Path::new(&dir_str);
    let frames = if scene == "gui" || scene == "field" {
        load_rgb_sequence(dir, &scene, w, h)
    } else {
        load_bgra_sequence(dir, &format!("{scene}-"), w * h * 4)
    };
    assert!(frames.len() >= 2, "Need >=2 frames for scene={scene} in {}", dir.display());

    let rt = tokio::runtime::Builder::new_multi_thread().enable_all().build().unwrap();
    rt.block_on(async move {
        let (ws_stream, _) = tokio_tungstenite::connect_async(&ws_url).await.expect("ws connect");
        let (mut ws_write, mut ws_read) = ws_stream.split();

        let mut m = MediaEngine::default();
        m.register_default_codecs().unwrap();
        let mut reg = Registry::new();
        reg = register_default_interceptors(reg, &mut m).unwrap();
        let api = APIBuilder::new().with_media_engine(m).with_interceptor_registry(reg).build();
        let pc = Arc::new(api.new_peer_connection(RTCConfiguration::default()).await.unwrap());

        let is_old_h264 = mode == "h264_old";
        let is_new_h264 = mode == "h264_new";
        let is_rgb = mode == "rgb_old" || mode == "rgb_new";

        let cap = RTCRtpCodecCapability {
            mime_type: MIME_TYPE_H264.to_owned(),
            clock_rate: 90_000,
            sdp_fmtp_line: "level-asymmetry-allowed=1;packetization-mode=1;profile-level-id=42e01f".to_owned(),
            ..Default::default()
        };

        let sample_track = if is_old_h264 {
            let t = Arc::new(TrackLocalStaticSample::new(cap.clone(), "video".into(), "bench".into()));
            let _ = pc.add_track(Arc::clone(&t) as Arc<dyn TrackLocal + Send + Sync>).await.unwrap();
            Some(t)
        } else {
            None
        };
        let rtp_track = if is_new_h264 {
            let t = Arc::new(TrackLocalStaticRTP::new(cap, "video".into(), "bench".into()));
            let _ = pc.add_track(Arc::clone(&t) as Arc<dyn TrackLocal + Send + Sync>).await.unwrap();
            Some(t)
        } else {
            None
        };

        let dc = if is_rgb {
            Some(pc.create_data_channel("rgb", Some(RTCDataChannelInit {
                ordered: Some(true),
                ..Default::default()
            })).await.unwrap())
        } else {
            None
        };
        let dc_open = Arc::new(AtomicBool::new(false));
        let ack_id = Arc::new(AtomicU64::new(0));
        let ack_times: Arc<std::sync::Mutex<std::collections::HashMap<u64, Instant>>> = Arc::default();
        let ack_rtts: Arc<std::sync::Mutex<Vec<f64>>> = Arc::default();
        let pending_count = Arc::new(AtomicU64::new(0));
        let inflight_bytes = Arc::new(AtomicU64::new(0));
        let sent_sizes: Arc<std::sync::Mutex<std::collections::HashMap<u64, u64>>> = Arc::default();

        if let Some(ref ch) = dc {
            let dc_open_c = Arc::clone(&dc_open);
            ch.on_open(Box::new(move || {
                dc_open_c.store(true, Ordering::SeqCst);
                Box::pin(async {})
            }));
            let ack_id_c = Arc::clone(&ack_id);
            let ack_times_c = Arc::clone(&ack_times);
            let ack_rtts_c = Arc::clone(&ack_rtts);
            let pending_c = Arc::clone(&pending_count);
            let inflight_c = Arc::clone(&inflight_bytes);
            let sizes_c = Arc::clone(&sent_sizes);
            ch.on_message(Box::new(move |msg| {
                if let Ok(text) = std::str::from_utf8(&msg.data) {
                    if let Ok(v) = serde_json::from_str::<Value>(text) {
                        if let Some(id) = v.get("ack").and_then(Value::as_u64) {
                            let prev = ack_id_c.fetch_max(id, Ordering::SeqCst);
                            if id > prev {
                                let mut times = ack_times_c.lock().unwrap();
                                let mut sizes = sizes_c.lock().unwrap();
                                let done_ids: Vec<u64> = times.keys().copied().filter(|&k| k <= id).collect();
                                for done_id in done_ids {
                                    if let Some(t0) = times.remove(&done_id) {
                                        ack_rtts_c.lock().unwrap().push(t0.elapsed().as_secs_f64() * 1000.0);
                                    }
                                    let sz = sizes.remove(&done_id).unwrap_or(0);
                                    pending_c.fetch_sub(1, Ordering::SeqCst);
                                    inflight_c.fetch_sub(sz, Ordering::SeqCst);
                                }
                            }
                        }
                    }
                }
                Box::pin(async {})
            }));
        }

        let (tx_sig, mut rx_sig) = tokio::sync::mpsc::unbounded_channel::<String>();
        let writer = tokio::spawn(async move {
            while let Some(s) = rx_sig.recv().await {
                if ws_write.send(Message::Text(s)).await.is_err() {
                    break;
                }
            }
        });

        let tx_ice = tx_sig.clone();
        pc.on_ice_candidate(Box::new(move |c| {
            let tx = tx_ice.clone();
            Box::pin(async move {
                if let Some(cand) = c {
                    if let Ok(init) = cand.to_json() {
                        let _ = tx.send(json!({"type": "ice_candidate", "candidate": init}).to_string());
                    }
                }
            })
        }));

        let connected = Arc::new(AtomicBool::new(false));
        let conn_c = Arc::clone(&connected);
        pc.on_peer_connection_state_change(Box::new(move |st| {
            if st == webrtc::peer_connection::peer_connection_state::RTCPeerConnectionState::Connected {
                conn_c.store(true, Ordering::SeqCst);
            }
            Box::pin(async {})
        }));

        let offer = pc.create_offer(None).await.unwrap();
        let mut gather = pc.gathering_complete_promise().await;
        pc.set_local_description(offer.clone()).await.unwrap();
        let _ = tokio::time::timeout(Duration::from_secs(3), gather.recv()).await;
        let local = pc.local_description().await.unwrap();
        let _ = tx_sig.send(json!({"type": "offer", "sdp": local.sdp, "mode": mode, "scene": scene}).to_string());

        let pc_sig = Arc::clone(&pc);
        let sig_task = tokio::spawn(async move {
            let mut remote_set = false;
            let mut queued: Vec<RTCIceCandidateInit> = Vec::new();
            while let Some(Ok(Message::Text(txt))) = ws_read.next().await {
                if let Ok(v) = serde_json::from_str::<Value>(&txt) {
                    match v.get("type").and_then(Value::as_str).unwrap_or("") {
                        "answer" => {
                            if let Some(sdp) = v.get("sdp").and_then(Value::as_str) {
                                let desc = RTCSessionDescription::answer(sdp.to_string()).unwrap();
                                pc_sig.set_remote_description(desc).await.unwrap();
                                remote_set = true;
                                for c in queued.drain(..) {
                                    let _ = pc_sig.add_ice_candidate(c).await;
                                }
                            }
                        }
                        "ice_candidate" => {
                            if let Some(cv) = v.get("candidate") {
                                if let Ok(init) = serde_json::from_value::<RTCIceCandidateInit>(cv.clone()) {
                                    if remote_set {
                                        let _ = pc_sig.add_ice_candidate(init).await;
                                    } else {
                                        queued.push(init);
                                    }
                                }
                            }
                        }
                        "done" => break,
                        _ => {}
                    }
                }
            }
        });

        // Wait connected
        let wait_start = Instant::now();
        while (!connected.load(Ordering::SeqCst) || (is_rgb && !dc_open.load(Ordering::SeqCst)))
            && wait_start.elapsed() < Duration::from_secs(15)
        {
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        assert!(connected.load(Ordering::SeqCst), "ICE failed to connect");

        let mut sent_frames = 0u64;
        let mut sent_bytes = 0u64;
        let start = Instant::now();
        let dur = Duration::from_secs(seconds);
        let interval = Duration::from_secs_f64(1.0 / target_fps as f64);

        if is_old_h264 || is_new_h264 {
            let yuvs: Vec<YUVBuffer> = frames
                .iter()
                .map(|bgra| {
                    let cf = CapturedFrame {
                        width: w,
                        height: h,
                        source_width: w,
                        source_height: h,
                        bgra: bgra.clone(),
                    };
                    bgra_to_yuv(&cf)
                })
                .collect();
            let _rt_guard = if is_new_h264 { Some(RealTimeGuard::enter_thread()) } else { None };
            let bitrate_kbps: u32 = std::env::var("BENCH_BITRATE_KBPS")
                .ok()
                .and_then(|s| s.parse().ok())
                .unwrap_or(0);
            let mut cfg = EncoderConfig::new()
                .max_frame_rate(FrameRate::from_hz(target_fps as f32))
                .usage_type(UsageType::ScreenContentRealTime)
                .complexity(Complexity::Low)
                .num_threads(if is_new_h264 { 4 } else { 2 })
                .skip_frames(bitrate_kbps > 0);
            if bitrate_kbps > 0 {
                cfg = cfg
                    .rate_control_mode(RateControlMode::Bitrate)
                    .bitrate(openh264::encoder::BitRate::from_bps(bitrate_kbps * 1000))
                    .qp(QpRange::new(20, 40));
            } else {
                cfg = cfg
                    .rate_control_mode(RateControlMode::Off)
                    .qp(QpRange::new(23, 23));
            }
            if is_new_h264 {
                cfg = cfg.max_slice_len(1200);
            }
            let mut enc = Encoder::with_api_config(OpenH264API::from_source(), cfg).unwrap();
            let mut payloader = H264Payloader::default();
            let sequencer = new_random_sequencer();
            let mut rtp_ts: u32 = 0;
            let mut last_idr = Instant::now();
            let idr_every = Duration::from_secs(if is_new_h264 { 8 } else { 2 });
            let mut next_due = Instant::now();
            let mut idx = 0usize;
            while start.elapsed() < dur {
                if last_idr.elapsed() >= idr_every {
                    enc.force_intra_frame();
                    last_idr = Instant::now();
                }
                let bs = enc.encode(&yuvs[idx % yuvs.len()]).unwrap();
                let data = bs.to_vec();
                sent_bytes += data.len() as u64;
                if let Some(ref st) = sample_track {
                    let _ = st.write_sample(&Sample {
                        data: bytes::Bytes::from(data),
                        duration: interval,
                        ..Default::default()
                    }).await;
                } else if let Some(ref rt_track) = rtp_track {
                    let payloads = payloader.payload(1200, &bytes::Bytes::from(data)).unwrap_or_default();
                    let n = payloads.len();
                    let groups = ((10usize / 2).max(1)).min(n.max(1));
                    let burst_size = n.div_ceil(groups);
                    let actual_groups = n.div_ceil(burst_size);
                    let step = if n <= 4 || actual_groups <= 1 {
                        Duration::ZERO
                    } else {
                        Duration::from_micros(10_000 / (actual_groups as u64))
                    };
                    let mut next_send = tokio::time::Instant::now();
                    for (pi, payload) in payloads.into_iter().enumerate() {
                        if !step.is_zero() && pi > 0 && pi % burst_size == 0 {
                            next_send += step;
                            let now = tokio::time::Instant::now();
                            if next_send > now {
                                tokio::time::sleep_until(next_send).await;
                            }
                        }
                        let pkt = Packet {
                            header: webrtc::rtp::header::Header {
                                version: 2,
                                payload_type: 96,
                                sequence_number: sequencer.next_sequence_number(),
                                timestamp: rtp_ts,
                                marker: pi + 1 == n,
                                ..Default::default()
                            },
                            payload,
                        };
                        let _ = rt_track.write_rtp(&pkt).await;
                    }
                    rtp_ts = rtp_ts.wrapping_add((90_000 / target_fps) as u32);
                }
                sent_frames += 1;
                idx += 1;
                next_due += interval;
                let now = Instant::now();
                if next_due > now {
                    tokio::time::sleep(next_due - now).await;
                } else {
                    next_due = now;
                }
            }
        } else {
            #[cfg(feature = "rgb-lz4")]
            {
                let ch = dc.unwrap();
                let max_pending: u64 = if mode == "rgb_new" { 4 } else { 2 };
                let max_inflight: u64 = if mode == "rgb_new" { 3 * 1024 * 1024 } else { 16 * 1024 * 1024 };
                let _rt_guard = if mode == "rgb_new" { Some(RealTimeGuard::enter_thread()) } else { None };
                let mut rgb_enc = crate::rgb::Encoder::new();
                rgb_enc.enable_lz4();
                let mut seq = 1u64;
                let send_framed = |ch: &Arc<webrtc::data_channel::RTCDataChannel>, seq: u64, pkt: Vec<u8>| {
                    let ch = Arc::clone(ch);
                    let ack_times = Arc::clone(&ack_times);
                    let sent_sizes = Arc::clone(&sent_sizes);
                    let pending_count = Arc::clone(&pending_count);
                    let inflight_bytes = Arc::clone(&inflight_bytes);
                    async move {
                        let pkt_len = pkt.len() as u64;
                        let total_parts = pkt.chunks(16 * 1024).count();
                        ack_times.lock().unwrap().insert(seq, Instant::now());
                        sent_sizes.lock().unwrap().insert(seq, pkt_len);
                        pending_count.fetch_add(1, Ordering::SeqCst);
                        inflight_bytes.fetch_add(pkt_len, Ordering::SeqCst);
                        for (ci, chunk) in pkt.chunks(16 * 1024).enumerate() {
                            let mut part = Vec::with_capacity(12 + chunk.len());
                            part.extend_from_slice(&(seq as u32).to_le_bytes());
                            part.extend_from_slice(&(ci as u32).to_le_bytes());
                            part.extend_from_slice(&(total_parts as u32).to_le_bytes());
                            part.extend_from_slice(chunk);
                            let _ = ch.send(&bytes::Bytes::from(part)).await;
                        }
                        pkt_len
                    }
                };
                let (key_pkt, _) = rgb_enc.key_packet(1, &frames[0]).unwrap();
                let key_len = send_framed(&ch, 1, key_pkt).await;
                sent_frames += 1;
                sent_bytes += key_len;
                let mut next_due = Instant::now();
                while start.elapsed() < dur {
                    if pending_count.load(Ordering::SeqCst) >= max_pending
                        || inflight_bytes.load(Ordering::SeqCst) >= max_inflight
                    {
                        tokio::time::sleep(Duration::from_millis(1)).await;
                        continue;
                    }
                    seq += 1;
                    let src = &frames[(seq as usize) % frames.len()];
                    let pkt = rgb_enc.packet(seq as u32, src).unwrap();
                    let pkt_len = send_framed(&ch, seq, pkt).await;
                    sent_frames += 1;
                    sent_bytes += pkt_len;
                    next_due += interval;
                    let now = Instant::now();
                    if next_due > now {
                        tokio::time::sleep(next_due - now).await;
                    } else {
                        next_due = now;
                    }
                }
            }
        }

        let elapsed = start.elapsed().as_secs_f64();
        let mut rtts = ack_rtts.lock().unwrap().clone();
        let med_ack = percentile_ms(&mut rtts, 0.5);
        let p95_ack = percentile_ms(&mut rtts, 0.95);
        let _ = tx_sig.send(json!({
            "type": "summary",
            "mode": mode,
            "scene": scene,
            "sent_frames": sent_frames,
            "sent_bytes": sent_bytes,
            "elapsed_s": elapsed,
            "send_fps": sent_frames as f64 / elapsed,
            "avg_mbps": sent_bytes as f64 * 8.0 / elapsed / 1e6,
            "ack_samples": rtts.len(),
            "ack_med_ms": med_ack,
            "ack_p95_ms": p95_ack,
        }).to_string());
        println!(
            "RTC_DONE mode={mode} scene={scene} sent_frames={sent_frames} send_fps={:.2} avg_mbps={:.2} ack_n={} ack_med_ms={med_ack:.2} ack_p95_ms={p95_ack:.2}",
            sent_frames as f64 / elapsed,
            sent_bytes as f64 * 8.0 / elapsed / 1e6,
            rtts.len(),
        );
        tokio::time::sleep(Duration::from_millis(800)).await;
        let _ = pc.close().await;
        sig_task.abort();
        writer.abort();
    });
}

/// Self-contained 1080p silicon benchmark (no external capture fixtures needed).
#[test]
#[ignore = "run explicitly on target host to measure AVX2 YUV and OpenH264 profiles"]
fn bench_win2022_selfcontained() {
    use openh264::encoder::Profile;
    let _rt = RealTimeGuard::enter_thread();
    let (w, h) = (1920usize, 1080usize);
    let cores = std::thread::available_parallelism().map(|n| n.get() as u32).unwrap_or(0);
    let build = crate::capabilities::windows_build_number();
    let avx2 = {
        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        { std::arch::is_x86_feature_detected!("avx2") }
        #[cfg(not(any(target_arch = "x86", target_arch = "x86_64")))]
        { false }
    };
    println!(
        "HOST build={build} cores={cores} avx2={avx2} mesa_1u={} mesa_2u={} mesa_3u={}",
        crate::capabilities::recommended_mesa_threads(cores, 1),
        crate::capabilities::recommended_mesa_threads(cores, 2),
        crate::capabilities::recommended_mesa_threads(cores, 3),
    );

    // Build 30 1080p CAD-like frames: flat background + moving crisp grid/shaded panel.
    let mut frames = Vec::with_capacity(30);
    for t in 0..30usize {
        let mut bgra = vec![240u8; w * h * 4];
        let ox = 260 + t * 14;
        let oy = 180 + (t * 7) % 160;
        for y in 0..h {
            let row = y * w * 4;
            let on_hline = y % 64 == 0;
            for x in 0..w {
                let off = row + x * 4;
                if x >= ox && x < ox + 780 && y >= oy && y < oy + 520 {
                    let dx = (x - ox) as u8;
                    let dy = (y - oy) as u8;
                    bgra[off] = 90u8.wrapping_add(dx / 3);
                    bgra[off + 1] = 130u8.wrapping_add(dy / 2);
                    bgra[off + 2] = 185u8.wrapping_sub(dx / 4);
                } else if on_hline || x % 64 == 0 {
                    bgra[off] = 212;
                    bgra[off + 1] = 216;
                    bgra[off + 2] = 222;
                } else {
                    bgra[off] = 244;
                    bgra[off + 1] = 245;
                    bgra[off + 2] = 247;
                }
                bgra[off + 3] = 255;
            }
        }
        frames.push(CapturedFrame { width: w, height: h, source_width: w, source_height: h, bgra });
    }

    // 1. BGRA -> I420 matrix
    let mut yuv = ReusableYuvBuffer::default();
    for (simd, threads) in [("scalar", "1"), ("scalar", "4"), ("auto", "1"), ("auto", "2"), ("auto", "4")] {
        std::env::set_var("PORTAL_STREAM_YUV_SIMD", simd);
        std::env::set_var("PORTAL_STREAM_YUV_THREADS", threads);
        for f in frames.iter().take(5) {
            yuv.fill_from_bgra(f);
        }
        let mut samples = Vec::with_capacity(30);
        for f in &frames {
            let t0 = Instant::now();
            yuv.fill_from_bgra(f);
            samples.push(t0.elapsed().as_secs_f64() * 1000.0);
            std::hint::black_box(yuv.y()[0]);
        }
        println!(
            "YUV_BENCH simd={simd} threads={threads} med_ms={:.3} p95_ms={:.3}",
            percentile_ms(&mut samples, 0.5),
            percentile_ms(&mut samples, 0.95),
        );
    }
    std::env::set_var("PORTAL_STREAM_YUV_SIMD", "auto");
    std::env::set_var("PORTAL_STREAM_YUV_THREADS", "2");

    let mut yuv_frames = Vec::with_capacity(frames.len());
    for f in &frames {
        let mut b = ReusableYuvBuffer::default();
        b.fill_from_bgra(f);
        yuv_frames.push(b);
    }

    // 2. OpenH264 profile x threads matrix (AQ=false, BG=false, SCD=false, skip=false, QP28)
    let profiles = [
        ("baseline", Profile::Baseline),
        ("main", Profile::Main),
        ("high", Profile::High),
    ];
    for (pname, profile) in profiles {
        for threads in [2u16, 4u16, 6u16] {
            let cfg = EncoderConfig::new()
                .max_frame_rate(FrameRate::from_hz(30.0))
                .usage_type(UsageType::CameraVideoRealTime)
                .complexity(Complexity::Low)
                .profile(profile)
                .adaptive_quantization(false)
                .background_detection(false)
                .scene_change_detect(false)
                .skip_frames(false)
                .rate_control_mode(RateControlMode::Off)
                .qp(QpRange::new(28, 28))
                .num_threads(threads);
            let mut enc = Encoder::with_api_config(OpenH264API::from_source(), cfg).unwrap();
            let mut samples = Vec::with_capacity(yuv_frames.len());
            let mut total_bytes = 0usize;
            for (i, yf) in yuv_frames.iter().enumerate() {
                let t0 = Instant::now();
                let bs = enc.encode(yf).unwrap();
                samples.push(t0.elapsed().as_secs_f64() * 1000.0);
                if i > 0 {
                    total_bytes += bs.to_vec().len();
                }
            }
            let p_frames = (yuv_frames.len() - 1) as f64;
            let avg_kbps_30 = (total_bytes as f64 * 8.0 / p_frames) * 30.0 / 1000.0;
            println!(
                "ENC_BENCH profile={pname} threads={threads} med_ms={:.3} p95_ms={:.3} p_kbps_30fps={avg_kbps_30:.1} p_bytes={total_bytes}",
                percentile_ms(&mut samples, 0.5),
                percentile_ms(&mut samples, 0.95),
            );
        }
    }

    // 3. Direct openh264-sys2: TRUE CABAC (iEntropyCodingModeFlag=1) + SM_FIXEDSLCNUM_SLICE
    {
        use openh264_sys2::{
            API, CAMERA_VIDEO_REAL_TIME, DEBLOCKING_IDC_0, ENCODER_OPTION_TRACE_LEVEL,
            ISVCEncoderVtbl, LOW_COMPLEXITY, PRO_BASELINE, PRO_HIGH, PRO_MAIN, RC_OFF_MODE,
            SEncParamExt, SFrameBSInfo, SM_FIXEDSLCNUM_SLICE, SM_SINGLE_SLICE, SSourcePicture,
            WELS_LOG_QUIET, videoFormatI420,
        };
        let api = OpenH264API::from_source();
        let cases = [
            ("base_cavlc_1s", PRO_BASELINE, 0, SM_SINGLE_SLICE, 1u32, 1u16),
            ("main_cabac_1s", PRO_MAIN, 1, SM_SINGLE_SLICE, 1u32, 1u16),
            ("high_cabac_1s", PRO_HIGH, 1, SM_SINGLE_SLICE, 1u32, 1u16),
            ("main_cabac_2s2t", PRO_MAIN, 1, SM_FIXEDSLCNUM_SLICE, 2u32, 2u16),
            ("main_cabac_4s4t", PRO_MAIN, 1, SM_FIXEDSLCNUM_SLICE, 4u32, 4u16),
            ("main_cabac_6s6t", PRO_MAIN, 1, SM_FIXEDSLCNUM_SLICE, 6u32, 6u16),
            ("high_cabac_4s4t", PRO_HIGH, 1, SM_FIXEDSLCNUM_SLICE, 4u32, 4u16),
            ("base_cavlc_4s4t", PRO_BASELINE, 0, SM_FIXEDSLCNUM_SLICE, 4u32, 4u16),
        ];
        for (label, prof, cabac, smode, snum, threads) in cases {
            unsafe {
                let mut ptr: *mut *const ISVCEncoderVtbl = std::ptr::null_mut();
                assert_eq!(api.WelsCreateSVCEncoder(&mut ptr), 0);
                let vt = &**ptr;
                let mut params = SEncParamExt::default();
                assert_eq!((vt.GetDefaultParams.unwrap())(ptr, &mut params), 0);
                params.iUsageType = CAMERA_VIDEO_REAL_TIME;
                params.iPicWidth = w as i32;
                params.iPicHeight = h as i32;
                params.iRCMode = RC_OFF_MODE;
                params.fMaxFrameRate = 30.0;
                params.iComplexityMode = LOW_COMPLEXITY;
                params.iEntropyCodingModeFlag = cabac;
                params.bEnableFrameSkip = false;
                params.bEnableDenoise = false;
                params.bEnableBackgroundDetection = false;
                params.bEnableAdaptiveQuant = false;
                params.bEnableSceneChangeDetect = false;
                params.iLoopFilterDisableIdc = DEBLOCKING_IDC_0;
                params.iMinQp = 28;
                params.iMaxQp = 28;
                params.iMultipleThreadIdc = threads;
                params.bUseLoadBalancing = smode == SM_FIXEDSLCNUM_SLICE;
                params.iSpatialLayerNum = 1;
                params.iTemporalLayerNum = 1;
                params.sSpatialLayers[0].iVideoWidth = w as i32;
                params.sSpatialLayers[0].iVideoHeight = h as i32;
                params.sSpatialLayers[0].fFrameRate = 30.0;
                params.sSpatialLayers[0].uiProfileIdc = prof;
                params.sSpatialLayers[0].sSliceArgument.uiSliceMode = smode;
                params.sSpatialLayers[0].sSliceArgument.uiSliceNum = snum;
                assert_eq!((vt.InitializeExt.unwrap())(ptr, &params), 0);
                let mut lvl = WELS_LOG_QUIET;
                let _ = (vt.SetOption.unwrap())(ptr, ENCODER_OPTION_TRACE_LEVEL, (&mut lvl as *mut _) as *mut _);

                let mut samples = Vec::with_capacity(yuv_frames.len());
                let mut total_bytes = 0usize;
                for (i, yf) in yuv_frames.iter().enumerate() {
                    let (sy, su, sv) = yf.strides();
                    let mut pic = SSourcePicture::default();
                    pic.iPicWidth = w as i32;
                    pic.iPicHeight = h as i32;
                    pic.iColorFormat = videoFormatI420;
                    pic.iStride = [sy as i32, su as i32, sv as i32, 0];
                    pic.pData = [
                        yf.y().as_ptr() as *mut u8,
                        yf.u().as_ptr() as *mut u8,
                        yf.v().as_ptr() as *mut u8,
                        std::ptr::null_mut(),
                    ];
                    let mut info = SFrameBSInfo::default();
                    let t0 = Instant::now();
                    assert_eq!((vt.EncodeFrame.unwrap())(ptr, &pic, &mut info), 0);
                    samples.push(t0.elapsed().as_secs_f64() * 1000.0);
                    if i > 0 {
                        for l in 0..info.iLayerNum as usize {
                            let layer = &info.sLayerInfo[l];
                            for n in 0..layer.iNalCount as usize {
                                total_bytes += (*layer.pNalLengthInByte.add(n)) as usize;
                            }
                        }
                    }
                }
                let _ = (vt.Uninitialize.unwrap())(ptr);
                api.WelsDestroySVCEncoder(ptr);
                let p_frames = (yuv_frames.len() - 1) as f64;
                let avg_kbps_30 = (total_bytes as f64 * 8.0 / p_frames) * 30.0 / 1000.0;
                println!(
                    "SYS2_BENCH case={label} med_ms={:.3} p95_ms={:.3} p_kbps_30fps={avg_kbps_30:.1} p_bytes={total_bytes}",
                    percentile_ms(&mut samples, 0.5),
                    percentile_ms(&mut samples, 0.95),
                );
            }
        }
    }
}
