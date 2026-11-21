# Wave48 — create a local CurrentUser Code Signing EKU test cert + PFX if none exists.
# Test-signing only. Production EV/OV remains out-of-band.
#
# Usage:
#   powershell -ExecutionPolicy Bypass -File scripts/new-test-codesign-cert.ps1
param(
  [string]$Subject = "CN=Prometheus Wave48 Test Code Signing",
  [string]$OutDir = "",
  [switch]$TrustLocally
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
if (-not $OutDir) {
  $OutDir = Join-Path $Root "test-artifacts\wave48-authenticode"
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

$CodeSigningEku = "1.3.6.1.5.5.7.3.3"
$existing = @(Get-ChildItem Cert:\CurrentUser\My -ErrorAction SilentlyContinue | Where-Object {
  $ids = @($_.EnhancedKeyUsageList | ForEach-Object { $_.ObjectId })
  ($ids -contains $CodeSigningEku) -and $_.HasPrivateKey -and ($_.Subject -eq $Subject)
})
if ($existing.Count -gt 0) {
  $cert = $existing[0]
  Write-Host "Reusing $($cert.Thumbprint)"
} else {
  $cert = New-SelfSignedCertificate `
    -Type CodeSigningCert `
    -Subject $Subject `
    -FriendlyName "Prometheus Wave48 Test Code Signing" `
    -CertStoreLocation "Cert:\CurrentUser\My" `
    -KeyExportPolicy Exportable `
    -KeySpec Signature `
    -KeyLength 2048 `
    -HashAlgorithm SHA256 `
    -NotAfter (Get-Date).AddYears(2)
  Write-Host "Created $($cert.Thumbprint)"
}

$pfxPath = Join-Path $OutDir "prometheus-wave48-test-codesign.pfx"
$pwdPlain = "Wave48-Test-Only-Not-For-Production"
$secure = ConvertTo-SecureString -String $pwdPlain -Force -AsPlainText
Export-PfxCertificate -Cert $cert -FilePath $pfxPath -Password $secure | Out-Null
$cerPath = Join-Path $OutDir "prometheus-wave48-test-codesign.cer"
Export-Certificate -Cert $cert -FilePath $cerPath | Out-Null

if ($TrustLocally) {
  $store = New-Object System.Security.Cryptography.X509Certificates.X509Store("Root", "CurrentUser")
  $store.Open("ReadWrite")
  $have = $false
  foreach ($c in $store.Certificates) {
    if ($c.Thumbprint -eq $cert.Thumbprint) { $have = $true; break }
  }
  if (-not $have) { $store.Add($cert) }
  $store.Close()
}

$env:PROMETHEUS_AUTHENTICODE_THUMBPRINT = $cert.Thumbprint
$env:PROMETHEUS_AUTHENTICODE_PFX = $pfxPath
$env:PROMETHEUS_AUTHENTICODE_PFX_PASSWORD = $pwdPlain

[ordered]@{
  thumbprint = $cert.Thumbprint
  subject = $cert.Subject
  eku = $CodeSigningEku
  pfx = $pfxPath
  cer = $cerPath
  password_env = "PROMETHEUS_AUTHENTICODE_PFX_PASSWORD"
  production_ev_ov = "out-of-band"
} | ConvertTo-Json | Write-Host

Write-Host "Set PROMETHEUS_AUTHENTICODE_THUMBPRINT=$($cert.Thumbprint)"
exit 0
