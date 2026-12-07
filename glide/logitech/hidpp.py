"""Minimal HID++ 2.0 transport for Logitech receivers and mice (Windows, hidapi).

Windows splits the receiver's vendor interface into collections:
usage 0xFF00/1 = short reports (0x10, 7 bytes), usage 0xFF00/2 = long reports (0x11, 20 bytes).
Feature calls are sent and answered as long reports.
"""
from __future__ import annotations

import threading
import time

import hid

LOGI_VID = 0x046D
SHORT, LONG = 0x10, 0x11
SW_ID = 0x0A  # our software id (1..15), lets us tell our replies from device events

# Feature IDs (HID++ 2.0)
ROOT = 0x0000
FEATURE_SET = 0x0001
DEVICE_NAME = 0x0005
BATTERY_STATUS = 0x1000
BATTERY_VOLTAGE = 0x1001
UNIFIED_BATTERY = 0x1004
ADJUSTABLE_DPI = 0x2201
REPORT_RATE = 0x8060
COLOR_LED_EFFECTS = 0x8070
RGB_EFFECTS = 0x8071
ONBOARD_PROFILES = 0x8100


class HidppError(Exception):
    pass


class Receiver:
    """One Logitech receiver (or wired/Bluetooth device) with a HID++ long-report collection."""

    def __init__(self, path_long: bytes, path_short: bytes | None, product: str, pid: int):
        self.product, self.pid = product, pid
        self._long = hid.device()
        self._long.open_path(path_long)
        self._short = None
        if path_short:
            self._short = hid.device()
            self._short.open_path(path_short)
        self._lock = threading.Lock()

    def close(self):
        for h in (self._long, self._short):
            if h:
                try:
                    h.close()
                except Exception:
                    pass

    def _drain_short(self):
        """Read pending short reports; return a HID++ 1.0 error for our request, if any."""
        if not self._short:
            return None
        while True:
            r = self._short.read(7, 1)  # 0 would block (cython-hidapi calls hid_read)
            if not r:
                return None
            if r[2] == 0x8F:  # HID++ 1.0 error, e.g. device not connected
                return r

    def request(self, dev: int, feat_idx: int, fn: int, params: bytes = b"", timeout_s: float = 1.0) -> bytes:
        """Send one feature call, return the 16 parameter bytes of the reply."""
        msg = bytes([LONG, dev, feat_idx, (fn << 4) | SW_ID]) + params
        msg = msg.ljust(20, b"\0")[:20]
        with self._lock:
            self._drain_short()
            self._long.write(msg)
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                r = self._long.read(20, 50)
                if r:
                    if r[1] != dev:
                        continue
                    if r[2] == 0xFF and r[3] == feat_idx and r[4] == ((fn << 4) | SW_ID):
                        raise HidppError(f"HID++ error {r[5]:#x} (feature {feat_idx}, fn {fn})")
                    if r[2] == feat_idx and r[3] == ((fn << 4) | SW_ID):
                        return bytes(r[4:20])
                err = self._drain_short()
                if err and err[1] == dev:
                    raise HidppError(f"device {dev} not reachable (HID++ 1.0 error {err[5]:#x})")
            raise HidppError("timeout")


def find_receivers() -> list[Receiver]:
    longs, shorts = {}, {}
    names = {}
    for d in hid.enumerate(LOGI_VID):
        if d["usage_page"] != 0xFF00:
            continue
        key = (d["product_id"], d.get("serial_number"), d["interface_number"])
        names[key] = d["product_string"] or f"{d['product_id']:04x}"
        if d["usage"] == 2:
            longs[key] = d["path"]
        elif d["usage"] == 1:
            shorts[key] = d["path"]
    out = []
    for key, path in longs.items():
        try:
            out.append(Receiver(path, shorts.get(key), names[key], key[0]))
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
