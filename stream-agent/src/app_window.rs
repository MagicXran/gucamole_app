//! Resolve focus and capture geometry together. Never cache handles across frames.
#![cfg(windows)]
use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};
use windows::Win32::Foundation::{BOOL, HWND, LPARAM, POINT, RECT};
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_CLOAKED};
use windows::Win32::Graphics::Gdi::ClientToScreen;
use windows::Win32::UI::HiDpi::{
    SetThreadDpiAwarenessContext, DPI_AWARENESS_CONTEXT, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2,
};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumWindows, GetClientRect, GetSystemMetrics, GetWindowLongW, GetWindowRect,
    GetWindowThreadProcessId, IsIconic, IsWindowVisible, IsZoomed, SetWindowPos, ShowWindow,
    ShowWindowAsync, GWL_STYLE, SM_CXSCREEN, SM_CYSCREEN, SWP_NOACTIVATE, SWP_NOZORDER,
    SWP_SHOWWINDOW, SW_MAXIMIZE, SW_RESTORE, WS_MAXIMIZEBOX, WS_THICKFRAME,
};

// Keep capture and input in physical pixels, restoring the caller's context on return.
pub struct PhysicalPixels(DPI_AWARENESS_CONTEXT);

impl PhysicalPixels {
    pub fn enter() -> Option<Self> {
        let old = unsafe { SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) };
        if old.0.is_null() { None } else { Some(Self(old)) }
    }
}

impl Drop for PhysicalPixels {
    fn drop(&mut self) {
        unsafe { let _ = SetThreadDpiAwarenessContext(self.0); }
    }
}

#[derive(Default)]
pub struct AppWindows {
    pub main: HWND,
    pub rect: RECT,
    // EnumWindows yields front to back. Never fill gaps from the desktop DC.
    layers: Vec<(HWND, RECT)>,
    occluded_by_foreign: Vec<(HWND, bool)>,
    largest: i64,
}

impl PartialEq for AppWindows {
    fn eq(&self, other: &Self) -> bool {
        self.main == other.main && self.rect == other.rect && self.layers == other.layers
    }
}

impl AppWindows {
    #[cfg(test)]
    fn include(&mut self, window: HWND, rect: RECT) {
        self.include_with_occlusion(window, rect, false);
    }

    fn include_with_occlusion(&mut self, window: HWND, rect: RECT, occluded: bool) {
        let area = i64::from(rect.right - rect.left) * i64::from(rect.bottom - rect.top);
        if self.largest == 0 {
            self.rect = rect;
        } else {
            self.rect.left = self.rect.left.min(rect.left);
            self.rect.top = self.rect.top.min(rect.top);
            self.rect.right = self.rect.right.max(rect.right);
            self.rect.bottom = self.rect.bottom.max(rect.bottom);
        }
        if area > self.largest {
            self.main = window;
            self.largest = area;
        }
        self.layers.push((window, rect));
        self.occluded_by_foreign.push((window, occluded));
    }

    pub fn is_occluded_by_foreign(&self, window: HWND) -> bool {
        self.occluded_by_foreign
            .iter()
            .find(|(h, _)| *h == window)
            .map(|(_, occ)| *occ)
            .unwrap_or(true)
    }

    pub fn occluded_count(&self) -> usize {
        self.occluded_by_foreign.iter().filter(|(_, occ)| *occ).count()
    }

    pub fn back_to_front(&self) -> impl Iterator<Item = (HWND, RECT)> + '_ {
        self.layers.iter().rev().copied()
    }

    pub fn contains(&self, x: i32, y: i32) -> bool {
        self.layers.iter().any(|(_, r)| {
            r.left <= x && x < r.right && r.top <= y && y < r.bottom
        })
    }
}

pub fn target_pid() -> Option<u32> {
    std::env::var("PORTAL_STREAM_TARGET_PID").ok()?.parse().ok().filter(|pid| *pid != 0)
}

pub fn include_children() -> bool {
    std::env::var("PORTAL_STREAM_INCLUDE_CHILDREN").as_deref() == Ok("1")
}

