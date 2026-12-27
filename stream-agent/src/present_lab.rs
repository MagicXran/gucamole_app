//! Isolated, single-window experiment. Producer: scripts/qt_present_lab.py.
//! The producer fills the inactive slot, then tries the mutex to publish.
//! A reader holds the mutex through the copy. No pointers leave this module.
use super::CapturedFrame;
use crate::app_window::{for_process, PhysicalPixels};
use std::ffi::OsString;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use windows::core::HSTRING;
use windows::Win32::Foundation::{HANDLE, WAIT_ABANDONED, WAIT_OBJECT_0, WAIT_TIMEOUT};
use windows::Win32::System::Memory::{
    MapViewOfFile, OpenFileMappingW, UnmapViewOfFile, VirtualQuery, FILE_MAP_READ,
    MEMORY_BASIC_INFORMATION, MEMORY_MAPPED_VIEW_ADDRESS,
};
use windows::Win32::System::SystemInformation::GetTickCount64;
use windows::Win32::System::Threading::{
    OpenEventW, OpenMutexW, ReleaseMutex, WaitForSingleObject, MUTEX_MODIFY_STATE,
    SYNCHRONIZATION_SYNCHRONIZE,
};

const WIDTH: usize = 1920;
const HEIGHT: usize = 1080;
const SIZE: usize = WIDTH * HEIGHT * 4;
const MAX_DYN_WIDTH: usize = 2560;
const MAX_DYN_HEIGHT: usize = 1440;
const DYN_SLOT_SIZE: usize = MAX_DYN_WIDTH * MAX_DYN_HEIGHT * 4;
const HEADER: usize = 64;
const IDLE_MS: u32 = 110;
const POPUP_IDLE_MS: u32 = 33;
const STRICT_HEARTBEAT_MAX_MS: u64 = 1500;
const INTERACTIVE_HEARTBEAT_MAX_MS: u64 = 10_000;

#[repr(C)]
#[derive(Clone, Copy)]
struct Publication {
    magic: [u8; 8],
    pid: u32,
    width: u32,
    height: u32,
    slot: u32,
    hwnd: u64,
    sequence: u64,
    heartbeat_ms: u64,
}

impl Publication {
    fn accepts_layout(&self, require_top_down: bool) -> bool {
        self.magic == *b"PRESENT2" || (!require_top_down && self.magic == *b"PRESENT1")
    }

    fn accepts_layout_with_dynamic(&self, require_top_down: bool, allow_dynamic: bool) -> bool {
        (allow_dynamic && self.magic == *b"PRESENT3") || self.accepts_layout(require_top_down)
    }

    // A heartbeat may repeat the current frame. It cannot change its slot,
    // row order or window. A slow consumer may skip an arbitrary number of frames.
    fn follows(&self, old: &Self) -> bool {
        self.magic == old.magic
            && self.pid == old.pid
            && self.hwnd == old.hwnd
            && (self.sequence > old.sequence
                || (self.sequence == old.sequence && self.slot == old.slot))
    }

    #[cfg(feature = "rgb-temporal")]
    fn is_heartbeat(&self, old: &Self, now: u64) -> bool {
        self.sequence == old.sequence && self.follows(old)
            && self.offset(old.pid, old.hwnd, now).is_some()
    }

    // Only a strict RGB consumer supplies a delivered sequence. An event may
    // be stale, and a timeout may expose a new slot, so never use the wakeup
    // reason to decide whether to copy. Call after offset and follows checks.
    fn copy_if_new(&self, delivered: Option<u64>, src: &[u8], dst: &mut [u8]) -> bool {
        if (self.magic == *b"PRESENT2" || self.magic == *b"PRESENT3")
            && delivered == Some(self.sequence)
        {
            return false;
        }
        let row_bytes = if self.magic == *b"PRESENT3" {
            self.width as usize * 4
        } else {
            WIDTH * 4
        };
        copy_rows(&self.magic, src, dst, row_bytes);
        true
    }

    fn offset(&self, pid: u32, hwnd: u64, now: u64) -> Option<usize> {
        self.offset_with_max_age(pid, hwnd, now, STRICT_HEARTBEAT_MAX_MS)
    }

    fn offset_with_max_age(&self, pid: u32, hwnd: u64, now: u64, max_age_ms: u64) -> Option<usize> {
        if !self.accepts_layout(false)
            || self.pid != pid
            || self.hwnd != hwnd
            || self.width != WIDTH as u32
            || self.height != HEIGHT as u32
            || self.slot > 1
            || self.sequence == 0
            || now.checked_sub(self.heartbeat_ms)? > max_age_ms
        {
            return None;
        }
        Some(HEADER + self.slot as usize * SIZE)
    }

