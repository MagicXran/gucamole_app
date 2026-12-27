//! Interactive tests use only disposable synthetic windows in the local test session.
use super::DesktopCapture;
use std::io::{BufRead, Write};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};
use windows::core::w;
use windows::Win32::Foundation::HWND;
use windows::Win32::UI::WindowsAndMessaging::*;

struct TestWindow(HWND);

/// Diagnostic only: run alone on a disposable application in an isolated session.
/// Never export pixels. A changed sample is not proof of a full independent frame.
#[cfg(feature = "rgb-timing")]
#[test]
#[ignore = "requires an isolated interactive test application; run alone"]
fn capture_only() {
    assert_eq!(std::env::var("PDE_CAPTURE_LAB").as_deref(), Ok("isolated"));
    let seconds: u64 = std::env::var("PDE_SECONDS").unwrap().parse().unwrap();
    assert!((1..=120).contains(&seconds));
    let mut capture = DesktopCapture::new();
    let mut previous = Vec::new();
    let mut samples = Vec::new();
    let start = Instant::now();
    let wall = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH).unwrap().as_secs_f64();
    while start.elapsed() < Duration::from_secs(seconds) {
        let before = Instant::now();
        let frame = capture.capture_reusing(1920, None, Vec::new()).expect("target changed or unavailable");
        let read = before.elapsed();
        let elapsed = start.elapsed();
        let timing = capture.timing;
        assert_eq!((frame.source_width, frame.source_height), (1920, 1080));
        let mut current = Vec::with_capacity(150 * 80);
        for y in (240..880).step_by(8) {
            for x in (480..1680).step_by(8) {
                current.push(frame.bgra[(y * frame.width + x) * 4 + 1]);
            }
        }
        let changed = current.iter().zip(&previous).filter(|(a, b)| a.abs_diff(**b) > 12).count();
        let (min, max) = (current.iter().min().unwrap(), current.iter().max().unwrap());
        samples.push((elapsed.as_micros(), read.as_micros(), timing.prints,
            timing.redraw.as_micros(), timing.composite.as_micros(), timing.copy.as_micros(),
            changed, *min, *max));
        previous = current;
        if let Some(wait) = Duration::from_secs_f64(1.0 / 60.0).checked_sub(before.elapsed()) {
            std::thread::sleep(wait);
        }
    }
    println!("PDE-READ {wall} elapsed_us,read_us,prints,redraw_us,composite_us,copy_us,changed,min,max");
    for (t, read, prints, redraw, composite, copy, changed, min, max) in samples {
        println!("{t},{read},{prints},{redraw},{composite},{copy},{changed},{min},{max}");
    }
}

impl TestWindow {
    fn new(x: i32, y: i32, w: i32, h: i32, style: u32) -> Self {
        Self::create(x, y, w, h, style, false)
    }

    fn create(x: i32, y: i32, w: i32, h: i32, style: u32, retained: bool) -> Self {
        let background = std::env::var_os("PDE_LIVE_BACKGROUND").is_some()
            && std::env::var("PORTAL_WINDOW_FIXTURE").as_deref() == Ok("motion");
        unsafe {
            let mut flags = WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE;
            if !background { flags |= WS_EX_TOPMOST; }
            let mut class = w!("STATIC");
            let mut instance = windows::Win32::Foundation::HINSTANCE::default();
            if retained {
                use windows::Win32::System::LibraryLoader::GetModuleHandleW;
                class = w!("PortalRetainedMotion");
                instance = GetModuleHandleW(None).unwrap().into();
                let wc = WNDCLASSW { lpszClassName: class, hInstance: instance,
                    lpfnWndProc: Some(retained_proc), ..Default::default() };
                assert_ne!(RegisterClassW(&wc), 0);
            }
            let hwnd = CreateWindowExW(
                flags,
                class, w!("Portal capture test"), WS_POPUP | WINDOW_STYLE(style),
                x, y, w, h, None, None, instance, None,
            ).expect("create test window");
            let _ = ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            if background {
                SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE).expect("place fixture behind Edge");
            }
            Self(hwnd)
        }
    }
}

impl Drop for TestWindow {
    fn drop(&mut self) {
        unsafe { let _ = DestroyWindow(self.0); }
    }
}

fn pump() {
    let mut msg = MSG::default();
    unsafe {
        while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
            let _ = TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
}

#[test]
#[ignore = "child of application_windows_only"]
fn fixture() {
    let _pixels = crate::app_window::PhysicalPixels::enter().unwrap();
    match std::env::var("PORTAL_WINDOW_FIXTURE").as_deref() {
        Ok("motion") => return motion(),
        Ok("layers") => (),
        _ => return,
    }
    let main = TestWindow::new(100, 100, 240, 160, 6); // SS_WHITERECT
    let mut popup = Some(TestWindow::new(300, 140, 120, 80, 5)); // SS_GRAYRECT
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines() {
            if tx.send(line.unwrap()).is_err() { break; }
        }
    });
    let start = Instant::now();
    while start.elapsed() < Duration::from_secs(15) {
        pump();
        match rx.recv_timeout(Duration::from_millis(5)) {
            Ok(cmd) if cmd == "close" => popup = None,
            Ok(cmd) if cmd == "reopen" => popup = Some(TestWindow::new(300, 140, 120, 80, 5)),
            Ok(cmd) if cmd == "oversize" => popup = Some(TestWindow::new(2010, 140, 120, 80, 5)),
            Ok(cmd) if cmd == "restore" || cmd == "delayed" => {
                unsafe { let _ = ShowWindow(main.0, SW_MINIMIZE); }
                // Leave the popup alone for the next capture during the transition.
                std::thread::sleep(Duration::from_millis(24));
                popup = None;
                assert!(crate::app_window::for_process(std::process::id()).is_none());
                std::thread::sleep(Duration::from_millis(if cmd == "restore" { 350 } else { 1500 }));
                unsafe { let _ = ShowWindow(main.0, SW_SHOWNOACTIVATE); }
            }
            Ok(cmd) if cmd == "minimize" => unsafe { let _ = ShowWindow(main.0, SW_MINIMIZE); },
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => continue,
            _ => break,
        }
    }
    drop(popup);
}

struct Fixture(Child, bool);

