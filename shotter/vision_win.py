"""Распознавание Windows: текст и лица ищет сама система, QR-коды читает zxing. В сеть ничего не уходит.

Рамки отдаются в том же виде, что у Vision на macOS: доли картинки, начало слева снизу."""
import re
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage

from .config import log

LANGUAGES = ("ru", "en-US")  # русский распознаватель читает и латиницу, поэтому он первый
FACE_SIDE = 1600  # больше поиску лиц не нужно
# ждать ответа системы в потоке с окнами нельзя, поэтому все вызовы идут через один рабочий поток
_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")


def picture(img: QImage):
    return img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


def picture_from_file(path):
    img = QImage(str(path))
    return None if img.isNull() else picture(img)


def size(pic):
    return pic.width(), pic.height()


def crop(pic, y, h):
    """Полоса картинки во всю ширину."""
    return pic.copy(0, y, pic.width(), h)


def _box(x, y, w, h):
    """Рамка в пикселях долей картинки (начало слева сверху) -> рамка как у Vision (начало слева снизу)."""
    return SimpleNamespace(origin=SimpleNamespace(x=x, y=1 - y - h), size=SimpleNamespace(width=w, height=h))


class Line:
    """Строка текста с тем же доступом к рамке любого куска, что у VNRecognizedText."""

    def __init__(self, words):
        """words: [(слово, x, y, w, h)] в долях картинки, начало слева сверху."""
        self.words, self.text = [], ""
        for word, x, y, w, h in words:
            self.text += " " * bool(self.text)
            self.words.append((len(self.text), word, x, y, w, h))
            self.text += word

    def string(self):
        return self.text

    def boundingBoxForRange_error_(self, span, _error):
        start, end = span[0], span[0] + span[1]
        parts = []
        for at, word, x, y, w, h in self.words:
            a, b = max(start, at) - at, min(end, at + len(word)) - at
            if a < b:  # внутри слова система рамок букв не даёт: считаем буквы одинаковой ширины
                parts.append((x + w * a / len(word), y, x + w * b / len(word), y + h))
        if not parts:
            return None, None
        x0, y0 = min(p[0] for p in parts), min(p[1] for p in parts)
        x1, y1 = max(p[2] for p in parts), max(p[3] for p in parts)
        box = _box(x0, y0, x1 - x0, y1 - y0)
        return SimpleNamespace(boundingBox=lambda: box), None


def _engine():
    from winrt.windows.globalization import Language
    from winrt.windows.media.ocr import OcrEngine
    for tag in LANGUAGES:
        lang = Language(tag)
        if OcrEngine.is_language_supported(lang):
            engine = OcrEngine.try_create_from_language(lang)
            if engine is not None:
                return engine
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("в Windows не установлено распознавание текста ни для одного языка")
    return engine


def _pixels(img):
    bits = img.constBits()
    bits.setsize(img.sizeInBytes())
    return bytes(bits)


def _fit(img, side, up=1.0):
    """Картинка не больше side по любой стороне; мелкую увеличиваем до up раз: крупный текст читается точнее."""
    k = min(up, side / max(1, img.width(), img.height()))
    if abs(k - 1) < 0.01:
        return img
    return img.scaled(max(1, round(img.width() * k)), max(1, round(img.height() * k)),
                      Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _zeros(before, word):
    """«120 ooo» -> «120 000»: нули после разряда система путает со строчной «о». «ООО» заглавными не трогаем."""
    if re.search(r"\d$", before) and re.fullmatch(r"[oо]{3}", word):
        return "000"
    return re.sub(r"(?<=\d)(?:[.,][oо]{3})+(?![^\W\d_])", lambda m: re.sub("[oо]", "0", m.group()), word)


def _read(pic):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    engine = _engine()
    img = picture(_fit(pic, OcrEngine.max_image_dimension, 2.0))
    w, h = img.width(), img.height()
    bitmap = SoftwareBitmap.create_copy_from_buffer(_pixels(img), BitmapPixelFormat.BGRA8, w, h)
    out = []
    for line in engine.recognize_async(bitmap).get().lines:
        words = []
        for word in line.words:
            r = word.bounding_rect
            text = _zeros(words[-1][0] if words else "", word.text)
            words.append((text, r.x / w, r.y / h, r.width / w, r.height / h))
        if words:
            out.append(Line(words))
    return out


def text_lines(pic):
    """Строки текста: [(рамка, Line)]."""
    return [(ln.boundingBoxForRange_error_((0, len(ln.text)), None)[0].boundingBox(), ln)
            for ln in _worker.submit(_read, pic).result()]


def _gray(img):
    """Серая картинка без отступов в конце строк: у QImage строки выровнены по 4 байта."""
    img = img.convertToFormat(QImage.Format.Format_Grayscale8)
    w = img.width() + -img.width() % 4
    return img if w == img.width() else img.copy(0, 0, w, img.height())


def _find_faces(pic):
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.faceanalysis import FaceDetector
    if not FaceDetector.is_supported:
        log.warning("поиск лиц в этой Windows недоступен")
        return []
    small = _fit(pic, FACE_SIDE)
    w, h, img = small.width(), small.height(), _gray(small)
    bitmap = SoftwareBitmap.create_copy_from_buffer(_pixels(img), BitmapPixelFormat.GRAY8, img.width(), h)
    detector = FaceDetector.create_async().get()  # держим до конца: без ссылки он исчезнет посреди поиска
    found = detector.detect_faces_async(bitmap).get()
    boxes = [f.face_box for f in found]
    return [_box(b.x / w, b.y / h, b.width / w, b.height / h) for b in boxes]


def faces(pic):
    """Рамки лиц."""
    return _worker.submit(_find_faces, pic).result()


def codes(pic):
    """Содержимое QR-кодов сверху вниз."""
    import zxingcpp
    img = _gray(pic)
    view = memoryview(_pixels(img)).cast("B", (img.height(), img.width()))
    found = zxingcpp.read_barcodes(view, formats=[zxingcpp.BarcodeFormat.QRCode, zxingcpp.BarcodeFormat.MicroQRCode])
    found = sorted(found, key=lambda c: (c.position.top_left.y, c.position.top_left.x))
    return [c.text for c in found if c.text]
