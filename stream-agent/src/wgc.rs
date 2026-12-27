//! Opt-in WGC client-area capture on a WARP device. Never capture a monitor.
use std::sync::mpsc::{sync_channel, Receiver, SyncSender};
use std::time::{Duration, Instant};
use windows::core::{factory, Error, Interface, Result};
use windows::Foundation::{EventRegistrationToken, TimeSpan, TypedEventHandler};
use windows::Graphics::Capture::{Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession};
use windows::Graphics::DirectX::{Direct3D11::IDirect3DDevice, DirectXPixelFormat};
use windows::Win32::Foundation::{E_FAIL, HMODULE, HWND, RECT};
use windows::Win32::Graphics::Dwm::{
    DwmGetWindowAttribute, DwmSetWindowAttribute, DWM_WINDOW_CORNER_PREFERENCE,
    DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_DONOTROUND,
};
use windows::Win32::UI::WindowsAndMessaging::{GetWindowRect, GetWindowThreadProcessId};
use windows::Win32::Graphics::Direct3D::D3D_DRIVER_TYPE_WARP;
use windows::Win32::Graphics::Direct3D11::*;
use windows::Win32::Graphics::Dxgi::IDXGIDevice;
use windows::Win32::System::LibraryLoader::{GetModuleHandleExW, GET_MODULE_HANDLE_EX_FLAG_PIN};
use windows::Win32::System::WinRT::{
    Direct3D11::{CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess},
    Graphics::Capture::IGraphicsCaptureItemInterop, RoInitialize, RoUninitialize, RO_INIT_MULTITHREADED,
};

struct Apartment;

impl Drop for Apartment {
    fn drop(&mut self) { unsafe { RoUninitialize(); } }
}

struct Reader {
    session: GraphicsCaptureSession,
    pool: Direct3D11CaptureFramePool,
    device: ID3D11Device,
    context: ID3D11DeviceContext,
    staging: Option<ID3D11Texture2D>,
    size: (u32, u32),
    visible_crop: Option<((u32, u32), D3D11_BOX)>,
    registration: Option<EventRegistrationToken>,
    last_rel_time: Option<i64>,
    #[cfg(test)]
    last_time: Option<i64>,
    #[cfg(all(test, feature = "wgc-lab"))]
    sample: Option<(Instant, i64)>,
    _apartment: Apartment,
}

impl Drop for Reader {
    fn drop(&mut self) {
        if let Some(token) = self.registration.take() {
            let _ = self.pool.RemoveFrameArrived(token);
        }
        let _ = self.session.Close();
        let _ = self.pool.Close();
    }
}