#[cfg(feature = "wgc-lab")]
fn test_process_power(child: Option<&Child>, set_high: bool) {
    use std::os::windows::io::AsRawHandle;
    use windows::Win32::Foundation::HANDLE;
    use windows::Win32::System::Threading::{
        GetCurrentProcess, GetProcessInformation, ProcessPowerThrottling, SetProcessInformation,
        PROCESS_POWER_THROTTLING_CURRENT_VERSION, PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
        PROCESS_POWER_THROTTLING_STATE,
    };
    let handle = child.map(|c| HANDLE(c.as_raw_handle())).unwrap_or_else(|| unsafe { GetCurrentProcess() });
    let mut state = PROCESS_POWER_THROTTLING_STATE {
        Version: PROCESS_POWER_THROTTLING_CURRENT_VERSION, ..Default::default()
    };
    let bytes = std::mem::size_of_val(&state) as u32;
    unsafe {
        if set_high {
            state.ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED;
            SetProcessInformation(handle, ProcessPowerThrottling, std::ptr::addr_of!(state).cast(), bytes)
                .expect("Request fixture execution speed");
        }
        GetProcessInformation(handle, ProcessPowerThrottling, std::ptr::addr_of_mut!(state).cast(), bytes)
            .expect("Read fixture power settings");
    }
    let role = if child.is_some() { "APP" } else { "AGENT" };
    println!("PDE-POWER {role} {} {}", state.ControlMask, state.StateMask);
}

#[cfg(feature = "wgc-lab")]
fn prefer_fast_cores(child: &Child) {
    use std::os::windows::io::AsRawHandle;
    use windows::Win32::Foundation::HANDLE;
    use windows::Win32::System::SystemInformation::{
        CpuSetInformation, GetSystemCpuSetInformation, SYSTEM_CPU_SET_INFORMATION,
    };
    use windows::Win32::System::Threading::{GetProcessDefaultCpuSets, SetProcessDefaultCpuSets};

    // The borrowed process handle belongs to the new fixture, never an existing application.
    let handle = HANDLE(child.as_raw_handle());
    let mut required = 0;
    unsafe { let _ = GetSystemCpuSetInformation(None, 0, &mut required, handle, 0); }
    let size = std::mem::size_of::<SYSTEM_CPU_SET_INFORMATION>();
    assert!(required as usize >= size && required <= 1_048_576);
    let mut buffer = vec![SYSTEM_CPU_SET_INFORMATION::default(); (required as usize).div_ceil(size)];
    let capacity = required;
    unsafe {
        GetSystemCpuSetInformation(Some(buffer.as_mut_ptr()), capacity, &mut required, handle, 0)
            .ok().expect("CPU topology");
    }
    assert!(required <= capacity);
    let mut offset = 0;
    let mut cores = Vec::new();
    while offset + size <= required as usize {
        let info = unsafe { buffer.as_ptr().cast::<u8>().add(offset)
            .cast::<SYSTEM_CPU_SET_INFORMATION>().read_unaligned() };
        assert!(info.Size as usize >= size && offset + info.Size as usize <= required as usize);
        if info.Type == CpuSetInformation {
            let cpu = unsafe { info.Anonymous.CpuSet };
            cores.push((cpu.Id, cpu.EfficiencyClass));
        }
        offset += info.Size as usize;
    }
    let best = cores.iter().map(|c| c.1).max().expect("No CPU sets");
    let mut selected: Vec<_> = cores.iter().filter(|c| c.1 == best).map(|c| c.0).collect();
    assert!(selected.len() < cores.len(), "No distinct high-performance class on this host");
    let mut actual = vec![0; selected.len()];
    unsafe {
        SetProcessDefaultCpuSets(handle, Some(&selected)).ok().expect("Set fixture CPU sets");
        GetProcessDefaultCpuSets(handle, Some(&mut actual), &mut required).ok().expect("Confirm fixture CPU sets");
    }
    assert_eq!(required as usize, selected.len());
    actual.sort_unstable();
    selected.sort_unstable();
    assert_eq!(actual, selected);
    println!("PDE-CPU-SETS {} {} {best}", actual.len(), cores.len());
}

impl Fixture {
    fn start(mode: &str) -> Self {
        Self::spawn(mode, false)
    }

    fn spawn(mode: &str, trace: bool) -> Self {
        if mode == "freecad" {
            let repo = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
            let dir = std::path::PathBuf::from(std::env::var_os("PORTAL_CPU_TEST_DIR").unwrap());
            let child = Command::new(repo.join("output/pde-lan-1212/FreeCAD-lab/bin/freecad.exe"))
                .arg("-u").arg(dir.join("user.cfg")).arg("-s").arg(dir.join("system.cfg"))
                .arg(repo.join("scripts/webrtc_cpu_benchmark.FCMacro"))
                .env("FREECAD_USER_HOME", &dir)
                .env("APPDATA", &dir).env("LOCALAPPDATA", &dir)
                .current_dir(&dir)
                .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null())
                .spawn().expect("start isolated FreeCAD");
            return Self(child, true);
        }
        if mode == "charmap" {
            let child = Command::new(r"C:\Windows\System32\charmap.exe")
                .stdin(Stdio::null()).stdout(Stdio::null()).spawn().expect("start Character Map");
            return Self(child, true);
        }
        let child = Command::new(std::env::current_exe().unwrap())
            .args(["--ignored", "--exact", "capture::window_capture_test::fixture", "--nocapture"])
            .env("PORTAL_WINDOW_FIXTURE", mode)
            .env("PDE_TRACE_DRAW", if trace { "1" } else { "0" })
            .stdin(Stdio::piped()).stdout(if trace { Stdio::piped() } else { Stdio::null() }).spawn().unwrap();
        Self(child, false)
    }

    fn wait_for(&self, count: usize) {
        let start = Instant::now();
        loop {
            pump();
            let found = crate::app_window::for_process(self.0.id())
                .map(|w| w.back_to_front().count()).unwrap_or_default();
            if found == count { break; }
            assert!(start.elapsed() < Duration::from_secs(4), "wanted {count} windows, found {found}");
            std::thread::sleep(Duration::from_millis(10));
        }
        std::thread::sleep(Duration::from_millis(100));
    }
}

impl Drop for Fixture {
    fn drop(&mut self) {
        self.0.stdin.take();
        if self.1 && matches!(self.0.try_wait(), Ok(None)) {
            let _ = self.0.kill();
        }
        let _ = self.0.wait();
    }
}