/// Pure BFS over (pid, parent_pid) pairs: collects all `roots` and their strict descendants only.
pub fn collect_descendants_from_roots(roots: &[u32], edges: &[(u32, u32)]) -> HashSet<u32> {
    let mut children: HashMap<u32, Vec<u32>> = HashMap::new();
    for &(pid, parent) in edges {
        if pid != 0 && parent != 0 && pid != parent {
            children.entry(parent).or_default().push(pid);
        }
    }
    let mut owned = HashSet::new();
    let mut stack = Vec::new();
    for &root in roots {
        if root != 0 && owned.insert(root) {
            stack.push(root);
        }
    }
    while let Some(cur) = stack.pop() {
        if let Some(list) = children.get(&cur) {
            for &child in list {
                if owned.insert(child) {
                    stack.push(child);
                }
            }
        }
    }
    owned
}

/// Pure BFS over (pid, parent_pid) pairs: collects `root` and strict descendants only.
#[cfg(test)]
pub fn collect_descendants(root: u32, edges: &[(u32, u32)]) -> HashSet<u32> {
    collect_descendants_from_roots(&[root], edges)
}

#[cfg(windows)]
const OWNED_PIDS_TTL: Duration = Duration::from_millis(250);

#[cfg(windows)]
struct OwnedPidCache {
    root_pid: u32,
    root_session: u32,
    refreshed_at: Instant,
    /// Maps verified owned PID -> FILETIME creation time (guards against PID reuse).
    tracked: HashMap<u32, u64>,
    cached_set: HashSet<u32>,
}

#[cfg(windows)]
fn owned_pid_cache() -> &'static Mutex<Option<OwnedPidCache>> {
    static CACHE: OnceLock<Mutex<Option<OwnedPidCache>>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(None))
}

#[cfg(windows)]
fn process_creation_time(pid: u32) -> Option<u64> {
    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    #[repr(C)]
    #[derive(Default, Copy, Clone)]
    struct FileTime {
        low: u32,
        high: u32,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> isize;
        fn GetProcessTimes(
            handle: isize,
            creation: *mut FileTime,
            exit: *mut FileTime,
            kernel: *mut FileTime,
            user: *mut FileTime,
        ) -> i32;
        fn GetExitCodeProcess(handle: isize, code: *mut u32) -> i32;
        fn CloseHandle(handle: isize) -> i32;
    }
    const STILL_ACTIVE: u32 = 259;
    unsafe {
        let h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
        if h == 0 {
            return None;
        }
        let mut exit_code: u32 = 0;
        let alive = GetExitCodeProcess(h, &mut exit_code) != 0 && exit_code == STILL_ACTIVE;
        let mut ct = FileTime::default();
        let mut et = FileTime::default();
        let mut kt = FileTime::default();
        let mut ut = FileTime::default();
        let ok = alive && GetProcessTimes(h, &mut ct, &mut et, &mut kt, &mut ut) != 0;
        let _ = CloseHandle(h);
        ok.then_some(((ct.high as u64) << 32) | ct.low as u64)
    }
}

#[cfg(windows)]
fn job_owned_pids_slot() -> &'static Mutex<Option<HashSet<u32>>> {
    static SLOT: OnceLock<Mutex<Option<HashSet<u32>>>> = OnceLock::new();
    SLOT.get_or_init(|| Mutex::new(None))
}

#[cfg(windows)]
pub fn set_job_owned_pids(pids: HashSet<u32>) {
    if let Ok(mut guard) = job_owned_pids_slot().lock() {
        *guard = Some(pids);
    }
}

#[cfg(windows)]
pub fn parse_job_owned_pids(line: &str) -> Option<HashSet<u32>> {
    let rest = line.strip_prefix("owned_pids:")?;
    let mut set = HashSet::new();
    for tok in rest.split(',') {
        let t = tok.trim();
        if t.is_empty() {
            continue;
        }
        let pid: u32 = t.parse().ok()?;
        if pid != 0 {
            set.insert(pid);
        }
    }
    Some(set)
}

#[cfg(windows)]
pub fn owned_pids(root_pid: u32) -> HashSet<u32> {
    if include_children() {
        if let Ok(guard) = job_owned_pids_slot().lock() {
            if let Some(job_pids) = guard.as_ref() {
                return job_pids.clone();
            }
        }
    }
    owned_pids_impl(root_pid, false)
}

#[cfg(windows)]
pub fn owned_pids_fresh(root_pid: u32) -> HashSet<u32> {
    if include_children() {
        if let Ok(guard) = job_owned_pids_slot().lock() {
            if let Some(job_pids) = guard.as_ref() {
                return job_pids.clone();
            }
        }
    }
    owned_pids_impl(root_pid, true)
}

