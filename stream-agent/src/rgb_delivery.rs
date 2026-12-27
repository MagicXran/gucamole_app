//! Mask v2 splits packet receipt from Canvas submission. Neither is a display timestamp.
use super::MASK_READY;
use std::collections::VecDeque;
use std::time::{Duration, Instant};

const READY_V2: u32 = u32::from_le_bytes(*b"MSK2");
const READY_V3: u32 = u32::from_le_bytes(*b"MSK3");

#[derive(Debug, PartialEq)]
pub(super) enum Feedback {
    Ack(u32),
    Receipt(u32),
}

impl Feedback {
    pub(super) fn parse(data: &[u8], text: bool, receipts: bool) -> Result<Self, &'static str> {
        if text || !(data.len() == 4 || (receipts && data.len() == 8 && &data[4..] == b"RCV2")) {
            return Err("Invalid RGB feedback message");
        }
        let id = u32::from_le_bytes(data[..4].try_into().unwrap());
        Ok(if data.len() == 4 {
            Self::Ack(id)
        } else {
            Self::Receipt(id)
        })
    }

    pub(super) fn handshake(self, receipts: bool, confirmed: bool) -> Result<u32, &'static str> {
        match (receipts, confirmed, self) {
            (true, true, Self::Ack(READY_V3)) | (true, false, Self::Ack(READY_V2)) => Ok(MASK_READY),
            (false, false, Self::Ack(id)) if !matches!(id, READY_V2 | READY_V3) => Ok(id),
            _ => Err("Unexpected RGB decoder handshake"),
        }
    }
}

enum Permit {
    Timely { at: Instant, paired: bool },
    LatePair(Instant),
}

// Receipts correspond to the prefix of the pending queue at the browser.
// V2 has three browser buffers. Normally wait for a receipt before using
// the third. A recent, timely Canvas ACK may permit one early send instead.
// Neither path can exceed three pending Canvas submissions.
// A receipt never pops a frame, resets its timeout, or confirms its reference.
pub(super) struct Window {
    split: bool,
    receipts: VecDeque<Instant>,
    permit: Option<Permit>,
}

impl Window {
    pub(super) fn new(split: bool) -> Self {
        Self { split, receipts: VecDeque::with_capacity(if split { 3 } else { 0 }), permit: None }
    }

    pub(super) fn received(&self) -> usize {
        self.receipts.len()
    }

    pub(super) fn ready(&self, pending: usize) -> bool {
        pending < 2 || (self.split && pending == 2 && (!self.receipts.is_empty() || self.permit.is_some()))
    }

    pub(super) fn record_submission(&mut self, at: Instant, age: Duration, receipt: Option<Instant>) {
        // A late ACK may include return-path delay. The arrival gap is only a
        // pressure hint; it is neither browser decode time nor display latency.
        let paired = receipt.and_then(|r| at.checked_duration_since(r))
            .is_some_and(|gap| gap <= Duration::from_millis(8));
        self.permit = if !self.split {
            None
        } else if age <= Duration::from_millis(40) {
            Some(Permit::Timely { at, paired })
        } else if age <= Duration::from_millis(56) && paired {
            Some(Permit::LatePair(at))
        } else {
            None
        };
    }

    pub(super) fn needs_permit(&self, pending: usize) -> bool {
        self.split && pending == 2 && self.receipts.is_empty()
    }

    // Check pressure when a new image is available, not when entering select.
    // Spending the permit on refusal prevents a busy loop on the same update.
    pub(super) fn take_permit(&mut self, now: Instant, oldest: Duration, bytes: usize, buffered: usize) -> bool {
        // Do not carry a fast ACK across idle periods or a backed-up transport.
        // Two full-resolution packets can reach 80 KiB each. Only extend the
        // byte budget for fresh paired feedback and an empty transport queue.
        let clear_pair = |at| now.duration_since(at) <= Duration::from_millis(16)
            && bytes <= 160 * 1024 && buffered == 0;
        match self.permit.take() {
            Some(Permit::Timely { at, paired }) => oldest <= Duration::from_millis(32)
                && ((now.duration_since(at) <= Duration::from_millis(50)
                    && bytes <= 128 * 1024 && buffered <= 32 * 1024)
                    || (paired && clear_pair(at))),
            Some(Permit::LatePair(at)) => oldest <= Duration::from_millis(45) && clear_pair(at),
            None => false,
        }
    }

