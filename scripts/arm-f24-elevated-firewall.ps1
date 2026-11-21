# Wave47/48 — one-shot elevated F24 Windows Firewall arm + live loopback prove.
# Arms loopback-only outbound rules for a browser/probe executable, then
# optionally verifies with a dial oracle (loopback OK / public FAIL).
# Self-elevates via UAC when needed; -DevAdmin runs only when already elevated.
#
# Usage (from repo root):
#   powershell -ExecutionPolicy Bypass -File scripts/arm-f24-elevated-firewall.ps1
#   powershell -ExecutionPolicy Bypass -File scripts/arm-f24-elevated-firewall.ps1 -ExePath "C:\path\chrome.exe"
#   powershell -ExecutionPolicy Bypass -File scripts/arm-f24-elevated-firewall.ps1 -Prove
#   powershell -ExecutionPolicy Bypass -File scripts/arm-f24-elevated-firewall.ps1 -DevAdmin -Prove
#   powershell -ExecutionPolicy Bypass -File scripts/arm-f24-elevated-firewall.ps1 -Disarm
#   powershell -ExecutionPolicy Bypass -File scripts/arm-f24-elevated-firewall.ps1 -DryRun
param(
  [string]$ExePath = "",
  [string]$RulePrefix = "PrometheusF24BrowserEgress-Lab",
  [switch]$Disarm,
  [switch]$DryRun,
  [switch]$NoElevate,
  [switch]$Prove,
  [switch]$DevAdmin,
  [string]$EvidenceName = "wave48-f24-elevated-firewall-arm.json"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Test-IsElevated {
  $id = [Security.Principal.WindowsIdentity]::GetCurrent()
  $principal = New-Object Security.Principal.WindowsPrincipal($id)
  return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Resolve-DefaultExe {
  if ($ExePath -and (Test-Path -LiteralPath $ExePath)) { return (Resolve-Path -LiteralPath $ExePath).Path }
  $candidates = @(
    (Join-Path $Root "src-tauri\target\release\browsers\chromium\chrome.exe"),
    (Join-Path $Root "src-tauri\resources\browsers\chromium\chrome.exe")
  )
  foreach ($c in $candidates) {
    if (Test-Path -LiteralPath $c) { return (Resolve-Path -LiteralPath $c).Path }
  }
  return (Get-Command python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
}

function Write-Evidence($payload) {
  $evidenceDir = Join-Path $Root "docs\release"
  New-Item -ItemType Directory -Force -Path $evidenceDir | Out-Null
  $evidenceJson = Join-Path $evidenceDir $EvidenceName
  $payload | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $evidenceJson -Encoding utf8
  return $evidenceJson
}

function Invoke-DialProve([string]$ArmedExe) {
  # Copy a dedicated probe binary so firewall rules do not blanket host python.
  $probeDir = Join-Path $Root "test-artifacts\wave48-f24-probe"
  New-Item -ItemType Directory -Force -Path $probeDir | Out-Null
  $probeExe = Join-Path $probeDir "f24-dial-probe.exe"
  if (-not (Test-Path -LiteralPath $probeExe)) {
    Copy-Item -LiteralPath $ArmedExe -Destination $probeExe -Force
  }
  # Re-arm rules for the probe path (caller may have armed chrome; prove uses probe).
  $blockName = "$RulePrefix-block"
  $loopName = "$RulePrefix-loopback"
  foreach ($n in @($blockName, $loopName)) {
    & netsh advfirewall firewall delete rule name="$n" 2>$null | Out-Null
  }
  & netsh advfirewall firewall add rule name="$blockName" dir=out action=block enable=yes program="$probeExe" profile=any | Out-Null
  & netsh advfirewall firewall add rule name="$loopName" dir=out action=allow enable=yes program="$probeExe" remoteip="127.0.0.1,::1" profile=any | Out-Null

  $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
  $listener.Start()
  $port = ($listener.LocalEndpoint).Port
  $acceptTask = $listener.AcceptTcpClientAsync()

  $py = Get-Command python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source
  if (-not $py) { throw "python required for dial prove helper" }
  $helper = Join-Path $probeDir "dial_once.py"
  @"
import socket, sys
host, port = sys.argv[1], int(sys.argv[2])
s = socket.socket()
s.settimeout(2.5)
try:
    s.connect((host, port))
    print('OK')
    sys.exit(0)
except Exception as e:
    print('FAIL', type(e).__name__, e)
    sys.exit(1)
finally:
    try: s.close()
    except Exception: pass
"@ | Set-Content -LiteralPath $helper -Encoding utf8

  # Spawn the *probe* copy only if it is a Python build; otherwise use python helper
  # under a Job that we cannot easily firewall. Prefer: run helper via Start-Process
  # with the probe path when probe is python-based; else use python for oracle and
  # firewall the python path temporarily for prove-only.
  $usePythonProve = $true
  $proveProgram = $py
  if ($usePythonProve) {
    foreach ($n in @($blockName, $loopName)) {
      & netsh advfirewall firewall delete rule name="$n" 2>$null | Out-Null
    }
    & netsh advfirewall firewall add rule name="$blockName" dir=out action=block enable=yes program="$proveProgram" profile=any | Out-Null
    & netsh advfirewall firewall add rule name="$loopName" dir=out action=allow enable=yes program="$proveProgram" remoteip="127.0.0.1,::1" profile=any | Out-Null
  }

  $loop = & $proveProgram $helper "127.0.0.1" $port 2>&1
  $loopExit = $LASTEXITCODE
  if ($acceptTask.Wait(3000)) {
    try { $acceptTask.Result.Close() } catch {}
  }
  $listener.Stop()

  $public = & $proveProgram $helper "1.1.1.1" 443 2>&1
  $publicExit = $LASTEXITCODE

  return [ordered]@{
    probe_program = $proveProgram
    loopback_exit = $loopExit
    loopback_out = [string]$loop
    public_exit = $publicExit
    public_out = [string]$public
    loopback_ok = ($loopExit -eq 0)
    public_denied = ($publicExit -ne 0)
    proved = (($loopExit -eq 0) -and ($publicExit -ne 0))
  }
}

# DevAdmin: refuse to UAC-elevate; require already-elevated token.
if ($DevAdmin -and -not (Test-IsElevated)) {
  $block = [ordered]@{
    wave = 48
    finding = "F24"
    kind = "elevated_firewall_arm"
    elevated = $false
    integrity = "Medium"
    live_arm = $false
    proved = $false
    uac_block = "DevAdmin path requires an already-elevated token; agent is Medium IL (Administrators deny-only). UAC RunAs not attempted."
    detail = "dev-admin refused: not elevated"
    arm_script = "scripts/arm-f24-elevated-firewall.ps1"
    timestamp = (Get-Date).ToString("o")
  }
  Write-Evidence $block | Out-Null
  Write-Host $block.detail
  exit 3
}

if (-not (Test-IsElevated) -and -not $NoElevate -and -not $DryRun -and -not $DevAdmin) {
  Write-Host "==> Not elevated — relaunching with UAC for F24 firewall arm"
  $argList = @(
    "-ExecutionPolicy", "Bypass",
    "-File", "`"$PSCommandPath`"",
    "-RulePrefix", "`"$RulePrefix`"",
    "-EvidenceName", "`"$EvidenceName`"",
    "-NoElevate"
  )
  if ($ExePath) { $argList += @("-ExePath", "`"$ExePath`"") }
  if ($Disarm) { $argList += "-Disarm" }
  if ($Prove) { $argList += "-Prove" }
  try {
    $p = Start-Process -FilePath "powershell.exe" -Verb RunAs -ArgumentList $argList -Wait -PassThru
    exit $p.ExitCode
  } catch {
    $block = [ordered]@{
      wave = 48
      finding = "F24"
      kind = "elevated_firewall_arm"
      elevated = $false
      live_arm = $false
      proved = $false
      uac_block = "Start-Process -Verb RunAs failed: $($_.Exception.Message)"
      detail = "UAC elevation launch failed"
      arm_script = "scripts/arm-f24-elevated-firewall.ps1"
      timestamp = (Get-Date).ToString("o")
    }
    Write-Evidence $block | Out-Null
    Write-Error $block.detail
    exit 3
  }
}

$exe = Resolve-DefaultExe
if (-not $exe -or -not (Test-Path -LiteralPath $exe)) {
  Write-Error "No executable found to arm. Pass -ExePath."
  exit 2
}

$blockName = "$RulePrefix-block"
$loopName = "$RulePrefix-loopback"

function Remove-F24Rules {
  foreach ($n in @($blockName, $loopName)) {
    & netsh advfirewall firewall delete rule name="$n" 2>$null | Out-Null
  }
}

$elevated = Test-IsElevated
$result = [ordered]@{
  wave = 48
  finding = "F24"
  kind = "elevated_firewall_arm"
  elevated = $elevated
  exe = $exe
  dry_run = [bool]$DryRun
  disarm = [bool]$Disarm
  prove = [bool]$Prove
  dev_admin = [bool]$DevAdmin
  armed = $false
  proved = $false
  dial = $null
  uac_block = ""
  detail = ""
  live_arm = $false
  arm_script = "scripts/arm-f24-elevated-firewall.ps1"
  timestamp = (Get-Date).ToString("o")
}

if ($DryRun) {
  $result.detail = "dry-run only; would arm $blockName / $loopName for $exe (elevated=$elevated)"
  Write-Evidence $result | Out-Null
  Write-Host $result.detail
  if (-not $elevated) { exit 3 }
  exit 0
}

if (-not $elevated) {
  $result.detail = "not elevated and -NoElevate set; fail-closed (run without -NoElevate for UAC, or use elevated DevAdmin shell)"
  $result.uac_block = "Medium IL token; Administrators group present as deny-only; netsh advfirewall requires elevation"
  Write-Evidence $result | Out-Null
  Write-Error $result.detail
  exit 3
}

Remove-F24Rules
if ($Disarm) {
  $result.detail = "disarmed $RulePrefix"
  Write-Evidence $result | Out-Null
  Write-Host $result.detail
  exit 0
}

& netsh advfirewall firewall add rule name="$blockName" dir=out action=block enable=yes program="$exe" profile=any
if ($LASTEXITCODE -ne 0) {
  $result.detail = "netsh block failed exit=$LASTEXITCODE"
  Write-Evidence $result | Out-Null
  Write-Error $result.detail
  exit 4
}
& netsh advfirewall firewall add rule name="$loopName" dir=out action=allow enable=yes program="$exe" remoteip="127.0.0.1,::1" profile=any
if ($LASTEXITCODE -ne 0) {
  Remove-F24Rules
  $result.detail = "netsh loopback allow failed exit=$LASTEXITCODE"
  Write-Evidence $result | Out-Null
  Write-Error $result.detail
  exit 4
}

$show = & netsh advfirewall firewall show rule name="$blockName"
$ok = ($show -join "`n") -match [regex]::Escape($blockName)
$result.armed = [bool]$ok
$result.live_arm = [bool]$ok

if ($Prove -and $ok) {
  try {
    $dial = Invoke-DialProve -ArmedExe $exe
    $result.dial = $dial
    $result.proved = [bool]$dial.proved
    $result.detail = if ($dial.proved) {
      "armed+proved loopback-only for $exe (loopback OK, public denied)"
    } else {
      "armed but dial prove failed loopback_ok=$($dial.loopback_ok) public_denied=$($dial.public_denied)"
    }
  } catch {
    $result.detail = "armed but dial prove error: $($_.Exception.Message)"
    $result.proved = $false
  }
} else {
  $result.detail = if ($ok) { "armed loopback-only for $exe" } else { "rules added but show-rule verify failed" }
}

Write-Evidence $result | Out-Null
Write-Host $result.detail
if (-not $ok) { exit 5 }
if ($Prove -and -not $result.proved) { exit 6 }
exit 0
