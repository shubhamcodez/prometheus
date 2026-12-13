use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tauri::webview::{PermissionKind, PermissionResponse};
use tauri::Manager;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

#[cfg(windows)]
mod win_brand;
mod theme_icon;

const HANDSHAKE_PROTOCOL_VERSION: i64 = 1;
const HANDSHAKE_PRODUCT: &str = "prometheus";

enum RunningBackend {
    Dev(Child),
    Sidecar(CommandChild),
}

struct BackendChild(Mutex<Option<RunningBackend>>);

struct LaunchChallenge {
    nonce: String,
    data_dir: PathBuf,
}

fn new_launch_nonce() -> String {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("{nanos:032x}{:08x}", std::process::id())
}

fn normalize_data_root(path: &Path) -> String {
    let resolved = std::fs::canonicalize(path).unwrap_or_else(|_| path.to_path_buf());
    let mut text = resolved.to_string_lossy().replace('\\', "/");
    // Windows canonicalize may yield //?/C:/...; Python resolve() usually does not.
    if let Some(rest) = text.strip_prefix("//?/") {
        text = rest.to_string();
    }
    #[cfg(windows)]
    {
        text.make_ascii_lowercase();
    }
    text
}

fn expected_data_dir(packaged: bool) -> PathBuf {
    if packaged {
        packaged_data_dir()
    } else {
        repo_root().join("user_data")
    }
}

fn apply_backend_env(cmd: &mut Command, challenge: &LaunchChallenge, packaged: bool) {
    cmd.env("PROMETHEUS_PACKAGED", if packaged { "1" } else { "0" });
    cmd.env("PORT", "8000");
    cmd.env("PROMETHEUS_LAUNCH_NONCE", &challenge.nonce);
    cmd.env("PROMETHEUS_DATA_DIR", &challenge.data_dir);
    if let Ok(v) = std::env::var("PROMETHEUS_BUILD_VERSION") {
        cmd.env("PROMETHEUS_BUILD_VERSION", v);
    }
}

fn tcp_ready_fallback_enabled() -> bool {
    matches!(
        std::env::var("PROMETHEUS_SIDECAR_TCP_READY")
            .unwrap_or_default()
            .to_ascii_lowercase()
            .as_str(),
        "1" | "true" | "yes" | "on"
    )
}

fn hide_console(cmd: &mut Command) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    #[cfg(not(windows))]
    {
        let _ = cmd;
    }
}

pub(crate) fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| PathBuf::from("."))
}

fn spawn_poetry_backend(
    backend: &std::path::Path,
    challenge: &LaunchChallenge,
) -> std::io::Result<Child> {
    let mut cmd = Command::new("poetry");
    cmd.current_dir(backend)
        .args([
            "run",
            "python",
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8000",
        ])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    apply_backend_env(&mut cmd, challenge, false);
    hide_console(&mut cmd);
    cmd.spawn()
}

#[cfg(windows)]
fn dev_python(backend: &std::path::Path) -> std::io::Result<PathBuf> {
    let mut cmd = Command::new("poetry");
    cmd.current_dir(backend)
        .args(["run", "python", "-c", "import sys; print(sys.executable)"])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hide_console(&mut cmd);
    let output = cmd.output()?;
    if !output.status.success() {
        let err = String::from_utf8_lossy(&output.stderr);
        let err = err.trim();
        let err = if err.len() > 400 { &err[err.len() - 400..] } else { err };
        return Err(std::io::Error::other(format!("poetry python: {err}")));
    }
    let text = String::from_utf8_lossy(&output.stdout);
    let path = text
        .lines()
        .map(str::trim)
        .filter(|line| !line.is_empty())
        .next_back()
        .unwrap_or("");
    let path = PathBuf::from(path);
    if path.is_file() {
        Ok(path)
    } else {
        Err(std::io::Error::other(format!("python not found at {}", path.display())))
    }
}

#[cfg(windows)]
fn venv_root(python_exe: &std::path::Path) -> Option<PathBuf> {
    let root = python_exe.parent()?.parent()?;
    root.join("pyvenv.cfg").is_file().then(|| root.to_path_buf())
}

#[cfg(windows)]
fn remembered_python(stamp: &std::path::Path) -> Option<PathBuf> {
    let text = std::fs::read_to_string(stamp).ok()?;
    let source = PathBuf::from(text.lines().nth(1)?.trim());
    source.is_file().then_some(source)
}

