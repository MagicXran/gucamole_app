use std::collections::HashSet;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum InputPacket {
    MouseMove {
        seq: u16,
        x_norm: u16,
        y_norm: u16,
        dx_rel: i8,
        dy_rel: i8,
    },
    MouseButton {
        button: u8,
        is_down: bool,
        modifiers: u8,
    },
    MouseWheel {
        delta_x: i16,
        delta_y: i16,
    },
    KeyScanCode {
        scancode: u16,
        is_down: bool,
        extended: bool,
    },
}

/// 解析前端双 DataChannel 紧凑二进制键鼠帧
pub fn parse_input_packet(bytes: &[u8]) -> Option<InputPacket> {
    let tag = *bytes.first()?;
    match tag {
        0x01 if bytes.len() >= 9 => Some(InputPacket::MouseMove {
            seq: u16::from_le_bytes([bytes[1], bytes[2]]),
            x_norm: u16::from_le_bytes([bytes[3], bytes[4]]),
            y_norm: u16::from_le_bytes([bytes[5], bytes[6]]),
            dx_rel: bytes[7] as i8,
            dy_rel: bytes[8] as i8,
        }),
        0x02 if bytes.len() >= 4 => Some(InputPacket::MouseButton {
            button: bytes[1],
            is_down: bytes[2] != 0,
            modifiers: bytes[3],
        }),
        0x03 if bytes.len() >= 5 => Some(InputPacket::MouseWheel {
            delta_x: i16::from_le_bytes([bytes[1], bytes[2]]),
            delta_y: i16::from_le_bytes([bytes[3], bytes[4]]),
        }),
        0x04 if bytes.len() >= 5 => Some(InputPacket::KeyScanCode {
            scancode: u16::from_le_bytes([bytes[1], bytes[2]]),
            is_down: bytes[3] != 0,
            extended: bytes[4] != 0,
        }),
        _ => None,
    }
}

/// 防卡键状态守卫：跟踪已按下键码，失焦或断线时自动全部释放
#[derive(Default)]
pub struct StuckKeyGuard {
    #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
    pub surface: Option<std::sync::Arc<crate::surface_guard::SurfaceGuard>>,
    pressed: HashSet<(u16, bool)>,
    buttons: HashSet<u8>,
    anchor: Option<InputPacket>,
    latest_move: Option<u16>,
}

impl StuckKeyGuard {
    pub fn dispatch_native(&mut self, reliable: bool, packet: InputPacket) -> bool {
        #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
        if let Some(gate) = self.surface.clone() {
            return self.dispatch(reliable, packet, |pkt, anchor| {
                inject_checked(pkt, anchor, Some(&gate))
            });
        }
        self.dispatch(reliable, packet, inject_input_packet)
    }

    // The ordered channel places one absolute move immediately before each
    // press/wheel and optionally a release. Consume this address only once.
    pub fn dispatch(
        &mut self,
        reliable: bool,
        packet: InputPacket,
        mut send: impl FnMut(&InputPacket, Option<&InputPacket>) -> bool,
    ) -> bool {
        #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
        if let Some(gate) = &self.surface {
            // Release only keys/buttons this session actually pressed. Reject
            // anchors too, so an input queued before the first ACK cannot arm a click.
            let release = match &packet {
                InputPacket::KeyScanCode { scancode, extended, is_down: false } => {
                    if !self.pressed.contains(&(*scancode, *extended)) {
                        self.cancel_anchor();
                        return false;
                    }
                    true
                }
                InputPacket::MouseButton { is_down: false, .. } => true,
                _ => false,
            };
            if !gate.ready() {
                self.cancel_anchor();
                if !release { return false; }
            }
        }
        if let InputPacket::MouseMove { seq, .. } = packet {
            let newer = self.latest_move.map_or(true, |last| {
                (1..=32767).contains(&seq.wrapping_sub(last))
            });
            if newer {
                self.latest_move = Some(seq);
            }
            if reliable {
                self.anchor = Some(packet);
                return true;
            }
            return newer && send(&packet, None);
        }
        if !reliable {
            return false;
        }
        let anchor = self.anchor.take();
        let target = match packet {
            InputPacket::MouseButton { is_down: true, .. } | InputPacket::MouseWheel { .. } => {
                if anchor.is_none() { return false; }
                anchor.as_ref()
            }
            InputPacket::MouseButton { button, is_down: false, .. } => {
                if !self.buttons.contains(&button) { return false; }
                // Release itself is allowed during teardown, but its position
                // must pass the normal live-window checks as a separate move.
                // A failed move must never leave the button down.
                if let Some(endpoint) = &anchor {
                    if !send(endpoint, None) {
                        tracing::debug!("Drag endpoint rejected; releasing held button");
                    }
                }
                None
            }
            _ => None,
        };
        if !send(&packet, target) { return false; }
        match packet {
            InputPacket::KeyScanCode { scancode, is_down, extended } => {
                self.record(scancode, extended, is_down);
            }
            InputPacket::MouseButton { button, is_down, .. } => self.record_button(button, is_down),
            _ => {}
        }
        true
    }

