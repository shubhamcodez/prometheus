call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvarsall.bat" x64
if errorlevel 1 exit /b 1
set CARGO_TARGET_DIR=D:\JARVIS\src-tauri\target
powershell -NoProfile -ExecutionPolicy Bypass -File "D:\JARVIS\scripts\build-windows.ps1" -Arch x64
exit /b %ERRORLEVEL%
