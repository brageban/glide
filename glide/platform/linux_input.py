"""Linux input: evdev (watch keyboards for F13..F24) and uinput (play macros).

Works on X11 and Wayland, since it sits below the display server. Needs read access to
/dev/input/event* and write access to /dev/uinput: install linux/70-glide.rules (see README).
Trigger keys are not swallowed (desktops leave F13..F24 unbound). Text steps type ASCII through a
US key layout; other characters are skipped.
"""
from __future__ import annotations

import select
import threading
import time

try:
    import evdev
    from evdev import ecodes as e
except ImportError:  # optional dependency
    evdev = None
    e = None

UINPUT_NAME = "Glide virtual keyboard"  # also has mouse buttons, wheel and movement


def _codes() -> dict[str, int]:
    m = {chr(c): getattr(e, f"KEY_{chr(c)}") for c in range(ord("A"), ord("Z") + 1)}
    m.update({str(d): getattr(e, f"KEY_{d}") for d in range(10)})
    m.update({f"F{n}": getattr(e, f"KEY_F{n}") for n in range(1, 25)})
    m.update({"CTRL": e.KEY_LEFTCTRL, "SHIFT": e.KEY_LEFTSHIFT, "ALT": e.KEY_LEFTALT, "WIN": e.KEY_LEFTMETA,
              "ENTER": e.KEY_ENTER, "ESC": e.KEY_ESC, "TAB": e.KEY_TAB, "SPACE": e.KEY_SPACE,
              "BACKSPACE": e.KEY_BACKSPACE, "DELETE": e.KEY_DELETE, "INSERT": e.KEY_INSERT, "HOME": e.KEY_HOME,
              "END": e.KEY_END, "PAGEUP": e.KEY_PAGEUP, "PAGEDOWN": e.KEY_PAGEDOWN, "LEFT": e.KEY_LEFT,
              "UP": e.KEY_UP, "RIGHT": e.KEY_RIGHT, "DOWN": e.KEY_DOWN, "PRINTSCREEN": e.KEY_SYSRQ,
              "CAPSLOCK": e.KEY_CAPSLOCK, "VOLUMEUP": e.KEY_VOLUMEUP, "VOLUMEDOWN": e.KEY_VOLUMEDOWN,
              "MUTE": e.KEY_MUTE, "PLAYPAUSE": e.KEY_PLAYPAUSE, "NEXTTRACK": e.KEY_NEXTSONG,
              "PREVTRACK": e.KEY_PREVIOUSSONG, "MINUS": e.KEY_MINUS, "PLUS": e.KEY_EQUAL, "COMMA": e.KEY_COMMA,
              "PERIOD": e.KEY_DOT,
              "MOUSELEFT": e.BTN_LEFT, "MOUSERIGHT": e.BTN_RIGHT, "MOUSEMIDDLE": e.BTN_MIDDLE,
              "MOUSEBACK": e.BTN_SIDE, "MOUSEFORWARD": e.BTN_EXTRA})
    return m


def _ascii_map() -> dict[str, tuple[int, bool]]:
    """Character -> (keycode, needs shift) on a US layout."""
    m: dict[str, tuple[int, bool]] = {}
    for c in range(26):
        k = getattr(e, f"KEY_{chr(65 + c)}")
        m[chr(97 + c)], m[chr(65 + c)] = (k, False), (k, True)
    for d, shifted in zip("1234567890", "!@#$%^&*()"):
        m[d], m[shifted] = (getattr(e, f"KEY_{d}"), False), (getattr(e, f"KEY_{d}"), True)
    for plain, shifted, code in (("-", "_", "MINUS"), ("=", "+", "EQUAL"), ("[", "{", "LEFTBRACE"),
                                 ("]", "}", "RIGHTBRACE"), ("\\", "|", "BACKSLASH"), (";", ":", "SEMICOLON"),
                                 ("'", '"', "APOSTROPHE"), ("`", "~", "GRAVE"), (",", "<", "COMMA"),
                                 (".", ">", "DOT"), ("/", "?", "SLASH")):
        k = getattr(e, f"KEY_{code}")
        m[plain], m[shifted] = (k, False), (k, True)
    m[" "], m["\n"], m["\t"] = (e.KEY_SPACE, False), (e.KEY_ENTER, False), (e.KEY_TAB, False)
    return m


