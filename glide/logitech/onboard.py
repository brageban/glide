"""Onboard profiles (HID++ feature 0x8100): settings stored in the mouse itself.

Layout follows libratbag (hidpp20.c) and Solaar (hidpp20.py, OnboardProfile), profile format 1-5:
  0      report rate (ms)            1  default DPI index        2  shift DPI index
  3..12  5 x DPI (u16 LE)           13..15 profile colour RGB    16 power mode   17 angle snap
  18..19 write count                 28..29 power-save timeout   30..31 power-off timeout
  32..95 16 buttons x 4 bytes        96..159 16 G-shift buttons x 4 bytes
  160..207 name (UTF-16LE)           208.. LED effects, 11 bytes each
  last 2 bytes: CRC-CCITT (init 0xFFFF) over the rest of the sector.
"""
from __future__ import annotations

import json
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path

from .hidpp import ONBOARD_PROFILES, Device, HidppError

DIRECTORY_SECTOR = 0x0000
ROM_FLAG = 0x0100  # sectors 0x01xx are read-only factory profiles
NEW_LAYOUT = (7, 8)  # profile formats with the PRO X 2 layout (see Profile)


def crc_ccitt(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


@dataclass
class Description:
    memory_model: int
    profile_format: int
    macro_format: int
    profile_count: int
    profile_count_oob: int
    button_count: int
    sector_count: int
    sector_size: int
    mechanical_layout: int
    various: int


def description(dev: Device) -> Description:
    r = dev.call(ONBOARD_PROFILES, 0)
    return Description(r[0], r[1], r[2], r[3], r[4], r[5], r[6], int.from_bytes(r[7:9], "big"), r[9], r[10])


def read_sector(dev: Device, sector: int, size: int) -> bytes:
    out = bytearray()
    offset = 0
    while offset < size:
        o = min(offset, size - 16)  # the last read must not run past the sector end
        chunk = dev.call(ONBOARD_PROFILES, 5, sector.to_bytes(2, "big") + o.to_bytes(2, "big"))
        out[o:o + 16] = chunk
        offset = o + 16
    return bytes(out[:size])


def write_sector(dev: Device, sector: int, data: bytes) -> None:
    """Write a whole sector (CRC must already be in the last two bytes)."""
    if sector & ROM_FLAG:
        raise HidppError("refusing to write a ROM sector")
    dev.call(ONBOARD_PROFILES, 6, sector.to_bytes(2, "big") + (0).to_bytes(2, "big") + len(data).to_bytes(2, "big"))
    for i in range(0, len(data), 16):
        dev.call(ONBOARD_PROFILES, 7, data[i:i + 16].ljust(16, b"\xff"))
    dev.call(ONBOARD_PROFILES, 8)


def with_crc(body: bytes, size: int) -> bytes:
    body = body[:size - 2].ljust(size - 2, b"\xff")
    return body + crc_ccitt(body).to_bytes(2, "big")


def crc_ok(data: bytes) -> bool:
    return crc_ccitt(data[:-2]) == int.from_bytes(data[-2:], "big")


@dataclass
class DirEntry:
    sector: int
    enabled: bool


def read_directory(dev: Device, desc: Description) -> tuple[list[DirEntry], bool]:
    """Profile directory: 4-byte entries (sector u16 BE, enabled, 0), ended by 0xFFFF.
    Returns (entries, from_rom). If the user directory is empty, the ROM directory is used."""
    for sector, rom in ((DIRECTORY_SECTOR, False), (DIRECTORY_SECTOR | ROM_FLAG, True)):
        try:
            raw = read_sector(dev, sector, desc.sector_size)
        except HidppError:
            continue
        entries = []
        for i in range(0, desc.sector_size - 4, 4):
            s = int.from_bytes(raw[i:i + 2], "big")
            if s == 0xFFFF:
                break
            entries.append(DirEntry(s, raw[i + 2] != 0))
        if entries:
            return entries, rom
    return [], True


# --- buttons -----------------------------------------------------------------
# Button entry, 4 bytes:
#   80 01 hh ll  -> mouse button bitmask (u16 BE, bit 0 = left)
#   80 02 mm kk  -> keyboard key kk (HID usage) with modifier bits mm
#   80 03 hh ll  -> consumer control usage (u16 BE)
#   90 ss 00 00  -> special function ss
#   FF FF FF FF  -> disabled
#   00 ...       -> onboard macro address (not edited here)
SPECIAL = {
    0x00: "No action", 0x01: "Tilt left", 0x02: "Tilt right", 0x03: "Next DPI", 0x04: "Previous DPI",
    0x05: "Cycle DPI", 0x06: "Default DPI", 0x07: "DPI shift", 0x08: "Next profile",
    0x09: "Previous profile", 0x0A: "Cycle profile", 0x0B: "G-shift", 0x0C: "Battery status",
}
MOUSE_BUTTONS = {1 << 0: "Left click", 1 << 1: "Right click", 1 << 2: "Middle click",
                 1 << 3: "Back", 1 << 4: "Forward"}


@dataclass
class Button:
    raw: bytes

    @classmethod
    def mouse(cls, mask: int) -> "Button":
        return cls(bytes([0x80, 0x01]) + mask.to_bytes(2, "big"))

    @classmethod
    def key(cls, usage: int, modifiers: int = 0) -> "Button":
        return cls(bytes([0x80, 0x02, modifiers, usage]))

    @classmethod
    def consumer(cls, usage: int) -> "Button":
        return cls(bytes([0x80, 0x03]) + usage.to_bytes(2, "big"))

    @classmethod
    def special(cls, code: int) -> "Button":
        return cls(bytes([0x90, code, 0, 0]))

    @classmethod
    def disabled(cls) -> "Button":
        return cls(bytes([0xFF] * 4))

    def kind(self) -> str:
        t = self.raw[0]
        if self.raw == b"\xff\xff\xff\xff":
            return "disabled"
        if t == 0x80:
            return {1: "mouse", 2: "key", 3: "consumer"}.get(self.raw[1], "hid")
        if t == 0x90:
            return "special"
        if t == 0x00:
            return "macro"
        return "unknown"

    def describe(self) -> str:
        k, r = self.kind(), self.raw
        if k == "mouse":
            m = int.from_bytes(r[2:4], "big")
            return MOUSE_BUTTONS.get(m, f"Mouse buttons {m:#06x}")
        if k == "key":
            return key_label(r[3], r[2])
        if k == "consumer":
            u = int.from_bytes(r[2:4], "big")
            return CONSUMER.get(u, f"Media {u:#06x}")
        if k == "special":
            return SPECIAL.get(r[1], f"Special {r[1]:#04x}")
        if k == "macro":
            return "Onboard macro"
        return k.capitalize()


@dataclass
class Profile:
    sector: int
    raw: bytearray
    report_rate_ms: int = 1
    dpi_default_index: int = 0
    dpi_shift_index: int = 0
    dpis: list[int] = field(default_factory=list)
    colour: tuple[int, int, int] = (0, 0, 0)
    buttons: list[Button] = field(default_factory=list)
    name: str = ""
    fmt: int = 3

    # Profile formats 7 (PRO X 2, read from a dump 2026-12-14) and 8 (PRO X2 SUPERSTRIKE, 255-byte sectors, read
    # 2026-12-18): DPI stage i = X u16 LE at 4 + 5i, Y u16 LE at 6 + 5i, one more byte; buttons from byte 48. Polling
    # rate, default/shift stage and lighting are not decoded: left untouched.
    F7_DPI, F7_BUTTONS = 4, 48

    @classmethod
    def parse(cls, sector: int, raw: bytes, button_count: int, fmt: int = 3) -> "Profile":
        b = bytearray(raw)
        if fmt in NEW_LAYOUT:
            return cls(sector=sector, raw=b, dpis=[struct.unpack_from("<H", b, cls.F7_DPI + 5 * i)[0] for i in range(5)],
                       buttons=[Button(bytes(b[cls.F7_BUTTONS + 4 * i:cls.F7_BUTTONS + 4 + 4 * i])) for i in range(button_count)],
                       fmt=fmt)
        dpis = [struct.unpack_from("<H", b, 3 + 2 * i)[0] for i in range(5)]
        name = b[160:208].decode("utf-16le", "replace").split("\x00")[0].replace("￿", "")
        return cls(
            sector=sector, raw=b, report_rate_ms=b[0], dpi_default_index=b[1], dpi_shift_index=b[2],
            dpis=dpis, colour=(b[13], b[14], b[15]),
            buttons=[Button(bytes(b[32 + 4 * i:36 + 4 * i])) for i in range(button_count)], name=name,
        )

    def to_bytes(self, sector_size: int) -> bytes:
        b = bytearray(self.raw)
        if self.fmt in NEW_LAYOUT:  # only the decoded fields; everything else stays as read
            for i in range(5):
                struct.pack_into("<HH", b, self.F7_DPI + 5 * i, self.dpis[i], self.dpis[i])
            for i, btn in enumerate(self.buttons):
                b[self.F7_BUTTONS + 4 * i:self.F7_BUTTONS + 4 + 4 * i] = btn.raw
            return with_crc(bytes(b), sector_size)
        b[0] = self.report_rate_ms
        b[1] = self.dpi_default_index
        b[2] = self.dpi_shift_index
        for i in range(5):
            v = self.dpis[i] if i < len(self.dpis) else 0
            struct.pack_into("<H", b, 3 + 2 * i, v)
        b[13:16] = bytes(self.colour)
        for i, btn in enumerate(self.buttons):
            b[32 + 4 * i:36 + 4 * i] = btn.raw
        return with_crc(bytes(b), sector_size)

    # LED effect for zone z (11 bytes at 208 + 11*z): effect id, then parameters
    def led(self, zone: int) -> bytes:
        return bytes(self.raw[208 + 11 * zone:219 + 11 * zone])

    def set_led_static(self, zone: int, rgb: tuple[int, int, int]) -> None:
        if self.fmt not in NEW_LAYOUT:
            self.raw[208 + 11 * zone:219 + 11 * zone] = bytes([0x01, *rgb]).ljust(11, b"\0")

    def set_led_off(self, zone: int) -> None:
        if self.fmt not in NEW_LAYOUT:
            self.raw[208 + 11 * zone:219 + 11 * zone] = bytes(11)

    def led_rgb(self, zone: int) -> tuple[int, int, int] | None:
        e = self.led(zone)
        return (e[1], e[2], e[3]) if e[0] == 0x01 else None


class Onboard:
    """Read and write the mouse's stored profiles."""

    def __init__(self, dev: Device):
        self.dev = dev
        self.desc = description(dev)
        self.entries, self.from_rom = read_directory(dev, self.desc)

    def active_profile_sector(self) -> int:
        r = self.dev.call(ONBOARD_PROFILES, 4)
        s = int.from_bytes(r[0:2], "big")
        if s == DIRECTORY_SECTOR or s not in [e.sector for e in self.entries]:  # PRO X 2 answers 0: not a profile
            s = next((e.sector for e in self.entries if e.enabled), s)
        return s

    def current_stage(self) -> int:
        """DPI stage in use now (0-based). Reliable on formats 7/8; on older mice a live DPI change leaves it stale."""
        return self.dev.call(ONBOARD_PROFILES, 0x0B)[0]

    def set_stage(self, index: int) -> None:
        """Switch to DPI stage `index` (0-based) now. Not stored: the profile decides the stage after power-on."""
        self.dev.call(ONBOARD_PROFILES, 0x0C, bytes([index]))

    def read_profile(self, sector: int) -> Profile:
        if sector == DIRECTORY_SECTOR:
            raise HidppError("sector 0 is the profile directory, not a profile")
        raw = read_sector(self.dev, sector, self.desc.sector_size)
        # Format 8 factory (ROM) profiles carry no CRC: their last two bytes are 0xFFFF. ROM cannot be written, so it
        # cannot be half-written either; a user sector still needs a valid CRC.
        rom_without_crc = bool(sector & ROM_FLAG) and raw[-2:] == b"\xff\xff"
        if not crc_ok(raw) and not rom_without_crc:
            raise HidppError(f"profile sector {sector:#06x} has a bad CRC")
        return Profile.parse(sector, raw, self.desc.button_count, self.desc.profile_format)

    def backup(self, folder: Path, prefix: str = "") -> Path:
        """Dump the directory and all profile sectors (user and ROM) before any write."""
        folder.mkdir(parents=True, exist_ok=True)
        dump = {"description": self.desc.__dict__, "sectors": {}}
        for s in [DIRECTORY_SECTOR] + [e.sector for e in self.entries] + [DIRECTORY_SECTOR | ROM_FLAG] + \
                [ROM_FLAG | (e.sector & 0xFF) for e in self.entries]:
            try:
                dump["sectors"][f"{s:#06x}"] = read_sector(self.dev, s, self.desc.sector_size).hex()
            except HidppError:
                pass
        path = folder / f"backup {prefix + ' ' if prefix else ''}{time.strftime('%Y-%m-%d %H%M%S')}.json"
        path.write_text(json.dumps(dump, indent=1))
        return path

    def write_profile(self, profile: Profile) -> None:
        """Write a profile to user memory. ROM profiles are copied to the matching user sector first."""
        sector = profile.sector & 0xFF  # user sector with the same number
        if sector == DIRECTORY_SECTOR:
            raise HidppError("refusing to write sector 0 (the profile directory)")
        data = profile.to_bytes(self.desc.sector_size)
        write_sector(self.dev, sector, data)
        if self.from_rom or any(e.sector != (e.sector & 0xFF) for e in self.entries):
            self._write_directory_user()
        back = read_sector(self.dev, sector, self.desc.sector_size)
        if back != data:
            raise HidppError("read-back after write does not match")
        profile.sector = sector
        profile.raw = bytearray(data)

    def _write_directory_user(self) -> None:
        body = b""
        for e in self.entries:
            body += (e.sector & 0xFF).to_bytes(2, "big") + bytes([1 if e.enabled else 0, 0])
        body += b"\xff\xff"
        write_sector(self.dev, DIRECTORY_SECTOR, with_crc(body, self.desc.sector_size))
        self.entries = [DirEntry(e.sector & 0xFF, e.enabled) for e in self.entries]
        self.from_rom = False


# --- labels ---------------------------------------------------------------------
CONSUMER = {0xE9: "Volume up", 0xEA: "Volume down", 0xE2: "Mute", 0xCD: "Play/Pause",
            0xB5: "Next track", 0xB6: "Previous track", 0xB7: "Stop"}

MODIFIERS = ["Ctrl", "Shift", "Alt", "Win", "RCtrl", "RShift", "AltGr", "RWin"]


def _keymap() -> dict[int, str]:
    m = {0x04 + i: chr(ord("A") + i) for i in range(26)}
    m.update({0x1E + i: str((i + 1) % 10) for i in range(10)})
    m.update({0x3A + i: f"F{i + 1}" for i in range(12)})
    m.update({0x68 + i: f"F{i + 13}" for i in range(12)})
    m.update({0x28: "Enter", 0x29: "Esc", 0x2A: "Backspace", 0x2B: "Tab", 0x2C: "Space", 0x39: "Caps Lock",
              0x46: "Print Screen", 0x47: "Scroll Lock", 0x48: "Pause", 0x49: "Insert", 0x4A: "Home",
              0x4B: "Page Up", 0x4C: "Delete", 0x4D: "End", 0x4E: "Page Down", 0x4F: "Right",
              0x50: "Left", 0x51: "Down", 0x52: "Up"})
    return m


KEYS = _keymap()
KEY_BY_NAME = {v.lower(): k for k, v in KEYS.items()}


def key_label(usage: int, modifiers: int) -> str:
    mods = [MODIFIERS[i] for i in range(8) if modifiers & (1 << i)]
    return "+".join(mods + [KEYS.get(usage, f"Key {usage:#04x}")]) if usage else "+".join(mods)


def parse_key_combo(text: str) -> tuple[int, int]:
    """'Ctrl+Shift+F13' -> (usage, modifier bits). Raises ValueError."""
    mods, usage = 0, 0
    for part in [p.strip() for p in text.split("+") if p.strip()]:
        low = part.lower()
        names = [m.lower() for m in MODIFIERS] + ["control", "win", "windows", "gui"]
        if low in ("ctrl", "control"):
            mods |= 1
        elif low == "shift":
            mods |= 2
        elif low == "alt":
            mods |= 4
        elif low in ("win", "windows", "gui"):
            mods |= 8
        elif low in names:
            mods |= 1 << [m.lower() for m in MODIFIERS].index(low)
        elif low in KEY_BY_NAME:
            usage = KEY_BY_NAME[low]
        else:
            raise ValueError(f"unknown key '{part}'")
    if not usage and not mods:
        raise ValueError("empty key combo")
    return usage, mods
