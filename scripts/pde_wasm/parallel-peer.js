// Only installed by peer.py on the loopback test page, never by the portal.
(() => {
    const LocalPeer = window.RTCPeerConnection;
    window.testRgbPaths = (main, state) => {
        const peers = [], frames = new Map();
        let count = 0;
        state.openedPaths = 1;
        const fail = e => {
            state.error = e.message || String(e);
            main.close();
        };
        main.addEventListener('close', () => peers.forEach(peer => peer.close()));
        async function negotiate(text) {
            const offer = JSON.parse(text);
            if (![2, 4].includes(offer.count) || (count && offer.count !== count) ||
                offer.index !== peers.length + 1 || offer.index >= offer.count)
                throw Error('Unexpected test channel offer');
            count = offer.count;
            const peer = new LocalPeer({iceServers: []});
            peers.push(peer);
            peer.ondatachannel = ({channel}) => {
                if (channel.label !== 'rgb-test-part') return fail('Unexpected RGB channel');
                channel.binaryType = 'arraybuffer';
                channel.onmessage = lane(offer.index);
                state.openedPaths++;
            };
            await peer.setRemoteDescription({type: 'offer', sdp: offer.sdp});
            await peer.setLocalDescription(await peer.createAnswer());
            if (peer.iceGatheringState !== 'complete') await new Promise(resolve => {
                peer.onicegatheringstatechange = () => {
                    if (peer.iceGatheringState === 'complete') resolve();
                };
            });
            main.send(peer.localDescription.sdp);
        }
        function lane(index) {
            let frame, pos, limit, last = 0;
            return event => {
                if (!index) event.stopImmediatePropagation();
                const data = event.data;
                if (!index && typeof data === 'string') return negotiate(data).catch(fail);
                if (!(data instanceof ArrayBuffer) || !count) return fail('Unexpected fragment');
                if (!frame) {
                    if (data.byteLength !== 12) return fail('Expected stripe header');
                    const view = new DataView(data);
                    const size = view.getUint32(0, true), dim = view.getUint32(4, true);
                    const id = view.getUint32(8, true);
                    if (size < 9 || size > 1458333 || id <= last) return fail('Invalid size or order');
                    last = id;
                    if (!frames.has(id)) {
                        if (frames.size >= 2) return fail('Incomplete earlier frames');
                        frames.set(id, {size, dim, header: data.slice(0, 8), bytes: new Uint8Array(size), parts: 0});
                    }
                    frame = frames.get(id);
                    if (frame.size !== size || frame.dim !== dim) return fail('Conflicting stripe header');
                    pos = Math.floor(size * index / count);
                    limit = Math.floor(size * (index + 1) / count);
                    return;
                }
                if (!data.byteLength || pos + data.byteLength > limit) return fail('Unexpected stripe size');
                frame.bytes.set(new Uint8Array(data), pos);
                pos += data.byteLength;
                if (pos !== limit) return;
                if (++frame.parts === count) {
                    if (frames.keys().next().value !== last ||
                        new DataView(frame.bytes.buffer).getUint32(0, true) !== last)
                        return fail('Mismatched frame ID');
                    frames.delete(last);
                    main.onmessage({data: frame.header});
                    for (let i = 0; i < frame.size; i += 61440)
                        main.onmessage({data: frame.bytes.slice(i, i + 61440).buffer});
                }
                frame = null;
            };
        }
        main.addEventListener('message', lane(0), true);
    };
})();
