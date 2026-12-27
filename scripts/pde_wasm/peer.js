async ({sdp, mode}) => {
    const {attach} = await import('/js/stream-rgb.js');
    document.body.innerHTML = '<video muted autoplay playsinline style="width:100vw;height:100vh"></video>';
    const video = document.querySelector('video');
    const peer = window.peer = new RTCPeerConnection({iceServers: []});
    const state = window.monitor = {channels: [], observations: [], error: '', done: false, fallback: false};
    let viewer, active = false, requestedSwitch = false;
    peer.ontrack = ({streams}) => { video.srcObject = streams[0]; };
    peer.ondatachannel = ({channel}) => {
        state.channels.push(channel.label);
        if (channel.label !== 'portal-rgb-v1') return;
        if (mode === 'decline') return channel.close();
        if (mode === 'legacy') { state.error = 'Unexpected RGB'; return; }
        viewer = attach(channel, video, enabled => {
            active = enabled;
            if (enabled) viewer.resize();
            else if (!requestedSwitch) state.error = 'Unexpected RGB termination';
        });
    };
    const rows = state.observations;
    function observe() {
        if (active) {
            const el = document.querySelector('#remote-rgb');
            const line = el.getContext('2d').getImageData(16, 24, 256, 1).data;
            let id = 0;
            for (let i = 0; i < 16; ++i) if (line[4*(16*i+8)] > 127) id |= 1 << i;
            if (!id || (rows.length && id < rows.at(-1)[0])) state.error = 'Bad frame marker';
            if (!rows.length || id > rows.at(-1)[0]) rows.push([id, performance.now()]);
            if (mode === 'switch' && rows.length >= 3) {
                requestedSwitch = true;
                viewer.close();
            }
            if (mode === 'rgb' && rows.at(-1)[1] - rows[0][1] >= 9100) state.done = true;
        } else if ((mode === 'decline' || mode === 'legacy' || requestedSwitch)
                && video.videoWidth && video.getVideoPlaybackQuality().totalVideoFrames >= 3) {
            state.fallback = mode !== 'legacy';
            state.done = !document.querySelector('#remote-rgb');
        }
        if (!state.done && !state.error) requestAnimationFrame(observe);
    }
    requestAnimationFrame(observe);
    await peer.setRemoteDescription({type: 'offer', sdp});
    await peer.setLocalDescription(await peer.createAnswer());
    if (peer.iceGatheringState !== 'complete') await new Promise(resolve => {
        peer.onicegatheringstatechange = () => { if (peer.iceGatheringState === 'complete') resolve(); };
        setTimeout(resolve, 1500);
    });
    return peer.localDescription.sdp;
}
