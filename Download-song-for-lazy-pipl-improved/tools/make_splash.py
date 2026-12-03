"""Generate the PyInstaller splash artwork (640x360 PNG).

Run from the project root: ``py tools/make_splash.py``.

The bootloader draws the PNG at 1:1 physical pixels inside a DPI-scaled Tk
window, so the artwork keeps a pure black backdrop: on high-DPI displays the
unused margins read as the same black backdrop instead of a visible seam.
The dynamic progress text is drawn by the bootloader at ``SPLASH_TEXT_POS``;
the artwork leaves that line empty on purpose.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication

WIDTH, HEIGHT = 640, 360
CARD = QRectF(14, 14, WIDTH - 28, HEIGHT - 28)
SPLASH_TEXT_POS = (64, 258)
ACCENT_A = QColor(125, 211, 252)
ACCENT_B = QColor(139, 92, 246)


def build() -> QImage:
    image = QImage(WIDTH, HEIGHT, QImage.Format.Format_RGB32)
    image.fill(QColor(0, 0, 0))

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setPen(Qt.PenStyle.NoPen)

    card_gradient = QLinearGradient(CARD.topLeft(), CARD.bottomRight())
    card_gradient.setColorAt(0.0, QColor(14, 20, 34))
    card_gradient.setColorAt(0.55, QColor(21, 29, 51))
    card_gradient.setColorAt(1.0, QColor(8, 11, 20))
    painter.setBrush(QBrush(card_gradient))
    painter.drawRoundedRect(CARD, 26, 26)

    painter.save()
    painter.setClipRect(CARD)
    glow = QRadialGradient(QPointF(120, 24), 360)
    glow.setColorAt(0.0, QColor(125, 211, 252, 66))
    glow.setColorAt(0.55, QColor(167, 139, 250, 32))
    glow.setColorAt(1.0, QColor(255, 255, 255, 0))
    painter.setBrush(QBrush(glow))
    painter.drawEllipse(QRectF(-120, -170, 540, 440))
    painter.restore()

    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(170, 210, 255, 60), 1.3))
    painter.drawRoundedRect(CARD.adjusted(0.6, 0.6, -0.6, -0.6), 26, 26)

    tile = QRectF(56, 62, 74, 74)
    tile_gradient = QLinearGradient(tile.topLeft(), tile.bottomRight())
    tile_gradient.setColorAt(0.0, QColor(ACCENT_A.red(), ACCENT_A.green(), ACCENT_A.blue(), 236))
    tile_gradient.setColorAt(1.0, QColor(ACCENT_B.red(), ACCENT_B.green(), ACCENT_B.blue(), 236))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QBrush(tile_gradient))
    painter.drawRoundedRect(tile, 20, 20)
    painter.setFont(QFont("Segoe UI Symbol", 40, QFont.Weight.Bold))
    painter.setPen(QColor(6, 10, 20, 236))
    painter.drawText(tile, Qt.AlignmentFlag.AlignCenter, "\u266b")

    painter.setPen(QColor(244, 248, 255, 250))
    painter.setFont(QFont("Segoe UI", 25, QFont.Weight.DemiBold))
    painter.drawText(
        QRectF(56, 154, WIDTH - 112, 42),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "Download Song for Lazy Pipl",
    )

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(255, 255, 255, 24))
    painter.drawRoundedRect(QRectF(64, 296, WIDTH - 128, 5), 2.5, 2.5)
    bar_gradient = QLinearGradient(64, 0, WIDTH - 64, 0)
    bar_gradient.setColorAt(0.0, QColor(ACCENT_A.red(), ACCENT_A.green(), ACCENT_A.blue(), 220))
    bar_gradient.setColorAt(1.0, QColor(ACCENT_B.red(), ACCENT_B.green(), ACCENT_B.blue(), 220))
    painter.setBrush(QBrush(bar_gradient))
    painter.drawRoundedRect(QRectF(64, 296, (WIDTH - 128) * 0.62, 5), 2.5, 2.5)

    painter.setPen(QColor(120, 140, 170, 210))
    painter.setFont(QFont("Segoe UI", 9))
    painter.drawText(
        QRectF(64, 314, WIDTH - 128, 20),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "PySide6 \u00b7 QtWebEngine \u00b7 встроенный Chromium",
    )

    painter.end()
    return image


def main() -> None:
    app = QApplication.instance() or QApplication([])
    target = os.path.abspath(os.path.join("web", "assets", "splash.png"))
    ok = build().save(target, "PNG")
    print(ok, target, os.path.getsize(target))
    del app


if __name__ == "__main__":
    main()