impl Reader {
    fn open(hwnd: HWND, notify: Option<SyncSender<()>>) -> Result<Self> {
        unsafe { RoInitialize(RO_INIT_MULTITHREADED)?; }
        let apartment = Apartment;
        let interop: IGraphicsCaptureItemInterop = factory::<GraphicsCaptureItem, _>()?;
        // A worker can release its last apartment before WGC's
        // asynchronous teardown finishes (GraphicsCapture.dll_unloaded).
        let mut module = HMODULE::default();
        unsafe {
            GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN,
                windows::core::w!("GraphicsCapture.dll"), &mut module)?;
        }
        let item: GraphicsCaptureItem = unsafe {
            interop.CreateForWindow(hwnd).map_err(|e| Error::new(e.code(), format!("CreateForWindow(hwnd={:?}): {}", hwnd.0, e.message())))?
        };
        let size = item.Size().map_err(|e| Error::new(e.code(), format!("item.Size(hwnd={:?}): {}", hwnd.0, e.message())))?;
        // Bound non-client borders too, before allocating the capture pool.
        if !(1..=4096).contains(&size.Width) || !(1..=2160).contains(&size.Height) {
            return Err(Error::new(E_FAIL, format!("WGC window outside surface budget ({}x{})", size.Width, size.Height)));
        }
        let (mut device, mut context) = (None, None);
        unsafe {
            D3D11CreateDevice(None, D3D_DRIVER_TYPE_WARP, HMODULE::default(),
                D3D11_CREATE_DEVICE_BGRA_SUPPORT, None, D3D11_SDK_VERSION,
                Some(&mut device), None, Some(&mut context))?;
        }
        let device = device.ok_or_else(|| Error::new(E_FAIL, "No WARP device"))?;
        let context = context.ok_or_else(|| Error::new(E_FAIL, "No WARP context"))?;
        let dxgi: IDXGIDevice = device.cast()?;
        let winrt: IDirect3DDevice = unsafe { CreateDirect3D11DeviceFromDXGIDevice(&dxgi)? }.cast()?;
        let buffers = if cfg!(all(test, feature = "wgc-lab"))
            && std::env::var_os("PDE_WGC_ONE_BUFFER").is_some() { 1 } else { 2 };
        let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
            &winrt, DirectXPixelFormat::B8G8R8A8UIntNormalized, buffers, size)
            .map_err(|e| Error::new(e.code(), format!("CreateFreeThreaded({}x{}): {}", size.Width, size.Height, e.message())))?;
        let session = pool.CreateCaptureSession(&item)
            .map_err(|e| Error::new(e.code(), format!("CreateCaptureSession: {}", e.message())))?;
        let mut reader = Self {
            session, pool, device, context, registration: None, staging: None, visible_crop: None,
            last_rel_time: None,
            #[cfg(test)]
            last_time: None,
            #[cfg(all(test, feature = "wgc-lab"))]
            sample: None,
            size: (size.Width as u32, size.Height as u32), _apartment: apartment,
        };
        if crate::capabilities::supports_wgc_cursor_toggle(crate::capabilities::windows_build_number()) {
            reader.session.SetIsCursorCaptureEnabled(false)?;
        }
        if crate::capabilities::supports_wgc_borderless(crate::capabilities::windows_build_number())
            && std::env::var("PORTAL_STREAM_WGC_BORDERLESS").as_deref() != Ok("0")
        {
            if let Err(err) = reader.session.SetIsBorderRequired(false) {
                tracing::info!(%err, "WGC borderless capture unavailable in current session, keeping default border");
            }
        }
        if let Some(sender) = notify {
            let handler = TypedEventHandler::new(move |_, _| {
                // Coalesce notifications, never access the texture from a callback.
                let _ = sender.try_send(());
                Ok(())
            });
            reader.registration = Some(reader.pool.FrameArrived(&handler)?);
        }
        let request_immediate = !cfg!(test) || std::env::var_os("PDE_WGC").is_none()
            || std::env::var_os("PDE_WGC_IMMEDIATE").is_some();
        if request_immediate && reader.session.MinUpdateInterval().is_ok() {
            reader.session.SetMinUpdateInterval(TimeSpan { Duration: 0 })?;
        }
        let interval = reader.session.MinUpdateInterval().map(|v| v.Duration).unwrap_or(-1);
        #[cfg(test)]
        println!("PDE-WGC-CLOCK {} {} {buffers}", reader.registration.is_some() as u8, interval);
        tracing::info!(interval_100ns = interval, "Starting WGC window capture with WARP");
        reader.session.StartCapture()?;
        Ok(reader)
    }

    fn next(&mut self, client: &D3D11_BOX) -> Result<bool> {
        let mut latest = match self.pool.TryGetNextFrame() {
            Ok(frame) => frame,
            Err(e) if e.code().0 == 0 || e.code() == windows::Win32::Foundation::E_POINTER => return Ok(false),
            Err(e) => return Err(e),
        };
        // Drain older queued frames so idle-backoff wake-ups and fast bursts copy the newest picture.
        loop {
            match self.pool.TryGetNextFrame() {
                Ok(newer) => {
                    let _ = latest.Close();
                    latest = newer;
                }
                Err(e) if e.code().0 == 0 || e.code() == windows::Win32::Foundation::E_POINTER => break,
                Err(_) => break,
            }
        }
        let result = self.copy_frame(&latest, client);
        let closed = latest.Close();
        result.and_then(|value| closed.map(|_| value))
    }

    fn copy_frame(&mut self, frame: &windows::Graphics::Capture::Direct3D11CaptureFrame,
                  client: &D3D11_BOX) -> Result<bool> {
        let size = frame.ContentSize()?;
        let rel_time = frame.SystemRelativeTime().ok().map(|t| t.Duration);
        if self.staging.is_some() && rel_time.is_some() && rel_time == self.last_rel_time {
            return Ok(false);
        }
        if let Some(t) = rel_time {
            self.last_rel_time = Some(t);
        }
        #[cfg(test)]
        if self.size.0 >= 1920 {
            let time = frame.SystemRelativeTime()?.Duration;
            #[cfg(feature = "wgc-lab")]
            {
                use windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};
                let (mut counter, mut frequency) = (0, 0);
                let fetched = Instant::now();
                unsafe {
                    QueryPerformanceCounter(&mut counter)?;
                    QueryPerformanceFrequency(&mut frequency)?;
                }
                let now = i128::from(counter) * 10_000_000 / i128::from(frequency);
                self.sample = Some((fetched, (now - i128::from(time)) as i64));
                println!("PDE-WGC-AGE {}", now - i128::from(time));
            }
            if let Some(previous) = self.last_time.replace(time) {
                println!("PDE-WGC-GAP {}", time - previous);
            }
        }
        // The pool texture can include invisible resize borders while the
        // first frame's ContentSize is the exact DWM visible rectangle.
        let content = (size.Width as u32, size.Height as u32);
        let client = if content == self.size {
            client
        } else if let Some((_, crop)) = self.visible_crop.as_ref().filter(|(visible, _)| *visible == content) {
            crop
        } else {
            return Err(Error::new(E_FAIL, format!("WGC content size changed: pool={:?} content={content:?}", self.size)));
        };
        let surface: IDirect3DDxgiInterfaceAccess = frame.Surface()?.cast()?;
        let source: ID3D11Texture2D = unsafe { surface.GetInterface()? };
        let mut desc = D3D11_TEXTURE2D_DESC::default();
        unsafe { source.GetDesc(&mut desc); }
        if (desc.Width, desc.Height) != self.size {
            return Err(Error::new(E_FAIL, "WGC texture dimensions changed"));
        }
        // The layer owns a fixed client rectangle for the lifetime of this reader.
        if client.left >= client.right || client.top >= client.bottom
            || client.right > desc.Width || client.bottom > desc.Height
            || client.right > content.0 || client.bottom > content.1 {
            return Err(Error::new(E_FAIL, "WGC client outside source texture"));
        }
        if self.staging.is_none() {
            desc.Width = client.right - client.left;
            desc.Height = client.bottom - client.top;
            desc.Usage = D3D11_USAGE_STAGING;
            desc.BindFlags = 0;
            desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ.0 as u32;
            desc.MiscFlags = 0;
            unsafe { self.device.CreateTexture2D(&desc, None, Some(&mut self.staging))?; }
        }
        let staging = self.staging.as_ref().ok_or_else(|| Error::new(E_FAIL, "Missing WARP staging texture"))?;
        unsafe {
            self.context.CopySubresourceRegion(staging, 0, 0, 0, 0, &source, 0, Some(client));
        }
        Ok(true)
    }
}

