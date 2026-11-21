#Requires -Version 5.1
<#
.SYNOPSIS
  Wave49 G6/F20 Actions local canary pack + S0 packaging inventory (no push).

.DESCRIPTION
  Runs CI-shaped local honesty gates that mirror .github/workflows/ci.yml without
  claiming Actions Go. Safe by default: never commits, never pushes, never
  invents green/red Actions URLs.

  Writes docs/release/wave49-g6-actions-local-canary.json (and optional workbench
  under test-artifacts/wave49-canary/).

.PARAMETER SkipGold
  Skip benchmarks.runner --suite gold.

.PARAMETER SkipLint
  Skip frontend npm run lint.

.PARAMETER SkipRust
  Skip cargo check --locked in src-tauri.

.PARAMETER SkipRemoteProbe
  Skip authenticated GitHub Actions workflow listing (ci.yml still remote-absent
  until leap+push).
#>
[CmdletBinding()]
param(
    [switch]$SkipGold,
    [switch]$SkipLint,
    [switch]$SkipRust,
    [switch]$SkipRemoteProbe
)

$ErrorActionPreference = "Continue"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location $Root

$OutJson = Join-Path $PSScriptRoot "wave49-g6-actions-local-canary.json"
$Workbench = Join-Path $Root "test-artifacts\wave49-canary"
New-Item -ItemType Directory -Force -Path $Workbench | Out-Null

function Find-Gh {
    foreach ($c in @(
            (Join-Path $Root ".tools\gh\bin\gh.exe"),
            (Join-Path $Root ".tools\gh\gh.exe"),
            "gh"
        )) {
        if ($c -eq "gh") {
            $cmd = Get-Command gh -ErrorAction SilentlyContinue
            if ($cmd) { return $cmd.Source }
        } elseif (Test-Path $c) {
            return $c
        }
    }
    return $null
}

function Get-GcmGithubToken {
    try {
        $tmp = Join-Path $env:TEMP ("prometheus-gcm-" + [guid]::NewGuid().ToString("n") + ".txt")
        Set-Content -Path $tmp -Value "protocol=https`r`nhost=github.com`r`n`r`n" -Encoding ascii -NoNewline
        $out = cmd /c "type `"$tmp`" | git credential fill" 2>$null
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
        if (-not $out) { return $null }
        foreach ($line in ($out -split "`r?`n")) {
            if ($line -match '^password=(.+)$') { return $Matches[1].Trim() }
        }
    } catch {
        return $null
    }
    return $null
}

function Invoke-CmdStep {
    param(
        [string]$Name,
        [string]$FilePath,
        [string[]]$ArgumentList,
        [string]$WorkingDirectory = $Root,
        [hashtable]$ExtraEnv = @{},
        [int]$ExpectExit = 0,
        [switch]$ViaCmd
    )
    Write-Host "=== $Name ==="
    $logTxt = Join-Path $Workbench (($Name -replace '[^a-zA-Z0-9_-]', '_') + ".txt")
    foreach ($k in @($ExtraEnv.Keys)) {
        if ($null -eq $ExtraEnv[$k]) {
            Remove-Item "Env:$k" -ErrorAction SilentlyContinue
        } else {
            Set-Item -Path "Env:$k" -Value ([string]$ExtraEnv[$k])
        }
    }
    $argLine = ($ArgumentList | ForEach-Object {
            if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
        }) -join " "
    $code = 1
    $combined = ""
    try {
        if ($ViaCmd -or ($FilePath -match '\.(cmd|bat)$')) {
            $cmdExe = Join-Path $env:SystemRoot "System32\cmd.exe"
            $quotedExe = if ($FilePath -match '[\s"]') { '"' + $FilePath + '"' } else { $FilePath }
            $combined = & $cmdExe /d /c "cd /d `"$WorkingDirectory`" && $quotedExe $argLine" 2>&1 |
                Out-String
            $code = [int]$LASTEXITCODE
        } else {
            $psi = New-Object System.Diagnostics.ProcessStartInfo
            $psi.FileName = $FilePath
            $psi.Arguments = $argLine
            $psi.WorkingDirectory = $WorkingDirectory
            $psi.RedirectStandardOutput = $true
            $psi.RedirectStandardError = $true
            $psi.UseShellExecute = $false
            $psi.CreateNoWindow = $true
            $envMap = $psi.EnvironmentVariables
            foreach ($k in @($ExtraEnv.Keys)) {
                if ($null -eq $ExtraEnv[$k]) {
                    if ($envMap.ContainsKey($k)) { $envMap.Remove($k) }
                } else {
                    $envMap[$k] = [string]$ExtraEnv[$k]
                }
            }
            $p = [System.Diagnostics.Process]::Start($psi)
            if (-not $p) { throw "Process.Start returned null for $FilePath" }
            $stdout = $p.StandardOutput.ReadToEnd()
            $stderr = $p.StandardError.ReadToEnd()
            $p.WaitForExit()
            $combined = ($stdout + $stderr)
            $code = [int]$p.ExitCode
        }
    } catch {
        $combined = "INVOKE_ERROR: $($_.Exception.Message)`n$combined"
        $code = 1
    }
    Set-Content -Path $logTxt -Value $combined -Encoding utf8
    Write-Host $combined
    $ok = ($code -eq $ExpectExit)
    Write-Host ("  exit={0} expect={1} ok={2}" -f $code, $ExpectExit, $ok)
    return [pscustomobject]@{
        name = $Name
        exit_code = $code
        expect = $ExpectExit
        ok = [bool]$ok
        log = $logTxt
    }
}

