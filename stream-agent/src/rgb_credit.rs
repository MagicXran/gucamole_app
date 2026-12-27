//! Single-path independent frames only. Credits are released by Canvas ACK,
//! never by a successful SCTP write. Leave the latest image in watch until then.
use std::time::Duration;

const PAIR_BYTES: usize = 384 * 1024;
const SLOW: Duration = Duration::from_millis(50);
const FAST: Duration = Duration::from_millis(33);

#[derive(Default)]
pub(super) struct Credit {
    recovery: u8,
    outstanding: usize,
    deferred: bool,
}

impl Credit {
    pub(super) fn ready(&self, count: usize) -> bool {
        count == 0 || (count == 1 && self.recovery == 0 && !self.deferred)
    }

    pub(super) fn reserve(&mut self, bytes: usize, oldest: Option<Duration>) -> bool {
        // A large single frame must still get through, including after motion stops.
        if oldest.is_some_and(|age| age >= FAST || self.outstanding + bytes > PAIR_BYTES) {
            self.deferred = true;
            return false;
        }
        self.outstanding += bytes;
        true
    }

    pub(super) fn release(&mut self, bytes: usize, elapsed: Duration) {
        self.outstanding -= bytes;
        self.deferred = false;
        if elapsed >= SLOW {
            self.recovery = 3;
        } else if self.recovery > 0 {
            self.recovery = if elapsed <= FAST { self.recovery - 1 } else { 3 };
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parallel_writes_require_both_age_and_byte_headroom() {
        let mut credit = Credit::default();
        assert!(credit.reserve(PAIR_BYTES - 1, None));
        assert!(credit.reserve(1, Some(Duration::ZERO)));
        credit.release(PAIR_BYTES - 1, FAST);
        assert!(credit.ready(1));
        assert!(!credit.reserve(1, Some(FAST)));
        assert!(!credit.ready(1));
        credit.release(1, FAST);
        assert!(credit.reserve(PAIR_BYTES, None));
    }

    #[test]
    fn slow_ack_needs_three_consecutive_fast_acks_to_reopen() {
        let mut credit = Credit::default();
        for elapsed in [SLOW, FAST, FAST, FAST + Duration::from_millis(1), FAST, FAST] {
            assert!(credit.reserve(100, None));
            credit.release(100, elapsed);
            assert!(!credit.ready(1));
            assert!(credit.ready(0));
        }
        assert!(credit.reserve(100, None));
        credit.release(100, FAST);
        assert!(credit.ready(1));
        assert!(!credit.ready(2));
    }

    #[tokio::test]
    async fn byte_pressure_coalesces_and_preserves_final_unsent_frame() {
        for newer in [false, true] {
            let mut credit = Credit::default();
            let (tx, mut rx) = tokio::sync::watch::channel(0);
            assert!(credit.reserve(PAIR_BYTES, None));
            tx.send(1).unwrap();
            rx.changed().await.unwrap();
            assert!(!credit.reserve(1, Some(Duration::ZERO)));
            rx.mark_changed();
            assert!(!credit.ready(1));
            if newer { tx.send(2).unwrap(); }
            credit.release(PAIR_BYTES, SLOW);
            assert!(credit.ready(0));
            assert!(rx.has_changed().unwrap());
            assert_eq!(*rx.borrow_and_update(), if newer { 2 } else { 1 });
            assert!(credit.reserve(super::super::MAX_BYTES, None));
            assert!(!credit.reserve(1, Some(FAST)));
        }
    }
}