// Idle windows normally stop emitting frames. Only re-open after a sustained
// burst, and disarm until the replacement itself has shown sustained activity.
#[derive(Default)]
struct Activity {
    last: Option<Instant>,
    burst: u8,
    fast: u8,
}

impl Activity {
    fn arrived(&mut self, now: Instant) {
        let gap = self.last.map(|t| now.duration_since(t)).unwrap_or(Duration::MAX);
        self.burst = if gap <= Duration::from_millis(100) { self.burst.saturating_add(1) } else { 1 };
        self.fast = if gap <= Duration::from_millis(50) { self.fast.saturating_add(1) } else { 1 };
        self.last = Some(now);
    }

    fn silence(&self, now: Instant) -> Option<Duration> {
        let elapsed = now.duration_since(self.last?);
        let threshold = if self.fast >= 30 { 250 } else { 750 };
        (self.burst >= 12 && elapsed >= Duration::from_millis(threshold)).then_some(elapsed)
    }
}

#[test]
fn idle_windows_do_not_loop_through_recovery() {
    let start = Instant::now();
    let mut stream = Activity::default();
    for n in 0..20 {
        stream.arrived(start + Duration::from_secs(n));
    }
    assert!(stream.silence(start + Duration::from_secs(30)).is_none());
    for n in 1..=12 {
        stream.arrived(start + Duration::from_millis(30000 + n * 20));
    }
    assert!(stream.silence(start + Duration::from_millis(30989)).is_none());
    assert!(stream.silence(start + Duration::from_millis(30990)).is_some());
    for n in 13..=30 {
        stream.arrived(start + Duration::from_millis(30000 + n * 20));
    }
    assert!(stream.silence(start + Duration::from_millis(30849)).is_none());
    assert_eq!(stream.silence(start + Duration::from_millis(30850)), Some(Duration::from_millis(250)));
    stream.arrived(start + Duration::from_secs(32));
    assert!(stream.silence(start + Duration::from_secs(60)).is_none());
}