    pub fn cancel_anchor(&mut self) {
        self.anchor = None;
    }

    pub fn record(&mut self, scancode: u16, extended: bool, is_down: bool) {
        if is_down {
            self.pressed.insert((scancode, extended));
        } else {
            self.pressed.remove(&(scancode, extended));
        }
    }

    pub fn record_button(&mut self, button: u8, is_down: bool) {
        if is_down { self.buttons.insert(button); }
        else { self.buttons.remove(&button); }
    }

    pub fn drain_release_packets(&mut self) -> Vec<InputPacket> {
        self.cancel_anchor();
        self.latest_move = None;
        let buttons = self.buttons.drain().map(|button| InputPacket::MouseButton {
            button, is_down: false, modifiers: 0,
        });
        self.pressed
            .drain()
            .map(|(scancode, extended)| InputPacket::KeyScanCode {
                scancode,
                is_down: false,
                extended,
            })
            .chain(buttons)
            .collect()
    }
}

// The browser normalizes a position by the full drawn width, not width - 1.
// Include half a wire unit to undo Math.round at exact pixel boundaries.
// Return the same pixel for hit testing and for the absolute mouse request.
#[cfg(any(windows, test))]
fn mouse_axis(normalized: u16, start: i32, end: i32, screen: i32) -> Option<(i32, u16)> {
    let extent = i64::from(end) - i64::from(start);
    if extent <= 0 || !(1..=65536).contains(&screen) {
        return None;
    }
    let offset = (2 * i64::from(normalized) + 1) * extent / (2 * 65535);
    let mut pixel = i64::from(start) + offset.min(extent - 1);
    // Maximized Win32 apps can report a client rect 1-16 px past SM_CXSCREEN/SM_CYSCREEN
    // (e.g. 1920x1082 on a 1920x1080 desktop). Clamp minor border overhang instead of dropping
    // clicks; callers still strictly verify WindowFromPoint belongs to owned_pids.
    if pixel < 0 && pixel >= -16 {
        pixel = 0;
    } else if pixel >= i64::from(screen) && pixel < i64::from(screen) + 16 {
        pixel = i64::from(screen) - 1;
    }
    // Absolute mouse events use the primary display. Never clamp an unseen
    // application point onto a different window at the edge of that display.
    if !(0..i64::from(screen)).contains(&pixel) {
        return None;
    }
    let screen = i64::from(screen);
    let first = (pixel * 65536 + screen - 1) / screen;
    let last = ((pixel + 1) * 65536 - 1) / screen;
    let center = (first + last) / 2;
    Some((pixel as i32, center as u16))
}