#[cfg(windows)]
fn owned_pids_impl(root_pid: u32, force_refresh: bool) -> HashSet<u32> {
    let mut single = HashSet::new();
    if root_pid == 0 {
        return single;
    }
    single.insert(root_pid);
    if !include_children() {
        return single;
    }
    if !force_refresh {
        if let Ok(guard) = owned_pid_cache().lock() {
            if let Some(cache) = guard.as_ref() {
                if cache.root_pid == root_pid && cache.refreshed_at.elapsed() < OWNED_PIDS_TTL {
                    return cache.cached_set.clone();
                }
            }
        }
    }
    const TH32CS_SNAPPROCESS: u32 = 0x0000_0002;
    const INVALID_HANDLE: isize = -1;
    #[repr(C)]
    #[allow(non_snake_case)]
    struct ProcessEntry32W {
        dwSize: u32,
        cntUsage: u32,
        th32ProcessID: u32,
        th32DefaultHeapID: usize,
        th32ModuleID: u32,
        cntThreads: u32,
        th32ParentProcessID: u32,
        pcPriClassBase: i32,
        dwFlags: u32,
        szExeFile: [u16; 260],
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateToolhelp32Snapshot(dwFlags: u32, th32ProcessID: u32) -> isize;
        fn Process32FirstW(hSnapshot: isize, lppe: *mut ProcessEntry32W) -> i32;
        fn Process32NextW(hSnapshot: isize, lppe: *mut ProcessEntry32W) -> i32;
        fn CloseHandle(hObject: isize) -> i32;
        fn ProcessIdToSessionId(dwProcessId: u32, pSessionId: *mut u32) -> i32;
    }
    unsafe {
        let mut prev_tracked: HashMap<u32, u64> = HashMap::new();
        let mut root_session_opt: Option<u32> = None;
        if let Ok(guard) = owned_pid_cache().lock() {
            if let Some(cache) = guard.as_ref() {
                if cache.root_pid == root_pid {
                    root_session_opt = Some(cache.root_session);
                    prev_tracked = cache.tracked.clone();
                }
            }
        }
        let mut live_root_session: u32 = 0;
        let root_session = if ProcessIdToSessionId(root_pid, &mut live_root_session) != 0 {
            if let Some(ct) = process_creation_time(root_pid) {
                prev_tracked.entry(root_pid).or_insert(ct);
            }
            live_root_session
        } else if let Some(saved_session) = root_session_opt {
            // Root launcher exited after handing off to a child (e.g. Fluent Launcher -> cx2220).
            saved_session
        } else {
            return single;
        };
        let mut surviving: HashMap<u32, u64> = HashMap::new();
        for (pid, expected_ct) in prev_tracked {
            let mut sess: u32 = 0;
            if ProcessIdToSessionId(pid, &mut sess) != 0 && sess == root_session {
                if let Some(actual_ct) = process_creation_time(pid) {
                    if actual_ct == expected_ct {
                        surviving.insert(pid, actual_ct);
                    }
                }
            }
        }
        let roots: Vec<u32> = surviving.keys().copied().collect();
        if roots.is_empty() {
            if let Ok(mut guard) = owned_pid_cache().lock() {
                *guard = None;
            }
            return HashSet::new();
        }
        let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snap == 0 || snap == INVALID_HANDLE {
            return roots.into_iter().collect();
        }
        let mut entry = std::mem::zeroed::<ProcessEntry32W>();
        entry.dwSize = std::mem::size_of::<ProcessEntry32W>() as u32;
        let mut edges = Vec::new();
        if Process32FirstW(snap, &mut entry) != 0 {
            loop {
                edges.push((entry.th32ProcessID, entry.th32ParentProcessID));
                if Process32NextW(snap, &mut entry) == 0 {
                    break;
                }
            }
        }
        let _ = CloseHandle(snap);
        let candidates = collect_descendants_from_roots(&roots, &edges);
        let mut next_tracked: HashMap<u32, u64> = HashMap::new();
        let mut same_session = HashSet::new();
        for pid in candidates {
            let mut sess: u32 = 0;
            if ProcessIdToSessionId(pid, &mut sess) != 0 && sess == root_session {
                if let Some(&ct) = surviving.get(&pid) {
                    next_tracked.insert(pid, ct);
                    same_session.insert(pid);
                } else if let Some(ct) = process_creation_time(pid) {
                    next_tracked.insert(pid, ct);
                    same_session.insert(pid);
                }
            }
        }
        if let Ok(mut guard) = owned_pid_cache().lock() {
            *guard = Some(OwnedPidCache {
                root_pid,
                root_session,
                refreshed_at: Instant::now(),
                tracked: next_tracked,
                cached_set: same_session.clone(),
            });
        }
        same_session
    }
}