struct Layer {
    hwnd: HWND,
    client: RECT,
    reader: Reader,
    source: D3D11_BOX,
    offset: (usize, usize),
    activity: Activity,
    #[cfg(test)]
    interrupted: Option<Instant>,
}

fn client_crop(outer: RECT, r: RECT) -> D3D11_BOX {
    D3D11_BOX {
        left: (r.left-outer.left) as u32, right: (r.right-outer.left) as u32,
        top: (r.top-outer.top) as u32, bottom: (r.bottom-outer.top) as u32, front: 0, back: 1,
    }
}

fn contains_rect(outer: RECT, r: RECT) -> bool {
    r.left < r.right && r.top < r.bottom && r.left >= outer.left && r.top >= outer.top
        && r.right <= outer.right && r.bottom <= outer.bottom
}

fn surface_matches(size: (u32, u32), outer: RECT, client: RECT) -> bool {
    contains_rect(outer, client) && size == (outer.right.abs_diff(outer.left), outer.bottom.abs_diff(outer.top))
}

#[test]
fn wgc_surface_requires_exact_size_and_contained_client() {
    let client = RECT { left: 0, top: 0, right: 1920, bottom: 1040 };
    let window = RECT { left: -8, top: -8, right: 1928, bottom: 1048 };
    assert!(surface_matches((1920, 1040), client, client));
    assert!(!surface_matches((1936, 1056), client, client));
    assert!(surface_matches((1936, 1056), window, client));
    assert!(!surface_matches((1936, 1055), window, client));
    assert!(!surface_matches((1936, 1056), window, RECT { left: -9, ..client }));
    assert!(!surface_matches((1936, 1056), window, RECT { bottom: 0, ..client }));
}

#[test]
fn ansys_client_uses_frame_origin_not_pool_origin() {
    let visible = RECT { left: 247, top: 28, right: 1257, bottom: 789 };
    let client = RECT { left: 248, top: 59, right: 1256, bottom: 788 };
    let crop = client_crop(visible, client);
    assert_eq!((crop.left, crop.top, crop.right, crop.bottom), (1, 31, 1009, 760));
}

impl Layer {
    fn open(hwnd: HWND, r: RECT, bounds: RECT, notify: Option<SyncSender<()>>) -> std::result::Result<Self, String> {
        let mut outer = RECT::default();
        unsafe {
            DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS,
                (&mut outer as *mut RECT).cast(), std::mem::size_of::<RECT>() as u32)
                .map_err(|e| e.to_string())?;
        }
        let (width, height) = (r.right-r.left, r.bottom-r.top);
        if !(1..=2560).contains(&width) || !(1..=1600).contains(&height) || !contains_rect(bounds, r) {
            return Err(format!("Invalid WGC layer hwnd={:?} client={r:?} bounds={bounds:?}", hwnd.0));
        }
        let mut reader = Reader::open(hwnd, notify)
            .map_err(|e| format!("WGC open hwnd={:?} rect=({},{},{},{}): {e}", hwnd.0, r.left, r.top, r.right, r.bottom))?;
        // Server 2022 WARP can include invisible resize margins. Never infer a
        // symmetric inset: map the client only against an exact measured surface.
        if !surface_matches(reader.size, outer, r) {
            let mut window = RECT::default();
            unsafe { GetWindowRect(hwnd, &mut window) }
                .map_err(|e| format!("GetWindowRect(hwnd={:?}): {e}", hwnd.0))?;
            // Maximized custom-frame windows (e.g. COMSOL/Java) can report client bounds
            // matching GetWindowRect (-8,-8..1928,1047) outside the monitor-clipped DWM frame.
            if !contains_rect(window, outer) || !surface_matches(reader.size, window, r) {
                return Err(format!("Invalid WGC {:?} hwnd={:?} frame {outer:?} window {window:?} client {r:?}", reader.size, hwnd.0));
            }
            let vis = RECT {
                left: r.left.max(outer.left),
                top: r.top.max(outer.top),
                right: r.right.min(outer.right),
                bottom: r.bottom.min(outer.bottom),
            };
            if vis.left < vis.right && vis.top < vis.bottom {
                reader.visible_crop = Some((
                    (outer.right.abs_diff(outer.left), outer.bottom.abs_diff(outer.top)),
                    client_crop(outer, vis),
                ));
            }
            tracing::info!(?hwnd, ?window, ?outer, client = ?r, "WGC matched physical window bounds");
            outer = window;
        }
        let source = client_crop(outer, r);
        #[cfg(test)]
        println!("PDE-WGC WARP {:?} client {:?} client-only", reader.size, (source.left, source.top, width, height));
        let offset = ((r.left-bounds.left) as usize, (r.top-bounds.top) as usize);
        Ok(Self {
            hwnd, client: r, reader, source, offset, activity: Activity::default(),
            #[cfg(test)]
            interrupted: None,
        })
    }

    // The staging texture remains valid while a window is idle. Compose
    // directly into the outgoing image instead of caching a second CPU copy.
    fn compose(&self, dest: &mut [u8], width: usize, height: usize) -> Result<()> {
        let w = (self.source.right - self.source.left) as usize;
        let h = (self.source.bottom - self.source.top) as usize;
        let (left, top) = self.offset;
        if w == 0 || h == 0 || left.saturating_add(w) > width
            || top.saturating_add(h) > height || dest.len() != width*height*4 {
            return Err(Error::new(E_FAIL, "Invalid WGC composition bounds"));
        }
        let staging = self.reader.staging.as_ref().ok_or_else(|| Error::new(E_FAIL, "Missing WGC layer"))?;
        let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
        let context = &self.reader.context;
        unsafe {
            context.Map(staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped))?;
            let pitch = mapped.RowPitch as usize;
            let valid = pitch >= w*4 && !mapped.pData.is_null();
            if valid {
                let src = mapped.pData.cast::<u8>();
                let dst = dest.as_mut_ptr().add((top*width+left)*4);
                if pitch == w*4 && width == w {
                    std::ptr::copy_nonoverlapping(src, dst, h*pitch);
                } else {
                    for i in 0..h {
                        std::ptr::copy_nonoverlapping(src.add(i*pitch), dst.add(i*width*4), w*4);
                    }
                }
            }
            context.Unmap(staging, 0);
            if !valid { return Err(Error::new(E_FAIL, "Invalid WARP mapping")); }
        }
        Ok(())
    }
}

