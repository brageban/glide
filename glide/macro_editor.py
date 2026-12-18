"""Macro script editor: colours, autocomplete (functions, key names inside press/down/up, buttons inside click),
auto-indent, and buttons that insert each function."""
from __future__ import annotations

import re

from PySide6.QtCore import QStringListModel, Qt, Signal
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QCompleter, QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from . import macros

NICE = {"CTRL": "Ctrl", "SHIFT": "Shift", "ALT": "Alt", "WIN": "Win", "ENTER": "Enter", "ESC": "Esc", "TAB": "Tab",
        "SPACE": "Space", "BACKSPACE": "Backspace", "DELETE": "Delete", "INSERT": "Insert", "HOME": "Home",
        "END": "End", "PAGEUP": "PageUp", "PAGEDOWN": "PageDown", "LEFT": "Left", "UP": "Up", "RIGHT": "Right",
        "DOWN": "Down", "PRINTSCREEN": "PrintScreen", "CAPSLOCK": "CapsLock", "VOLUMEUP": "VolumeUp",
        "VOLUMEDOWN": "VolumeDown", "MUTE": "Mute", "PLAYPAUSE": "PlayPause", "NEXTTRACK": "NextTrack",
        "PREVTRACK": "PrevTrack", "MINUS": "Minus", "PLUS": "Plus", "COMMA": "Comma", "PERIOD": "Period",
        "MOUSELEFT": "MouseLeft", "MOUSERIGHT": "MouseRight", "MOUSEMIDDLE": "MouseMiddle", "MOUSEBACK": "MouseBack",
        "MOUSEFORWARD": "MouseForward"}
# modifiers and common keys first, then letters, digits, F-keys
KEYS = list(NICE.values()) + [chr(c) for c in range(ord("A"), ord("Z") + 1)] + [str(d) for d in range(10)] + \
       [f"F{n}" for n in range(1, 25)]
FUNCS = list(macros.FUNCTIONS)
BUTTONS = list(macros.CLICK_BUTTONS)
MOUSE_FUNCS = ("click", "scroll", "move")  # second row of buttons

KEY_ARG = re.compile(r"\b(press|down|up)\(\s*(?:\"[^\"]*\"\s*,\s*)*\"([^\"]*)$")  # cursor inside a key string
BUTTON_ARG = re.compile(r"\bclick\(\s*\"([^\"]*)$")  # cursor inside click("...")
WORD = re.compile(r"[A-Za-z_]+$")

COLOURS = {"func": "#7aa2ff", "string": "#8bd5a0", "number": "#f0b357", "comment": "#6d7078", "error": "#ff6b6b"}


def _fmt(colour: str, bold: bool = False) -> QTextCharFormat:
    f = QTextCharFormat()
    f.setForeground(QColor(colour))
    if bold:
        f.setFontWeight(QFont.DemiBold)
    return f


class Highlighter(QSyntaxHighlighter):
    RULES = [(re.compile(r"\b(?:%s)\b(?=\s*\()" % "|".join(FUNCS)), _fmt(COLOURS["func"], True)),
             (re.compile(r"(?<![\w.])-?\d+\b"), _fmt(COLOURS["number"])),
             (re.compile(r"\"[^\"]*\"?|'[^']*'?"), _fmt(COLOURS["string"]))]

    def __init__(self, doc):
        super().__init__(doc)
        self.error_line = -1  # 0-based block number to underline, -1 = none

    def highlightBlock(self, text: str):
        code = macros._strip_comment(text)
        for rx, f in self.RULES:
            for m in rx.finditer(code):
                self.setFormat(m.start(), m.end() - m.start(), f)
        if len(code) < len(text.rstrip()):
            self.setFormat(len(code), len(text) - len(code), _fmt(COLOURS["comment"]))
        if self.currentBlock().blockNumber() == self.error_line:
            err = QTextCharFormat()
            err.setUnderlineStyle(QTextCharFormat.WaveUnderline)
            err.setUnderlineColor(QColor(COLOURS["error"]))
            start = len(text) - len(text.lstrip())
            for i in range(start, len(text)):  # keep each character's colour, add the underline
                f = self.format(i)
                f.merge(err)
                self.setFormat(i, 1, f)


