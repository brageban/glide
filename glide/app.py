"""Glide: a small, fast mouse configurator (replaces G HUB for Logitech mice). DPI, polling rate, buttons, lighting and macros."""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from dataclasses import astuple
from pathlib import Path

from PySide6.QtCore import QEvent, QMetaObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPainterPath, QPixmap, QTextCursor
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFrame,
                               QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QPlainTextEdit, QPushButton, QRadioButton, QScrollArea, QSlider, QSpinBox,
                               QStackedWidget, QSystemTrayIcon, QMenu, QVBoxLayout, QWidget)

from . import aim, macros, recorder
from .macro_editor import FunctionBar, MacroEdit
from .sidebar import ICON_FONT, ICONS, Row, Sidebar
from .platform import devices as sysdevices, system
from .platform.rawcount import AVAILABLE as RAW_OK, HOTKEYS, RawCounter

if RAW_OK:
    from .platform.win_buttons import ButtonWatcher, glide_in_front
    from .platform.win_record import RawRecorder
from .logitech.onboard import NEW_LAYOUT, Button, parse_key_combo, key_label
from .worker import State, start_worker

APP = "Glide"

STYLE = """
* { font-family: 'Segoe UI'; font-size: 10pt; color: #e6e6e6; }
QMainWindow, QWidget#root { background: #1b1c1f; }
QListWidget#nav { background: #141518; border: none; border-radius: 0; padding: 8px 0 0 0; }
QListWidget#nav::item, QListWidget#nav::item:selected, QListWidget#nav::item:hover { background: transparent; }
QFrame#card { background: #232429; border-radius: 10px; }
QFrame#banner { background: #20253a; border: 1px solid #2b3d6e; border-radius: 10px; }
QLabel#bannerName { font-size: 14pt; font-weight: 600; }
QLabel#h1 { font-size: 15pt; font-weight: 600; }
QLabel#h2 { font-size: 11pt; font-weight: 600; }
QLabel#muted { color: #9a9ca3; }
QPushButton { background: #2c2e34; border: 1px solid #3a3d44; border-radius: 6px; padding: 6px 14px; }
QPushButton:hover { background: #34373e; }
QPushButton#primary { background: #2b5cff; border: none; color: white; font-weight: 600; }
QPushButton#record { color: #ff8a8a; }
QPushButton#record[on="true"] { background: #5a1f24; border-color: #a33a42; color: white; }
QPushButton#chip { background: #1e2a4a; border: 1px solid #2b3d6e; color: #9db8ff; padding: 3px 10px;
    border-radius: 11px; font-family: Consolas; }
QPushButton#chip:hover { background: #2b3d6e; color: white; }
QPushButton#chip:disabled { background: #1e1f23; border-color: #2c2e34; color: #6d7078; }
QPushButton#primary:disabled { background: #2c2e34; color: #6d7078; }
QSpinBox, QDoubleSpinBox, QComboBox, QLineEdit, QPlainTextEdit { background: #17181b; border: 1px solid #3a3d44; border-radius: 6px;
    padding: 4px 6px; selection-background-color: #2b5cff; }
QSpinBox:disabled, QDoubleSpinBox:disabled { color: #6d7078; background: #1e1f23; }
QComboBox QAbstractItemView { background: #17181b; selection-background-color: #2b5cff; }
QListWidget { background: #17181b; border: 1px solid #3a3d44; border-radius: 6px; padding: 4px; outline: none; }
QListWidget::item { padding: 5px 6px; border-radius: 4px; }
QListWidget::item:selected { background: #2b5cff; color: white; }
QListWidget::item:hover:!selected { background: #24262b; }
QSlider::groove:horizontal { height: 4px; background: #3a3d44; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #2b5cff; border-radius: 2px; }
QSlider::handle:horizontal { background: white; width: 14px; margin: -6px 0; border-radius: 7px; }
QStatusBar { background: #141518; color: #9a9ca3; }
QScrollArea#page, QWidget#pageBody { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #3a3d44; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #4a4d55; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical, QScrollBar::add-page:vertical,
    QScrollBar::sub-page:vertical { background: none; height: 0; }
QRadioButton::indicator, QCheckBox::indicator { width: 14px; height: 14px; border: 2px solid #5a5d66; background: #17181b; }
QRadioButton::indicator { border-radius: 9px; }
QCheckBox::indicator { border-radius: 4px; }
QRadioButton::indicator:checked, QCheckBox::indicator:checked { background: #2b5cff; border-color: #2b5cff; }
QListWidget { outline: none; }
"""

MOUSE_ACTIONS = [  # (label, factory)
    ("Left click", lambda: Button.mouse(1)), ("Right click", lambda: Button.mouse(2)),
    ("Middle click", lambda: Button.mouse(4)), ("Back", lambda: Button.mouse(8)),
    ("Forward", lambda: Button.mouse(16)),
]
FUNCTION_ACTIONS = [
    ("Cycle DPI", lambda: Button.special(0x05)), ("Next DPI", lambda: Button.special(0x03)),
    ("Previous DPI", lambda: Button.special(0x04)), ("DPI shift (hold)", lambda: Button.special(0x07)),
    ("Volume up", lambda: Button.consumer(0xE9)), ("Volume down", lambda: Button.consumer(0xEA)),
    ("Mute", lambda: Button.consumer(0xE2)), ("Play/Pause", lambda: Button.consumer(0xCD)),
    ("Next track", lambda: Button.consumer(0xB5)), ("Previous track", lambda: Button.consumer(0xB6)),
]
FACTORIES = dict(MOUSE_ACTIONS + FUNCTION_ACTIONS)
CATEGORIES = ["Button", "Function", "Key combo", "Macro", "Nothing"]  # Nothing: the button is disabled


def card(*widgets_or_layouts) -> QFrame:
    f = QFrame(objectName="card")
    v = QVBoxLayout(f)
    v.setContentsMargins(18, 16, 18, 16)
    v.setSpacing(10)
    for w in widgets_or_layouts:
        (v.addLayout if hasattr(w, "addWidget") and not isinstance(w, QWidget) else v.addWidget)(w)
    return f


def label(text: str, obj: str = "") -> QLabel:
    l = QLabel(text)
    if obj:
        l.setObjectName(obj)
    l.setWordWrap(True)
    return l


ICON_FILE = Path(__file__).with_name("icon.png")  # also bundled by windows/build.ps1


def app_icon() -> QIcon:
    if ICON_FILE.exists():
        return QIcon(str(ICON_FILE))
    pm = QPixmap(64, 64)  # fallback if the file is missing: the same mouse shape, drawn
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#2b5cff"))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(14, 4, 36, 56, 18, 18)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(30, 12, 4, 12, 2, 2)
    p.end()
    return QIcon(pm)