struct CornerOverride {
    hwnd: HWND,
    pid: u32,
    original: DWM_WINDOW_CORNER_PREFERENCE,
}

impl CornerOverride {
    fn owned(hwnd: HWND, pid: u32) -> bool {
        let mut owner = 0;
        unsafe { GetWindowThreadProcessId(hwnd, Some(&mut owner)); }
        owner != 0 && owner == pid
    }

    fn read(hwnd: HWND) -> Result<DWM_WINDOW_CORNER_PREFERENCE> {
        let mut value = DWM_WINDOW_CORNER_PREFERENCE::default();
        unsafe {
            DwmGetWindowAttribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                std::ptr::addr_of_mut!(value).cast(), std::mem::size_of_val(&value) as u32)?;
        }
        Ok(value)
    }

    fn set(&self, value: DWM_WINDOW_CORNER_PREFERENCE) -> Result<()> {
        if !Self::owned(self.hwnd, self.pid) {
            return Err(Error::new(E_FAIL, "Window owner changed"));
        }
        unsafe {
            DwmSetWindowAttribute(self.hwnd, DWMWA_WINDOW_CORNER_PREFERENCE,
                std::ptr::addr_of!(value).cast(), std::mem::size_of_val(&value) as u32)
        }
    }

    fn apply(hwnd: HWND, pid: u32) -> Result<Self> {
        let guard = Self { hwnd, pid, original: Self::read(hwnd)? };
        if guard.original != DWMWCP_DONOTROUND {
            guard.set(DWMWCP_DONOTROUND)?;
            if Self::read(hwnd)? != DWMWCP_DONOTROUND {
                return Err(Error::new(E_FAIL, "Window corner request was not applied"));
            }
        }
        Ok(guard)
    }
}

impl Drop for CornerOverride {
    fn drop(&mut self) {
        if self.original != DWMWCP_DONOTROUND && Self::owned(self.hwnd, self.pid)
            && matches!(Self::read(self.hwnd), Ok(DWMWCP_DONOTROUND)) {
            if let Err(err) = self.set(self.original) {
                eprintln!("WGC could not restore window corners: {err}");
            }
        }
    }
}

