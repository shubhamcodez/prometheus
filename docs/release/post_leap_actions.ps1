#Requires -Version 5.1
<#
.SYNOPSIS
  Post-leap F20/S0 Actions helper: push leap SHA, wait for ci.yml green, record URLs.

.DESCRIPTION
  SAFE BY DEFAULT. Without -Execute this script only prints status and exits 0.
  It never creates the 0.2.0 leap commit. It refuses -Execute until HEAD's
  committed package.json version is 0.2.0 and HEAD is not the pre-leap pin
  e0ef7f39b3044726a1cd1e79b3c22f968d2ddb93.
  Wave45 dry-run: docs/release/WAVE45-LEAP-DRY-RUN.md + post-leap-actions-playbook.md
  Sequence after leap: -Execute (push+green) then -CanaryGuide (deliberate-red path).

.PARAMETER Execute
  Actually push (unless -SkipPush) and poll GitHub Actions for CI green.

.PARAMETER DryRun
  Force status-only mode (same as omitting -Execute).

.PARAMETER SkipPush
  When executing, do not git push (assume remote already has the leap SHA).

.PARAMETER CanaryGuide
  Print deliberate-red canary steps after green (does not leave main red).

.PARAMETER TimeoutMinutes
  Max wait for CI success (default 90).

.PARAMETER Repo
  GitHub owner/name (default shubhamcodez/prometheus).
#>
[CmdletBinding()]
param(
    [switch]$Execute,
    [switch]$DryRun,
    [switch]$SkipPush,
    [switch]$CanaryGuide,
    [int]$TimeoutMinutes = 90,
    [string]$Repo = "shubhamcodez/prometheus"
)

$ErrorActionPreference = "Stop"
$PreLeapPin = "e0ef7f39b3044726a1cd1e79b3c22f968d2ddb93"
$WorkflowName = "CI"
$EvidenceOut = Join-Path $PSScriptRoot "f20-ci-evidence\POST-LEAP-ACTIONS-URLS.md"

function Get-RepoRoot {
    $here = $PSScriptRoot
    # docs/release -> repo root
    return (Resolve-Path (Join-Path $here "..\..")).Path
}

function Find-Gh {
    $root = Get-RepoRoot
    $candidates = @(
        (Join-Path $root ".tools\gh\bin\gh.exe"),
        (Join-Path $root ".tools\gh\gh.exe"),
        "gh"
    )
    foreach ($c in $candidates) {
        if ($c -eq "gh") {
            $cmd = Get-Command gh -ErrorAction SilentlyContinue
            if ($cmd) { return $cmd.Source }
        } elseif (Test-Path $c) {
            return $c
        }
    }
    return $null
}

function Get-HeadSha {
    return (git rev-parse HEAD).Trim()
}

function Get-CommittedPackageVersion {
    # git show returns Object[] for multi-line files; -match on arrays filters
    # lines instead of setting $Matches — join first.
    $raw = @(git show "HEAD:package.json" 2>$null) -join "`n"
    if (-not $raw) { return $null }
    if ($raw -match '"version"\s*:\s*"([^"]+)"') {
        return $Matches[1]
    }
    return $null
}

function Test-LeapShaPresent {
    param([string]$Head, [string]$Version)
    if (-not $Head) { return $false }
    if ($Head -eq $PreLeapPin) { return $false }
    if ($Version -ne "0.2.0") { return $false }
    return $true
}

function Write-Status {
    param(
        [string]$Head,
        [string]$Version,
        [bool]$LeapReady,
        [string]$GhPath
    )
    Write-Host "=== post_leap_actions status ==="
    Write-Host "HEAD:              $Head"
    Write-Host "package.json@HEAD: $(if ($Version) { $Version } else { '(missing)' })"
    Write-Host "pre-leap pin:      $PreLeapPin"
    Write-Host "leap SHA detected: $LeapReady"
    Write-Host "gh:                $(if ($GhPath) { $GhPath } else { '(missing)' })"
    Write-Host "Execute requested: $($script:Execute -and -not $script:DryRun)"
    if (-not $LeapReady) {
        Write-Host ""
        Write-Host "NO-OP: leap commit not present (or still on 0.1.6 pin)."
        Write-Host "Create the 0.2.0 leap commit first (user phrase: yes, commit the leap)."
        Write-Host "This script will not commit. See docs/release/WAVE45-LEAP-DRY-RUN.md."
    } else {
        Write-Host ""
        Write-Host "Leap SHA present. Next: -Execute (push + CI green), then deliberate-red canary."
        Write-Host "Playbook: docs/release/post-leap-actions-playbook.md"
    }
}