#[test]
#[ignore = "requires an interactive desktop"]
fn restored_window_excludes_foreign_background() {
    let _pixels = crate::app_window::PhysicalPixels::enter().unwrap();
    let _black = TestWindow::new(100, 100, 120, 160, 4);
    let _gray = TestWindow::new(220, 100, 120, 160, 5);
    pump();
    let mut child = Fixture::start("layers");
    let pid = child.0.id();
    child.wait_for(2);
    let mut capture = DesktopCapture::new();
    let mut invalid = 0;
    for cycle in 0..10 {
        writeln!(child.0.stdin.as_mut().unwrap(), "restore").unwrap();
        child.wait_for(0);
        let mut samples = Vec::new();
        let start = Instant::now();
        while samples.len() < 16 && start.elapsed() < Duration::from_secs(1) {
            pump();
            if let Ok(frame) = capture.capture_into(pid, 1920, None, Vec::new()) {
                assert_eq!((frame.width, frame.height), (240, 160));
                let red = |x| frame.bgra[(80*240+x)*4+2];
                samples.push((start.elapsed().as_millis(), red(60usize), red(180usize)));
                if frame.bgra.chunks_exact(4).any(|p| p[..3] != [255; 3]) { invalid += 1; }
            }
            std::thread::sleep(Duration::from_millis(15));
        }
        assert_eq!(samples.len(), 16, "missing restored frames");
        if invalid > 0 { println!("cycle {cycle}: {samples:?}"); }
    }
    assert_eq!(invalid, 0, "non-white restored frames");
}

#[test]
#[ignore = "requires an interactive desktop"]
fn application_windows_only() {
    let _pixels = crate::app_window::PhysicalPixels::enter().unwrap();
    let mut child = Fixture::start("layers");
    let pid = child.0.id();
    child.wait_for(2);
    let mut capture = DesktopCapture::new();
    let frame = capture.capture_application(pid, 1920, None).unwrap();
    assert_eq!((frame.width, frame.height), (320, 160));
    let popup = &frame.bgra[(80 * 320 + 280) * 4..][..3];
    assert_ne!(popup, [0, 0, 0]);
    assert_ne!(popup, [255, 255, 255]);
    for (i, px) in frame.bgra.chunks_exact(4).enumerate() {
        let (x, y) = (i % 320, i / 320);
        let expected = if x >= 200 && (40..120).contains(&y) { popup }
            else if x < 240 { &[255, 255, 255] } else { &[0, 0, 0] };
        assert_eq!(&px[..3], expected, "pixel {x},{y}");
    }
    let cover = TestWindow::new(260, 100, 160, 80, 4);
    pump();
    std::thread::sleep(Duration::from_millis(100));
    let backing = Vec::with_capacity(320 * 160 * 4);
    let address = backing.as_ptr();
    let covered = capture.capture_into(pid, 1920, None, backing).unwrap();
    assert_eq!(address, covered.bgra.as_ptr());
    assert!(covered.bgra.chunks_exact(4).zip(frame.bgra.chunks_exact(4))
        .all(|(a, b)| a[..3] == b[..3]), "foreign window affected capture");
    drop(cover);
    writeln!(child.0.stdin.as_mut().unwrap(), "close").unwrap();
    child.wait_for(1);
    let single = capture.capture_into(pid, 1920, None, covered.bgra).unwrap();
    assert_eq!(address, single.bgra.as_ptr());
    assert_eq!(single.bgra.len(), 240 * 160 * 4);
    assert_eq!((single.width, single.height), (240, 160));
    assert!(single.bgra.chunks_exact(4).all(|p| p[..3] == [255; 3]));
    writeln!(child.0.stdin.as_mut().unwrap(), "minimize").unwrap();
    child.wait_for(0);
    assert!(capture.capture_application(pid, 1920, None).is_err());
    drop(child);
    assert!(capture.capture_application(pid, 1920, None).is_err());
    assert!(capture.capture_application(0, 1920, None).is_err());
}

#[cfg(feature = "wgc-window")]
#[test]
#[ignore = "requires an interactive Windows 11 session; run alone"]
fn client_corners_restored() {
    let _dpi = crate::app_window::PhysicalPixels::enter().unwrap();
    let child = Fixture::start("layers");
    child.wait_for(2);
    let pid = child.0.id();
    std::env::set_var("PORTAL_STREAM_TARGET_PID", pid.to_string());
    std::env::set_var("PORTAL_STREAM_RECTANGULAR_CLIENT", "1");
    let main = crate::app_window::for_process(pid).unwrap().main;
    super::wgc::check_corner_restore(main, pid);
    std::env::remove_var("PORTAL_STREAM_RECTANGULAR_CLIENT");
    std::env::remove_var("PORTAL_STREAM_TARGET_PID");
}

#[cfg(feature = "wgc-window")]
#[test]
#[ignore = "requires an interactive Windows session; run alone"]
fn warp_window() {
    let _dpi = crate::app_window::PhysicalPixels::enter().unwrap();
    let mut child = Fixture::start("layers");
    child.wait_for(2);
    let _cover = TestWindow::new(100, 100, 320, 160, 4);
    pump();
    let pid = child.0.id().to_string();
    std::env::set_var("PORTAL_STREAM_TARGET_PID", &pid);
    let mut reader = super::wgc::WindowReader::open().unwrap();
    let next = |reader: &mut super::wgc::WindowReader| {
        let start = Instant::now();
        loop {
            pump();
            reader.wait();
            if let Some(frame) = reader.read(Vec::new()).unwrap() { break frame; }
            assert!(start.elapsed() < Duration::from_secs(2), "missing WGC frame");
        }
    };
    let frame = next(&mut reader);
    assert_eq!((frame.width, frame.height), (320, 160));
    let popup = &frame.bgra[(80 * 320 + 280) * 4..][..3];
    assert_ne!(popup, [0; 3]);
    assert_ne!(popup, [255; 3]);
    for (i, p) in frame.bgra.chunks_exact(4).enumerate() {
        let (x, y) = (i % 320, i / 320);
        let expected = if x >= 200 && (40..120).contains(&y) { popup }
            else if x < 240 { &[255; 3] } else { &[0; 3] };
        assert_eq!(&p[..3], expected, "pixel {x},{y}");
    }
    writeln!(child.0.stdin.as_mut().unwrap(), "close").unwrap();
    child.wait_for(1);
    let check_white = |frame: super::CapturedFrame| {
        assert_eq!((frame.width, frame.height), (240, 160));
        assert!(frame.bgra.chunks_exact(4).all(|p| p[..3] == [255; 3]), "foreign or blank pixels");
    };
    check_white(next(&mut reader));
    for _ in 0..2 {
        writeln!(child.0.stdin.as_mut().unwrap(), "reopen").unwrap();
        child.wait_for(2);
        let reopened = next(&mut reader);
        assert_eq!((reopened.width, reopened.height), (320, 160));
        assert!(reopened.bgra.chunks_exact(4).zip(frame.bgra.chunks_exact(4))
            .all(|(a,b)| a[..3] == b[..3]), "reopened popup differs from initial image");
        writeln!(child.0.stdin.as_mut().unwrap(), "close").unwrap();
        child.wait_for(1);
        check_white(next(&mut reader));
    }
    writeln!(child.0.stdin.as_mut().unwrap(), "oversize").unwrap();
    child.wait_for(2);
    assert!(reader.read(Vec::new()).unwrap().is_none(), "out-of-budget window must suspend delivery");
    assert_eq!(reader.retained_layers(), 1, "unchanged main reader discarded");
    writeln!(child.0.stdin.as_mut().unwrap(), "close").unwrap();
    child.wait_for(1);
    check_white(next(&mut reader));
    for _ in 0..3 {
        writeln!(child.0.stdin.as_mut().unwrap(), "restore").unwrap();
        child.wait_for(0);
        assert!(reader.read(Vec::new()).unwrap().is_none());
        assert_eq!(reader.retained_layers(), 0, "minimized window was cached");
        child.wait_for(1);
        check_white(next(&mut reader));
    }
    std::env::remove_var("PORTAL_STREAM_TARGET_PID");
    assert!(reader.read(Vec::new()).is_err());
    std::env::set_var("PORTAL_STREAM_TARGET_PID", &pid);
    drop(child);
    assert!(reader.read(Vec::new()).unwrap().is_none());
    std::thread::sleep(Duration::from_millis(1050));
    assert!(reader.read(Vec::new()).is_err());
    std::env::remove_var("PORTAL_STREAM_TARGET_PID");
}

