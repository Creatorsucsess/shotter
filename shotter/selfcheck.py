"""Проверка готовой сборки: Shotter --check отчёт.json. Окон не открывает, настройки и историю не трогает."""
import json
import platform
import sys
import tempfile
import traceback
from pathlib import Path

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter
from PyQt6.QtWidgets import QApplication

from .config import FORMATS, WINDOWS, prefs
from .files import load_image, write_image
from .icons import make_icon
from .overlay import Overlay
from .sensitive import find_sensitive
from .system import visible_windows
from .text_window import Translator
from .vision import find_codes, ocr_image

QR = ("0,3fa47efe,20beca82,2e97ccba,2eb634ba,2e811cba,20948e82,3faaaafe,359600,2dc7be96,116466e2,c8cd80c,22"
      "03c2e2,2b8e3418,104d168e,3be88f4e,6034324,22820f74,15470a5c,25f01a28,f767568,18a143f8,39da3e,3fbd2eb"
      "4,20a43234,2e8ac3ee,2ea9b434,2ebc644a,208322f4,3fb2f684,0")  # https://example.com/shotter, строки точек


def sample():
    """Картинка с текстом, почтой и QR-кодом."""
    img = QImage(1000, 420, QImage.Format.Format_RGB32)
    img.fill(QColor("white"))
    p = QPainter(img)
    f = QFont()
    f.setPixelSize(34)
    p.setFont(f)
    p.setPen(QColor("black"))
    p.drawText(40, 80, "Shotter reads text 2026")
    p.drawText(40, 150, "mail: person@example.com")
    p.drawText(40, 220, "Привет, это проверка")
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("black"))
    rows = [int(r, 16) for r in QR.split(",")]
    for y, row in enumerate(rows):
        for x in range(len(rows)):
            if row >> (len(rows) - 1 - x) & 1:
                p.drawRect(QRect(640 + x * 10, 40 + y * 10, 10, 10))
    p.end()
    return img


def check(path):
    """Прогоняет части, которые ломаются при сборке: распознавание, форматы, значки, редактор. 0: всё работает."""
    app = QApplication(sys.argv[:1])
    img, out = sample(), {"system": platform.platform(), "machine": platform.machine()}

    def formats():
        with tempfile.TemporaryDirectory() as d:
            bad = []
            for key, (_name, ext, _q) in FORMATS.items():
                f = Path(d) / f"x.{ext}"
                if not write_image(img, f, key) or f.stat().st_size < 100 or key != "pdf" and load_image(f).isNull():
                    bad.append(key)
            return bad == [], bad

    def editor():
        ov = Overlay(QGuiApplication.primaryScreen().grabWindow(0), QGuiApplication.primaryScreen().geometry())
        ov.close()
        return True, len(prefs.blur_kinds())

    def text():
        got = ocr_image(img)
        return "shotter" in (got or "").lower(), got

    steps = {"text": text,
             "russian": lambda: (WINDOWS or "привет" in (ocr_image(img) or "").lower(), "привет" in (ocr_image(img) or "").lower()),
             "qr": lambda: (find_codes(img) == ["https://example.com/shotter"], find_codes(img)),
             "email": lambda: (len(find_sensitive(img, {"email"})) >= 1, find_sensitive(img, {"email"})),
             "faces": lambda: (find_sensitive(img, {"face"}) == [], None),
             "formats": formats,
             "icon": lambda: (not make_icon().pixmap(32, 32).isNull(), None),
             "editor": editor,
             "windows": lambda: (True, len(visible_windows())),
             "translate": lambda: (WINDOWS or bool(Translator.program()), Translator.program())}
    good = True
    for name, step in steps.items():
        try:
            ok, info = step()
        except Exception:
            ok, info = False, traceback.format_exc()
        good &= bool(ok)
        out[name] = [bool(ok), info]
    out["ok"] = good
    Path(path).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    del app
    return 0 if good else 1
