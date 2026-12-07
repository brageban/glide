# Glide

A small, fast mouse configurator for Windows that replaces Logitech G HUB.

Settings are written **into the mouse** (onboard memory), so DPI, polling rate, buttons and colour work without
Glide running, on any PC. Only multi-step macros need Glide in the tray.

## Use
Run `dist\Glide\Glide.exe`. Close G HUB first (both writing to the mouse at once is undefined).

| Page | What |
| --- | --- |
| Sensitivity | 5 DPI stages (the DPI button cycles them), default stage, DPI-shift stage, polling rate. Edits apply live; **Save to mouse** keeps them |
| Buttons | Per button: mouse click, DPI function, media key, key combo, macro or disabled. One button must stay Left click |
| Lighting | Fixed colour or off, per zone |
| Macros | Script per macro (`Ctrl+C`, `text: hi`, `wait 50`, `down Shift`, `up Shift`). Optional start with Windows |

On first connect the mouse's original memory is backed up to `%APPDATA%\Glide\backups\`.

## How macros work
A macro button is stored in the mouse as one of F13–F24. Glide catches that key with a low-level keyboard hook,
swallows it and plays the script with `SendInput`.

## Supported mice
Logitech HID++ 2.0 mice with onboard profiles (feature 0x8100), e.g. G Pro Wireless (tested), G305, G502, G703,
G903, G Pro X Superlight. Other brands use their own protocols; a driver would go next to `glide/logitech/`.

## Build
```
python -m venv .venv
.venv\Scripts\python -m pip install hidapi PySide6 pyinstaller
.venv\Scripts\python -m PyInstaller --noconfirm --windowed --onedir --name Glide --icon icon.ico run.py
```
Smoke test with a mouse connected: `.venv\Scripts\python tools\shot.py <folder>` saves a screenshot per page.

## Sources
Onboard profile layout and HID++ calls follow libratbag (`hidpp20.c`) and Solaar (`hidpp20.py`).
