# Glide

A small, fast mouse configurator for Windows and Linux that replaces Logitech G HUB.

Settings are written **into the mouse** (onboard memory), so DPI, polling rate, buttons and colour work without
Glide running, on any PC. Only multi-step macros need Glide in the tray. One instance at a time: starting it again
brings the open window forward.

## Use
**Windows:** download `Glide-windows.zip`, unpack it anywhere and run `Glide\Glide.exe`; nothing to install. Close G HUB first (both writing to the mouse at once is undefined).

**Linux:** unpack `Glide-linux-x86_64.tar.gz`, run `./install.sh` (asks for sudo once to install the udev rule
`70-glide.rules`, which gives your user access to Logitech devices and `/dev/uinput`), replug the receiver, start
Glide from the app menu or `glide`. Built on Debian 12 (glibc 2.36): Ubuntu 22.04+, Fedora 37+, current Arch.

| Page | What |
| --- | --- |
| Devices | Every Logitech HID++ device, found automatically (receivers, USB, Bluetooth) within 5 s: connection, battery, model ID, unit ID, firmware, what Glide can set. The sidebar lists each device by type (mice, keyboards, headsets, microphones) with only the settings that device has indented under it; the one being edited is marked |
| Sensitivity | 5 DPI stages (the DPI button cycles them), default stage, DPI-shift stage, polling rate. Edits apply live; **Save to mouse** keeps them. PRO X 2 / X2: the In use column switches the stage at once |
| Buttons | Per button, pick a category (Button, Function, Key combo, Macro, Nothing), then the action: mouse click; DPI or media key; key combo; macro. Nothing (or an empty key combo) disables the button. Press a button on the mouse and its row lights up (Windows), whatever it is set to except DPI functions and Nothing; meanwhile its macro or key combo does not act inside Glide. One button must stay Left click |
| Lighting | Fixed colour or off, per zone. Warns when Windows Dynamic Lighting overrides it |
| Macros | Script per macro, one function per line: `press("Ctrl+C")`, `text("hi")`, `wait(50)`, `down("Shift")`, `up("Shift")`, `press("MouseRight")`, `scroll(-3)`, `move(100, 0)`, `repeat(3):` with indented lines. Suggestions while typing, colours, a button per function. Record (Windows): do it in any app or game, stop with F9, and it is written as a script. Optional start at login |
| Aim | True in-game sensitivity (cm/360) from game, in-game sensitivity and DPI: Overwatch 2, Valorant, CS2, Apex, Call of Duty, or any game. Measure a 360 in the game (F9 + raw mouse counts, Windows) to check it or to find an unlisted game's yaw |

On first connect each mouse's original memory is backed up to `%APPDATA%\Glide\backups\` (Linux:
`~/.config/glide/backups/`), one file per unit ID.

## How macros work
A macro button is stored in the mouse as one of F13–F24. Glide catches that key and plays the script.
- Windows: low-level keyboard hook (the key is swallowed), `SendInput`.
- Linux: evdev reads the key (not swallowed; desktops leave F13–F24 unbound), uinput types. Works on X11 and
  Wayland. `text:` steps type ASCII through a US layout.

## Supported mice
Logitech HID++ 2.0 mice with onboard profiles (feature 0x8100), e.g. G Pro Wireless (tested), G305, G502, G703,
G903, G Pro X Superlight. Mice without onboard memory (MX series) show on the Devices page with what Glide can set.
Other brands use their own protocols; a driver would go next to `glide/logitech/`.

## Layout
| Path | What |
| --- | --- |
| `glide/logitech/` | HID++ transport (`hidpp.py`) and onboard profiles (`onboard.py`) |
| `glide/platform/` | OS parts: macro input (`win_input.py`, `linux_input.py`), autostart and Dynamic Lighting (`system.py`) |
| `glide/worker.py` | Background thread: device discovery and all mouse I/O |
| `glide/app.py` | Qt window |
| `glide/sidebar.py` | Device tree sidebar |
| `windows/` | Build script for the Windows build |
| `linux/` | udev rule, installer, Dockerfile for the Linux build |

## Build
Windows, with Python 3 on PATH (no venv): installs PySide6-Essentials and PyInstaller, builds `dist\Glide\Glide.exe`
and `dist\Glide-windows.zip`.
```
powershell -ExecutionPolicy Bypass -File windows\build.ps1
powershell -ExecutionPolicy Bypass -File windows\shortcut.ps1     # desktop shortcut (-Source: run from source)
```
Run from source: `python -m pip install PySide6-Essentials`, then `python run.py`.

Linux (from any OS with Docker):
```
docker build -t glide-linux-build linux
docker run --rm -v "$PWD:/src" glide-linux-build pyinstaller --noconfirm --windowed --onedir --name Glide run.py
```
On Linux, hidapi's `hidraw` module is used: its `hid` module goes through libusb and would detach the mouse.

Tests: `tools/shot.py <folder>` (Windows, mouse connected: screenshot per page); `tools/linux_smoke.py` (Linux
container: imports, backends, window).

## Sources
Onboard profile layout and HID++ calls follow libratbag (`hidpp20.c`) and Solaar (`hidpp20.py`).
