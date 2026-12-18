# Desktop shortcut "Glide" that runs Glide from source through the venv's pythonw.exe (signed, so Smart App Control
# allows it; an unsigned Glide.exe may be blocked). Needs .venv: run windows\build.ps1 once, or create it by hand.
#   powershell -ExecutionPolicy Bypass -File windows\shortcut.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pyw = Join-Path $root '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pyw)) { throw "$pyw not found: create .venv first (windows\build.ps1)" }

$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Glide.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = $pyw
$s.Arguments = '-m glide'
$s.WorkingDirectory = $root
$s.IconLocation = (Join-Path $root 'icon.ico') + ',0'
$s.Description = 'Glide: mouse settings (DPI, buttons, lighting, macros)'
$s.Save()
Write-Host "Created $lnk"
