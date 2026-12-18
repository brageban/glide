"""Turn recorded input events into a macro script that reads like one written by hand.

Events (from platform.win_record), times in seconds:
    (t, "key", NAME, down) / (t, "button", MOUSEX, down) / (t, "wheel", notches) / (t, "move", dx, dy)

Tidying, in order:
    a quick down+up                 -> press("A") / click("right")
    held modifiers around one press -> press("Ctrl+Shift+T")
    quick clicks of one button      -> click("left", 2)
    wheel ticks in a row            -> scroll(5)
    movement                        -> move(dx, dy) per MOVE_CHUNK s (or one move between other steps, no timing)
    the gaps between steps          -> wait(ms), rounded to 10 ms (if timing)
"""
from __future__ import annotations

from . import macros

TAP = 0.3           # s: a down+up quicker than this is one press; longer stays down / wait / up
MULTI_CLICK = 0.4   # s: clicks closer than this join into click(button, n)
WHEEL_GAP = 0.3     # s: wheel ticks closer than this join into one scroll()
MOVE_CHUNK = 0.03   # s: movement is replayed in steps this long
MIN_WAIT = 10       # ms: shorter gaps are dropped
MODIFIERS = ("CTRL", "SHIFT", "ALT", "WIN")


def _steps(events: list[tuple], moves: bool, timing: bool) -> list[list]:
    """Events -> steps [t_start, t_end, op, *args], op one of down / up / tap / wheel / move."""
    out: list[list] = []
    for t, kind, *a in events:
        if kind in ("key", "button"):
            out.append([t, t, "down" if a[1] else "up", a[0]])
        elif kind == "wheel":
            last = out[-1] if out else None
            if last and last[2] == "wheel" and (last[3] > 0) == (a[0] > 0) and t - last[1] < WHEEL_GAP:
                last[1], last[3] = t, last[3] + a[0]
            else:
                out.append([t, t, "wheel", a[0]])
        elif kind == "move" and moves:
            last = out[-1] if out else None
            if last and last[2] == "move" and (not timing or t - last[0] < MOVE_CHUNK):
                last[1], last[3], last[4] = t, last[3] + a[0], last[4] + a[1]
            else:
                out.append([t, t, "move", a[0], a[1]])
    return [s for s in out if s[2] != "move" or s[3] or s[4]]


def _drop_unpaired(steps: list[list]) -> list[list]:
    """Remove a down never released (recording stopped first) and an up never pressed."""
    held: dict[str, int] = {}
    keep = [True] * len(steps)
    for i, s in enumerate(steps):
        if s[2] == "down":
            held[s[3]] = i
        elif s[2] == "up":
            if s[3] in held:
                del held[s[3]]
            else:
                keep[i] = False
    for i in held.values():
        keep[i] = False
    return [s for s, k in zip(steps, keep) if k]


def _taps(steps: list[list]) -> list[list]:
    """down X, up X back to back and quick -> tap [X]."""
    out: list[list] = []
    for s in steps:
        last = out[-1] if out else None
        if s[2] == "up" and last and last[2] == "down" and last[3] == s[3] and s[0] - last[0] < TAP:
            out[-1] = [last[0], s[1], "tap", [s[3]], 1]
        else:
            out.append(s)
    return out


def _combos(steps: list[list]) -> list[list]:
    """down Ctrl, down Shift, tap T, up Shift, up Ctrl -> tap [Ctrl, Shift, T]."""
    out: list[list] = []
    i = 0
    while i < len(steps):
        j = i
        mods = []
        while j < len(steps) and steps[j][2] == "down" and steps[j][3] in MODIFIERS:
            mods.append(steps[j][3])
            j += 1
        if mods and j < len(steps) and steps[j][2] == "tap":
            k = j + 1
            ups = []
            while k < len(steps) and steps[k][2] == "up" and steps[k][3] in mods and len(ups) < len(mods):
                ups.append(steps[k][3])
                k += 1
            if sorted(ups) == sorted(mods):
                out.append([steps[i][0], steps[k - 1][1], "tap", mods + steps[j][3], 1])
                i = k
                continue
        out.append(steps[i])
        i += 1
    return out


def _multi_clicks(steps: list[list]) -> list[list]:
    out: list[list] = []
    for s in steps:
        last = out[-1] if out else None
        if (s[2] == "tap" and last and last[2] == "tap" and s[3] == last[3] and len(s[3]) == 1
                and s[3][0].startswith("MOUSE") and s[0] - last[1] < MULTI_CLICK):
            last[1], last[4] = s[1], last[4] + 1
        else:
            out.append(s)
    return out


def _line(s: list) -> str:
    op = s[2]
    if op == "tap":
        keys = s[3]
        if len(keys) == 1 and keys[0].startswith("MOUSE"):
            button = keys[0][5:].lower()
            if s[4] > 1:
                return f'click("{button}", {s[4]})'
            return "click()" if button == "left" else f'click("{button}")'
        return f'press("{"+".join(macros.display(k) for k in keys)}")'
    if op in ("down", "up"):
        return f'{op}("{macros.display(s[3])}")'
    if op == "wheel":
        return f"scroll({s[3]})"
    return f"move({s[3]}, {s[4]})"


def to_script(events: list[tuple], timing: bool = True, moves: bool = True, trim_moves: bool = False) -> str:
    """The script for these events. trim_moves: drop movement after the last other step (the way to the Stop button)."""
    steps = _multi_clicks(_combos(_taps(_drop_unpaired(_steps(events, moves, timing)))))
    if trim_moves:
        while steps and steps[-1][2] == "move":
            steps.pop()
    lines: list[str] = []
    for i, s in enumerate(steps):
        if i and timing:
            ms = round((s[0] - steps[i - 1][1]) * 100) * 10
            while ms >= MIN_WAIT:
                lines.append(f"wait({min(ms, 60000)})")
                ms -= 60000
        lines.append(_line(s))
    return "\n".join(lines)
