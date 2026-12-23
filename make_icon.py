"""Собирает assets/icon_1024.png и assets/Shotter.icns: логотип из assets/logo_source.webp на градиентном фоне."""
import subprocess
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                         QRadialGradient)

here = Path(__file__).parent / "assets"
app = QGuiApplication([])
src = QImage(str(here / "logo_source.webp")).convertToFormat(QImage.Format.Format_ARGB32)
# фон логотипа уже прозрачный: просто обрезаем по видимому содержимому
W, H = src.width(), src.height()
alpha = np.frombuffer(src.constBits().asstring(src.bytesPerLine() * H), np.uint8).reshape(H, -1, 4)[:, :W, 3]
ys, xs = np.where(alpha > 20)
logo = src.copy(int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1))

S = 1024
img = QImage(S, S, QImage.Format.Format_ARGB32_Premultiplied)
img.fill(Qt.GlobalColor.transparent)
p = QPainter(img)
p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
body, radius = QRectF(100, 100, 824, 824), 184
for i in range(18, 0, -1):  # мягкая тень под иконкой
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 10, 20, 6))
    p.drawRoundedRect(body.adjusted(-i, -i + 14, i, i + 14), radius + i, radius + i)
path = QPainterPath()
path.addRoundedRect(body, radius, radius)
bg = QLinearGradient(body.topLeft(), body.bottomRight())  # глубокий синий -> тёмная бирюза
bg.setColorAt(0.0, QColor("#17205f"))
bg.setColorAt(0.55, QColor("#0a6a8c"))
bg.setColorAt(1.0, QColor("#0fbd8c"))
p.fillPath(path, bg)
p.setClipPath(path)
glow = QRadialGradient(QPointF(S * 0.34, S * 0.28), S * 0.75)  # мягкий свет сверху слева
glow.setColorAt(0, QColor(120, 255, 235, 70))
glow.setColorAt(1, QColor(120, 255, 235, 0))
p.fillRect(body, glow)
gloss = QLinearGradient(body.topLeft(), QPointF(body.left(), body.center().y()))  # глянцевый блик
gloss.setColorAt(0, QColor(255, 255, 255, 46))
gloss.setColorAt(1, QColor(255, 255, 255, 0))
p.fillRect(QRectF(body.left(), body.top(), body.width(), body.height() / 2), gloss)
size = 600
scale = size / max(logo.width(), logo.height())
w, h = logo.width() * scale, logo.height() * scale
shadow = QImage(logo.size(), QImage.Format.Format_ARGB32_Premultiplied)  # лёгкая тень логотипа
shadow.fill(Qt.GlobalColor.transparent)
sp = QPainter(shadow)
sp.drawImage(0, 0, logo)
sp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
sp.fillRect(shadow.rect(), QColor(0, 15, 30, 110))
sp.end()
for d in (10, 6, 3):
    p.setOpacity(0.18)
    p.drawImage(QRectF(S / 2 - w / 2, S / 2 - h / 2 + d * 1.4, w, h), shadow)
p.setOpacity(1)
p.drawImage(QRectF(S / 2 - w / 2, S / 2 - h / 2, w, h), logo)
p.setClipping(False)
p.setPen(QPen(QColor(255, 255, 255, 50), 2))
p.setBrush(Qt.BrushStyle.NoBrush)
p.drawRoundedRect(body.adjusted(1, 1, -1, -1), radius, radius)
p.end()
img.save(str(here / "icon_1024.png"))

iconset = here / "Shotter.iconset"
iconset.mkdir(exist_ok=True)
for base in (16, 32, 128, 256, 512):
    for mult in (1, 2):
        px = base * mult
        img.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation).save(
            str(iconset / f"icon_{base}x{base}{'@2x' if mult == 2 else ''}.png"))
subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(here / "Shotter.icns")], check=True)
print("ok", logo.width(), logo.height())
