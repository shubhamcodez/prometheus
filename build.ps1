# Build the Windows Prometheus installer from the repo root.
#
#   .\build.ps1                 # incremental: skip Poetry/PyInstaller/npm when inputs match
#   .\build.ps1 -Fast           # skip Poetry + PyInstaller; frontend + Tauri only (needs an existing sidecar)
#   .\build.ps1 -Rebuild        # force Poetry, PyInstaller, and npm again
#   .\build.ps1 -Arch arm64
#
# Coding / backend Python changes: use the default (or -Rebuild once).
# UI-only changes after a full build: use -Fast.
#
# Output:
#   releases\Prometheus_<version>_<arch>-setup.exe
# The wizard asks whether to install for this account or for every account.
param(
  [ValidateSet("native", "x64", "arm64")]
  [string]$Arch = "native",
  [switch]$Rebuild,
  [switch]$Fast
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
if (-not $Root) {
  $Root = Split-Path -Parent $MyInvocation.MyCommand.Path
}
Set-Location $Root

if ($Fast -and $Rebuild) {
  throw "Use either -Fast or -Rebuild, not both."
}

# Updater signing reads this from the process env (not from .env).
# An empty password matches an unencrypted key at %USERPROFILE%\.tauri\prometheus.key.
if ($null -eq $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD) {
  $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = ""
}

$script = Join-Path $Root "scripts\build-windows.ps1"
if (-not (Test-Path -LiteralPath $script)) {
  throw "Missing $script"
}

$mode = "incremental"
if ($Rebuild) { $mode = "rebuild" }
elseif ($Fast) { $mode = "fast" }

$forward = @{
  Arch = $Arch
  Rebuild = [bool]$Rebuild
  Fast = [bool]$Fast
}

Write-Host "==> .\build.ps1 -Arch $Arch ($mode)"
& $script @forward
if ($LASTEXITCODE -ne 0) {
  exit $LASTEXITCODE
}

$releases = Join-Path $Root "releases"
if (Test-Path -LiteralPath $releases) {
  $latest = Get-ChildItem -LiteralPath $releases -Filter "Prometheus_*-setup*.exe" |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 6
  if ($latest) {
    Write-Host ""
    Write-Host "==> Installers in releases\"
    $latest | ForEach-Object {
      Write-Host ("    {0}  ({1:N1} MB, {2})" -f $_.Name, ($_.Length / 1MB), $_.LastWriteTime)
    }
  }
}
