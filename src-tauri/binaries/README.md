Place the PyInstaller sidecar here before `npm run tauri:build`.

The file name includes the Rust target triple:

- `prometheus-backend-x86_64-pc-windows-msvc.exe`
- `prometheus-backend-aarch64-pc-windows-msvc.exe`
- `prometheus-backend-x86_64-unknown-linux-gnu`
- `prometheus-backend-aarch64-unknown-linux-gnu`
- `prometheus-backend-x86_64-apple-darwin`
- `prometheus-backend-aarch64-apple-darwin`

`scripts/build-windows.ps1` and `scripts/build-desktop.sh` copy the PyInstaller output to the name for the machine they are building.