/// 将解码后的键鼠事件通过 Win32 SendInput 注入当前交互桌面
#[cfg(windows)]
pub fn inject_input_packet(pkt: &InputPacket, anchor: Option<&InputPacket>) -> bool {
    inject_checked(pkt, anchor, #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))] None)
}

#[cfg(windows)]
fn inject_checked(
    pkt: &InputPacket, anchor: Option<&InputPacket>,
    #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))] gate: Option<&crate::surface_guard::SurfaceGuard>,
) -> bool {
    // Restrict coordinates and keyboard focus to this worker's application process.
    let is_release = matches!(pkt,
        InputPacket::MouseButton { is_down: false, .. }
        | InputPacket::KeyScanCode { is_down: false, .. });
    let Some(pid) = crate::app_window::target_pid() else { return false; };
    if !is_release {
        let Some(_pixels) = crate::app_window::PhysicalPixels::enter() else { return false; };
        use windows::Win32::Foundation::POINT;
        use windows::Win32::UI::WindowsAndMessaging::{
            GetCursorPos, GetForegroundWindow, GetSystemMetrics, GetWindowThreadProcessId,
            SetForegroundWindow, WindowFromPoint, SM_CXSCREEN, SM_CYSCREEN,
        };
        let layout = crate::app_window::for_process(pid);
        #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
        if gate.is_some_and(|g| !g.accepts(layout.as_ref())) { return false; }
        let Some(windows) = layout else { return false; };
        let rect = windows.rect;
        unsafe {
            let is_mouse_event = matches!(anchor.unwrap_or(pkt), InputPacket::MouseMove { .. });
            let mut foreground_pid = 0;
            GetWindowThreadProcessId(GetForegroundWindow(), Some(&mut foreground_pid));
            if !crate::app_window::is_owned_pid(pid, foreground_pid) {
                let _ = SetForegroundWindow(windows.main);
                GetWindowThreadProcessId(GetForegroundWindow(), Some(&mut foreground_pid));
                // Windows restricts SetForegroundWindow from background helpers. For keyboard
                // packets stay fail-closed; for mouse events we still strictly verify
                // WindowFromPoint hits owned_pids below so clicks natively activate the app.
                if !is_mouse_event && !crate::app_window::is_owned_pid(pid, foreground_pid) {
                    return false;
                }
            }
            // Focus changes can open a dialog. Check again before delivering
            // movement and after an anchored move, before the discrete action.
            #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
            if is_mouse_event
                && gate.is_some_and(|g| !g.accepts(crate::app_window::for_process(pid).as_ref())) {
                return false;
            }
            let hits_application = |pt: POINT| {
                let mut owner = 0;
                windows.contains(pt.x, pt.y)
                    && GetWindowThreadProcessId(WindowFromPoint(pt), Some(&mut owner)) != 0
                    && crate::app_window::is_owned_pid(pid, owner)
            };
            if let InputPacket::MouseMove { x_norm, y_norm, seq, .. } = anchor.unwrap_or(pkt) {
                let Some((x, dx)) = mouse_axis(
                    *x_norm, rect.left, rect.right, GetSystemMetrics(SM_CXSCREEN),
                ) else { return false; };
                let Some((y, dy)) = mouse_axis(
                    *y_norm, rect.top, rect.bottom, GetSystemMetrics(SM_CYSCREEN),
                ) else { return false; };
                if !hits_application(POINT { x, y }) { return false; }
                let movement = InputPacket::MouseMove {
                    seq: *seq, x_norm: dx, y_norm: dy, dx_rel: 0, dy_rel: 0,
                };
                if anchor.is_none() { return send_native(movement); }
                let mut pt = POINT::default();
                if GetCursorPos(&mut pt).is_err() { return false; }
                if (pt.x, pt.y) != (x, y) {
                    if !send_native(movement) || GetCursorPos(&mut pt).is_err()
                        || (pt.x, pt.y) != (x, y) {
                        return false;
                    }
                    if !hits_application(pt)
                        || crate::app_window::for_process(pid).as_ref() != Some(&windows) {
                        return false;
                    }
                }
            } else if !matches!(pkt, InputPacket::KeyScanCode { .. }) {
                return false;
            }
        }
    }
    #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
    if !is_release && gate.is_some_and(|g| !g.accepts(crate::app_window::for_process(pid).as_ref())) {
        return false;
    }
    send_native(pkt.clone())
}

#[cfg(windows)]
fn send_native(packet: InputPacket) -> bool {
    use windows::Win32::UI::Input::KeyboardAndMouse::{
        SendInput, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT, KEYEVENTF_EXTENDEDKEY,
        KEYEVENTF_KEYUP, KEYEVENTF_SCANCODE, MOUSEEVENTF_ABSOLUTE, MOUSEEVENTF_HWHEEL,
        MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP,
        MOUSEEVENTF_MOVE, MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_WHEEL,
        MOUSEINPUT, VIRTUAL_KEY,
    };
    let input = match packet {
        InputPacket::MouseMove { x_norm, y_norm, .. } => INPUT {
            r#type: INPUT_MOUSE,
            Anonymous: INPUT_0 {
                mi: MOUSEINPUT {
                    dx: x_norm as i32,
                    dy: y_norm as i32,
                    mouseData: 0,
                    dwFlags: MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE,
                    time: 0,
                    dwExtraInfo: 0,
                },
            },
        },
        InputPacket::MouseButton { button, is_down, .. } => {
            let flags = match (button, is_down) {
                (1, true) => MOUSEEVENTF_LEFTDOWN,
                (1, false) => MOUSEEVENTF_LEFTUP,
                (2, true) => MOUSEEVENTF_MIDDLEDOWN,
                (2, false) => MOUSEEVENTF_MIDDLEUP,
                (3, true) => MOUSEEVENTF_RIGHTDOWN,
                (3, false) => MOUSEEVENTF_RIGHTUP,
                _ => return false,
            };
            INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dx: 0,
                        dy: 0,
                        mouseData: 0,
                        dwFlags: flags,
                        time: 0,
                        dwExtraInfo: 0,
                    },
                },
            }
        }
        InputPacket::MouseWheel { delta_x, delta_y } => {
            let (flags, data) = if delta_y != 0 {
                (MOUSEEVENTF_WHEEL, (-delta_y as i32).clamp(-600, 600) as u32)
            } else {
                (MOUSEEVENTF_HWHEEL, (delta_x as i32).clamp(-600, 600) as u32)
            };
            INPUT {
                r#type: INPUT_MOUSE,
                Anonymous: INPUT_0 {
                    mi: MOUSEINPUT {
                        dx: 0,
                        dy: 0,
                        mouseData: data,
                        dwFlags: flags,
                        time: 0,
                        dwExtraInfo: 0,
                    },
                },
            }
        }
        InputPacket::KeyScanCode {
            scancode,
            is_down,
            extended,
        } => {
            let mut flags = KEYEVENTF_SCANCODE;
            if !is_down {
                flags |= KEYEVENTF_KEYUP;
            }
            if extended {
                flags |= KEYEVENTF_EXTENDEDKEY;
            }
            INPUT {
                r#type: INPUT_KEYBOARD,
                Anonymous: INPUT_0 {
                    ki: KEYBDINPUT {
                        wVk: VIRTUAL_KEY(0),
                        wScan: scancode,
                        dwFlags: flags,
                        time: 0,
                        dwExtraInfo: 0,
                    },
                },
            }
        }
    };

    unsafe { SendInput(&[input], std::mem::size_of::<INPUT>() as i32) == 1 }
}

