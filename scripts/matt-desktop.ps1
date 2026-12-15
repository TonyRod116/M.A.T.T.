# Launch M.A.T.T. Desktop in a dedicated lightweight Chromium app window on Windows (0 Electron bloat).
param(
    [int]$Port = 8794,
    [string]$Distro = ""
)

$ErrorActionPreference = "Stop"
$url = "http://127.0.0.1:$Port/desktop"

# Verify gateway is reachable; if not, ask WSL systemd user unit to start it.
$ready = $false
try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/pair" -UseBasicParsing -TimeoutSec 2
    if ($resp.StatusCode -eq 200) { $ready = $true }
} catch {}

if (-not $ready) {
    $wslArgs = @()
    if ($Distro) { $wslArgs += @("-d", $Distro) }
    $wslArgs += @("bash", "-lc", "systemctl --user start matt-local.service")
    Start-Process -FilePath "wsl.exe" -ArgumentList $wslArgs -WindowStyle Hidden -Wait
    Start-Sleep -Seconds 2
}

$browserCandidates = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "${env:ProgramFiles}\Microsoft\Edge\Application\msedge.exe",
    "${env:ProgramFiles}\Google\Chrome\Application\chrome.exe",
    "${env:LocalAppData}\Google\Chrome\Application\chrome.exe"
)
$browser = $browserCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($browser) {
    $profileDir = Join-Path $env:LOCALAPPDATA "MATTDesktop"
    Start-Process -FilePath $browser -ArgumentList @(
        "--app=$url",
        "--user-data-dir=$profileDir",
        "--window-size=1360,860",
        "--class=MATTDesktop"
    )
} else {
    Start-Process $url
}
