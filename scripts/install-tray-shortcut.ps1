<#
.SYNOPSIS
  Installs a "M.A.T.T." Desktop & Start Menu shortcut that opens the Windows System Tray (^ taskbar) app.
  Does NOT enable auto-start on boot so M.A.T.T. only uses GPU/RAM when you explicitly launch it.
#>
param(
    [string]$Distro = '',
    [string]$LinuxUser = '',
    [string]$Root = '',
    [string]$NativeRoot = ''
)

$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'MATT'
[IO.Directory]::CreateDirectory($dir) | Out-Null

$trayScript = Join-Path $dir 'matt-tray.ps1'
Copy-Item -Force (Join-Path $PSScriptRoot 'matt-tray.ps1') $trayScript

$argParts = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', "`"$trayScript`"", '-StartOnLaunch')
if (-not [string]::IsNullOrWhiteSpace($Distro)) {
    if ($Distro -notmatch '^[\w.-]+$' -or $Root -notmatch '^/[\w ./-]+$') {
        throw 'Invalid WSL Distro or Root path.'
    }
    $argParts += @('-Distro', "`"$Distro`"", '-Root', "`"$Root`"")
    if (-not [string]::IsNullOrWhiteSpace($LinuxUser)) {
        if ($LinuxUser -notmatch '^[\w.-]+$') { throw 'Invalid LinuxUser.' }
        $argParts += @('-LinuxUser', "`"$LinuxUser`"")
    }
} elseif (-not [string]::IsNullOrWhiteSpace($NativeRoot)) {
    $argParts += @('-NativeRoot', "`"$NativeRoot`"")
}

$pwsh = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$shell = New-Object -ComObject WScript.Shell

foreach ($folder in @(
    [Environment]::GetFolderPath('Desktop'),
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'M.A.T.T.')
)) {
    [IO.Directory]::CreateDirectory($folder) | Out-Null
    $link = Join-Path $folder 'M.A.T.T..lnk'
    $sc = $shell.CreateShortcut($link)
    $sc.TargetPath = $pwsh
    $sc.Arguments = ($argParts -join ' ')
    $sc.WorkingDirectory = $dir
    $sc.WindowStyle = 7
    $sc.Description = 'Start M.A.T.T. in the Windows system tray (right-click ^ icon to stop & free GPU VRAM).'
    $sc.Save()
}

Write-Host "Installed M.A.T.T. system tray shortcut on Desktop and Start Menu."
Write-Host "Launch it when leaving home; right-click the M.A.T.T. icon in the ^ tray and choose 'Quit M.A.T.T.' to stop and free all GPU VRAM."
