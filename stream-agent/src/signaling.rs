use std::collections::HashMap;
use std::path::PathBuf;
use std::time::Duration;

use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Value};
use tokio::sync::mpsc;
use tokio::time::interval;
use tokio_tungstenite::connect_async;
use tokio_tungstenite::tungstenite::{Message, client::IntoClientRequest};
use tracing::{error, info, warn};

use crate::capabilities::probe_host_capabilities;
use crate::webrtc_session::{spawn_webrtc_session, WebRtcSessionHandle};

pub struct AgentConfig {
    pub portal_ws_base: String,
    pub agent_id: String,
    pub hostname: String,
    pub token: String,
    pub mesa_dir: Option<PathBuf>,
    pub session_scope: Option<String>,
}

// Only a dedicated launcher creates this binding. Media stop, peer loss, a
// replaced WebSocket and ordinary Agent failure MUST NOT close a document.
fn reclaim_requested(scope: Option<&str>, agent: &str, target: Option<&str>,
                     bound: Option<&str>, code: u16, reason: &str) -> bool {
    let (Some(sid), Some(pid)) = (scope, target) else { return false };
    code == 4410 && !sid.is_empty() && agent == format!("session_{sid}")
        && pid.parse::<u32>().is_ok_and(|v| v > 0)
        && bound == Some(format!("{sid}:{pid}").as_str())
        && reason == format!("rds_reclaim:{pid}")
}

#[test]
fn only_bound_control_close_requests_application_exit() {
    for (scope, agent, bound, code, reason, ok) in [
        (Some("s"), "session_s", "s:21", 4410, "rds_reclaim:21", true),
        (None, "session_s", "s:21", 4410, "rds_reclaim:21", false),
        (Some("s"), "shared", "s:21", 4410, "rds_reclaim:21", false),
        (Some("s"), "session_s", "old:21", 4410, "rds_reclaim:21", false),
        (Some("s"), "session_s", "s:21", 4409, "rds_reclaim:21", false),
        (Some("s"), "session_s", "s:21", 4410, "rds_reclaim:22", false),
    ] {
        assert_eq!(reclaim_requested(scope, agent, Some("21"), Some(bound), code, reason), ok);
    }
}