#[cfg(test)]
pub(super) fn check_corner_restore(hwnd: HWND, pid: u32) {
    let before = CornerOverride::read(hwnd).unwrap();
    assert_ne!(before, DWMWCP_DONOTROUND);
    assert!(CornerOverride::apply(hwnd, std::process::id()).is_err());
    assert_eq!(CornerOverride::read(hwnd).unwrap(), before);
    let fail_during_setup = || -> Result<()> {
        let _guard = CornerOverride::apply(hwnd, pid)?;
        assert_eq!(CornerOverride::read(hwnd)?, DWMWCP_DONOTROUND);
        Err(Error::new(E_FAIL, "Test setup failure"))
    };
    assert!(fail_during_setup().is_err());
    assert_eq!(CornerOverride::read(hwnd).unwrap(), before);
    let reader = WindowReader::open().unwrap();
    assert_eq!(CornerOverride::read(hwnd).unwrap(), DWMWCP_DONOTROUND);
    drop(reader);
    assert_eq!(CornerOverride::read(hwnd).unwrap(), before);
}

pub(crate) enum WaitOutcome {
    Arrived,
    Timeout,
    Polling,
}

pub(crate) struct WindowReader {
    layout: crate::app_window::AppWindows,
    pid: u32,
    layers: Vec<Layer>,
    sender: Option<SyncSender<()>>,
    wake: Option<Receiver<()>>,
    waiting_since: Option<Instant>,
    last_layout_check: Instant,
    spare: Vec<u8>,
    corners: Option<CornerOverride>,
    #[cfg(test)]
    interrupt_once: bool,
}

// Keep small tool strips in the output. Route the entire layout to the
// compositor instead of dropping a layer or repeatedly opening an invalid item.
fn needs_gdi_overlay(is_main: bool, r: RECT) -> bool {
    !is_main && (r.right.saturating_sub(r.left) <= 32 || r.bottom.saturating_sub(r.top) <= 32)
}

#[test]
fn autocad_strip_uses_whole_layout_fallback() {
    let strip = RECT { left: 396, top: 996, right: 1439, bottom: 1023 };
    assert!(needs_gdi_overlay(false, strip));
    assert!(!needs_gdi_overlay(true, strip));
    assert!(!needs_gdi_overlay(false, RECT { bottom: 1096, ..strip }));
}

fn check_layout(layout: &crate::app_window::AppWindows) -> std::result::Result<(), String> {
    let r = layout.rect;
    if !(64..=2560).contains(&r.right.saturating_sub(r.left))
        || !(64..=1600).contains(&r.bottom.saturating_sub(r.top))
        || layout.back_to_front().count() > 4 {
        return Err("WGC layout outside native RGB budget".into());
    }
    Ok(())
}

impl WindowReader {
    // Only the video caller has a full GDI compositor to fall back to.
    pub fn open_video() -> std::result::Result<Self, String> {
        let _dpi = crate::app_window::PhysicalPixels::enter().ok_or("DPI unavailable")?;
        if let Some(layout) = crate::app_window::target_pid().and_then(crate::app_window::for_process) {
            for (hwnd, rect) in layout.back_to_front() {
                if needs_gdi_overlay(hwnd == layout.main, rect) {
                    return Err(format!("WGC thin overlay hwnd={:?} client={rect:?}; use GDI composition", hwnd.0));
                }
            }
        }
        Self::open()
    }

    pub fn open() -> std::result::Result<Self, String> {
        let pid = crate::app_window::target_pid().ok_or("WGC needs a target")?;
        let start = Instant::now();
        loop {
            match Self::try_open(pid) {
                Err(_) if start.elapsed() < Duration::from_millis(800) => {
                    std::thread::sleep(Duration::from_millis(32));
                }
                result => return result,
            }
        }
    }

