"""Software macros. A mouse button is mapped onboard to one of F13..F24; the platform input backend
catches that key (Windows: low-level keyboard hook; Linux: evdev) and the macro plays through the
backend's injector (Windows: SendInput; Linux: uinput).

Macro script: one function call per line, Python-like.
    press("Ctrl+C")     tap keys together
    text("hello")       type text
    wait(50)            pause, ms
    down("Shift")       hold a key
    up("Shift")         release it
    scroll(3)           wheel up 3 notches; scroll(-3) down
    move(100, 0)        move the mouse by counts (in games this turns)
    press("MouseRight") click a mouse button (MouseLeft/Right/Middle/Back/Forward)
    down("MouseLeft")   hold one
    repeat(3):          run the indented lines below 3 times
        press("Space")
    # comment
The first syntax (Ctrl+C, text: hello, wait 50, down Shift, up Shift) still works line by line, and so does
click("right", 2) (removed from the editor: it is press("MouseRight") twice).
"""
from __future__ import annotations

import ast
import io
import json
import os
import queue
import sys
import threading
import time
import tokenize
from pathlib import Path

if sys.platform == "win32":
    CONFIG_DIR = Path(os.environ.get("APPDATA", ".")) / "Glide"
else:
    CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "glide"
MACRO_FILE = CONFIG_DIR / "macros.json"

# F13..F24: HID usages 0x68..0x73 (what the mouse sends when a button is mapped to them)
TRIGGER_KEYS = [f"F{n}" for n in range(13, 25)]
TRIGGER_USAGE = {f"F{n}": 0x68 + n - 13 for n in range(13, 25)}

# Key names a script may use. Backends map these to their own codes.
KEY_NAMES = ({chr(c) for c in range(ord("A"), ord("Z") + 1)} | {str(d) for d in range(10)}
             | {f"F{n}" for n in range(1, 25)}
             | {"CTRL", "SHIFT", "ALT", "WIN", "ENTER", "ESC", "TAB", "SPACE", "BACKSPACE", "DELETE", "INSERT",
                "HOME", "END", "PAGEUP", "PAGEDOWN", "LEFT", "UP", "RIGHT", "DOWN", "PRINTSCREEN", "CAPSLOCK",
                "VOLUMEUP", "VOLUMEDOWN", "MUTE", "PLAYPAUSE", "NEXTTRACK", "PREVTRACK", "MINUS", "PLUS", "COMMA",
                "PERIOD"} | {"MOUSELEFT", "MOUSERIGHT", "MOUSEMIDDLE", "MOUSEBACK", "MOUSEFORWARD"})
ALIASES = {"CONTROL": "CTRL", "WINDOWS": "WIN", "SUPER": "WIN", "META": "WIN", "RETURN": "ENTER", "ESCAPE": "ESC",
           "DEL": "DELETE", "PGUP": "PAGEUP", "PGDN": "PAGEDOWN",
           "MOUSE1": "MOUSELEFT", "MOUSE2": "MOUSERIGHT", "MOUSE3": "MOUSEMIDDLE", "MOUSE4": "MOUSEBACK",
           "MOUSE5": "MOUSEFORWARD", "LMB": "MOUSELEFT", "RMB": "MOUSERIGHT", "MMB": "MOUSEMIDDLE"}
# click("right") in older scripts
CLICK_BUTTONS = {"left": "MOUSELEFT", "right": "MOUSERIGHT", "middle": "MOUSEMIDDLE", "back": "MOUSEBACK",
                 "forward": "MOUSEFORWARD"}