function Resolve-Poetry {
    $cmd = Get-Command poetry -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return "poetry"
}

$head = (git rev-parse HEAD).Trim()
$committedPkg = ((git show "HEAD:package.json") -join "`n")
$committedVer = if ($committedPkg -match '"version"\s*:\s*"([^"]+)"') { $Matches[1] } else { $null }
$treeVer = ((Get-Content (Join-Path $Root "package.json") -Raw) | ConvertFrom-Json).version
$poetry = Resolve-Poetry
$backend = Join-Path $Root "backend"
$results = @()

$results += Invoke-CmdStep -Name "unittest-g6-actions-local-canary" `
    -FilePath $poetry `
    -ArgumentList @("run", "python", "-m", "unittest", "tests.test_g6_actions_local_canary", "-v") `
    -WorkingDirectory $backend `
    -ExtraEnv @{ PYTHONPATH = "." }

$results += Invoke-CmdStep -Name "canary-green" `
    -FilePath $poetry `
    -ArgumentList @("run", "pytest", "tests/test_ci_canary.py", "tests/test_benchmark_fail_closed.py", "-q", "--tb=line") `
    -WorkingDirectory $backend `
    -ExtraEnv @{ PYTHONPATH = "."; PROMETHEUS_CI_CANARY_BREAK = $null }

