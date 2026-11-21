# Build two NSIS installers:
#   Prometheus_<version>_<arch>-setup.exe        current user, no administrator
#   Prometheus_<version>_<arch>-setup-admin.exe  every account, administrator
# Requires: Node, Poetry, Rust, Python 3.11+ matching the target architecture.
# Usage (from repo root):
#   powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1
#   powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1 -Arch x64
#   powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1 -Arch arm64
#   powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1 -Rebuild
#   powershell -ExecutionPolicy Bypass -File scripts/build-windows.ps1 -Fast
param(
  [ValidateSet("native", "x64", "arm64")]
  [string]$Arch = "native",
  [switch]$Rebuild,
  # Reuse an existing sidecar and Poetry env. Use for frontend/Tauri-only changes.
  [switch]$Fast
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$venvScripts = Join-Path $Root "venv\Scripts"
if (-not (Get-Command poetry -ErrorAction SilentlyContinue) -and (Test-Path (Join-Path $venvScripts "poetry.exe"))) {
  $env:Path = "$venvScripts;$env:Path"
}

function Get-RustTriple([string]$Name) {
  switch ($Name) {
    "x64" { "x86_64-pc-windows-msvc" }
    "arm64" { "aarch64-pc-windows-msvc" }
    default { (rustc --print host-tuple).Trim() }
  }
}

function Get-PeMachine([string]$Path) {
  $fs = [IO.File]::OpenRead($Path)
  try {
    $buf = New-Object byte[] 512
    $n = $fs.Read($buf, 0, $buf.Length)
    if ($n -lt 64) { return 0 }
    $pe = [BitConverter]::ToInt32($buf, 0x3C)
    if ($pe -lt 0 -or ($pe + 6) -gt $n) { return 0 }
    return [BitConverter]::ToUInt16($buf, $pe + 4)
  } finally {
    $fs.Close()
  }
}

function Find-PythonForTriple([string]$Triple) {
  # 0x8664 = AMD64, 0xAA64 = ARM64. platform.machine() follows the parent
  # process on Windows ARM and mislabels an x64 interpreter.
  $want = $(if ($Triple -like "aarch64*") { 0xAA64 } else { 0x8664 })
  $candidates = @()
  if (Get-Command py -ErrorAction SilentlyContinue) {
    py -0p 2>$null | ForEach-Object {
      if ($_ -match '([A-Za-z]:\\.*python\.exe)') { $candidates += $Matches[1] }
    }
  }
  $candidates += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python" -Recurse -Filter python.exe -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\Scripts\\' } |
    Select-Object -ExpandProperty FullName
  foreach ($exe in ($candidates | Select-Object -Unique)) {
    if (-not (Test-Path $exe)) { continue }
    if ((Get-PeMachine $exe) -eq $want) { return $exe }
  }
  return $null
}

function Get-BuildStamp([string]$Kind, [string]$Extra) {
  $script = Join-Path $Root "scripts\build_stamp.py"
  if ($Extra) {
    $out = & $python $script $Kind $Root $Extra
  } else {
    $out = & $python $script $Kind $Root
  }
  if ($LASTEXITCODE -ne 0 -or -not $out) { return "" }
  return ("$out" | Select-Object -Last 1).Trim()
}

function Test-SavedStamp([string]$Path, [string]$Stamp) {
  if ($Rebuild -or -not $Stamp) { return $false }
  if (-not (Test-Path -LiteralPath $Path)) { return $false }
  $saved = (Get-Content -LiteralPath $Path -Raw).Trim()
  return $saved -eq $Stamp
}

function Save-Stamp([string]$Path, [string]$Stamp) {
  if (-not $Stamp) { return }
  $parent = Split-Path -Parent $Path
  New-Item -ItemType Directory -Force -Path $parent | Out-Null
  Set-Content -LiteralPath $Path -Value $Stamp -Encoding ascii -NoNewline
}

function Get-VenvHome([string]$VenvPython) {
  if (-not $VenvPython) { return "" }
  $cfg = Join-Path (Split-Path (Split-Path $VenvPython)) "pyvenv.cfg"
  if (-not (Test-Path -LiteralPath $cfg)) { return "" }
  foreach ($line in Get-Content -LiteralPath $cfg) {
    if ($line -like "home = *") { return $line.Substring(7).Trim() }
  }
  return ""
}

function Normalize-Dir([string]$Path) {
  if (-not $Path) { return "" }
  return $Path.Replace("/", "\").TrimEnd("\").ToLowerInvariant()
}

function Test-UpdaterArtifactsOn([string]$Repo) {
  foreach ($rel in @("src-tauri\tauri.conf.json", "src-tauri\tauri.windows.conf.json")) {
    $path = Join-Path $Repo $rel
    if (-not (Test-Path -LiteralPath $path)) { continue }
    $json = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
    $flag = $json.bundle.createUpdaterArtifacts
    if ($flag -eq $true -or "$flag" -eq "v1Compatible") { return $true }
  }
  return $false
}

# Tauri reads TAURI_SIGNING_PRIVATE_KEY from the process environment.
# A .env file is not loaded for this variable. The value is the key file
# contents. TAURI_SIGNING_PRIVATE_KEY_PATH points at the same file.
function Import-UpdaterSigningKey {
  $keyFile = Join-Path $env:USERPROFILE ".tauri\prometheus.key"
  if (Test-Path -LiteralPath $keyFile) {
    $env:TAURI_SIGNING_PRIVATE_KEY = (Get-Content -LiteralPath $keyFile -Raw).Trim()
    $env:TAURI_SIGNING_PRIVATE_KEY_PATH = $keyFile
    if ($null -eq $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD) {
      $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = ""
    }
    Write-Host "==> Updater signing key $keyFile"
    return
  }
  if (Test-UpdaterArtifactsOn $Root) {
    throw "bundle.createUpdaterArtifacts is on, but the minisign private key is missing at $keyFile. Generate it with: npm run tauri signer generate -- --ci -w `"$keyFile`""
  }
}

function Install-NpmLocked([string]$Prefix, [string]$LockRel) {
  $dir = if ($Prefix) { Join-Path $Root $Prefix } else { $Root }
  $modules = Join-Path $dir "node_modules"
  $stampPath = Join-Path $modules ".install.stamp"
  $stamp = Get-BuildStamp "npm" $LockRel
  if ((Test-Path -LiteralPath $modules) -and (Test-SavedStamp $stampPath $stamp)) {
    Write-Host "==> npm $LockRel (unchanged)"
    return
  }
  # QA-01: npm's own error was hidden behind a generic throw, and the first run
  # on a fresh checkout can fail on a transient Windows file lock. Capture the
  # output, show its tail on failure, and retry once before giving up.
  $npmArgs = if ($Prefix) { "install --prefix `"$Prefix`"" } else { "install" }
  $npmLog = Join-Path ([System.IO.Path]::GetTempPath()) ("prometheus-npm-" + ($LockRel -replace '[\\/:]', '_') + ".log")
  $code = 1
  for ($attempt = 1; $attempt -le 2; $attempt++) {
    Push-Location $Root
    try {
      cmd /c "npm $npmArgs > `"$npmLog`" 2>&1"
      $code = $LASTEXITCODE
    } finally {
      Pop-Location
    }
    if ($code -eq 0) {
      Get-Content -LiteralPath $npmLog -Tail 5 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "    $_" }
      break
    }
    Write-Host "!! npm install for $LockRel failed (attempt $attempt, exit $code). Last output:" -ForegroundColor Yellow
    Get-Content -LiteralPath $npmLog -Tail 40 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "    $_" }
    if ($attempt -lt 2) {
      Write-Host "==> Retrying npm install for $LockRel in 5s"
      Start-Sleep -Seconds 5
    }
  }
  if ($code -ne 0) { throw "npm install failed for $LockRel (exit $code); full log: $npmLog" }
  Save-Stamp $stampPath $stamp
}

$triple = Get-RustTriple $Arch
$hostTriple = Get-RustTriple "native"
Write-Host "==> Target $triple"
if ($triple -ne $hostTriple) {
  rustup target add $triple
  if ($LASTEXITCODE -ne 0) { throw "rustup target add $triple failed with exit code $LASTEXITCODE" }
}

if ($Fast -and $Rebuild) {
  throw "Use either -Fast or -Rebuild, not both."
}

Write-Host "==> Poetry deps"
$previousPython = ""
Push-Location "$Root\backend"
try {
  $previousPython = (poetry env info -e 2>$null)
  if ($previousPython) { $previousPython = "$previousPython".Trim() }
} catch {
  $previousPython = ""
}
Pop-Location
$python = Find-PythonForTriple $triple
if (-not $python) {
  throw "No Python matching $triple. Install a 3.11+ interpreter for that architecture and rerun."
}
$poetryStampPath = Join-Path $Root "backend\dist\poetry.stamp"
$poetryStamp = Get-BuildStamp "poetry" ""
$samePython = (Normalize-Dir (Get-VenvHome $previousPython)) -eq (Normalize-Dir (Split-Path $python))
$switchedPoetry = $false
$sidecar = Join-Path $Root "backend\dist\prometheus-backend.exe"
try {
  if ($Fast) {
    if (-not (Test-Path -LiteralPath $sidecar)) {
      throw "-Fast needs backend\dist\prometheus-backend.exe. Run once without -Fast (or with -Rebuild)."
    }
    Write-Host "==> Poetry deps (skipped, -Fast)"
  } elseif ($samePython -and (Test-SavedStamp $poetryStampPath $poetryStamp)) {
    Write-Host "==> Poetry deps (unchanged)"
  } else {
    Push-Location "$Root\backend"
    if (-not $samePython) {
      poetry env use $python
      if ($LASTEXITCODE -ne 0) { throw "poetry env use failed with exit code $LASTEXITCODE" }
      $switchedPoetry = $true
    }
    poetry install --no-interaction --with dev --no-root
    if ($LASTEXITCODE -ne 0) { throw "poetry install failed with exit code $LASTEXITCODE" }
    Pop-Location
    Save-Stamp $poetryStampPath $poetryStamp
  }

  $iconIco = Join-Path $Root "src-tauri\icons\icon.ico"
  $iconIcns = Join-Path $Root "src-tauri\icons\icon.icns"
  if (-not (Test-Path $iconIco) -or -not (Test-Path $iconIcns)) {
    Write-Host "==> Icons"
    Push-Location "$Root\backend"
    poetry run python "$Root\scripts\make_tauri_icons.py"
    if ($LASTEXITCODE -ne 0) { throw "icon generation failed with exit code $LASTEXITCODE" }
    Pop-Location
  } else {
    Write-Host "==> Icons (already present)"
  }

  $sidecarStampPath = Join-Path $Root "backend\dist\sidecar.stamp"
  $sidecarStamp = Get-BuildStamp "sidecar" ""
  if ($Fast) {
    if (-not (Test-Path -LiteralPath $sidecar)) {
      throw "-Fast needs backend\dist\prometheus-backend.exe. Run once without -Fast (or with -Rebuild)."
    }
    # Wave34: -Fast silently froze a Nov-11 sidecar (PE 0.1.3, no GET /ready) into
    # a 0.2.0 NSIS. Refuse when backend inputs drifted from the saved stamp.
    if (-not (Test-SavedStamp $sidecarStampPath $sidecarStamp)) {
      throw "-Fast refuses a stale sidecar: backend inputs changed since the last PyInstaller freeze. Rerun without -Fast (or with -Rebuild)."
    }
    Write-Host "==> PyInstaller sidecar (skipped, -Fast; stamp matches)"
  } elseif ((Test-Path -LiteralPath $sidecar) -and (Test-SavedStamp $sidecarStampPath $sidecarStamp)) {
    Write-Host "==> PyInstaller sidecar (unchanged)"
  } else {
    Write-Host "==> PyInstaller sidecar"
    Push-Location "$Root\backend"
    # PyInstaller logs INFO lines to stderr. With output redirected (`*>&1`, CI, a log file),
    # Windows PowerShell turns each line into an error record, and "Stop" aborts the build.
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    poetry run pyinstaller --noconfirm prometheus-backend.spec
    $pyiExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($pyiExit -ne 0) { throw "pyinstaller failed with exit code $pyiExit" }
    Pop-Location
    if (-not (Test-Path -LiteralPath $sidecar)) {
      throw "PyInstaller did not produce backend/dist/prometheus-backend.exe"
    }
    Save-Stamp $sidecarStampPath $sidecarStamp
  }

  # PE FileVersion must match the product version (Wave35: catch frozen 0.1.3 in a 0.2.0 ship).
  $expectedVer = "0.2.0"
  $tauriConf = Join-Path $Root "src-tauri\tauri.conf.json"
  if (Test-Path -LiteralPath $tauriConf) {
    $m = Select-String -LiteralPath $tauriConf -Pattern '"version"\s*:\s*"([^"]+)"' | Select-Object -First 1
    if ($m) { $expectedVer = [string]$m.Matches[0].Groups[1].Value }
  }
  $peInfo = (Get-Item -LiteralPath $sidecar).VersionInfo
  $peFile = ([string]$peInfo.FileVersion).Trim()
  $peProd = ([string]$peInfo.ProductVersion).Trim()
  $peOk = ($peFile -eq $expectedVer) -or ($peFile -eq "$expectedVer.0") -or
          ($peProd -eq $expectedVer) -or ($peProd -eq "$expectedVer.0")
  if (-not $peOk) {
    throw "Sidecar PE version mismatch: FileVersion='$peFile' ProductVersion='$peProd' expected '$expectedVer' (or $expectedVer.0). Update prometheus-backend.version.txt and rebuild without -Fast."
  }
  Write-Host "Sidecar PE FileVersion=$peFile ProductVersion=$peProd (ok for $expectedVer)"

$binDir = Join-Path $Root "src-tauri\binaries"
New-Item -ItemType Directory -Force -Path $binDir | Out-Null
$named = Join-Path $binDir "prometheus-backend-$triple.exe"
Copy-Item $sidecar $named -Force
Write-Host "Sidecar copied to src-tauri/binaries/prometheus-backend-$triple.exe"

if (-not $env:CARGO_BUILD_JOBS) {
  $env:CARGO_BUILD_JOBS = [string][Environment]::ProcessorCount
}
if (-not $env:CARGO_INCREMENTAL) {
  $env:CARGO_INCREMENTAL = "1"
}
if ((Get-Command sccache -ErrorAction SilentlyContinue) -and -not $env:RUSTC_WRAPPER) {
  $env:RUSTC_WRAPPER = "sccache"
  Write-Host "==> sccache on"
}
Write-Host "==> Rust compile jobs $($env:CARGO_BUILD_JOBS)"

# F13: stage Playwright Chromium into src-tauri/resources/browsers/chromium so
# NSIS ships <install>/browsers/chromium (pin path). Skip with PROMETHEUS_SKIP_CHROMIUM_BUNDLE=1.
if (-not ($env:PROMETHEUS_SKIP_CHROMIUM_BUNDLE -and
    "$env:PROMETHEUS_SKIP_CHROMIUM_BUNDLE".Trim().ToLower() -in @("1", "true", "yes", "on"))) {
  Write-Host "==> Stage packaged Chromium (F13)"
  powershell -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\stage-packaged-chromium.ps1")
  if ($LASTEXITCODE -ne 0) { throw "stage-packaged-chromium.ps1 failed with exit code $LASTEXITCODE" }
  $chromiumExe = Join-Path $Root "src-tauri\resources\browsers\chromium\chrome.exe"
  if (-not (Test-Path -LiteralPath $chromiumExe)) {
    throw "Chromium staging did not produce $chromiumExe"
  }
} else {
  Write-Host "==> Stage packaged Chromium (skipped, PROMETHEUS_SKIP_CHROMIUM_BUNDLE)"
}

Write-Host "==> Frontend + Tauri NSIS (current user)"
Install-NpmLocked "" "package-lock.json"
Install-NpmLocked "frontend" "frontend/package-lock.json"
Import-UpdaterSigningKey
$targetArgs = @()
if ($triple -ne $hostTriple) {
  $targetArgs = @("--target", $triple)
}
# Deprecated Tauri env: any value (including empty) prints a cargo warning.
Remove-Item Env:STATIC_VCRUNTIME -ErrorAction SilentlyContinue
# Cursor sandbox may inject npm_config_devdir; npm 11+ warns on unknown keys.
Remove-Item Env:npm_config_devdir -ErrorAction SilentlyContinue
Remove-Item Env:NPM_CONFIG_DEVDIR -ErrorAction SilentlyContinue
# --ci: an empty signing password must not open an interactive prompt.
# PowerShell drops an env var set to "", so the password check above cannot keep it.
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"  # tauri logs Info lines to stderr (see PyInstaller above)
npm run tauri:build -- --ci @targetArgs
$tauriExit = $LASTEXITCODE
$ErrorActionPreference = $prevEap
$global:LASTEXITCODE = $tauriExit
if ($LASTEXITCODE -ne 0) { throw "tauri build failed with exit code $LASTEXITCODE" }
} finally {
  if ($switchedPoetry -and $previousPython) {
    Push-Location "$Root\backend"
    poetry env use $previousPython | Out-Host
    Pop-Location
  }
}

$archTag = "x64"
if ($triple -like "aarch64*") { $archTag = "arm64" }
$distDir = Join-Path $Root "dist"
$releaseDir = Join-Path $Root "releases"

function Find-NsisSetup([string]$ArchTag, [string]$Triple) {
  $search = @(
    (Join-Path $Root "src-tauri\target\release\bundle\nsis"),
    (Join-Path $Root "src-tauri\target\$Triple\release\bundle\nsis")
  )
  if ($env:CARGO_TARGET_DIR) {
    $search += (Join-Path $env:CARGO_TARGET_DIR "release\bundle\nsis")
    $search += (Join-Path $env:CARGO_TARGET_DIR "$Triple\release\bundle\nsis")
  }
  $found = $search | ForEach-Object {
    if (Test-Path $_) {
      Get-ChildItem -Path $_ -Filter "Prometheus_*${ArchTag}-setup.exe" -ErrorAction SilentlyContinue
    }
  } | Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
  return $found
}

function Publish-Setup([System.IO.FileInfo]$Setup, [string]$DestName) {
  New-Item -ItemType Directory -Force -Path $distDir | Out-Null
  New-Item -ItemType Directory -Force -Path $releaseDir | Out-Null
  foreach ($dir in @($distDir, $releaseDir)) {
    Copy-Item -LiteralPath $Setup.FullName -Destination (Join-Path $dir $DestName) -Force
    $sig = "$($Setup.FullName).sig"
    if (Test-Path -LiteralPath $sig) {
      Copy-Item -LiteralPath $sig -Destination (Join-Path $dir "$DestName.sig") -Force
    }
  }
  Write-Host "Installer: $(Join-Path $releaseDir $DestName)"
}

$userSetup = Find-NsisSetup $archTag $triple
if (-not $userSetup) {
  throw "Tauri build finished without Prometheus_*${archTag}-setup.exe"
}
$userHash = (Get-FileHash -LiteralPath $userSetup.FullName -Algorithm SHA256).Hash
Publish-Setup $userSetup $userSetup.Name

$adminConfig = Join-Path $Root "src-tauri\windows\admin-bundle.json"
Write-Host "==> NSIS (per machine, administrator)"
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
npm run tauri -- bundle --bundles nsis --ci --config $adminConfig @targetArgs
$tauriExit = $LASTEXITCODE
$ErrorActionPreference = $prevEap
$global:LASTEXITCODE = $tauriExit
if ($LASTEXITCODE -ne 0) { throw "tauri bundle (admin) failed with exit code $LASTEXITCODE" }
$adminSetup = Find-NsisSetup $archTag $triple
if (-not $adminSetup) {
  throw "Admin bundle finished without Prometheus_*${archTag}-setup.exe"
}
$adminHash = (Get-FileHash -LiteralPath $adminSetup.FullName -Algorithm SHA256).Hash
if ($adminHash -eq $userHash) {
  throw "Admin installer is identical to the user installer. The perMachine bundle did not replace the NSIS output."
}
if ($adminSetup.Name -notmatch '-setup\.exe$') {
  throw "Unexpected NSIS name: $($adminSetup.Name)"
}
$adminName = $adminSetup.Name -replace '-setup\.exe$', '-setup-admin.exe'
Publish-Setup $adminSetup $adminName
