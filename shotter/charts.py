"""Таблица на снимке -> данные -> график."""
import math
import re

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPen

from .sensitive import DATE_LIKE

UNIT_WORDS = {"%", "₽", "$", "€", "£", "руб", "руб.", "р", "р.", "тыс", "тыс.", "млн", "млн.", "млрд", "млрд.", "к", "k",
              "m", "bn", "usd", "eur", "rub", "шт", "шт.", "кг", "г", "км", "м", "ч", "мин", "сек", "с", "x", "х"}
NUM_RE = re.compile(r"[-−–]?\d[\d  \s.,]*\d|[-−–]?\d")
CHART_COLORS = ["#0a84ff", "#30d158", "#ff9f0a", "#bf5af2", "#ff453a", "#64d2ff", "#ffd60a", "#ac8e68"]


def parse_number(s):
    """Число из ячейки таблицы: «1 234,5», «12%», «$100», «(120)», «15 400 руб.». Не число: даты, время, слова с цифрами."""
    t = s.strip()
    if not t or DATE_LIKE.search(t) or re.search(r"\d{1,2}:\d{2}", t):
        return None
    m = NUM_RE.search(t)
    if not m:
        return None
    rest = t[:m.start()] + " " + t[m.end():]
    for w in re.findall(r"[^\W\d_]+\.?|[%₽$€£()]", rest):
        if w.lower() not in UNIT_WORDS and w not in "()":
            return None  # «Q1», «Неделя 3»: это подписи, а не значения
    num = m.group().replace("−", "-").replace("–", "-")
    num = re.sub(r"[\s\u00a0\u202f]", "", num)
    neg = num.startswith("-") or (t.startswith("(") and t.endswith(")"))
    num = num.lstrip("-")
    if "," in num and "." in num:
        dec = "," if num.rfind(",") > num.rfind(".") else "."
        num = num.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in num:
        parts = num.split(",")
        thousands = 1 <= len(parts[0]) <= 3 and parts[0] != "0" and all(len(x) == 3 for x in parts[1:])
        if not thousands and len(parts) > 2:
            return None
        num = "".join(parts) if thousands else num.replace(",", ".")  # «1,234» тысячи, «0,125» дробь
    elif num.count(".") > 1:
        parts = num.split(".")
        if not all(len(x) == 3 for x in parts[1:]):
            return None
        num = "".join(parts)
    try:
        v = float(num)
    except ValueError:
        return None
    return -v if neg else v