#[cfg(not(windows))]
pub fn inject_input_packet(_pkt: &InputPacket, _anchor: Option<&InputPacket>) -> bool { false }

#[cfg(test)]
mod tests {
    use super::*;

    fn motion(seq: u16) -> InputPacket {
        InputPacket::MouseMove { seq, x_norm: seq, y_norm: 480, dx_rel: 0, dy_rel: 0 }
    }

    fn click(is_down: bool) -> InputPacket {
        InputPacket::MouseButton { button: 1, is_down, modifiers: 0 }
    }

    #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
    #[test]
    fn strict_surface_blocks_inflight_actions_but_releases_once() {
        let surface = std::sync::Arc::new(crate::surface_guard::SurfaceGuard::default());
        let mut g = StuckKeyGuard { surface: Some(surface.clone()), ..Default::default() };
        let key = |is_down| InputPacket::KeyScanCode { scancode: 15, is_down, extended: false };
        let reject = |_: &InputPacket, _: Option<&InputPacket>| -> bool { panic!("stale input") };
        assert!(surface.bind(42));
        assert!(!g.dispatch(true, motion(1), reject));
        surface.submitted();
        assert!(!g.dispatch(true, click(true), reject));
        assert!(g.dispatch(true, motion(2), reject));
        assert!(g.dispatch(true, click(true), |_, a| a == Some(&motion(2))));
        assert!(g.dispatch(true, key(true), |_, _| true));
        assert!(g.dispatch(true, motion(3), reject));
        surface.close();
        for packet in [click(true), key(true), InputPacket::MouseWheel { delta_x: 0, delta_y: 1 }] {
            assert!(!g.dispatch(true, packet, reject));
        }
        assert!(!g.dispatch(false, motion(4), reject));
        for packet in [click(false), key(false)] {
            assert!(g.dispatch(true, packet.clone(), |_, a| a.is_none()));
            assert!(!g.dispatch(true, packet, reject));
        }
        assert!(g.drain_release_packets().is_empty());
    }

