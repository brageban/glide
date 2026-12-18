"""True in-game sensitivity: cm/360 from DPI, in-game sensitivity and each game's yaw, plus pixel-skipping check.

yaw = degrees the view turns per mouse count at in-game sensitivity 1. A 360 then takes 360 / (yaw * sens) counts,
and the mouse moves that many counts in counts / DPI inches.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass

from .macros import CONFIG_DIR

SETTINGS_FILE = CONFIG_DIR / "aim.json"
CM_PER_INCH = 2.54


@dataclass(frozen=True)
class Game:
    name: str
    yaw: float            # degrees per count at sensitivity 1
    fov: float            # default horizontal FOV in degrees, on a 16:9 screen
    sens_default: float
    fov_note: str = ""


GAMES = [
    Game("Overwatch 2", 0.0066, 103.0, 5.0, "Same as the Field of view setting"),
    Game("Valorant", 0.07, 103.0, 0.4, "Fixed at 103"),
    Game("Counter-Strike 2", 0.022, 106.26, 1.5, "90 at 4:3 = 106.26 at 16:9"),
    Game("Apex Legends", 0.022, 106.26, 1.5, "FOV slider is 4:3: 90 = 106.26 at 16:9, 110 = 124.59"),
    Game("Call of Duty (MW 2019 and later, hip-fire)", 0.0066, 106.26, 5.0, "Same as the in-game setting"),
]
CUSTOM = "Other game (yaw from a measurement)"


def counts_per_360(yaw: float, sens: float) -> float:
    return 360.0 / (yaw * sens) if yaw > 0 and sens > 0 else 0.0


def cm_per_360(counts: float, dpi: int) -> float:
    return counts / dpi * CM_PER_INCH if dpi > 0 else 0.0


def hfov_for_screen(hfov_16_9: float, width: int, height: int) -> float:
    """Horizontal FOV on this screen for a game that keeps the vertical FOV (Hor+), from its 16:9 value."""
    if width <= 0 or height <= 0:
        return hfov_16_9
    t = math.tan(math.radians(hfov_16_9) / 2) * (width / height) / (16 / 9)
    return math.degrees(2 * math.atan(t))


def counts_per_pixel(yaw: float, sens: float, hfov: float, width: int) -> float:
    """Mouse counts needed to move the crosshair one pixel at the screen centre. Below 1: pixels are skipped."""
    if yaw <= 0 or sens <= 0 or width <= 0 or not 0 < hfov < 180:
        return 0.0
    focal = (width / 2) / math.tan(math.radians(hfov) / 2)
    deg_per_pixel = math.degrees(math.atan(1 / focal))
    return deg_per_pixel / (yaw * sens)


def load() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save(settings: dict) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(settings, indent=1))
