# Desktop shortcut "Glide". Uses dist\Glide\Glide.exe when it has been built (windows\build.ps1); otherwise runs
# Glide from source through pythonw.exe on PATH (needs: python -m pip install PySide6-Essentials). pythonw.exe is
# signed, so Smart App Control allows it even when it blocks the unsigned Glide.exe.
#   powershell -ExecutionPolicy Bypass -File windows\shortcut.ps1           (exe if built, else source)
#   powershell -ExecutionPolicy Bypass -File windows\shortcut.ps1 -Source   (always source)
param([switch]$Source)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root 'dist\Glide\Glide.exe'
$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source

$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Glide.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
if (-not $Source -and (Test-Path $exe)) {
    $s.TargetPath = $exe
    $s.Arguments = ''
    $s.WorkingDirectory = Split-Path $exe
    $s.IconLocation = "$exe,0"
} else {
    if (-not $pyw) { throw 'pythonw.exe not found on PATH: install Python, then python -m pip install PySide6-Essentials' }
    $s.TargetPath = $pyw
    $s.Arguments = '-m glide'
    $s.WorkingDirectory = $root
    $s.IconLocation = (Join-Path $root 'icon.ico') + ',0'
}
$s.Description = 'Glide: mouse settings (DPI, buttons, lighting, macros)'
$s.Save()
Write-Host "Created $lnk -> $($s.TargetPath) $($s.Arguments)"
