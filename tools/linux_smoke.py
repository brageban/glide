"""Linux container smoke test: no USB devices; checks imports, backends and that the window builds."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from glide import app, macros
from glide.logitech import hidpp
print("hid backend:", hidpp.hid.__name__)
print("enumerate:", len(hidpp.receiver_paths()), "HID++ endpoints")
print("macro steps:", macros.parse("Ctrl+C\ntext: hi"))
qa = QApplication(sys.argv); qa.setStyleSheet(app.STYLE)
eng = macros.MacroEngine()
print("macro backend problem:", eng.problem or "none")
w = app.Window(eng); w.show()
def done():
    w.nav.setCurrentRow(0); qa.processEvents()
    w.grab().save(sys.argv[1] if len(sys.argv) > 1 else "/tmp/linux.png")
    print("status:", w.statusBar().currentMessage()); w.quit()
QTimer.singleShot(3000, done)
qa.exec()