#[cfg(feature = "rgb-lz4")]
static ECHO: std::sync::Mutex<Option<std::process::ChildStdin>> = std::sync::Mutex::new(None);

#[cfg(feature = "rgb-lz4")]
pub(crate) fn echo_control(text: &str) {
    if let Some(id) = text.strip_prefix("fixture:").and_then(|s| s.parse::<u16>().ok()) {
        if let Some(input) = ECHO.lock().unwrap().as_mut() {
            writeln!(input, "{id}").expect("fixture echo");
        }
    }
}

#[cfg(feature = "rgb-lz4")]
#[test]
#[ignore = "isolated local peer and disposable synthetic application; run with peer.py"]
fn rgb_peer() {
    assert_eq!(std::env::var("PDE_TEST_PEER").as_deref(), Ok("local"));
    let layers = std::env::var_os("PDE_TEST_LAYERS").is_some();
    let reference = std::env::var_os("PDE_TEST_CHARMAP");
    let cad = std::env::var("PDE_FREECAD_TEST").as_deref() == Ok("1");
    let mode = if cad { "freecad" } else if reference.is_some() { "charmap" } else if layers { "layers" } else { "motion" };
    let mut child = Fixture::spawn(mode, mode == "motion");
    #[cfg(feature = "wgc-lab")]
    if cad {
        test_process_power(Some(&child.0), false);
        if std::env::var_os("PDE_HIGH_QOS").is_some() { test_process_power(Some(&child.0), true); }
    }
    #[cfg(feature = "wgc-lab")]
    if std::env::var_os("PDE_AGENT_QOS").is_some() {
        test_process_power(None, false);
        test_process_power(None, true);
    }
    #[cfg(feature = "wgc-lab")]
    if std::env::var_os("PDE_PERFORMANCE_CORES").is_some() {
        prefer_fast_cores(&child.0);
    }
    if cad {
        let dir = std::path::PathBuf::from(std::env::var_os("PORTAL_CPU_TEST_DIR").unwrap());
        let start = Instant::now();
        while !dir.join("ready.json").exists() {
            assert!(!dir.join("error.json").exists(), "FreeCAD macro failed");
            assert!(child.0.try_wait().unwrap().is_none(), "FreeCAD exited before ready");
            assert!(start.elapsed().as_secs() < 55, "FreeCAD not ready");
            std::thread::sleep(Duration::from_millis(100));
        }
        let _pixels = crate::app_window::PhysicalPixels::enter().unwrap();
        let mut stable = 0;
        let mut resized = None;
        for tick in 0..120 {
            std::thread::sleep(Duration::from_millis(100));
            assert!(child.0.try_wait().unwrap().is_none(), "FreeCAD exited before window creation");
            let Some(layout) = crate::app_window::for_process(child.0.id()) else { stable = 0; continue; };
            let r = layout.rect;
            let mut inner = windows::Win32::Foundation::RECT::default();
            unsafe { GetClientRect(layout.main, &mut inner).unwrap(); }
            let correct = (inner.right, inner.bottom) == (1920, 1080);
            if resized != Some(layout.main) || (!correct && tick % 5 == 0) {
                stable = 0;
                if inner.bottom < 360 { continue; }
                unsafe {
                    let mut outer = windows::Win32::Foundation::RECT::default();
                    GetWindowRect(layout.main, &mut outer).unwrap();
                    let width = 1920 + outer.right - outer.left - inner.right;
                    let height = 1080 + outer.bottom - outer.top - inner.bottom;
                    // Keep the original z-order. Pushing the rendered application behind
                    // other windows changes the workload before the peer even connects.
                    let flags = SWP_NOACTIVATE | SWP_NOZORDER;
                    SetWindowPos(layout.main, HWND::default(), 0, 0, width, height, flags).unwrap();
                }
                resized = Some(layout.main);
            } else if correct && (r.right - r.left, r.bottom - r.top) == (1920, 1080) {
                stable += 1;
                if stable == 5 { break; }
            } else { stable = 0; }
        }
        assert_eq!(stable, 5, "FreeCAD did not settle at native 1080p");
        if std::env::var_os("PDE_CAD_BASELINE").is_some() {
            let interval = if std::env::var_os("PDE_CAD_FAST_TIMER").is_some() { 0 } else { 1 };
            let command = serde_json::json!({"id":"baseline","seconds":10,"interval_ms":interval});
            std::fs::write(dir.join("command.json"), command.to_string()).unwrap();
            let start = Instant::now();
            while !dir.join("baseline.json").exists() {
                assert!(start.elapsed().as_secs() < 16, "FreeCAD control run timed out");
                std::thread::sleep(Duration::from_millis(100));
            }
        }
        println!("PDE-CAD {}", child.0.id());
    } else {
        child.wait_for(if layers { 2 } else { 1 });
    }
    if mode == "motion" { *ECHO.lock().unwrap() = child.0.stdin.take(); }
    std::env::set_var("PORTAL_STREAM_TARGET_PID", child.0.id().to_string());
    let runtime = tokio::runtime::Builder::new_multi_thread().worker_threads(4).enable_all().build().unwrap();
    let (tx, mut rx) = tokio::sync::mpsc::unbounded_channel();
    let session = runtime.block_on(crate::webrtc_session::spawn_webrtc_session(
        "synthetic".to_string(), serde_json::json!({"ice_servers":[]}), tx)).unwrap();
    runtime.spawn(async move {
        while let Some(message) = rx.recv().await {
            println!("PDE-SIGNAL {message}");
            std::io::stdout().flush().unwrap();
        }
    });
    for line in std::io::stdin().lock().lines() {
        let msg: serde_json::Value = serde_json::from_str(&line.unwrap()).unwrap();
        match msg["type"].as_str() {
            Some("answer" | "ice_candidate") => session.signal_tx.send(msg).unwrap(),
            Some("close_dialog") if layers => writeln!(child.0.stdin.as_mut().unwrap(), "close").unwrap(),
            Some("restore") if layers => writeln!(child.0.stdin.as_mut().unwrap(), "restore").unwrap(),
            Some("delayed") if layers => writeln!(child.0.stdin.as_mut().unwrap(), "delayed").unwrap(),
            Some("check_focus") if reference.is_some() || cad => {
                let mut owner = 0;
                let thread = unsafe { GetWindowThreadProcessId(GetForegroundWindow(), Some(&mut owner)) };
                let mut gui = GUITHREADINFO {
                    cbSize: std::mem::size_of::<GUITHREADINFO>() as u32,
                    ..Default::default()
                };
                let focused = child.0.try_wait().unwrap().is_none() && owner == child.0.id()
                    && thread != 0 && unsafe { GetGUIThreadInfo(thread, &mut gui) }.is_ok()
                    && !gui.hwndFocus.is_invalid()
                    && unsafe { GetWindowThreadProcessId(gui.hwndFocus, Some(&mut owner)) } == thread
                    && owner == child.0.id();
                println!("PDE-FOCUS {}", if focused { gui.hwndFocus.0 as usize } else { 0 });
                std::io::stdout().flush().unwrap();
            }
            Some("stop") => {
                #[cfg(feature = "wgc-lab")]
                if cad { test_process_power(Some(&child.0), false); }
                #[cfg(feature = "wgc-lab")]
                if std::env::var_os("PDE_AGENT_QOS").is_some() { test_process_power(None, false); }
                if let Some(path) = reference.clone().or_else(|| std::env::var_os("PDE_CAD_REFERENCE").filter(|_| cad)) {
                    assert!(child.0.try_wait().unwrap().is_none());
                    let frame = DesktopCapture::new().capture_native(Vec::new()).unwrap();
                    let mut file = std::fs::File::create_new(path).unwrap();
                    file.write_all(&(frame.width as u32).to_le_bytes()).unwrap();
                    file.write_all(&(frame.height as u32).to_le_bytes()).unwrap();
                    file.write_all(&frame.bgra).unwrap();
                }
                break;
            }
            _ => panic!("invalid lab signal"),
        }
    }
    session.stop();
    runtime.shutdown_timeout(Duration::from_secs(2));
    if cad {
        let dir = std::path::PathBuf::from(std::env::var_os("PORTAL_CPU_TEST_DIR").unwrap());
        std::fs::write(dir.join("command.json"), r#"{"id":"shutdown","action":"quit"}"#).unwrap();
        for _ in 0..30 {
            if child.0.try_wait().unwrap().is_some() { break; }
            std::thread::sleep(Duration::from_millis(100));
        }
    }
    ECHO.lock().unwrap().take();
    child.0.stdin.take();
    if let Some(stdout) = child.0.stdout.take() {
        for line in std::io::BufReader::new(stdout).lines() {
            let line = line.unwrap();
            if line.starts_with("PDE-DRAW ") || line.starts_with("PDE-ECHO ") { println!("{line}"); }
        }
    }
}

const W: usize = 1920;
const H: usize = 1080;

#[cfg(feature = "jpeg-xs")]
use crate::rgb;

thread_local! {
    static LAST_DRAW: std::cell::RefCell<Vec<u32>> = const { std::cell::RefCell::new(Vec::new()) };
}

fn motion_info() -> windows::Win32::Graphics::Gdi::BITMAPINFO {
    use windows::Win32::Graphics::Gdi::*;
    BITMAPINFO {
        bmiHeader: BITMAPINFOHEADER {
            biSize: std::mem::size_of::<BITMAPINFOHEADER>() as u32,
            biWidth: W as i32, biHeight: -(H as i32), biPlanes: 1, biBitCount: 32,
            biCompression: BI_RGB.0, ..Default::default()
        }, ..Default::default()
    }
}

// Only the synthetic window in its own disposable fixture process uses this class.
unsafe extern "system" fn retained_proc(hwnd: HWND, msg: u32,
    wp: windows::Win32::Foundation::WPARAM, lp: windows::Win32::Foundation::LPARAM)
    -> windows::Win32::Foundation::LRESULT {
    use windows::Win32::Graphics::Gdi::*;
    if msg == WM_PRINTCLIENT || (msg == WM_PRINT && lp.0 & PRF_CLIENT as isize != 0) {
        LAST_DRAW.with(|slot| {
            let pixels = slot.borrow();
            if pixels.len() == W*H && wp.0 != 0 {
                SetDIBitsToDevice(HDC(wp.0 as _), 0, 0, W as u32, H as u32, 0, 0, 0, H as u32,
                    pixels.as_ptr().cast(), &motion_info(), DIB_RGB_COLORS);
            }
        });
        return windows::Win32::Foundation::LRESULT(0);
    }
    DefWindowProcW(hwnd, msg, wp, lp)
}

fn motion() {
    use windows::Win32::Graphics::Gdi::*;
    let scenes = std::env::var_os("PDE_LIVE_SCENE").map(|path| {
        let data = std::fs::read(path).unwrap();
        let n = W * H;
        assert_eq!(data.len(), 12 * n);
        data.chunks_exact(3 * n).map(|p| (0..n).map(|i|
            u32::from_le_bytes([p[2*n+i], p[n+i], p[i], 0])).collect::<Vec<_>>()).collect::<Vec<_>>()
    });
    let retained = std::env::var("PDE_RETAINED_DRAW").as_deref() == Ok("1");
    let window = TestWindow::create(0, 0, W as i32, H as i32, if retained { 0 } else { 4 }, retained);
    let dc = super::WindowDc::acquire(window.0, std::process::id()).unwrap();
    let info = motion_info();
    let (tx, rx) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines() {
            let Ok(value) = line.unwrap().parse::<u16>() else { break; };
            if tx.send((value, Instant::now())).is_err() { break; }
        }
    });
    let mut pixels = vec![0x00162943u32; W * H];
    let trace = std::env::var("PDE_TRACE_DRAW").as_deref() == Ok("1");
    let mut draws = Vec::with_capacity(1501);
    let start = Instant::now();
    let mut last = 0;
    let mut echo = 0;
    let mut received = None;
    let mut echoes = Vec::new();
    while start.elapsed().as_secs() < 25 {
        match rx.try_recv() {
            Ok((value, at)) => { echo = value; received = Some(at); }
            Err(std::sync::mpsc::TryRecvError::Disconnected) => break,
            Err(std::sync::mpsc::TryRecvError::Empty) => (),
        }
        if retained {
            LAST_DRAW.with(|slot| {
                std::mem::swap(&mut *slot.borrow_mut(), &mut pixels);
                pump();
                std::mem::swap(&mut *slot.borrow_mut(), &mut pixels);
            });
        } else { pump(); }
        let id = (start.elapsed().as_secs_f64() * 60.0) as u32 + 1;
        if id == last {
            std::thread::yield_now();
            continue;
        }
        if let Some(frames) = &scenes { pixels.copy_from_slice(&frames[id as usize % 4]); }
        for row in pixels.chunks_exact_mut(W) {
            let old = last as usize * 11 % (W - 48);
            let new = id as usize * 11 % (W - 48);
            if scenes.is_none() { row[old..old + 48].fill(0x00162943); }
            row[new..new + 48].fill(0x0038bdf8);
        }
        pixels[0] = 0x005a0000 | id;
        pixels[W * H - 1] = 0x00a50000 | id;
        for y in 16..32 {
            for bit in 0..16 {
                let x = y * W + 16 + bit * 16;
                pixels[x..x + 16].fill(if id & (1 << bit) != 0 { 0xffffff } else { 0 });
                pixels[x+256..x+272].fill(if echo & (1 << bit) != 0 { 0xffffff } else { 0 });
            }
        }
        unsafe {
            assert_eq!(SetDIBitsToDevice(dc.1, 0, 0, W as u32, H as u32, 0, 0, 0, H as u32,
                pixels.as_ptr().cast(), &info, DIB_RGB_COLORS), H as i32);
            assert!(GdiFlush().as_bool());
        }
        if trace { draws.push((id, start.elapsed().as_secs_f64() * 1000.)); }
        if let Some(at) = received.take() {
            echoes.push((echo, id, at.elapsed().as_secs_f64() * 1000.));
        }
        last = id;
    }
    if trace && !echoes.is_empty() { println!("PDE-ECHO {}", serde_json::to_string(&echoes).unwrap()); }
    if trace { println!("PDE-DRAW {}", serde_json::to_string(&draws).unwrap()); }
}

