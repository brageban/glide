"""OS integration: start at login, and Windows Dynamic Lighting detection."""
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

APP = "Glide"
WINDOWS = sys.platform == "win32"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
DESKTOP_FILE = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "autostart" / "glide.desktop"


def _command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--tray"]
    exe = sys.executable.replace("python.exe", "pythonw.exe") if WINDOWS else sys.executable
    return [exe, "-m", "glide", "--tray"]


def autostart_label() -> str:
    return f"Start with {'Windows' if WINDOWS else 'your desktop session'} (in the tray) so macros always work"


def autostart_enabled() -> bool:
    if not WINDOWS:
        return DESKTOP_FILE.exists()
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP)
            return True
    except OSError:
        return False


def set_autostart(on: bool) -> None:
    if not WINDOWS:  # XDG autostart, honoured by GNOME, KDE, Xfce and most others
        if on:
            DESKTOP_FILE.parent.mkdir(parents=True, exist_ok=True)
            DESKTOP_FILE.write_text("[Desktop Entry]\nType=Application\nName=Glide\n"
                                    f"Exec={shlex.join(_command())}\nX-GNOME-Autostart-enabled=true\n")
        else:
            DESKTOP_FILE.unlink(missing_ok=True)
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP, 0, winreg.REG_SZ, " ".join(f'"{c}"' if " " in c else c for c in _command()))
        else:
            try:
                winreg.DeleteValue(k, APP)
            except OSError:
                pass


def dynamic_lighting_on() -> bool:
    """Windows 11 Dynamic Lighting (HID LampArray) takes over RGB devices when this is 1."""
    if not WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Lighting") as k:
            return winreg.QueryValueEx(k, "AmbientLightingEnabled")[0] == 1
    except OSError:
        return False


def open_lighting_settings() -> None:
    if WINDOWS:
        os.startfile("ms-settings:personalization-lighting")
