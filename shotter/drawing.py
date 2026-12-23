"""Пометки на снимке, размытие и фон."""
import collections
import math
from dataclasses import dataclass, field

from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PyQt6.QtGui import (QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                         QPolygonF)
from PyQt6.QtWidgets import QGraphicsBlurEffect, QGraphicsPixmapItem, QGraphicsScene

from .config import BACKDROPS, prefs
from .theme import BRAND_A, BRAND_B, contrast


@dataclass
class Ann:
    kind: str
    color: QColor
    width: int
    points: list = field(default_factory=list)
    text: str = ""
    auto: bool = False
    style: str = "plain"  # для текста: ключ из TEXT_STYLES


TEXT_STYLES = {"outline": "с обводкой", "plate": "на подложке", "plain": "без фона"}


def text_font(width):
    f = QFont()
    f.setPointSize(10 + width * 2)
    f.setBold(True)
    return f


def draw_anns(p, anns, base, dpr, area):
    """Все пометки по порядку. Если есть фокус, сначала скрытые места, потом затемнение, а поверх него остальное:
    стрелки и подписи остаются яркими, скрытое не просвечивает."""
    focus = [a for a in anns if a.kind == "focus" and len(a.points) >= 2]
    if focus:
        for a in anns:
            if a.kind == "blur":
                draw_ann(p, a, base, dpr)
        holes = QPainterPath()
        for a in focus:
            hole = QPainterPath()
            hole.addRoundedRect(QRectF(QRect(a.points[0], a.points[-1]).normalized()), 8, 8)
            holes = holes.united(hole)
        dim = QPainterPath()
        dim.addRect(QRectF(area))
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillPath(dim.subtracted(holes), QColor(0, 0, 0, 150))
        p.restore()
    for a in anns:
        if a.kind != "focus" and not (focus and a.kind == "blur"):
            draw_ann(p, a, base, dpr)


