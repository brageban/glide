"""Smoke test: open the window, wait for the mouse, save a screenshot of each page."""
import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from glide import app, macros
out = sys.argv[1]
qa = QApplication(sys.argv); qa.setStyleSheet(app.STYLE)
w = app.Window(macros.MacroEngine()); w.show()
def shoot():
    for i in range(5):
        w.nav.setCurrentRow(i); qa.processEvents()
        w.grab().save(f"{out}/page{i}.png")
    print("status:", w.statusBar().currentMessage(), "| title:", w.title.text(), "|", w.batt.text(), flush=True)
    w.quit()
QTimer.singleShot(6000, shoot)
qa.exec()