    fn try_open(pid: u32) -> std::result::Result<Self, String> {
        let _dpi = crate::app_window::PhysicalPixels::enter().ok_or("DPI unavailable")?;
        let layout = crate::app_window::for_process(pid).ok_or("No application window")?;
        check_layout(&layout)?;
        let corners = if std::env::var("PORTAL_STREAM_RECTANGULAR_CLIENT").as_deref() == Ok("1") {
            Some(CornerOverride::apply(layout.main, pid).map_err(|e| format!("WGC client corners: {e}"))?)
        } else { None };
        #[cfg(test)]
        if std::env::var_os("PDE_SQUARE_FIXTURE").is_some() {
            let value = DWMWCP_DONOTROUND;
            unsafe {
                DwmSetWindowAttribute(layout.main, DWMWA_WINDOW_CORNER_PREFERENCE,
                    std::ptr::addr_of!(value).cast(), std::mem::size_of_val(&value) as u32)
                    .map_err(|e| format!("Test window corner mode: {e}"))?;
            }
        }
        let r = layout.rect;
        let events = !cfg!(test) || std::env::var_os("PDE_WGC_EVENTS").is_some()
            || std::env::var_os("PDE_WGC").is_none();
        let (sender, wake) = if events {
            let (tx, rx) = sync_channel(1);
            (Some(tx), Some(rx))
        } else { (None, None) };
        let layers = layout.back_to_front().map(|(hwnd, rect)| Layer::open(hwnd, rect, r, sender.clone()))
            .collect::<std::result::Result<Vec<_>, _>>()?;
        if crate::app_window::for_process(pid).as_ref() != Some(&layout) {
            return Err("WGC layout changed during setup".into());
        }
        Ok(Self {
            layout, pid, layers, sender, wake, waiting_since: Some(Instant::now()),
            last_layout_check: Instant::now(), spare: Vec::new(), corners,
            #[cfg(test)]
            interrupt_once: std::env::var_os("PDE_INTERRUPT_WGC").is_some(),
        })
    }

    fn update_layout(&mut self, layout: crate::app_window::AppWindows) -> std::result::Result<(), String> {
        #[cfg(test)]
        let start = Instant::now();
        let r = layout.rect;
        check_layout(&layout)?;
        let replacement = if self.corners.as_ref().is_some_and(|guard| guard.hwnd != layout.main) {
            Some(CornerOverride::apply(layout.main, self.pid).map_err(|e| format!("WGC new client corners: {e}"))?)
        } else { None };
        // Only commit a complete layout. A transient menu can disappear
        // during setup; its failure must not discard the live main reader.
        let mut opened = Vec::new();
        for (hwnd, rect) in layout.back_to_front() {
            if !self.layers.iter().any(|l| l.hwnd == hwnd && l.client == rect) {
                opened.push(Layer::open(hwnd, rect, r, self.sender.clone())?);
            }
        }
        if crate::app_window::for_process(self.pid).as_ref() != Some(&layout) {
            return Err("WGC layout changed during update".into());
        }
        #[cfg(test)]
        let reused = layout.back_to_front().count() - opened.len();
        self.layers.append(&mut opened);
        let mut layers = Vec::new();
        for (hwnd, rect) in layout.back_to_front() {
            let index = self.layers.iter().position(|l| l.hwnd == hwnd && l.client == rect)
                .ok_or("WGC layer disappeared during update")?;
            let mut layer = self.layers.swap_remove(index);
            layer.offset = ((rect.left-r.left) as usize, (rect.top-r.top) as usize);
            layers.push(layer);
        }
        self.layout = layout;
        self.layers = layers;
        if replacement.is_some() { self.corners = replacement; }
        self.waiting_since.get_or_insert_with(Instant::now);
        #[cfg(test)]
        println!("PDE-WGC-LAYOUT {} {} {}", self.layers.len(), reused, start.elapsed().as_micros());
        Ok(())
    }

    fn suspend_layout(&mut self) {
        let current = crate::app_window::for_process(self.pid);
        self.layers.retain(|l| current.as_ref().is_some_and(|windows|
            windows.back_to_front().any(|pair| pair == (l.hwnd, l.client))));
        self.waiting_since.get_or_insert_with(Instant::now);
        #[cfg(test)]
        println!("PDE-WGC-SUSPEND {}", self.layers.len());
    }

    #[cfg(test)]
    pub(super) fn retained_layers(&self) -> usize { self.layers.len() }

    #[cfg(all(test, feature = "wgc-lab"))]
    pub(crate) fn main_sample(&self) -> Option<(Instant, i64)> {
        self.layers.iter().find(|l| l.hwnd == self.layout.main)?.reader.sample
    }

    pub fn wait(&self) -> bool {
        matches!(self.wait_timeout(Duration::from_millis(25)), WaitOutcome::Arrived | WaitOutcome::Timeout)
    }

    pub fn wait_timeout(&self, timeout: Duration) -> WaitOutcome {
        if let Some(rx) = &self.wake {
            match rx.recv_timeout(timeout) {
                Ok(()) => WaitOutcome::Arrived,
                Err(_) => WaitOutcome::Timeout,
            }
        } else {
            WaitOutcome::Polling
        }
    }

