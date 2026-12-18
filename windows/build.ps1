# Build Glide for Windows: dist\Glide\Glide.exe (PyInstaller, one folder). Run from anywhere:
#   powershell -ExecutionPolicy Bypass -File windows\build.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not (Test-Path '.venv\Scripts\python.exe')) { python -m venv .venv }
$py = Join-Path $root '.venv\Scripts\python.exe'
& $py -m pip install --disable-pip-version-check -q PySide6 pyinstaller
if ($LASTEXITCODE) { throw 'pip install failed' }

& $py -m PyInstaller --noconfirm --windowed --onedir --name Glide --icon icon.ico --add-data 'glide\icon.png;glide' run.py
if ($LASTEXITCODE) { throw 'PyInstaller failed' }
Write-Host "Built $root\dist\Glide\Glide.exe"