pub(crate) fn motion_id(frame: &super::CapturedFrame) -> Option<u16> {
    assert_eq!((frame.width, frame.height), (W, H));
    let p = &frame.bgra;
    let id = u16::from_le_bytes([p[0], p[1]]);
    let end = p.len() - 4;
    let x = id as usize * 11 % (W - 48) + 24;
    let mid = 4 * (W * (H / 2) + x);
    (id > 0 && p[2] == 0x5a && p[end + 2] == 0xa5 && p[..2] == p[end..end + 2]
        && p[mid..mid + 3] == [0xf8, 0xbd, 0x38]).then_some(id)
}

#[test]
#[ignore = "interactive 1080p independent process benchmark, not an end-to-end pass"]
fn independent_motion() {
    let child = Fixture::start("motion");
    child.wait_for(1);
    let mut capture = DesktopCapture::new();
    let read = |cap: &mut DesktopCapture| cap.capture_application(child.0.id(), W, None).unwrap();
    let warmup = Instant::now();
    let mut last = loop {
        let frame = read(&mut capture);
        if let Some(id) = motion_id(&frame) { break id; }
        let p = &frame.bgra;
        assert!(warmup.elapsed().as_secs() < 2,
            "missing initial marker: first={:?}, last={:?}, dims={}x{}",
            &p[..3], &p[p.len()-4..p.len()-1], frame.source_width, frame.source_height);
        std::thread::sleep(Duration::from_millis(5));
    };
    let mut samples = Vec::new();
    let mut gaps = Vec::new();
    let (mut invalid, mut repeat, mut skipped) = (0, 0, 0);
    let mut spare = Vec::with_capacity(W * H * 4);
    let mut rows = Vec::new();
    let start = Instant::now();
    let mut prev = 0.0;
    while start.elapsed().as_secs() < 12 {
        let before = Instant::now();
        let frame = capture.capture_into(child.0.id(), W, None, spare).unwrap();
        let ms = before.elapsed().as_secs_f64() * 1000.;
        let now = start.elapsed().as_secs_f64() * 1000.;
        if now >= 12000. { break; }
        samples.push(ms);
        let marker = motion_id(&frame);
        spare = frame.bgra;
        let Some(id) = marker else { invalid += 1; continue; };
        if id == last { repeat += 1; continue; }
        assert!(id > last, "reordered capture");
        skipped += id - last - 1;
        last = id;
        if prev > 0. { gaps.push(now - prev); }
        prev = now;
        rows.push((id, now, ms));
    }
    assert!(rows.len() > 1, "no motion");
    let p95 = |v: &mut Vec<f64>| {
        v.sort_unstable_by(f64::total_cmp);
        v[(v.len() * 95).div_ceil(100) - 1]
    };
    let gap95 = p95(&mut gaps);
    let pass = rows.len() >= 720 && gap95 <= 20.0 && invalid == 0 && skipped == 0;
    println!("PDE frames={} fps={:.3} read95={:.3} gap95={gap95:.3} invalid={invalid} repeat={repeat} skipped={skipped}",
        rows.len(), rows.len() as f64 / 12., p95(&mut samples));
    println!("PDE-CAPTURE-GATE {}", if pass { "pass" } else { "fail" });
    if let Some(path) = std::env::var_os("PDE_MOTION_CSV") {
        let mut csv = std::fs::File::create_new(path).unwrap();
        writeln!(csv, "id,elapsed_ms,capture_ms").unwrap();
        for (id, now, ms) in rows { writeln!(csv, "{id},{now:.4},{ms:.4}").unwrap(); }
    }
    assert!(pass, "native 1080p motion did not meet the capture gate");
}

