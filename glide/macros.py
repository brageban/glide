"""Software macros: a mouse button is mapped onboard to F13..F24; this module catches that key
with a low-level keyboard hook, swallows it and plays the macro with SendInput.

Macro script, one step per line:
    Ctrl+C          tap a key combo
    text: hello     type text
    wait 50         pause, ms
    down Shift      hold a key
    up Shift        release it
    # comment
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import queue
import threading
import time
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("APPDATA", ".")) / "Glide"
MACRO_FILE = CONFIG_DIR / "macros.json"

# F13..F24: HID usages 0x68..0x73, Windows virtual keys 0x7C..0x87
TRIGGER_KEYS = [f"F{n}" for n in range(13, 25)]
TRIGGER_USAGE = {f"F{n}": 0x68 + n - 13 for n in range(13, 25)}
TRIGGER_VK = {0x7C + n - 13: f"F{n}" for n in range(13, 25)}

user32 = ctypes.WinDLL("user32", use_last_error=True)

VK = {**{chr(c): c for c in range(ord("A"), ord("Z") + 1)}, **{str(d): 0x30 + d for d in range(10)},
      **{f"F{n}": 0x6F + n for n in range(1, 25)},
      "CTRL": 0x11, "CONTROL": 0x11, "SHIFT": 0x10, "ALT": 0x12, "WIN": 0x5B, "ENTER": 0x0D, "ESC": 0x1B,
      "TAB": 0x09, "SPACE": 0x20, "BACKSPACE": 0x08, "DELETE": 0x2E, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23,
      "PAGEUP": 0x21, "PAGEDOWN": 0x22, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28,
      "PRINTSCREEN": 0x2C, "CAPSLOCK": 0x14, "VOLUMEUP": 0xAF, "VOLUMEDOWN": 0xAE, "MUTE": 0xAD,
      "PLAYPAUSE": 0xB3, "NEXTTRACK": 0xB0, "PREVTRACK": 0xB1, "MINUS": 0xBD, "PLUS": 0xBB, "COMMA": 0xBC,
      "PERIOD": 0xBE}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B}


# --- SendInput -----------------------------------------------------------------
class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _U)]


KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MAGIC = 0x4C4D4143  # dwExtraInfo tag on our own injected input


def _send(*inputs: INPUT) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _key(vk: int, up: bool) -> INPUT:
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
    return INPUT(type=1, u=_U(ki=KEYBDINPUT(vk, 0, flags, 0, MAGIC)))


def _char(ch: str) -> list[INPUT]:
    out = []
    raw = ch.encode("utf-16-le")
    for i in range(0, len(raw), 2):  # surrogate pairs give two units
        code = int.from_bytes(raw[i:i + 2], "little")
        for up in (False, True):
            out.append(INPUT(type=1, u=_U(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0),
                                                         0, MAGIC))))
    return out


def vk_of(name: str) -> int:
    n = name.strip().upper().replace(" ", "")
    if n not in VK:
        raise ValueError(f"unknown key '{name}'")
    return VK[n]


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
                steps.append(("down", vk_of(s[5:])))
            elif low.startswith("up "):
                steps.append(("up", vk_of(s[3:])))
            else:
                steps.append(("combo", [vk_of(p) for p in s.split("+")]))
        except ValueError as e:
            raise ValueError(f"line {no}: {e}") from None
    return steps


def play(steps: list[tuple]) -> None:
    held: list[int] = []
    try:
        for op, arg in steps:
            if op == "text":
                for ch in arg:
                    _send(*_char(ch))
            elif op == "wait":
                time.sleep(arg / 1000)
            elif op == "down":
                _send(_key(arg, False))
                held.append(arg)
            elif op == "up":
                _send(_key(arg, True))
                if arg in held:
                    held.remove(arg)
            elif op == "combo":
                _send(*[_key(v, False) for v in arg], *[_key(v, True) for v in reversed(arg)])
                time.sleep(0.01)
    finally:
        for v in reversed(held):  # never leave a key stuck down
            _send(_key(v, True))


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


# --- hook ---------------------------------------------------------------------
class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
WH_KEYBOARD_LL, WM_KEYDOWN, WM_SYSKEYDOWN, WM_QUIT = 13, 0x100, 0x104, 0x12


class MacroEngine:
    """Runs the keyboard hook and the player in background threads."""

    def __init__(self):
        self.compiled: dict[str, list] = {}
        self._q: queue.Queue = queue.Queue()
        self._hook_thread_id = 0
        self._proc = HOOKPROC(self._on_key)  # keep a reference, or the callback is collected
        self.reload()
        threading.Thread(target=self._hook_loop, daemon=True, name="macro-hook").start()
        threading.Thread(target=self._player, daemon=True, name="macro-player").start()

    def reload(self) -> None:
        compiled = {}
        for key, m in load().items():
            try:
                compiled[key] = parse(m.get("script", ""))
            except ValueError:
                pass
        self.compiled = compiled

    def _on_key(self, code, wparam, lparam):
        if code == 0:
            k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            trig = TRIGGER_VK.get(k.vkCode)
            if trig and trig in self.compiled and k.dwExtraInfo != MAGIC:
                if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    self._q.put(trig)
                return 1  # swallow press and release of a mapped trigger key
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _hook_loop(self):
        self._hook_thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(hook)

    def _player(self):
        while True:
            trig = self._q.get()
            steps = self.compiled.get(trig)
            if steps:
                try:
                    play(steps)
                except Exception:
                    pass

    def stop(self):
        if self._hook_thread_id:
            user32.PostThreadMessageW(self._hook_thread_id, WM_QUIT, 0, 0)
