"""Windows HID access through the system's own hid.dll / setupapi.dll (ctypes), with cython-hidapi's interface.

Used instead of the 'hidapi' package: its compiled hid.pyd is unsigned, and Smart App Control / App Control for
Business blocks it ("An Application Control policy has blocked this file"). System DLLs are signed by Microsoft.
Only what hidpp.py uses is implemented: enumerate(vid), device().open_path / read / write / close.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import re

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_setup = ctypes.WinDLL("setupapi", use_last_error=True)
_hid = ctypes.WinDLL("hid", use_last_error=True)

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 1, 2
OPEN_EXISTING = 3
FILE_FLAG_OVERLAPPED = 0x40000000
INVALID_HANDLE = wt.HANDLE(-1).value
DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x2, 0x10
ERROR_IO_PENDING = 997
WAIT_OBJECT_0 = 0
HIDP_STATUS_SUCCESS = 0x00110000


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", GUID), ("Flags", wt.DWORD),
                ("Reserved", ctypes.c_size_t)]


class HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Size", wt.ULONG), ("VendorID", wt.USHORT), ("ProductID", wt.USHORT), ("VersionNumber", wt.USHORT)]


class HIDP_CAPS(ctypes.Structure):
    _fields_ = [("Usage", wt.USHORT), ("UsagePage", wt.USHORT), ("InputReportByteLength", wt.USHORT),
                ("OutputReportByteLength", wt.USHORT), ("FeatureReportByteLength", wt.USHORT),
                ("Reserved", wt.USHORT * 17), ("rest", wt.USHORT * 10)]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t), ("Offset", wt.DWORD),
                ("OffsetHigh", wt.DWORD), ("hEvent", wt.HANDLE)]


_k32.CreateFileW.restype = wt.HANDLE
_k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.CreateEventW.restype = wt.HANDLE
_k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
_k32.ResetEvent.argtypes = [wt.HANDLE]
_k32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.POINTER(OVERLAPPED)]
_k32.WriteFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                           ctypes.POINTER(OVERLAPPED)]
_k32.GetOverlappedResult.argtypes = [wt.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wt.DWORD), wt.BOOL]
_k32.WaitForSingleObject.restype = wt.DWORD
_k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_k32.CancelIo.argtypes = [wt.HANDLE]

_setup.SetupDiGetClassDevsW.restype = wt.HANDLE
_setup.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
_setup.SetupDiEnumDeviceInterfaces.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(GUID), wt.DWORD,
                                               ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)]
_setup.SetupDiGetDeviceInterfaceDetailW.argtypes = [wt.HANDLE, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA),
                                                    ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                                    ctypes.c_void_p]
_setup.SetupDiDestroyDeviceInfoList.argtypes = [wt.HANDLE]

_hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(GUID)]
_hid.HidD_GetAttributes.argtypes = [wt.HANDLE, ctypes.POINTER(HIDD_ATTRIBUTES)]
_hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidP_GetCaps.restype = ctypes.c_long
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(HIDP_CAPS)]
for _fn in ("HidD_GetProductString", "HidD_GetSerialNumberString", "HidD_GetManufacturerString"):
    getattr(_hid, _fn).argtypes = [wt.HANDLE, ctypes.c_void_p, wt.ULONG]


def _open(path: str, access: int, flags: int = 0):
    h = _k32.CreateFileW(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE, None, OPEN_EXISTING, flags, None)
    return None if h in (None, INVALID_HANDLE) else h


def _hid_string(fn, h) -> str:
    buf = ctypes.create_unicode_buffer(256)
    return buf.value if fn(h, buf, ctypes.sizeof(buf)) else ""


def _caps(h) -> HIDP_CAPS | None:
    pp = ctypes.c_void_p()
    if not _hid.HidD_GetPreparsedData(h, ctypes.byref(pp)):
        return None
    try:
        caps = HIDP_CAPS()
        return caps if _hid.HidP_GetCaps(pp, ctypes.byref(caps)) == HIDP_STATUS_SUCCESS else None
    finally:
        _hid.HidD_FreePreparsedData(pp)


def _interface_paths() -> list[str]:
    guid = GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(guid))
    info = _setup.SetupDiGetClassDevsW(ctypes.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if info in (None, INVALID_HANDLE):
        return []
    out = []
    try:
        i = 0
        while True:
            ifd = SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(SP_DEVICE_INTERFACE_DATA))
            if not _setup.SetupDiEnumDeviceInterfaces(info, None, ctypes.byref(guid), i, ctypes.byref(ifd)):
                break
            i += 1
            need = wt.DWORD()
            _setup.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(ifd), None, 0, ctypes.byref(need), None)
            buf = ctypes.create_string_buffer(need.value)
            # SP_DEVICE_INTERFACE_DETAIL_DATA_W.cbSize: 8 on 64-bit, 6 on 32-bit
            ctypes.c_uint32.from_buffer(buf).value = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if _setup.SetupDiGetDeviceInterfaceDetailW(info, ctypes.byref(ifd), buf, need, None, None):
                out.append(ctypes.wstring_at(ctypes.addressof(buf) + 4))
    finally:
        _setup.SetupDiDestroyDeviceInfoList(info)
    return out


def enumerate(vendor_id: int = 0, product_id: int = 0) -> list[dict]:  # noqa: A001 (hidapi's name)
    out = []
    for path in _interface_paths():
        h = _open(path, 0)  # no access rights: enough for attributes and caps, works on mice and keyboards
        if not h:
            continue
        try:
            attr = HIDD_ATTRIBUTES(Size=ctypes.sizeof(HIDD_ATTRIBUTES))
            if not _hid.HidD_GetAttributes(h, ctypes.byref(attr)):
                continue
            if (vendor_id and attr.VendorID != vendor_id) or (product_id and attr.ProductID != product_id):
                continue
            caps = _caps(h)
            m = re.search(r"&mi_([0-9a-f]{2})", path, re.I)
            out.append({
                "path": path.encode(),
                "vendor_id": attr.VendorID,
                "product_id": attr.ProductID,
                "release_number": attr.VersionNumber,
                "serial_number": _hid_string(_hid.HidD_GetSerialNumberString, h),
                "manufacturer_string": _hid_string(_hid.HidD_GetManufacturerString, h),
                "product_string": _hid_string(_hid.HidD_GetProductString, h),
                "usage_page": caps.UsagePage if caps else 0,
                "usage": caps.Usage if caps else 0,
                "interface_number": int(m.group(1), 16) if m else -1,
            })
        finally:
            _k32.CloseHandle(h)
    return out


class device:  # noqa: N801 (hidapi's name)
    def __init__(self):
        self._h = None
        self._event = None
        self._ov = None
        self._buf = None
        self._pending = False
        self._in_len = self._out_len = 0

    def open_path(self, path: bytes | str):
        p = path.decode() if isinstance(path, bytes) else path
        h = _open(p, GENERIC_READ | GENERIC_WRITE, FILE_FLAG_OVERLAPPED)
        if not h:
            raise OSError(ctypes.get_last_error(), f"open failed: {p}")
        caps = _caps(h)
        self._h = h
        self._in_len = caps.InputReportByteLength if caps else 64
        self._out_len = caps.OutputReportByteLength if caps else 0
        self._event = _k32.CreateEventW(None, True, False, None)
        self._ov = OVERLAPPED(hEvent=self._event)
        self._buf = ctypes.create_string_buffer(max(1, self._in_len))

    def write(self, data) -> int:
        if not self._h:
            raise OSError("not open")
        data = bytes(data)
        if self._out_len > len(data):
            data = data.ljust(self._out_len, b"\0")
        ev = _k32.CreateEventW(None, True, False, None)
        try:
            ov = OVERLAPPED(hEvent=ev)
            n = wt.DWORD()
            if not _k32.WriteFile(self._h, data, len(data), None, ctypes.byref(ov)):
                if ctypes.get_last_error() != ERROR_IO_PENDING:
                    raise OSError(ctypes.get_last_error(), "write failed")
                if _k32.WaitForSingleObject(ev, 1000) != WAIT_OBJECT_0:
                    _k32.CancelIo(self._h)
                    _k32.GetOverlappedResult(self._h, ctypes.byref(ov), ctypes.byref(n), True)
                    raise OSError("write timeout")
            if not _k32.GetOverlappedResult(self._h, ctypes.byref(ov), ctypes.byref(n), True):
                raise OSError(ctypes.get_last_error(), "write failed")
            return n.value
        finally:
            _k32.CloseHandle(ev)

    def read(self, max_length: int, timeout_ms: int = 0) -> list[int]:
        """One input report (report ID first), or [] after timeout_ms. A read still pending stays queued."""
        if not self._h:
            raise OSError("not open")
        if not self._pending:
            _k32.ResetEvent(self._event)
            if not _k32.ReadFile(self._h, self._buf, self._in_len, None, ctypes.byref(self._ov)):
                if ctypes.get_last_error() != ERROR_IO_PENDING:
                    raise OSError(ctypes.get_last_error(), "read failed")
            self._pending = True
        if _k32.WaitForSingleObject(self._event, max(0, timeout_ms)) != WAIT_OBJECT_0:
            return []
        n = wt.DWORD()
        ok = _k32.GetOverlappedResult(self._h, ctypes.byref(self._ov), ctypes.byref(n), True)
        self._pending = False
        if not ok:
            raise OSError(ctypes.get_last_error(), "read failed")
        return list(self._buf.raw[:min(n.value, max_length)])

    def close(self):
        if self._h:
            if self._pending:
                _k32.CancelIo(self._h)
                n = wt.DWORD()
                _k32.GetOverlappedResult(self._h, ctypes.byref(self._ov), ctypes.byref(n), True)
                self._pending = False
            _k32.CloseHandle(self._h)
            self._h = None
        if self._event:
            _k32.CloseHandle(self._event)
            self._event = None
