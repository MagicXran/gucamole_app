use crate::capture::CapturedFrame;
use std::ffi::c_void;
use std::ptr::NonNull;
use std::sync::{Arc, Condvar, Mutex};
use std::time::Instant;

const SIZE: usize = 1920 * 1080 * 5 / 8;

extern "C" {
    fn portal_xs_create(out: *mut *mut c_void) -> i32;
    fn portal_xs_encode(ctx: *mut c_void, bgra: *const u8, len: usize, out: *mut *const u8) -> i32;
    fn portal_xs_destroy(ctx: *mut c_void);
}

pub struct Encoder(NonNull<c_void>);

impl Encoder {
    pub fn new() -> Result<Self, String> {
        let mut ptr = std::ptr::null_mut();
        let rc = unsafe { portal_xs_create(&mut ptr) };
        if rc != 0 { return Err(format!("JPEG XS init: {rc}")); }
        Ok(Self(NonNull::new(ptr).ok_or("JPEG XS init returned no encoder")?))
    }

    pub fn encode(&mut self, frame: &CapturedFrame) -> Result<&[u8], String> {
        if (frame.width, frame.height, frame.source_width, frame.source_height) != (1920, 1080, 1920, 1080) {
            return Err("JPEG XS requires unscaled 1920x1080 input".into());
        }
        let mut bytes = std::ptr::null();
        let rc = unsafe {
            portal_xs_encode(self.0.as_ptr(), frame.bgra.as_ptr(), frame.bgra.len(), &mut bytes)
        };
        if rc != 0 || bytes.is_null() { return Err(format!("JPEG XS encode: {rc}")); }
        // The encoder owns the fixed-size packet until the next mutable borrow or drop.
        Ok(unsafe { std::slice::from_raw_parts(bytes, SIZE) })
    }
}

impl Drop for Encoder {
    fn drop(&mut self) {
        unsafe { portal_xs_destroy(self.0.as_ptr()); }
    }
}

// Independent JPEG XS pictures can replace a waiting picture without breaking a GOP.
struct Slot<T> {
    pending: Option<T>,
    closed: bool,
}

type Shared<T> = Arc<(Mutex<Slot<T>>, Condvar)>;
pub struct Writer<T>(Shared<T>);
pub struct Reader<T>(Shared<T>);

pub fn latest<T>() -> (Writer<T>, Reader<T>) {
    let inner = Arc::new((Mutex::new(Slot { pending: None, closed: false }), Condvar::new()));
    (Writer(inner.clone()), Reader(inner))
}

impl<T> Writer<T> {
    pub fn offer(&self, item: T) -> Result<bool, String> {
        let (lock, signal) = &*self.0;
        let mut slot = lock.lock().map_err(|_| "JPEG XS slot poisoned")?;
        if slot.closed { return Err("JPEG XS receiver closed".into()); }
        let old = slot.pending.replace(item);
        drop(slot);
        signal.notify_one();
        Ok(old.is_some())
    }
}

impl<T> Reader<T> {
    pub fn next(&self) -> Option<T> {
        let (lock, signal) = &*self.0;
        let slot = lock.lock().ok()?;
        let mut ready = signal.wait_while(slot, |s| s.pending.is_none() && !s.closed).ok()?;
        ready.pending.take()
    }
}

fn close<T>(shared: &Shared<T>) {
    let (lock, signal) = &**shared;
    if let Ok(mut slot) = lock.lock() { slot.closed = true; }
    signal.notify_one();
}

impl<T> Drop for Writer<T> {
    fn drop(&mut self) { close(&self.0); }
}

impl<T> Drop for Reader<T> {
    fn drop(&mut self) { close(&self.0); }
}

pub struct Raw {
    pub id: u32,
    pub frame: CapturedFrame,
    pub read_ms: f64,
    pub captured: Instant,
}

pub struct Encoded {
    pub id: u32,
    pub packet: Vec<u8>,
    pub read_ms: f64,
    pub encode_ms: f64,
    pub captured: Instant,
}

pub fn run_encoder(rx: Reader<Raw>, tx: Writer<Encoded>) -> Result<usize, String> {
    let mut encoder = Encoder::new()?;
    run_encoder_with(rx, tx, |raw| Ok(packet(raw.id, encoder.encode(&raw.frame)?)))
}

pub fn packet(id: u32, bytes: &[u8]) -> Vec<u8> {
    let mut packet = Vec::with_capacity(bytes.len() + 4);
    packet.extend_from_slice(&id.to_le_bytes());
    packet.extend_from_slice(bytes);
    packet
}

pub fn run_encoder_with(rx: Reader<Raw>, tx: Writer<Encoded>,
                        mut encode: impl FnMut(&mut Raw) -> Result<Vec<u8>, String>) -> Result<usize, String> {
    let mut replaced = 0;
    while let Some(mut raw) = rx.next() {
        let start = Instant::now();
        let packet = encode(&mut raw)?;
        replaced += tx.offer(Encoded {
            id: raw.id, packet, read_ms: raw.read_ms, captured: raw.captured,
            encode_ms: start.elapsed().as_secs_f64() * 1000.,
        })? as usize;
    }
    Ok(replaced)
}

#[test]
fn bounded_slot_drains_latest_and_closes() {
    let (tx, rx) = latest();
    assert!(!tx.offer(5).unwrap());
    assert!(tx.offer(6).unwrap());
    drop(tx);
    assert_eq!(rx.next(), Some(6));
    assert_eq!(rx.next(), None);
    let (tx, rx) = latest();
    drop(rx);
    assert!(tx.offer(1).is_err());
}

#[test]
fn full_size_only() {
    let mut encoder = Encoder::new().unwrap();
    let mut frame = crate::capture::synthetic_frame(1920, 1080, 7);
    let packet = encoder.encode(&frame).unwrap();
    assert_eq!(packet.len(), SIZE);
    assert_eq!(packet[0..2], [0xff, 0x10]);
    frame.source_width = 1921;
    assert!(encoder.encode(&frame).is_err());
    frame.source_width = 1920;
    frame.bgra.pop();
    assert!(encoder.encode(&frame).is_err());
}
