"""Left sidebar: a device tree. Sections by device type, each device with its settings indented under it, then tools.

Rows (Sidebar.build takes a list of Row):
    section   small grey heading ("MICE"), not selectable
    device    icon, name, a line of status; accent bar when it is the device being edited
    page      a setting of the device above, indented on a tree line
    item      a top-level page (All devices, Macros, Aim)
"""
from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate

ICON_FONT = "Segoe Fluent Icons" if sys.platform == "win32" else ""
ICONS = {"Mouse": "\ue962", "Keyboard": "\ue765", "Sound output": "\ue7f6", "Microphone": "\ue720",
         "Other": "\ue772", "all": "\ue772", "info": "\ue946", "Sensitivity": "\uec4a", "Buttons": "\ue815",
         "Lighting": "\uea80", "Macros": "\ue943", "Aim": "\uf272"}
ACCENT, MUTED, DIM, HOVER, LINE = "#2b5cff", "#9a9ca3", "#6d7078", "#24262b", "#33353b"
HEIGHT = {"section": 34, "device": 50, "page": 34, "item": 38}


@dataclass
class Row:
    kind: str                 # section / device / page / item
    text: str
    target: tuple = ()        # what opening the row shows, e.g. ("page", key, "Buttons"); () = not selectable
    icon: str = ""            # key into ICONS
    sub: str = ""             # device: status line
    dot: str = ""             # device: status dot colour
    active: bool = False      # device: being edited; page: belongs to it
    last: bool = False        # page: last under its device (tree line ends)


class _Delegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        row: Row = index.data(Qt.UserRole)
        return QSize(option.rect.width(), HEIGHT[row.kind])

    def paint(self, p: QPainter, option, index):
        row: Row = index.data(Qt.UserRole)
        r = option.rect
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver) and row.target
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        box = r.adjusted(8, 2, -8, -2)
        if row.kind == "page":
            box.setLeft(r.left() + 38)
        if selected or hover:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(ACCENT if selected else HOVER))
            p.drawRoundedRect(box, 6, 6)
        if row.kind == "section":
            f = QFont("Segoe UI", 8)
            f.setWeight(QFont.DemiBold)
            f.setLetterSpacing(QFont.PercentageSpacing, 110)
            p.setFont(f)
            p.setPen(QColor(DIM))
            p.drawText(r.adjusted(18, 10, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, row.text.upper())
        elif row.kind == "page":
            # tree line from the device icon down to this row
            p.setPen(QPen(QColor(ACCENT if row.active else LINE), 2))
            x = r.left() + 27
            p.drawLine(x, r.top(), x, r.center().y() if row.last else r.bottom() + 1)
            p.drawLine(x, r.center().y(), x + 8, r.center().y())
            self._icon(p, QRect(box.left() + 8, r.top(), 18, r.height()), row.icon, 11,
                       "white" if selected else MUTED)
            p.setFont(QFont("Segoe UI", 10))
            p.setPen(QColor("white" if selected else "#d6d7db"))
            p.drawText(box.adjusted(34, 0, 0, 0), Qt.AlignLeft | Qt.AlignVCenter, row.text)
        else:
            if row.kind == "device" and row.active and not selected:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(ACCENT))
                p.drawRoundedRect(QRect(r.left() + 3, r.top() + 10, 3, r.height() - 20), 1.5, 1.5)
            self._icon(p, QRect(box.left() + 8, r.top(), 22, r.height()), row.icon, 14, "white" if selected or
                       row.active else "#c8c9ce")
            text = box.adjusted(40, 0, -6, 0)
            if row.kind == "device":
                f = QFont("Segoe UI", 10)
                f.setWeight(QFont.DemiBold)
                p.setFont(f)
                p.setPen(QColor("white"))
                name = p.fontMetrics().elidedText(row.text, Qt.ElideRight, text.width())
                p.drawText(text.adjusted(0, 0, 0, -text.height() // 2 + 2), Qt.AlignLeft | Qt.AlignBottom, name)
                p.setFont(QFont("Segoe UI", 8))
                sub = text.adjusted(0, text.height() // 2 + 2, 0, 0)
                if row.dot:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(row.dot))
                    p.drawEllipse(sub.left(), sub.top() + 5, 6, 6)
                    sub.setLeft(sub.left() + 11)
                p.setPen(QColor("#dfe6ff" if selected else MUTED))
                p.drawText(sub, Qt.AlignLeft | Qt.AlignTop, row.sub)
            else:
                p.setFont(QFont("Segoe UI", 10))
                p.setPen(QColor("white" if selected else "#e6e6e6"))
                p.drawText(text, Qt.AlignLeft | Qt.AlignVCenter, row.text)
        p.restore()

    @staticmethod
    def _icon(p: QPainter, rect: QRect, name: str, size: int, colour: str):
        if not ICON_FONT or name not in ICONS:
            return
        p.setFont(QFont(ICON_FONT, size))
        p.setPen(QColor(colour))
        p.drawText(rect, Qt.AlignCenter, ICONS[name])


class Sidebar(QListWidget):
    opened = Signal(tuple)  # target of the row the user picked

    def __init__(self):
        super().__init__(objectName="nav", fixedWidth=240, focusPolicy=Qt.NoFocus)
        self.setItemDelegate(_Delegate(self))
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._rows: list[Row] = []
        self.currentItemChanged.connect(self._changed)

    def build(self, rows: list[Row], current: tuple):
        """Replace the rows (only if they differ) and select `current` without emitting opened."""
        self.blockSignals(True)
        if rows != self._rows:
            self._rows = rows
            self.clear()
            for row in rows:
                it = QListWidgetItem()
                it.setData(Qt.UserRole, row)
                if not row.target:
                    it.setFlags(Qt.NoItemFlags)
                self.addItem(it)
        self.select(current)
        self.blockSignals(False)
        self.viewport().update()

    def select(self, target: tuple):
        for i, row in enumerate(self._rows):
            if row.target == target:
                self.setCurrentRow(i)
                return

    def targets(self) -> list[tuple]:
        return [r.target for r in self._rows if r.target]

    def _changed(self, item, _prev):
        if item is not None:
            self.opened.emit(item.data(Qt.UserRole).target)
