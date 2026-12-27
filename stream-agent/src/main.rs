mod app_window;
#[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
mod surface_guard;
mod capabilities;
mod capture;
mod input;
#[cfg(feature = "jpeg-xs")]
mod jpeg_xs;
mod mesa_injector;
mod openh264_tuned;
mod os_tuning;
mod pipeline;
#[allow(dead_code)]
mod portal_tile;
#[cfg(test)]
mod live_bench;
#[cfg(any(feature = "rgb-lz4", all(test, feature = "jpeg-xs")))]
mod rgb;
#[cfg(feature = "rgb-lz4")]
mod rgb_channel;
mod signaling;
mod webrtc_session;

use std::path::PathBuf;

use capabilities::probe_host_capabilities;
use signaling::{run_agent_loop, AgentConfig};

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "info".into()),
        )
        .init();

    let args: Vec<String> = std::env::args().collect();
    let mut portal_ws_base = "ws://127.0.0.1:8000".to_string();
    let mut agent_id = std::env::var("COMPUTERNAME")
        .or_else(|_| std::env::var("HOSTNAME"))
        .unwrap_or_else(|_| "stream-node-01".to_string());
    let mut hostname = agent_id.clone();
    let mut token = std::env::var("WEBRTC_AGENT_WS_TOKEN")
        .unwrap_or_else(|_| "nercar-stream-agent-dev-token".to_string());
    let mut mesa_dir: Option<PathBuf> = None;
    let mut probe_only = false;
    let mut session_scope = None;

    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--probe-only" => probe_only = true,
            "--session-id" if i + 1 < args.len() => {
                i += 1;
                session_scope = Some(args[i].clone());
            }
            "--target-pid" if i + 1 < args.len() => {
                i += 1;
                let pid: u32 = args[i].parse().expect("target PID must be a positive integer");
                assert!(pid > 0, "target PID must be positive");
                std::env::set_var("PORTAL_STREAM_TARGET_PID", pid.to_string());
            }
            "--portal-url" if i + 1 < args.len() => {
                i += 1;
                portal_ws_base = args[i].clone();
            }
            "--agent-id" if i + 1 < args.len() => {
                i += 1;
                agent_id = args[i].clone();
            }
            "--hostname" if i + 1 < args.len() => {
                i += 1;
                hostname = args[i].clone();
            }
            "--token" if i + 1 < args.len() => {
                i += 1;
                token = args[i].clone();
            }
            "--mesa-dir" if i + 1 < args.len() => {
                i += 1;
                mesa_dir = Some(PathBuf::from(&args[i]));
            }
            _ => {}
        }
        i += 1;
    }

    if probe_only {
        let caps = probe_host_capabilities(mesa_dir.as_deref());
        println!("{}", serde_json::to_string_pretty(&caps).unwrap());
        return;
    }

    if let Err(message) = webrtc_session::validate_worker(
        session_scope.as_ref().is_some_and(|id| !id.is_empty()),
    ) {
        eprintln!("{message}");
        std::process::exit(2);
    }

    run_agent_loop(AgentConfig {
        portal_ws_base,
        agent_id,
        hostname,
        token,
        mesa_dir,
        session_scope,
    })
    .await;
}