#[cfg(feature = "jpeg-xs")]
#[test]
#[ignore = "local synthetic live test; run via scripts/pde_wasm/live.py"]
fn live_motion() {
    use tokio_tungstenite::tungstenite::{accept_hdr, Message};
    use tokio_tungstenite::tungstenite::handshake::server::{Request, Response};
    let origin = std::env::var("PDE_TEST_ORIGIN").expect("use live.py");
    if std::env::var_os("PDE_WEBTRANSPORT").is_some() {
        #[cfg(feature = "xs-webtransport")]
        return webtransport_motion(&origin);
        #[cfg(not(feature = "xs-webtransport"))]
        panic!("build with --features xs-webtransport");
    }
    let addr = if std::env::var_os("PDE_TEST_IPV6").is_some() { "[::1]:0" } else { "127.0.0.1:0" };
    let listener = std::net::TcpListener::bind(addr).unwrap();
    let echo = std::env::var_os("PDE_ECHO").is_some();
    println!("PDE-LIVE {}", listener.local_addr().unwrap().port());
    std::io::stdout().flush().unwrap();
    let paths: usize = std::env::var("PDE_PATHS").map_or(1, |s| s.parse().unwrap());
    assert!(matches!(paths, 1 | 2 | 4));
    let mut sockets = Vec::with_capacity(paths);
    let mut echo_socket = None;
    for index in 0..paths + usize::from(echo) {
        let is_echo = echo && index == 0;
        let path = if is_echo { "/echo" } else { "/motion" };
        let (socket, _) = listener.accept().unwrap();
        socket.set_nodelay(true).unwrap();
        socket.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
        socket.set_write_timeout(Some(Duration::from_secs(5))).unwrap();
        let ws = accept_hdr(socket, |req: &Request, res: Response| {
            if req.uri().path() != path || req.headers().get("Origin").and_then(|h| h.to_str().ok()) != Some(&origin) {
                return Err(Response::builder().status(403).body(None).unwrap());
            }
            Ok(res)
        }).unwrap();
        if is_echo { echo_socket = Some(ws); } else { sockets.push(ws); }
    }
    drop(listener);
    if paths > 1 { return parallel_motion(sockets, echo_socket); }
    let mut ws = sockets.pop().unwrap();
    let chunk = if std::env::var_os("PDE_RGB").is_some() {
        W * H * 17 / 4 + 4
    } else {
        let n = std::env::var("PDE_CHUNK_BYTES").ok().map(|s| s.parse::<usize>().unwrap()).unwrap_or(1_296_004);
        assert!((8192..=1_296_004).contains(&n));
        n
    };
    let mut report = send_motion(echo_socket, |packet| {
        if packet.len() <= chunk {
            ws.send(Message::Binary(packet)).unwrap();
        } else {
            for part in packet.chunks(chunk) {
                ws.send(Message::Binary(part.to_vec())).unwrap();
            }
        }
    });
    report["chunk"] = chunk.into();
    ws.send(Message::Text(report.to_string())).unwrap();
    let _ = ws.close(None);
}

