"""Пути, константы и настройки."""
import logging
import os
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, QSettings, QStandardPaths, Qt, pyqtSignal
from PyQt6.QtGui import QColor

WINDOWS = sys.platform == "win32"
# в Windows Ctrl+Shift занят браузерами и редакторами
HOTKEY = os.environ.get("SHOTTER_HOTKEY", "<ctrl>+<alt>+a" if WINDOWS else "<ctrl>+<shift>+a")
HOTKEY_FULL = os.environ.get("SHOTTER_HOTKEY_FULL", "<ctrl>+<alt>+s" if WINDOWS else "<ctrl>+<shift>+s")
HOTKEY_OCR = os.environ.get("SHOTTER_HOTKEY_OCR", "<ctrl>+<alt>+t" if WINDOWS else "<ctrl>+<shift>+t")
# в Windows папка «Изображения» часто перенесена в OneDrive, поэтому место узнаём у системы
PICTURES = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation) if WINDOWS else ""
SAVE_DIR = Path(os.environ.get("SHOTTER_DIR", Path(PICTURES or Path.home() / "Pictures") / "Shotter"))
HISTORY_DIR = SAVE_DIR / "История"
HISTORY_KEEP = 200
LAUNCH_PLIST = Path.home() / "Library" / "LaunchAgents" / "com.shotter.app.plist"
LOG_FILE = (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Shotter" if WINDOWS
            else Path.home() / "Library" / "Logs") / "Shotter.log"
LAUNCHER = Path(__file__).resolve().parent.parent / "main.py"  # запуск из исходников, без сборки

PALETTE = [QColor("#ff3b30"), QColor("#ffcc00"), QColor("#34c759"),
           QColor("#0a84ff"), QColor("#ffffff"), QColor("#000000")]
WIDTHS = [2, 4, 6, 10]  # тонкая, средняя, толстая, жирная
TOOLS = [("pen", "✎", "Карандаш (P)"), ("line", "╱", "Линия (L)"), ("arrow", "➚", "Стрелка (A)"),
         ("rect", "▭", "Рамка (R)"), ("ellipse", "◯", "Эллипс (E)"), ("marker", "▌", "Маркер (M)"),
         ("text", "T", "Текст (T)"), ("badge", "①", "Нумерованная метка (N)"),
         ("blur", "▦", "Скрыть данные, пикселизация (B)"),
         ("focus", "◎", "Фокус: затемнить всё вокруг области (F)")]
# клавиша (физическая, работает в любой раскладке) -> инструмент; V возвращает режим выбора
TOOL_KEYS = {"p": "pen", "l": "line", "a": "arrow", "r": "rect", "e": "ellipse", "m": "marker", "t": "text",
             "n": "badge", "b": "blur", "f": "focus", "i": "picker", "v": None}
TWO_POINT = ("line", "arrow", "rect", "ellipse", "blur", "focus")  # фигуры из двух точек: у них есть ручки концов
HANDLES = ("tl", "t", "tr", "r", "br", "b", "bl", "l")
HANDLE_CURSORS = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                  "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                  "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
                  "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor}


# ключ: (название, расширение, с потерями/есть качество)
FORMATS = {"png": ("PNG", "png", False), "jpeg": ("JPEG", "jpg", True), "heic": ("HEIC", "heic", True),
           "webp": ("WebP", "webp", True), "tiff": ("TIFF", "tiff", False), "bmp": ("BMP", "bmp", False),
           "pdf": ("PDF", "pdf", False)}
if WINDOWS:
    del FORMATS["heic"]  # его умеет только macOS


def _pref(key, default, typ):
    return property(lambda self: self.s.value(key, default, type=typ),
                    lambda self, v: (self.s.setValue(key, v), self.changed.emit()))


# тип данных -> ключ настройки; подписи для окна настроек
KIND_PREFS = {"face": "bl_faces", "email": "bl_email", "phone": "bl_phone", "card": "bl_card", "token": "bl_token",
              "secret": "bl_secret", "domain": "bl_domain", "host": "bl_host", "ip": "bl_ip"}
KIND_LABELS = {"bl_faces": "Лица", "bl_email": "Почты", "bl_phone": "Телефоны", "bl_card": "Номера карт",
               "bl_token": "Ключи и токены", "bl_secret": "Пароли", "bl_domain": "Домены",
               "bl_host": "Имена хостов", "bl_ip": "IP-адреса"}


class Prefs(QObject):
    """Настройки пользователя (хранятся в ~/Library/Preferences, меняются в окне «Настройки»)."""
    changed = pyqtSignal()
    fmt = _pref("fmt", "png", str)
    quality = _pref("quality", 92, int)
    glass = _pref("glass", 55, int)  # прозрачность стекла, 0 = матовое, 100 = почти прозрачное
    after_capture = _pref("after_capture", "editor", str)  # editor | copy | save
    text_style = _pref("text_style", "outline", str)  # ключ из TEXT_STYLES
    blur_style = _pref("blur_style", "blur", str)  # blur | pixel
    backdrop = _pref("backdrop", "", str)  # ключ из BACKDROPS или "" (без фона)
    backdrop_pad = _pref("backdrop_pad", 40, int)  # поля вокруг снимка, логические пиксели
    auto_blur = _pref("auto_blur", True, bool)  # прятать конфиденциальное автоматически
    bl_faces = _pref("bl_faces", False, bool)  # лица закрываются только по желанию
    bl_email = _pref("bl_email", True, bool)
    bl_phone = _pref("bl_phone", True, bool)
    bl_card = _pref("bl_card", True, bool)
    bl_token = _pref("bl_token", True, bool)
    bl_secret = _pref("bl_secret", True, bool)
    bl_domain = _pref("bl_domain", True, bool)
    bl_host = _pref("bl_host", True, bool)
    bl_ip = _pref("bl_ip", True, bool)
    ask = _pref("ask", True, bool)  # спрашивать, куда сохранять
    quick_dir = _pref("quick_dir", str(SAVE_DIR), str)
    hk_region = _pref("hk_region", HOTKEY, str)
    hk_full = _pref("hk_full", HOTKEY_FULL, str)
    hk_ocr = _pref("hk_ocr", HOTKEY_OCR, str)

    def __init__(self):
        super().__init__()
        self.s = QSettings("Shotter", "Shotter")

    def blur_kinds(self):
        """Какие типы данных сейчас нужно скрывать."""
        return {kind for kind, attr in KIND_PREFS.items() if getattr(self, attr)}


prefs = Prefs()

BACKDROPS = {"sunset": ("Закат", "#ff9a8b", "#ff5e8a"), "ocean": ("Океан", "#2193b0", "#6dd5ed"),
             "forest": ("Лес", "#0f9b8e", "#38ef7d"), "dusk": ("Сумерки", "#667eea", "#764ba2"),
             "graphite": ("Графит", "#232526", "#515558"), "snow": ("Снег", "#f5f7fa", "#c3cfe2")}

NOTCH_NAME = "Панель у верхнего края" if WINDOWS else "Панель в вырезе"

log = logging.getLogger("shotter")
