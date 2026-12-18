# Build Glide for Windows with the Python on PATH (no venv):
#   dist\Glide\Glide.exe   the app; the folder runs on any Windows 10/11 PC, nothing to install
#   dist\Glide-windows.zip that folder zipped, to download and unpack anywhere
# Run from anywhere:  powershell -ExecutionPolicy Bypass -File windows\build.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

# PySide6-Essentials: QtCore/Gui/Widgets/Network only (the full PySide6 adds ~500 MB Glide never uses)
python -m pip install --disable-pip-version-check -q --upgrade PySide6-Essentials pyinstaller
if ($LASTEXITCODE) { throw 'pip install failed' }

# Qt modules Glide does not import: keep them out of the bundle
$exclude = 'QtQml', 'QtQuick', 'QtQuickWidgets', 'QtPdf', 'QtPdfWidgets', 'QtOpenGL', 'QtOpenGLWidgets', 'QtSvg',
           'QtSvgWidgets', 'QtTest', 'QtSql', 'QtXml', 'QtConcurrent', 'QtDBus', 'QtPrintSupport', 'QtHelp',
           'QtDesigner', 'QtUiTools' | ForEach-Object { '--exclude-module'; "PySide6.$_" }
python -m PyInstaller --noconfirm --windowed --onedir --name Glide --icon icon.ico `
    --add-data 'glide\icon.png;glide' @exclude run.py
if ($LASTEXITCODE) { throw 'PyInstaller failed' }

# Files PySide6's hooks bundle anyway that Glide never loads: software OpenGL fallback, Qt translations,
# QML/Quick/PDF libraries and the image plugins that need them
$internal = 'dist\Glide\_internal\PySide6'
$drop = 'opengl32sw.dll', 'Qt6Pdf.dll', 'Qt6Qml*.dll', 'Qt6Quick*.dll', 'Qt6OpenGL*.dll', 'Qt6Svg*.dll',
        'Qt6VirtualKeyboard*.dll', 'translations', 'qml', 'plugins\imageformats\qpdf.dll',
        'plugins\imageformats\qsvg.dll', 'plugins\iconengines', 'plugins\platforminputcontexts'
foreach ($d in $drop) { Get-ChildItem (Join-Path $internal $d) -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force }

$zip = 'dist\Glide-windows.zip'
if (Test-Path $zip) { Remove-Item $zip }
Compress-Archive -Path 'dist\Glide' -DestinationPath $zip
$mb = { param($p) '{0:n0} MB' -f ((Get-ChildItem $p -Recurse -File | Measure-Object Length -Sum).Sum / 1MB) }
Write-Host "Built $root\dist\Glide\Glide.exe ($(& $mb 'dist\Glide')), $root\$zip ($(& $mb $zip))"