// Split the encoded bytes, never the picture. Each write waits for all
// sockets, so a slow connection cannot build a queue of obsolete frames.
#[cfg(feature = "jpeg-xs")]
type LocalWs = tokio_tungstenite::tungstenite::WebSocket<std::net::TcpStream>;

#[cfg(feature = "jpeg-xs")]
fn parallel_motion(sockets: Vec<LocalWs>, echo: Option<LocalWs>) {
    use std::sync::{mpsc, Arc};
    use tokio_tungstenite::tungstenite::Message;
    let paths = sockets.len();
    let (done, acknowledgements) = mpsc::channel();
    let mut writers = Vec::new();
    let mut workers = Vec::new();
    for (index, mut ws) in sockets.into_iter().enumerate() {
        let (tx, rx) = mpsc::sync_channel::<Arc<Vec<u8>>>(0);
        let ack = done.clone();
        writers.push(tx);
        workers.push(std::thread::spawn(move || {
            while let Ok(frame) = rx.recv() {
                let size = frame.len() - 4;
                let offset = 4 + index * size / paths;
                let end = 4 + (index + 1) * size / paths;
                let mut bytes = Vec::with_capacity(end - offset + 9);
                bytes.extend_from_slice(&frame[..4]);
                bytes.push(index as u8);
                bytes.extend_from_slice(&(size as u32).to_le_bytes());
                bytes.extend_from_slice(&frame[offset..end]);
                ws.send(Message::Binary(bytes)).unwrap();
                ack.send(()).unwrap();
            }
            ws
        }));
    }
    let report = send_motion(echo, |packet| {
        let frame = Arc::new(packet);
        for writer in &writers { writer.send(frame.clone()).unwrap(); }
        for _ in 0..paths {
            acknowledgements.recv_timeout(Duration::from_secs(6)).unwrap();
        }
    });
    drop(writers);
    for (i, worker) in workers.into_iter().enumerate() {
        let mut ws = worker.join().unwrap();
        let text = if i == 0 { report.to_string() } else { "done".into() };
        ws.send(Message::Text(text)).unwrap();
        let _ = ws.close(None);
    }
}

#[cfg(feature = "xs-webtransport")]
fn webtransport_motion(origin: &str) {
    use wtransport::{config::IpBindConfig, tls::Sha256DigestFmt, Endpoint, Identity, ServerConfig};
    let runtime = tokio::runtime::Builder::new_multi_thread().worker_threads(2).enable_all().build().unwrap();
    let ip = if std::env::var_os("PDE_TEST_IPV6").is_some() { IpBindConfig::LocalV6 } else { IpBindConfig::LocalV4 };
    let identity = Identity::self_signed(["localhost", "127.0.0.1", "::1"]).unwrap();
    let digest = identity.certificate_chain().as_slice()[0].hash().fmt(Sha256DigestFmt::BytesArray);
    let config = ServerConfig::builder().with_bind_config(ip, 0).with_identity(identity)
        .max_idle_timeout(Some(Duration::from_secs(20))).unwrap().allow_migration(false).build();
    let (endpoint, connection, mut stream) = runtime.block_on(async {
        let endpoint = Endpoint::server(config).unwrap();
        println!("PDE-LIVE {} {}", endpoint.local_addr().unwrap().port(), digest);
        std::io::stdout().flush().unwrap();
        tokio::time::timeout(Duration::from_secs(30), async {
            let request = endpoint.accept().await.await.unwrap();
            if request.path() != "/motion" || request.origin() != Some(origin) {
                request.forbidden().await;
                panic!("unexpected benchmark origin or path");
            }
            let connection = request.accept().await.unwrap();
            let stream = connection.open_uni().await.unwrap().await.unwrap();
            (endpoint, connection, stream)
        }).await.expect("WebTransport connection timed out")
    });
    let report = send_motion(None, |packet| {
        runtime.block_on(async {
            tokio::time::timeout(Duration::from_secs(5), async {
                stream.write_all(&(packet.len() as u32).to_le_bytes()).await.unwrap();
                stream.write_all(&packet).await.unwrap();
            }).await.expect("WebTransport send timed out");
        });
    });
    runtime.block_on(async {
        let data = report.to_string();
        stream.write_all(&0u32.to_le_bytes()).await.unwrap();
        stream.write_all(data.as_bytes()).await.unwrap();
        stream.finish().await.unwrap();
        let _ = tokio::time::timeout(Duration::from_secs(3), connection.closed()).await;
    });
    drop(endpoint);
}