pub fn is_owned_pid(root_pid: u32, candidate_pid: u32) -> bool {
    if candidate_pid == 0 || root_pid == 0 {
        return false;
    }
    if candidate_pid == root_pid {
        return true;
    }
    if !include_children() {
        return false;
    }
    owned_pids(root_pid).contains(&candidate_pid)
}

#[allow(dead_code)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct ResizeOutcome {
    pub width: u32,
    pub height: u32,
    pub desktop_width: u32,
    pub desktop_height: u32,
    pub clamped: bool,
}

#[allow(dead_code)]
pub fn clamp_resize_target(
    requested_width: u32,
    requested_height: u32,
    desktop_width: u32,
    desktop_height: u32,
) -> ResizeOutcome {
    let dw = desktop_width.max(640);
    let dh = desktop_height.max(480);
    let max_w = dw.min(3840) & !1;
    let max_h = dh.min(2160) & !1;
    let req_w = requested_width.clamp(640, 3840) & !1;
    let req_h = requested_height.clamp(480, 2160) & !1;
    let (width, height, clamped) = if req_w > max_w || req_h > max_h {
        let scale = (max_w as f64 / req_w as f64).min(max_h as f64 / req_h as f64);
        let w = ((req_w as f64 * scale).floor() as u32).clamp(640, max_w) & !1;
        let h = ((req_h as f64 * scale).floor() as u32).clamp(480, max_h) & !1;
        (w, h, true)
    } else {
        (req_w, req_h, false)
    };
    ResizeOutcome {
        width,
        height,
        desktop_width: dw,
        desktop_height: dh,
        clamped,
    }
}

