param(
    [Parameter(Mandatory)][string]$Distro,
    [Parameter(Mandatory)][string]$LinuxUser,
    [Parameter(Mandatory)][string]$Root,
    [Parameter(Mandatory)][string]$StatePage,
    [Parameter(Mandatory)][string]$Origin
)
$ErrorActionPreference = 'Stop'
if ($Distro -notmatch '^[\w.-]+$' -or $LinuxUser -notmatch '^[\w.-]+$' -or
    $Root -notmatch '^/[\w ./-]+$' -or $StatePage -notmatch '^/[\w ./-]+$' -or
    $Origin -notmatch '^https://[a-zA-Z0-9.-]+\.ts\.net(:[0-9]+)?$') {
    throw 'Check the distribution, checkout and private HTTPS address.'
}
$dir = Join-Path $env:LOCALAPPDATA 'MATT'
[IO.Directory]::CreateDirectory($dir) | Out-Null
$template = [IO.File]::ReadAllText((Join-Path $PSScriptRoot 'pair-iphone.cmd'))
$unc = '\\wsl.localhost\' + $Distro + $StatePage.Replace('/', '\')
$content = $template.Replace('@DISTRO@',$Distro).Replace('@USER@',$LinuxUser).Replace('@ROOT@',$Root).Replace('@STATEPAGE@',$unc).Replace('@ORIGIN@',$Origin)
$launcher = Join-Path $dir 'Pair-MATT.cmd'
$link = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Pair M.A.T.T.lnk'
$shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($link)
$wsl = Join-Path $env:SystemRoot 'System32\wsl.exe'
if ((Test-Path $link) -and $shortcut.TargetPath -ne $launcher -and
    !($shortcut.TargetPath -eq $wsl -and $shortcut.Arguments -like '*scripts/pair-computer.sh*')) {
    throw 'Another desktop shortcut already has this name.'
}
[IO.File]::WriteAllText($launcher,($content -replace '\r?\n',"`r`n"),[Text.Encoding]::ASCII)
$shortcut.TargetPath = $launcher
$shortcut.Arguments = ''
$shortcut.WorkingDirectory = $dir
$shortcut.Description = 'Generate a one-time pairing QR for this iPhone.'
$shortcut.Save()
