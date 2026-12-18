"""Record keyboard and mouse for a macro (Windows Raw Input), in any app, games included.

Raw Input with RIDEV_INPUTSINK reaches our hidden window while another app has focus, and gives mouse movement as
raw counts (what games read, and what move() replays). Input that goes to Glide itself is left out: keys while a
Glide window is in front, clicks and wheel over a Glide window. So is the stop hotkey, and F13..F24 (the keys the
mouse sends for macro buttons).

Events, times in seconds (perf_counter):
    (t, "key", NAME, down)      NAME as in macros.KEY_NAMES; key repeat is dropped
    (t, "button", MOUSEX, down)
    (t, "wheel", notches)       + up / - down
    (t, "move", dx, dy)         raw counts
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import time

from .rawcount import (_user32, AVAILABLE, HOTKEYS, MOUSE_MOVE_ABSOLUTE, RAWINPUTDEVICE, RAWINPUTHEADER, RAWMOUSE,
                       RID_INPUT, RIDEV_INPUTSINK, RIDEV_REMOVE, RIM_TYPEMOUSE, WM_HOTKEY, WM_INPUT, HOTKEY_ID,
                       RawCounter)
from .win_input import VK

RIM_TYPEKEYBOARD = 1
RI_KEY_BREAK = 0x1


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wt.USHORT), ("Flags", wt.USHORT), ("Reserved", wt.USHORT), ("VKey", wt.USHORT),
                ("Message", wt.UINT), ("ExtraInformation", wt.ULONG)]


class _DATA(ctypes.Union):
    _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD)]


class RAWINPUT2(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("data", _DATA)]


# virtual-key -> script key name; left/right variants and the numpad fold into the plain keys
VK_NAME = {v: k for k, v in VK.items()}
VK_NAME.update({0xA0: "SHIFT", 0xA1: "SHIFT", 0xA2: "CTRL", 0xA3: "CTRL", 0xA4: "ALT", 0xA5: "ALT", 0x5C: "WIN",
                **{0x60 + d: str(d) for d in range(10)}})
TRIGGER_VKS = {0x7C + n - 13 for n in range(13, 25)}  # F13..F24
# raw mouse button flags: (down flag, up flag) -> name
BUTTON_FLAGS = [(0x0001, 0x0002, "MOUSELEFT"), (0x0004, 0x0008, "MOUSERIGHT"), (0x0010, 0x0020, "MOUSEMIDDLE"),
                (0x0040, 0x0080, "MOUSEBACK"), (0x0100, 0x0200, "MOUSEFORWARD")]
RI_MOUSE_WHEEL, WHEEL_DELTA = 0x0400, 120

if AVAILABLE:
    _user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    _user32.WindowFromPoint.argtypes = [wt.POINT]
    _user32.WindowFromPoint.restype = wt.HWND
    _user32.GetForegroundWindow.restype = wt.HWND


def _ours(hwnd) -> bool:
    pid = wt.DWORD()
    if hwnd:
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == os.getpid()


def _under_cursor_is_ours() -> bool:
    pt = wt.POINT()
    _user32.GetCursorPos(ctypes.byref(pt))
    return _ours(_user32.WindowFromPoint(pt))


class RawRecorder(RawCounter):
    """arm(key) the stop hotkey, start() to record into .events, stop(); .skipped counts keys with no script name."""

    def __init__(self):
        super().__init__()
        self.events: list[tuple] = []
        self.skipped = 0
        self.stop_vk = 0
        self._held: set[str] = set()
        self._wheel = 0  # partial notches (high-resolution wheels send less than 120)
        self._buf = RAWINPUT2()

    def arm(self, key: str = "F9") -> bool:
        ok = super().arm(key)
        if ok:
            self.stop_vk = HOTKEYS[key]
        return ok

    def _devices(self, flags: int, hwnd):
        devs = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(0x01, 0x02, flags, hwnd),   # mouse
                                    RAWINPUTDEVICE(0x01, 0x06, flags, hwnd))   # keyboard
        return bool(_user32.RegisterRawInputDevices(devs, 2, ctypes.sizeof(RAWINPUTDEVICE)))

    def start(self):
        self.events, self.skipped, self._held, self._wheel = [], 0, set(), 0
        self.counting = self._devices(RIDEV_INPUTSINK, self._hwnd)
        return self.counting

    def stop(self):
        if self.counting:
            self._devices(RIDEV_REMOVE, None)
            self.counting = False

    def _add(self, *event):
        self.events.append((time.perf_counter(), *event))

    def _keyboard(self, kb: RAWKEYBOARD):
        vk = kb.VKey
        if vk in TRIGGER_VKS or vk == self.stop_vk or vk == 0xFF:
            return
        name = VK_NAME.get(vk)
        down = not kb.Flags & RI_KEY_BREAK
        if name is None:
            self.skipped += down
            return
        if down:
            if name in self._held or _ours(_user32.GetForegroundWindow()):
                return  # key repeat, or typing into Glide
            self._held.add(name)
        elif name in self._held:
            self._held.discard(name)
        else:
            return  # released a key pressed before recording started
        self._add("key", name, down)

    def _mouse(self, m: RAWMOUSE):
        flags, data = m.ulButtons & 0xFFFF, m.ulButtons >> 16
        if (m.lLastX or m.lLastY) and not m.usFlags & MOUSE_MOVE_ABSOLUTE:
            self._add("move", m.lLastX, m.lLastY)
        if not flags:
            return
        over_glide = _under_cursor_is_ours()
        for down_flag, up_flag, name in BUTTON_FLAGS:
            if flags & down_flag and not over_glide:
                self._held.add(name)
                self._add("button", name, True)
            if flags & up_flag and name in self._held:
                self._held.discard(name)
                self._add("button", name, False)
        if flags & RI_MOUSE_WHEEL and not over_glide:
            self._wheel += ctypes.c_short(data).value
            notches = int(self._wheel / WHEEL_DELTA)
            if notches:
                self._wheel -= notches * WHEEL_DELTA
                self._add("wheel", notches)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_INPUT and self.counting:
                size = wt.UINT(ctypes.sizeof(self._buf))
                if _user32.GetRawInputData(msg.lParam, RID_INPUT, ctypes.byref(self._buf), ctypes.byref(size),
                                           ctypes.sizeof(RAWINPUTHEADER)) != 0xFFFFFFFF:
                    kind = self._buf.header.dwType
                    if kind == RIM_TYPEKEYBOARD:
                        self._keyboard(self._buf.data.keyboard)
                    elif kind == RIM_TYPEMOUSE:
                        self._mouse(self._buf.data.mouse)
            elif msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.hotkey.emit()
                return True, 0
        return False, 0
