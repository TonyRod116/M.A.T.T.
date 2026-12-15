# Install compiled M.A.T.T..exe into %LOCALAPPDATA%\MATT and create Desktop + Start Menu shortcuts.
param(
    [string]$SourceExe = "",
    [switch]$Launch
)

$ErrorActionPreference = "Stop"

if (-not $SourceExe) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    $candidate = Join-Path $repoRoot "desktop\src-tauri\target\x86_64-pc-windows-msvc\release\MATT.exe"
    if (-not (Test-Path $candidate)) {
        $candidate = Join-Path $repoRoot "desktop\src-tauri\target\release\MATT.exe"
    }
    $SourceExe = $candidate
}

if (-not (Test-Path $SourceExe)) {
    throw "MATT.exe not found at $SourceExe. Build it first with cargo-xwin or cargo build --release."
}

$installDir = Join-Path $env:LOCALAPPDATA "MATT"
New-Item -ItemType Directory -Force -Path $installDir | Out-Null
$destExe = Join-Path $installDir "MATT.exe"

# Stop running instance cleanly before replacing binary
Get-Process -Name "MATT" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300
Copy-Item -Path $SourceExe -Destination $destExe -Force

$wsh = New-Object -ComObject WScript.Shell
$shortcuts = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "M.A.T.T..lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "M.A.T.T..lnk")
)

foreach ($lnkPath in $shortcuts) {
    $sc = $wsh.CreateShortcut($lnkPath)
    $sc.TargetPath = $destExe
    $sc.WorkingDirectory = $installDir
    $sc.Description = "M.A.T.T. — Much Above Typical Tech (Alt+Space Visor HUD)"
    $sc.Save()
}

Write-Host "Installed M.A.T.T. to $destExe and created Desktop + Start Menu shortcuts."
if ($Launch) {
    Start-Process -FilePath $destExe
}