#[cfg(windows)]
fn spawn_branded_backend(
    backend: &std::path::Path,
    challenge: &LaunchChallenge,
) -> std::io::Result<Child> {
    let stamp = repo_root().join("user_data").join("runtime").join("python-host.stamp");
    let host = if let Some(dest) = win_brand::cached_host(&stamp) {
        dest
    } else {
        let python = dev_python(backend)?;
        win_brand::branded_python(&python, &stamp)?
    };
    let mut cmd = Command::new(&host);
    cmd.current_dir(backend)
        .args(["-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "8000"])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    apply_backend_env(&mut cmd, challenge, false);
    if let Some(python) = remembered_python(&stamp) {
        if let Some(venv) = venv_root(&python) {
            cmd.env("VIRTUAL_ENV", venv);
        }
    }
    hide_console(&mut cmd);
    cmd.spawn()
}

fn find_cpp_backend_binary() -> Option<PathBuf> {
    let root = repo_root();
    let exe_name = if cfg!(windows) {
        "prometheus-server.exe"
    } else {
        "prometheus-server"
    };
    let candidates = [
        root.join("backend_cpp").join("build").join("win-arm64-clang").join(exe_name),
        root.join("backend_cpp").join("build").join("win-arm64-msvc").join(exe_name),
        root.join("backend_cpp").join("build").join("win-x64-msvc").join(exe_name),
        root.join("backend_cpp").join("build").join(exe_name),
    ];
    candidates.into_iter().find(|p| p.is_file())
}

fn spawn_cpp_backend(exe: &Path, challenge: &LaunchChallenge) -> std::io::Result<Child> {
    let mut cmd = Command::new(exe);
    cmd.current_dir(repo_root())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    apply_backend_env(&mut cmd, challenge, false);
    hide_console(&mut cmd);
    cmd.spawn()
}

fn spawn_dev_backend(challenge: &LaunchChallenge) -> std::io::Result<Child> {
    if std::env::var("PROMETHEUS_FORCE_PYTHON_BACKEND").unwrap_or_default() != "1" {
        if let Some(cpp_bin) = find_cpp_backend_binary() {
            match spawn_cpp_backend(&cpp_bin, challenge) {
                Ok(child) => {
                    eprintln!("[prometheus] launched C++26 backend: {}", cpp_bin.display());
                    return Ok(child);
                }
                Err(err) => eprintln!("[prometheus] C++26 backend spawn failed: {err}"),
            }
        }
    }
    let backend = repo_root().join("backend");
    #[cfg(windows)]
    {
        match spawn_branded_backend(&backend, challenge) {
            Ok(child) => return Ok(child),
            Err(err) => eprintln!("[prometheus] branded backend: {err}"),
        }
    }
    spawn_poetry_backend(&backend, challenge)
}

fn spawn_packaged_backend(
    app: &tauri::AppHandle,
    challenge: &LaunchChallenge,
) -> std::io::Result<CommandChild> {
    let data_dir = challenge.data_dir.to_string_lossy().into_owned();
    let mut command = app
        .shell()
        .sidecar("prometheus-backend")
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::NotFound, e.to_string()))?
        .env("PROMETHEUS_PACKAGED", "1")
        .env("PORT", "8000")
        .env("PROMETHEUS_LAUNCH_NONCE", &challenge.nonce)
        .env("PROMETHEUS_DATA_DIR", &data_dir);
    if let Ok(v) = std::env::var("PROMETHEUS_BUILD_VERSION") {
        command = command.env("PROMETHEUS_BUILD_VERSION", v);
    }
    let (mut rx, child) = command
        .spawn()
        .map_err(|e| std::io::Error::other(e.to_string()))?;
    tauri::async_runtime::spawn(async move {
        while let Some(event) = rx.recv().await {
            match event {
                CommandEvent::Stdout(line) | CommandEvent::Stderr(line) => {
                    eprintln!("[prometheus-backend] {}", String::from_utf8_lossy(&line));
                }
                CommandEvent::Error(err) => eprintln!("[prometheus-backend] {err}"),
                CommandEvent::Terminated(payload) => {
                    eprintln!("[prometheus-backend] exited code {:?}", payload.code);
                }
                _ => {}
            }
        }
    });
    Ok(child)
}