def build_table(words):
    """Собирает таблицу из слов с координатами: строки по вертикали, ячейки по разрывам, столбцы по перекрытию."""
    if len(words) < 4:
        return None
    med_h = sorted(w[4] for w in words)[len(words) // 2]
    rows = []
    for w in sorted(words, key=lambda w: w[2] + w[4] / 2):
        cy = w[2] + w[4] / 2
        # строка определяется по первому слову, без «сползания» среднего: иначе однострочные заголовки между
        # строками двухстрочного заголовка склеивали бы все три уровня в одну строку
        if rows and abs(cy - rows[-1][0]) <= 0.45 * med_h:
            rows[-1][1].append(w)
        else:
            rows.append([cy, [w]])
    table = []
    for _cy, ws in rows:
        ws.sort(key=lambda w: w[1])
        cells = []
        for w in ws:
            x0, x1 = w[1], w[1] + w[3]
            if cells and x0 - cells[-1]["x1"] <= 0.55 * med_h:  # слова рядом: одна ячейка
                cells[-1]["text"] += " " + w[0]
                cells[-1]["x1"] = max(cells[-1]["x1"], x1)
            else:
                cells.append({"text": w[0], "x0": x0, "x1": x1})
        table.append(cells)
    title, body = "", list(table)
    # одна нечисловая ячейка над строкой с несколькими ячейками: заголовок таблицы
    if len(body) >= 3 and len(body[0]) == 1 and len(body[1]) >= 2 and parse_number(body[0][0]["text"]) is None:
        title = body.pop(0)[0]["text"]
    if len(body) < 2:
        return None
    spans = sorted((c["x0"], c["x1"]) for r in ([r for r in body if len(r) >= 2] or body) for c in r)
    cols, tol = [], 0.3 * med_h
    for x0, x1 in spans:
        if cols and x0 <= cols[-1][1] + tol:
            cols[-1][1] = max(cols[-1][1], x1)
        else:
            cols.append([x0, x1])
    if len(cols) < 2:
        return None

    def col_of(c):
        best, best_ov = 0, -1e9
        for j, (a, b) in enumerate(cols):
            ov = min(c["x1"], b) - max(c["x0"], a)
            if ov > best_ov:
                best, best_ov = j, ov
        return best

    out = []
    for cells in body:
        row = [""] * len(cols)
        for c in cells:
            j = col_of(c)
            row[j] = (row[j] + " " + c["text"]).strip()
        if any(row):
            out.append(row)
    return {"title": title, "rows": out} if len(out) >= 2 else None


def with_header(rows):
    """Первая строка таблицы всегда заголовок. Заголовок из нескольких строк («Цена» над «(руб.)») склеивается;
    если заголовка нет совсем, подставляется свой."""
    ncol = max(len(r) for r in rows)
    rows = [list(r) + [""] * (ncol - len(r)) for r in rows]
    k = 0
    while k < len(rows) - 1 and not any(parse_number(c) is not None for c in rows[k]):
        k += 1  # строки до первой, где есть числа, считаем заголовком
    if k >= 2:
        head = [" ".join(rows[i][j] for i in range(k) if rows[i][j].strip()) for j in range(ncol)]
        rows = [head] + rows[k:]
    elif k == 0:
        rows.insert(0, ["Категория"] + [f"Показатель {n}" for n in range(1, ncol)])
    return rows


def _index_like(vals):
    ints = all(v is not None and v == int(v) for v in vals) and bool(vals)
    return ints and (all(1900 <= v <= 2100 for v in vals) or [int(v) for v in vals] == list(range(1, len(vals) + 1)))


def dataset_from_rows(rows, title=""):
    """Данные для графика из таблицы: подписи, числовые ряды, единица измерения."""
    if not rows or len(rows) < 2:
        return None
    ncol = max(len(r) for r in rows)
    rows = [list(r) + [""] * (ncol - len(r)) for r in rows]
    header, data = rows[0], rows[1:]
    nums = [[parse_number(c) for c in r] for r in data]
    numeric = []
    for j in range(ncol):
        filled = sum(1 for r in data if r[j].strip())
        if filled and sum(1 for r in nums if r[j] is not None) / filled >= 0.6:
            numeric.append(j)
    text_cols = [j for j in range(ncol) if j not in numeric]
    col0 = [r[0] for r in nums]
    label_col = text_cols[0] if text_cols else (0 if _index_like(col0) else None)
    series_cols = [j for j in numeric if j != label_col and not (j == 0 and label_col is not None and _index_like(col0))]
    if not series_cols:
        return None
    cats = [(data[i][label_col].strip() if label_col is not None else "") or str(i + 1) for i in range(len(data))]
    series = [{"name": header[j].strip() or f"Показатель {k + 1}",
               "values": [r[j] if r[j] is not None else 0.0 for r in nums]} for k, j in enumerate(series_cols)]
    cells = [data[i][j] for i in range(len(data)) for j in series_cols]
    unit = "%" if cells and sum("%" in c for c in cells) > len(cells) / 2 else ""
    return {"title": title, "categories": cats, "series": series, "unit": unit, "rows": rows}


def nice_ticks(lo, hi, n=5):
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start, end = math.floor(lo / step) * step, math.ceil(hi / step) * step
    ticks, v = [], start
    while v <= end + step * 1e-6:
        ticks.append(round(v, 10))
        v += step
    return ticks


def fmt_value(v, unit=""):
    if abs(v - round(v)) < 1e-9:
        s = f"{int(round(v)):,}".replace(",", "\u00a0")
    else:
        s = f"{v:,.2f}".rstrip("0").rstrip(".").replace(",", "\u00a0").replace(".", ",")
    return s + ("%" if unit == "%" else "")


def fmt_axis(v, unit=""):
    a = abs(v)
    if a >= 1e9:
        return f"{v / 1e9:g}".replace(".", ",") + " млрд"
    if a >= 1e6:
        return f"{v / 1e6:g}".replace(".", ",") + " млн"
    if a >= 1e4:
        return f"{v / 1e3:g}".replace(".", ",") + " тыс"
    return fmt_value(v, unit)


def _chart_font(px, bold=False):
    f = QFont()
    f.setPixelSize(round(px * 1.2))  # запас на уменьшение: в окне и в чатах график видят втрое мельче
    f.setBold(bold)
    return f


def _top_rounded(rect: QRectF, r: float, up: bool):
    """Столбик со скруглёнными концами с той стороны, где он «растёт»."""
    r = min(r, rect.width() / 2, rect.height())
    path = QPainterPath()
    if up:
        path.moveTo(rect.left(), rect.bottom())
        path.lineTo(rect.left(), rect.top() + r)
        path.quadTo(rect.left(), rect.top(), rect.left() + r, rect.top())
        path.lineTo(rect.right() - r, rect.top())
        path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + r)
        path.lineTo(rect.right(), rect.bottom())
    else:
        path.moveTo(rect.left(), rect.top())
        path.lineTo(rect.left(), rect.bottom() - r)
        path.quadTo(rect.left(), rect.bottom(), rect.left() + r, rect.bottom())
        path.lineTo(rect.right() - r, rect.bottom())
        path.quadTo(rect.right(), rect.bottom(), rect.right(), rect.bottom() - r)
        path.lineTo(rect.right(), rect.top())
    path.closeSubpath()
    return path


