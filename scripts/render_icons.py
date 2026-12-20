"""Render app.png and the multi-size app.ico from the SVG sources in resources."""

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

RESOURCES = Path(__file__).resolve().parents[1] / "src/patchtorepo/resources"
SMALL = (16, 20, 24, 32)
LARGE = (40, 48, 64, 128, 256)


def render(source: Path, size: int) -> bytes:
    renderer = QSvgRenderer(QByteArray(source.read_bytes()))
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.convertToFormat(QImage.Format.Format_ARGB32).save(buffer, "PNG")
    return bytes(data)


def main() -> int:
    QGuiApplication(sys.argv[:1])
    images = [(s, render(RESOURCES / "app-small.svg", s)) for s in SMALL]
    images += [(s, render(RESOURCES / "app.svg", s)) for s in LARGE]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, payload = b"", b""
    for size, png in images:
        side = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
        payload += png
    (RESOURCES / "app.ico").write_bytes(header + entries + payload)
    (RESOURCES / "app.png").write_bytes(render(RESOURCES / "app.svg", 256))
    print("Rendered app.ico and app.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