    pub(super) fn receive(&mut self, id: u32, expected: u32, at: Instant) -> Result<(), &'static str> {
        if !self.split || id != expected || self.receipts.len() >= 3 {
            return Err("Unexpected or unordered RGB receipt");
        }
        self.receipts.push_back(at);
        Ok(())
    }

    pub(super) fn submitted(&mut self) -> Result<Option<Instant>, &'static str> {
        if !self.split { return Ok(None); }
        self.receipts.pop_front().map(Some).ok_or("Canvas ACK before RGB receipt")
    }
}

#[test]
fn receipt_handshake_cannot_downgrade_or_confirm_a_picture() {
    use Feedback::*;
    assert_eq!(Ack(READY_V2).handshake(true, false), Ok(MASK_READY));
    assert_eq!(Ack(READY_V3).handshake(true, true), Ok(MASK_READY));
    for ready in [READY_V2, READY_V3] {
        assert!(Ack(ready).handshake(false, false).is_err());
        assert!(Ack(ready).handshake(false, true).is_err());
        assert!(Ack(ready).handshake(true, ready == READY_V2).is_err());
        assert!(Receipt(ready).handshake(true, ready == READY_V3).is_err());
    }
    assert!(Ack(MASK_READY).handshake(true, false).is_err());
    let data = b"\x07\0\0\0RCV2";
    assert_eq!(Feedback::parse(data, false, true), Ok(Receipt(7)));
    assert_eq!(Feedback::parse(&data[..4], false, true), Ok(Ack(7)));
    assert!(Feedback::parse(data, true, true).is_err());
    assert!(Feedback::parse(data, false, false).is_err());
    assert!(Feedback::parse(&data[..7], false, true).is_err());
    assert!(Feedback::parse(b"\x07\0\0\0RCV1", false, true).is_err());
}

#[test]
fn slow_canvas_is_bounded_even_with_instant_receipts() {
    let mut w = Window::new(true);
    assert!(!w.ready(2));
    assert!(w.submitted().is_err());
    assert!(w.receive(4, 1, Instant::now()).is_err());
    w.receive(1, 1, Instant::now()).unwrap();
    assert!(w.ready(2));
    assert!(w.receive(1, 4, Instant::now()).is_err());
    w.receive(4, 4, Instant::now()).unwrap();
    w.receive(7, 7, Instant::now()).unwrap();
    assert!(!w.ready(3));
    w.submitted().unwrap();
    assert_eq!(w.received(), 2);
    assert!(w.ready(2));
    w.submitted().unwrap();
    w.submitted().unwrap();
    assert_eq!(w.received(), 0);
    assert!(w.submitted().is_err());
    let mut old = Window::new(false);
    assert!(old.receive(1, 1, Instant::now()).is_err());
    assert!(!old.ready(2));
    old.submitted().unwrap();
    assert!(old.ready(1));
}

#[test]
fn timely_canvas_may_use_only_the_existing_third_buffer() {
    let mut w = Window::new(true);
    let now = Instant::now();
    assert!(!w.ready(2));
    w.record_submission(now, Duration::from_millis(35), None);
    assert!(w.ready(2) && w.needs_permit(2));
    assert!(w.take_permit(now, Duration::from_millis(23), 40000, 0));
    assert!(!w.ready(3));
    assert!(!w.ready(2));
    assert!(!w.take_permit(now, Duration::ZERO, 0, 0));
    assert!(w.submitted().is_err());
    w.receive(1, 1, Instant::now()).unwrap();
    assert!(w.ready(2) && !w.needs_permit(2));
    assert!(!w.ready(3));
    let mut old = Window::new(false);
    old.record_submission(now, Duration::ZERO, None);
    assert!(!old.ready(2));
}

