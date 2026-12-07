"""Windows input: low-level keyboard hook (catch and swallow F13..F24) and SendInput (play macros)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading

user32 = ctypes.WinDLL("user32", use_last_error=True)

VK = {**{chr(c): c for c in range(ord("A"), ord("Z") + 1)}, **{str(d): 0x30 + d for d in range(10)},
      **{f"F{n}": 0x6F + n for n in range(1, 25)},
      "CTRL": 0x11, "SHIFT": 0x10, "ALT": 0x12, "WIN": 0x5B, "ENTER": 0x0D, "ESC": 0x1B,
      "TAB": 0x09, "SPACE": 0x20, "BACKSPACE": 0x08, "DELETE": 0x2E, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23,
      "PAGEUP": 0x21, "PAGEDOWN": 0x22, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28,
      "PRINTSCREEN": 0x2C, "CAPSLOCK": 0x14, "VOLUMEUP": 0xAF, "VOLUMEDOWN": 0xAE, "MUTE": 0xAD,
      "PLAYPAUSE": 0xB3, "NEXTTRACK": 0xB0, "PREVTRACK": 0xB1, "MINUS": 0xBD, "PLUS": 0xBB, "COMMA": 0xBC,
      "PERIOD": 0xBE}
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B}
TRIGGER_VK = {0x7C + n - 13: f"F{n}" for n in range(13, 25)}  # VK_F13..VK_F24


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


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MAGIC = 0x4C4D4143  # dwExtraInfo tag on our own injected input
HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
WH_KEYBOARD_LL, WM_KEYDOWN, WM_SYSKEYDOWN, WM_QUIT = 13, 0x100, 0x104, 0x12


def _send(*inputs: INPUT) -> None:
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


class WinInput:
    problem = ""

    def __init__(self):
        self._thread_id = 0
        self._proc = HOOKPROC(self._on_key)  # keep a reference, or the callback is collected
        self._on_trigger = None
        self._wanted = None

    def key(self, name: str, up: bool) -> None:
        vk = VK[name]
        flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
        _send(INPUT(type=1, u=_U(ki=KEYBDINPUT(vk, 0, flags, 0, MAGIC))))

    def text(self, s: str) -> None:
        raw = s.encode("utf-16-le")
        for i in range(0, len(raw), 2):  # surrogate pairs give two units
            code = int.from_bytes(raw[i:i + 2], "little")
            _send(*[INPUT(type=1, u=_U(ki=KEYBDINPUT(0, code, KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0),
                                                       0, MAGIC))) for up in (False, True)])

    def listen(self, on_trigger, wanted) -> None:
        self._on_trigger, self._wanted = on_trigger, wanted
        threading.Thread(target=self._loop, daemon=True, name="macro-hook").start()

    def _on_key(self, code, wparam, lparam):
        if code == 0:
            k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            trig = TRIGGER_VK.get(k.vkCode)
            if trig and k.dwExtraInfo != MAGIC and self._wanted(trig):
                if wparam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    self._on_trigger(trig)
                return 1  # swallow press and release of a mapped trigger key
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _loop(self):
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, None, 0)
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        user32.UnhookWindowsHookEx(hook)

    def stop(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