fn wait_for_tcp(timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Ok(resp) = TcpStream::connect_timeout(
            &"127.0.0.1:8000".parse().unwrap(),
            Duration::from_millis(250),
        ) {
            drop(resp);
            return true;
        }
        thread::sleep(Duration::from_millis(200));
    }
    false
}

fn json_string_field<'a>(body: &'a str, key: &str) -> Option<&'a str> {
    let needle = format!("\"{key}\"");
    let start = body.find(&needle)?;
    let after = &body[start + needle.len()..];
    let after = after.trim_start();
    let after = after.strip_prefix(':')?.trim_start();
    let after = after.strip_prefix('"')?;
    let end = after.find('"')?;
    Some(&after[..end])
}

fn json_i64_field(body: &str, key: &str) -> Option<i64> {
    let needle = format!("\"{key}\"");
    let start = body.find(&needle)?;
    let after = &body[start + needle.len()..];
    let after = after.trim_start().strip_prefix(':')?.trim_start();
    let num: String = after
        .chars()
        .take_while(|c| c.is_ascii_digit() || *c == '-')
        .collect();
    num.parse().ok()
}

fn fetch_ready_body(token: &str) -> Result<(u16, String), String> {
    let mut stream = TcpStream::connect_timeout(
        &"127.0.0.1:8000"
            .parse()
            .map_err(|e| format!("bad addr: {e}"))?,
        Duration::from_millis(400),
    )
    .map_err(|e| format!("connect: {e}"))?;
    let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
    let _ = stream.set_write_timeout(Some(Duration::from_secs(2)));
    let req = format!(
        "GET /ready HTTP/1.1\r\nHost: 127.0.0.1:8000\r\nX-Prometheus-Token: {token}\r\nConnection: close\r\nAccept: application/json\r\n\r\n"
    );
    stream
        .write_all(req.as_bytes())
        .map_err(|e| format!("write: {e}"))?;
    let mut buf = Vec::new();
    stream
        .read_to_end(&mut buf)
        .map_err(|e| format!("read: {e}"))?;
    let text = String::from_utf8_lossy(&buf);
    let (header, body) = text.split_once("\r\n\r\n").unwrap_or((text.as_ref(), ""));
    let status = header
        .lines()
        .next()
        .and_then(|line| line.split_whitespace().nth(1))
        .and_then(|s| s.parse::<u16>().ok())
        .unwrap_or(0);
    Ok((status, body.to_string()))
}

fn verify_ready_body(body: &str, challenge: &LaunchChallenge) -> Result<(), String> {
    if json_string_field(body, "product") != Some(HANDSHAKE_PRODUCT) {
        return Err("wrong_product".into());
    }
    // `ok` is a JSON bool.
    if !body.contains("\"ok\":true") && !body.contains("\"ok\": true") {
        return Err("not_ok".into());
    }
    let proto = json_i64_field(body, "protocol_version").unwrap_or(0);
    if proto < HANDSHAKE_PROTOCOL_VERSION {
        return Err("protocol_too_old".into());
    }
    let session = json_string_field(body, "session_nonce").unwrap_or("");
    if session.len() < 16 {
        return Err("missing_session_nonce".into());
    }
    let launch = json_string_field(body, "launch_nonce").unwrap_or("");
    if launch != challenge.nonce {
        return Err("launch_nonce_mismatch".into());
    }
    let want = normalize_data_root(&challenge.data_dir);
    // Prefer path inside the data_root object (executable also has "path").
    let data_root_path = body
        .find("\"data_root\"")
        .and_then(|idx| json_string_field(&body[idx..], "path"))
        .unwrap_or("");
    if !want.is_empty() && !data_root_path.is_empty() {
        let got_norm = {
            #[cfg(windows)]
            {
                data_root_path.replace('\\', "/").to_lowercase()
            }
            #[cfg(not(windows))]
            {
                data_root_path.replace('\\', "/")
            }
        };
        if got_norm != want {
            return Err(format!("data_root_mismatch want={want} got={got_norm}"));
        }
    }
    if json_string_field(body, "build_version").unwrap_or("").is_empty() {
        return Err("missing_build".into());
    }
    Ok(())
}

