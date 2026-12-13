$ErrorActionPreference = "Stop"
$Root = "D:\JARVIS"
Set-Location $Root
$id = [Security.Principal.WindowsIdentity]::GetCurrent()
$p = New-Object Security.Principal.WindowsPrincipal($id)
$elev = $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
"elevated=$elev pid=$PID time=$(Get-Date -Format o)" | Set-Content -LiteralPath "D:\JARVIS\test-artifacts\wave48-f24-elev\elevated-ran.txt"
& powershell -NoProfile -ExecutionPolicy Bypass -File "$Root\scripts\arm-f24-elevated-firewall.ps1" -NoElevate -Prove -RulePrefix "PrometheusF24BrowserEgress-Wave48" -EvidenceName "wave48-f24-elevated-firewall-arm.json"
$ec = $LASTEXITCODE
"exit=$ec" | Add-Content -LiteralPath "D:\JARVIS\test-artifacts\wave48-f24-elev\elevated-ran.txt"
exit $ec
