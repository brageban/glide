"""Software macros. A mouse button is mapped onboard to one of F13..F24; the platform input backend
catches that key (Windows: low-level keyboard hook; Linux: evdev) and the macro plays through the
backend's injector (Windows: SendInput; Linux: uinput).

Macro script, one step per line:
    Ctrl+C          tap a key combo
    text: hello     type text
    wait 50         pause, ms
    down Shift      hold a key
    up Shift        release it
    # comment
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
from pathlib import Path

if sys.platform == "win32":
    CONFIG_DIR = Path(os.environ.get("APPDATA", ".")) / "Glide"
else:
    CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "glide"
MACRO_FILE = CONFIG_DIR / "macros.json"

# F13..F24: HID usages 0x68..0x73 (what the mouse sends when a button is mapped to them)
TRIGGER_KEYS = [f"F{n}" for n in range(13, 25)]
TRIGGER_USAGE = {f"F{n}": 0x68 + n - 13 for n in range(13, 25)}

# Key names a script may use. Backends map these to their own codes.
KEY_NAMES = ({chr(c) for c in range(ord("A"), ord("Z") + 1)} | {str(d) for d in range(10)}
             | {f"F{n}" for n in range(1, 25)}
             | {"CTRL", "SHIFT", "ALT", "WIN", "ENTER", "ESC", "TAB", "SPACE", "BACKSPACE", "DELETE", "INSERT",
                "HOME", "END", "PAGEUP", "PAGEDOWN", "LEFT", "UP", "RIGHT", "DOWN", "PRINTSCREEN", "CAPSLOCK",
                "VOLUMEUP", "VOLUMEDOWN", "MUTE", "PLAYPAUSE", "NEXTTRACK", "PREVTRACK", "MINUS", "PLUS", "COMMA",
                "PERIOD"})
ALIASES = {"CONTROL": "CTRL", "WINDOWS": "WIN", "SUPER": "WIN", "META": "WIN", "RETURN": "ENTER", "ESCAPE": "ESC",
           "DEL": "DELETE", "PGUP": "PAGEUP", "PGDN": "PAGEDOWN"}


def key_name(name: str) -> str:
    n = name.strip().upper().replace(" ", "")
    n = ALIASES.get(n, n)
    if n not in KEY_NAMES:
        raise ValueError(f"unknown key '{name}'")
    return n


# --- script -------------------------------------------------------------------
def parse(script: str) -> list[tuple]:
    """Validate and compile a macro script. Raises ValueError with the line number."""
    steps = []
    for no, line in enumerate(script.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        low = s.lower()
        try:
            if low.startswith("text:"):
                steps.append(("text", s[5:].lstrip()))
            elif low.startswith("wait"):
                ms = int(s[4:].strip().removesuffix("ms"))
                if not 0 <= ms <= 60000:
                    raise ValueError("wait must be 0..60000 ms")
                steps.append(("wait", ms))
            elif low.startswith("down "):
                steps.append(("down", key_name(s[5:])))
            elif low.startswith("up "):
                steps.append(("up", key_name(s[3:])))
            else:
                steps.append(("combo", [key_name(p) for p in s.split("+")]))
        except ValueError as e:
            raise ValueError(f"line {no}: {e}") from None
    return steps


def play(steps: list[tuple], out=None) -> None:
    """Run compiled steps through an injector (default: this platform's)."""
    out = out or backend()
    held: list[str] = []
    try:
        for op, arg in steps:
            if op == "text":
                out.text(arg)
            elif op == "wait":
                time.sleep(arg / 1000)
            elif op == "down":
                out.key(arg, up=False)
                held.append(arg)
            elif op == "up":
                out.key(arg, up=True)
                if arg in held:
                    held.remove(arg)
            elif op == "combo":
                for k in arg:
                    out.key(k, up=False)
                for k in reversed(arg):
                    out.key(k, up=True)
                time.sleep(0.01)
    finally:
        for k in reversed(held):  # never leave a key stuck down
            out.key(k, up=True)


# --- storage ------------------------------------------------------------------
def load() -> dict[str, dict]:
    """{trigger key: {"name": str, "script": str}}"""
    try:
        return json.loads(MACRO_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(macros: dict[str, dict]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = MACRO_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(macros, indent=1), encoding="utf-8")
    tmp.replace(MACRO_FILE)


# --- backend ------------------------------------------------------------------
_backend = None


def backend():
    """This platform's input backend: .key(name, up), .text(str), .listen(on_trigger, wanted), .stop(), .problem"""
    global _backend
    if _backend is None:
        if sys.platform == "win32":
            from .platform.win_input import WinInput
            _backend = WinInput()
        else:
            from .platform.linux_input import LinuxInput
            _backend = LinuxInput()
    return _backend


class MacroEngine:
    """Listens for trigger keys and plays the matching macro on a player thread."""

    def __init__(self):
        self.compiled: dict[str, list] = {}
        self._q: queue.Queue = queue.Queue()
        self.reload()
        self.io = backend()
        self.io.listen(self._q.put, lambda trig: trig in self.compiled)
        threading.Thread(target=self._player, daemon=True, name="macro-player").start()

    @property
    def problem(self) -> str:
        """Why macros cannot work right now (e.g. missing Linux permissions), or ''."""
        return self.io.problem

    def reload(self) -> None:
        compiled = {}
        for key, m in load().items():
            try:
                compiled[key] = parse(m.get("script", ""))
            except ValueError:
                pass
        self.compiled = compiled

    def _player(self):
        while True:
            trig = self._q.get()
            steps = self.compiled.get(trig)
            if steps:
                try:
                    play(steps, self.io)
                except Exception:  # noqa: BLE001 - a bad macro must not kill the player
                    pass

    def stop(self):
        self.io.stop()
