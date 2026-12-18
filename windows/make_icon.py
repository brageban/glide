"""Make icon.ico (16-256 px, PNG-compressed entries) from glide/icon.png. Run: python windows/make_icon.py"""
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QGuiApplication, QImage

ROOT = Path(__file__).resolve().parent.parent
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

QGuiApplication(sys.argv)
src = QImage(str(ROOT / "glide" / "icon.png"))
pngs = []
for s in SIZES:
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    src.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(buf, "PNG")
    pngs.append(bytes(data))

out = struct.pack("<HHH", 0, 1, len(SIZES))  # ICONDIR: reserved, type 1 = icon, count
offset = 6 + 16 * len(SIZES)
for s, png in zip(SIZES, pngs):  # ICONDIRENTRY: 0 means 256
    out += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(png), offset)
    offset += len(png)
(ROOT / "icon.ico").write_bytes(out + b"".join(pngs))
print("icon.ico:", ", ".join(map(str, SIZES)), "px")
