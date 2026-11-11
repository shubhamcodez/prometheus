fn main() {
  // Cursor/CI may leave STATIC_VCRUNTIME set; that env path is deprecated and
  // prints a cargo warning even when empty. Prefer WindowsAttributes instead.
  // SAFETY: build scripts are single-threaded before any other code reads env.
  unsafe {
    std::env::remove_var("STATIC_VCRUNTIME");
  }
  let attrs = tauri_build::Attributes::new().windows_attributes(
    tauri_build::WindowsAttributes::new().static_vc_runtime(true),
  );
  tauri_build::try_build(attrs).expect("failed to run tauri-build");
}
