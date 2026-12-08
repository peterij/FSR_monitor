<#
.SYNOPSIS
    Create a "FSR Monitor" shortcut on the Desktop (run once per lab laptop).

.DESCRIPTION
    The shortcut starts .venv\Scripts\fsr-monitor-gui.exe: the app WITHOUT a
    terminal window (closing a terminal window would kill the app without asking).
    "Start in" is this project folder, so the app finds recordings\ (recordings and
    the log file). Icon: the LETIS logo.

    Run it from PowerShell in the project folder:

        powershell -ExecutionPolicy Bypass -File scripts\create_shortcut.ps1

    An existing shortcut with the same name is replaced.

.PARAMETER Folder
    Where to put the shortcut (default: your Desktop).
#>
param(
    [string]$Folder = [Environment]::GetFolderPath("Desktop")
)

$ErrorActionPreference = "Stop"

$project = Split-Path -Parent $PSScriptRoot  # this script is in <project>\scripts
$target = Join-Path $project ".venv\Scripts\fsr-monitor-gui.exe"
$icon = Join-Path $project "src\fsr_monitor\assets\letis.ico"
$link = Join-Path $Folder "FSR Monitor.lnk"

if (-not (Test-Path $target)) {
    Write-Error "Not found: $target`nRun 'uv sync' in $project first."
}
if (-not (Test-Path $Folder)) {
    Write-Error "Folder not found: $Folder"
}

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($link)
$shortcut.TargetPath = $target
$shortcut.WorkingDirectory = $project
$shortcut.IconLocation = "$icon,0"
$shortcut.Description = "FSR Monitor: force-sensitive resistor read with an Arduino"
$shortcut.Save()

Write-Output "Created: $link"
Write-Output "  starts:   $target"
Write-Output "  start in: $project  (data folder: $project\recordings)"
