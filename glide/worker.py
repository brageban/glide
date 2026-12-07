"""All mouse I/O runs on one background thread so the window never freezes."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from .logitech import hidpp, onboard
from .macros import CONFIG_DIR

BUTTON_NAMES = {  # by device name; other mice fall back to "Button n"
    "G Pro Wireless": ["Left click", "Right click", "Middle (wheel)", "Left side, back", "Left side, front",
             "DPI (bottom)", "Right side, back", "Right side, front"],
}


@dataclass
class State:
    name: str = ""
    battery: str | None = None
    live_dpi: int = 0
    dpi_range: tuple[int, int, int] = (100, 25600, 50)  # min, max, step
    report_rates: list[int] = field(default_factory=list)
    zones: int = 0
    profile: onboard.Profile | None = None
    button_names: list[str] = field(default_factory=list)
    backup: str = ""


class Worker(QObject):
    connected = Signal(object)      # State
    disconnected = Signal(str)      # reason
    status = Signal(str)            # short message for the status bar
    battery = Signal(str)
    saved = Signal(object)          # State after a save

    def __init__(self):
        super().__init__()
        self.dev: hidpp.Device | None = None
        self.ob: onboard.Onboard | None = None
        self.state: State | None = None
        self.timer: QTimer | None = None
        self._misses = 0

    @Slot()
    def start(self):
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(5000)
        self._connect()

    def _drop(self, reason: str):
        if self.dev:
            self.dev.rx.close()
        self.dev = self.ob = self.state = None
        self.disconnected.emit(reason)

    def _connect(self):
        try:
            devs = hidpp.find_devices()
        except Exception as e:  # noqa: BLE001 - any HID failure means "not connected"
            self.disconnected.emit(f"No receiver ({e})")
            return
        devs = [d for d in devs if d.has(hidpp.ADJUSTABLE_DPI)]
        if not devs:
            self.disconnected.emit("No Logitech mouse found. Is it switched on?")
            return
        d = devs[0]
        try:
            s = State(name=d.name())
            s.live_dpi = d.get_dpi()
            values = d.dpi_list()
            step = min((b - a for a, b in zip(values, values[1:])), default=50)
            s.dpi_range = (values[0], values[-1], step)
            s.report_rates = d.report_rates() if d.has(hidpp.REPORT_RATE) else []
            s.zones = d.zone_count() if d.has(hidpp.COLOR_LED_EFFECTS) else 0
            s.battery = d.battery()
            if d.has(hidpp.ONBOARD_PROFILES):
                ob = onboard.Onboard(d)
                if not list(Path(CONFIG_DIR / "backups").glob("backup *.json")):
                    s.backup = str(ob.backup(CONFIG_DIR / "backups"))
                s.profile = ob.read_profile(ob.active_profile_sector())
                self.ob = ob
            names = next((v for k, v in BUTTON_NAMES.items() if k.lower() in s.name.lower()), [])
            n = len(s.profile.buttons) if s.profile else 0
            s.button_names = [names[i] if i < len(names) else f"Button {i + 1}" for i in range(n)]
        except hidpp.HidppError as e:
            self._drop(f"Mouse did not answer ({e})")
            return
        self.dev, self.state = d, s
        self.connected.emit(s)

    def _tick(self):
        if not self.dev:
            self._connect()
            return
        if not self.dev.ping():
            self._misses += 1
            if self._misses >= 3:  # 15 s of silence; one missed ping is usually a sleeping mouse
                self._drop("Mouse switched off or out of range.")
            return
        self._misses = 0
        b = self.dev.battery()
        if b:
            self.battery.emit(b)

    @Slot(object)
    def save(self, change: dict):
        """change: profile fields + 'colours' {zone: (r,g,b) or None}. Writes the mouse, then applies live."""
        if not (self.dev and self.ob and self.state and self.state.profile):
            self.status.emit("Not connected")
            return
        p = self.state.profile
        try:
            self.status.emit("Saving to mouse…")
            p.dpis = change["dpis"]
            p.dpi_default_index = change["dpi_default_index"]
            p.dpi_shift_index = change["dpi_shift_index"]
            p.report_rate_ms = change["report_rate_ms"]
            p.buttons = change["buttons"]
            for z, rgb in change["colours"].items():
                if rgb is None:
                    p.set_led_off(z)
                else:
                    p.set_led_static(z, rgb)
            self.ob.write_profile(p)
            # live: the mouse only reloads the stored profile at power-on, so push the values now as well
            self.dev.set_dpi(p.dpis[p.dpi_default_index])
            self.state.live_dpi = p.dpis[p.dpi_default_index]
            try:
                self.dev.set_report_rate(p.report_rate_ms)
            except hidpp.HidppError:
                pass
            for z, rgb in change["colours"].items():
                try:
                    self.dev.set_zone_colour(z, rgb)
                except hidpp.HidppError as e:
                    self.status.emit(f"Colour saved, but not shown live: {e}")
            self.saved.emit(self.state)
            self.status.emit("Saved to mouse. Works without this app running.")
        except hidpp.HidppError as e:
            self.status.emit(f"Save failed: {e}. Nothing half-written is used: the mouse checks the CRC.")

    @Slot(int)
    def live_dpi(self, dpi: int):
        """Try a DPI without saving (lost at power-off)."""
        if self.dev:
            try:
                self.dev.set_dpi(dpi)
            except hidpp.HidppError as e:
                self.status.emit(f"DPI not set: {e}")


def start_worker() -> tuple[Worker, QThread]:
    th = QThread()
    w = Worker()
    w.moveToThread(th)
    th.started.connect(w.start)
    th.start()
    return w, th
