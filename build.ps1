# Build the Windows Prometheus installer from the repo root.
#
#   .\build.ps1                 # this machine's arch, reuse caches when possible
#   .\build.ps1 -Rebuild        # force Poetry, PyInstaller, and npm again
#   .\build.ps1 -Arch arm64 -Rebuild
#   .\build.ps1 -Arch x64
#
# Output lands in releases\Prometheus_<version>_<arch>-setup.exe
param(
  [ValidateSet("native", "x64", "arm64")]
  [string]$Arch = "native",
  [switch]$Rebuild
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
if (-not $Root) {
  $Root = Split-Path -Parent $MyInvocation.MyCommand.Path
}
Set-Location $Root

# Updater signing reads this from the process env (not from .env).
# An empty password matches an unencrypted key at %USERPROFILE%\.tauri\prometheus.key.
if ($null -eq $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD) {
  $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = ""
}

$script = Join-Path $Root "scripts\build-windows.ps1"
if (-not (Test-Path -LiteralPath $script)) {
  throw "Missing $script"
}

$forward = @{ Arch = $Arch; Rebuild = [bool]$Rebuild }

Write-Host "==> .\build.ps1 -Arch $Arch$(if ($Rebuild) { ' -Rebuild' })"
& $script @forward
if ($LASTEXITCODE -ne 0) {
  exit $LASTEXITCODE
}

$releases = Join-Path $Root "releases"
if (Test-Path -LiteralPath $releases) {
  $latest = Get-ChildItem -LiteralPath $releases -Filter "Prometheus_*-setup.exe" |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 3
  if ($latest) {
    Write-Host ""
    Write-Host "==> Installers in releases\"
    $latest | ForEach-Object {
      Write-Host ("    {0}  ({1:N1} MB, {2})" -f $_.Name, ($_.Length / 1MB), $_.LastWriteTime)
    }
  }
}