    #[cfg(test)]
    fn offset_dynamic(
        &self,
        pid: u32,
        hwnd: u64,
        now: u64,
        mapped_bytes: usize,
    ) -> Option<(usize, usize, usize)> {
        self.offset_dynamic_with_max_age(pid, hwnd, now, mapped_bytes, STRICT_HEARTBEAT_MAX_MS)
    }

    fn offset_dynamic_with_max_age(
        &self,
        pid: u32,
        hwnd: u64,
        now: u64,
        mapped_bytes: usize,
        max_age_ms: u64,
    ) -> Option<(usize, usize, usize)> {
        if self.magic == *b"PRESENT3" {
            let w = self.width as usize;
            let h = self.height as usize;
            if mapped_bytes < HEADER + 2 * DYN_SLOT_SIZE
                || self.pid != pid
                || self.hwnd != hwnd
                || !(64..=MAX_DYN_WIDTH).contains(&w)
                || !(64..=MAX_DYN_HEIGHT).contains(&h)
                || self.slot > 1
                || self.sequence == 0
                || now.checked_sub(self.heartbeat_ms)? > max_age_ms
            {
                return None;
            }
            return Some((HEADER + self.slot as usize * DYN_SLOT_SIZE, w, h));
        }
        self.offset_with_max_age(pid, hwnd, now, max_age_ms)
            .map(|off| (off, WIDTH, HEIGHT))
    }
}

pub(super) struct Reader {
    mutex: OwnedHandle,
    ready: OwnedHandle,
    view: MEMORY_MAPPED_VIEW_ADDRESS,
    mapped_bytes: usize,
    poisoned: bool,
    require_top_down: bool,
    previous: Option<Publication>,
    had_popups: bool,
    last_clean_sequence: Option<u64>,
    pub(super) lock_timeout: bool,
}

impl Drop for Reader {
    fn drop(&mut self) {
        unsafe {
            let _ = UnmapViewOfFile(self.view);
        }
    }
}

struct Guard(HANDLE);
impl Drop for Guard {
    fn drop(&mut self) {
        unsafe {
            let _ = ReleaseMutex(self.0);
        }
    }
}

impl Reader {
    pub(super) fn supports_dynamic(&self) -> bool {
        self.mapped_bytes >= HEADER + 2 * DYN_SLOT_SIZE
    }

    pub(super) fn clean_sequence(&self) -> Option<u64> {
        self.last_clean_sequence
    }

    #[cfg(feature = "rgb-temporal")]
    pub(super) fn published_window(&self) -> Option<u64> {
        self.previous.map(|meta| meta.hwnd)
    }

