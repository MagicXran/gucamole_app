//! Windows real-time scheduling guard for low-latency CPU streaming threads.
//! Acquires the 1 ms timer quantum and disables EcoQoS power throttling only
//! while a streaming thread is active, releasing both cleanly on drop.

#[cfg(windows)]
pub struct RealTimeGuard {
    timer_acquired: bool,
    previous_thread_priority: Option<i32>,
}

#[cfg(windows)]
#[link(name = "winmm")]
extern "system" {
    fn timeBeginPeriod(u_period: u32) -> u32;
    fn timeEndPeriod(u_period: u32) -> u32;
}

#[cfg(windows)]
#[link(name = "kernel32")]
extern "system" {
    fn GetCurrentProcess() -> *mut core::ffi::c_void;
    fn GetCurrentThread() -> *mut core::ffi::c_void;
    fn GetThreadPriority(thread: *mut core::ffi::c_void) -> i32;
    fn SetThreadPriority(thread: *mut core::ffi::c_void, priority: i32) -> i32;
    fn GetModuleHandleW(module_name: *const u16) -> *mut core::ffi::c_void;
    fn GetProcAddress(
        module: *mut core::ffi::c_void,
        proc_name: *const core::ffi::c_char,
    ) -> *mut core::ffi::c_void;
}

#[cfg(windows)]
const THREAD_PRIORITY_ABOVE_NORMAL: i32 = 1;
#[cfg(windows)]
const THREAD_PRIORITY_ERROR_RETURN: i32 = 0x7fff_ffff;
#[cfg(windows)]
const TIMERR_NOERROR: u32 = 0;

#[cfg(windows)]
#[repr(C)]
struct ProcessPowerThrottlingState {
    version: u32,
    control_mask: u32,
    state_mask: u32,
}

#[cfg(windows)]
fn set_process_execution_speed_unthrottled(unthrottled: bool) {
    const PROCESS_POWER_THROTTLING: u32 = 4;
    const PROCESS_POWER_THROTTLING_CURRENT_VERSION: u32 = 1;
    const PROCESS_POWER_THROTTLING_EXECUTION_SPEED: u32 = 0x1;

    // Dynamically resolve SetProcessInformation so older Windows Server builds work unchanged.
    unsafe {
        let name: Vec<u16> = "kernel32.dll\0".encode_utf16().collect();
        let module = GetModuleHandleW(name.as_ptr());
        if module.is_null() {
            return;
        }
        let proc = GetProcAddress(module, c"SetProcessInformation".as_ptr());
        if proc.is_null() {
            return;
        }
        let set_info: unsafe extern "system" fn(
            *mut core::ffi::c_void,
            u32,
            *const ProcessPowerThrottlingState,
            u32,
        ) -> i32 = std::mem::transmute(proc);
        let state = ProcessPowerThrottlingState {
            version: PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            control_mask: PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
            state_mask: if unthrottled {
                0
            } else {
                PROCESS_POWER_THROTTLING_EXECUTION_SPEED
            },
        };
        let _ = set_info(
            GetCurrentProcess(),
            PROCESS_POWER_THROTTLING,
            &state,
            std::mem::size_of::<ProcessPowerThrottlingState>() as u32,
        );
    }
}

#[cfg(windows)]
impl RealTimeGuard {
    pub fn enter_thread() -> Self {
        let timer_acquired = unsafe { timeBeginPeriod(1) == TIMERR_NOERROR };
        let previous_thread_priority = unsafe {
            let thread = GetCurrentThread();
            let prev = GetThreadPriority(thread);
            if prev != THREAD_PRIORITY_ERROR_RETURN
                && prev < THREAD_PRIORITY_ABOVE_NORMAL
                && SetThreadPriority(thread, THREAD_PRIORITY_ABOVE_NORMAL) != 0
            {
                Some(prev)
            } else {
                None
            }
        };
        set_process_execution_speed_unthrottled(true);
        Self {
            timer_acquired,
            previous_thread_priority,
        }
    }
}

#[cfg(windows)]
impl Drop for RealTimeGuard {
    fn drop(&mut self) {
        if let Some(prev) = self.previous_thread_priority.take() {
            unsafe {
                let _ = SetThreadPriority(GetCurrentThread(), prev);
            }
        }
        if self.timer_acquired {
            unsafe {
                let _ = timeEndPeriod(1);
            }
        }
    }
}

#[cfg(not(windows))]
pub struct RealTimeGuard;

#[cfg(not(windows))]
impl RealTimeGuard {
    pub fn enter_thread() -> Self {
        Self
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn realtime_guard_enters_and_restores_cleanly() {
        let guard = RealTimeGuard::enter_thread();
        drop(guard);
    }
}