#[allow(dead_code)]
pub fn resize_main_window(
    pid: u32,
    requested_width: u32,
    requested_height: u32,
) -> Result<ResizeOutcome, String> {
    let _dpi = PhysicalPixels::enter().ok_or("Cannot set DPI context for resize")?;
    let layout = for_process(pid).ok_or("Target application window is unavailable")?;
    unsafe {
        let desktop_w = GetSystemMetrics(SM_CXSCREEN).max(640) as u32;
        let desktop_h = GetSystemMetrics(SM_CYSCREEN).max(480) as u32;
        let mut outcome = clamp_resize_target(requested_width, requested_height, desktop_w, desktop_h);
        if IsZoomed(layout.main).as_bool() {
            let _ = ShowWindow(layout.main, SW_RESTORE);
        }
        let mut win_rect = RECT::default();
        let mut client_rect = RECT::default();
        let mut client_origin = POINT::default();
        GetWindowRect(layout.main, &mut win_rect)
            .map_err(|e| format!("GetWindowRect failed: {e}"))?;
        GetClientRect(layout.main, &mut client_rect)
            .map_err(|e| format!("GetClientRect failed: {e}"))?;
        if !ClientToScreen(layout.main, &mut client_origin).as_bool() {
            return Err("ClientToScreen failed".into());
        }
        let cur_cw = (client_rect.right - client_rect.left).max(1);
        let cur_ch = (client_rect.bottom - client_rect.top).max(1);
        if (cur_cw as u32 & !1) == outcome.width && (cur_ch as u32 & !1) == outcome.height {
            return Ok(outcome);
        }
        let nc_w = ((win_rect.right - win_rect.left) - cur_cw).max(0);
        let nc_h = ((win_rect.bottom - win_rect.top) - cur_ch).max(0);
        let nc_left = (client_origin.x - win_rect.left).max(0);
        let nc_top = (client_origin.y - win_rect.top).max(0);

        let outer_w = outcome.width as i32 + nc_w;
        let outer_h = outcome.height as i32 + nc_h;
        // Keep the full client area inside 0..desktop_w x 0..desktop_h so mouse
        // hit-testing never clips at display borders.
        let win_x = if outer_w <= desktop_w as i32 { 0 } else { -nc_left };
        let win_y = if outer_h <= desktop_h as i32 { 0 } else { -nc_top };
        SetWindowPos(
            layout.main,
            HWND::default(),
            win_x,
            win_y,
            outer_w,
            outer_h,
            SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
        .map_err(|e| format!("SetWindowPos failed: {e}"))?;

        let mut actual_client = RECT::default();
        if GetClientRect(layout.main, &mut actual_client).is_ok() {
            let aw = (actual_client.right - actual_client.left).max(0) as u32;
            let ah = (actual_client.bottom - actual_client.top).max(0) as u32;
            if aw >= 64 && ah >= 64 {
                outcome.width = aw & !1;
                outcome.height = ah & !1;
            }
        }
        Ok(outcome)
    }
}

pub fn is_auto_maximizable_style(style: u32) -> bool {
    (style & WS_MAXIMIZEBOX.0) != 0 && (style & WS_THICKFRAME.0) != 0
}

/// Maximize a newly discovered resizable main application window once so
/// fixed-1080p capture fills the RemoteApp desktop instead of staying at a
/// small default size (e.g. 800x600).
pub fn auto_maximize_once(pid: u32, seen: &mut HashSet<isize>) -> bool {
    let Some(layout) = for_process(pid) else {
        return false;
    };
    let hwnd = layout.main;
    let key = hwnd.0 as isize;
    if key == 0 || seen.contains(&key) {
        return false;
    }
    unsafe {
        let style = GetWindowLongW(hwnd, GWL_STYLE) as u32;
        if !is_auto_maximizable_style(style) {
            return false;
        }
        seen.insert(key);
        if IsZoomed(hwnd).as_bool() {
            return false;
        }
        let _ = ShowWindowAsync(hwnd, SW_MAXIMIZE);
        true
    }
}

fn is_dwm_cloaked(window: HWND) -> bool {
    let mut cloaked: u32 = 0;
    let res = unsafe {
        DwmGetWindowAttribute(
            window,
            DWMWA_CLOAKED,
            std::ptr::addr_of_mut!(cloaked).cast(),
            std::mem::size_of::<u32>() as u32,
        )
    };
    res.is_ok() && cloaked != 0
}

fn rects_overlap(a: &RECT, b: &RECT) -> bool {
    a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top
}

pub fn is_window_hung(hwnd: HWND) -> bool {
    use windows::Win32::Foundation::{LPARAM, WPARAM};
    use windows::Win32::UI::WindowsAndMessaging::{
        IsHungAppWindow, SendMessageTimeoutW, SMTO_ABORTIFHUNG, SMTO_BLOCK, WM_NULL,
    };
    unsafe {
        if IsHungAppWindow(hwnd).as_bool() {
            return true;
        }
        // IsHungAppWindow only triggers after ~5 s; probe WM_NULL with a 120 ms ceiling
        // so synchronous PrintWindow never stalls 20-30 s during heavy CAE startup.
        let mut result: usize = 0;
        let ok = SendMessageTimeoutW(
            hwnd,
            WM_NULL,
            WPARAM(0),
            LPARAM(0),
            SMTO_ABORTIFHUNG | SMTO_BLOCK,
            120,
            Some(&mut result),
        );
        ok.0 == 0
    }
}

/// Checks whether the target process has a visible, non-tiny, responsive main window
/// (prevents binding to splash shells or unresponsive windows during cold start).
#[allow(dead_code)]
pub fn main_window_ready(pid: u32) -> Option<HWND> {
    let layout = for_process(pid)?;
    let w = layout.rect.right.saturating_sub(layout.rect.left);
    let h = layout.rect.bottom.saturating_sub(layout.rect.top);
    if w < 64 || h < 64 || is_window_hung(layout.main) {
        return None;
    }
    Some(layout.main)
}

pub fn for_process(pid: u32) -> Option<AppWindows> {
    if pid == 0 { return None; }
    let owners = owned_pids(pid);
    for_process_with_owners(&owners)
}

pub fn for_process_with_owners(owners: &HashSet<u32>) -> Option<AppWindows> {
    if owners.is_empty() { return None; }
    struct Search<'a> { owners: &'a HashSet<u32>, windows: AppWindows, foreign_in_front: Vec<RECT> }
    unsafe extern "system" fn visit(window: HWND, data: LPARAM) -> BOOL {
        let search = &mut *(data.0 as *mut Search<'_>);
        if !IsWindowVisible(window).as_bool() || IsIconic(window).as_bool() || is_dwm_cloaked(window) {
            return BOOL(1);
        }
        let mut owner = 0;
        GetWindowThreadProcessId(window, Some(&mut owner));
        if search.owners.contains(&owner) {
            let mut rect = RECT::default();
            let mut origin = POINT::default();
            // Match GetDC's client origin. Composited frames and transparent
            // resize margins are not application pixels.
            if GetClientRect(window, &mut rect).is_ok()
                && ClientToScreen(window, &mut origin).as_bool()
                && rect.right > rect.left && rect.bottom > rect.top {
                rect.left += origin.x;
                rect.top += origin.y;
                rect.right += origin.x;
                rect.bottom += origin.y;
                let occluded = search.foreign_in_front.iter().any(|f| rects_overlap(f, &rect));
                search.windows.include_with_occlusion(window, rect, occluded);
            }
        } else {
            let mut wr = RECT::default();
            if GetWindowRect(window, &mut wr).is_ok() && wr.right > wr.left && wr.bottom > wr.top {
                search.foreign_in_front.push(wr);
            }
        }
        BOOL(1)
    }
    let mut search = Search { owners, windows: AppWindows::default(), foreign_in_front: Vec::new() };
    unsafe { EnumWindows(Some(visit), LPARAM(&mut search as *mut Search<'_> as isize)).ok()?; }
    (search.windows.largest >= 4096 && !search.windows.main.is_invalid()).then_some(search.windows)
}

/// Counts live `portal-stream-agent.exe` processes across all desktop sessions so OpenH264
/// can automatically drop from 4 slices to 2 slices before oversubscribing host cores.
#[cfg(windows)]
pub fn count_running_agent_processes() -> u32 {
    const TH32CS_SNAPPROCESS: u32 = 0x0000_0002;
    const INVALID_HANDLE: isize = -1;
    #[allow(non_snake_case)]
    #[repr(C)]
    struct ProcessEntry32W {
        dwSize: u32,
        cntUsage: u32,
        th32ProcessID: u32,
        th32DefaultHeapID: usize,
        th32ModuleID: u32,
        cntThreads: u32,
        th32ParentProcessID: u32,
        pcPriClassBase: i32,
        dwFlags: u32,
        szExeFile: [u16; 260],
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateToolhelp32Snapshot(dwFlags: u32, th32ProcessID: u32) -> isize;
        fn Process32FirstW(hSnapshot: isize, lppe: *mut ProcessEntry32W) -> i32;
        fn Process32NextW(hSnapshot: isize, lppe: *mut ProcessEntry32W) -> i32;
        fn CloseHandle(hObject: isize) -> i32;
    }
    let current_name = std::env::current_exe()
        .ok()
        .and_then(|p| p.file_name().map(|n| n.to_string_lossy().to_ascii_lowercase()))
        .unwrap_or_else(|| "portal-stream-agent.exe".to_string());
    let mut count = 0u32;
    unsafe {
        let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        if snap == 0 || snap == INVALID_HANDLE {
            return 1;
        }
        let mut entry = std::mem::zeroed::<ProcessEntry32W>();
        entry.dwSize = std::mem::size_of::<ProcessEntry32W>() as u32;
        if Process32FirstW(snap, &mut entry) != 0 {
            loop {
                let len = entry.szExeFile.iter().position(|&c| c == 0).unwrap_or(entry.szExeFile.len());
                let name = String::from_utf16_lossy(&entry.szExeFile[..len]).to_ascii_lowercase();
                if name == current_name || name == "portal-stream-agent.exe" {
                    count = count.saturating_add(1);
                }
                if Process32NextW(snap, &mut entry) == 0 {
                    break;
                }
            }
        }
        let _ = CloseHandle(snap);
    }
    count.max(1)
}

#[cfg(not(windows))]
pub fn count_running_agent_processes() -> u32 {
    1
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn auto_maximizable_style_requires_maximize_box_and_thick_frame() {
        assert!(is_auto_maximizable_style(WS_MAXIMIZEBOX.0 | WS_THICKFRAME.0));
        assert!(!is_auto_maximizable_style(WS_THICKFRAME.0));
        assert!(!is_auto_maximizable_style(WS_MAXIMIZEBOX.0));
        assert!(!is_auto_maximizable_style(0));
    }

    #[test]
    fn collect_descendants_includes_children_and_rejects_siblings_or_cycles() {
        let edges = vec![(10, 1), (20, 10), (30, 20), (10, 30), (99, 1)];
        let got = collect_descendants(10, &edges);
        assert!(got.contains(&10));
        assert!(got.contains(&20));
        assert!(got.contains(&30));
        assert!(!got.contains(&1));
        assert!(!got.contains(&99));
        // After launcher 10 exits, surviving child 20 keeps tracking its own descendants.
        let handoff = collect_descendants_from_roots(&[20], &[(30, 20), (40, 30), (99, 1)]);
        assert!(handoff.contains(&20) && handoff.contains(&30) && handoff.contains(&40));
        assert!(!handoff.contains(&10) && !handoff.contains(&99));
        let parsed = parse_job_owned_pids("owned_pids:12152,272,11836").unwrap();
        assert!(parsed.contains(&12152) && parsed.contains(&272) && parsed.contains(&11836));
        assert!(parse_job_owned_pids("owned_pids:").unwrap().is_empty());
        assert!(parse_job_owned_pids("owned_pids:bad").is_none());
        assert!(parse_job_owned_pids("application_exited").is_none());
    }

    #[cfg(all(feature = "present-lab", feature = "rgb-temporal"))]
    #[test]
    fn strict_input_rejects_a_popup_inside_an_unchanged_main_rect() {
        let mut windows = AppWindows::default();
        let rect = RECT { left: 0, top: 0, right: 1920, bottom: 1080 };
        windows.include(HWND(7usize as _), rect);
        let gate = crate::surface_guard::SurfaceGuard::default();
        assert!(gate.bind(7));
        gate.submitted();
        assert!(gate.accepts(Some(&windows)));
        windows.include(HWND(8usize as _), RECT { left: 200, top: 300, right: 600, bottom: 500 });
        assert_eq!(windows.rect, rect);
        assert!(!gate.accepts(Some(&windows)));
        windows.layers.pop();
        assert!(!gate.accepts(Some(&windows)));
    }

    #[test]
    fn menu_does_not_replace_focus_or_depend_on_enumeration_order() {
        let main = HWND(1usize as _);
        let menu = HWND(2usize as _);
        let a = (main, RECT { left: 10, top: 20, right: 810, bottom: 620 });
        let b = (menu, RECT { left: -5, top: 0, right: 55, bottom: 30 });
        for order in [[a, b], [b, a]] {
            let mut windows = AppWindows::default();
            windows.include(order[0].0, order[0].1);
            assert_eq!(windows.back_to_front().collect::<Vec<_>>(), vec![order[0]]);
            windows.include(order[1].0, order[1].1);
            assert_eq!(windows.main, main);
            assert_eq!(windows.back_to_front().collect::<Vec<_>>(), vec![order[1], order[0]]);
            assert!(windows.contains(-5, 0));
            assert!(!windows.contains(-5, 30));
            assert!(!windows.contains(300, 10));
            assert!(!windows.contains(810, 620));
            assert_eq!(windows.rect, RECT { left: -5, top: 0, right: 810, bottom: 620 });
        }
        let mut occluded = AppWindows::default();
        occluded.include_with_occlusion(main, a.1, true);
        assert!(occluded.is_occluded_by_foreign(main));
        assert!(occluded.is_occluded_by_foreign(menu)); // unknown fails closed
        assert!(rects_overlap(&RECT { left: 0, top: 0, right: 100, bottom: 100 }, &RECT { left: 50, top: 50, right: 150, bottom: 150 }));
        assert!(!rects_overlap(&RECT { left: 0, top: 0, right: 50, bottom: 50 }, &RECT { left: 50, top: 50, right: 150, bottom: 150 }));
    }

    #[test]
    fn clamp_resize_target_preserves_aspect_ratio_and_aligns_even() {
        assert_eq!(
            clamp_resize_target(1920, 1029, 2560, 1440),
            ResizeOutcome {
                width: 1920,
                height: 1028,
                desktop_width: 2560,
                desktop_height: 1440,
                clamped: false,
            }
        );
        // Request larger than remote desktop scales down proportionally.
        assert_eq!(
            clamp_resize_target(2560, 1280, 1920, 1080),
            ResizeOutcome {
                width: 1920,
                height: 960,
                desktop_width: 1920,
                desktop_height: 1080,
                clamped: true,
            }
        );
    }
}