pub async fn run_agent_loop(cfg: AgentConfig) {
    // Only the launcher owns this pipe. A lost connection or an EOF is not
    // proof that the user closed the document.
    let (exit_tx, mut exit_rx) = mpsc::channel::<()>(1);
    if cfg.session_scope.is_some() && std::env::var("PORTAL_STREAM_EXIT_PIPE").as_deref() == Ok("1") {
        std::thread::spawn(move || {
            let mut line = String::new();
            loop {
                line.clear();
                match std::io::stdin().read_line(&mut line) {
                    Ok(0) | Err(_) => break,
                    Ok(_) => {
                        let trimmed = line.trim();
                        if trimmed == "application_exited" {
                            let _ = exit_tx.blocking_send(());
                            break;
                        }
                        #[cfg(windows)]
                        if let Some(pids) = crate::app_window::parse_job_owned_pids(trimmed) {
                            crate::app_window::set_job_owned_pids(pids);
                        }
                    }
                }
            }
        });
    }
    let url = format!(
        "{}/api/webrtc/ws/agent?agent_id={}&hostname={}",
        cfg.portal_ws_base.trim_end_matches('/'),
        cfg.agent_id,
        cfg.hostname
    );

    loop {
        info!(agent_id = %cfg.agent_id, hostname = %cfg.hostname, "正在连接门户 WebRTC 信令中心...");
        let mut request = url.as_str().into_client_request().expect("valid portal websocket URL");
        request.headers_mut().insert("x-stream-agent-token", cfg.token.parse().expect("valid stream token"));
        match connect_async(request).await {
            Ok((ws_stream, _)) => {
                info!("已连接门户信令通道");
                let (mut ws_write, mut ws_read) = ws_stream.split();
                let (out_tx, mut out_rx) = mpsc::unbounded_channel::<String>();

                let exit_message = json!({
                    "type": "session_closed", "session_id": cfg.session_scope, "reason": "application_exited"
                }).to_string();
                let last_message = exit_message.clone();
                let writer_task = tokio::spawn(async move {
                    while let Some(txt) = out_rx.recv().await {
                        let closing = txt == last_message;
                        if let Err(err) = ws_write.send(Message::Text(txt)).await {
                            warn!(?err, "WebSocket 写入失败");
                            break;
                        }
                        if closing { break; }
                    }
                });

                // 立即上报硬件能力 (GPU/NVENC/CPU WARP/Mesa)
                let caps = probe_host_capabilities(cfg.mesa_dir.as_deref());
                let reg_msg = json!({
                    "type": "register",
                    "capabilities": caps,
                    "session_scope": cfg.session_scope,
                    "target_pid": std::env::var("PORTAL_STREAM_TARGET_PID").ok(),
                });
                if out_tx.send(reg_msg.to_string()).is_err() {
                    error!("发送初始能力注册失败");
                    writer_task.abort();
                    tokio::time::sleep(Duration::from_secs(3)).await;
                    continue;
                }

                let mut sessions: HashMap<String, WebRtcSessionHandle> = HashMap::new();
                let mut hb = interval(Duration::from_secs(15));
                let mut scope_closed = false;
                let mut reclaim = false;

                loop {
                    tokio::select! {
                        Some(()) = exit_rx.recv() => {
                            if out_tx.send(exit_message).is_err()
                                || !matches!(tokio::time::timeout(Duration::from_secs(1), writer_task).await, Ok(Ok(()))) {
                                warn!("Failed to flush RemoteApp exit notification");
                            }
                            return;
                        }
                        _ = hb.tick() => {
                            sessions.retain(|_, handle| !handle.stop_flag.load(std::sync::atomic::Ordering::SeqCst));
                            let fresh = probe_host_capabilities(cfg.mesa_dir.as_deref());
                            let msg = json!({"type": "heartbeat", "capabilities": fresh});
                            if out_tx.send(msg.to_string()).is_err() {
                                warn!("心跳发送失败，准备重连");
                                break;
                            }
                        }
                        incoming = ws_read.next() => {
                            match incoming {
                                Some(Ok(Message::Text(txt))) => {
                                    if let Ok(val) = serde_json::from_str::<Value>(&txt) {
                                        let mtype = val.get("type").and_then(Value::as_str).unwrap_or("");
                                        let sid = val.get("session_id").and_then(Value::as_str).unwrap_or("").to_string();
                                        match mtype {
                                            "start_session" if !sid.is_empty() => {
                                                if cfg.session_scope.as_ref().is_some_and(|scope| scope != &sid) {
                                                    warn!(session_id = %sid, "Rejected session outside worker scope");
                                                    continue;
                                                }
                                                info!(session_id = %sid, "收到新 WebRTC 会话启动请求");
                                                if let Some(old) = sessions.remove(&sid) {
                                                    old.stop();
                                                }
                                                match spawn_webrtc_session(sid.clone(), val, out_tx.clone()).await {
                                                    Ok(handle) => {
                                                        sessions.insert(sid, handle);
                                                    }
                                                    Err(err) => {
                                                        error!(session_id = %sid, error = %err, "创建 WebRTC 会话失败");
                                                        let err_msg = json!({
                                                            "type": "error",
                                                            "session_id": sid,
                                                            "code": "webrtc_init_failed",
                                                            "message": err,
                                                        });
                                                        let _ = out_tx.send(err_msg.to_string());
                                                    }
                                                }
                                            }
                                            "answer" | "ice_candidate" if !sid.is_empty() => {
                                                if let Some(handle) = sessions.get(&sid) {
                                                    let _ = handle.signal_tx.send(val);
                                                }
                                            }
                                            "stop_session" if !sid.is_empty() => {
                                                if let Some(handle) = sessions.remove(&sid) {
                                                    handle.stop();
                                                }
                                            }
                                            _ => {}
                                        }
                                    }
                                }
                                Some(Ok(Message::Close(frame))) => {
                                    if let Some(f) = &frame {
                                        reclaim = reclaim_requested(cfg.session_scope.as_deref(), &cfg.agent_id,
                                            std::env::var("PORTAL_STREAM_TARGET_PID").ok().as_deref(),
                                            std::env::var("PORTAL_STREAM_RECLAIM").ok().as_deref(),
                                            u16::from(f.code), &f.reason);
                                    }
                                    scope_closed = cfg.session_scope.is_some() && frame.is_some_and(|f|
                                        matches!(u16::from(f.code), 4401 | 4403 | 4409 | 4410));
                                    break;
                                }
                                None => break,
                                Some(Err(err)) => {
                                    warn!(?err, "信令读取异常，5 秒后重连");
                                    break;
                                }
                                _ => {}
                            }
                        }
                    }
                }

                for (_, handle) in sessions.drain() {
                    handle.stop();
                }
                writer_task.abort();
                if reclaim {
                    // The parent observes this exit status on its own Process
                    // handle. Never interpret logs, EOF or a PID lookup as consent.
                    std::process::exit(0x5244);
                }
                if scope_closed {
                    info!("RemoteApp worker scope closed");
                    return;
                }
            }
            Err(err) => {
                if let tokio_tungstenite::tungstenite::Error::Http(response) = &err {
                    let status = response.status().as_u16();
                    if cfg.session_scope.is_some() && matches!(status, 401 | 403) {
                        warn!(status, "RemoteApp worker scope no longer accepted");
                        return;
                    }
                }
                warn!(%err, "连接门户信令失败，5 秒后重试");
            }
        }
        tokio::time::sleep(Duration::from_secs(5)).await;
    }
}