#[test]
fn delayed_feedback_uses_only_the_matching_receipt_once() {
    let start = Instant::now();
    let at = |ms| start + Duration::from_millis(ms);
    let mut w = Window::new(true);
    w.receive(12, 12, at(41)).unwrap();
    w.receive(17, 17, at(49)).unwrap();
    let first = w.submitted().unwrap();
    assert_eq!(first, Some(at(41)));
    w.record_submission(at(50), Duration::from_millis(50), first);
    assert!(!w.take_permit(at(50), Duration::ZERO, 0, 0));
    let second = w.submitted().unwrap();
    assert_eq!(second, Some(at(49)));
    w.record_submission(at(57), Duration::from_millis(56), second);
    assert!(w.ready(2) && w.needs_permit(2) && !w.ready(3));
    assert!(w.take_permit(at(73), Duration::from_millis(45), 96 * 1024, 0));
    assert!(!w.ready(2));
    assert!(w.submitted().is_err());
}

#[test]
fn delayed_feedback_does_not_extend_credit_under_pressure() {
    let start = Instant::now();
    let at = |ms| start + Duration::from_millis(ms);
    for (ack, receipt, elapsed, oldest, bytes, buffered) in [
        (57, 55, 0, 0, 0, 0), (50, 51, 0, 0, 0, 0), (50, 41, 0, 0, 0, 0),
        (50, 48, 17, 0, 0, 0), (50, 48, 0, 46, 0, 0),
        (50, 48, 0, 0, 160 * 1024 + 1, 0), (50, 48, 0, 0, 0, 1),
    ] {
        let mut w = Window::new(true);
        w.record_submission(at(ack), Duration::from_millis(ack), Some(at(receipt)));
        assert!(!w.take_permit(at(ack + elapsed), Duration::from_millis(oldest), bytes, buffered));
        assert!(!w.ready(2) && w.ready(1));
    }
}

#[test]
fn larger_pairs_need_fresh_matched_feedback_and_an_empty_channel() {
    let start = Instant::now();
    let at = |ms| start + Duration::from_millis(ms);
    for ack in [35, 40, 41, 55] {
        let mut w = Window::new(true);
        for (gap, elapsed, bytes, buffered, allowed) in [
            (8, 16, 160 * 1024, 0, true),
            (9, 0, 140 * 1024, 0, false),
            (1, 17, 140 * 1024, 0, false),
            (1, 0, 160 * 1024 + 1, 0, false),
            (1, 0, 140 * 1024, 1, false),
        ] {
            w.record_submission(at(ack), Duration::from_millis(ack), Some(at(ack - gap)));
            assert_eq!(w.take_permit(at(ack + elapsed), Duration::from_millis(30), bytes, buffered), allowed);
            assert!(!w.ready(2));
        }
    }
}

#[test]
fn pressure_waits_for_feedback_instead_of_retrying() {
    let mut w = Window::new(true);
    let now = Instant::now();
    w.record_submission(now, Duration::ZERO, None);
    assert!(!w.take_permit(now + Duration::from_millis(51), Duration::ZERO, 0, 0));
    for (ack, age, bytes, buffered) in [
        (41, 20, 0, 0),
        (30, 33, 0, 0),
        (30, 20, 131073, 0),
        (30, 20, 0, 32769),
    ] {
        w.record_submission(now, Duration::from_millis(ack), None);
        assert!(!w.take_permit(now, Duration::from_millis(age), bytes, buffered));
        assert!(!w.ready(2));
        assert!(w.ready(1));
    }
}