# how scripts spell keys (the editor suggests these; the recorder writes them)
KEY_DISPLAY = {"CTRL": "Ctrl", "SHIFT": "Shift", "ALT": "Alt", "WIN": "Win", "ENTER": "Enter", "ESC": "Esc", "TAB": "Tab",
               "SPACE": "Space", "BACKSPACE": "Backspace", "DELETE": "Delete", "INSERT": "Insert", "HOME": "Home",
               "END": "End", "PAGEUP": "PageUp", "PAGEDOWN": "PageDown", "LEFT": "Left", "UP": "Up", "RIGHT": "Right",
               "DOWN": "Down", "PRINTSCREEN": "PrintScreen", "CAPSLOCK": "CapsLock", "VOLUMEUP": "VolumeUp",
               "VOLUMEDOWN": "VolumeDown", "MUTE": "Mute", "PLAYPAUSE": "PlayPause", "NEXTTRACK": "NextTrack",
               "PREVTRACK": "PrevTrack", "MINUS": "Minus", "PLUS": "Plus", "COMMA": "Comma", "PERIOD": "Period",
               "MOUSELEFT": "MouseLeft", "MOUSERIGHT": "MouseRight", "MOUSEMIDDLE": "MouseMiddle", "MOUSEBACK": "MouseBack",
               "MOUSEFORWARD": "MouseForward"}


def display(key: str) -> str:
    """'CTRL' -> 'Ctrl', 'A' -> 'A'."""
    return KEY_DISPLAY.get(key, key)


def key_name(name: str) -> str:
    n = name.strip().upper().replace(" ", "")
    n = ALIASES.get(n, n)
    if n not in KEY_NAMES:
        raise ValueError(f"unknown key '{name}'")
    return n


# --- script -------------------------------------------------------------------
# name -> (snippet the editor inserts, example, one-line help). Order = order shown in the editor.
FUNCTIONS = {
    "press": ('press("")', 'press("Ctrl+C")', "tap keys together"),
    "text": ('text("")', 'text("hello")', "type text"),
    "wait": ("wait(50)", "wait(50)", "pause, in ms"),
    "down": ('down("")', 'down("Shift")', "hold a key down"),
    "up": ('up("")', 'up("Shift")', "release a held key"),
    "scroll": ("scroll(3)", "scroll(-3)", "wheel notches, + up / - down"),
    "move": ("move(100, 0)", "move(100, 0)", "move the mouse by x, y counts"),
    "repeat": ("repeat(3):", "repeat(3):", "run the indented lines below n times"),
}
MAX_REPEAT = 1000
MAX_MOVE = 20000


def _strip_comment(line: str) -> str:
    """The line without a trailing # comment ('#' inside a string is kept)."""
    try:
        for tok in tokenize.generate_tokens(io.StringIO(line).readline):
            if tok.type == tokenize.COMMENT:
                return line[:tok.start[1]].rstrip()
    except (tokenize.TokenError, IndentationError, SyntaxError):
        pass
    return line.rstrip()


def _call(code: str) -> tuple[str, list]:
    """'press("Ctrl+C")' -> ('press', ['Ctrl+C']). Only plain values are allowed as arguments."""
    try:
        node = ast.parse(code, mode="eval").body
    except SyntaxError:
        raise ValueError("not a valid call, e.g. press(\"Ctrl+C\")") from None
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.keywords:
        raise ValueError("expected a call like wait(50)")
    name = node.func.id
    if name not in FUNCTIONS and name != "click":
        raise ValueError(f"unknown function '{name}' (use {', '.join(FUNCTIONS)})")
    try:
        args = [ast.literal_eval(a) for a in node.args]
    except ValueError:
        raise ValueError(f"{name}(): arguments must be text in quotes or numbers") from None
    return name, args


def _one(name: str, args: list, want: type, what: str):
    if len(args) != 1 or not isinstance(args[0], want) or isinstance(args[0], bool):
        raise ValueError(f"{name}() takes {what}, e.g. {FUNCTIONS[name][1]}")
    return args[0]