# --- pages --------------------------------------------------------------------------
class DpiPage(QWidget):
    changed = Signal()
    try_dpi = Signal(int)
    use_stage = Signal(int)   # formats 7/8: switch the mouse to this stage now

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(14)
        v.addWidget(label("Sensitivity", "h1"))
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.group = QButtonGroup(self)
        self.spins: list[QSpinBox] = []
        self.sliders: list[QSlider] = []
        self.def_head = label("Default", "muted")
        self.grid.addWidget(self.def_head, 0, 0)
        self.grid.addWidget(label("Stage", "muted"), 0, 1)
        self.grid.addWidget(label("DPI", "muted"), 0, 2)
        for i in range(5):
            r = QRadioButton()
            self.group.addButton(r, i)
            sp = QSpinBox(minimumWidth=90, buttonSymbols=QSpinBox.NoButtons, keyboardTracking=False)
            sl = QSlider(Qt.Horizontal)
            sp.valueChanged.connect(lambda val, s=sl: (s.blockSignals(True), s.setValue(val), s.blockSignals(False)))
            sl.valueChanged.connect(lambda val, s=sp: s.setValue(self._snap(val)))
            sp.valueChanged.connect(lambda _v, i=i: self._edited(i))
            self.grid.addWidget(r, i + 1, 0, Qt.AlignCenter)
            self.grid.addWidget(QLabel(f"{i + 1}"), i + 1, 1)
            self.grid.addWidget(sp, i + 1, 2)
            self.grid.addWidget(sl, i + 1, 3)
            self.spins.append(sp)
            self.sliders.append(sl)
        self.group.idToggled.connect(lambda i, on: on and self._picked(i))
        self.grid.setColumnStretch(3, 1)
        self.live = label("", "muted")
        self.about = label("", "muted")
        v.addWidget(card(label("DPI stages", "h2"), self.about, self.grid, self.live))

        row = QHBoxLayout()
        self.shift = QComboBox()
        self.shift.addItems([f"Stage {i + 1}" for i in range(5)])
        self.rate = QComboBox()
        self.shift.currentIndexChanged.connect(self.changed)
        self.rate.currentIndexChanged.connect(self.changed)
        row.addWidget(QLabel("DPI shift (hold) uses"))
        row.addWidget(self.shift)
        row.addSpacing(30)
        row.addWidget(QLabel("Polling rate"))
        row.addWidget(self.rate)
        row.addStretch()
        self.more_note = label("", "muted")
        self.more = card(label("More", "h2"), self.more_note, row)
        v.addWidget(self.more)
        v.addStretch()
        self.step = 50
        self._loading = False
        self._live_ok = False
        self._fixed = False          # formats 7/8: the radios pick the stage in use, not the stored default
        self._default_index = 0      # stored default stage, kept as is on those formats

    def _picked(self, i: int):
        if self._loading:
            return
        if self._fixed:
            self.use_stage.emit(i)
            self.live.setText(f"Switching to stage {i + 1}…")
        else:
            self._edited(i)

    def stage_switched(self, dpi: int):
        self.live.setText(f"Mouse now at {dpi} DPI (stage {self.group.checkedId() + 1}). "
                          "Stage values apply when you Save to mouse.")

    def _snap(self, val: int) -> int:
        return round(val / self.step) * self.step

    def _edited(self, i: int):
        if self._loading:
            return
        self.changed.emit()
        d = self.group.checkedId()
        if d >= 0 and self._live_ok:
            self.try_dpi.emit(self.spins[d].value())
            self.live.setText(f"Mouse now at {self.spins[d].value()} DPI (stage {d + 1}).")
        elif not self._live_ok:
            self.live.setText("Changed here only: Save to mouse to apply.")

    def show_current(self, s: State):
        """Line under the stages: what the mouse is at now, and how edits reach it."""
        if s.live_dpi:
            self.live.setText(f"Mouse now at {s.current_dpi} DPI.")
        elif s.current_dpi:
            self.live.setText(f"Mouse now at {s.current_dpi} DPI. Changes apply when you Save to mouse.")
        else:
            self.live.setText("No live DPI on this mouse: Save to mouse to apply.")

    def load(self, s: State):
        self._loading = True
        lo, hi, self.step = s.dpi_range
        for sp, sl in zip(self.spins, self.sliders):
            sp.setRange(lo, hi)
            sp.setSingleStep(self.step)
            sl.setRange(lo, hi)
            sl.setSingleStep(self.step)
            sl.setPageStep(self.step * 8)
        p = s.profile
        for i in range(5):
            self.spins[i].setValue(p.dpis[i] if p.dpis[i] else lo)
        self._live_ok = bool(s.live_dpi)
        # Profile formats 7/8 (PRO X 2, PRO X2): which byte picks the starting stage is not known, but the mouse can
        # be switched to a stage (onboard profiles fn 0x0C): the radios show and pick the stage in use.
        fixed = p.fmt in NEW_LAYOUT
        self._fixed = fixed
        self._default_index = p.dpi_default_index
        self.def_head.setText("In use" if fixed else "Default")
        if fixed:
            use = s.stage if 0 <= s.stage < 5 else next((i for i in range(5) if p.dpis[i] == s.current_dpi), -1)
            self.group.setExclusive(False)
            for b in self.group.buttons():
                b.setChecked(False)
            self.group.setExclusive(True)
            if use >= 0:
                self.group.button(use).setChecked(True)
        else:
            self.group.button(min(p.dpi_default_index, 4)).setChecked(True)
        self.about.setText(
            "Pick the stage the mouse uses: it switches at once. Stage values are stored in the mouse and apply when "
            "you Save to mouse. Which stage it starts on after switching off is not set by Glide yet."
            if fixed else
            "The DPI button cycles through these. Changes apply to the mouse as you edit; Save to mouse keeps them "
            "after power-off." if s.live_dpi else
            "The DPI button cycles through these. Save to mouse to apply and keep them.")
        self.more.setEnabled(not fixed)
        self.more_note.setText("Not readable on this mouse yet: left as they are." if fixed else "")
        self.more_note.setVisible(fixed)
        self.shift.setCurrentIndex(min(p.dpi_shift_index, 4))
        self.rate.clear()
        for ms in s.report_rates or [1, 2, 4, 8]:
            self.rate.addItem(f"{1000 // ms} Hz", ms)
        self.rate.setCurrentIndex(max(0, self.rate.findData(p.report_rate_ms)))
        self.show_current(s)
        self._loading = False

    def values(self) -> dict:
        default = self._default_index if self._fixed else max(0, self.group.checkedId())
        return {"dpis": [sp.value() for sp in self.spins], "dpi_default_index": default,
                "dpi_shift_index": self.shift.currentIndex(), "report_rate_ms": self.rate.currentData() or 1}


class MouseDiagram(QWidget):
    """Top view of a 5-button mouse: left, right, wheel, side back, side front (the order of the stored buttons).
    Press a physical button over it: the number of the stored button that sends that mouse button lights up."""
    pressed = Signal(int)  # lit button index, -1 when cleared
    QT_MASK = {Qt.LeftButton: 1, Qt.RightButton: 2, Qt.MiddleButton: 4, Qt.BackButton: 8, Qt.ForwardButton: 16}
    BODY = QRectF(44, 14, 112, 236)
    # by button index; the front of the mouse is at the top, so side back (4) sits below side front (5)
    REGIONS = [QRectF(44, 14, 56, 100), QRectF(100, 14, 56, 100), QRectF(92, 36, 16, 40),
               QRectF(28, 174, 16, 40), QRectF(28, 128, 16, 40)]
    SIDE = (3, 4)

    def __init__(self):
        super().__init__()
        self.setFixedSize(190, 264)
        self.masks: list[int] = []
        self.lit: set[int] = set()
        self._timer = QTimer(self, singleShot=True, interval=900)
        self._timer.timeout.connect(lambda: self._light(-1))

    def set_buttons(self, buttons: list[Button]):
        """Mouse-button mask each stored button sends today (0: it does something else)."""
        self.masks = [int.from_bytes(b.raw[2:4], "big") if b.kind() == "mouse" else 0 for b in buttons]
        self.setVisible(len(buttons) == 5)

    def _light(self, i: int):
        self.lit = {i} if i >= 0 else set()
        self.pressed.emit(i)
        self.update()

    def light(self, hits: list[int]):
        """Light these stored buttons for a moment."""
        self.lit = set(hits)
        self.update()
        self._timer.start()

    def mousePressEvent(self, e):
        if RAW_OK:
            return  # the Buttons page sees every press of the mouse itself (any button, any action)
        mask = self.QT_MASK.get(e.button(), 0)
        i = self.masks.index(mask) if mask and mask in self.masks else -1
        self._light(i)
        self._timer.start()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        body = QPainterPath()
        body.addRoundedRect(self.BODY, 50, 50)
        p.setPen(QColor("#3a3d44"))
        p.setBrush(QColor("#2c2e34"))
        p.drawPath(body)
        for i, r in enumerate(self.REGIONS):
            shape = QPainterPath()
            if i in self.SIDE:
                shape.addRoundedRect(r, 4, 4)
            elif i == 2:
                shape.addRoundedRect(r, 8, 8)
            else:
                shape.addRect(r)
                shape = shape.intersected(body)
            p.setPen(QColor("#3a3d44"))
            p.setBrush(QColor("#2b5cff") if i in self.lit else QColor("#3a3d44") if i in self.SIDE + (2,) else QColor("#34373e"))
            p.drawPath(shape)
            p.setPen(QColor("white"))
            p.drawText(r, Qt.AlignCenter, str(i + 1))
        p.setPen(QColor("#9a9ca3"))
        p.drawText(QRectF(0, 244, 190, 20), Qt.AlignCenter,
                   "Press a button on the mouse" if RAW_OK else "Press a mouse button here")


