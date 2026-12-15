<#
.SYNOPSIS
  Native Windows System Tray controller for M.A.T.T. (runs in the ^ taskbar area).
  Starts M.A.T.T. on demand when you leave home and stops it cleanly to free 100% of GPU VRAM & RAM.
#>
param(
    [string]$Distro = '',
    [string]$LinuxUser = '',
    [string]$Root = '',
    [string]$NativeRoot = '',
    [switch]$StartOnLaunch
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$wslExe = Join-Path $env:SystemRoot 'System32\wsl.exe'
$useWsl = (-not [string]::IsNullOrWhiteSpace($Distro)) -and (-not [string]::IsNullOrWhiteSpace($Root))

function Invoke-MattControl {
    param([string]$Action)
    try {
        if ($useWsl) {
            $args = @('-d', $Distro)
            if (-not [string]::IsNullOrWhiteSpace($LinuxUser)) { $args += @('-u', $LinuxUser) }
            $args += @('-e', '/bin/bash', '-lc', "cd '$Root' && python3 -B -m gateway.control $Action --json")
            $raw = & $wslExe @args 2>$null
        } else {
            $dir = if (-not [string]::IsNullOrWhiteSpace($NativeRoot)) { $NativeRoot } else { Split-Path -Parent $PSScriptRoot }
            Push-Location $dir
            try { $raw = & python -B -m gateway.control $Action --json 2>$null } finally { Pop-Location }
        }
        if ($raw) { return ($raw | Out-String | ConvertFrom-Json) }
    } catch {}
    return $null
}

function Invoke-MattTool {
    param([string]$Command)
    if ($useWsl) {
        $args = @('-d', $Distro)
        if (-not [string]::IsNullOrWhiteSpace($LinuxUser)) { $args += @('-u', $LinuxUser) }
        $args += @('-e', '/bin/bash', '-lc', "cd '$Root' && $Command")
        Start-Process -FilePath $wslExe -ArgumentList $args -WindowStyle Hidden
    } else {
        $dir = if (-not [string]::IsNullOrWhiteSpace($NativeRoot)) { $NativeRoot } else { Split-Path -Parent $PSScriptRoot }
        Start-Process -FilePath 'cmd.exe' -ArgumentList @('/c', "cd /d `"$dir`" && $Command") -WindowStyle Hidden
    }
}

function New-MattIcon {
    param([bool]$Active)
    $bmp = New-Object System.Drawing.Bitmap(32, 32)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $bgBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::FromArgb(255, 17, 19, 20))
    $g.FillEllipse($bgBrush, 1, 1, 30, 30)
    $ringColor = if ($Active) { [System.Drawing.Color]::FromArgb(255, 186, 222, 208) } else { [System.Drawing.Color]::FromArgb(255, 110, 120, 116) }
    $ringPen = New-Object System.Drawing.Pen($ringColor, 3)
    $g.DrawEllipse($ringPen, 4, 4, 24, 24)
    $dotBrush = New-Object System.Drawing.SolidBrush($ringColor)
    $g.FillEllipse($dotBrush, 11, 11, 10, 10)
    $g.Dispose(); $bgBrush.Dispose(); $ringPen.Dispose(); $dotBrush.Dispose()
    $icon = [System.Drawing.Icon]::FromHandle($bmp.GetHicon())
    $bmp.Dispose()
    return $icon
}

$iconRunning = New-MattIcon -Active $true
$iconStopped = New-MattIcon -Active $false

$tray = New-Object System.Windows.Forms.NotifyIcon
$tray.Icon = $iconStopped
$tray.Text = 'M.A.T.T. — Checking status…'
$tray.Visible = $true

$menu = New-Object System.Windows.Forms.ContextMenuStrip
$itemStatus = New-Object System.Windows.Forms.ToolStripMenuItem('M.A.T.T. · Checking…')
$itemStatus.Enabled = $false

$itemToggle = New-Object System.Windows.Forms.ToolStripMenuItem('Start M.A.T.T.')
$itemFreeVram = New-Object System.Windows.Forms.ToolStripMenuItem('Free GPU VRAM now')
$itemPair = New-Object System.Windows.Forms.ToolStripMenuItem('Pair iPhone (Show QR)')
$itemWizard = New-Object System.Windows.Forms.ToolStripMenuItem('Voice & Hardware Setup…')
$itemQuit = New-Object System.Windows.Forms.ToolStripMenuItem('Quit M.A.T.T. (Stop && Close)')

$menu.Items.Add($itemStatus) | Out-Null
$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
$menu.Items.Add($itemToggle) | Out-Null
$menu.Items.Add($itemFreeVram) | Out-Null
$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
$menu.Items.Add($itemPair) | Out-Null
$menu.Items.Add($itemWizard) | Out-Null
$menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
$menu.Items.Add($itemQuit) | Out-Null
$tray.ContextMenuStrip = $menu

$script:isRunning = $false

function Refresh-State {
    $st = Invoke-MattControl -Action 'status'
    $script:isRunning = ($null -ne $st -and $st.running -eq $true)
    $profile = if ($st -and $st.profile) { $st.profile } else { 'auto' }
    if ($script:isRunning) {
        $tray.Icon = $iconRunning
        $tray.Text = "M.A.T.T. · Running ($profile)"
        $itemStatus.Text = "M.A.T.T. · Running ($profile)"
        $itemToggle.Text = 'Stop M.A.T.T. (Free GPU & RAM)'
        $itemFreeVram.Enabled = $true
    } else {
        $tray.Icon = $iconStopped
        $tray.Text = 'M.A.T.T. · Stopped (0 GB VRAM)'
        $itemStatus.Text = 'M.A.T.T. · Stopped (0 GB VRAM)'
        $itemToggle.Text = 'Start M.A.T.T.'
        $itemFreeVram.Enabled = $false
    }
}

$itemToggle.Add_Click({
    $action = if ($script:isRunning) { 'stop' } else { 'start' }
    $itemStatus.Text = if ($script:isRunning) { 'Stopping M.A.T.T.…' } else { 'Starting M.A.T.T.…' }
    Invoke-MattControl -Action $action | Out-Null
    Refresh-State
})

$itemFreeVram.Add_Click({
    $res = Invoke-MattControl -Action 'unload-vram'
    if ($res -and $res.ok) {
        $tray.ShowBalloonTip(2500, 'M.A.T.T.', 'Voice models unloaded — GPU VRAM freed.', [System.Windows.Forms.ToolTipIcon]::Info)
    }
})

$itemPair.Add_Click({
    Invoke-MattTool -Command 'bash scripts/pair-computer.sh'
})

$itemWizard.Add_Click({
    Invoke-MattTool -Command 'python3 -B -m gateway.setup_wizard --web --no-open'
    Start-Sleep -Milliseconds 600
    Start-Process 'http://127.0.0.1:8797/'
})

$itemQuit.Add_Click({
    $timer.Stop()
    Invoke-MattControl -Action 'stop' | Out-Null
    $tray.Visible = $false
    $tray.Dispose()
    [System.Windows.Forms.Application]::Exit()
})

$tray.Add_MouseClick({
    param($sender, $e)
    if ($e.Button -eq [System.Windows.Forms.MouseButtons]::Left) {
        Refresh-State
        $mi = [System.Windows.Forms.NotifyIcon].GetMethod('ShowContextMenu', [System.Reflection.BindingFlags]'Instance,NonPublic')
        if ($mi) { $mi.Invoke($tray, $null) }
    }
})

if ($StartOnLaunch) {
    Invoke-MattControl -Action 'start' | Out-Null
}
Refresh-State

$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 8000
$timer.Add_Tick({ Refresh-State })
$timer.Start()

[System.Windows.Forms.Application]::Run()
