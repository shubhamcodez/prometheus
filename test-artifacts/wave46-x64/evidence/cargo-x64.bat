call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat" x64
if errorlevel 1 exit /b 1
set CARGO_TARGET_DIR=D:\JARVIS\src-tauri\target
cd /d D:\JARVIS\src-tauri
cargo build --release --target x86_64-pc-windows-msvc
exit /b %ERRORLEVEL%
