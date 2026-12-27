//! Optional LAN transport: split one encoded image across two ordered peers.
use super::*;
use futures_util::future::try_join_all;
use webrtc::api::APIBuilder;
use webrtc::peer_connection::sdp::session_description::RTCSessionDescription;

pub(super) struct Parallel {
    peers: Vec<RTCPeerConnection>,
    pub channels: Vec<Arc<RTCDataChannel>>,
    answers: mpsc::Receiver<Bytes>,
    pub refresh: bool,
}

// V1 browsers reply with bare SDP. Only a decoder which explicitly answers
// the optional offer can receive a replacement lossless reference.
fn path_answer(text: &str, offered: bool) -> Result<(&str, bool), String> {
    let Some(sdp) = text.strip_prefix("REFRESH1\n") else { return Ok((text, false)); };
    if !offered { return Err("Unexpected RGB reference refresh".into()); }
    Ok((sdp, true))
}

impl Parallel {
    pub fn new() -> (Self, mpsc::Sender<Bytes>) {
        let (tx, answers) = mpsc::channel(4);
        (Self { peers: vec![], channels: vec![], answers, refresh: false }, tx)
    }

    pub async fn setup(&mut self, main: &Arc<RTCDataChannel>, dual: bool) -> Result<(), String> {
        if dual {
            return timeout(Duration::from_secs(3), self.negotiate(main, 2, "portal-rgb-part-v1"))
                .await.map_err(|_| "RGB secondary path timeout".to_owned())?;
        }
        #[cfg(test)]
        return self.lab_setup(main).await;
        #[cfg(not(test))]
        Ok(())
    }

    #[cfg(test)]
    async fn lab_setup(&mut self, main: &Arc<RTCDataChannel>) -> Result<(), String> {
        let count = match std::env::var("PDE_PEER_PATHS").as_deref() {
            Ok("2") => 2,
            Ok("4") => 4,
            _ => return Ok(()),
        };
        if std::env::var("PDE_TEST_PEER").as_deref() != Ok("local") {
            return Err("Parallel experiment requires the local test fixture".into());
        }
        timeout(Duration::from_secs(4), self.negotiate(main, count, "rgb-test-part"))
            .await.map_err(|_| "parallel peer setup timeout".to_owned())?
    }

    async fn negotiate(&mut self, main: &Arc<RTCDataChannel>, count: usize, label: &str) -> Result<(), String> {
        let api = APIBuilder::new().build();
        let (opened, mut ready) = mpsc::channel(count);
        self.channels.push(main.clone());
        for index in 1..count {
            let pc = api.new_peer_connection(Default::default()).await.map_err(|e| e.to_string())?;
            self.peers.push(pc);
            let pc = self.peers.last().ok_or("RGB secondary peer missing")?;
            let dc = pc.create_data_channel(label, None).await.map_err(|e| e.to_string())?;
            let tx = opened.clone();
            dc.on_open(Box::new(move || Box::pin(async move { let _ = tx.send(()).await; })));
            self.channels.push(dc);
            let mut done = pc.gathering_complete_promise().await;
            let offer = pc.create_offer(None).await.map_err(|e| e.to_string())?;
            pc.set_local_description(offer).await.map_err(|e| e.to_string())?;
            done.recv().await;
            let desc = pc.local_description().await.ok_or("no local offer")?;
            let offered = label == "portal-rgb-part-v1" && count == 2;
            let msg = serde_json::json!({"index": index, "count": count, "sdp": desc.sdp, "refresh": offered});
            main.send_text(msg.to_string()).await.map_err(|e| e.to_string())?;
            let data = self.answers.recv().await.ok_or("missing RGB path answer")?;
            let sdp = std::str::from_utf8(&data).map_err(|e| e.to_string())?;
            let (sdp, refresh) = path_answer(sdp, offered)?;
            let answer = RTCSessionDescription::answer(sdp.to_owned()).map_err(|e| e.to_string())?;
            pc.set_remote_description(answer).await.map_err(|e| e.to_string())?;
            self.refresh = refresh;
        }
        for _ in 1..count { ready.recv().await.ok_or("peer did not open")?; }
        Ok(())
    }

    pub async fn write(&self, id: u32, w: u16, h: u16, frame: &Bytes, chunk: usize)
        -> Result<(), webrtc::Error> {
        let mut header = [0u8; 12];
        header[..4].copy_from_slice(&(frame.len() as u32).to_le_bytes());
        header[4..6].copy_from_slice(&w.to_le_bytes());
        header[6..8].copy_from_slice(&h.to_le_bytes());
        header[8..].copy_from_slice(&id.to_le_bytes());
        let count = self.channels.len();
        try_join_all(self.channels.iter().enumerate().map(|(i, dc)| async move {
            let start = frame.len() * i / count;
            let end = frame.len() * (i+1) / count;
            dc.send(&Bytes::copy_from_slice(&header)).await?;
            for offset in (start..end).step_by(chunk) {
                dc.send(&frame.slice(offset..end.min(offset + chunk))).await?;
            }
            Ok::<_, webrtc::Error>(())
        })).await?;
        Ok(())
    }

    pub async fn close(&mut self) {
        for pc in self.peers.drain(..) { let _ = pc.close().await; }
        self.channels.clear();
    }
}

#[test]
fn refresh_needs_an_explicit_answer_on_the_dual_path() {
    for offered in [true, false] {
        assert_eq!(path_answer("v=0", offered), Ok(("v=0", false)));
    }
    assert_eq!(path_answer("REFRESH1\nv=0", true), Ok(("v=0", true)));
    assert!(path_answer("REFRESH1\nv=0", false).is_err());
}