class LinuxInput:
    def __init__(self):
        self.problem = ""
        self._ui = None
        self._stop = threading.Event()
        if evdev is None:
            self.problem = "Macros need the python 'evdev' package."
            return
        self.codes = _codes()
        self.ascii = _ascii_map()
        self.triggers = {getattr(e, f"KEY_F{n}"): f"F{n}" for n in range(13, 25)}
        try:
            self._ui = evdev.UInput({e.EV_KEY: sorted(set(self.codes.values())),
                                     e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL]}, name=UINPUT_NAME)
        except (OSError, evdev.UInputError) as err:
            self.problem = f"Macros cannot type: no access to /dev/uinput ({err}). Install linux/70-glide.rules."

    # --- output ---------------------------------------------------------------
    def key(self, name: str, up: bool) -> None:
        if self._ui:
            self._ui.write(e.EV_KEY, self.codes[name], 0 if up else 1)
            self._ui.syn()

    def scroll(self, notches: int) -> None:
        """Wheel: positive = up (away from you)."""
        if self._ui:
            self._ui.write(e.EV_REL, e.REL_WHEEL, notches)
            self._ui.syn()

    def move(self, dx: int, dy: int) -> None:
        """Relative move in mouse counts."""
        if self._ui:
            self._ui.write(e.EV_REL, e.REL_X, dx)
            self._ui.write(e.EV_REL, e.REL_Y, dy)
            self._ui.syn()

    def text(self, s: str) -> None:
        if not self._ui:
            return
        for ch in s:
            if ch not in self.ascii:
                continue
            code, shift = self.ascii[ch]
            if shift:
                self._ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 1)
            self._ui.write(e.EV_KEY, code, 1)
            self._ui.write(e.EV_KEY, code, 0)
            if shift:
                self._ui.write(e.EV_KEY, e.KEY_LEFTSHIFT, 0)
            self._ui.syn()
            time.sleep(0.002)

    # --- input ----------------------------------------------------------------
    def listen(self, on_trigger, wanted) -> None:
        if evdev is None:
            return
        threading.Thread(target=self._loop, args=(on_trigger, wanted), daemon=True, name="macro-evdev").start()

    def _keyboards(self) -> dict[str, "evdev.InputDevice"]:
        found = {}
        for path in evdev.list_devices():
            try:
                d = evdev.InputDevice(path)
            except OSError:
                continue
            keys = d.capabilities().get(e.EV_KEY, [])
            if d.name != UINPUT_NAME and any(k in keys for k in self.triggers):
                found[path] = d
            else:
                d.close()
        return found

    def _loop(self, on_trigger, wanted) -> None:
        devs: dict = {}
        last_scan = 0.0
        while not self._stop.is_set():
            if time.monotonic() - last_scan > 5:  # pick up receivers plugged in later
                for p, d in self._keyboards().items():
                    if p in devs:
                        d.close()
                    else:
                        devs[p] = d
                last_scan = time.monotonic()
                if not devs and not self.problem:
                    self.problem = "Macros cannot hear the mouse: no access to /dev/input. Install linux/70-glide.rules."
            if not devs:
                time.sleep(1)
                continue
            ready, _, _ = select.select(list(devs.values()), [], [], 1.0)
            for d in ready:
                try:
                    for ev in d.read():
                        if ev.type == e.EV_KEY and ev.value == 1 and ev.code in self.triggers:
                            trig = self.triggers[ev.code]
                            if wanted(trig):
                                on_trigger(trig)
                except OSError:  # unplugged
                    devs.pop(d.path, None)

    def stop(self) -> None:
        self._stop.set()
        if self._ui:
            self._ui.close()
