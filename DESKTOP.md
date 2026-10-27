# Prometheus desktop

Prometheus is a **desktop app**: a Tauri window around the existing React UI, with the Python agent runtime as a localhost sidecar (`127.0.0.1:8000`).

## Develop

Need: Node 20+, Python 3.11+, Poetry, Rust (`https://rustup.rs`).

```bash
# Terminal 1 — or let `tauri:dev` spawn this
cd backend
poetry install
poetry run uvicorn main:app --host 127.0.0.1 --port 8000 --reload

# Terminal 2
npm install
npm run tauri:dev
```

Browser-only (no Tauri): `npm run dev:all` then open http://localhost:5173.

## Installers

Each installer is built on the operating system and CPU it runs on. The Python sidecar cannot be cross-compiled. Windows on ARM can also build the Windows Intel installer when an x64 Python and the MSVC x64 tools are installed.

| Computer | Command | File in `releases/` |
| --- | --- | --- |
| Windows Intel | `powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1 -Arch x64` | `Prometheus_0.1.5_x64-setup.exe` (current user) and `Prometheus_0.1.5_x64-setup-admin.exe` (all users) |
| Windows ARM | `powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1 -Arch arm64` | `Prometheus_0.1.5_arm64-setup.exe` (current user) and `Prometheus_0.1.5_arm64-setup-admin.exe` (all users) |
| Linux Intel or ARM | `bash scripts/build-desktop.sh` | `.deb` and `.AppImage` |
| Mac Intel or Apple silicon | `bash scripts/build-desktop.sh` | `.dmg` |

`-Arch` defaults to the CPU of the Windows machine you are on. A repeat build skips Poetry, PyInstaller, and npm when their inputs are unchanged, and Rust reuses `src-tauri/target`. Pass `-Rebuild` on Windows, or `--rebuild` on Linux and macOS, to force those three steps. That does not delete the Rust cache. GitHub Actions workflow `Desktop installers` builds all six (Windows x64, Windows ARM, Linux x64, Linux ARM, macOS Intel, macOS ARM) on `workflow_dispatch` or a `v*` tag, and caches the Rust and npm directories between runs.

The installer does **not** require Python, Poetry, or Node. First launch: Settings → paste API keys. They are stored in the encrypted key file under the data folder (`secrets/llm-keys.json`), not in a `.env`. On Windows that folder is `%APPDATA%\Prometheus`. On macOS it is `~/Library/Application Support/Prometheus`. On Linux it is `~/.local/share/Prometheus` (or `$XDG_DATA_HOME/Prometheus`).

Unsigned Windows builds may show SmartScreen — **More info → Run anyway**. Code signing is a follow-on.

**Packaged safety:** host shell is **off** unless `PROMETHEUS_ENABLE_SHELL=1`. Google OAuth uses loopback `http://127.0.0.1:8000/auth/google/callback` (add that URI in GCP; JS origin `https://tauri.localhost`).

Antivirus may flag PyInstaller + desktop automation (`pyautogui`).

## Data

| | Path |
| --- | --- |
| App | `%LOCALAPPDATA%\Prometheus\` (typical) |
| Chats, keys, agent state | `%APPDATA%\Prometheus\` |
