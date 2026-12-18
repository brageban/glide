"""Minimal HID++ 2.0 transport for Logitech receivers and mice (hidraw on Linux, system hid.dll on Windows).

Windows splits the receiver's vendor interface into two HID collections with separate paths:
usage 0xFF00/1 = short reports (0x10, 7 bytes), usage 0xFF00/2 = long reports (0x11, 20 bytes).
Linux (hidraw) has one node per interface: both report types share one path, so one handle.
Feature calls are sent and answered as long reports; HID++ 1.0 errors come back as short reports.
"""
from __future__ import annotations

import sys
import threading
import time

if sys.platform.startswith("linux"):
    # cython-hidapi's 'hid' module uses libusb on Linux, which detaches the kernel driver (the mouse would
    # stop moving). 'hidraw' uses the kernel's hidraw nodes and leaves the mouse working.
    import hidraw as hid
else:
    # Windows: system hid.dll through ctypes. The 'hidapi' package's unsigned hid.pyd is blocked by Smart App Control.
    from ..platform import winhid as hid

LOGI_VID = 0x046D
SHORT, LONG = 0x10, 0x11
DEVICE_CONNECTION = 0x41  # HID++ 1.0 notification from a receiver: a paired device linked or unlinked
SW_ID = 0x0A  # our software id (1..15), lets us tell our replies from device events

# Feature IDs (HID++ 2.0)
ROOT = 0x0000
FEATURE_SET = 0x0001
DEVICE_INFO = 0x0003
DEVICE_NAME = 0x0005
REPROG_CONTROLS_V4 = 0x1B04
DEVICE_TYPES = {0: "keyboard", 1: "remote control", 2: "numpad", 3: "mouse", 4: "touchpad", 5: "trackball",
                6: "presenter", 7: "receiver", 8: "headset", 9: "webcam", 10: "steering wheel", 11: "joystick",
                12: "gamepad", 13: "dock", 14: "speaker", 15: "microphone"}
BATTERY_STATUS = 0x1000
BATTERY_VOLTAGE = 0x1001
UNIFIED_BATTERY = 0x1004
ADJUSTABLE_DPI = 0x2201
EXTENDED_DPI = 0x2202
REPORT_RATE = 0x8060
COLOR_LED_EFFECTS = 0x8070
RGB_EFFECTS = 0x8071
ONBOARD_PROFILES = 0x8100


class HidppError(Exception):
    pass


class Receiver:
    """One Logitech receiver (or wired/Bluetooth device) with a HID++ long-report collection."""

    def __init__(self, path_long: bytes, path_short: bytes | None, product: str, pid: int):
        self.product, self.pid, self.path = product, pid, path_long
        self._long = hid.device()
        self._long.open_path(path_long)
        self._short = None
        if path_short and path_short != path_long:
            self._short = hid.device()
            self._short.open_path(path_short)
        self._lock = threading.Lock()
        self.events: list[tuple[int, bool]] = []  # (slot, linked) from HID++ 1.0 connection notifications

    @property
    def is_receiver(self) -> bool:
        return self.pid in RECEIVER_PIDS

    def close(self):
        for h in (self._long, self._short):
            if h:
                try:
                    h.close()
                except Exception:
                    pass

    def _reads(self, timeout_ms: int):
        """Yield pending reports from every handle. On Linux timeout 0 would block (cython-hidapi then calls hid_read),
        so 1 ms is the least; on Windows (winhid) 0 only polls, and 1 ms would really wait ~15 ms (timer resolution)."""
        for h, size in ((self._long, 20), (self._short, 7)):
            if h:
                r = h.read(size, timeout_ms if sys.platform == "win32" else max(1, timeout_ms))
                if r:
                    # 0x41: a device linked or lost its link (bit 6 of byte 4 set = no link), e.g. a mouse switched
                    # on. Kept here so draining stale reports does not throw it away.
                    if r[0] == SHORT and len(r) >= 5 and r[2] == DEVICE_CONNECTION and 1 <= r[1] <= 6:
                        self.events.append((r[1], not r[4] & 0x40))
                    yield r

    def poll_events(self) -> list[tuple[int, bool]]:
        """Read what the receiver sent since the last call (without waiting); return its connection events."""
        with self._lock:
            while any(True for _ in self._reads(0)):
                pass
            events, self.events = self.events, []
        return events

    def request(self, dev: int, feat_idx: int, fn: int, params: bytes = b"", timeout_s: float = 1.0) -> bytes:
        """Send one feature call, return the 16 parameter bytes of the reply."""
        msg = bytes([LONG, dev, feat_idx, (fn << 4) | SW_ID]) + params
        msg = msg.ljust(20, b"\0")[:20]
        with self._lock:
            while any(True for _ in self._reads(0)):  # drop stale reports
                pass
            self._long.write(msg)
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                for r in self._reads(25):
                    if len(r) < 6 or r[1] != dev:
                        continue
                    if r[0] == SHORT and r[2] == 0x8F:  # HID++ 1.0 error, e.g. device not connected
                        raise HidppError(f"device {dev} not reachable (HID++ 1.0 error {r[5]:#x})")
                    if r[2] == 0xFF and r[3] == feat_idx and r[4] == ((fn << 4) | SW_ID):
                        raise HidppError(f"HID++ error {r[5]:#x} (feature {feat_idx}, fn {fn})")
                    if r[0] == LONG and r[2] == feat_idx and r[3] == ((fn << 4) | SW_ID):
                        return bytes(r[4:20])
            raise HidppError("timeout")