/// Authenticated /ready handshake. Falls back to TCP-only when
/// PROMETHEUS_SIDECAR_TCP_READY=1 (dev escape hatch).
fn wait_for_sidecar_ready(challenge: &LaunchChallenge, timeout: Duration) -> Result<(), String> {
    if tcp_ready_fallback_enabled() {
        return if wait_for_tcp(timeout) {
            eprintln!("[prometheus] sidecar TCP ready (PROMETHEUS_SIDECAR_TCP_READY)");
            Ok(())
        } else {
            Err("tcp_timeout".into())
        };
    }
    let deadline = Instant::now() + timeout;
    let mut saw_port = false;
    let mut last_err = "not_ready".to_string();
    while Instant::now() < deadline {
        match TcpStream::connect_timeout(
            &"127.0.0.1:8000".parse().unwrap(),
            Duration::from_millis(250),
        ) {
            Ok(_) => {
                saw_port = true;
                let token = read_api_token();
                if token.is_empty() {
                    last_err = "missing_api_token".into();
                    thread::sleep(Duration::from_millis(200));
                    continue;
                }
                match fetch_ready_body(&token) {
                    Ok((401 | 403, _)) => {
                        // Port answers HTTP but rejects our token → wrong process.
                        return Err("impostor_or_foreign_listener".into());
                    }
                    Ok((404, _)) => {
                        return Err("impostor_no_ready".into());
                    }
                    Ok((status, body)) if (200..300).contains(&status) => {
                        match verify_ready_body(&body, challenge) {
                            Ok(()) => return Ok(()),
                            Err(err) => {
                                last_err = err;
                                // Identity mismatch on a 200 is a hard fail (wrong Prometheus).
                                if last_err == "launch_nonce_mismatch"
                                    || last_err.starts_with("data_root_mismatch")
                                    || last_err == "wrong_product"
                                {
                                    return Err(last_err);
                                }
                            }
                        }
                    }
                    Ok((status, _)) => {
                        last_err = format!("http_{status}");
                    }
                    Err(err) => {
                        last_err = err;
                    }
                }
            }
            Err(_) => {
                last_err = if saw_port {
                    "port_closed".into()
                } else {
                    "waiting_for_port".into()
                };
            }
        }
        thread::sleep(Duration::from_millis(200));
    }
    if saw_port {
        Err(format!("handshake_timeout:{last_err}"))
    } else {
        Err("port_timeout".into())
    }
}

fn pipe_child_logs(child: &mut Child) {
    if let Some(out) = child.stdout.take() {
        thread::spawn(move || {
            let reader = BufReader::new(out);
            for line in reader.lines().flatten() {
                eprintln!("[prometheus-backend] {line}");
            }
        });
    }
    if let Some(err) = child.stderr.take() {
        thread::spawn(move || {
            let reader = BufReader::new(err);
            for line in reader.lines().flatten() {
                eprintln!("[prometheus-backend] {line}");
            }
        });
    }
}

#[tauri::command]
fn pick_workspace_folder() -> Option<String> {
    rfd::FileDialog::new()
        .set_title("Open project folder")
        .pick_folder()
        .map(|p| p.to_string_lossy().to_string())
}

pub(crate) fn packaged_data_dir() -> PathBuf {
    let appdata = std::env::var("APPDATA")
        .or_else(|_| std::env::var("HOME"))
        .unwrap_or_else(|_| ".".into());
    let mut p = PathBuf::from(appdata);
    if cfg!(target_os = "windows") {
        p.push("Prometheus");
    } else if cfg!(target_os = "macos") {
        p.push("Library");
        p.push("Application Support");
        p.push("Prometheus");
    } else {
        p.push(".local");
        p.push("share");
        p.push("Prometheus");
    }
    p
}

fn api_token_path(packaged: bool) -> PathBuf {
    let (primary, legacy) = if packaged {
        let root = packaged_data_dir();
        (
            root.join("secrets").join("prometheus-api-token"),
            root.join(".secrets").join("prometheus-api-token"),
        )
    } else {
        (
            repo_root()
                .join("user_data")
                .join("secrets")
                .join("prometheus-api-token"),
            repo_root().join(".secrets").join("prometheus-api-token"),
        )
    };
    if primary.exists() {
        return primary;
    }
    if legacy.exists() {
        return legacy;
    }
    primary
}