    pub(super) fn open(id: OsString) -> Result<Self, String> {
        let id = id.to_str().ok_or("Invalid present ID")?;
        if id.len() != 32 || !id.bytes().all(|c| c.is_ascii_hexdigit()) {
            return Err("Invalid present ID".into());
        }
        let name = format!(r"Local\PortalPresent-{id}");
        unsafe {
            let lock = OpenMutexW(
                SYNCHRONIZATION_SYNCHRONIZE | MUTEX_MODIFY_STATE,
                false,
                &HSTRING::from(format!("{name}-lock")),
            )
            .map_err(|e| format!("Open present lock: {e}"))?;
            let mutex = OwnedHandle::from_raw_handle(lock.0);
            let event = OpenEventW(
                SYNCHRONIZATION_SYNCHRONIZE,
                false,
                &HSTRING::from(format!("{name}-ready")),
            )
            .map_err(|e| format!("Open present event: {e}"))?;
            let ready = OwnedHandle::from_raw_handle(event.0);
            let handle = OpenFileMappingW(FILE_MAP_READ.0, false, &HSTRING::from(name))
                .map_err(|e| format!("Open present surface: {e}"))?;
            let _mapping = OwnedHandle::from_raw_handle(handle.0);
            let view = MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 0);
            if view.Value.is_null() {
                return Err(format!(
                    "Map present surface: {}",
                    windows::core::Error::from_win32()
                ));
            }
            let mut mbi = MEMORY_BASIC_INFORMATION::default();
            let queried = VirtualQuery(
                Some(view.Value),
                &mut mbi,
                std::mem::size_of::<MEMORY_BASIC_INFORMATION>(),
            );
            let mapped_bytes = if queried > 0 { mbi.RegionSize } else { 0 };
            if mapped_bytes < HEADER + 2 * SIZE {
                let _ = UnmapViewOfFile(view);
                return Err("Present surface mapping too small".into());
            }
            tracing::info!(
                mapped_bytes,
                dynamic = mapped_bytes >= HEADER + 2 * DYN_SLOT_SIZE,
                "present-lab: application frame source opened"
            );
            Ok(Self {
                mutex,
                ready,
                view,
                mapped_bytes,
                poisoned: false,
                require_top_down: std::env::var_os("PORTAL_STREAM_REQUIRE_PRESENT_V2").is_some(),
                previous: None,
                had_popups: false,
                last_clean_sequence: None,
                lock_timeout: false,
            })
        }
    }

    pub(super) fn wait(&self) -> Result<bool, String> {
        // A timeout lets the existing encoder handle idle refinement/PLI/IDR
        // and refreshes interactive popups (menus/tooltips/dialogs) cleanly.
        // Do not include source wait in capture cost or in the RTP timestamp.
        self.wait_ms(if self.had_popups { POPUP_IDLE_MS } else { IDLE_MS })
    }

    fn wait_ms(&self, ms: u32) -> Result<bool, String> {
        match unsafe { WaitForSingleObject(HANDLE(self.ready.as_raw_handle()), ms) } {
            WAIT_OBJECT_0 => Ok(true),
            WAIT_TIMEOUT => Ok(false),
            _ => Err("Cannot wait for application frame".into()),
        }
    }

    fn acquire(&mut self, ms: u32) -> Result<Option<Guard>, String> {
        let lock = HANDLE(self.mutex.as_raw_handle());
        match unsafe { WaitForSingleObject(lock, ms) } {
            WAIT_OBJECT_0 => Ok(Some(Guard(lock))),
            WAIT_TIMEOUT => Ok(None),
            WAIT_ABANDONED => {
                self.poisoned = true;
                drop(Guard(lock));
                Err("Abandoned present lock".into())
            }
            _ => Err("Cannot acquire present lock".into()),
        }
    }

    #[cfg(feature = "rgb-temporal")]
    pub(super) fn wait_since(&mut self, delivered: Option<u64>) -> Result<bool, String> {
        let Some(old) = self.previous else { return self.wait() };
        if !self.require_top_down || delivered != Some(old.sequence) {
            return self.wait();
        }
        // A notification is only a hint. Between full idle checks, inspect just
        // the header on a missed wake. Never stall a producer or use this sample
        // as permission to read pixels: read_since validates the window again.
        let started = std::time::Instant::now();
        loop {
            let elapsed = started.elapsed().as_millis();
            if elapsed >= IDLE_MS as u128 { return Ok(false); }
            if self.wait_ms((IDLE_MS - elapsed as u32).min(8))? { return Ok(true); }
            let Some(_held) = self.acquire(0)? else { continue };
            // SAFETY: mapping includes the fixed header and the writer holds
            // the same mutex while changing it. No slot is accessed here.
            let current = unsafe { self.view.Value.cast::<Publication>().read() };
            if !current.is_heartbeat(&old, unsafe { GetTickCount64() }) {
                return Ok(true);
            }
        }
    }

    pub(super) fn read(
        &mut self,
        pid: u32,
        scaled: Option<(usize, Option<usize>)>,
        mut bgra: Vec<u8>,
    ) -> Result<CapturedFrame, String> {
        // Interactive H.264/hybrid capture allows popups (tooltips, menus, dialogs)
        // and composites them on top of the PRESENT2 main window buffer.
        self.read_impl(pid, scaled, &mut bgra, None, true)?
            .map(|(_, image)| image)
            .ok_or_else(|| "Missing forced present snapshot".into())
    }

    pub(super) fn read_since(
        &mut self,
        pid: u32,
        scaled: Option<(usize, Option<usize>)>,
        bgra: &mut Vec<u8>,
        delivered: Option<u64>,
    ) -> Result<Option<(u64, CapturedFrame)>, String> {
        self.read_impl(pid, scaled, bgra, delivered, false)
    }

    fn read_impl(
        &mut self,
        pid: u32,
        scaled: Option<(usize, Option<usize>)>,
        bgra: &mut Vec<u8>,
        delivered: Option<u64>,
        composite_popups: bool,
    ) -> Result<Option<(u64, CapturedFrame)>, String> {
        self.lock_timeout = false;
        let allow_dynamic = composite_popups && self.supports_dynamic();
        if self.poisoned
            || (!composite_popups
                && !allow_dynamic
                && scaled.is_some_and(|(w, h)| w < WIDTH || h.unwrap_or(HEIGHT) != HEIGHT))
        {
            return Err("Present lab needs a live, locked 1080p source".into());
        }
        let _dpi = PhysicalPixels::enter().ok_or("No physical coordinates")?;
        let layout = for_process(pid).ok_or(super::NO_APP_WINDOW)?;
        let layer_count = layout.back_to_front().count();
        let main_rect = if composite_popups {
            let mr = layout
                .back_to_front()
                .find(|(h, _)| *h == layout.main)
                .map(|(_, r)| r)
                .ok_or(super::NO_APP_WINDOW)?;
            let mw = (mr.right - mr.left) as usize;
            let mh = (mr.bottom - mr.top) as usize;
            if allow_dynamic {
                if !(64..=MAX_DYN_WIDTH).contains(&mw) || !(64..=MAX_DYN_HEIGHT).contains(&mh) {
                    return Err("Present window exceeds dynamic bounds".into());
                }
            } else if (mw, mh) != (WIDTH, HEIGHT) {
                return Err("Present lab requires a 1080p main application window".into());
            }
            mr
        } else {
            let r = layout.rect;
            if layer_count != 1
                || (r.right - r.left, r.bottom - r.top) != (WIDTH as i32, HEIGHT as i32)
            {
                return Err("Present lab requires exactly one 1080p application window".into());
            }
            r
        };
        // SAFETY: successful mapping covers both fixed-size slots. The producer
        // cannot reuse the published slot until we release the publication mutex.
        let max_age_ms = if composite_popups {
            INTERACTIVE_HEARTBEAT_MAX_MS
        } else {
            STRICT_HEARTBEAT_MAX_MS
        };
        let (meta, copied, fw, fh) = unsafe {
            let Some(_held) = self.acquire(5)? else {
                self.lock_timeout = true;
                return Err("Present lock unavailable".into());
            };
            let meta = self.view.Value.cast::<Publication>().read();
            if !meta.accepts_layout_with_dynamic(self.require_top_down, allow_dynamic) {
                if !composite_popups {
                    self.poisoned = true;
                }
                return Err("Unexpected present surface layout".into());
            }
            let (offset, fw, fh) = if allow_dynamic {
                meta.offset_dynamic_with_max_age(
                    pid,
                    layout.main.0 as u64,
                    GetTickCount64(),
                    self.mapped_bytes,
                    max_age_ms,
                )
                .ok_or("Invalid or expired present surface")?
            } else {
                let off = meta
                    .offset_with_max_age(pid, layout.main.0 as u64, GetTickCount64(), max_age_ms)
                    .ok_or("Invalid or expired present surface")?;
                (off, WIDTH, HEIGHT)
            };
            if self.previous.as_ref().is_some_and(|old| !meta.follows(old)) {
                if !composite_popups {
                    self.poisoned = true;
                }
                return Err("Present source changed or sequence regressed".into());
            }
            let frame_bytes = fw * fh * 4;
            bgra.resize(frame_bytes, 0);
            let src = std::slice::from_raw_parts(self.view.Value.cast::<u8>().add(offset), frame_bytes);
            (meta, meta.copy_if_new(delivered, src, bgra), fw, fh)
        };
        if composite_popups {
            if !for_process(pid).is_some_and(|cur| cur.main == layout.main) {
                return Err("Present window changed during capture".into());
            }
            let was_popups = self.had_popups;
            self.had_popups = layer_count > 1;
            self.last_clean_sequence = (!was_popups && !self.had_popups).then_some(meta.sequence);
            if copied && layer_count > 1 {
                composite_popups_onto_bgra(pid, &layout, main_rect, bgra, fw, fh);
            } else if was_popups && !self.had_popups {
                // Non-blocking repaint hint when a menu/tooltip closes on non-DWM Server 2019 RDP.
                unsafe {
                    let _ = windows::Win32::Graphics::Gdi::InvalidateRect(layout.main, None, false);
                }
            }
        } else if for_process(pid).as_ref() != Some(&layout) {
            return Err("Present window changed during capture".into());
        }
        self.previous = Some(meta);
        if !copied {
            return Ok(None);
        }
        tracing::trace!(sequence = meta.sequence, width = fw, height = fh, "present-lab snapshot");
        Ok(Some((meta.sequence, CapturedFrame {
            width: fw,
            height: fh,
            source_width: fw,
            source_height: fh,
            bgra: std::mem::take(bgra),
        })))
    }
}

