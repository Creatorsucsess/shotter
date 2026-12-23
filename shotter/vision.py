"""Распознавание на устройстве: текст, лица, QR-коды. Саму работу делает система, см. vision_mac.py и vision_win.py."""
import re

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QGuiApplication, QImage

from .config import WINDOWS, log
from .files import save_text_history

if WINDOWS:
    from . import vision_win as engine
else:
    from . import vision_mac as engine


def find_faces(pic):
    """Лица на картинке: рамки в долях картинки, начало слева сверху."""
    out = []
    for part, top, k, *_ in _tiles(pic):
        for b in engine.faces(part):
            out.append((b.origin.x, top + k * (1 - b.origin.y - b.size.height), b.size.width, k * b.size.height))
    return out


class ScanError(Exception):
    """Проверка на конфиденциальные данные не завершилась; boxes: что успели найти."""

    def __init__(self, boxes):
        super().__init__("проверка снимка не завершена")
        self.boxes = boxes


TILE, TILE_OVER = 3000, 240  # высокую картинку система ужимает целиком, и мелкий текст пропадает: режем на части


def _tiles(pic):
    """Куски картинки: (кусок, верх и высота в долях картинки, границы строк, за которые он отвечает)."""
    w, h = engine.size(pic)
    if h <= max(TILE * 1.4, w * 1.5):
        return [(pic, 0.0, 1.0, -1.0, 2.0)]
    out, y = [], 0
    while True:
        end = min(h, y + TILE)
        out.append((engine.crop(pic, y, end - y), y / h, (end - y) / h, -1.0 if y == 0 else (y + TILE_OVER / 2) / h,
                    2.0 if end == h else (end - TILE_OVER / 2) / h))
        if end == h:
            return out
        y = end - TILE_OVER


def _read_lines(pic):
    """Строки со всей картинки: (объект строки, верх и высота куска, на котором она найдена)."""
    out, seen = [], []
    near = 14 / max(1, engine.size(pic)[1])  # на стыке рамка одной строки в двух кусках чуть разная
    tiles = _tiles(pic)
    for part, top, k, lo, hi in tiles:
        fresh = []
        for c in reading_order(engine.text_lines(part)):
            if len(tiles) > 1:
                obs = c.boundingBoxForRange_error_((0, len(c.string())), None)[0]
                if obs is not None:
                    b = obs.boundingBox()
                    y, x0, x1 = top + k * (1 - b.origin.y - b.size.height / 2), b.origin.x, b.origin.x + b.size.width
                    if not lo - near <= y < hi + near:
                        continue  # строка из общей полосы: её отдаст соседний кусок
                    if any(abs(y - y2) < near and min(x1, b2) > max(x0, a2) for y2, a2, b2 in seen):
                        continue
                    fresh.append((y, x0, x1))
            out.append((c, top, k))
        seen = fresh
    return out


def ocr_file_text(path):
    """Распознаёт текст в файле в фоновом потоке (индексация библиотеки).
    None: распознать не удалось (в индекс такое не пишем, чтобы попробовать снова)."""
    try:
        pic = engine.picture_from_file(path)
        return "" if pic is None else "\n".join(c.string() for c, _t, _k in _read_lines(pic))
    except Exception as ex:
        log.warning("не удалось распознать файл %s: %s", path, ex)
        return None


def reading_order(items):
    """Сверху вниз, а внутри одной строки слева направо: [(рамка, объект)] -> объекты.
    Рамки в одной строке отличаются по высоте на пару пикселей, простая сортировка по y их перемешивает."""
    rows = []
    for b, obj in sorted(items, key=lambda it: -(it[0].origin.y + it[0].size.height / 2)):
        cy, h = b.origin.y + b.size.height / 2, b.size.height
        if rows and abs(rows[-1][0] - cy) <= 0.5 * min(rows[-1][1], h):
            rows[-1][2].append((b.origin.x, obj))
        else:
            rows.append((cy, h, [(b.origin.x, obj)]))
    return [obj for _cy, _h, row in rows for _x, obj in sorted(row, key=lambda t: t[0])]


def ocr_image(img: QImage):
    """Текст на картинке ("" если его нет) или None, если распознавание не сработало."""
    try:
        return "\n".join(c.string() for c, _t, _k in _read_lines(engine.picture(img)))
    except Exception:
        log.exception("распознавание текста не сработало")
        return None


def find_codes(img: QImage):
    """Содержимое QR-кодов на картинке, без повторов."""
    try:
        out = [c.strip() for part, *_ in _tiles(engine.picture(img)) for c in engine.codes(part)]
        return [c for c in dict.fromkeys(out) if c]
    except Exception:
        log.exception("поиск QR-кодов не сработал")
        return []


def read_image(img: QImage):
    """Текст (None, если распознавание сорвалось) и содержимое QR-кодов."""
    text = ocr_image(img)
    return (text.strip() if text is not None else None), find_codes(img)


def is_link(text):
    url = QUrl(text, QUrl.ParsingMode.StrictMode)
    return url.isValid() and url.scheme().lower() in ("http", "https") and bool(url.host())


def deliver_text(text, codes):
    """Кладёт распознанное в буфер (текст, а если его нет, то содержимое QR-кода) и в историю."""
    QGuiApplication.clipboard().setText(text or "\n".join(codes))
    path = save_text_history("\n".join([text] * bool(text) + codes))
    if not text:
        return "QR-код скопирован", path
    return f"Текст скопирован ({len(text)} симв.)" + (", есть QR-код" if codes else ""), path


def ocr_words(img: QImage):
    """Слова с рамками: [(текст, x, y, w, h)] в пикселях картинки, начало слева сверху."""
    W, H = img.width(), img.height()
    out = []
    for line, top, k in _read_lines(engine.picture(img)):
        text = line.string()
        for m in re.finditer(r"\S+", text):
            obs = line.boundingBoxForRange_error_((m.start(), m.end() - m.start()), None)[0]
            if obs is None:
                continue
            b = obs.boundingBox()
            out.append((m.group(), b.origin.x * W, (top + k * (1 - b.origin.y - b.size.height)) * H,
                        b.size.width * W, k * b.size.height * H))
    return out