    #[test]
    fn reliable_anchor_is_single_use_and_not_replaced_by_unordered_motion() {
        let mut guard = StuckKeyGuard::default();
        let wheel = InputPacket::MouseWheel { delta_x: 0, delta_y: 120 };
        assert!(guard.dispatch(true, motion(41), |_, _| panic!("extra hover")));
        assert!(!guard.dispatch(false, motion(40), |_, _| panic!("late move")));
        assert!(guard.dispatch(false, motion(42), |_, a| a.is_none()));
        assert!(guard.dispatch(true, wheel.clone(), |_, a| a == Some(&motion(41))));
        assert!(!guard.dispatch(true, wheel, |_, _| panic!("reused anchor")));
        assert!(!guard.dispatch(false, click(true), |_, _| panic!("wrong channel")));
        assert!(!guard.dispatch(true, click(true), |_, _| panic!("missing anchor")));
    }

    #[test]
    #[cfg(all(windows, feature = "present-lab", feature = "rgb-temporal"))]
    fn closed_surface_discards_queued_endpoint_but_releases_button() {
        let surface = std::sync::Arc::new(crate::surface_guard::SurfaceGuard::default());
        let mut g = StuckKeyGuard { surface: Some(surface.clone()), ..Default::default() };
        assert!(surface.bind(42));
        surface.submitted();
        g.record_button(1, true);
        assert!(g.dispatch(true, motion(9), |_, _| unreachable!()));
        surface.close();
        assert!(g.dispatch(true, click(false), |p, a| {
            assert_eq!(p, &click(false));
            a.is_none()
        }));
        assert!(g.drain_release_packets().is_empty());
    }

    #[test]
    fn reliable_drag_endpoint_survives_lost_motion_and_late_packets() {
        let mut g = StuckKeyGuard::default();
        assert!(g.dispatch(true, motion(65534), |_, _| unreachable!()));
        assert!(g.dispatch(true, click(true), |_, a| a == Some(&motion(65534))));
        // The last unordered move (65535) has not arrived at release time.
        assert!(g.dispatch(true, motion(0), |_, _| unreachable!()));
        let mut events = Vec::new();
        assert!(g.dispatch(true, click(false), |p, a| {
            assert!(a.is_none());
            events.push(p.clone());
            true
        }));
        assert_eq!(events, vec![motion(0), click(false)]);
        assert!(!g.dispatch(false, motion(65535), |_, _| panic!("late move")));
        assert!(!g.dispatch(true, click(false), |_, _| panic!("duplicate release")));
        assert!(!g.dispatch(true, click(true), |_, _| panic!("reused endpoint")));
    }

    #[test]
    fn rejected_endpoint_still_releases_only_a_held_button() {
        let mut g = StuckKeyGuard::default();
        assert!(g.dispatch(true, motion(1), |_, _| unreachable!()));
        assert!(!g.dispatch(true, click(false), |_, _| panic!("unmatched endpoint")));
        g.record_button(1, true);
        assert!(g.dispatch(true, motion(2), |_, _| unreachable!()));
        let mut attempts = Vec::new();
        assert!(g.dispatch(true, click(false), |p, _| {
            attempts.push(p.clone());
            *p == click(false)
        }));
        assert_eq!(attempts, vec![motion(2), click(false)]);
        assert!(g.drain_release_packets().is_empty());
    }

    #[test]
    fn failed_position_never_arms_a_release_and_disconnect_clears_anchor() {
        let mut guard = StuckKeyGuard::default();
        guard.dispatch(true, motion(9), |_, _| unreachable!());
        assert!(!guard.dispatch(true, click(true), |_, _| false));
        assert!(!guard.dispatch(true, click(false), |_, _| panic!("unmatched release")));
        assert!(guard.drain_release_packets().is_empty());
        guard.dispatch(true, motion(10), |_, _| unreachable!());
        assert!(guard.dispatch(true, click(true), |_, a| a == Some(&motion(10))));
        guard.dispatch(true, motion(11), |_, _| unreachable!());
        assert_eq!(guard.drain_release_packets(), vec![click(false)]);
        assert!(!guard.dispatch(true, click(true), |_, _| panic!("stale anchor")));
    }

