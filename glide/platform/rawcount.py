"""Count raw horizontal mouse movement while a game has focus (Windows Raw Input), started and stopped by a hotkey.

Raw Input with RIDEV_INPUTSINK delivers the same counts the game reads, before Windows pointer speed or
acceleration, to a hidden window of ours even when it is in the background. RegisterHotKey gives a global key.
Both are registered only while a measurement is armed.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

AVAILABLE = sys.platform == "win32"

WM_INPUT, WM_HOTKEY = 0x00FF, 0x0312
RID_INPUT = 0x10000003
RIM_TYPEMOUSE = 0
RIDEV_REMOVE, RIDEV_INPUTSINK = 0x1, 0x100
MOUSE_MOVE_ABSOLUTE = 0x1
MOD_NOREPEAT = 0x4000
HOTKEY_ID = 0x6C1D
HOTKEYS = {"F9": 0x78, "F10": 0x79, "F8": 0x77, "F7": 0x76}


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wt.USHORT), ("usUsage", wt.USHORT), ("dwFlags", wt.DWORD), ("hwndTarget", wt.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wt.DWORD), ("dwSize", wt.DWORD), ("hDevice", wt.HANDLE), ("wParam", wt.WPARAM)]


class RAWMOUSE(ctypes.Structure):
    _fields_ = [("usFlags", wt.USHORT), ("ulButtons", wt.ULONG), ("ulRawButtons", wt.ULONG), ("lLastX", wt.LONG),
                ("lLastY", wt.LONG), ("ulExtraInformation", wt.ULONG)]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("mouse", RAWMOUSE)]


if AVAILABLE:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT]
    _user32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT), wt.UINT]
    _user32.GetRawInputData.restype = wt.UINT
    _user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    _user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]


class RawCounter(QWidget):
    """Hidden native window. arm(): hotkey live; first press starts counting, second stops (hotkey signal each time).
    Read .counts (signed sum of raw X) at any time; disarm() releases the hotkey and raw input."""
    hotkey = Signal()

    def __init__(self):
        super().__init__()
        self.counts = 0
        self.counting = False
        self._armed = False
        self._buf = RAWINPUT()
        self._hwnd = int(self.winId())  # creates the native window; it stays hidden

    def arm(self, key: str = "F9") -> bool:
        if not AVAILABLE or self._armed:
            return self._armed
        if not _user32.RegisterHotKey(self._hwnd, HOTKEY_ID, MOD_NOREPEAT, HOTKEYS[key]):
            return False  # another program holds this key
        self._armed = True
        return True

    def disarm(self):
        self.stop()
        if self._armed:
            _user32.UnregisterHotKey(self._hwnd, HOTKEY_ID)
            self._armed = False

    def start(self):
        self.counts = 0
        dev = RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK, self._hwnd)  # generic desktop / mouse
        self.counting = bool(_user32.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(dev)))
        return self.counting

    def stop(self):
        if self.counting:
            dev = RAWINPUTDEVICE(0x01, 0x02, RIDEV_REMOVE, None)
            _user32.RegisterRawInputDevices(ctypes.byref(dev), 1, ctypes.sizeof(dev))
            self.counting = False

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_INPUT and self.counting:
                size = wt.UINT(ctypes.sizeof(self._buf))
                if _user32.GetRawInputData(msg.lParam, RID_INPUT, ctypes.byref(self._buf), ctypes.byref(size),
                                           ctypes.sizeof(RAWINPUTHEADER)) != 0xFFFFFFFF:
                    if self._buf.header.dwType == RIM_TYPEMOUSE and not self._buf.mouse.usFlags & MOUSE_MOVE_ABSOLUTE:
                        self.counts += self._buf.mouse.lLastX
            elif msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.hotkey.emit()
                return True, 0
        return False, 0