class ButtonsPage(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(14)
        v.addWidget(label("Buttons", "h1"))
        self.grid = QGridLayout()
        self.grid.setHorizontalSpacing(14)
        self.grid.setColumnStretch(2, 1)
        self.rows: list[tuple] = []
        self.diagram = MouseDiagram()
        self.diagram.pressed.connect(self._flash)
        body = QHBoxLayout()
        body.addLayout(self.grid, 1)
        body.addWidget(self.diagram, 0, Qt.AlignTop)
        hint = ("Press a button on the mouse: its row lights up. Here its macro or key combo does nothing. "
                "DPI buttons and buttons set to Nothing send nothing the PC can see." if RAW_OK else "")
        v.addWidget(card(label("Stored in the mouse", "h2"),
                         label("Key combos and media keys work on any PC. Macros (several steps, text, delays) "
                               "need this app running in the tray.", "muted"),
                         *([label(hint, "muted")] if hint else []),
                         body))
        v.addStretch()
        self._macros: dict = {}
        self.live: list[Button] = []   # what each button sends now (saved in the mouse), to find a pressed one
        self._unlight = QTimer(self, singleShot=True, interval=900, timeout=lambda: self._flash(-1))

    def load(self, s: State):
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.rows = []
        self.live = list(s.profile.buttons)
        for i, (name, btn) in enumerate(zip(s.button_names, s.profile.buttons)):
            cat = QComboBox()
            cat.addItems(CATEGORIES)
            mouse = QComboBox()
            mouse.addItems([a[0] for a in MOUSE_ACTIONS])
            func = QComboBox()
            func.addItems([a[0] for a in FUNCTION_ACTIONS])
            key = QLineEdit(placeholderText="e.g. Ctrl+Shift+S (empty: does nothing)")
            mc = QComboBox()
            self.grid.addWidget(QLabel(f"{i + 1}. {name}", styleSheet="padding: 2px 8px;"), i, 0)
            self.grid.addWidget(cat, i, 1)
            for w in (mouse, func, key, mc):
                self.grid.addWidget(w, i, 2)
            self.rows.append((cat, mouse, func, key, mc, btn))
            self._select(i, btn)
            cat.currentIndexChanged.connect(lambda _x, i=i: self._kind_changed(i))
            for c in (mouse, func, mc):
                c.currentIndexChanged.connect(self.changed)
            key.textEdited.connect(self.changed)
        self.diagram.set_buttons(list(s.profile.buttons))
        self.set_macros(self._macros)
        for row in self.rows:
            btn, mc = row[5], row[4]
            if btn.kind() == "key" and btn.raw[3] in macros.TRIGGER_USAGE.values():
                trig = next(k for k, u in macros.TRIGGER_USAGE.items() if u == btn.raw[3])
                mc.setCurrentIndex(max(0, mc.findData(trig)))

    def _flash(self, lit):
        """Highlight row(s) lit (an index, a list of them, or -1 for none)."""
        lit = set(lit) if isinstance(lit, (list, set, tuple)) else {lit}
        for i in range(len(self.rows)):
            item = self.grid.itemAtPosition(i, 0)
            if item and item.widget():
                item.widget().setStyleSheet("background: #2b5cff; color: white; font-weight: 600; border-radius: 6px; "
                                            "padding: 2px 8px;" if i in lit else "padding: 2px 8px;")

    def light(self, kind: str, value: int):
        """A button of the mouse was pressed: light every row whose saved action sends this."""
        def sends(b: Button) -> bool:
            if kind == "mouse":
                return b.kind() == "mouse" and int.from_bytes(b.raw[2:4], "big") == value
            if kind == "key":
                return b.kind() == "key" and b.raw[3] == value
            return b.kind() == "consumer" and int.from_bytes(b.raw[2:4], "big") == value
        hits = [i for i, b in enumerate(self.live) if sends(b)]
        if not hits:
            return
        self._flash(hits)
        self._unlight.start()
        if self.diagram.isVisible():
            self.diagram.light(hits)

    def set_macros(self, m: dict):
        self._macros = m
        for row in self.rows:
            mc = row[4]
            cur = mc.currentData()
            mc.blockSignals(True)
            mc.clear()
            for key in macros.TRIGGER_KEYS:
                if key in m:
                    mc.addItem(m[key].get("name") or key, key)
            mc.setCurrentIndex(max(0, mc.findData(cur)))
            mc.blockSignals(False)

    def _select(self, i: int, btn: Button):
        cat, mouse, func, key, _mc, _ = self.rows[i]
        desc = btn.describe()
        if btn.kind() == "disabled":
            cat.setCurrentText("Nothing")
        elif btn.kind() == "key" and btn.raw[3] in macros.TRIGGER_USAGE.values() and btn.raw[2] == 0:
            cat.setCurrentText("Macro")
        elif btn.kind() == "key":
            cat.setCurrentText("Key combo")
            key.setText(key_label(btn.raw[3], btn.raw[2]))
        elif mouse.findText(desc) >= 0:
            cat.setCurrentText("Button")
            mouse.setCurrentText(desc)
        else:
            cat.setCurrentText("Function")
            if btn.kind() == "special" and btn.raw[1] == 0x07:
                desc = "DPI shift (hold)"
            if func.findText(desc) < 0:
                func.addItem(f"(keep: {desc})")
                desc = f"(keep: {desc})"
            func.setCurrentText(desc)
        self._show(i)

    def _show(self, i: int):
        cat, mouse, func, key, mc, _ = self.rows[i]
        t = cat.currentText()
        for w, c in ((mouse, "Button"), (func, "Function"), (key, "Key combo"), (mc, "Macro")):
            w.setVisible(t == c)

    def _kind_changed(self, i: int):
        self._show(i)
        self.changed.emit()

    def values(self) -> list[Button]:
        """Raises ValueError with a readable message."""
        out = []
        for i, (cat, mouse, func, key, mc, orig) in enumerate(self.rows):
            name = self.grid.itemAtPosition(i, 0).widget().text()
            t = cat.currentText()
            if t == "Button":
                out.append(FACTORIES[mouse.currentText()]())
            elif t == "Function":
                f = func.currentText()
                out.append(orig if f.startswith("(keep") else FACTORIES[f]())
            elif t == "Nothing" or (t == "Key combo" and not key.text().strip()):
                out.append(Button.disabled())  # an empty key combo does nothing too
            elif t == "Key combo":
                try:
                    usage, mods = parse_key_combo(key.text())
                except ValueError as e:
                    raise ValueError(f"{name}: {e}") from None
                out.append(Button.key(usage, mods))
            else:
                trig = mc.currentData()
                if not trig:
                    raise ValueError(f"{name}: make a macro on the Macros page first")
                out.append(Button.key(macros.TRIGGER_USAGE[trig]))
        if not any(b.raw == Button.mouse(1).raw for b in out):
            raise ValueError("No button is set to Left click. Keep one, or you cannot click.")
        return out


class LightingPage(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(14)
        v.addWidget(label("Lighting", "h1"))
        self.warn = QFrame(objectName="card")
        self.warn.setStyleSheet("QFrame#card { background: #3a2a12; }")
        wl = QHBoxLayout(self.warn)
        wl.addWidget(label("Windows Dynamic Lighting is on. It drives the mouse LEDs itself (your accent colour) "
                           "and overrides the colour stored here. Turn it off for this mouse, then reconnect it."), 1)
        open_btn = QPushButton("Open Dynamic Lighting settings")
        open_btn.clicked.connect(system.open_lighting_settings)
        wl.addWidget(open_btn)
        v.addWidget(self.warn)
        self.box = QVBoxLayout()
        v.addWidget(card(label("Colour", "h2"), label("A fixed colour per zone, stored in the mouse.", "muted"),
                         self.box))
        v.addStretch()
        self.warn.setVisible(system.dynamic_lighting_on())
        self.zones: list[tuple[QPushButton, QCheckBox, list]] = []

    def showEvent(self, e):
        self.warn.setVisible(system.dynamic_lighting_on())
        super().showEvent(e)

    def load(self, s: State):
        while self.box.count():
            item = self.box.takeAt(0)
            if item.layout():
                while item.layout().count():
                    w = item.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()
        self.zones = []
        names = ["Main", "Logo"]
        for z in range(s.zones):
            rgb = s.profile.led_rgb(z)
            colour = list(rgb or (43, 92, 255))
            b = QPushButton(fixedSize=QSize(70, 28))
            off = QCheckBox("Off")
            off.setChecked(s.profile.led(z)[0] == 0)
            row = QHBoxLayout()
            row.addWidget(QLabel(names[z] if z < 2 else f"Zone {z + 1}"), 0)
            row.addWidget(b)
            row.addWidget(off)
            if rgb is None and s.profile.led(z)[0] not in (0, 1):
                row.addWidget(label("now an animated effect; picking a colour replaces it", "muted"))
            row.addStretch()
            self.box.addLayout(row)
            self.zones.append((b, off, colour))
            self._paint(z)
            b.clicked.connect(lambda _c=False, z=z: self._pick(z))
            off.toggled.connect(self.changed)
        self._touched = set()

    def _paint(self, z: int):
        b, _off, c = self.zones[z]
        b.setStyleSheet(f"background: rgb({c[0]},{c[1]},{c[2]}); border-radius: 6px;")

    def _pick(self, z: int):
        b, off, c = self.zones[z]
        col = QColorDialog.getColor(QColor(*c), self, "Zone colour")
        if col.isValid():
            c[:] = [col.red(), col.green(), col.blue()]
            off.setChecked(False)
            self._paint(z)
            self._touched.add(z)
            self.changed.emit()

    def values(self) -> dict[int, tuple | None]:
        out = {}
        for z, (_b, off, c) in enumerate(self.zones):
            if off.isChecked():
                out[z] = None
            elif z in self._touched:
                out[z] = tuple(c)
        return out


class AimPage(QWidget):
    """True in-game sensitivity: cm/360 from game, sensitivity and DPI, and a measured 360 to check it."""

    def __init__(self):
        super().__init__()
        self.settings = aim.load()
        self._mouse_dpi = 0
        self._loading = True
        v = QVBoxLayout(self)
        v.setSpacing(14)
        v.addWidget(label("Aim", "h1"))

        # --- setup -------------------------------------------------------------------
        self.game = QComboBox()
        self.game.addItems([g.name for g in aim.GAMES] + [aim.CUSTOM])
        self.sens = QDoubleSpinBox(decimals=4, minimum=0.0001, maximum=10000, singleStep=0.1, keyboardTracking=False)
        self.dpi = QSpinBox(minimum=50, maximum=50000, singleStep=50, keyboardTracking=False)
        self.dpi_note = label("", "muted")
        self.yaw = QDoubleSpinBox(decimals=6, minimum=0.000001, maximum=100, singleStep=0.001, keyboardTracking=False)
        self.yaw_note = label("", "muted")
        for w in (self.sens, self.dpi, self.yaw):
            w.setButtonSymbols(QSpinBox.NoButtons)
            w.setFixedWidth(110)
        self.game.setFixedWidth(330)
        self.sens_note = label("In-game value", "muted")
        g = QGridLayout()
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(8)
        rows = [("Game", self.game, None), ("Sensitivity", self.sens, self.sens_note),
                ("Mouse DPI", self.dpi, self.dpi_note), ("Yaw", self.yaw, self.yaw_note)]
        for r, (name, w, note) in enumerate(rows):
            name_label = QLabel(name)
            g.addWidget(name_label, r, 0)
            if w is self.game:
                g.addWidget(w, r, 1, 1, 2)
            else:
                g.addWidget(w, r, 1)
            if note:
                g.addWidget(note, r, 2)
        g.setColumnStretch(2, 1)

        # --- result ------------------------------------------------------------------
        self.big = QLabel(objectName="h1")
        self.details = label("", "muted")
        v.addWidget(card(label("True sensitivity", "h2"), self.big, self.details))
        v.addWidget(card(label("Your setup", "h2"), g))

        # --- measure -----------------------------------------------------------------
        self.turns = QSpinBox(minimum=1, maximum=20, value=3)
        self.turns.setButtonSymbols(QSpinBox.NoButtons)
        self.turns.setFixedWidth(60)
        self.hotkey_name = "F9"
        self.arm_btn = QPushButton("Start measuring", objectName="primary")
        self.arm_btn.clicked.connect(self._arm_clicked)
        self.measure_status = label("", "muted")
        self.measure_result = label("")
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("Full turns"))
        mrow.addWidget(self.turns)
        mrow.addSpacing(20)
        mrow.addWidget(self.arm_btn)
        mrow.addStretch()
        how = "In the game: crosshair on an edge, press F9, turn right the full turns, press F9 back on the edge."
        self.measure_card = card(label("Measure a 360 in the game", "h2"), label(how, "muted"), mrow,
                                 self.measure_status, self.measure_result)
        v.addWidget(self.measure_card)
        v.addStretch()

        self.counter = RawCounter() if RAW_OK else None
        if self.counter:
            self.counter.hotkey.connect(self._hotkey)
        else:
            self.arm_btn.setEnabled(False)
            self.measure_status.setText("Measuring needs Windows.")
        self._tick = QTimer(self, interval=100)
        self._tick.timeout.connect(self._show_count)

        self.dpi.setValue(int(self.settings.get("dpi") or 800))
        last = self.settings.get("game")
        if last and self.game.findText(last) >= 0:
            self.game.setCurrentIndex(self.game.findText(last))
        self.game.currentIndexChanged.connect(self._game_changed)
        for w in (self.sens, self.yaw, self.dpi):
            w.valueChanged.connect(self._edited)
        self._game_changed()
        self._loading = False
        self._update()

    # --- inputs ----------------------------------------------------------------------
    def _current(self) -> aim.Game | None:
        return next((g for g in aim.GAMES if g.name == self.game.currentText()), None)

    def _game_changed(self):
        self._loading = True
        g = self._current()
        saved = self.settings.setdefault("games", {}).get(self.game.currentText(), {})
        self.sens.setValue(saved.get("sens", g.sens_default if g else 1.0))
        custom = g is None
        self.yaw.setValue(g.yaw if g else self.settings.get("custom_yaw", 0.022))
        self.yaw.setEnabled(custom)
        self.yaw_note.setText("Measure a 360 to find it" if custom else "Fixed per game")
        self.measure_result.setText(saved.get("measured", ""))
        self._loading = False
        self._edited()

    def _edited(self):
        if self._loading:
            return
        name = self.game.currentText()
        entry = self.settings.setdefault("games", {}).setdefault(name, {})
        entry.update(sens=self.sens.value())
        self.settings.update(game=name, dpi=self.dpi.value())
        if self._current() is None:
            self.settings["custom_yaw"] = self.yaw.value()
        aim.save(self.settings)
        self.dpi_note.setText("" if not self._mouse_dpi else
                              "From the mouse" if self.dpi.value() == self._mouse_dpi else
                              f"Mouse is at {self._mouse_dpi}")
        self._update()

    def set_mouse_dpi(self, dpi: int):
        """The configured mouse's current DPI (0 if unknown): used unless the user typed another one."""
        if dpi and dpi != self._mouse_dpi:
            self._mouse_dpi = dpi
            self.dpi.setValue(dpi)  # -> _edited
            self._edited()

    # --- result ----------------------------------------------------------------------
    def _update(self):
        yaw, sens, dpi = self.yaw.value(), self.sens.value(), self.dpi.value()
        cm = aim.cm_per_360(aim.counts_per_360(yaw, sens), dpi)
        self.big.setText(f"{cm:.1f} cm / 360°")
        self.details.setText(f"{cm / aim.CM_PER_INCH:.2f} in  ·  eDPI {sens * dpi:,.0f}")

    # --- measuring -------------------------------------------------------------------
    def _arm_clicked(self):
        if self.counter.counting or self.arm_btn.text() == "Cancel":
            self.counter.disarm()
            self._tick.stop()
            self.arm_btn.setText("Start measuring")
            self.measure_status.setText("Cancelled.")
            return
        key = next((k for k in HOTKEYS if self.counter.arm(k)), None)
        if key is None:
            self.measure_status.setText("F7 to F10 are all taken by other programs: close one and try again.")
            return
        self.hotkey_name = key
        self.arm_btn.setText("Cancel")
        self.measure_status.setText(f"Ready: press {key} in the game.")

    def _hotkey(self):
        key = self.hotkey_name
        if not self.counter.counting:
            self.counter.start()
            self._tick.start()
            self.measure_status.setText(f"Counting… press {key} after {self.turns.value()} turn(s).")
            return
        self.counter.stop()
        self._tick.stop()
        self.counter.disarm()
        self.arm_btn.setText("Start measuring")
        self._finish(abs(self.counter.counts))

    def _show_count(self):
        n = abs(self.counter.counts)
        self.measure_status.setText(f"Counting… {aim.cm_per_360(n, self.dpi.value()):.1f} cm")

    def _finish(self, counts: int):
        turns = self.turns.value()
        if counts < 10:
            self.measure_status.setText("No movement counted: try again.")
            return
        per = counts / turns
        cm = aim.cm_per_360(per, self.dpi.value())
        sens = self.sens.value()
        text = f"Measured: {cm:.1f} cm / 360°."
        expected = aim.counts_per_360(self.yaw.value(), sens)
        if self._current() is None:
            yaw = 360 / (per * sens)
            self.yaw.setValue(yaw)  # -> saved as custom_yaw
            text += f" Yaw set to {yaw:.6f}."
        elif expected:
            diff = (per - expected) / expected * 100
            text += (" Matches." if abs(diff) <= 2 else
                     f" {diff:+.1f}% off the expected {aim.cm_per_360(expected, self.dpi.value()):.1f} cm: check the "
                     f"sensitivity, mouse acceleration and the number of turns.")
        self.measure_status.setText("Done.")
        self.measure_result.setText(text)
        self.settings["games"].setdefault(self.game.currentText(), {})["measured"] = text
        aim.save(self.settings)

    def shutdown(self):
        if self.counter:
            self.counter.disarm()


class MacrosPage(QWidget):
    macros_changed = Signal(dict)

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(14)
        v.addWidget(label("Macros", "h1"))
        self.data = macros.load()
        h = QHBoxLayout()
        left = QVBoxLayout()
        self.list = QListWidget(minimumWidth=170, maximumWidth=220)
        add = QPushButton("New macro")
        delete = QPushButton("Delete")
        left.addWidget(self.list)
        left.addWidget(add)
        left.addWidget(delete)
        right = QVBoxLayout()
        self.name = QLineEdit(placeholderText="Name")
        self.script = MacroEdit()
        self.script.setPlaceholderText('press("Ctrl+C")\nwait(50)\ntext("hello")\nrepeat(3):\n    press("Space")')
        self.funcs = FunctionBar()
        self.funcs.chosen.connect(self.script.insert_function)
        self.msg = label("", "muted")
        self.msg.setWordWrap(True)
        test = QPushButton("Test (plays in 3 s)")
        self.record = QPushButton("● Record", objectName="record")
        self.timing = QCheckBox("Timing", checked=True, toolTip="Keep the pauses between steps as wait()")
        self.moves = QCheckBox("Mouse movement", toolTip="Record movement as move(); scripts get long")
        buttons = QHBoxLayout()
        for w in (self.record, test, self.timing, self.moves):
            buttons.addWidget(w)
        buttons.addStretch()
        right.addWidget(self.name)
        right.addWidget(self.funcs)
        right.addWidget(self.script, 1)
        right.addWidget(self.msg)
        right.addLayout(buttons)
        self.recorder = RawRecorder() if RAW_OK else None
        self.stop_key = ""
        self._rec_tick = QTimer(self, interval=250, timeout=self._rec_status)
        if self.recorder:
            self.recorder.hotkey.connect(lambda: self._stop_recording(by_hotkey=True))
            self.record.clicked.connect(self._record_clicked)
        else:
            self.record.setEnabled(False)
            self.record.setToolTip("Recording works on Windows only for now")
        h.addLayout(left)
        h.addLayout(right, 1)
        v.addWidget(card(label("One function per line. Type to get suggestions, or click a function. "
                               "Assign a macro to a button on the Buttons page.", "muted"), h), 1)
        self.problem = label("", "")
        self.problem.setStyleSheet("color: #ff6b6b;")
        self.problem.hide()
        v.addWidget(self.problem)
        self.autostart = QCheckBox(system.autostart_label())
        self.autostart.setChecked(system.autostart_enabled())
        self.autostart.toggled.connect(system.set_autostart)
        v.addWidget(self.autostart)
        add.clicked.connect(self._add)
        delete.clicked.connect(self._delete)
        test.clicked.connect(self._test)
        self.list.currentRowChanged.connect(self._show)
        self.name.textEdited.connect(self._edit)
        self.script.textChanged.connect(self._edit)
        self._fill()

    def _fill(self, select: str | None = None):
        self.list.blockSignals(True)
        self.list.clear()
        for k in macros.TRIGGER_KEYS:
            if k in self.data:
                it = QListWidgetItem(self.data[k].get("name") or k)
                it.setData(Qt.UserRole, k)
                self.list.addItem(it)
        self.list.blockSignals(False)
        keys = [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]
        self.list.setCurrentRow(keys.index(select) if select in keys else (0 if keys else -1))
        self._show(self.list.currentRow())

    def _current(self) -> str | None:
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else None

    def _show(self, _row: int):
        k = self._current()
        enabled = k is not None
        for w in (self.name, self.script, self.funcs):
            w.setEnabled(enabled)
        for w in (self.name, self.script):
            w.blockSignals(True)
        self.name.setText(self.data[k]["name"] if enabled else "")
        self.script.setPlainText(self.data[k]["script"] if enabled else "")
        for w in (self.name, self.script):
            w.blockSignals(False)
        self._validate()

    def _validate(self) -> bool:
        try:
            n = macros.count_steps(macros.parse(self.script.toPlainText()))
            self.msg.setText(f"{n} step{'s' * (n != 1)}, OK" if self._current() else "")
            self.msg.setStyleSheet("")
            self.script.mark_error(0)
            return True
        except ValueError as e:
            self.msg.setText(str(e))
            self.msg.setStyleSheet("color: #ff6b6b;")
            line = re.match(r"line (\d+)", str(e))
            self.script.mark_error(int(line.group(1)) if line else 0)
            return False

    def _edit(self):
        k = self._current()
        if not k:
            return
        self.data[k] = {"name": self.name.text().strip() or k, "script": self.script.toPlainText()}
        self.list.currentItem().setText(self.data[k]["name"])
        self._validate()
        macros.save(self.data)
        self.macros_changed.emit(self.data)

    def _add(self):
        free = [k for k in macros.TRIGGER_KEYS if k not in self.data]
        if not free:
            QMessageBox.information(self, APP, "All 12 macro slots are used.")
            return
        k = free[0]
        self.data[k] = {"name": f"Macro {len(self.data) + 1}", "script": ""}
        macros.save(self.data)
        self._fill(k)
        self.macros_changed.emit(self.data)
        self.name.setFocus()
        self.name.selectAll()

    def _delete(self):
        k = self._current()
        if k and QMessageBox.question(self, APP, f"Delete macro '{self.data[k]['name']}'?") == QMessageBox.Yes:
            del self.data[k]
            macros.save(self.data)
            self._fill()
            self.macros_changed.emit(self.data)

    # --- recording -----------------------------------------------------------------
    def _record_clicked(self):
        if self.recorder.counting:
            self._stop_recording(by_hotkey=False)
            return
        key = next((k for k in HOTKEYS if self.recorder.arm(k)), None)
        if key is None or not self.recorder.start():
            self.recorder.disarm()
            self.msg.setText("Cannot record: F7 to F10 are all taken by other programs.")
            self.msg.setStyleSheet("color: #ff6b6b;")
            return
        self.stop_key = key
        self.record.setText("■ Stop")
        self.record.setProperty("on", True)
        self.record.style().polish(self.record)
        self._rec_tick.start()
        self._rec_status()

    def _rec_status(self):
        n = len([e for e in self.recorder.events if e[1] != "move"])
        self.msg.setText(f"Recording in other windows… {n} event{'s' * (n != 1)}. "
                         f"Press {self.stop_key} or click Stop to finish.")
        self.msg.setStyleSheet("color: #ff8a8a;")

    def _stop_recording(self, by_hotkey: bool):
        if not self.recorder.counting:
            return
        self.recorder.disarm()
        self._rec_tick.stop()
        self.record.setText("● Record")
        self.record.setProperty("on", False)
        self.record.style().polish(self.record)
        text = recorder.to_script(self.recorder.events, timing=self.timing.isChecked(),
                                  moves=self.moves.isChecked(), trim_moves=not by_hotkey)
        if not text:
            self.msg.setText("Nothing recorded: do it in another window while recording.")
            self.msg.setStyleSheet("")
            return
        if self._current() is None:
            self._add()
        old = self.script.toPlainText().rstrip()
        self.script.setPlainText(f"{old}\n{text}" if old else text)
        self.script.moveCursor(QTextCursor.End)
        if self._validate() and self.recorder.skipped:
            n = self.recorder.skipped
            self.msg.setText(self.msg.text() + f" ({n} key{'s were' if n != 1 else ' was'} left out: no name for it)")
        if not self.isActiveWindow():  # stopped with the hotkey from another app: come back
            self.window().raise_()
            self.window().activateWindow()

    def shutdown(self):
        if self.recorder:
            self.recorder.disarm()

    def _test(self):
        if not self._validate():
            return
        steps = macros.parse(self.script.toPlainText())
        self.msg.setText("Click where it should type… playing in 3 s")
        threading.Thread(target=lambda: (time.sleep(3), macros.play(steps)), daemon=True).start()


TYPES = ("Mouse", "Keyboard", "Microphone", "Sound output")


def device_type(kind: str) -> str:
    """Group name for a Logitech device kind as reported by HID++."""
    k = kind.lower()
    for key, group in (("mouse", "Mouse"), ("trackball", "Mouse"), ("keyboard", "Keyboard"), ("headset", "Sound output"),
                       ("speaker", "Sound output"), ("mic", "Microphone")):
        if key in k:
            return group
    return "Other"


class DevicesPage(QWidget):
    """Every device the computer sees, by type. Logitech ones can be configured (click); the others are recognised."""
    chosen = Signal(str)

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setSpacing(10)
        v.addWidget(label("All devices", "h1"))
        v.addWidget(label("Everything Glide sees, found within 5 s of plugging in. Logitech devices also appear in "
                          "the list on the left with their settings.", "muted"))
        self.list = QVBoxLayout()
        self.list.setSpacing(8)
        v.addLayout(self.list)
        v.addStretch()
        self.selected: str | None = None
        self._last: list = []
        self._shown = None  # what the cards show now: rebuild only when this changes

    def set_selected(self, key: str | None):
        self.selected = key
        self.show_devices(self._last)

    def _plain_row(self, name: str, detail: str) -> QFrame:
        f = QFrame(objectName="card")
        g = QHBoxLayout(f)
        g.setContentsMargins(18, 10, 18, 10)
        g.addWidget(QLabel(f"<span style='color:#3ccf6e'>●</span>&nbsp; <b>{name}</b>"))
        g.addStretch()
        g.addWidget(label(detail or "recognised", "muted"))
        return f

    def _logitech_card(self, i) -> QFrame:
        f = QFrame(objectName="card")
        sel = i.key == self.selected
        f.setStyleSheet("QFrame#card { border: 2px solid %s; }" % ("#2b5cff" if sel else "transparent"))
        g = QGridLayout(f)
        g.setContentsMargins(18, 14, 18, 14)
        dot = "#3ccf6e" if i.online else "#6d7078"
        head = QLabel(f"<span style='color:{dot}'>●</span>&nbsp; <b>{i.name}</b>"
                      f"&nbsp;&nbsp;<span style='color:#9a9ca3'>Logitech {i.kind}"
                      f"{'' if i.online else ', asleep or off'}</span>")
        g.addWidget(head, 0, 0, 1, 2)
        rows = [("Connection", i.connection), ("Battery", i.battery or "unknown"),
                ("Model ID", i.model_id or "unknown"), ("Unit ID", i.unit_id or "unknown"),
                ("Firmware", i.firmware or "unknown"),
                ("Glide can set", ", ".join(i.capabilities) or "nothing")]
        for r, (k, val) in enumerate(rows, 1):
            g.addWidget(label(k, "muted"), r, 0)
            vl = QLabel(val)
            vl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            g.addWidget(vl, r, 1)
        g.setColumnStretch(1, 1)
        if i.configurable:
            b = QPushButton("Editing" if sel else "Open", objectName="" if sel else "primary")
            b.setEnabled(not sel)
            b.clicked.connect(lambda _c=False, k=i.key: self.chosen.emit(k))
            g.addWidget(b, 0, 2, Qt.AlignRight)
        return f

    def show_devices(self, infos: list):
        self._last = infos
        system_devices = sysdevices.list_devices()
        # copies: the worker updates DeviceInfo objects in place, so comparing the objects themselves never differs
        shown = (self.selected, [astuple(i) for i in infos], system_devices)
        if shown == self._shown:
            return  # the scan every 5 s found nothing new: keep the cards (no flicker, no work)
        self._shown = shown
        while self.list.count():
            w = self.list.takeAt(0).widget()
            if w:
                w.deleteLater()
        groups: dict[str, list] = {t: [] for t in TYPES}
        for i in infos:
            groups.setdefault(device_type(i.kind), []).append(self._logitech_card(i))
        names = [i.name.lower() for i in infos]
        for group, items in system_devices.items():
            for name, detail in items:
                if group in ("Mouse", "Keyboard") and any(n in name.lower() for n in names):
                    continue  # the Logitech card already covers it
                groups.setdefault(group, []).append(self._plain_row(name, detail))
        for group, cards in groups.items():
            if not cards and group not in TYPES:
                continue
            self.list.addWidget(label(group, "h2"))
            if not cards:
                self.list.addWidget(label("None found", "muted"))
            for c in cards:
                self.list.addWidget(c)


SECTION = {"Mouse": "Mice", "Keyboard": "Keyboards", "Sound output": "Headsets & speakers",
           "Microphone": "Microphones", "Other": "Other devices"}
TYPE_WORD = {"Mouse": "Mouse", "Keyboard": "Keyboard", "Sound output": "Headset", "Microphone": "Microphone",
             "Other": "Device"}


def device_pages(info, state) -> list[str]:
    """The settings a loaded device gets, by type and by what it supports."""
    if state is None or state.key != info.key or state.profile is None:
        return []
    pages = {"Mouse": ["Sensitivity", "Buttons"]}.get(device_type(info.kind), [])
    if state.zones:
        pages.append("Lighting")
    return pages


def icon_label(name: str, size: int) -> QLabel:
    lb = QLabel(ICONS.get(name, "") if ICON_FONT else "")
    lb.setStyleSheet(f"font-family: '{ICON_FONT}'; font-size: {size}pt;")  # the app-wide * rule beats setFont
    return lb


class DeviceBanner(QFrame):
    """Top of every device page: which device you are editing."""

    def __init__(self, save: QPushButton):
        super().__init__(objectName="banner")
        h = QHBoxLayout(self)
        h.setContentsMargins(18, 12, 18, 12)
        h.setSpacing(14)
        self.icon = icon_label("Mouse", 22)
        self.icon.setStyleSheet(self.icon.styleSheet() + " color: #7aa2ff;")
        text = QVBoxLayout()
        text.setSpacing(1)
        self.name = QLabel("", objectName="bannerName")
        self.sub = label("", "muted")
        text.addWidget(self.name)
        text.addWidget(self.sub)
        h.addWidget(self.icon)
        h.addLayout(text, 1)
        h.addWidget(save, 0, Qt.AlignVCenter)

    def show_device(self, info, state):
        group = device_type(info.kind)
        self.icon.setText(ICONS.get(group, "") if ICON_FONT else "")
        self.name.setText(info.name)
        battery = (state.battery if state and state.key == info.key and state.battery else info.battery)
        parts = [TYPE_WORD[group], info.connection] + ([f"Battery {battery}"] if battery and info.online else [])
        if not info.online:
            parts.append("asleep or off")
        self.sub.setText("  ·  ".join(p for p in parts if p))


class DevicePage(QWidget):
    """A device's own page: its details and links to its settings."""
    open_page = Signal(str)

    def __init__(self):
        super().__init__()
        self.v = QVBoxLayout(self)
        self.v.setSpacing(14)
        self.key = None

    def show_device(self, info, state, loading: bool):
        self.key = info.key
        while self.v.count():
            it = self.v.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.v.addWidget(label("Settings", "h1"))
        pages = device_pages(info, state)
        if pages:
            row = QHBoxLayout()
            row.setSpacing(10)
            for name in pages:
                b = QPushButton(f"{name}  →", objectName="primary" if name == pages[0] else "")
                b.clicked.connect(lambda _c=False, n=name: self.open_page.emit(n))
                row.addWidget(b)
            row.addStretch()
            box = QWidget()
            box.setLayout(row)
            self.v.addWidget(card(box))
        else:
            if loading:
                why = "Reading the settings from the device…"
            elif not info.online:
                why = "The device is asleep or off. Move it or switch it on."
            elif not info.configurable:
                why = f"Glide cannot change settings on this {TYPE_WORD[device_type(info.kind)].lower()} yet."
            elif state is not None and state.key == info.key and state.profile is None:
                why = "This mouse has no onboard memory Glide can write."
            else:
                why = "Not loaded."
            self.v.addWidget(card(label(why, "muted")))
        self.v.addWidget(label("About", "h2"))
        g = QGridLayout()
        g.setHorizontalSpacing(18)
        rows = [("Connection", info.connection), ("Battery", info.battery or "unknown"),
                ("Model ID", info.model_id or "unknown"), ("Unit ID", info.unit_id or "unknown"),
                ("Firmware", info.firmware or "unknown"), ("Glide can set", ", ".join(info.capabilities) or "nothing")]
        for r, (k, val) in enumerate(rows):
            g.addWidget(label(k, "muted"), r, 0)
            vl = QLabel(val)
            vl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            g.addWidget(vl, r, 1)
        g.setColumnStretch(1, 1)
        box = QWidget()
        box.setLayout(g)
        self.v.addWidget(card(box))
        self.v.addStretch()


class Window(QMainWindow):
    trigger_seen = Signal(str)     # a macro trigger key (F13..F24) caught, from the input thread
    request_save = Signal(object)  # queued to the worker thread
    request_dpi = Signal(int)
    request_stage = Signal(int)
    request_select = Signal(str)

    def __init__(self, engine: macros.MacroEngine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle(APP)
        self.setWindowIcon(app_icon())
        self.resize(1000, 640)
        root = QWidget(objectName="root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.sidebar = Sidebar()
        outer.addWidget(self.sidebar)

        main = QVBoxLayout()
        main.setContentsMargins(24, 18, 24, 18)
        main.setSpacing(14)
        self.save_btn = QPushButton("Save to mouse", objectName="primary", enabled=False)
        self.banner = DeviceBanner(self.save_btn)
        self.banner.hide()
        main.addWidget(self.banner)

        self.devices = DevicesPage()
        self.device_page = DevicePage()
        self.dpi, self.buttons, self.light, self.macros = DpiPage(), ButtonsPage(), LightingPage(), MacrosPage()
        self.aim = AimPage()
        self.pages = {("all",): self.devices, ("device",): self.device_page, "Sensitivity": self.dpi,
                      "Buttons": self.buttons, "Lighting": self.light, ("tool", "Macros"): self.macros,
                      ("tool", "Aim"): self.aim}
        self.stack = QStackedWidget()
        self._scroll: dict[int, QScrollArea] = {}
        for p in self.pages.values():
            # scroll instead of squeezing: in a short window Qt would shrink rows below their buttons' height
            p.setObjectName("pageBody")
            sc = QScrollArea(objectName="page", widgetResizable=True, frameShape=QFrame.NoFrame,
                             horizontalScrollBarPolicy=Qt.ScrollBarAlwaysOff)
            sc.setWidget(p)
            sc.viewport().setAutoFillBackground(False)
            self.stack.addWidget(sc)
            self._scroll[id(p)] = sc
        main.addWidget(self.stack, 1)
        outer.addLayout(main, 1)

        self.infos: list = []        # DeviceInfo of every Logitech device found
        self.state: State | None = None   # the device being edited, once loaded
        self.pending: str | None = None   # key of the device being loaded
        self.target: tuple = ("all",)     # what is shown: ("all",) ("device", key) ("page", key, name) ("tool", name)
        self._open_after_load: str | None = None
        self._auto = True                 # until the user picks something: open the first device's settings
        self.sidebar.opened.connect(lambda t: self._open(t, user=True))
        # Buttons page: find the pressed button; its macro / key combo must not act inside Glide meanwhile
        self.identifying = False
        self.watcher = ButtonWatcher() if RAW_OK else None
        if self.watcher:
            self.watcher.seen.connect(lambda k, v: self.buttons.light(k, v))
            engine.hold = lambda: self.identifying and glide_in_front()
            engine.on_trigger = self.trigger_seen.emit
            self.trigger_seen.connect(lambda t: self.identifying and self.buttons.light("key", macros.TRIGGER_USAGE[t]))
            QApplication.instance().installEventFilter(self)
        self.device_page.open_page.connect(lambda n: self._open(("page", self.device_page.key, n), user=True))
        self._refresh()
        self.statusBar().showMessage("Starting…")
        self._set_editable(False)

        if engine.problem:
            self.macros.problem.setText(engine.problem)
            self.macros.problem.show()
        self.buttons.set_macros(self.macros.data)
        self.macros.macros_changed.connect(self.buttons.set_macros)
        self.macros.macros_changed.connect(lambda _d: engine.reload())
        for p in (self.dpi, self.buttons, self.light):
            p.changed.connect(lambda: self.save_btn.setEnabled(True))
        self.save_btn.clicked.connect(self._save)

        self.worker, self.thread = start_worker()
        self.worker.connected.connect(self._connected)
        self.worker.disconnected.connect(self._disconnected)
        self.worker.status.connect(lambda m: self.statusBar().showMessage(m))
        self.worker.battery.connect(self._battery)
        self.worker.saved.connect(lambda s: setattr(self.buttons, "live", list(s.profile.buttons)) if s.profile else None)
        self.worker.saved.connect(lambda s: (self.save_btn.setEnabled(False), self.dpi.show_current(s),
                                             self.aim.set_mouse_dpi(s.current_dpi)))
        self.request_save.connect(self.worker.save)
        self.request_dpi.connect(self.worker.live_dpi)
        self.request_stage.connect(self.worker.set_stage)
        self.dpi.use_stage.connect(self.request_stage)
        self.worker.dpi_now.connect(lambda d: (self.dpi.stage_switched(d), self.aim.set_mouse_dpi(d)))
        self.request_select.connect(self.worker.select)
        self.worker.devices.connect(self.devices.show_devices)
        self.worker.devices.connect(self._devices)
        self.devices.chosen.connect(lambda k: self._open(("device", k), user=True))
        self.dpi.try_dpi.connect(self._try_dpi)
        self._dpi_timer = QTimer(self, singleShot=True, interval=120)
        self._dpi_timer.timeout.connect(lambda: self.request_dpi.emit(self._pending_dpi))
        self._pending_dpi = 0

        self.tray = QSystemTrayIcon(app_icon(), self)
        menu = QMenu()
        self.tray_state = QAction("No Logitech device found", self)
        self.tray_state.setEnabled(False)
        menu.addAction(self.tray_state)
        menu.addSeparator()
        menu.addAction(QAction("Open", self, triggered=self.show_front))
        menu.addAction(QAction("Quit", self, triggered=self.quit))
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda r: r == QSystemTrayIcon.Trigger and self.show_front())
        self.tray.setToolTip(APP)
        self.tray.show()
        self.worker.devices.connect(self._tray_status)
        self._quitting = False

    def _tray_status(self, infos: list):
        """Hover text and first menu line of the tray icon: each device with battery, or its state."""
        if not infos:
            text = "No Logitech device found"
            self.tray.setToolTip(f"{APP}: {text}")
        else:
            lines = [f"{i.name}: " + (f"battery {i.battery}" if i.online and i.battery else
                                     "connected" if i.online else "off or out of range") for i in infos]
            text = " | ".join(lines)
            self.tray.setToolTip(f"{APP}\n" + "\n".join(f"{l}\n{i.connection}" for l, i in zip(lines, infos)))
        self.tray_state.setText(text)

    def _set_editable(self, on: bool):
        for p in (self.dpi, self.buttons, self.light):
            p.setEnabled(on)

    def _try_dpi(self, dpi: int):
        self._pending_dpi = dpi
        self._dpi_timer.start()

    # --- navigation ------------------------------------------------------------------
    def _info(self, key):
        return next((i for i in self.infos if i.key == key), None)

    def _rows(self) -> list[Row]:
        rows = [Row("item", "All devices", ("all",), icon="all")]
        groups: dict[str, list] = {}
        for info in self.infos:
            groups.setdefault(device_type(info.kind), []).append(info)
        if not self.infos:
            rows += [Row("section", "Devices"), Row("device", "Looking for devices…", (), icon="Mouse",
                                                    sub="Plug in or switch on", dot="#6d7078")]
        for group in [*TYPES, "Other"]:
            if group not in groups:
                continue
            rows.append(Row("section", SECTION[group]))
            for info in groups[group]:
                active = self.state is not None and self.state.key == info.key
                if info.key == self.pending:
                    status = "Loading…"
                elif not info.online:
                    status = "Asleep or off"
                elif active:
                    status = "Editing"
                else:
                    status = "Connected" if info.configurable else "Not configurable"
                battery = self.state.battery if active and self.state.battery else info.battery
                if battery and info.online:
                    status += f"  ·  {battery}"
                rows.append(Row("device", info.name, ("device", info.key), icon=group, sub=status,
                                dot="#3ccf6e" if info.online else "#6d7078", active=active))
                pages = device_pages(info, self.state)
                rows += [Row("page", n, ("page", info.key, n), icon=n, active=True, last=k == len(pages) - 1)
                         for k, n in enumerate(pages)]
        rows += [Row("section", "Tools"), Row("item", "Macros", ("tool", "Macros"), icon="Macros"),
                 Row("item", "Aim", ("tool", "Aim"), icon="Aim")]
        return rows

    def _refresh(self):
        """Sidebar, banner and the device page from the current state."""
        self.sidebar.build(self._rows(), self.target)
        info = self._info(self.target[1]) if self.target[0] in ("device", "page") else None
        self.banner.setVisible(info is not None)
        self.save_btn.setVisible(self.target[0] == "page")
        if info is not None:
            self.banner.show_device(info, self.state)
            if self.target[0] == "device":
                self.device_page.show_device(info, self.state, loading=info.key == self.pending)

    def _open(self, target: tuple, user: bool = False):
        if user:
            self._auto = False
        if target[0] in ("device", "page"):
            info = self._info(target[1])
            if info is None:
                target = ("all",)
            elif target[0] == "page" and target[2] not in device_pages(info, self.state):
                target = ("device", info.key)
            elif (info.configurable and info.online and (self.state is None or self.state.key != info.key)
                  and self.pending != info.key):
                if not self._choose(info.key):
                    self.sidebar.select(self.target)  # stay where we were
                    return
                self._open_after_load = info.key
        self.target = target
        self._identify()
        page = self.pages.get(target[2] if target[0] == "page" else target[:1] if target[0] != "tool" else target)
        self.stack.setCurrentWidget(self._scroll[id(page)])
        self._refresh()

    def _identify(self):
        """Watch the edited mouse while its Buttons page is shown (and nothing else uses Raw Input)."""
        if not self.watcher:
            return
        busy = (self.macros.recorder and self.macros.recorder.counting) or \
               (self.aim.counter and self.aim.counter.counting)
        info = self._info(self.target[1]) if self.target[0] == "page" else None
        on = (info is not None and self.target[2] == "Buttons" and self.state is not None
              and self.state.key == info.key and not busy)
        if on:
            pids = set(re.findall(r"\(([0-9A-Fa-f]{4})\)", info.connection))
            self.identifying = self.watcher.start(pids)
        else:
            self.identifying = False
            self.watcher.stop()

    def eventFilter(self, obj, e):
        # keys the mouse itself sends (a key combo on a button) do nothing in Glide while identifying
        if self.identifying and e.type() in (QEvent.KeyPress, QEvent.KeyRelease) and \
                e.nativeVirtualKey() in self.watcher.mouse_vks:
            return True
        return False

    def _choose(self, key: str) -> bool:
        """Start loading another device. False if the user keeps unsaved changes instead."""
        if self.save_btn.isEnabled() and QMessageBox.question(
                self, APP, "Unsaved changes on this device will be lost. Switch device?") != QMessageBox.Yes:
            return False
        self.devices.set_selected(key)
        self._set_editable(False)
        self.save_btn.setEnabled(False)
        self.state = None
        self.pending = key
        self.request_select.emit(key)
        return True

    def _devices(self, infos: list):
        self.infos = infos
        if self.target[0] in ("device", "page") and self._info(self.target[1]) is None:
            self._open(("all",))  # it went away
        else:
            self._refresh()

    def _battery(self, b: str):
        if self.state is not None:
            self.state.battery = b
        self._refresh()

    def _connected(self, s: State):
        self.state = s
        self.pending = None
        self.devices.set_selected(s.key)
        self.aim.set_mouse_dpi(s.current_dpi)
        if s.profile is None:
            self.statusBar().showMessage("This mouse has no onboard memory; Glide cannot change its settings.")
        else:
            self.dpi.load(s)
            self.buttons.load(s)
            self.light.load(s)
            self._set_editable(True)
            self.save_btn.setEnabled(False)
            msg = "Connected."
            if s.backup:
                msg += f" Original mouse settings backed up to {s.backup}"
            self.statusBar().showMessage(msg)
        info = self._info(s.key)
        if info is not None and (self._auto or self._open_after_load == s.key):
            self._open_after_load = None
            pages = device_pages(info, s)
            self._open(("page", s.key, pages[0]) if pages else ("device", s.key))
        else:
            self._identify()
            self._refresh()

    def _disconnected(self, reason: str):
        gone = self.state.key if self.state else self.pending
        self.state = None
        self.pending = None
        self._set_editable(False)
        self.save_btn.setEnabled(False)
        self.statusBar().showMessage(reason + " Checking again every 5 s.")
        self._identify()
        if self.target[0] == "page" and self.target[1] == gone:
            self._open(("device", gone))
        else:
            self._refresh()

    def _save(self):
        try:
            btns = self.buttons.values()
        except ValueError as e:
            QMessageBox.warning(self, APP, str(e))
            self._open(("page", self.state.key, "Buttons"))
            return
        change = {**self.dpi.values(), "buttons": btns, "colours": self.light.values()}
        self.save_btn.setEnabled(False)
        self.request_save.emit(change)

    def show_front(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, e):
        if not self._quitting and self.engine.compiled:
            e.ignore()
            self.hide()
            self.tray.showMessage(APP, "Still running in the tray so your macros work.", app_icon(), 2500)
            return
        self.quit()

    def quit(self):
        # QApplication.quit() below closes this window, and closeEvent calls quit() again: by then the worker thread
        # has stopped, so the blocking shutdown call would wait for it forever and the process would never exit.
        if self._quitting:
            return
        self._quitting = True
        self.engine.stop()
        self.aim.shutdown()
        self.macros.shutdown()
        if self.watcher:
            self.watcher.stop()
        self.tray.hide()
        QMetaObject.invokeMethod(self.worker, "shutdown", Qt.BlockingQueuedConnection)
        self.thread.quit()
        self.thread.wait(2000)
        QApplication.quit()


_instance_lock = None  # held for the life of the process


def _first_instance() -> bool:
    """Atomic single-instance check: a named mutex (Windows) or an flock'd file (Linux/macOS)."""
    global _instance_lock
    if sys.platform == "win32":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        _instance_lock = k32.CreateMutexW(None, False, f"Local\\{APP}-single-instance")
        return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    import fcntl
    import tempfile
    _instance_lock = open(os.path.join(tempfile.gettempdir(), f"{APP}-{os.getuid()}.lock"), "w")
    try:
        fcntl.flock(_instance_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _wake_first_instance() -> None:
    """Ask the running Glide to show its window; it may still be starting, so retry for 3 s."""
    for _ in range(30):
        sock = QLocalSocket()
        sock.connectToServer(APP)
        if sock.waitForConnected(100):
            sock.write(b"show")
            sock.waitForBytesWritten(500)
            return
        time.sleep(0.1)


def main():
    if sys.platform == "win32":
        # Own taskbar identity: run through pythonw.exe, Windows would otherwise group the window under Python and
        # show Python's icon. With its own ID the taskbar shows the window icon (Glide's).
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Glide.Glide")
    app = QApplication(sys.argv)
    app.setWindowIcon(app_icon())
    app.setApplicationName(APP)
    app.setDesktopFileName("glide")  # matches glide.desktop: the dock shows its icon, not a generic one
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(STYLE)

    # one instance only: a second start brings the first window forward, then exits
    if not _first_instance():
        _wake_first_instance()
        return 0
    QLocalServer.removeServer(APP)
    server = QLocalServer()
    server.listen(APP)

    engine = macros.MacroEngine()
    w = Window(engine)
    server.newConnection.connect(lambda: (server.nextPendingConnection(), w.show_front()))
    if "--tray" not in sys.argv:
        w.show()
    return app.exec()
