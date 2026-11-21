#Requires -Version 5.1
<#
.SYNOPSIS
  Wave91 operator product-on soak runner (isolated PROMETHEUS_DATA_DIR + env).

.DESCRIPTION
  Arms the 16 inventoried dual-write→off flag pairs under an isolated data dir
  only. Does NOT flip product yaml / shipping defaults. Does NOT claim S0–S5 Go,
  leap, or Actions remote green.

  Safe by default: requires -Execute (sets PROMETHEUS_OPERATOR_PRODUCT_ON_SOAK=1).
  Without -Execute prints status and exits 0.

.PARAMETER Execute
  Run the isolated soak (opt-in).

.PARAMETER DataDir
  Optional isolated lab data dir. Defaults to a temp directory. Refuses
  checkout user_data / packaged AppData\Prometheus.

.PARAMETER Keep
  Keep the temp data dir after the run.

.PARAMETER JsonOut
  Optional JSON report path (default: docs/release/operator-product-on-soak-last.json).
#>
[CmdletBinding()]
param(
    [switch]$Execute,
    [string]$DataDir = "",
    [switch]$Keep,
    [string]$JsonOut = ""
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

if (-not $JsonOut) {
    $JsonOut = Join-Path $PSScriptRoot "operator-product-on-soak-last.json"
}

Write-Host "=== operator_product_on_soak status ==="
Write-Host "repo:     $Root"
Write-Host "Execute:  $Execute"
Write-Host "DataDir:  $(if ($DataDir) { $DataDir } else { '(temp)' })"
Write-Host "JsonOut:  $JsonOut"
Write-Host ""
Write-Host "Honesty: does not flip shipping defaults; S0-S5 remain Not Go;"
Write-Host "         Actions remote still requires leap + push + green/red."
Write-Host "         Wave91 did not re-touch .github/workflows/ci.yml (already complete)."

if (-not $Execute) {
    Write-Host ""
    Write-Host "NO-OP: pass -Execute to run the isolated soak."
    Write-Host "Example:"
    Write-Host "  powershell -NoProfile -File docs/release/operator_product_on_soak.ps1 -Execute"
    exit 0
}

$env:PROMETHEUS_OPERATOR_PRODUCT_ON_SOAK = "1"
$env:PYTHONPATH = (Join-Path $Root "backend")

$pyArgs = @(
    "-m", "runtime.operator_product_on_soak",
    "--json-out", $JsonOut
)
if ($DataDir) {
    $pyArgs += @("--data-dir", $DataDir)
}
if ($Keep) {
    $pyArgs += "--keep"
}

Push-Location (Join-Path $Root "backend")
try {
    $poetry = Get-Command poetry -ErrorAction SilentlyContinue
    if ($poetry) {
        & poetry run python @pyArgs
        $code = $LASTEXITCODE
    } else {
        & python @pyArgs
        $code = $LASTEXITCODE
    }
} finally {
    Pop-Location
    Remove-Item Env:PROMETHEUS_OPERATOR_PRODUCT_ON_SOAK -ErrorAction SilentlyContinue
}

if ($code -ne 0) {
    Write-Host "operator soak FAILED (exit $code)"
    exit $code
}
Write-Host "operator soak OK — report: $JsonOut"
Write-Host "shipping defaults still off; operator product-on decision still open"
exit 0