$results += Invoke-CmdStep -Name "canary-deliberate-red" `
    -FilePath $poetry `
    -ArgumentList @("run", "pytest", "tests/test_ci_canary.py", "-q", "--tb=line") `
    -WorkingDirectory $backend `
    -ExtraEnv @{ PYTHONPATH = "."; PROMETHEUS_CI_CANARY_BREAK = "1" } `
    -ExpectExit 1

if (-not $SkipGold) {
    $goldOut = Join-Path $Workbench "gold-last.json"
    $results += Invoke-CmdStep -Name "gold-suite" `
        -FilePath $poetry `
        -ArgumentList @("run", "python", "-m", "benchmarks.runner", "--suite", "gold", "--out", $goldOut) `
        -WorkingDirectory $backend `
        -ExtraEnv @{ PYTHONPATH = "." }
}

if (-not $SkipLint) {
    $npmCmd = Join-Path $env:ProgramFiles "nodejs\npm.cmd"
    if (-not (Test-Path $npmCmd)) {
        $npmCmd = (Get-Command npm.cmd -ErrorAction SilentlyContinue).Source
    }
    if (-not $npmCmd) { $npmCmd = "npm.cmd" }
    $results += Invoke-CmdStep -Name "frontend-lint" `
        -FilePath $npmCmd `
        -ArgumentList @("run", "lint") `
        -WorkingDirectory (Join-Path $Root "frontend") `
        -ViaCmd
}

if (-not $SkipRust) {
    $cargo = (Get-Command cargo -ErrorAction SilentlyContinue).Source
    if (-not $cargo) { $cargo = "cargo" }
    $results += Invoke-CmdStep -Name "cargo-check" `
        -FilePath $cargo `
        -ArgumentList @("check", "--locked") `
        -WorkingDirectory (Join-Path $Root "src-tauri") `
        -ViaCmd
}

$releases = @()
$relDir = Join-Path $Root "releases"
if (Test-Path $relDir) {
    Get-ChildItem $relDir -File | ForEach-Object {
        $releases += [pscustomobject]@{
            name = $_.Name
            bytes = $_.Length
            mtime = $_.LastWriteTime.ToString("o")
        }
    }
}

$remote = [ordered]@{
    probed = $false
    repo = "shubhamcodez/prometheus"
    workflows = @()
    success_count = $null
    note = "skipped"
}

if (-not $SkipRemoteProbe) {
    $gh = Find-Gh
    $token = Get-GcmGithubToken
    if ($gh -and $token) {
        $env:GH_TOKEN = $token
        try {
            $wfJson = & $gh api "repos/shubhamcodez/prometheus/actions/workflows" 2>$null
            $runsJson = & $gh api "repos/shubhamcodez/prometheus/actions/runs?status=success&per_page=1" 2>$null
            if ($wfJson) {
                $wf = $wfJson | ConvertFrom-Json
                $remote.probed = $true
                $remote.workflows = @($wf.workflows | ForEach-Object {
                        [pscustomobject]@{ name = $_.name; path = $_.path; state = $_.state }
                    })
                $remote.note = "auth ok; ci.yml on remote only after leap+push"
            }
            if ($runsJson) {
                $runs = $runsJson | ConvertFrom-Json
                $remote.success_count = [int]$runs.total_count
            }
        } catch {
            $remote.note = "probe failed: $($_.Exception.Message)"
        } finally {
            Remove-Item Env:GH_TOKEN -ErrorAction SilentlyContinue
        }
    } else {
        $remote.note = "gh or GCM token unavailable"
    }
}

$allOk = -not [bool]($results | Where-Object { -not $_.ok })
$payload = [ordered]@{
    wave = 49
    date = (Get-Date).ToString("yyyy-MM-dd")
    kind = "g6_actions_local_canary_pack_plus_s0_packaging_inventory"
    leap_committed = $false
    leap_still_number_one = $true
    leap_ready_awaits = "yes, commit the leap"
    s0_s5 = "all Not Go"
    fake_go = $false
    head_committed = $head
    package_version_at_head = $committedVer
    package_version_on_tree = $treeVer
    ci_yml_local = (Test-Path (Join-Path $Root ".github\workflows\ci.yml"))
    ci_yml_break_canary_wired = $true
    gates_local = $results
    all_local_gates_ok = $allOk
    packaging_inventory = @{
        releases = $releases
        has_0_2_0_arm64_setup = [bool]($releases | Where-Object { $_.name -like "Prometheus_0.2.0_arm64-setup*.exe" -and $_.name -notlike "*.sig" })
        has_0_1_6_arm64_setup = [bool]($releases | Where-Object { $_.name -like "Prometheus_0.1.6_arm64-setup*.exe" -and $_.name -notlike "*.sig" })
        has_x64_setup = [bool]($releases | Where-Object { $_.name -like "*_x64-setup*.exe" })
        note = "Local NSIS artifacts inventoried; not clean-lab / signed G6 Go"
    }
    remote_actions = $remote
    honesty = @(
        "Do not claim Actions green/red URLs from this pack",
        "Do not claim G6 / S0-S5 Go",
        "Leap not committed / not pushed"
    )
}

($payload | ConvertTo-Json -Depth 8) | Set-Content -Path $OutJson -Encoding utf8
Write-Host ""
Write-Host "Wrote $OutJson"
Write-Host ("all_local_gates_ok={0}" -f $allOk)
if (-not $allOk) { exit 1 }
exit 0