fn blit_bgra_clipped(
    src: &[u8],
    src_w: usize,
    src_h: usize,
    dst: &mut [u8],
    dst_w: usize,
    dst_h: usize,
    offset_x: i32,
    offset_y: i32,
) {
    if src_w == 0 || src_h == 0 || dst_w == 0 || dst_h == 0 {
        return;
    }
    if src.len() < src_w * src_h * 4 || dst.len() < dst_w * dst_h * 4 {
        return;
    }
    let dst_x0 = offset_x.max(0) as usize;
    let dst_y0 = offset_y.max(0) as usize;
    let dst_x1 = (offset_x + src_w as i32).min(dst_w as i32);
    let dst_y1 = (offset_y + src_h as i32).min(dst_h as i32);
    if dst_x1 <= dst_x0 as i32 || dst_y1 <= dst_y0 as i32 {
        return;
    }
    let copy_w = dst_x1 as usize - dst_x0;
    let copy_h = dst_y1 as usize - dst_y0;
    let src_x0 = (dst_x0 as i32 - offset_x) as usize;
    let src_y0 = (dst_y0 as i32 - offset_y) as usize;
    for row in 0..copy_h {
        let s_off = ((src_y0 + row) * src_w + src_x0) * 4;
        let d_off = ((dst_y0 + row) * dst_w + dst_x0) * 4;
        let bytes = copy_w * 4;
        dst[d_off..d_off + bytes].copy_from_slice(&src[s_off..s_off + bytes]);
        for px in dst[d_off..d_off + bytes].chunks_exact_mut(4) {
            px[3] = 255;
        }
    }
}

