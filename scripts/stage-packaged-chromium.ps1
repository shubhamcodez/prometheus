# Stage Playwright Chromium into src-tauri/resources/browsers/chromium for NSIS ship (F13).
# Does not commit binaries. Called by scripts/build-windows.ps1 before tauri bundle.
# Usage (repo root):
#   powershell -ExecutionPolicy Bypass -File scripts/stage-packaged-chromium.ps1
#   powershell -ExecutionPolicy Bypass -File scripts/stage-packaged-chromium.ps1 -SourceDir <chrome-win64>
# Opt out of a Windows build that must ship Chromium: PROMETHEUS_SKIP_CHROMIUM_BUNDLE=1
param(
  [string]$SourceDir = "",
  # Junction is faster but fragile across volumes / sandbox caches; default is copy for NSIS.
  [switch]$Junction
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Dest = Join-Path $Root "src-tauri\resources\browsers\chromium"

function Find-PlaywrightChromeWin {
  Push-Location (Join-Path $Root "backend")
  try {
    # Prefer a repo-local browsers cache when present so Cursor sandbox
    # PLAYWRIGHT_BROWSERS_PATH stubs do not win over a real chrome.exe.
    $repoBrowsers = Join-Path $Root ".tools\ms-playwright"
    if (-not $env:PLAYWRIGHT_BROWSERS_PATH -and (Test-Path -LiteralPath $repoBrowsers)) {
      $env:PLAYWRIGHT_BROWSERS_PATH = $repoBrowsers
    }
    $py = 'from pathlib import Path; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); exe=Path(p.chromium.executable_path); p.stop(); assert exe.is_file(); print(exe.parent)'
    # Poetry / Playwright may write warnings to stderr. With $ErrorActionPreference
    # Stop, PowerShell turns those into terminating NativeCommandError before we
    # can inspect $LASTEXITCODE (same pattern as PyInstaller in build-windows.ps1).
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $out = & poetry run python -c $py 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($code -ne 0) {
      Write-Host "    playwright discover failed (exit $code): $out"
      return $null
    }
    $line = @($out) | Where-Object { $_ -match '^[A-Za-z]:\\' } | Select-Object -Last 1
    if (-not $line) { $line = ("$out" | Select-Object -Last 1) }
    $line = ("$line").Trim()
    if ($line -and (Test-Path -LiteralPath $line)) { return $line }
    Write-Host "    playwright discover returned no chrome dir: $out"
    return $null
  } finally {
    Pop-Location
  }
}

if ($env:PROMETHEUS_SKIP_CHROMIUM_BUNDLE -and
    "$env:PROMETHEUS_SKIP_CHROMIUM_BUNDLE".Trim().ToLower() -in @("1", "true", "yes", "on")) {
  Write-Host "==> Chromium stage skipped (PROMETHEUS_SKIP_CHROMIUM_BUNDLE)"
  exit 0
}

if (-not $SourceDir) {
  $SourceDir = Find-PlaywrightChromeWin
}
if (-not $SourceDir -or -not (Test-Path -LiteralPath $SourceDir)) {
  throw "No Chromium source. Run: cd backend; poetry run playwright install chromium — or pass -SourceDir <chrome-win64>"
}
$chrome = Join-Path $SourceDir "chrome.exe"
if (-not (Test-Path -LiteralPath $chrome)) {
  throw "chrome.exe missing under $SourceDir"
}

Write-Host "==> Staging Chromium from $SourceDir"
$parent = Split-Path -Parent $Dest
New-Item -ItemType Directory -Force -Path $parent | Out-Null
if (Test-Path -LiteralPath $Dest) {
  $existing = Get-Item -LiteralPath $Dest -Force
  if ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint) {
    cmd /c "rmdir `"$Dest`"" | Out-Null
  } else {
    Remove-Item -LiteralPath $Dest -Recurse -Force
  }
}
# Default: full copy (NSIS-safe). Optional -Junction for local speed only.
$junctionOk = $false
if ($Junction) {
  try {
    New-Item -ItemType Junction -Path $Dest -Target $SourceDir | Out-Null
    $junctionOk = $true
    Write-Host "    junction -> $SourceDir"
  } catch {
    $junctionOk = $false
  }
}
if (-not $junctionOk) {
  New-Item -ItemType Directory -Force -Path $Dest | Out-Null
  robocopy $SourceDir $Dest /E /NFL /NDL /NJH /NJS /nc /ns /np | Out-Null
  if ($LASTEXITCODE -ge 8) { throw "robocopy Chromium stage failed exit $LASTEXITCODE" }
  Write-Host "    copied tree -> $Dest"
}

$destChrome = Join-Path $Dest "chrome.exe"
if (-not (Test-Path -LiteralPath $destChrome)) {
  throw "Staging failed: $destChrome missing"
}

$rev = ""
$srcParent = Split-Path -Parent $SourceDir
if ($srcParent -match 'chromium-(\d+)') { $rev = $Matches[1] }
$meta = [ordered]@{
  staged_at_utc = (Get-Date).ToUniversalTime().ToString("o")
  source_dir    = $SourceDir
  revision      = $rev
  chrome_exe    = $destChrome
  method        = $(if ($junctionOk) { "junction" } else { "copy" })
}
$metaPath = Join-Path $Dest "prometheus-chromium-stage.json"
# Junction target may be read-only for new files; write meta beside the tree.
$metaBeside = Join-Path $parent "prometheus-chromium-stage.json"
($meta | ConvertTo-Json) | Set-Content -LiteralPath $metaBeside -Encoding utf8
if (-not $junctionOk) {
  Copy-Item -LiteralPath $metaBeside -Destination $metaPath -Force -ErrorAction SilentlyContinue
}
Write-Host "==> Chromium staged at $Dest (revision=$rev)"
