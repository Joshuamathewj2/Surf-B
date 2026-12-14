# Makes Surf open like an app: an orb icon plus Desktop and Start Menu shortcuts.
# Run again any time (it overwrites the shortcuts). After it runs you can also pin
# Surf to the taskbar: Start Menu > right-click Surf > Pin to taskbar.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pyw = Join-Path $root ".venv\Scripts\pythonw.exe"
$py = Join-Path $root ".venv\Scripts\python.exe"
$ico = Join-Path $root "assets\surf.ico"
if (-not (Test-Path $pyw)) { throw "No virtual env at $root\.venv - run uv sync first." }

# Icon: the idle orb, rendered by the same code that draws the floating widget.
# (Single quotes only: Windows PowerShell strips double quotes from native arguments.)
$code = @'
import sys
from surf.surf_desktop import SurfApp, orb_frames
img = orb_frames(SurfApp.COLORS['idle'], 256, n=1)[0]
img.save(sys.argv[1], sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
'@
& $py -c $code $ico
if ($LASTEXITCODE -ne 0) { throw "Icon rendering failed." }

$shell = New-Object -ComObject WScript.Shell
$targets = @(
    [Environment]::GetFolderPath("Desktop"),
    (Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs")
)
foreach ($dir in $targets) {
    $lnk = $shell.CreateShortcut((Join-Path $dir "Surf.lnk"))
    $lnk.TargetPath = $pyw
    $lnk.Arguments = "-m surf.surf_desktop --open"
    $lnk.WorkingDirectory = $root
    $lnk.IconLocation = "$ico,0"
    $lnk.Description = "Surf - voice and browser copilot"
    $lnk.Save()
    Write-Output "Shortcut: $dir\Surf.lnk"
}