/// Reject blank/blackened popup captures (including popups with only a 1-2px
/// visible border around a pure-black interior on non-DWM Server 2019 RDP).
fn has_usable_popup_content(bgra: &[u8], width: usize, height: usize) -> bool {
    if width < 4 || height < 4 || bgra.len() < width * height * 4 {
        return false;
    }
    let inset_x = if width >= 8 { 2 } else { 0 };
    let inset_y = if height >= 8 { 2 } else { 0 };
    let x0 = inset_x;
    let x1 = width - inset_x;
    let y0 = inset_y;
    let y1 = height - inset_y;
    let total = (x1 - x0) * (y1 - y0);
    if total == 0 {
        return false;
    }
    let mut non_black = 0usize;
    let threshold = (total + 49) / 50; // >= 2% interior non-black pixels
    for y in y0..y1 {
        let row = y * width;
        for x in x0..x1 {
            let off = (row + x) * 4;
            if bgra[off] > 8 || bgra[off + 1] > 8 || bgra[off + 2] > 8 {
                non_black += 1;
                if non_black >= threshold {
                    return true;
                }
            }
        }
    }
    false
}

fn is_ignored_popup_class(class_name: &str) -> bool {
    // Only ignore Win32 standalone SysShadow overlays; Qt QMenu itself uses
    // Qt5/Qt6QWindowPopupDropShadowSaveBits when CS_DROPSHADOW is enabled.
    class_name.eq_ignore_ascii_case("SysShadow")
}

fn is_capturable_popup(hwnd: windows::Win32::Foundation::HWND) -> bool {
    use windows::Win32::UI::WindowsAndMessaging::{
        GetClassNameW, GetLayeredWindowAttributes, GetWindowLongW, GWL_EXSTYLE,
        LAYERED_WINDOW_ATTRIBUTES_FLAGS, LWA_ALPHA, WS_EX_LAYERED,
    };
    unsafe {
        let ex_style = GetWindowLongW(hwnd, GWL_EXSTYLE) as u32;
        if (ex_style & WS_EX_LAYERED.0) != 0 {
            let mut alpha = 255u8;
            let mut flags = LAYERED_WINDOW_ATTRIBUTES_FLAGS(0);
            if GetLayeredWindowAttributes(hwnd, None, Some(&mut alpha), Some(&mut flags)).is_ok()
                && (flags.0 & LWA_ALPHA.0) != 0
                && alpha < 16
            {
                return false;
            }
        }
        let mut buf = [0u16; 128];
        let len = GetClassNameW(hwnd, &mut buf) as usize;
        if len > 0 {
            let name = String::from_utf16_lossy(&buf[..len]);
            if is_ignored_popup_class(&name) {
                return false;
            }
        }
        true
    }
}

/// Compute a clamped top-left screen coordinate if a popup overflows main_rect
/// (e.g. FreeCAD ViewCube dropdown near the right edge when RDP desktop > 1920px).
fn clamp_popup_origin(
    pr: windows::Win32::Foundation::RECT,
    main_rect: windows::Win32::Foundation::RECT,
) -> Option<(i32, i32)> {
    let rw = pr.right - pr.left;
    let rh = pr.bottom - pr.top;
    let mw = main_rect.right - main_rect.left;
    let mh = main_rect.bottom - main_rect.top;
    if rw <= 0 || rh <= 0 || rw > mw || rh > mh {
        return None;
    }
    let nx = pr.left.min(main_rect.right - rw).max(main_rect.left);
    let ny = pr.top.min(main_rect.bottom - rh).max(main_rect.top);
    (nx != pr.left || ny != pr.top).then_some((nx, ny))
}

