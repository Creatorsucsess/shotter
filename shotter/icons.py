"""Иконки, нарисованные кодом."""
import math
import sys
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

from .config import LAUNCHER, WINDOWS
from .theme import contrast


def draw_icon(p, kind, r, col, btn=None):
    """Векторные иконки в сетке 20x20: одинаковый штрих у всех кнопок."""
    p.save()
    p.translate(r.topLeft())
    p.scale(r.width() / 20, r.height() / 20)
    pen = QPen(col, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    P = QPointF
    if kind == "redo":  # зеркальная копия «отменить»
        p.translate(20, 0)
        p.scale(-1, 1)
        kind = "undo"
    if kind == "select":  # курсор-стрелка
        p.setBrush(col)
        p.drawPolygon(QPolygonF([P(5.5, 3.5), P(5.5, 15.5), P(8.8, 12.4), P(11.2, 17), P(13.2, 16), P(10.8, 11.5),
                                 P(15, 11.5)]))
    elif kind == "pen":
        p.translate(10, 10)
        p.rotate(45)
        p.drawRoundedRect(QRectF(-2.2, -8, 4.4, 10), 1.4, 1.4)
        p.setBrush(col)
        p.drawPolygon(QPolygonF([P(-2.2, 2.8), P(2.2, 2.8), P(0, 8)]))
    elif kind == "line":
        p.drawLine(P(4.5, 15.5), P(15.5, 4.5))
        p.setBrush(col)
        p.drawEllipse(P(4.5, 15.5), 1.6, 1.6)
        p.drawEllipse(P(15.5, 4.5), 1.6, 1.6)
    elif kind == "arrow":
        p.drawLine(P(4.5, 15.5), P(15, 5))
        p.drawPolyline(QPolygonF([P(8.8, 4.8), P(15.2, 4.8), P(15.2, 11.2)]))
    elif kind == "rect":
        p.drawRoundedRect(QRectF(3.5, 5, 13, 10), 2.4, 2.4)
    elif kind == "marker":
        c = QColor(col)
        c.setAlphaF(0.4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(3, 13.5, 14, 3.6), 1.2, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.translate(10.5, 8)
        p.rotate(45)
        p.drawRoundedRect(QRectF(-2.4, -6, 4.8, 8), 1.2, 1.2)
    elif kind == "text":
        p.drawLine(P(5, 5.5), P(15, 5.5))
        p.drawLine(P(10, 5.5), P(10, 15.5))
    elif kind == "text_plain":
        p.drawLine(P(6, 6), P(14, 6))
        p.drawLine(P(10, 6), P(10, 14.5))
    elif kind == "text_plate":
        p.setBrush(col)
        p.drawRoundedRect(QRectF(3, 3, 14, 14), 3, 3)
        p.setPen(QPen(contrast(col), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(P(6.8, 6.8), P(13.2, 6.8))
        p.drawLine(P(10, 6.8), P(10, 13.6))
    elif kind == "text_outline":
        p.setPen(QPen(col, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolygon(QPolygonF([P(4, 4), P(16, 4), P(16, 8), P(12, 8), P(12, 16.5), P(8, 16.5), P(8, 8), P(4, 8)]))
    elif kind == "focus":
        for x, y, sx, sy in ((3.5, 3.5, 1, 1), (16.5, 3.5, -1, 1), (3.5, 16.5, 1, -1), (16.5, 16.5, -1, -1)):
            p.drawPolyline(QPolygonF([P(x + 3.6 * sx, y), P(x, y), P(x, y + 3.6 * sy)]))
        p.setBrush(col)
        p.drawEllipse(P(10, 10), 2.6, 2.6)
    elif kind == "scroll":
        p.drawRoundedRect(QRectF(5, 2.5, 10, 15), 2, 2)
        p.drawLine(P(10, 6), P(10, 13.5))
        p.drawPolyline(QPolygonF([P(7.6, 11.2), P(10, 13.6), P(12.4, 11.2)]))
    elif kind == "more":
        p.setBrush(col)
        for x in (4.5, 10, 15.5):
            p.drawEllipse(P(x, 10), 0.9, 0.9)
    elif kind == "blur":
        for i in range(3):
            for j in range(3):
                c = QColor(col)
                c.setAlpha(255 if (i + j) % 2 == 0 else 100)
                p.fillRect(QRectF(3.5 + i * 4.4, 3.5 + j * 4.4, 3.8, 3.8), c)
    elif kind == "undo":
        path = QPainterPath(P(4.5, 8.5))
        path.cubicTo(P(9, 4.5), P(17, 7), P(15, 14))
        p.drawPath(path)
        p.drawPolyline(QPolygonF([P(8, 4.8), P(4.3, 8.5), P(8.2, 11.6)]))
    elif kind == "ocr":
        f = p.font()
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 0, 20, 20), int(Qt.AlignmentFlag.AlignCenter.value), "Aa")
    elif kind == "shield":
        path = QPainterPath(P(10, 3))
        path.lineTo(16, 5.4)
        path.lineTo(15.6, 10.5)
        path.quadTo(14.8, 14.8, 10, 17.4)
        path.quadTo(5.2, 14.8, 4.4, 10.5)
        path.lineTo(4, 5.4)
        path.closeSubpath()
        p.drawPath(path)
        p.drawPolyline(QPolygonF([P(7.3, 10), P(9.3, 12), P(12.9, 7.8)]))
    elif kind == "copy":
        p.drawRoundedRect(QRectF(3.5, 7, 9, 9.5), 2, 2)
        path = QPainterPath(P(7, 7))
        path.lineTo(7, 5)
        path.quadTo(7, 3.5, 8.5, 3.5)
        path.lineTo(14.5, 3.5)
        path.quadTo(16.5, 3.5, 16.5, 5.5)
        path.lineTo(16.5, 11)
        path.quadTo(16.5, 12.5, 15, 12.5)
        path.lineTo(12.5, 12.5)
        p.drawPath(path)
    elif kind == "save":
        p.drawLine(P(10, 3.5), P(10, 12))
        p.drawPolyline(QPolygonF([P(6.5, 8.6), P(10, 12.2), P(13.5, 8.6)]))
        p.drawPolyline(QPolygonF([P(4, 12.5), P(4, 16), P(16, 16), P(16, 12.5)]))
    elif kind == "close":
        p.drawLine(P(5.5, 5.5), P(14.5, 14.5))
        p.drawLine(P(14.5, 5.5), P(5.5, 14.5))
    elif kind == "region":  # уголки выделения
        for pts in (((3.5, 7), (3.5, 3.5), (7, 3.5)), ((13, 3.5), (16.5, 3.5), (16.5, 7)),
                    ((16.5, 13), (16.5, 16.5), (13, 16.5)), ((7, 16.5), (3.5, 16.5), (3.5, 13))):
            p.drawPolyline(QPolygonF([P(*q) for q in pts]))
    elif kind == "screen":  # монитор
        p.drawRoundedRect(QRectF(3, 4, 14, 9.5), 1.8, 1.8)
        p.drawLine(P(10, 13.5), P(10, 16))
        p.drawLine(P(6.5, 16.5), P(13.5, 16.5))
    elif kind == "timer":
        p.drawEllipse(P(10, 11), 6.2, 6.2)
        p.drawPolyline(QPolygonF([P(12.6, 12.6), P(10, 11), P(10, 7.6)]))
        p.drawLine(P(8, 3), P(12, 3))
    elif kind == "gear":
        p.drawEllipse(P(10, 10), 4.8, 4.8)
        t = QPen(col, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(t)
        for i in range(8):
            a = math.radians(i * 45)
            p.drawLine(P(10 + 6.6 * math.cos(a), 10 + 6.6 * math.sin(a)),
                       P(10 + 7.8 * math.cos(a), 10 + 7.8 * math.sin(a)))
    elif kind == "open":  # квадрат со стрелкой наружу
        p.drawPolyline(QPolygonF([P(8.5, 4.5), P(4.5, 4.5), P(4.5, 15.5), P(15.5, 15.5), P(15.5, 11.5)]))
        p.drawLine(P(9.5, 10.5), P(16, 4))
        p.drawPolyline(QPolygonF([P(11.2, 4), P(16, 4), P(16, 8.8)]))
    elif kind == "folder":
        path = QPainterPath(P(3, 6))
        path.lineTo(8, 6)
        path.lineTo(9.6, 7.8)
        path.lineTo(17, 7.8)
        path.lineTo(17, 15.5)
        path.lineTo(3, 15.5)
        path.closeSubpath()
        p.drawPath(path)
    elif kind == "trash":
        p.drawLine(P(4, 6), P(16, 6))
        p.drawPolyline(QPolygonF([P(8, 6), P(8, 4), P(12, 4), P(12, 6)]))
        p.drawPolyline(QPolygonF([P(5.5, 6), P(6.3, 16), P(13.7, 16), P(14.5, 6)]))
        p.drawLine(P(8.6, 9), P(8.6, 13))
        p.drawLine(P(11.4, 9), P(11.4, 13))
    elif kind == "title":  # окно с заливкой сверху: «заголовок»
        p.drawRoundedRect(QRectF(3, 3.5, 14, 13), 2.6, 2.6)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(3, 3.5, 14, 5), 2.2, 2.2)
    elif kind == "chart":  # три столбика разной высоты
        p.setBrush(col)
        for x, y, h in ((4, 10.5, 5.5), (8.6, 6.5, 9.5), (13.2, 3.5, 12.5)):
            p.drawRoundedRect(QRectF(x, y, 3.2, h), 1.2, 1.2)
    elif kind == "check":
        p.drawPolyline(QPolygonF([P(4.5, 10.5), P(8.3, 14.2), P(15.5, 5.8)]))
    elif kind == "plus":
        p.drawLine(P(10, 5), P(10, 15))
        p.drawLine(P(5, 10), P(15, 10))
    elif kind == "share":  # коробка со стрелкой вверх
        p.drawPolyline(QPolygonF([P(6.5, 8.5), P(4.5, 8.5), P(4.5, 16), P(15.5, 16), P(15.5, 8.5), P(13.5, 8.5)]))
        p.drawLine(P(10, 12), P(10, 3.5))
        p.drawPolyline(QPolygonF([P(6.8, 6.6), P(10, 3.4), P(13.2, 6.6)]))
    elif kind == "library":  # сетка из четырёх карточек
        for x, y in ((3.5, 3.5), (11, 3.5), (3.5, 11), (11, 11)):
            p.drawRoundedRect(QRectF(x, y, 5.5, 5.5), 1.4, 1.4)
    elif kind == "backdrop":  # снимок на фоне
        p.drawRoundedRect(QRectF(3, 3, 14, 14), 3.2, 3.2)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(6.6, 6.6, 6.8, 6.8), 1.4, 1.4)
    elif kind == "ellipse":
        p.drawEllipse(QRectF(3, 5, 14, 10))
    elif kind == "badge":
        p.drawEllipse(P(10, 10), 6.8, 6.8)
        f = p.font()
        f.setPixelSize(10)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 0, 20, 20), int(Qt.AlignmentFlag.AlignCenter.value), "1")
    elif kind == "picker":  # пипетка
        p.translate(10.5, 9.5)
        p.rotate(45)
        p.drawRoundedRect(QRectF(-2, -6, 4, 9), 1.2, 1.2)
        p.drawLine(P(-3.6, -6.8), P(3.6, -6.8))
        p.drawLine(P(0, 3), P(0, 7))
    elif kind == "print":
        p.drawRoundedRect(QRectF(3, 8, 14, 6.5), 1.8, 1.8)
        p.drawPolyline(QPolygonF([P(6, 8), P(6, 3.5), P(14, 3.5), P(14, 8)]))
        p.drawRect(QRectF(6, 12, 8, 4.6))
    elif kind == "pin":  # кнопка-канцелярская
        path = QPainterPath(P(7, 3.5))
        path.lineTo(13, 3.5)
        path.lineTo(12.4, 9)
        path.lineTo(15, 11.4)
        path.lineTo(5, 11.4)
        path.lineTo(7.6, 9)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(P(10, 11.4), P(10, 17))
    elif kind == "thick":  # превью линии выбранной толщины
        p.setPen(QPen(col, {2: 1.6, 4: 3.0, 6: 4.6, 10: 7.4}.get(btn.value if btn else 4, 3.0),
                      Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(P(4.5, 10), P(15.5, 10))
    p.restore()


def make_icon():
    """Монохромная иконка: на macOS это template-маска, сама подстраивается под тёмный/светлый меню-бар.
    В Windows маски нет, поэтому там цветной значок приложения: виден на любой панели задач."""
    if WINDOWS:
        return QIcon(str(Path(getattr(sys, "_MEIPASS", LAUNCHER.parent)) / "assets" / "Shotter.ico"))
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor("black"), 5, Qt.PenStyle.DashLine))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(10, 10, 44, 44, 8, 8)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("black"))
    p.drawEllipse(26, 26, 12, 12)
    p.end()
    icon = QIcon(pm)
    icon.setIsMask(True)
    return icon