def receiver_paths() -> dict[tuple, dict]:
    """HID++ endpoints, keyed by (pid, serial, interface): {'long', 'short', 'name', 'pid'}."""
    out: dict[tuple, dict] = {}
    for d in hid.enumerate(LOGI_VID):
        if d["usage_page"] not in (0xFF00, 0xFF43):  # 0xFF43: Bluetooth HID++
            continue
        key = (d["product_id"], d.get("serial_number"), d["interface_number"])
        e = out.setdefault(key, {"pid": d["product_id"], "name": d["product_string"] or f"{d['product_id']:04x}"})
        if d["usage"] in (2, 0x0202):
            e["long"] = d["path"]
        elif d["usage"] in (1, 0x0101):
            e["short"] = d["path"]
    return {k: v for k, v in out.items() if "long" in v}


def find_receivers(paths: dict | None = None) -> list[Receiver]:
    out = []
    for e in (paths or receiver_paths()).values():
        try:
            out.append(Receiver(e["long"], e.get("short"), e["name"], e["pid"]))
        except OSError:
            pass
    return out


class Device:
    """A HID++ 2.0 device behind a receiver (index 1..6) or wired/Bluetooth (index 0xFF)."""

    def __init__(self, rx: Receiver, index: int):
        self.rx, self.index = rx, index
        self._features: dict[int, int | None] = {}

    def feature_index(self, feature_id: int) -> int | None:
        if feature_id not in self._features:
            r = self.rx.request(self.index, 0, 0, feature_id.to_bytes(2, "big"))
            self._features[feature_id] = r[0] or None
        return self._features[feature_id]

    def has(self, feature_id: int) -> bool:
        return self.feature_index(feature_id) is not None

    def call(self, feature_id: int, fn: int, params: bytes = b"") -> bytes:
        idx = self.feature_index(feature_id)
        if idx is None:
            raise HidppError(f"feature {feature_id:#06x} not supported")
        return self.rx.request(self.index, idx, fn, params)

    def ping(self, timeout_s: float = 2.0) -> bool:
        """A sleeping wireless mouse needs ~0.5 s to wake; an absent one fails fast with a HID++ 1.0 error."""
        try:
            self.rx.request(self.index, 0, 1, b"\0\0\x5a", timeout_s=timeout_s)
            return True
        except HidppError:
            return False

    def all_features(self) -> list[int]:
        count = self.call(FEATURE_SET, 0)[0]
        return [int.from_bytes(self.call(FEATURE_SET, 1, bytes([i]))[0:2], "big") for i in range(1, count + 1)]

    # --- name -----------------------------------------------------------
    def name(self) -> str:
        n = self.call(DEVICE_NAME, 0)[0]
        out = b""
        while len(out) < n:
            out += self.call(DEVICE_NAME, 1, bytes([len(out)]))
        return out[:n].decode("utf-8", "replace")

    def kind(self) -> str:
        try:
            t = self.call(DEVICE_NAME, 2)[0]
        except HidppError:
            return "device"
        return DEVICE_TYPES.get(t, "device")

    def identity(self) -> dict[str, str]:
        """Model, unit (serial-like) ID and firmware from feature 0x0003 DeviceInformation."""
        out: dict[str, str] = {}
        try:
            r = self.call(DEVICE_INFO, 0)
        except HidppError:
            return out
        entities = r[0]
        out["unit_id"] = r[1:5].hex().upper()
        pids = [r[i:i + 2].hex().upper() for i in (7, 9, 11) if r[i:i + 2] != b"\0\0"]
        out["model_id"] = " / ".join(pids)
        fw = []
        for e in range(entities):
            try:
                f = self.call(DEVICE_INFO, 1, bytes([e]))
            except HidppError:
                continue
            if f[0] in (0, 1):  # 0 main application, 1 bootloader
                prefix = f[1:4].decode("ascii", "replace").strip("\0")
                fw.append(f"{'app' if f[0] == 0 else 'boot'} {prefix}{f[4]:02X}.{f[5]:02X}.B{f[6]:02X}{f[7]:02X}")
        out["firmware"] = ", ".join(fw)
        return out

    def capabilities(self) -> list[str]:
        caps = []
        for fid, label in ((ADJUSTABLE_DPI, "DPI"), (EXTENDED_DPI, "DPI"), (REPORT_RATE, "polling rate"),
                           (ONBOARD_PROFILES, "onboard memory"), (COLOR_LED_EFFECTS, "lighting"), (RGB_EFFECTS, "RGB"),
                           (REPROG_CONTROLS_V4, "button diversion")):
            try:
                if label not in caps and self.has(fid):
                    caps.append(label)
            except HidppError:
                pass
        return caps

    # --- DPI (0x2201) -----------------------------------------------------
    def dpi_list(self, sensor: int = 0) -> list[int]:
        """Supported DPI values. The list mixes values and ranges: a word 0xE0nn means 'step nn to the next value'."""
        raw = b""
        for _ in range(4):
            r = self.call(ADJUSTABLE_DPI, 1, bytes([sensor]))[1:]
            raw += r
            if any(raw[i:i + 2] == b"\0\0" for i in range(0, len(raw) - 1, 2)):
                break
        words = []
        for i in range(0, len(raw) - 1, 2):
            w = int.from_bytes(raw[i:i + 2], "big")
            if w == 0:
                break
            words.append(w)
        values: list[int] = []
        i = 0
        while i < len(words):
            w = words[i]
            if w >> 13 == 0b111 and values and i + 1 < len(words):
                step, end = w & 0x1FFF, words[i + 1]
                values.extend(range(values[-1] + step, end + 1, step))
                i += 2
            else:
                values.append(w)
                i += 1
        return sorted(set(values))

    # --- extended DPI (0x2202, e.g. PRO X2): read only here. Setting it (fn 6) answers error 5 in onboard mode; the
    # mouse applies a saved profile's DPI as soon as the sector is written instead (checked on the PRO X2 2026-12-18).
    def ext_dpi(self, sensor: int = 0) -> int:
        """Current DPI (X) from 0x2202 fn 5: sensor, dpi X, default X, dpi Y, default Y, lift-off."""
        return int.from_bytes(self.call(EXTENDED_DPI, 5, bytes([sensor]))[1:3], "big")

    def ext_dpi_range(self, sensor: int = 0) -> tuple[int, int, int]:
        """(min, max, smallest step) from 0x2202 fn 2: pages of 13 bytes after (sensor, direction, page); words are
        values, or 0xE0nn = 'step nn up to the next value', ended by 0."""
        raw = b""
        for page in range(8):
            r = self.call(EXTENDED_DPI, 2, bytes([sensor, 0, page]))
            raw += r[3:16]
            words = [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw) - 1, 2)]
            if 0 in words:
                break
        words = words[:words.index(0)] if 0 in words else words
        values = [w for w in words if w >> 13 != 0b111]
        steps = [w & 0x1FFF for w in words if w >> 13 == 0b111]
        return min(values), max(values), max(50, min(steps, default=50))

    def get_dpi(self, sensor: int = 0) -> int:
        r = self.call(ADJUSTABLE_DPI, 2, bytes([sensor]))
        return int.from_bytes(r[1:3], "big")

    def set_dpi(self, dpi: int, sensor: int = 0) -> None:
        self.call(ADJUSTABLE_DPI, 3, bytes([sensor]) + dpi.to_bytes(2, "big"))

    # --- report rate (0x8060) --------------------------------------------
    def report_rates(self) -> list[int]:
        """Supported polling intervals in ms (bit n = n+1 ms)."""
        mask = self.call(REPORT_RATE, 0)[0]
        return [n + 1 for n in range(8) if mask & (1 << n)]

    def get_report_rate(self) -> int:
        return self.call(REPORT_RATE, 1)[0]

    def set_report_rate(self, ms: int) -> None:
        self.call(REPORT_RATE, 2, bytes([ms]))

    # --- onboard profiles (0x8100) ---------------------------------------
    def get_onboard_mode(self) -> int:
        """1 = onboard (mouse uses its stored profile), 2 = host (software controls it)."""
        return self.call(ONBOARD_PROFILES, 2)[0]

    def set_onboard_mode(self, mode: int) -> None:
        self.call(ONBOARD_PROFILES, 1, bytes([mode]))

    # --- battery ------------------------------------------------------------
    def battery(self) -> str | None:
        try:
            if self.has(UNIFIED_BATTERY):
                r = self.call(UNIFIED_BATTERY, 1)
                return f"{r[0]} %" + (" (charging)" if r[2] in (1, 2) else "")
            if self.has(BATTERY_STATUS):
                r = self.call(BATTERY_STATUS, 0)
                return f"{r[0]} %"
            if self.has(BATTERY_VOLTAGE):
                r = self.call(BATTERY_VOLTAGE, 0)
                mv = int.from_bytes(r[0:2], "big")
                charging = bool(r[2] & 0x80)
                return f"{mv_to_percent(mv)} % ({mv} mV)" + (" (charging)" if charging else "")
        except HidppError:
            return None
        return None

    # --- colour (0x8070) -------------------------------------------------
    def zone_count(self) -> int:
        return self.call(COLOR_LED_EFFECTS, 0)[0]

    def effect_index(self, zone: int, effect_id: int) -> int | None:
        """setZoneEffect takes the effect's index in the zone's list, not its ID (0x0000 off, 0x0001 fixed)."""
        count = self.call(COLOR_LED_EFFECTS, 1, bytes([zone]))[3]
        for i in range(count):
            r = self.call(COLOR_LED_EFFECTS, 2, bytes([zone, i]))
            if int.from_bytes(r[2:4], "big") == effect_id:
                return i
        return None

    def set_zone_colour(self, zone: int, rgb: tuple[int, int, int] | None) -> None:
        """Live (not stored) fixed colour, or off when rgb is None."""
        idx = self.effect_index(zone, 0x0000 if rgb is None else 0x0001)
        if idx is None:
            raise HidppError(f"zone {zone} has no {'off' if rgb is None else 'fixed colour'} effect")
        params = bytes([zone, idx, *(rgb or (0, 0, 0))]).ljust(12, b"\0") + b"\x01"
        self.call(COLOR_LED_EFFECTS, 3, params)


def mv_to_percent(mv: int) -> int:
    """Rough Li-ion curve for Logitech gaming mice (Solaar uses a similar table)."""
    table = [(4186, 100), (4067, 90), (3989, 80), (3922, 70), (3859, 60), (3811, 50),
             (3778, 40), (3751, 30), (3717, 20), (3671, 10), (3646, 5), (3579, 2), (3500, 0)]
    for v, p in table:
        if mv >= v:
            return p
    return 0


def find_devices() -> list[Device]:
    devs = []
    for rx in find_receivers():
        indices = [0xFF] if rx.pid not in RECEIVER_PIDS else range(1, 7)
        for i in indices:
            d = Device(rx, i)
            if d.ping():
                devs.append(d)
    return devs


# Lightspeed and Unifying/Bolt receivers (device index 1..6); anything else is a direct device (0xFF)
RECEIVER_PIDS = {0xC52B, 0xC532, 0xC534, 0xC539, 0xC53A, 0xC53D, 0xC53F, 0xC545, 0xC547, 0xC548, 0xC54D}