def _step(name: str, args: list) -> tuple:
    if name == "press":
        if not args or not all(isinstance(a, str) for a in args):
            raise ValueError('press() takes keys in quotes, e.g. press("Ctrl+C")')
        keys = [key_name(k) for a in args for k in a.split("+") if k.strip()]
        if not keys:
            raise ValueError('press() needs a key, e.g. press("Enter")')
        return ("combo", keys)
    if name == "text":
        return ("text", _one(name, args, str, "text in quotes"))
    if name == "wait":
        ms = _one(name, args, (int, float), "a number of ms")
        if not 0 <= ms <= 60000:
            raise ValueError("wait() must be 0..60000 ms")
        return ("wait", int(ms))
    if name in ("down", "up"):
        return (name, key_name(_one(name, args, str, "one key in quotes")))
    if name == "click":
        if len(args) > 2 or (args and not isinstance(args[0], str)) or \
                (len(args) == 2 and (not isinstance(args[1], int) or isinstance(args[1], bool))):
            raise ValueError('click() takes a button and how many times, e.g. click("left", 2)')
        button = (args[0].strip().lower() if args else "") or "left"
        key = CLICK_BUTTONS.get(button) or key_name(button)
        if not key.startswith("MOUSE"):
            raise ValueError(f"click(): '{args[0]}' is not a mouse button (left, right, middle, back, forward)")
        times = args[1] if len(args) == 2 else 1
        if not 1 <= times <= 100:
            raise ValueError("click() times must be 1..100")
        tap = ("combo", [key])
        return tap if times == 1 else ("repeat", times, [tap])
    if name == "scroll":
        n = _one(name, args, int, "a whole number of notches")
        if not n or abs(n) > 100:
            raise ValueError("scroll() must be -100..100, not 0")
        return ("scroll", n)
    if name == "move":
        if len(args) != 2 or not all(isinstance(a, int) and not isinstance(a, bool) for a in args):
            raise ValueError("move() takes two whole numbers, e.g. move(100, 0)")
        if any(abs(a) > MAX_MOVE for a in args):
            raise ValueError(f"move() must be within ±{MAX_MOVE}")
        return ("move", args[0], args[1])
    n = _one(name, args, int, "a whole number")
    if not 1 <= n <= MAX_REPEAT:
        raise ValueError(f"repeat() must be 1..{MAX_REPEAT}")
    return ("repeat", n, [])


def _legacy(s: str) -> tuple:
    """A line in the first syntax: Ctrl+C / text: hello / wait 50 / down Shift / up Shift."""
    low = s.lower()
    if low.startswith("text:"):
        return ("text", s[5:].lstrip())
    if low.startswith("wait"):
        ms = int(s[4:].strip().removesuffix("ms"))
        if not 0 <= ms <= 60000:
            raise ValueError("wait must be 0..60000 ms")
        return ("wait", ms)
    if low.startswith("down "):
        return ("down", key_name(s[5:]))
    if low.startswith("up "):
        return ("up", key_name(s[3:]))
    return ("combo", [key_name(p) for p in s.split("+")])


def parse(script: str) -> list[tuple]:
    """Validate and compile a macro script. Raises ValueError with the line number.
    Steps: ("combo", keys), ("text", s), ("wait", ms), ("down", key), ("up", key), ("repeat", n, steps),
    ("scroll", notches), ("move", dx, dy)."""
    top: list = []
    stack = [(-1, top)]          # (indent of the block's lines, its step list); -1 = not known yet
    opened = False               # the previous line was repeat(...): the next must be indented more
    for no, raw in enumerate(script.expandtabs(4).splitlines(), 1):
        code = _strip_comment(raw)
        if not code.strip():
            continue
        indent = len(code) - len(code.lstrip())
        s = code.strip()
        try:
            if opened:
                if indent <= stack[-2][0]:
                    raise ValueError("indent the lines under repeat(...):")
                stack[-1] = (indent, stack[-1][1])
                opened = False
            else:
                while len(stack) > 1 and indent < stack[-1][0]:
                    stack.pop()
                if indent != max(stack[-1][0], 0):
                    raise ValueError("unexpected indent")
            if stack[-1][0] < 0:
                stack[-1] = (indent, stack[-1][1])
            block = s.endswith(":")
            if "(" in s:
                step = _step(*_call(s[:-1].rstrip() if block else s))
            elif block:
                raise ValueError("only repeat(n): opens a block")
            else:
                step = _legacy(s)
            opens = step[0] == "repeat" and not step[2]  # click("left", 2) is a repeat that is already filled
            if opens and not block:
                raise ValueError("repeat(n) needs a ':' at the end and indented lines below")
            if block and not opens:
                raise ValueError("only repeat(n): ends with ':'")
            stack[-1][1].append(step)
            if opens:
                stack.append((-1, step[2]))
                opened = True
        except ValueError as e:
            raise ValueError(f"line {no}: {e}") from None
    if opened:
        raise ValueError("repeat(...): needs indented lines below it")
    return top


