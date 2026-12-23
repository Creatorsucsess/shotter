"""Распознавание macOS (Vision). Те же функции для Windows лежат в vision_win.py."""
import Quartz
import Vision
from PyQt6.QtGui import QImage


def picture(img: QImage):
    """QImage -> CGImage копией пикселей: без сжатия в PNG и обратно, поэтому быстрее и годится для фонового потока."""
    img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    bits = img.constBits()
    bits.setsize(img.sizeInBytes())
    raw = bytes(bits)
    return Quartz.CGImageCreate(
        img.width(), img.height(), 8, 32, img.bytesPerLine(), Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB),
        Quartz.kCGImageAlphaPremultipliedFirst | Quartz.kCGBitmapByteOrder32Little,
        Quartz.CGDataProviderCreateWithCFData(raw), None, False, Quartz.kCGRenderingIntentDefault)


def picture_from_file(path):
    """Картинка из файла системой, без Qt: безопасно в фоновом потоке. None: файл не читается."""
    from Foundation import NSData
    data = NSData.dataWithContentsOfFile_(str(path))
    source = Quartz.CGImageSourceCreateWithData(data, None) if data else None
    return Quartz.CGImageSourceCreateImageAtIndex(source, 0, None) if source else None


def size(pic):
    return Quartz.CGImageGetWidth(pic), Quartz.CGImageGetHeight(pic)


def crop(pic, y, h):
    """Полоса картинки во всю ширину."""
    return Quartz.CGImageCreateWithImageInRect(pic, ((0, y), (size(pic)[0], h)))


def _perform(pic, req):
    """Vision об ошибке не бросает исключение, а возвращает False: без проверки сбой выглядит как «ничего не найдено»."""
    handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(pic, {})
    ok, err = handler.performRequests_error_([req], None)
    if not ok:
        raise RuntimeError(f"Vision: {err}")
    return req.results() or []


def text_lines(pic):
    """Строки текста: [(рамка, VNRecognizedText)]. Системный Vision, без внешних сервисов."""
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    req.setRecognitionLanguages_(["ru-RU", "en-US"])
    return [(r.boundingBox(), c) for r in _perform(pic, req) for c in r.topCandidates_(1)[:1]]


def faces(pic):
    """Рамки лиц."""
    return [r.boundingBox() for r in _perform(pic, Vision.VNDetectFaceRectanglesRequest.alloc().init())]


def codes(pic):
    """Содержимое QR-кодов сверху вниз."""
    req = Vision.VNDetectBarcodesRequest.alloc().init()
    req.setSymbologies_([Vision.VNBarcodeSymbologyQR, Vision.VNBarcodeSymbologyMicroQR])
    found = sorted(_perform(pic, req), key=lambda r: (-r.boundingBox().origin.y, r.boundingBox().origin.x))
    return [str(r.payloadStringValue()) for r in found if r.payloadStringValue()]
