"""All mouse I/O runs on one background thread so the window never freezes.

The worker watches every Logitech HID++ endpoint (receivers, USB and Bluetooth devices), keeps a list of the
devices behind them, and loads the full settings of the one the user selects.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot

from .logitech import hidpp, onboard
from .macros import CONFIG_DIR

BUTTON_NAMES = {  # by device name; other mice fall back to "Button n"
    "G Pro Wireless": ["Left click", "Right click", "Middle (wheel)", "Left side, back", "Left side, front",
                       "DPI (bottom)", "Right side, back", "Right side, front"],
    "PRO X 2": ["Left click", "Right click", "Middle (wheel)", "Side, back", "Side, front"],  # order from the dump 2026-12-14
    "PRO X2": ["Left click", "Right click", "Middle (wheel)", "Side, back", "Side, front"],  # SUPERSTRIKE: same order
}
SCAN_MS = 5000
EMPTY_SLOT_SCANS = 12  # receivers announce a mouse that links (0x41); empty slots are asked only every 12 scans (1 min)
MISSES_BEFORE_OFFLINE = 3  # one missed ping is usually a sleeping mouse


@dataclass
class DeviceInfo:
    """One row on the Devices page."""
    key: str                 # stable id: unit ID if known, else receiver + slot
    name: str
    kind: str
    connection: str          # e.g. "LIGHTSPEED receiver (C539), slot 1"
    model_id: str = ""
    unit_id: str = ""
    firmware: str = ""
    capabilities: list[str] = field(default_factory=list)
    battery: str | None = None
    online: bool = True
    configurable: bool = False


@dataclass
class State:
    key: str = ""
    name: str = ""
    battery: str | None = None
    live_dpi: int = 0        # set when DPI can be changed live (0x2201); 0 = only by saving the profile
    current_dpi: int = 0     # what the mouse is at now (0x2201, or read-only 0x2202), 0 if unknown
    stage: int = -1          # DPI stage in use (0-based), read on profile formats 7/8; -1 if unknown
    dpi_range: tuple[int, int, int] = (100, 25600, 50)  # min, max, step
    report_rates: list[int] = field(default_factory=list)
    zones: int = 0
    profile: onboard.Profile | None = None
    button_names: list[str] = field(default_factory=list)
    backup: str = ""


class Worker(QObject):
    devices = Signal(list)          # [DeviceInfo]
    connected = Signal(object)      # State of the selected device
    disconnected = Signal(str)      # selected device gone (reason)
    status = Signal(str)            # short message for the status bar
    battery = Signal(str)
    saved = Signal(object)          # State after a save
    dpi_now = Signal(int)           # DPI after switching stage

    def __init__(self):
        super().__init__()
        self.receivers: dict[bytes, hidpp.Receiver] = {}        # by long-report path
        self.found: dict[str, tuple[hidpp.Device, DeviceInfo]] = {}
        self.misses: dict[str, int] = {}
        self.selected: str | None = None
        self.dev: hidpp.Device | None = None
        self.ob: onboard.Onboard | None = None
        self.state: State | None = None
        self.timer: QTimer | None = None
        self.retry = False  # the selected device did not answer while loading: load it again on the next scan
        self.scans = 0

    @Slot()
    def start(self):
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._scan)
        self.timer.start(SCAN_MS)
        self._scan()

    # --- discovery ------------------------------------------------------------------
    def _scan(self):
        try:
            paths = hidpp.receiver_paths()
        except Exception as e:  # noqa: BLE001 - HID enumeration failure means "nothing found"
            paths = {}
            self.status.emit(f"USB scan failed: {e}")
        live = {e["long"] for e in paths.values()}
        for p in list(self.receivers):                      # unplugged receivers
            if p not in live:
                self.receivers.pop(p).close()
                for k in [k for k, (d, _i) in self.found.items() if d.rx.path == p]:
                    self._lost(k, "Receiver unplugged.")
        new = set()
        for e in paths.values():                            # new receivers
            if e["long"] not in self.receivers:
                try:
                    self.receivers[e["long"]] = hidpp.Receiver(e["long"], e.get("short"), e["name"], e["pid"])
                    new.add(e["long"])
                except OSError:
                    pass

        self.scans += 1
        fallback = self.scans % EMPTY_SLOT_SCANS == 0
        for path, rx in self.receivers.items():
            if not rx.is_receiver:
                slots_to_probe = {0xFF}
            elif path in new or fallback:
                slots_to_probe = set(range(1, 7))
            else:  # only slots the receiver said something linked in (a mouse switched on, woke up or was paired)
                slots_to_probe = {slot for slot, linked in rx.poll_events() if linked}
            for slot in range(1, 7) if rx.is_receiver else [0xFF]:
                key = self._key_for(rx, slot)
                if key and key in self.found:
                    self._check(key)
                elif slot in slots_to_probe:
                    self._probe(rx, slot)
        self.devices.emit([i for _d, i in self.found.values()])

        if self.retry and self.selected in self.found and self.state is None and self.found[self.selected][1].online:
            self.select(self.selected)
        elif self.selected is None or self.selected not in self.found:
            first = next((k for k, (_d, i) in self.found.items() if i.configurable and i.online), None)
            if first and self.selected is None:
                self.select(first)
            elif not self.found:
                self.disconnected.emit("No Logitech device found. Is the mouse switched on?")

    def _key_for(self, rx: hidpp.Receiver, slot: int) -> str | None:
        return next((k for k, (d, _i) in self.found.items() if d.rx is rx and d.index == slot), None)

    def _probe(self, rx: hidpp.Receiver, slot: int):
        d = hidpp.Device(rx, slot)
        if not d.ping(timeout_s=1.0 if rx.is_receiver else 2.0):
            return
        try:
            ident = d.identity()
            caps = d.capabilities()
            conn = f"{rx.product} ({rx.pid:04X})" + (f", slot {slot}" if rx.is_receiver else ", direct")
            key = ident.get("unit_id") or f"{rx.pid:04X}:{slot}"
            info = DeviceInfo(key=key, name=d.name(), kind=d.kind(), connection=conn,
                              model_id=ident.get("model_id", ""), unit_id=ident.get("unit_id", ""),
                              firmware=ident.get("firmware", ""), capabilities=caps, battery=d.battery(),
                              configurable="DPI" in caps or "onboard memory" in caps)
        except hidpp.HidppError:
            return
        self.found[key] = (d, info)  # replaces the old entry if the mouse moved to another receiver or cable
        self.misses[key] = 0
        if key == self.selected and self.dev is not d:
            self.select(key)

    def _check(self, key: str):
        d, info = self.found[key]
        if d.ping():
            self.misses[key] = 0
            if not info.online:
                info.online = True
                if key == self.selected:
                    self.select(key)
            b = d.battery()
            if b:
                info.battery = b
                if key == self.selected and self.state:
                    self.battery.emit(b)
            return
        self.misses[key] = self.misses.get(key, 0) + 1
        if self.misses[key] >= MISSES_BEFORE_OFFLINE and info.online:
            info.online = False
            if key == self.selected:
                self._lost(key, f"{info.name} switched off or out of range.", forget=False)

    def _lost(self, key: str, reason: str, forget: bool = True):
        if forget:
            self.found.pop(key, None)
        if key == self.selected:
            self.dev = self.ob = self.state = None
            self.disconnected.emit(reason)

    # --- selected device -----------------------------------------------------------
    @Slot()
    def shutdown(self):
        """Runs on the worker thread: stop the timer and release the HID handles."""
        if self.timer:
            self.timer.stop()
        for rx in self.receivers.values():
            rx.close()
        self.receivers.clear()

    @Slot(str)
    def select(self, key: str):
        self.selected = key
        self.dev = self.ob = self.state = None
        self.retry = False
        if key not in self.found:
            return
        d, info = self.found[key]
        if not info.online:
            self.disconnected.emit(f"{info.name} is off. Its settings load when it wakes.")
            return
        if not info.configurable:
            self.disconnected.emit(f"{info.name}: no DPI or button settings that Glide can change.")
            return
        try:
            s = State(key=key, name=info.name, battery=info.battery)
            if d.has(hidpp.ADJUSTABLE_DPI):  # newer mice (e.g. PRO X 2) lack 0x2201: no live DPI, profile only
                s.live_dpi = d.get_dpi()
                values = d.dpi_list()
                step = min((b - a for a, b in zip(values, values[1:])), default=50)
                s.dpi_range = (values[0], values[-1], step)
                s.current_dpi = s.live_dpi
            elif d.has(hidpp.EXTENDED_DPI):
                s.current_dpi = d.ext_dpi()
                s.dpi_range = d.ext_dpi_range()
            s.report_rates = d.report_rates() if d.has(hidpp.REPORT_RATE) else []
            s.zones = d.zone_count() if d.has(hidpp.COLOR_LED_EFFECTS) else 0
            if d.has(hidpp.ONBOARD_PROFILES):
                ob = onboard.Onboard(d)
                folder = CONFIG_DIR / "backups"
                if not list(folder.glob(f"backup {key} *.json")):
                    self.status.emit(f"First time with {info.name}: backing up its memory (about 10 s)…")
                    s.backup = str(ob.backup(folder, prefix=key))
                s.profile = ob.read_profile(ob.active_profile_sector())
                if s.profile.fmt in onboard.NEW_LAYOUT:
                    s.stage = ob.current_stage()
                if not s.live_dpi:  # no 0x2201 range: do not cap the sliders below what the profile already holds
                    s.dpi_range = (s.dpi_range[0], max(s.dpi_range[1], *(d_ for d_ in s.profile.dpis if d_)), s.dpi_range[2])
                self.ob = ob
            names = next((v for k, v in BUTTON_NAMES.items() if k.lower() in s.name.lower()), [])
            n = len(s.profile.buttons) if s.profile else 0
            s.button_names = [names[i] if i < len(names) else f"Button {i + 1}" for i in range(n)]
        except hidpp.HidppError as e:
            self.retry = True
            self.disconnected.emit(f"{info.name} did not answer ({e}). Retrying.")
            return
        except Exception as e:  # noqa: BLE001 - unknown profile layout etc.: show it instead of loading forever
            self.disconnected.emit(f"{info.name} could not be read ({type(e).__name__}: {e}).")
            return
        self.dev, self.state = d, s
        self.connected.emit(s)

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
            if self.state.live_dpi:  # no 0x2201 on e.g. the PRO X 2: the saved profile is all there is
                self.dev.set_dpi(p.dpis[p.dpi_default_index])
                self.state.live_dpi = self.state.current_dpi = p.dpis[p.dpi_default_index]
            elif self.dev.has(hidpp.EXTENDED_DPI):  # the mouse applies the written profile itself: read the result
                self.state.current_dpi = self.dev.ext_dpi()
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
    def set_stage(self, index: int):
        """Switch the mouse to a DPI stage now (profile formats 7/8)."""
        if not (self.dev and self.ob and self.state):
            return
        try:
            self.ob.set_stage(index)
            self.state.stage = index
            if self.dev.has(hidpp.EXTENDED_DPI):
                self.state.current_dpi = self.dev.ext_dpi()
            self.dpi_now.emit(self.state.current_dpi)
        except hidpp.HidppError as e:
            self.status.emit(f"Stage not changed: {e}")

    @Slot(int)
    def live_dpi(self, dpi: int):
        """Try a DPI without saving (lost at power-off)."""
        if self.dev and self.state and self.state.live_dpi:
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