fn composite_popups_onto_bgra(
    pid: u32,
    layout: &crate::app_window::AppWindows,
    main_rect: windows::Win32::Foundation::RECT,
    bgra: &mut [u8],
    dst_w: usize,
    dst_h: usize,
) {
    use windows::Win32::Foundation::HWND;
    use windows::Win32::Graphics::Gdi::{
        CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, GdiFlush, PatBlt,
        SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, BLACKNESS, DIB_RGB_COLORS,
    };
    use windows::Win32::Storage::Xps::{PrintWindow, PRINT_WINDOW_FLAGS, PW_CLIENTONLY};
    use windows::Win32::UI::WindowsAndMessaging::{
        SetWindowPos, PW_RENDERFULLCONTENT, SWP_NOACTIVATE, SWP_NOSIZE, SWP_NOZORDER,
    };

    let full_flags = PRINT_WINDOW_FLAGS(PW_CLIENTONLY.0 | PW_RENDERFULLCONTENT);
    for (hwnd, pr) in layout.back_to_front() {
        if hwnd == layout.main || !is_capturable_popup(hwnd) {
            continue;
        }
        let rw = pr.right - pr.left;
        let rh = pr.bottom - pr.top;
        if rw <= 0 || rh <= 0 || rw > 4096 || rh > 4096 {
            continue;
        }
        let (draw_left, draw_top) = if let Some((nx, ny)) = clamp_popup_origin(pr, main_rect) {
            unsafe {
                let _ = SetWindowPos(
                    hwnd,
                    HWND::default(),
                    nx,
                    ny,
                    0,
                    0,
                    SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
                );
            }
            (nx, ny)
        } else {
            (pr.left, pr.top)
        };
        let Ok(dc) = super::WindowDc::acquire(hwnd, pid) else {
            continue;
        };
        unsafe {
            let mem = CreateCompatibleDC(dc.1);
            if mem.is_invalid() {
                continue;
            }
            let info = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: rw,
                    biHeight: -rh,
                    biPlanes: 1,
                    biBitCount: 32,
                    biCompression: BI_RGB.0,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut pixels: *mut std::ffi::c_void = std::ptr::null_mut();
            let Ok(bmp) = CreateDIBSection(
                dc.1,
                &info,
                DIB_RGB_COLORS,
                &mut pixels,
                HANDLE::default(),
                0,
            ) else {
                let _ = DeleteDC(mem);
                continue;
            };
            let prev = SelectObject(mem, bmp);
            if !prev.is_invalid() && !pixels.is_null() {
                let len = rw as usize * rh as usize * 4;
                let src = std::slice::from_raw_parts(pixels.cast::<u8>(), len);
                let mut captured = false;
                // Prefer PW_CLIENTONLY then PW_RENDERFULLCONTENT; never BitBlt stale
                // offscreen/non-DWM DCs which can blit blackened menu shells onto the frame.
                for flags in [PW_CLIENTONLY, full_flags] {
                    let _ = PatBlt(mem, 0, 0, rw, rh, BLACKNESS);
                    if PrintWindow(hwnd, mem, flags).as_bool()
                        && GdiFlush().as_bool()
                        && has_usable_popup_content(src, rw as usize, rh as usize)
                    {
                        captured = true;
                        break;
                    }
                }
                if captured {
                    blit_bgra_clipped(
                        src,
                        rw as usize,
                        rh as usize,
                        bgra,
                        dst_w,
                        dst_h,
                        draw_left - main_rect.left,
                        draw_top - main_rect.top,
                    );
                }
                let _ = SelectObject(mem, prev);
            }
            let _ = DeleteObject(bmp);
            let _ = DeleteDC(mem);
        }
    }
}