    pub fn drain_notifications(&self) {
        if let Some(rx) = &self.wake {
            while rx.try_recv().is_ok() {}
        }
    }

    pub fn read(&mut self, bgra: Vec<u8>) -> std::result::Result<Option<crate::capture::CapturedFrame>, String> {
        self.read_for(bgra, WaitOutcome::Polling)
    }

    pub fn read_for(&mut self, mut bgra: Vec<u8>, wait_outcome: WaitOutcome) -> std::result::Result<Option<crate::capture::CapturedFrame>, String> {
        if matches!(wait_outcome, WaitOutcome::Timeout)
            && self.waiting_since.is_none()
            && self.last_layout_check.elapsed() < Duration::from_millis(250)
        {
            return Ok(None);
        }
        self.last_layout_check = Instant::now();
        let _dpi = crate::app_window::PhysicalPixels::enter().ok_or("DPI unavailable")?;
        if crate::app_window::target_pid() != Some(self.pid) {
            return Err("WGC process changed".into());
        }
        if self.waiting_since.is_some_and(|t| t.elapsed() >= Duration::from_secs(3)) {
            return Err("WGC timed out waiting for first complete window frame".into());
        }
        let current = crate::app_window::for_process(self.pid);
        let changed = self.layers.len() != self.layout.back_to_front().count()
            || current.as_ref() != Some(&self.layout);
        if changed {
            if let Err(reason) = current.ok_or_else(|| "WGC target unavailable".to_string())
                .and_then(|layout| self.update_layout(layout)) {
                if self.waiting_since.is_none() {
                    tracing::debug!(%reason, "WGC waiting for window transition");
                }
                self.suspend_layout();
                std::thread::sleep(Duration::from_millis(20));
                return Ok(None);
            }
        }
        if self.spare.capacity() > bgra.capacity() { bgra = std::mem::take(&mut self.spare); }
        let r = self.layout.rect;
        let (width, height) = ((r.right-r.left) as usize, (r.bottom-r.top) as usize);
        let mut dirty = changed || self.waiting_since.is_some();
        for layer in &mut self.layers {
            if layer.reader.next(&layer.source).map_err(|e| e.to_string())? {
                #[cfg(test)]
                if layer.activity.last.is_none() {
                    if let Some(at) = layer.interrupted.take() {
                        println!("PDE-WGC-RESUME {}", at.elapsed().as_millis());
                    }
                }
                layer.activity.arrived(Instant::now());
                dirty = true;
                #[cfg(test)]
                if self.interrupt_once && layer.hwnd == self.layout.main && layer.activity.burst >= 160 {
                    layer.reader.session.Close().map_err(|e| e.to_string())?;
                    layer.interrupted = Some(Instant::now());
                    self.interrupt_once = false;
                    println!("PDE-WGC-INTERRUPT");
                }
            } else if let Some(elapsed) = layer.activity.silence(Instant::now()) {
                let silence = elapsed.as_millis() as u64;
                #[cfg(test)]
                let interrupted = layer.interrupted;
                *layer = Layer::open(layer.hwnd, layer.client, r, self.sender.clone())
                    .map_err(|e| format!("WGC stalled layer reopen: {e}"))?;
                self.waiting_since.get_or_insert_with(Instant::now);
                tracing::warn!(silence, "Reopened a silent WGC layer after continuous updates");
                #[cfg(test)]
                {
                    layer.interrupted = interrupted;
                    println!("PDE-WGC-REOPEN {silence} {}", interrupted.is_some() as u8);
                }
            }
        }
        if !dirty || self.layers.iter().any(|l| l.reader.staging.is_none()) {
            self.spare = bgra;
            return Ok(None);
        }
        bgra.resize(width * height * 4, 0);
        // Skip the clear only when one authorized layer covers every pixel.
        if !self.layers.iter().any(|l| l.client == r) {
            bgra.fill(0);
        }
        for layer in &self.layers {
            layer.compose(&mut bgra, width, height).map_err(|e| e.to_string())?;
        }
        if crate::app_window::target_pid() != Some(self.pid) {
            return Err("WGC process changed during capture".into());
        }
        if crate::app_window::for_process(self.pid).as_ref() != Some(&self.layout) {
            self.suspend_layout();
            self.spare = bgra;
            return Ok(None);
        }
        self.waiting_since = None;
        Ok(Some(crate::capture::CapturedFrame { width, height, source_width: width, source_height: height, bgra }))
    }
}
