#![cfg_attr(windows, windows_subsystem = "windows")]

fn main() {
    #[cfg(all(windows, debug_assertions))]
    attach_parent_console();
    prometheus_lib::run()
}

/// `tauri dev` starts a windowed process. Reattach the terminal that launched
/// it so backend logs still print there, without a second console window.
#[cfg(all(windows, debug_assertions))]
fn attach_parent_console() {
    use std::fs::OpenOptions;
    use std::os::windows::io::AsRawHandle;

    #[link(name = "kernel32")]
    extern "system" {
        fn AttachConsole(process_id: u32) -> i32;
        fn SetStdHandle(handle_id: u32, handle: isize) -> i32;
    }
    const ATTACH_PARENT_PROCESS: u32 = u32::MAX;
    const STD_OUTPUT_HANDLE: u32 = 0xFFFF_FFF5;
    const STD_ERROR_HANDLE: u32 = 0xFFFF_FFF4;

    unsafe {
        if AttachConsole(ATTACH_PARENT_PROCESS) == 0 {
            return;
        }
    }
    if let Ok(console) = OpenOptions::new().read(true).write(true).open("CONOUT$") {
        let handle = console.as_raw_handle() as isize;
        unsafe {
            SetStdHandle(STD_OUTPUT_HANDLE, handle);
            SetStdHandle(STD_ERROR_HANDLE, handle);
        }
        std::mem::forget(console);
    }
}