    #[test]
    fn wrap_and_duplicate_moves_do_not_break_an_ordered_click() {
        let mut guard = StuckKeyGuard::default();
        assert!(guard.dispatch(false, motion(65535), |_, _| true));
        assert!(guard.dispatch(false, motion(0), |_, _| true));
        assert!(!guard.dispatch(false, motion(0), |_, _| panic!("duplicate")));
        assert!(!guard.dispatch(false, motion(65534), |_, _| panic!("late")));
        assert!(guard.dispatch(true, motion(1), |_, _| unreachable!()));
        assert!(guard.dispatch(true, click(true), |_, a| a == Some(&motion(1))));
        assert!(guard.dispatch(true, click(false), |_, a| a.is_none()));
        assert!(guard.drain_release_packets().is_empty());
    }

    #[test]
    fn browser_pixel_boundaries_round_trip_without_left_or_top_drift() {
        for (extent, start, screen) in [
            (1920, 0, 1920), (1080, 0, 1080), (1920, 47, 2560), (1080, 85, 1440),
            (1654, 266, 1920), (846, 148, 1080), (1, 0, 1), (3840, 0, 3840),
            (1920, 34000, 36500), (1920, 63616, 65536),
        ] {
            for x in 0..extent {
                let wire = (f64::from(x) / f64::from(extent) * 65535.0).round() as u16;
                let (pixel, absolute) = mouse_axis(wire, start, start + extent, screen).unwrap();
                assert_eq!(pixel, start + x);
                assert_eq!(i64::from(absolute) * i64::from(screen) / 65536, i64::from(pixel));
            }
            assert_eq!(mouse_axis(65535, start, start + extent, screen).unwrap().0, start + extent - 1);
        }
    }

    #[test]
    fn absolute_mouse_rejects_unrepresentable_points_instead_of_retargeting() {
        assert_eq!(mouse_axis(0, -80, 1840, 1920), None);
        assert_eq!(mouse_axis(65535, 40, 1960, 1920), None);
        assert_eq!(mouse_axis(32768, 1, 1, 1920), None);
        assert_eq!(mouse_axis(32768, 0, 1920, 0), None);
        assert_eq!(mouse_axis(32768, 0, 1920, 65537), None);
        assert_eq!(mouse_axis(32768, -80, 1840, 1920).unwrap().0, 880);
        // Maximized window border overhang (e.g. 1082px on 1080px screen) clamps safely.
        assert_eq!(mouse_axis(65535, 0, 1082, 1080).unwrap().0, 1079);
        assert_eq!(mouse_axis(0, -2, 1080, 1080).unwrap().0, 0);
    }

    #[test]
    fn test_parse_mouse_move_and_key_scancode() {
        let mv = [0x01, 0x05, 0x00, 0x00, 0x80, 0xff, 0x7f, 0xfe, 0x03];
        assert_eq!(
            parse_input_packet(&mv),
            Some(InputPacket::MouseMove {
                seq: 5,
                x_norm: 0x8000,
                y_norm: 0x7fff,
                dx_rel: -2,
                dy_rel: 3,
            })
        );

        let key = [0x04, 0x1E, 0x00, 0x01, 0x00];
        assert_eq!(
            parse_input_packet(&key),
            Some(InputPacket::KeyScanCode {
                scancode: 0x1E,
                is_down: true,
                extended: false,
            })
        );
    }

    #[test]
    fn test_mouse_button_release_on_disconnect() {
        let mut guard = StuckKeyGuard::default();
        guard.record_button(1, true);
        guard.record_button(3, true);
        guard.record_button(3, false);
        assert_eq!(guard.drain_release_packets(), vec![InputPacket::MouseButton {
            button: 1, is_down: false, modifiers: 0,
        }]);
        assert!(guard.drain_release_packets().is_empty());
    }

    #[test]
    fn test_stuck_key_guard() {
        let mut guard = StuckKeyGuard::default();
        guard.record(0x2A, false, true);
        guard.record(0x1D, false, true);
        guard.record(0x2A, false, false);
        let released = guard.drain_release_packets();
        assert_eq!(released.len(), 1);
        assert_eq!(
            released[0],
            InputPacket::KeyScanCode {
                scancode: 0x1D,
                is_down: false,
                extended: false,
            }
        );
    }
}