#[cfg(feature = "jpeg-xs")]
fn send_motion(echo: Option<LocalWs>, mut send: impl FnMut(Vec<u8>)) -> serde_json::Value {
    if let Ok(path) = std::env::var("PDE_TEST_STREAM") {
        let data = std::fs::read(path).unwrap();
        assert_eq!(data.len(), 4 * 1_296_000);
        let start = Instant::now();
        let mut writes = Vec::new();
        for id in 0..120u32 {
            let offset = (id as usize % 4) * 1_296_000;
            let mut packet = Vec::with_capacity(1_296_004);
            packet.extend_from_slice(&id.to_le_bytes());
            packet.extend_from_slice(&data[offset..offset + 1_296_000]);
            let before = Instant::now();
            send(packet);
            writes.push(before.elapsed().as_secs_f64() * 1000.);
        }
        return serde_json::json!({
            "writes":writes,"seconds":start.elapsed().as_secs_f64()
        });
    }
    use crate::jpeg_xs::{latest, run_encoder, Raw};
    let mut child = Fixture::spawn("motion", true);
    let output = child.0.stdout.take().unwrap();
    let draw_trace = std::thread::spawn(move || {
        let mut draws = None;
        for line in std::io::BufReader::new(output).lines() {
            let line = line.unwrap();
            if let Some(json) = line.strip_prefix("PDE-DRAW ") {
                draws = Some(serde_json::from_str::<Vec<(u32, f64)>>(json).unwrap());
            }
        }
        draws.expect("no draw timestamps from synthetic process")
    });
    child.wait_for(1);
    let pid = child.0.id();
    let input = echo.map(|mut socket| {
        let mut stdin = child.0.stdin.take().unwrap();
        std::thread::spawn(move || {
            use tokio_tungstenite::tungstenite::Message;
            for id in 1..=60u16 {
                let Message::Binary(bytes) = socket.read().unwrap() else { panic!("expected test input"); };
                assert_eq!(bytes, id.to_le_bytes());
                writeln!(stdin, "{id}").unwrap();
            }
            stdin
        })
    });
    let (raw_tx, raw_rx) = latest();
    let (packet_tx, packet_rx) = latest();
    let reuse = std::env::var_os("PDE_REUSE").is_some();
    let (spare_tx, spare_rx) = std::sync::mpsc::sync_channel(3);
    let coder = std::thread::spawn(move || {
        if std::env::var_os("PDE_RGB").is_none() { return run_encoder(raw_rx, packet_tx); }
        let mut enc = rgb::Encoder::new();
        if std::env::var_os("PDE_LZ4").is_some() { enc.enable_lz4(); }
        crate::jpeg_xs::run_encoder_with(raw_rx, packet_tx, |raw| {
            assert_eq!((raw.frame.source_width, raw.frame.source_height), (W, H));
            let packet = enc.packet(raw.id, &raw.frame.bgra)?;
            if reuse {
                // A full spare pool or a stopped reader must never stall encoding.
                let _ = spare_tx.try_send(std::mem::take(&mut raw.frame.bgra));
            }
            Ok(packet)
        })
    });
    let mut sent = 0;
    let mut stats = Vec::new();
    let start = Instant::now();
    let producer = std::thread::spawn(move || {
        let mut capture = DesktopCapture::new();
        let (mut last, mut invalid, mut duplicate, mut replaced) = (0, 0, 0, 0);
        let mut raw = Vec::new();
        let mut spare = Vec::new();
        let mut reused = 0;
        while start.elapsed().as_secs() < 14 {
            let before = Instant::now();
            let frame = if reuse {
                if spare.capacity() == 0 { spare = spare_rx.try_recv().unwrap_or_default(); }
                if spare.capacity() >= 4 * W * H { reused += 1; }
                capture.capture_into(pid, W, None, std::mem::take(&mut spare)).unwrap()
            } else {
                capture.capture_application(pid, W, None).unwrap()
            };
            let captured = Instant::now();
            let read_ms = before.elapsed().as_secs_f64() * 1000.;
            let Some(id) = motion_id(&frame) else {
                invalid += 1;
                if reuse { spare = frame.bgra; }
                continue;
            };
            if id == last {
                duplicate += 1;
                if reuse { spare = frame.bgra; }
                continue;
            }
            assert!(id > last);
            last = id;
            raw.push((id, start.elapsed().as_secs_f64() * 1000., read_ms));
            replaced += raw_tx.offer(Raw { id: id.into(), frame, read_ms, captured }).unwrap() as usize;
        }
        (invalid, duplicate, replaced, raw, reused)
    });
    while let Some(item) = packet_rx.next() {
        let size = item.packet.len();
        let write = Instant::now();
        send(item.packet);
        let write_ms = write.elapsed().as_secs_f64() * 1000.;
        sent += 1;
        stats.push((item.id, start.elapsed().as_secs_f64()*1000., item.read_ms,
            item.encode_ms, write_ms, item.captured.elapsed().as_secs_f64()*1000., size));
    }
    let (invalid, duplicate, raw_drops, raw, reused) = producer.join().unwrap();
    let packet_drops = coder.join().unwrap().unwrap();
    if let Some(reader) = input { drop(reader.join().unwrap()); }
    drop(child);
    let draws = draw_trace.join().unwrap();
    assert_eq!(raw.len(), sent + raw_drops + packet_drops);
    serde_json::json!({
        "draws":draws, "raw":raw, "rawDrops":raw_drops, "packetDrops":packet_drops,
        "sent":sent, "invalid":invalid, "duplicates":duplicate, "samples":stats, "reused":reused
    })
}