class MacroEdit(QPlainTextEdit):
    """QPlainTextEdit for macro scripts with autocomplete and auto-indent."""

    def __init__(self):
        super().__init__()
        self.setFont(QFont("Consolas", 11))
        self.setStyleSheet("font-family: Consolas, 'Cascadia Mono', monospace; font-size: 11pt;")  # beats the app's font
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.highlighter = Highlighter(self.document())
        self.model = QStringListModel(self)
        self.completer = QCompleter(self.model, self)
        self.completer.setWidget(self)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setCompletionMode(QCompleter.PopupCompletion)
        self.completer.setMaxVisibleItems(8)
        self.completer.activated.connect(self._accept)
        self.completer.popup().setStyleSheet(
            "QListView { background: #17181b; border: 1px solid #3a3d44; padding: 2px; font-family: Consolas; }"
            "QListView::item { padding: 3px 8px; } QListView::item:selected { background: #2b5cff; color: white; }")
        self._mode = ""  # "func" or "key": what the popup is completing
        self._prefix = ""

    # --- completion ------------------------------------------------------------
    def _context(self) -> tuple[str, str]:
        """(mode, prefix) at the cursor: key names inside press/down/up strings, function names at a line start."""
        c = self.textCursor()
        before = c.block().text()[:c.positionInBlock()]
        m = KEY_ARG.search(before)
        if m:
            return "key", m.group(2).split("+")[-1].lstrip()
        m = BUTTON_ARG.search(before)
        if m:
            return "button", m.group(1).lstrip()
        if before.count('"') % 2 or macros._strip_comment(before) != before.rstrip():
            return "", ""  # inside other text, or in a comment
        w = WORD.search(before)
        if w and before[:w.start()].strip() == "":
            return "func", w.group(0)
        return "", ""

    def _refresh(self, force: bool = False):
        mode, prefix = self._context()
        popup = self.completer.popup()
        if not mode or (mode == "func" and not prefix and not force):
            popup.hide()
            return
        items = {"key": KEYS, "button": BUTTONS}.get(mode) or [f"{n}  —  {macros.FUNCTIONS[n][2]}" for n in FUNCS]
        if mode != self._mode:
            self.model.setStringList(items)
            self._mode = mode
        self._prefix = prefix
        self.completer.setCompletionPrefix(prefix)
        if self.completer.completionCount() == 0 or (mode == "key" and prefix.upper() in macros.KEY_NAMES
                                                     and self.completer.completionCount() == 1):
            popup.hide()
            return
        popup.setCurrentIndex(self.completer.completionModel().index(0, 0))
        rect = self.cursorRect()
        rect.setWidth(max(260, popup.sizeHintForColumn(0) + 30))
        self.completer.complete(rect)

    def _accept(self, chosen: str):
        c = self.textCursor()
        c.movePosition(QTextCursor.Left, QTextCursor.KeepAnchor, len(self._prefix))
        if self._mode in ("key", "button"):
            c.insertText(chosen)
        else:
            name = chosen.split()[0]
            self._insert_snippet(c, macros.FUNCTIONS[name][0])
            return
        self.setTextCursor(c)
        self.completer.popup().hide()

    def _insert_snippet(self, c: QTextCursor, snippet: str):
        """Insert a function call; put the cursor where the user types next (inside quotes, or on the number)."""
        start = c.selectionStart()
        c.insertText(snippet)
        num = re.search(r"\d+", snippet)
        if '""' in snippet:
            c.setPosition(start + snippet.index('""') + 1)
        elif num:
            c.setPosition(start + num.start())
            c.setPosition(start + num.end(), QTextCursor.KeepAnchor)
        self.setTextCursor(c)
        self.completer.popup().hide()
        if '""' in snippet and snippet.split("(")[0] in ("press", "down", "up", "click"):
            self._refresh(force=True)  # straight on to the key / button list

    def insert_function(self, name: str):
        """From the buttons: put the call on its own line at the cursor, keeping the indent."""
        c = self.textCursor()
        line = c.block().text()
        indent = re.match(r"\s*", line).group(0)
        if line.strip():
            c.movePosition(QTextCursor.EndOfBlock)
            if line.rstrip().endswith(":"):
                indent += "    "
            c.insertText("\n" + indent)
        self._insert_snippet(c, macros.FUNCTIONS[name][0])
        self.setFocus()

    # --- keys ------------------------------------------------------------------
    def keyPressEvent(self, e):
        popup = self.completer.popup()
        if popup.isVisible():
            if e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Tab):
                idx = popup.currentIndex()
                if idx.isValid():
                    self._accept(idx.data())
                    return
            if e.key() == Qt.Key_Escape:
                popup.hide()
                return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):  # keep the indent; one more after "repeat(n):"
            line = self.textCursor().block().text()[:self.textCursor().positionInBlock()]
            indent = re.match(r"\s*", line).group(0)
            if macros._strip_comment(line).endswith(":"):
                indent += "    "
            self.textCursor().insertText("\n" + indent)
            return
        if e.key() == Qt.Key_Tab:
            self.textCursor().insertText("    ")
            return
        if e.key() == Qt.Key_Space and e.modifiers() & Qt.ControlModifier:
            self._refresh(force=True)
            return
        super().keyPressEvent(e)
        if e.key() == Qt.Key_Backspace or (e.text() and e.text().isprintable()):
            self._refresh(force=e.text() in ('"', "+"))
        elif e.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Home, Qt.Key_End):
            popup.hide()

    def mark_error(self, line: int):
        """Underline 1-based line `line` (0 = none)."""
        if self.highlighter.error_line != line - 1:
            self.highlighter.error_line = line - 1
            self.highlighter.rehighlight()


class FunctionBar(QWidget):
    """Small buttons, one per function: click to insert it into the editor. Keyboard row, then mouse row."""
    chosen = Signal(str)

    def __init__(self):
        super().__init__()
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)
        for names in ([n for n in FUNCS if n not in MOUSE_FUNCS], list(MOUSE_FUNCS)):
            h = QHBoxLayout()
            h.setSpacing(6)
            for name in names:
                _snippet, example, help_ = macros.FUNCTIONS[name]
                b = QPushButton(name + ("():" if name == "repeat" else "()"), objectName="chip")
                b.setToolTip(f"{example}  —  {help_}")
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(lambda _c=False, n=name: self.chosen.emit(n))
                h.addWidget(b)
            h.addStretch()
            v.addLayout(h)