def render_chart(ds, kind="bar", title=None, dark=False, scale=2.0, values=True):
    """Рисует график: столбцы, линия или кольцевая диаграмма. Возвращает QImage в удвоенном разрешении."""
    W, H = 1280, 760
    img = QImage(int(W * scale), int(H * scale), QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.scale(scale, scale)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                     | QPainter.RenderHint.SmoothPixmapTransform)
    bg, fg, muted, grid = ((QColor(28, 28, 30), QColor(245, 245, 247), QColor(152, 152, 160), QColor(255, 255, 255, 28))
                           if dark else (QColor(255, 255, 255), QColor(29, 29, 31), QColor(110, 110, 118),
                                         QColor(0, 0, 0, 24)))
    p.fillRect(0, 0, W, H, bg)
    unit = ds.get("unit", "")
    series, cats = ds["series"], ds["categories"]
    ttl = ds["title"] if title is None else title
    top = 48
    if ttl:
        p.setFont(_chart_font(32, True))
        p.setPen(fg)
        p.drawText(QRectF(56, 30, W - 112, 46), int(Qt.AlignmentFlag.AlignLeft.value | Qt.AlignmentFlag.AlignVCenter.value),
                   QFontMetrics(p.font()).elidedText(ttl, Qt.TextElideMode.ElideRight, W - 112))
        top = 100
    if kind == "pie" and (not series or any(v < 0 for v in series[0]["values"]) or sum(series[0]["values"]) <= 0):
        kind = "bar"  # круг нельзя построить из отрицательных значений
    if kind == "pie":
        _draw_pie(p, ds, W, H, top, bg, fg, muted)
        p.end()
        return img
    if len(series) > 1:  # легенда
        x = 56
        p.setFont(_chart_font(16))
        fm = QFontMetrics(p.font())
        for i, s in enumerate(series):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(CHART_COLORS[i % 8]))
            p.drawEllipse(QPointF(x + 7, top + 12), 7, 7)
            p.setPen(fg)
            name = fm.elidedText(s["name"], Qt.TextElideMode.ElideRight, 220)
            p.drawText(QPointF(x + 22, top + 18), name)
            x += 22 + fm.horizontalAdvance(name) + 34
        top += 44
    pl, pr, pt, pb = 118, W - 56, top + 24, H - 108
    vals = [v for s in series for v in s["values"]]
    ticks = nice_ticks(min(0, min(vals)), max(0, max(vals)))
    ymin, ymax = ticks[0], ticks[-1]

    def Y(v):
        return pb - (v - ymin) / (ymax - ymin) * (pb - pt)

    p.setFont(_chart_font(15))
    for t in ticks:  # сетка и подписи оси
        y = Y(t)
        p.setPen(QPen(grid, 1.5))
        p.drawLine(QPointF(pl, y), QPointF(pr, y))
        p.setPen(muted)
        p.drawText(QRectF(0, y - 12, pl - 14, 24), int(Qt.AlignmentFlag.AlignRight.value | Qt.AlignmentFlag.AlignVCenter.value),
                   fmt_axis(t, unit))
    n, k = len(cats), len(series)
    gw = (pr - pl) / max(n, 1)
    if kind == "line":
        for si, s in enumerate(series):
            col = QColor(CHART_COLORS[si % 8])
            pts = [QPointF(pl + (i + 0.5) * gw, Y(v)) for i, v in enumerate(s["values"])]
            if k == 1 and len(pts) > 1:  # заливка под линией у единственного ряда
                area = QPainterPath(QPointF(pts[0].x(), Y(max(ymin, 0))))
                for q in pts:
                    area.lineTo(q)
                area.lineTo(QPointF(pts[-1].x(), Y(max(ymin, 0))))
                area.closeSubpath()
                g = QLinearGradient(0, pt, 0, pb)
                top_c, bot_c = QColor(col), QColor(col)
                top_c.setAlpha(90)
                bot_c.setAlpha(0)
                g.setColorAt(0, top_c)
                g.setColorAt(1, bot_c)
                p.fillPath(area, g)
            p.setPen(QPen(col, 4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)
            for i, q in enumerate(pts):
                p.setBrush(bg)
                p.setPen(QPen(col, 3.5))
                p.drawEllipse(q, 6, 6)
                if values and n <= 16:
                    p.setFont(_chart_font(14, True))
                    p.setPen(fg)
                    v = s["values"][i]
                    p.drawText(QRectF(q.x() - 60, q.y() - 34 if v >= 0 else q.y() + 10, 120, 22),
                               int(Qt.AlignmentFlag.AlignCenter.value), fmt_value(v, unit))
    else:
        bw = min(76, gw * 0.62 / k)
        gap = 6 if k > 1 else 0
        total = k * bw + (k - 1) * gap
        lab_fm = QFontMetrics(_chart_font(14, True))
        widest = max((lab_fm.horizontalAdvance(fmt_value(v, unit)) for sr in series for v in sr["values"]), default=0)
        show_labels = values and n * k <= 28 and widest <= (bw + gap + 4 if k > 1 else gw * 0.9)
        for i in range(n):
            x0 = pl + i * gw + (gw - total) / 2
            for si, s in enumerate(series):
                v = s["values"][i]
                col = QColor(CHART_COLORS[si % 8])
                y1, y2 = Y(max(v, 0)), Y(min(v, 0))
                rect = QRectF(x0 + si * (bw + gap), y1, bw, max(y2 - y1, 2))
                g = QLinearGradient(0, rect.top(), 0, rect.bottom())
                g.setColorAt(0, col.lighter(120) if v >= 0 else col)
                g.setColorAt(1, col if v >= 0 else col.lighter(120))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(g)
                p.drawPath(_top_rounded(rect, 10, v >= 0))
                if show_labels:
                    p.setFont(_chart_font(14, True))
                    p.setPen(fg)
                    p.drawText(QRectF(rect.center().x() - 70, (y1 - 28) if v >= 0 else (y2 + 6), 140, 22),
                               int(Qt.AlignmentFlag.AlignCenter.value), fmt_value(v, unit))
    p.setFont(_chart_font(15))  # подписи категорий
    fm = QFontMetrics(p.font())
    widest = max((fm.horizontalAdvance(c) for c in cats), default=0)
    p.setPen(fg)
    for i, c in enumerate(cats):
        cx = pl + (i + 0.5) * gw
        if widest > gw * 0.92:  # длинные подписи наклоняем
            p.save()
            p.translate(cx, pb + 18)
            p.rotate(-32)
            p.drawText(QRectF(-260, -11, 260, 22), int(Qt.AlignmentFlag.AlignRight.value | Qt.AlignmentFlag.AlignVCenter.value),
                       fm.elidedText(c, Qt.TextElideMode.ElideRight, 260))
            p.restore()
        else:
            p.drawText(QRectF(cx - gw / 2, pb + 12, gw, 24), int(Qt.AlignmentFlag.AlignCenter.value),
                       fm.elidedText(c, Qt.TextElideMode.ElideRight, int(gw)))
    p.end()
    return img


def _draw_pie(p, ds, W, H, top, bg, fg, muted):
    s = ds["series"][0]
    items = list(zip(ds["categories"], s["values"]))
    if len(items) > 10:  # мелкие доли объединяем, чтобы подписи читались
        items.sort(key=lambda x: -x[1])
        items = items[:9] + [("Другое", sum(v for _, v in items[9:]))]
    total = sum(v for _, v in items)
    unit = ds.get("unit", "")
    R = min(250.0, (H - top - 70) / 2)
    cx, cy = 56 + R + 20, top + (H - top) / 2 - 10
    start = 90 * 16
    for i, (_, v) in enumerate(items):
        span = -v / total * 360 * 16
        p.setPen(QPen(bg, 4))
        p.setBrush(QColor(CHART_COLORS[i % 8]))
        p.drawPie(QRectF(cx - R, cy - R, R * 2, R * 2), int(start), int(span))
        start += span
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(bg)
    p.drawEllipse(QPointF(cx, cy), R * 0.58, R * 0.58)
    p.setPen(fg)
    p.setFont(_chart_font(40, True))
    p.drawText(QRectF(cx - R * 0.55, cy - 34, R * 1.1, 46), int(Qt.AlignmentFlag.AlignCenter.value), fmt_value(total, unit))
    p.setPen(muted)
    p.setFont(_chart_font(17))
    p.drawText(QRectF(cx - R * 0.55, cy + 12, R * 1.1, 26), int(Qt.AlignmentFlag.AlignCenter.value),
               QFontMetrics(p.font()).elidedText(s["name"], Qt.TextElideMode.ElideRight, int(R * 1.1)))
    x0, y, step = cx + R + 70, cy - min(len(items), 10) * 21, 42
    fm = QFontMetrics(_chart_font(18))
    for i, (name, v) in enumerate(items):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(CHART_COLORS[i % 8]))
        p.drawRoundedRect(QRectF(x0, y + i * step + 6, 18, 18), 5, 5)
        p.setFont(_chart_font(18))
        p.setPen(fg)
        p.drawText(QRectF(x0 + 32, y + i * step, 330, 30), int(Qt.AlignmentFlag.AlignLeft.value | Qt.AlignmentFlag.AlignVCenter.value),
                   fm.elidedText(name, Qt.TextElideMode.ElideRight, 320))
        p.setFont(_chart_font(18, True))
        p.drawText(QRectF(x0 + 360, y + i * step, 130, 30), int(Qt.AlignmentFlag.AlignRight.value | Qt.AlignmentFlag.AlignVCenter.value),
                   fmt_value(v, unit))
        p.setFont(_chart_font(16))
        p.setPen(muted)
        p.drawText(QRectF(x0 + 495, y + i * step, 70, 30), int(Qt.AlignmentFlag.AlignRight.value | Qt.AlignmentFlag.AlignVCenter.value),
                   f"{v / total * 100:.0f}%".replace(".", ","))
