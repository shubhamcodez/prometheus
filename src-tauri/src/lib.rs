use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::thread;
use std::time::{Duration, Instant};

use tauri::Manager;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

enum RunningBackend {
    Dev(Child),
    Sidecar(CommandChild),
}

struct BackendChild(Mutex<Option<RunningBackend>>);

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

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .map(|p| p.to_path_buf())
        .unwrap_or_else(|| PathBuf::from("."))
}

fn spawn_dev_backend() -> std::io::Result<Child> {
    let backend = repo_root().join("backend");
    let mut cmd = Command::new("poetry");
    cmd.current_dir(&backend)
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
        .env("PROMETHEUS_PACKAGED", "0")
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    hide_console(&mut cmd);
    cmd.spawn()
}

fn spawn_packaged_backend(app: &tauri::AppHandle) -> std::io::Result<CommandChild> {
    let command = app
        .shell()
        .sidecar("prometheus-backend")
        .map_err(|e| std::io::Error::new(std::io::ErrorKind::NotFound, e.to_string()))?
        .env("PROMETHEUS_PACKAGED", "1")
        .env("PORT", "8000");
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

fn wait_for_health(timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Ok(resp) = std::net::TcpStream::connect_timeout(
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

fn packaged_data_dir() -> PathBuf {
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

fn read_api_token() -> String {
    let packaged = !cfg!(debug_assertions);
    std::fs::read_to_string(api_token_path(packaged))
        .unwrap_or_default()
        .trim()
        .to_string()
}

#[tauri::command]
fn backend_health_hint() -> String {
    "http://127.0.0.1:8000/health".into()
}

#[tauri::command]
fn api_token() -> String {
    read_api_token()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(BackendChild(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![
            pick_workspace_folder,
            backend_health_hint,
            api_token
        ])
        .setup(|app| {
            let handle = app.handle().clone();
            let child_state = app.state::<BackendChild>();
            let spawned = if cfg!(debug_assertions) {
                spawn_dev_backend().map(RunningBackend::Dev)
            } else {
                spawn_packaged_backend(&handle).map(RunningBackend::Sidecar)
            };
            match spawned {
                Ok(RunningBackend::Dev(mut child)) => {
                    pipe_child_logs(&mut child);
                    *child_state.0.lock().unwrap() = Some(RunningBackend::Dev(child));
                    let _ = wait_for_health(Duration::from_secs(45));
                }
                Ok(backend) => {
                    *child_state.0.lock().unwrap() = Some(backend);
                    let _ = wait_for_health(Duration::from_secs(45));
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
                                let _ = child.kill();
                                let _ = child.wait();
                            }
                            Some(RunningBackend::Sidecar(child)) => {
                                let _ = child.kill();
                            }
                            None => {}
                        }
                    }
                }
            }
        });
}