def count_steps(steps: list) -> int:
    return sum(1 + (count_steps(s[2]) if s[0] == "repeat" else 0) for s in steps)


def play(steps: list[tuple], out=None) -> None:
    """Run compiled steps through an injector (default: this platform's)."""
    out = out or backend()
    held: list[str] = []

    def run(steps):
        for step in steps:
            op, arg = step[0], step[1]
            if op == "repeat":
                for _ in range(arg):
                    run(step[2])
            elif op == "text":
                out.text(arg)
            elif op == "wait":
                time.sleep(arg / 1000)
            elif op == "down":
                out.key(arg, up=False)
                held.append(arg)
            elif op == "up":
                out.key(arg, up=True)
                if arg in held:
                    held.remove(arg)
            elif op == "scroll":
                out.scroll(arg)
            elif op == "move":
                out.move(arg, step[2])
            elif op == "combo":
                for k in arg:
                    out.key(k, up=False)
                for k in reversed(arg):
                    out.key(k, up=True)
                time.sleep(0.01)

    try:
        run(steps)
    finally:
        for k in reversed(held):  # never leave a key stuck down
            out.key(k, up=True)


# --- storage ------------------------------------------------------------------
def load() -> dict[str, dict]:
    """{trigger key: {"name": str, "script": str}}"""
    try:
        return json.loads(MACRO_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(macros: dict[str, dict]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = MACRO_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(macros, indent=1), encoding="utf-8")
    tmp.replace(MACRO_FILE)


# --- backend ------------------------------------------------------------------
_backend = None


def backend():
    """This platform's input backend: .key(name, up), .text(str), .listen(on_trigger, wanted), .stop(), .problem"""
    global _backend
    if _backend is None:
        if sys.platform == "win32":
            from .platform.win_input import WinInput
            _backend = WinInput()
        else:
            from .platform.linux_input import LinuxInput
            _backend = LinuxInput()
    return _backend


class MacroEngine:
    """Listens for trigger keys and plays the matching macro on a player thread."""

    def __init__(self):
        self.compiled: dict[str, list] = {}
        self._q: queue.Queue = queue.Queue()
        self.reload()
        self.io = backend()
        self.hold = lambda: False   # True: a trigger is caught but not played (Glide's Buttons page identifies it)
        self.on_trigger = None      # called with each trigger caught (from the input thread)
        self.io.listen(self._caught, lambda trig: trig in self.compiled)
        threading.Thread(target=self._player, daemon=True, name="macro-player").start()

    @property
    def problem(self) -> str:
        """Why macros cannot work right now (e.g. missing Linux permissions), or ''."""
        return self.io.problem

    def _caught(self, trig: str) -> None:
        if self.on_trigger:
            self.on_trigger(trig)
        if not self.hold():
            self._q.put(trig)

    def reload(self) -> None:
        compiled = {}
        for key, m in load().items():
            try:
                compiled[key] = parse(m.get("script", ""))
            except ValueError:
                pass
        self.compiled = compiled

    def _player(self):
        while True:
            trig = self._q.get()
            steps = self.compiled.get(trig)
            if steps:
                try:
                    play(steps, self.io)
                except Exception:  # noqa: BLE001 - a bad macro must not kill the player
                    pass

    def stop(self):
        self.io.stop()
