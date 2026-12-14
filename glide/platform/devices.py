"""Read-only list of what the computer sees: keyboards, mice, microphones, speakers and headsets. Linux only for now."""
from __future__ import annotations

import json
import re
import subprocess
import sys

# Not real devices to the user: buttons, firmware hotkeys, HDMI jack events, our own macro keyboard, extra HID interfaces.
IGNORE = re.compile(r"power button|sleep button|video bus|wmi hotkeys|hdmi|radio control|virtual|lid switch|pc speaker"
                    r"|consumer control|system control", re.I)


def _tidy(name: str) -> str:
    return re.sub(r"^(\S+) \1\b", r"\1", name)  # "NuPhy NuPhy Air75 HE" -> "NuPhy Air75 HE"


def parse_input_devices(text: str) -> dict[str, list[str]]:
    """Text of /proc/bus/input/devices -> {'Keyboards': [...], 'Mice': [...]}."""
    entries = []
    for block in text.strip().split("\n\n"):
        name, handlers = "", []
        for line in block.splitlines():
            if line.startswith("N: Name="):
                name = line.split("=", 1)[1].strip().strip('"')
            elif line.startswith("H: Handlers="):
                handlers = line.split("=", 1)[1].split()
        if name and not IGNORE.search(name):
            entries.append((name, handlers))
    keyboards = [n for n, h in entries if "leds" in h and not any(x.startswith("mouse") for x in h)]
    mice = [n for n, h in entries if any(x.startswith("mouse") for x in h)
            and not (n.endswith(" Mouse") and n[:-6] in keyboards)]  # a keyboard's own pointer interface
    out = {"Keyboards": keyboards, "Mice": mice}
    return {k: sorted({_tidy(n) for n in v}) for k, v in out.items() if v}


def _pactl(*args: str) -> str:
    try:
        return subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def audio_devices() -> dict[str, list[tuple[str, str]]]:
    """PipeWire/PulseAudio inputs and outputs via pactl: {'Microphones': [(name, detail)], ...}."""
    out: dict[str, list[tuple[str, str]]] = {}
    for kind, cat in (("source", "Microphones and inputs"), ("sink", "Speakers and headsets")):
        default = _pactl(f"get-default-{kind}").strip()
        try:
            devs = json.loads(_pactl("-f", "json", "list", f"{kind}s") or "[]")
        except ValueError:
            devs = []
        for d in devs:
            if d.get("name", "").endswith(".monitor"):
                continue
            desc = d.get("description") or d.get("name", "?")
            is_default = d.get("name") == default
            if "hdmi" in desc.lower() and not is_default:
                continue
            bus = (d.get("properties") or {}).get("device.bus", "")
            detail = ", ".join(x for x in (bus.upper(), "default" if is_default else "") if x)
            out.setdefault(cat, []).append((desc, detail))
    return out


def list_devices() -> dict[str, list[tuple[str, str]]]:
    """{category: [(name, detail)]}; empty when this system is not supported yet."""
    if not sys.platform.startswith("linux"):
        return {}
    out: dict[str, list[tuple[str, str]]] = {}
    try:
        with open("/proc/bus/input/devices", encoding="utf-8", errors="replace") as f:
            for cat, names in parse_input_devices(f.read()).items():
                out[cat] = [(n, "") for n in names]
    except OSError:
        pass
    out.update(audio_devices())
    return out
