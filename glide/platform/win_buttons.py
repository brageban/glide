"""Which mouse button was just pressed, for the Buttons page (Windows Raw Input).

While watching, every button the edited mouse sends is reported, whatever it is set to: a mouse button (mask), a
key (HID usage, e.g. a key combo, or F13..F24 for a macro with no script yet) or a media key (consumer usage).
Only input from that mouse counts (its USB / receiver product ID is in the Raw Input device path), and only while a
Glide window is in front. Keys it sends are remembered in .mouse_vks so the page can keep them away from Glide.
Buttons set to a DPI function or to Nothing send nothing the PC can see.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from ..logitech.onboard import KEY_BY_NAME
from .rawcount import _user32, RAWINPUTDEVICE, RAWINPUTHEADER, RID_INPUT, RIDEV_INPUTSINK, RIDEV_REMOVE, WM_INPUT
from .win_record import BUTTON_FLAGS, RAWKEYBOARD, RI_KEY_BREAK, VK_NAME, _ours

RIM_TYPEMOUSE, RIM_TYPEKEYBOARD, RIM_TYPEHID = 0, 1, 2
RIDI_DEVICENAME = 0x20000007
MASK = {"MOUSELEFT": 1, "MOUSERIGHT": 2, "MOUSEMIDDLE": 4, "MOUSEBACK": 8, "MOUSEFORWARD": 16}
MODIFIER_VKS = {0x10, 0x11, 0x12, 0x5B, 0x5C, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5}
DEVICES = ((0x01, 0x02), (0x01, 0x06), (0x0C, 0x01))  # mouse, keyboard, consumer control (media keys)

_user32.GetRawInputDeviceInfoW.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT)]
_user32.GetRawInputDeviceInfoW.restype = wt.UINT


# script key names that the onboard key table spells differently, or lacks
SPELLING = {"PAGEUP": "page up", "PAGEDOWN": "page down", "CAPSLOCK": "caps lock", "PRINTSCREEN": "print screen"}
EXTRA_USAGE = {"MINUS": 0x2D, "PLUS": 0x2E, "COMMA": 0x36, "PERIOD": 0x37}


def _usage(vk: int) -> int:
    """Windows virtual key -> HID keyboard usage, 0 if unknown."""
    name = VK_NAME.get(vk, "")
    return EXTRA_USAGE.get(name) or KEY_BY_NAME.get(SPELLING.get(name, name.lower()), 0)


def glide_in_front() -> bool:
    return _ours(_user32.GetForegroundWindow())


class ButtonWatcher(QWidget):
    seen = Signal(str, int)  # ("mouse", mask) / ("key", usage) / ("consumer", usage)

    def __init__(self):
        super().__init__()
        self.watching = False
        self.pids: set[str] = set()
        self.mouse_vks: set[int] = set()   # keys the mouse is holding down now
        self._names: dict[int, str] = {}   # device handle -> path
        self._buf = (ctypes.c_ubyte * 1024)()
        self._hwnd = int(self.winId())

    def _register(self, flags: int, hwnd) -> bool:
        devs = (RAWINPUTDEVICE * len(DEVICES))(*[RAWINPUTDEVICE(p, u, flags, hwnd) for p, u in DEVICES])
        return bool(_user32.RegisterRawInputDevices(devs, len(DEVICES), ctypes.sizeof(RAWINPUTDEVICE)))

    def start(self, pids: set[str]) -> bool:
        """Watch the mouse whose USB product IDs (e.g. {"C54D"}) are given."""
        self.pids = {p.upper() for p in pids}
        if not self.watching:
            self.watching = self._register(RIDEV_INPUTSINK, self._hwnd)
        return self.watching

    def stop(self):
        if self.watching:
            self._register(RIDEV_REMOVE, None)
            self.watching = False
        self.mouse_vks.clear()

    def _from_mouse(self, handle) -> bool:
        key = int(handle or 0)
        if key not in self._names:
            size = wt.UINT(0)
            _user32.GetRawInputDeviceInfoW(handle, RIDI_DEVICENAME, None, ctypes.byref(size))
            buf = ctypes.create_unicode_buffer(size.value + 1)
            _user32.GetRawInputDeviceInfoW(handle, RIDI_DEVICENAME, buf, ctypes.byref(size))
            self._names[key] = buf.value.upper()
        path = self._names[key]
        return "046D" in path and any(p in path for p in self.pids)

    def _input(self, lparam):
        size = wt.UINT(ctypes.sizeof(self._buf))
        hsize = ctypes.sizeof(RAWINPUTHEADER)
        if _user32.GetRawInputData(lparam, RID_INPUT, self._buf, ctypes.byref(size), hsize) == 0xFFFFFFFF:
            return
        head = RAWINPUTHEADER.from_buffer(self._buf)
        if not _ours(_user32.GetForegroundWindow()) or not self._from_mouse(head.hDevice):
            return
        if head.dwType == RIM_TYPEMOUSE:
            flags = int.from_bytes(bytes(self._buf[hsize + 4:hsize + 6]), "little")  # usButtonFlags
            for down, _up, name in BUTTON_FLAGS:
                if flags & down:
                    self.seen.emit("mouse", MASK[name])
        elif head.dwType == RIM_TYPEKEYBOARD:
            kb = RAWKEYBOARD.from_buffer(self._buf, hsize)
            if kb.Flags & RI_KEY_BREAK:
                self.mouse_vks.discard(kb.VKey)
                return
            if kb.VKey in self.mouse_vks:
                return  # held: key repeat
            self.mouse_vks.add(kb.VKey)
            usage = _usage(kb.VKey)
            if usage and kb.VKey not in MODIFIER_VKS:
                self.seen.emit("key", usage)
        elif head.dwType == RIM_TYPEHID:
            n, count = (int.from_bytes(bytes(self._buf[hsize + i:hsize + i + 4]), "little") for i in (0, 4))
            data = bytes(self._buf[hsize + 8:hsize + 8 + n * count])
            for i in range(1, len(data) - 1, 2):  # after the report ID: 16-bit usages, 0 = released
                usage = int.from_bytes(data[i:i + 2], "little")
                if usage:
                    self.seen.emit("consumer", usage)

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG" and self.watching:
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_INPUT:
                self._input(msg.lParam)
        return False, 0