/// Reject empty / short / low-entropy stand-ins. Backend mints 64-hex tokens;
/// anything weaker must not be sent as `X-Prometheus-Token`.
fn is_strong_api_token(token: &str) -> bool {
    let t = token.trim();
    if t.len() < 32 || t.len() > 4096 {
        return false;
    }
    if t.chars().any(|c| c.is_whitespace()) {
        return false;
    }
    let mut seen = std::collections::BTreeSet::new();
    for c in t.chars() {
        seen.insert(c);
        if seen.len() >= 8 {
            return true;
        }
    }
    false
}

fn read_api_token() -> String {
    let packaged = !cfg!(debug_assertions);
    let raw = std::fs::read_to_string(api_token_path(packaged)).unwrap_or_default();
    let token = raw.trim().to_string();
    if is_strong_api_token(&token) {
        token
    } else {
        // Fail closed: do not forward a weak/empty file. Backend will mint on start.
        String::new()
    }
}

#[tauri::command]
fn backend_health_hint() -> String {
    // Liveness remains /health; shell readiness is authenticated /ready.
    "http://127.0.0.1:8000/ready".into()
}

#[tauri::command]
fn api_token() -> String {
    read_api_token()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_process::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_notification::init())
        .on_permission_request(|_webview, kind| match kind {
            PermissionKind::Geolocation => PermissionResponse::Allow,
            _ => PermissionResponse::Default,
        })
        .manage(BackendChild(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![
            pick_workspace_folder,
            backend_health_hint,
            api_token,
            theme_icon::set_theme_icon
        ])
        .setup(|app| {
            #[cfg(windows)]
            if let Some(window) = app.get_webview_window("main") {
                match tauri::image::Image::from_app_icon_resource(256) {
                    Ok(icon) => {
                        if let Err(err) = window.set_icon(icon) {
                            eprintln!("[prometheus] window icon: {err}");
                        }
                    }
                    Err(err) => eprintln!("[prometheus] window icon: {err}"),
                }
            }
            let handle = app.handle().clone();
            let child_state = app.state::<BackendChild>();
            let packaged = !cfg!(debug_assertions);
            let data_dir = expected_data_dir(packaged);
            let _ = std::fs::create_dir_all(&data_dir);
            let challenge = LaunchChallenge {
                nonce: new_launch_nonce(),
                data_dir,
            };
            let spawned = if cfg!(debug_assertions) {
                spawn_dev_backend(&challenge).map(RunningBackend::Dev)
            } else {
                spawn_packaged_backend(&handle, &challenge).map(RunningBackend::Sidecar)
            };
            match spawned {
                Ok(RunningBackend::Dev(mut child)) => {
                    pipe_child_logs(&mut child);
                    *child_state.0.lock().unwrap() = Some(RunningBackend::Dev(child));
                    if let Err(err) = wait_for_sidecar_ready(&challenge, Duration::from_secs(45)) {
                        eprintln!("[prometheus] sidecar handshake failed: {err}");
                    }
                }
                Ok(backend) => {
                    *child_state.0.lock().unwrap() = Some(backend);
                    if let Err(err) = wait_for_sidecar_ready(&challenge, Duration::from_secs(45)) {
                        eprintln!("[prometheus] sidecar handshake failed: {err}");
                    }
                }
                Err(e) => {
                    eprintln!("Failed to start Prometheus backend: {e}");
                }
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Prometheus")
        .run(|app, event| {
            if let tauri::RunEvent::Exit = event {
                if let Some(state) = app.try_state::<BackendChild>() {
                    if let Ok(mut guard) = state.0.lock() {
                        match guard.take() {
                            Some(RunningBackend::Dev(mut child)) => {
                                // PyInstaller/poetry trees outlive a plain kill of the
                                // root pid; taskkill /T reaps the whole process tree.
                                let pid = child.id();
                                let _ = child.kill();
                                #[cfg(windows)]
                                {
                                    let _ = Command::new("taskkill")
                                        .args(["/PID", &pid.to_string(), "/T", "/F"])
                                        .stdout(Stdio::null())
                                        .stderr(Stdio::null())
                                        .status();
                                }
                                let _ = child.wait();
                            }
                            Some(RunningBackend::Sidecar(child)) => {
                                let pid = child.pid();
                                let _ = child.kill();
                                #[cfg(windows)]
                                {
                                    let _ = Command::new("taskkill")
                                        .args(["/PID", &pid.to_string(), "/T", "/F"])
                                        .stdout(Stdio::null())
                                        .stderr(Stdio::null())
                                        .status();
                                }
                            }
                            None => {}
                        }
                    }
                }
            }
        });
}
