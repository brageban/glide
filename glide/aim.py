"""True in-game sensitivity: cm/360 from DPI, in-game sensitivity and each game's yaw.

yaw = degrees the view turns per mouse count at in-game sensitivity 1. A 360 then takes 360 / (yaw * sens) counts,
and the mouse moves that many counts in counts / DPI inches.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from .macros import CONFIG_DIR

SETTINGS_FILE = CONFIG_DIR / "aim.json"
CM_PER_INCH = 2.54


@dataclass(frozen=True)
class Game:
    name: str
    yaw: float            # degrees per count at sensitivity 1
    sens_default: float


GAMES = [
    Game("Overwatch 2", 0.0066, 5.0),
    Game("Valorant", 0.07, 0.4),
    Game("Counter-Strike 2", 0.022, 1.5),
    Game("Apex Legends", 0.022, 1.5),
    Game("Call of Duty (MW 2019 and later, hip-fire)", 0.0066, 5.0),
]
CUSTOM = "Other game"


def counts_per_360(yaw: float, sens: float) -> float:
    return 360.0 / (yaw * sens) if yaw > 0 and sens > 0 else 0.0


def cm_per_360(counts: float, dpi: int) -> float:
    return counts / dpi * CM_PER_INCH if dpi > 0 else 0.0


def load() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def save(settings: dict) -> None:
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(settings, indent=1))
