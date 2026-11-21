# Wave47 — Authenticode sign pipeline (dry-run / fail-closed / live sign).
# Signs NSIS/sidecar PE files when a Code Signing cert or PFX is available.
#
# Env (optional):
#   PROMETHEUS_AUTHENTICODE_THUMBPRINT  — cert thumbprint in CurrentUser\My or LocalMachine\My
#   PROMETHEUS_AUTHENTICODE_PFX         — path to .pfx
#   PROMETHEUS_AUTHENTICODE_PFX_PASSWORD
#   PROMETHEUS_AUTHENTICODE_TIMESTAMP   — timestamp URL (default DigiCert)
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts/sign-authenticode.ps1 -DryRun
#   powershell -ExecutionPolicy Bypass -File scripts/sign-authenticode.ps1 -Path src-tauri\target\release\bundle\nsis\Prometheus_0.2.0_arm64-setup.exe
param(
  [string]$Path = "",
  [switch]$DryRun,
  [switch]$VerifyOnly
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$CodeSigningEku = "1.3.6.1.5.5.7.3.3"
$TimestampUrl = if ($env:PROMETHEUS_AUTHENTICODE_TIMESTAMP) {
  $env:PROMETHEUS_AUTHENTICODE_TIMESTAMP
} else {
  "http://timestamp.digicert.com"
}

function Find-SignTool {
  $kits = @(
    "${env:ProgramFiles(x86)}\Windows Kits\10\bin",
    "${env:ProgramFiles}\Windows Kits\10\bin"
  )
  $archPrefs = @("arm64", "x64", "x86", "arm")
  foreach ($kit in $kits) {
    if (-not (Test-Path -LiteralPath $kit)) { continue }
    $versions = Get-ChildItem -LiteralPath $kit -Directory -ErrorAction SilentlyContinue |
      Sort-Object Name -Descending
    foreach ($ver in $versions) {
      foreach ($arch in $archPrefs) {
        $candidate = Join-Path $ver.FullName "$arch\signtool.exe"
        if (Test-Path -LiteralPath $candidate) { return $candidate }
      }
    }
  }
  $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  return $null
}

function Get-CodeSigningCerts {
  $out = @()
  foreach ($storePath in @("Cert:\CurrentUser\My", "Cert:\LocalMachine\My")) {
    Get-ChildItem $storePath -ErrorAction SilentlyContinue | ForEach-Object {
      $ekus = @($_.EnhancedKeyUsageList | ForEach-Object { $_.ObjectId })
      # Empty EKU list can mean "all uses" on some enterprise certs — still require
      # explicit Code Signing EKU or an explicit thumbprint override.
      $isCs = $ekus -contains $CodeSigningEku
      if ($isCs -and $_.HasPrivateKey) {
        $out += [PSCustomObject]@{
          Store = $storePath
          Subject = $_.Subject
          Thumbprint = $_.Thumbprint
          NotAfter = $_.NotAfter
        }
      }
    }
  }
  return $out
}

function Resolve-DefaultTarget {
  if ($Path) { return $Path }
  $nsis = Join-Path $Root "src-tauri\target\release\bundle\nsis"
  $arm = Get-ChildItem -LiteralPath $nsis -Filter "Prometheus_*_arm64-setup.exe" -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
  if ($arm) { return $arm.FullName }
  $sidecar = Join-Path $Root "src-tauri\target\release\prometheus-backend.exe"
  if (Test-Path -LiteralPath $sidecar) { return $sidecar }
  return ""
}

$signtool = Find-SignTool
$certs = @(Get-CodeSigningCerts)
$thumb = ($env:PROMETHEUS_AUTHENTICODE_THUMBPRINT -as [string]).Trim()
$pfx = ($env:PROMETHEUS_AUTHENTICODE_PFX -as [string]).Trim()
$target = Resolve-DefaultTarget

$evidence = [ordered]@{
  wave = 48
  finding = "F13"
  kind = "authenticode_pipeline"
  dry_run = [bool]$DryRun
  verify_only = [bool]$VerifyOnly
  signtool = $signtool
  target = $target
  code_signing_certs_found = @($certs | ForEach-Object { $_.Thumbprint })
  thumbprint_env = [bool]$thumb
  pfx_env = [bool]$pfx
  signed = $false
  verified = $false
  residual = ""
  detail = ""
  timestamp = (Get-Date).ToString("o")
}

$evidencePath = Join-Path $Root "docs\release\wave48-f13-authenticode-pipeline.json"
New-Item -ItemType Directory -Force -Path (Split-Path $evidencePath) | Out-Null

if (-not $signtool) {
  $evidence.residual = "signtool.exe missing (Windows SDK)"
  $evidence.detail = "fail-closed: no signtool"
  $evidence | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $evidencePath -Encoding utf8
  Write-Error $evidence.detail
  exit 2
}

if (-not $certs -and -not $thumb -and -not $pfx) {
  $evidence.residual = "no Code Signing EKU cert (1.3.6.1.5.5.7.3.3) with private key; no PROMETHEUS_AUTHENTICODE_THUMBPRINT / PROMETHEUS_AUTHENTICODE_PFX"
  $evidence.detail = "fail-closed: Authenticode cert/token missing — pipeline + dry-run only"
  $evidence | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $evidencePath -Encoding utf8
  Write-Host $evidence.detail
  if ($DryRun) { exit 0 }
  exit 3
}

if (-not $target -or -not (Test-Path -LiteralPath $target)) {
  $evidence.residual = "no target PE/NSIS to sign"
  $evidence.detail = "fail-closed: missing -Path / default NSIS/sidecar"
  $evidence | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $evidencePath -Encoding utf8
  Write-Error $evidence.detail
  exit 4
}

if ($VerifyOnly) {
  & $signtool verify /pa /v $target
  $evidence.verified = ($LASTEXITCODE -eq 0)
  $evidence.detail = if ($evidence.verified) { "verify ok" } else { "verify failed exit=$LASTEXITCODE" }
  $evidence | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $evidencePath -Encoding utf8
  exit $(if ($evidence.verified) { 0 } else { 5 })
}

if ($DryRun) {
  $evidence.detail = "dry-run ok: signtool=$signtool target=$target certs=$($certs.Count) thumb_env=$([bool]$thumb) pfx_env=$([bool]$pfx)"
  $evidence.residual = if (-not $certs -and -not $thumb -and -not $pfx) {
    "no Code Signing cert/token"
  } else {
    ""
  }
  $evidence | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $evidencePath -Encoding utf8
  Write-Host $evidence.detail
  exit 0
}

# Live sign
$signArgs = @("sign", "/fd", "SHA256", "/td", "SHA256", "/tr", $TimestampUrl)
if ($pfx) {
  $signArgs += @("/f", $pfx)
  if ($env:PROMETHEUS_AUTHENTICODE_PFX_PASSWORD) {
    $signArgs += @("/p", $env:PROMETHEUS_AUTHENTICODE_PFX_PASSWORD)
  }
} elseif ($thumb) {
  $signArgs += @("/sha1", $thumb)
} else {
  $signArgs += @("/sha1", $certs[0].Thumbprint)
}
$signArgs += $target
& $signtool @signArgs
if ($LASTEXITCODE -ne 0) {
  $evidence.detail = "signtool sign failed exit=$LASTEXITCODE"
  $evidence.residual = "sign failed"
  $evidence | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $evidencePath -Encoding utf8
  Write-Error $evidence.detail
  exit 6
}
& $signtool verify /pa $target
$evidence.signed = $true
$evidence.verified = ($LASTEXITCODE -eq 0)
$evidence.detail = if ($evidence.verified) { "signed+verified" } else { "signed but verify failed" }
$evidence | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $evidencePath -Encoding utf8
Write-Host $evidence.detail
exit $(if ($evidence.verified) { 0 } else { 7 })