def draw_ann(p, a, base=None, dpr=1.0):
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(Qt.BrushStyle.NoBrush)
    pts = a.points
    if a.kind == "text":
        f = text_font(a.width)
        at = QPointF(pts[0].x() + 2, pts[0].y() + QFontMetrics(f).ascent() + 2)
        if a.style == "outline":
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.WindingFill)  # контуры букв пересекаются: иначе в них остаются прорези
            path.addText(at, f, a.text)
            p.strokePath(path, QPen(contrast(a.color), max(3.0, f.pointSize() * 0.2), Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.fillPath(path, a.color)
        else:
            if a.style == "plate":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(a.color)
                p.drawRoundedRect(QRectF(ann_rect(a)), 6, 6)
            p.setFont(f)
            p.setPen(contrast(a.color) if a.style == "plate" else a.color)
            p.drawText(at, a.text)
    elif a.kind in ("pen", "marker"):
        if a.kind == "marker":
            c = QColor(a.color)
            c.setAlpha(110)
            pen = QPen(c, min(a.width, 6) * 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.RoundJoin)
        else:
            pen = QPen(a.color, a.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        path = QPainterPath(QPointF(pts[0]))
        for q in pts[1:] or pts:
            path.lineTo(QPointF(q))
        p.setPen(pen)
        p.drawPath(path)
    elif a.kind == "badge":  # нумерованная метка: цветной круг с белой обводкой и цифрой
        rad = 9 + a.width * 1.6
        c = QPointF(pts[0])
        p.setPen(QPen(QColor(255, 255, 255, 235), 1.6))
        p.setBrush(a.color)
        p.drawEllipse(c, rad, rad)
        f = QFont()
        f.setPixelSize(int(rad * (1.15 if len(a.text) < 2 else 0.9)))
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("white") if a.color.lightnessF() < 0.6 else QColor("black"))
        p.drawText(QRectF(c.x() - rad, c.y() - rad, rad * 2, rad * 2), int(Qt.AlignmentFlag.AlignCenter.value), a.text)
    elif a.kind == "blur":
        if base is not None and len(pts) >= 2:
            r = QRect(pts[0], pts[-1]).normalized()
            px = QRect(int(r.x() * dpr), int(r.y() * dpr), max(1, int(r.width() * dpr)), max(1, int(r.height() * dpr)))
            if prefs.blur_style == "pixel":  # прежний вариант: крупные квадраты
                src = base.copy(px)
                small = src.scaled(max(1, src.width() // 14), max(1, src.height() // 14),
                                   Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
                p.drawImage(r, small.scaled(src.size(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                            Qt.TransformationMode.FastTransformation))
            elif r.width() > 1 and r.height() > 1:
                # сила размытия от толщины (2 -> умеренное, 10 -> очень сильное); текст при любой силе нечитаем
                img = blurred_region(base, px, (16 + a.width * 4.5) * dpr)
                clip = QPainterPath()
                clip.addRoundedRect(QRectF(r), min(6, r.height() / 2), min(6, r.height() / 2))
                p.setClipPath(clip, Qt.ClipOperation.IntersectClip)
                p.drawImage(r, img)
    elif len(pts) >= 2:
        p0, p1 = pts[0], pts[-1]
        pen = QPen(a.color, a.width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        if a.kind == "rect":
            p.drawRect(QRect(p0, p1).normalized())
        elif a.kind == "ellipse":
            p.drawEllipse(QRect(p0, p1).normalized())
        elif a.kind == "arrow":
            # тонкая стрелка: сужающееся древко и узкий острый наконечник с вогнутой тыльной стороной
            dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
            length = math.hypot(dx, dy)
            if length >= 3:
                ux, uy = dx / length, dy / length
                nx, ny = -uy, ux
                w = a.width
                head = min(length * 0.8, 12 + min(w, 8) * 3.2)  # длина наконечника
                half = head * 0.29  # узкий: полуугол около 15 градусов
                bx, by = p1.x() - ux * head, p1.y() - uy * head  # основание наконечника
                nxb, nyb = p1.x() - ux * head * 0.78, p1.y() - uy * head * 0.78  # вогнутая вмятина сзади
                tail, neck = max(0.4, w * 0.2), max(0.9, w * 0.55)  # полутолщина древка: у хвоста и у шеи
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(a.color)
                p.drawPolygon(QPolygonF([
                    QPointF(p0.x() + nx * tail, p0.y() + ny * tail), QPointF(nxb + nx * neck, nyb + ny * neck),
                    QPointF(bx + nx * half, by + ny * half), QPointF(p1),
                    QPointF(bx - nx * half, by - ny * half), QPointF(nxb - nx * neck, nyb - ny * neck),
                    QPointF(p0.x() - nx * tail, p0.y() - ny * tail)]))
        else:
            p.drawLine(p0, p1)
    p.restore()


_BLUR_CACHE = collections.OrderedDict()


def soft_blur(img: QImage, r: QRect, radius: float) -> QImage:
    """Гауссово размытие области r (в пикселях img). Размывается с запасом вокруг, чтобы края не темнели,
    и на уменьшенной копии: так быстро даже для больших областей, а результат остаётся мягким."""
    pad = int(radius * 2) + 2
    big = r.adjusted(-pad, -pad, pad, pad).intersected(img.rect())
    crop = img.copy(big).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    k = min(1.0, 460 / max(crop.width(), crop.height(), 1), max(0.12, 8.0 / max(radius, 1.0)))
    small = crop.scaled(max(1, round(crop.width() * k)), max(1, round(crop.height() * k)),
                        Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    # поля из зеркального отражения: иначе размытие подтягивает прозрачность из-за края, и сквозь блюр виден оригинал
    w, h = small.width(), small.height()
    ps = int(radius * k * 2) + 3
    padded = QImage(w + 2 * ps, h + 2 * ps, QImage.Format.Format_ARGB32_Premultiplied)
    padded.fill(Qt.GlobalColor.transparent)
    pp = QPainter(padded)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            pp.drawImage(ps + dx * w, ps + dy * h, small.mirrored(dx != 0, dy != 0))
    pp.end()
    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(QPixmap.fromImage(padded))
    eff = QGraphicsBlurEffect()
    eff.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    eff.setBlurRadius(max(0.5, radius * k))
    item.setGraphicsEffect(eff)
    scene.addItem(item)
    out = QImage(padded.size(), QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    sp = QPainter(out)
    sp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    scene.render(sp, QRectF(out.rect()), QRectF(padded.rect()))
    sp.end()
    back = out.copy(ps, ps, w, h).scaled(crop.size(), Qt.AspectRatioMode.IgnoreAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation)
    return back.copy(r.translated(-big.topLeft()))


def blurred_region(base: QImage, r: QRect, radius: float) -> QImage:
    """soft_blur с кэшем: при каждой перерисовке одну и ту же область заново не размываем."""
    key = (base.cacheKey(), r.x(), r.y(), r.width(), r.height(), round(radius, 1))
    img = _BLUR_CACHE.get(key)
    if img is None:
        img = soft_blur(base, r, radius)
        _BLUR_CACHE[key] = img
        while len(_BLUR_CACHE) > 48:
            _BLUR_CACHE.popitem(last=False)
    else:
        _BLUR_CACHE.move_to_end(key)
    return img


def with_title(img: QImage, text: str, scale: float) -> QImage:
    """Тёмная полоса с заголовком над снимком и тонкой фирменной линией."""
    band = int(46 * scale)
    out = QImage(img.width(), img.height() + band, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(out)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    p.fillRect(0, 0, out.width(), band, QColor(28, 28, 30))
    g = QLinearGradient(0, 0, out.width(), 0)
    g.setColorAt(0, QColor(BRAND_A))
    g.setColorAt(1, QColor(BRAND_B))
    p.fillRect(0, band - int(3 * scale), out.width(), int(3 * scale), g)
    f = QFont()
    f.setPixelSize(int(21 * scale))
    f.setBold(True)
    p.setFont(f)
    p.setPen(QColor(245, 245, 247))
    pad = int(18 * scale)
    p.drawText(QRectF(pad, 0, out.width() - 2 * pad, band - int(3 * scale)),
               int(Qt.AlignmentFlag.AlignLeft.value | Qt.AlignmentFlag.AlignVCenter.value),
               QFontMetrics(f).elidedText(text, Qt.TextElideMode.ElideRight, out.width() - 2 * pad))
    p.drawImage(0, band, img)
    p.end()
    return out.convertToFormat(QImage.Format.Format_ARGB32)


def beautify(img: QImage, key: str, scale: float) -> QImage:
    """Снимок на градиентном фоне с полями, скруглением и мягкой тенью."""
    _, c1, c2 = BACKDROPS[key]
    pad = max(24, int(prefs.backdrop_pad * scale))
    rad = int(12 * scale)
    w, h = img.width() + 2 * pad, img.height() + 2 * pad
    out = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0, QColor(c1))
    g.setColorAt(1, QColor(c2))
    p.fillRect(out.rect(), g)
    shadow = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    shadow.fill(Qt.GlobalColor.transparent)
    sp = QPainter(shadow)
    sp.setRenderHint(QPainter.RenderHint.Antialiasing)
    sp.setPen(Qt.PenStyle.NoPen)
    sp.setBrush(QColor(0, 0, 0, 150))
    sp.drawRoundedRect(QRect(pad, pad + int(pad * 0.22), img.width(), img.height()), rad, rad)
    sp.end()
    p.drawImage(0, 0, soft_blur(shadow, shadow.rect(), pad * 0.45))
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(pad, pad, img.width(), img.height()), rad, rad)
    p.setClipPath(clip)
    p.drawImage(pad, pad, img)
    p.end()
    return out.convertToFormat(QImage.Format.Format_ARGB32)


def copy_ann(a):
    return Ann(a.kind, QColor(a.color), a.width, [QPoint(q) for q in a.points], a.text, a.auto, a.style)


def ann_sig(anns):
    """Сигнатура набора объектов: по ней видно, изменилось ли что-то."""
    return [(a.kind, tuple((q.x(), q.y()) for q in a.points), a.width, a.color.name(), a.text, a.style) for a in anns]


def _overlap(a, b):
    """Доля меньшего прямоугольника, закрытая другим."""
    i = a.intersected(b)
    return i.width() * i.height() / max(1, min(a.width() * a.height(), b.width() * b.height())) if i.isValid() else 0.0


def _seg_dist(p, a, b):
    dx, dy = b.x() - a.x(), b.y() - a.y()
    if dx == 0 and dy == 0:
        return math.hypot(p.x() - a.x(), p.y() - a.y())
    t = max(0.0, min(1.0, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / (dx * dx + dy * dy)))
    return math.hypot(p.x() - (a.x() + t * dx), p.y() - (a.y() + t * dy))


def ann_rect(a):
    """Ограничивающий прямоугольник объекта."""
    pts = a.points
    if a.kind == "text":
        fm = QFontMetrics(text_font(a.width))
        r = QRect(pts[0].x(), pts[0].y(), fm.horizontalAdvance(a.text) + 6, fm.height() + 4)
        return r.adjusted(-6, -2, 6, 2) if a.style == "plate" else r
    if a.kind == "badge":
        r = int(9 + a.width * 1.6)
        return QRect(pts[0].x() - r, pts[0].y() - r, r * 2, r * 2)
    xs, ys = [q.x() for q in pts], [q.y() for q in pts]
    pad = int((min(a.width, 6) * 5 if a.kind == "marker" else a.width) / 2) + 3
    return QRect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)).adjusted(-pad, -pad, pad, pad)


def ann_hit(a, pos, tol=6):
    """Попадает ли точка в объект (с запасом tol пикселей, чтобы тонкую линию было легко схватить)."""
    pts = a.points
    if not pts:
        return False
    if a.kind in ("pen", "marker"):
        half = (min(a.width, 6) * 5 if a.kind == "marker" else a.width) / 2 + tol
        if len(pts) == 1:
            return math.hypot(pos.x() - pts[0].x(), pos.y() - pts[0].y()) <= half
        return any(_seg_dist(pos, pts[i], pts[i + 1]) <= half for i in range(len(pts) - 1))
    if a.kind in ("line", "arrow"):
        return len(pts) >= 2 and _seg_dist(pos, pts[0], pts[-1]) <= a.width / 2 + tol + (3 if a.kind == "arrow" else 0)
    if a.kind in ("rect", "ellipse", "blur", "focus") and len(pts) >= 2:
        r = QRect(pts[0], pts[-1]).normalized()
        if a.kind == "blur":
            return r.adjusted(-2, -2, 2, 2).contains(pos)
        if a.kind in ("rect", "focus"):  # фокус берётся за край: внутри него лежат другие пометки
            outer, inner = r.adjusted(-tol, -tol, tol, tol), r.adjusted(tol, tol, -tol, -tol)
            return outer.contains(pos) and not (inner.width() > 0 and inner.height() > 0 and inner.contains(pos))
        rx, ry = max(r.width() / 2, 1), max(r.height() / 2, 1)
        v = math.hypot((pos.x() - r.center().x()) / rx, (pos.y() - r.center().y()) / ry)
        return abs(v - 1) * min(rx, ry) <= tol + a.width / 2
    return ann_rect(a).contains(pos)  # текст и метки


def constrain(p0, p, kind):
    """Shift: линии и стрелки по углам кратным 45 градусам, рамки и эллипсы становятся квадратом и кругом."""
    dx, dy = p.x() - p0.x(), p.y() - p0.y()
    if kind in ("line", "arrow"):
        step = math.pi / 4
        ang = round(math.atan2(dy, dx) / step) * step
        length = math.hypot(dx, dy)
        return QPoint(round(p0.x() + length * math.cos(ang)), round(p0.y() + length * math.sin(ang)))
    if kind in ("rect", "ellipse", "blur", "focus"):
        m = max(abs(dx), abs(dy))
        return QPoint(p0.x() + (m if dx >= 0 else -m), p0.y() + (m if dy >= 0 else -m))
    return p
