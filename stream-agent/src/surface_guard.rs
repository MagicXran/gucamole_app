//! Single-window PRESENT2 only. A handle is an identity check, never an input target.
use crate::app_window::AppWindows;
use std::sync::Mutex;

#[derive(Default)]
enum State {
    #[default]
    Waiting,
    Bound(u64),
    Submitted(u64),
    Closed,
}

#[derive(Default)]
pub struct SurfaceGuard(Mutex<State>);

impl SurfaceGuard {
    pub fn close(&self) {
        if let Ok(mut state) = self.0.lock() {
            *state = State::Closed;
        }
    }

    // Called only after the reader validated both the publication and the
    // unchanged window layout. A late frame or ACK must not undo a close.
    pub fn bind(&self, hwnd: u64) -> bool {
        let Ok(mut state) = self.0.lock() else { return false };
        match *state {
            State::Waiting if hwnd != 0 => *state = State::Bound(hwnd),
            State::Bound(old) | State::Submitted(old) if old == hwnd => {}
            _ => {
                *state = State::Closed;
                return false;
            }
        }
        true
    }

    pub fn submitted(&self) {
        if let Ok(mut state) = self.0.lock() {
            if let State::Bound(hwnd) = *state {
                *state = State::Submitted(hwnd);
            }
        }
    }

    pub fn ready(&self) -> bool {
        self.0.lock().is_ok_and(|state| matches!(*state, State::Submitted(_)))
    }

    pub fn accepts(&self, windows: Option<&AppWindows>) -> bool {
        let identity = windows.and_then(|w| {
            let r = w.rect;
            (w.back_to_front().count() == 1 && (r.right - r.left, r.bottom - r.top) == (1920, 1080))
                .then_some(w.main.0 as u64)
        });
        self.check(identity)
    }

    fn check(&self, identity: Option<u64>) -> bool {
        let Ok(mut state) = self.0.lock() else { return false };
        let State::Submitted(hwnd) = *state else { return false };
        if identity == Some(hwnd) {
            return true;
        }
        *state = State::Closed;
        false
    }
}

#[test]
fn stale_publication_or_ack_cannot_reopen_input() {
    for stale in [None, Some(9)] {
        let gate = SurfaceGuard::default();
        gate.submitted();
        assert!(gate.bind(7));
        assert!(!gate.check(Some(7)));
        gate.submitted();
        assert!(gate.check(Some(7)));
        assert!(!gate.check(stale));
        gate.submitted();
        assert!(!gate.bind(7));
        assert!(!gate.ready());
    }
    let gate = SurfaceGuard::default();
    assert!(gate.bind(7));
    assert!(!gate.bind(8));
    gate.submitted();
    assert!(!gate.ready());
}
