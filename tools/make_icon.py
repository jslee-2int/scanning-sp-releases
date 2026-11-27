"""Render the application icon (vector, QPainter) into scanner/gui/assets/app.ico + app.png.

  .venv\\Scripts\\python.exe tools\\make_icon.py
"""
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QGuiApplication, QImage, QLinearGradient, QPainter,  # noqa: E402
                           QPainterPath, QPen, QRadialGradient)

OUT = Path(__file__).resolve().parents[1] / "scanner" / "gui" / "assets"
SIZES = [16, 20, 24, 32, 40, 48, 64, 128, 256]


def render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size / 256, size / 256)  # draw in a 256x256 design space
    small = size <= 24

    # rounded tile, deep blue gradient
    tile = QRectF(8, 8, 240, 240)
    g = QLinearGradient(tile.topLeft(), tile.bottomRight())
    g.setColorAt(0, QColor("#1565c0"))
    g.setColorAt(1, QColor("#0a1f44"))
    p.setPen(Qt.NoPen)
    p.setBrush(g)
    p.drawRoundedRect(tile, 52, 52)

    # lens: radial glow
    c = QPointF(128, 128)
    lens = QRadialGradient(c, 92)
    lens.setColorAt(0, QColor(0, 229, 255, 90))
    lens.setColorAt(1, QColor(0, 229, 255, 0))
    p.setBrush(lens)
    p.drawEllipse(c, 92, 92)

    # scan raster lines inside the lens (skipped at tiny sizes)
    if not small:
        clip = QPainterPath()
        clip.addEllipse(c, 70, 70)
        p.save()
        p.setClipPath(clip)
        p.setPen(QPen(QColor(255, 255, 255, 55), 5))
        for y in range(70, 190, 18):
            p.drawLine(QPointF(40, y), QPointF(216, y))
        p.restore()

    # measurement circle
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor("#00e5ff"), 22 if small else 14))
    p.drawEllipse(c, 72, 72)

    # crosshair
    pen = QPen(QColor("#ffffff"), 18 if small else 10)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    for a, b in (((128, 34), (128, 82)), ((128, 174), (128, 222)),
                 ((34, 128), (82, 128)), ((174, 128), (222, 128))):
        p.drawLine(QPointF(*a), QPointF(*b))

    # center point + a "measured" marker on the rim
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffffff"))
    p.drawEllipse(c, 14 if small else 9, 14 if small else 9)
    if not small:
        p.setBrush(QColor("#ff4081"))
        p.drawEllipse(QPointF(128 + 51, 128 - 51), 15, 15)
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def write_ico(path: Path, images: list[bytes], sizes: list[int]) -> None:
    """ICO container with PNG-compressed entries (supported since Windows Vista)."""
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, data = b"", b""
    for size, png in zip(sizes, images):
        dim = 0 if size >= 256 else size  # 0 means 256
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    path.write_bytes(header + entries + data)


def main() -> None:
    app = QGuiApplication(sys.argv)  # noqa: F841
    OUT.mkdir(parents=True, exist_ok=True)
    pngs = [png_bytes(render(s)) for s in SIZES]
    write_ico(OUT / "app.ico", pngs, SIZES)
    (OUT / "app.png").write_bytes(pngs[-1])
    print("wrote", OUT / "app.ico", OUT / "app.png")


if __name__ == "__main__":
    main()