// Publication::offset rejects unknown formats before the slot is addressed.
// PRESENT1 is the original GL bottom-up BGRA; PRESENT2 is top-down BGRA.
fn copy_rows(magic: &[u8; 8], src: &[u8], dst: &mut [u8], stride: usize) {
    if magic == b"PRESENT2" || magic == b"PRESENT3" {
        dst.copy_from_slice(src);
        return;
    }
    assert_eq!(magic, b"PRESENT1");
    for (row, out) in src.rchunks_exact(stride).zip(dst.chunks_exact_mut(stride)) {
        out.copy_from_slice(row);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validates_scope_slot_time_and_size_before_reading() {
        assert_eq!(std::mem::size_of::<Publication>(), 48);
        let good = Publication {
            magic: *b"PRESENT1",
            pid: 42,
            width: 1920,
            height: 1080,
            slot: 1,
            hwnd: 123,
            sequence: 1,
            heartbeat_ms: 200,
        };
        assert_eq!(good.offset(42, 123, 201), Some(HEADER + SIZE));
        assert_eq!(good.offset(43, 123, 201), None);
        assert_eq!(good.offset(42, 124, 201), None);
        assert_eq!(good.offset(42, 123, 199), None);
        assert_eq!(good.offset(42, 123, 1701), None);
        let top = Publication {
            magic: *b"PRESENT2",
            ..good
        };
        assert_eq!(top.offset(42, 123, 201), Some(HEADER + SIZE));
        assert_eq!(top.offset(42, 124, 201), None);
        assert_eq!(top.offset(42, 123, 1701), None);
        assert!(top.follows(&top));
        assert!(top.accepts_layout(true));
        assert!(!good.accepts_layout(true));
        assert!(!top.follows(&good));
        assert!(!Publication { slot: 0, ..top }.follows(&top));
        assert!(!Publication { hwnd: 321, ..top }.follows(&top));
        let next = Publication { sequence: 5, ..top };
        assert!(next.follows(&top));
        assert!(!top.follows(&next));
        for bad in [
            Publication {
                magic: *b"PRESENT3",
                ..good
            },
            Publication {
                magic: [0; 8],
                ..good
            },
            Publication { slot: 2, ..good },
            Publication {
                sequence: 0,
                ..good
            },
            Publication {
                height: 720,
                ..good
            },
            Publication {
                width: 1280,
                ..good
            },
        ] {
            assert_eq!(bad.offset(42, 123, 201), None);
        }
    }

    #[test]
    #[cfg(feature = "rgb-temporal")]
    fn only_a_valid_heartbeat_can_defer_full_revalidation() {
        let old = Publication {
            magic: *b"PRESENT2", pid: 42, width: 1920, height: 1080,
            slot: 1, hwnd: 123, sequence: 10, heartbeat_ms: 500,
        };
        let beat = Publication { heartbeat_ms: 800, ..old };
        assert!(beat.is_heartbeat(&old, 800));
        assert!(!beat.is_heartbeat(&old, 799));
        assert!(!beat.is_heartbeat(&old, 2301));
        for changed in [
            Publication { sequence: 11, ..beat },
            Publication { sequence: 9, ..beat },
            Publication { slot: 0, ..beat },
            Publication { hwnd: 124, ..beat },
            Publication { pid: 99, ..beat },
            Publication { magic: *b"PRESENT1", ..beat },
            Publication { width: 720, ..beat },
            Publication { height: 720, ..beat },
        ] {
            assert!(!changed.is_heartbeat(&old, 800));
        }
    }

    #[test]
    fn only_queued_top_down_frames_can_skip_the_copy() {
        let first = Publication {
            magic: *b"PRESENT2", pid: 42, width: 1920, height: 1080,
            slot: 0, hwnd: 123, sequence: 7, heartbeat_ms: 200,
        };
        let mut pixels = [0; 4];
        assert!(first.copy_if_new(None, &[1; 4], &mut pixels));
        let beat = Publication { heartbeat_ms: 220, ..first };
        assert!(beat.follows(&first));
        assert!(!beat.copy_if_new(Some(7), &[2; 4], &mut pixels));
        assert_eq!(pixels, [1; 4]);

        // An event may be coalesced. After a gap the first successful
        // read is deliberately suppressed, so delivery stays at 7.
        let last = Publication { sequence: 10, slot: 1, ..beat };
        assert!(last.follows(&beat));
        assert!(last.copy_if_new(Some(7), &[3; 4], &mut pixels));
        pixels.fill(0);
        assert!(last.copy_if_new(Some(7), &[3; 4], &mut pixels));
        assert_eq!(pixels, [3; 4]);
        assert!(!last.copy_if_new(Some(10), &[4; 4], &mut pixels));
        assert!(last.copy_if_new(None, &[5; 4], &mut pixels));
        assert_eq!(pixels, [5; 4]);
        let bottom = Publication { magic: *b"PRESENT1", ..last };
        let mut row = [0; WIDTH * 4];
        assert!(bottom.copy_if_new(Some(10), &[6; WIDTH * 4], &mut row));
        assert_eq!(row, [6; WIDTH * 4]);
    }

    #[test]
    fn both_layouts_preserve_pixels_and_channels() {
        let mut result = [0; 8];
        copy_rows(b"PRESENT1", &[1, 2, 3, 4, 5, 6, 7, 8], &mut result, 4);
        assert_eq!(result, [5, 6, 7, 8, 1, 2, 3, 4]);
        copy_rows(b"PRESENT2", &[1, 2, 3, 4, 5, 6, 7, 8], &mut result, 4);
        assert_eq!(result, [1, 2, 3, 4, 5, 6, 7, 8]);
    }

    #[test]
    fn blit_bgra_clipped_handles_overlap_and_edges() {
        let mut dst = vec![0u8; 4 * 4 * 4];
        let src = vec![
            10, 20, 30, 0,   40, 50, 60, 0,
            70, 80, 90, 0,   100, 110, 120, 0,
        ];
        // Partially off top-left (-1, -1): only bottom-right src pixel lands at dst (0, 0).
        blit_bgra_clipped(&src, 2, 2, &mut dst, 4, 4, -1, -1);
        assert_eq!(&dst[0..4], &[100, 110, 120, 255]);
        assert_eq!(&dst[4..8], &[0, 0, 0, 0]);
        // Partially off bottom-right (3, 3): only top-left src pixel lands at dst (3, 3).
        blit_bgra_clipped(&src, 2, 2, &mut dst, 4, 4, 3, 3);
        let last = (3 * 4 + 3) * 4;
        assert_eq!(&dst[last..last + 4], &[10, 20, 30, 255]);
        // Fully out of bounds: no-op.
        let before = dst.clone();
        blit_bgra_clipped(&src, 2, 2, &mut dst, 4, 4, 10, 10);
        blit_bgra_clipped(&src, 2, 2, &mut dst, 4, 4, -4, -4);
        assert_eq!(dst, before);
    }

    #[test]
    fn present3_dynamic_dimensions_validate_and_follow() {
        let p720 = Publication {
            magic: *b"PRESENT3",
            pid: 42,
            width: 1280,
            height: 684,
            slot: 1,
            hwnd: 123,
            sequence: 1,
            heartbeat_ms: 200,
        };
        assert!(!p720.accepts_layout(true));
        assert!(p720.accepts_layout_with_dynamic(true, true));
        assert_eq!(p720.offset(42, 123, 201), None);
        assert_eq!(p720.offset_dynamic(42, 123, 201, HEADER + 2 * SIZE), None);
        assert_eq!(
            p720.offset_dynamic(42, 123, 201, HEADER + 2 * DYN_SLOT_SIZE),
            Some((HEADER + DYN_SLOT_SIZE, 1280, 684))
        );
        let p2k = Publication {
            width: 2560,
            height: 1370,
            slot: 0,
            sequence: 2,
            ..p720
        };
        assert!(p2k.follows(&p720));
        assert_eq!(
            p2k.offset_dynamic(42, 123, 201, HEADER + 2 * DYN_SLOT_SIZE),
            Some((HEADER, 2560, 1370))
        );
        let too_big = Publication { width: 3840, ..p2k };
        assert_eq!(too_big.offset_dynamic(42, 123, 201, HEADER + 2 * DYN_SLOT_SIZE), None);
    }

    #[test]
    fn popup_black_filter_and_interactive_heartbeat_behave_safely() {
        // Pure black popup with a 1px gray border must be rejected (no black menu column).
        let (w, h) = (100, 100);
        let mut border_only = vec![0u8; w * h * 4];
        for x in 0..w {
            for y in [0, h - 1] {
                let off = (y * w + x) * 4;
                border_only[off..off + 4].copy_from_slice(&[180, 180, 180, 255]);
            }
        }
        assert!(!has_usable_popup_content(&border_only, w, h));

        // Real Qt menu (light interior) and dark-theme dialog (#282828 interior) both pass.
        let mut real_menu = border_only.clone();
        for y in 2..h - 2 {
            for x in 2..w - 2 {
                let off = (y * w + x) * 4;
                real_menu[off..off + 4].copy_from_slice(&[240, 240, 240, 255]);
            }
        }
        assert!(has_usable_popup_content(&real_menu, w, h));

        let mut dark_dialog = vec![0u8; w * h * 4];
        for y in 2..h - 2 {
            for x in 2..w - 2 {
                let off = (y * w + x) * 4;
                dark_dialog[off..off + 4].copy_from_slice(&[40, 40, 40, 255]);
            }
        }
        assert!(has_usable_popup_content(&dark_dialog, w, h));

        assert!(is_ignored_popup_class("SysShadow"));
        assert!(!is_ignored_popup_class("Qt5QWindowPopupDropShadowSaveBits"));
        assert!(!is_ignored_popup_class("Qt6QWindowPopupDropShadowSaveBits"));
        assert!(!is_ignored_popup_class("Qt6QWindowPopupSaveBits"));

        // Interactive heartbeat tolerates a 4-second BIM workbench load stall, while strict rejects > 1.5s.
        let p = Publication {
            magic: *b"PRESENT2",
            pid: 42,
            width: 1920,
            height: 1080,
            slot: 0,
            hwnd: 123,
            sequence: 10,
            heartbeat_ms: 1000,
        };
        assert_eq!(p.offset(42, 123, 5000), None);
        assert_eq!(
            p.offset_with_max_age(42, 123, 5000, INTERACTIVE_HEARTBEAT_MAX_MS),
            Some(HEADER)
        );
        assert_eq!(
            p.offset_with_max_age(42, 123, 12_000, INTERACTIVE_HEARTBEAT_MAX_MS),
            None
        );

        // Right-edge / bottom-edge popup overflow clamps back inside main_rect.
        let main = windows::Win32::Foundation::RECT { left: 0, top: 0, right: 1920, bottom: 1080 };
        let viewcube_menu = windows::Win32::Foundation::RECT { left: 1895, top: 200, right: 2075, bottom: 420 };
        assert_eq!(clamp_popup_origin(viewcube_menu, main), Some((1740, 200)));
        let inside = windows::Win32::Foundation::RECT { left: 100, top: 24, right: 320, bottom: 400 };
        assert_eq!(clamp_popup_origin(inside, main), None);
    }

    #[test]
    fn bad_mapping_does_not_fall_through_to_gdi() {
        let mut c = super::super::DesktopCapture::new();
        c.present = Some(Reader::open(OsString::from("bad")));
        assert!(
            matches!(c.capture_application(1, 1920, None), Err(e) if e == "Invalid present ID")
        );
    }
}