$root = Get-RepoRoot
Set-Location $root

$head = Get-HeadSha
$version = Get-CommittedPackageVersion
$leap = Test-LeapShaPresent -Head $head -Version $version
$gh = Find-Gh

Write-Status -Head $head -Version $version -LeapReady $leap -GhPath $gh

if ($DryRun -or -not $Execute) {
    Write-Host ""
    Write-Host "Safe mode: no push, no Actions wait. Pass -Execute after leap exists."
    exit 0
}

if (-not $leap) {
    Write-Host "Refusing -Execute: leap SHA not detected."
    exit 2
}

if (-not $gh) {
    Write-Host "Refusing -Execute: gh not found (install portable gh under .tools/gh or PATH)."
    exit 3
}

# Auth smoke (does not print tokens)
& $gh api "repos/$Repo" --jq .full_name 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Refusing -Execute: gh cannot read repos/$Repo (auth residual)."
    exit 4
}

if (-not $SkipPush) {
    Write-Host "Pushing HEAD to origin..."
    git push origin HEAD
    if ($LASTEXITCODE -ne 0) {
        Write-Host "git push failed."
        exit 5
    }
} else {
    Write-Host "SkipPush: not pushing."
}

Write-Host "Waiting for workflow '$WorkflowName' success on $head (timeout ${TimeoutMinutes}m)..."
$deadline = (Get-Date).AddMinutes($TimeoutMinutes)
$greenUrl = $null
$lastStatus = ""

while ((Get-Date) -lt $deadline) {
    $json = & $gh run list --repo $Repo --workflow $WorkflowName --branch (git rev-parse --abbrev-ref HEAD) --limit 20 --json databaseId,url,status,conclusion,headSha,displayTitle 2>$null
    if ($LASTEXITCODE -eq 0 -and $json) {
        $runs = $json | ConvertFrom-Json
        $mine = @($runs | Where-Object { $_.headSha -eq $head })
        if ($mine.Count -gt 0) {
            $run = $mine[0]
            $lastStatus = "$($run.status)/$($run.conclusion)"
            Write-Host ("  run {0}: {1}" -f $run.databaseId, $lastStatus)
            if ($run.status -eq "completed" -and $run.conclusion -eq "success") {
                $greenUrl = $run.url
                break
            }
            if ($run.status -eq "completed" -and $run.conclusion -ne "success") {
                Write-Host "CI completed non-success: $($run.conclusion)"
                Write-Host "URL: $($run.url)"
                exit 6
            }
        } else {
            Write-Host "  no CI run yet for $head ..."
        }
    } else {
        Write-Host "  gh run list failed or empty (ci.yml may still be missing on remote)..."
    }
    Start-Sleep -Seconds 20
}

if (-not $greenUrl) {
    Write-Host "Timed out waiting for CI green on $head (last=$lastStatus)."
    exit 7
}

Write-Host "GREEN: $greenUrl"

$evidenceDir = Split-Path -Parent $EvidenceOut
if (-not (Test-Path $evidenceDir)) {
    New-Item -ItemType Directory -Force -Path $evidenceDir | Out-Null
}

$stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"
@"
# Post-leap Actions URLs (F20 / S0)

**Recorded:** $stamp  
**Leap SHA:** ``$head``  
**Repo:** ``$Repo``  
**Workflow:** ``$WorkflowName`` (``.github/workflows/ci.yml``)

## Green

- $greenUrl

## Deliberate red canary

- **pending** — run a disposable canary (see ``post-leap-actions-playbook.md``), then paste the failure URL here.
- Do **not** treat desktop-release reds as F20 CI canary.

## Local canary reminder

``````text
cd backend
PROMETHEUS_CI_CANARY_BREAK=1 poetry run pytest tests/test_ci_canary.py -q
# expect nonzero exit
``````
"@ | Set-Content -Path $EvidenceOut -Encoding utf8

Write-Host "Wrote $EvidenceOut"

if ($CanaryGuide) {
    Write-Host ""
    Write-Host "=== Deliberate red canary guide ==="
    Write-Host "1. Prefer disposable branch from $head (do not leave main red)."
    Write-Host "2. Actions → CI → Run workflow with break_canary=true (Wave49 workflow_dispatch input)."
    Write-Host "   Fallback: _FORCE_RED in test_ci_canary.py, then revert."
    Write-Host "3. Capture failure URL for workflow CI; re-run green; paste both URLs."
    Write-Host "4. Local pack (no push): docs/release/g6_actions_local_canary.ps1"
}

Write-Host "Done. F20 Actions still needs the deliberate-red URL before S0 Go."
exit 0
