// Test worker only. Serialize snapshots because all decoded frames share one WASM surface.
const decodeFrame = self.onmessage;
let queue = Promise.resolve();
self.onmessage = event => {
    queue = queue.then(() => decodeFrame(event));
};
let bitmapSource;
async function deliverBitmap(id, started, unpacked, decoded) {
    bitmapSource ??= new ImageData(new Uint8ClampedArray(
        rgba.buffer, rgba.byteOffset, rgba.byteLength), 1920, 1080);
    const bitmap = await createImageBitmap(bitmapSource);
    postMessage({id, bitmap, times: [unpacked - started, decoded - unpacked,
        performance.now() - decoded]}, [bitmap]);
}
