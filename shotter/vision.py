"""Распознавание на устройстве (Vision): текст, лица, QR-коды."""
import re

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QGuiApplication, QImage

from .config import log
from .files import save_text_history


def _cg_image(img: QImage):
    """QImage -> CGImage копией пикселей: без сжатия в PNG и обратно, поэтому быстрее и годится для фонового потока."""
    import Quartz
    img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    bits = img.constBits()
    bits.setsize(img.sizeInBytes())
    raw = bytes(bits)
    return Quartz.CGImageCreate(
        img.width(), img.height(), 8, 32, img.bytesPerLine(), Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB),
        Quartz.kCGImageAlphaPremultipliedFirst | Quartz.kCGBitmapByteOrder32Little,
        Quartz.CGDataProviderCreateWithCFData(raw), None, False, Quartz.kCGRenderingIntentDefault)


def find_faces(cg):
    """Лица на картинке (системный Vision): рамки в долях картинки, начало слева сверху."""
    import Vision
    out = []
    for part, top, k, *_ in _tiles(cg):
        req = Vision.VNDetectFaceRectanglesRequest.alloc().init()
        _perform(_handler(part), req)
        for r in req.results() or []:
            b = r.boundingBox()
            out.append((b.origin.x, top + k * (1 - b.origin.y - b.size.height), b.size.width, k * b.size.height))
    return out


def _perform(handler, req):
    """Vision об ошибке не бросает исключение, а возвращает False: без проверки сбой выглядит как «ничего не найдено»."""
    ok, err = handler.performRequests_error_([req], None)
    if not ok:
        raise RuntimeError(f"Vision: {err}")


class ScanError(Exception):
    """Проверка на конфиденциальные данные не завершилась; boxes: что успели найти."""

    def __init__(self, boxes):
        super().__init__("проверка снимка не завершена")
        self.boxes = boxes


TILE, TILE_OVER = 3000, 240  # высокую картинку Vision ужимает целиком, и мелкий текст пропадает: режем на части


def _tiles(cg):
    """Куски картинки: (кусок, верх и высота в долях картинки, границы строк, за которые он отвечает)."""
    import Quartz
    w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
    if h <= max(TILE * 1.4, w * 1.5):
        return [(cg, 0.0, 1.0, -1.0, 2.0)]
    out, y = [], 0
    while True:
        end = min(h, y + TILE)
        part = Quartz.CGImageCreateWithImageInRect(cg, ((0, y), (w, end - y)))
        out.append((part, y / h, (end - y) / h, -1.0 if y == 0 else (y + TILE_OVER / 2) / h,
                    2.0 if end == h else (end - TILE_OVER / 2) / h))
        if end == h:
            return out
        y = end - TILE_OVER


def _handler(cg):
    import Vision
    return Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg, {})


def _read_lines(cg):
    """Строки со всей картинки: (объект строки, верх и высота куска, на котором она найдена)."""
    import Quartz
    out, seen = [], []
    near = 14 / max(1, Quartz.CGImageGetHeight(cg))  # на стыке рамка одной строки в двух кусках чуть разная
    tiles = _tiles(cg)
    for part, top, k, lo, hi in tiles:
        fresh = []
        for c in _recognize_with(_handler(part)):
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
    """Распознаёт текст в файле, отдавая системе готовые байты. Qt не используется, поэтому безопасно
    вызывать из фонового потока (индексация библиотеки), пока основной поток сохраняет картинки.
    None: распознать не удалось (в индекс такое не пишем, чтобы попробовать снова)."""
    try:
        import Quartz
        from Foundation import NSData
        data = NSData.dataWithContentsOfFile_(str(path))
        if not data:
            return ""
        source = Quartz.CGImageSourceCreateWithData(data, None)
        cg = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None) if source else None
        if cg is not None and len(_tiles(cg)) > 1:
            return "\n".join(c.string() for c, _t, _k in _read_lines(cg))
        return "\n".join(c.string() for c in _recognize_data(data))
    except Exception as ex:
        log.warning("не удалось распознать файл %s: %s", path, ex)
        return None


def _recognize_data(data):
    import Vision
    return _recognize_with(Vision.VNImageRequestHandler.alloc().initWithData_options_(data, {}))


def _recognize_with(handler):
    """Строки текста (VNRecognizedText), сверху вниз. Системный Vision, macOS 10.15+, без внешних сервисов."""
    import Vision
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setRecognitionLanguages_(["ru-RU", "en-US"])
    _perform(handler, req)
    items = [(r.boundingBox(), r) for r in req.results() or []]
    return [c for r in reading_order(items) for c in r.topCandidates_(1)[:1]]


def reading_order(items):
    """Сверху вниз, а внутри одной строки слева направо: [(рамка Vision, объект)] -> объекты.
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
        return "\n".join(c.string() for c, _t, _k in _read_lines(_cg_image(img)))
    except Exception:
        log.exception("распознавание текста не сработало")
        return None


def find_codes(img: QImage):
    """Содержимое QR-кодов на картинке, без повторов."""
    try:
        import Vision
        out = []
        for part, *_ in _tiles(_cg_image(img)):
            req = Vision.VNDetectBarcodesRequest.alloc().init()
            req.setSymbologies_([Vision.VNBarcodeSymbologyQR, Vision.VNBarcodeSymbologyMicroQR])
            _perform(_handler(part), req)
            found = sorted(req.results() or [], key=lambda r: (-r.boundingBox().origin.y, r.boundingBox().origin.x))
            out += [str(r.payloadStringValue()).strip() for r in found if r.payloadStringValue()]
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
    for line, top, k in _read_lines(_cg_image(img)):
        text = line.string()
        for m in re.finditer(r"\S+", text):
            obs = line.boundingBoxForRange_error_((m.start(), m.end() - m.start()), None)[0]
            if obs is None:
                continue
            b = obs.boundingBox()
            out.append((m.group(), b.origin.x * W, (top + k * (1 - b.origin.y - b.size.height)) * H,
                        b.size.width * W, k * b.size.height * H))
    return out
