"""Shotter: скриншоты для macOS. Хоткей -> выделил область -> нарисовал -> скопировал/сохранил."""
import collections
import ctypes
import html
import json
import logging
import math
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import (QBuffer, QByteArray, QEasingCurve, QEvent, QFile, QIODevice, QMarginsF, QMimeData, QObject, QPoint,
                          QPointF, QProcess, QPropertyAnimation, QRect, QRectF, QSettings, QSize, QSizeF, Qt, QTimer, QUrl,
                          pyqtSignal)
from PyQt6.QtGui import (QColor, QCursor, QDesktopServices, QDrag, QFont, QFontMetrics, QGuiApplication,
                         QIcon, QImage, QImageReader, QKeySequence, QLinearGradient, QPageSize, QShortcut, QPainter, QPainterPath, QPalette, QPdfWriter, QPen, QPixmap,
                         QPolygonF)
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QSplitter, QStackedWidget, QColorDialog, QComboBox, QFrame, QMessageBox, QScrollArea, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QSizePolicy,
                             QGraphicsBlurEffect, QGraphicsPixmapItem, QGraphicsScene, QHeaderView, QLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QPushButton, QSlider, QSystemTrayIcon, QTableWidget, QTableWidgetItem, QToolButton,
                             QVBoxLayout, QWidget)

HOTKEY = os.environ.get("SHOTTER_HOTKEY", "<ctrl>+<shift>+a")
HOTKEY_FULL = os.environ.get("SHOTTER_HOTKEY_FULL", "<ctrl>+<shift>+s")
HOTKEY_OCR = os.environ.get("SHOTTER_HOTKEY_OCR", "<ctrl>+<shift>+t")
SAVE_DIR = Path(os.environ.get("SHOTTER_DIR", Path.home() / "Pictures" / "Shotter"))
HISTORY_DIR = SAVE_DIR / "История"
HISTORY_KEEP = 200
LAUNCH_PLIST = Path.home() / "Library" / "LaunchAgents" / "com.shotter.app.plist"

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


def is_cocoa():
    return sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa"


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


def is_dark():
    """Тема строго как в системе (и меняется вместе с ней)."""
    return QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light


def reduce_transparency():
    """Системная опция «Уменьшить прозрачность» (Универсальный доступ)."""
    if not is_cocoa():
        return False
    try:
        from AppKit import NSWorkspace
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency())
    except Exception:
        return False


def fg_color():
    return "#f5f5f7" if is_dark() else "#1d1d1f"


def ui_assets():
    """Значки для списков и галочек (стрелка, галочка): рисуются один раз и лежат во временной папке."""
    d = Path(tempfile.gettempdir()) / "shotter_ui"
    d.mkdir(exist_ok=True)
    chev, check = d / "chevron.png", d / "check.png"
    for path, color, pts in ((chev, QColor(150, 150, 156), ((11, 16), (20, 25), (29, 16))),
                             (check, QColor("white"), ((10, 21), (17, 28), (30, 13)))):
        if not path.exists():
            pm = QPixmap(40, 40)
            pm.fill(Qt.GlobalColor.transparent)
            q = QPainter(pm)
            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setPen(QPen(color, 4.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            q.drawPolyline(QPolygonF([QPointF(*pt) for pt in pts]))
            q.end()
            pm.save(str(path))
    return chev.as_posix(), check.as_posix()


UI_CSS = """
QPushButton{background:@BTN@;color:@FG@;border:1px solid @BORDER@;border-radius:8px;padding:0 16px;min-height:30px;font-size:13px;font-weight:600;}
QPushButton:hover{background:@HOVER@;}
QPushButton:pressed{background:@PRESS@;}
QPushButton:checked,QPushButton:default{background:@GRAD@;color:white;border:1px solid transparent;}
QPushButton:disabled{color:gray;}
QLineEdit{background:@FIELD@;color:@FG@;border:1px solid @BORDER@;border-radius:8px;padding:0 10px;min-height:30px;font-size:13px;selection-background-color:@B@;selection-color:white;}
QLineEdit:focus{border:1px solid @A@;}
QPlainTextEdit,QTableWidget{background:@FIELD@;color:@FG@;border:1px solid @BORDER@;border-radius:10px;selection-background-color:@B@;selection-color:white;gridline-color:@BORDER@;alternate-background-color:rgba(128,128,128,0.08);}
QTableWidget::item{padding:2px 8px;}
QTableWidget QLineEdit{padding:0 6px;min-height:22px;border-radius:4px;}
QListWidget{color:@FG@;}
QSplitter::handle:horizontal{width:12px;background:transparent;image:none;}
QComboBox{background:@BTN@;color:@FG@;border:1px solid @BORDER@;border-radius:8px;padding:0 30px 0 12px;min-height:30px;font-size:13px;font-weight:600;combobox-popup:0;}
QComboBox:hover{background:@HOVER@;}
QComboBox::drop-down{border:none;width:28px;}
QComboBox::down-arrow{image:url(@CHEV@);width:12px;height:12px;}
QComboBox QAbstractItemView{background:@POPUP@;color:@FG@;border:1px solid @BORDER@;border-radius:10px;padding:5px;outline:none;selection-background-color:@B@;selection-color:white;}
QComboBox QAbstractItemView::item{min-height:28px;padding:0 10px;border-radius:6px;}
QComboBox QAbstractItemView::item:hover,QComboBox QAbstractItemView::item:selected{background:@B@;color:white;}
QCheckBox{spacing:9px;color:@FG@;font-size:13px;min-height:24px;padding-right:6px;}
QCheckBox::indicator{width:18px;height:18px;border-radius:5px;border:1px solid @BORDER2@;background:@FIELD@;}
QCheckBox::indicator:hover{border:1px solid @A@;}
QCheckBox::indicator:checked{background:@GRAD@;border:1px solid transparent;image:url(@CHECK@);}
QSlider{min-height:24px;}
QSlider::groove:horizontal{height:4px;background:@BORDER@;border-radius:2px;}
QSlider::sub-page:horizontal{background:@A@;border-radius:2px;}
QSlider::handle:horizontal{width:18px;height:18px;margin:-7px 0;border-radius:9px;background:white;border:1px solid rgba(0,0,0,0.28);}
QSlider::sub-page:horizontal:disabled{background:rgba(128,128,128,0.4);}
QScrollBar:vertical{width:12px;background:transparent;margin:2px;}
QScrollBar::handle:vertical{background:rgba(128,128,128,0.45);border-radius:4px;min-height:36px;}
QScrollBar::handle:vertical:hover{background:rgba(128,128,128,0.65);}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}
QScrollBar:horizontal{height:12px;background:transparent;margin:2px;}
QScrollBar::handle:horizontal{background:rgba(128,128,128,0.45);border-radius:4px;min-width:36px;}
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal{width:0;}
QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal{background:transparent;}
"""


def ui_css():
    """Единый вид кнопок, полей, списков, галочек и ползунков во всех окнах; цвета по системной теме."""
    dark = is_dark()
    chev, check = ui_assets()
    vals = {"FG": "#f5f5f7" if dark else "#1d1d1f", "A": BRAND_A, "B": BRAND_B,
            "FIELD": "rgba(255,255,255,0.08)" if dark else "rgba(0,0,0,0.05)",
            "BORDER": "rgba(255,255,255,0.16)" if dark else "rgba(0,0,0,0.14)",
            "BORDER2": "rgba(255,255,255,0.36)" if dark else "rgba(0,0,0,0.30)",
            "BTN": "rgba(255,255,255,0.11)" if dark else "rgba(0,0,0,0.065)",
            "HOVER": "rgba(255,255,255,0.18)" if dark else "rgba(0,0,0,0.11)",
            "PRESS": "rgba(255,255,255,0.26)" if dark else "rgba(0,0,0,0.17)",
            "POPUP": "#242426" if dark else "#ffffff", "CHEV": chev, "CHECK": check,
            "GRAD": f"qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 {BRAND_A},stop:1 {BRAND_B})"}
    css = UI_CSS
    for k, v in vals.items():
        css = css.replace(f"@{k}@", v)
    return css


def fit_window(w):
    """Размер окна не больше экрана (маленький ноутбук, мониторы с увеличенным масштабом)."""
    a = QGuiApplication.primaryScreen().availableGeometry()
    w.resize(min(w.width(), int(a.width() * 0.94)), min(w.height(), int(a.height() * 0.92)))


def style_window(w):
    """Применяет единый стиль к окну и перекрашивает его при смене темы."""
    w.setStyleSheet(ui_css())
    ref = weakref.ref(w)  # обычная ссылка держала бы закрытое окно в памяти

    def restyle():
        win = ref()
        if win is not None and not sip.isdeleted(win):
            win.setStyleSheet(ui_css())

    prefs.changed.connect(restyle)
    w.destroyed.connect(lambda *_: prefs.changed.disconnect(restyle))


def muted_color():
    """Вторичный текст: как secondaryLabel в macOS, но плотнее (контраст >= 4.5:1 на тонировке стекла)."""
    return QColor(235, 235, 245, 178) if is_dark() else QColor(60, 60, 67, 190)


class Muted(QLabel):
    """Пояснение серым цветом, который пересчитывается вместе с темой."""

    def __init__(self, text, px=11, elide=False):
        super().__init__(text)
        f = self.font()
        f.setPixelSize(px)
        self.setFont(f)
        self.elide = elide
        if elide:  # ширину задаёт соседний макет, а не длина текста
            self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            self.setFixedHeight(QFontMetrics(f).height() + 2)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(muted_color())
        p.setFont(self.font())
        text = QFontMetrics(self.font()).elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width()) \
            if self.elide else self.text()
        p.drawText(self.rect(), int(self.alignment().value), text)


def glass_tint():
    alpha = 255 if reduce_transparency() else int(255 * (0.55 + 0.40 * (1 - prefs.glass / 100)))
    return QColor(28, 28, 30, alpha) if is_dark() else QColor(246, 246, 248, alpha)


def make_dir(path) -> bool:
    """Создаёт папку; False, если она недоступна (диск отключён, нет прав)."""
    try:
        Path(path).mkdir(parents=True, exist_ok=True)
        return True
    except OSError as ex:
        log.warning("папка недоступна: %s", ex)
        return False


def write_image(img: QImage, path, fmt, quality=92) -> bool:
    path = str(path)
    if fmt == "pdf":
        if not os.access(Path(path).parent, os.W_OK):  # QPdfWriter об ошибке записи не сообщает
            return False
        w = QPdfWriter(path)
        w.setResolution(144)
        w.setPageSize(QPageSize(QSizeF(img.width() / 2, img.height() / 2), QPageSize.Unit.Point))
        w.setPageMargins(QMarginsF(0, 0, 0, 0))
        p = QPainter()
        if not p.begin(w):
            return False
        p.drawImage(QRect(0, 0, w.width(), w.height()), img)
        return p.end() and Path(path).exists()
    if fmt == "heic":  # Qt не умеет HEIC, отдаём системному sips
        tmp = Path(tempfile.gettempdir()) / f"shotter_{os.getpid()}.png"
        img.save(str(tmp), "PNG")
        r = subprocess.run(["sips", "-s", "format", "heic", "-s", "formatOptions", str(quality), str(tmp),
                            "--out", path], capture_output=True)
        tmp.unlink(missing_ok=True)
        return r.returncode == 0 and Path(path).exists()
    if fmt == "jpeg":
        img = img.convertToFormat(QImage.Format.Format_RGB32)
    name = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "tiff": "TIFF", "bmp": "BMP"}[fmt]
    return img.save(path, name, quality if FORMATS[fmt][2] else -1)


SYMBOLS = {"<cmd>": "⌘", "<ctrl>": "⌃", "<alt>": "⌥", "<shift>": "⇧", "<space>": "Space", "<enter>": "↩",
           "<tab>": "⇥"}
FKEYS = {getattr(Qt.Key, f"Key_F{i}"): f"<f{i}>" for i in range(1, 13)}
# физические коды клавиш macOS (ANSI): хоткеи работают в любой раскладке, в том числе русской
KEYCODES = {"a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
            "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
            "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34,
            "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
            ".": 47, "`": 50, "<enter>": 36, "<tab>": 48, "<space>": 49,
            "<f1>": 122, "<f2>": 120, "<f3>": 99, "<f4>": 118, "<f5>": 96, "<f6>": 97, "<f7>": 98, "<f8>": 100,
            "<f9>": 101, "<f10>": 109, "<f11>": 103, "<f12>": 111}
KEYNAMES = {v: k for k, v in KEYCODES.items()}
CARBON_MODS = {"<cmd>": 0x100, "<shift>": 0x200, "<alt>": 0x800, "<ctrl>": 0x1000}


def pretty_hotkey(combo: str) -> str:
    parts = combo.split("+")
    mods = [SYMBOLS.get(p, p) for p in parts[:-1]]
    key = parts[-1]
    return "".join(mods) + SYMBOLS.get(key, key.strip("<>").upper())


def hotkey_from_event(e):
    """QKeyEvent -> строка pynput («<cmd>+<shift>+2») или None, если сочетание неполное."""
    m, mac = e.modifiers(), sys.platform == "darwin"
    mods = []
    # в Qt на macOS Control = Cmd, а Meta = Ctrl
    if m & Qt.KeyboardModifier.ControlModifier:
        mods.append("<cmd>" if mac else "<ctrl>")
    if m & Qt.KeyboardModifier.MetaModifier:
        mods.append("<ctrl>" if mac else "<cmd>")
    if m & Qt.KeyboardModifier.AltModifier:
        mods.append("<alt>")
    if m & Qt.KeyboardModifier.ShiftModifier:
        mods.append("<shift>")
    strong = [m for m in mods if m != "<shift>"]  # один Shift не годится: он перехватил бы заглавные буквы везде
    k = e.key()
    if is_cocoa():  # по физической клавише, чтобы раскладка не мешала
        key = KEYNAMES.get(e.nativeVirtualKey())
        if key is None:
            return None
        if not strong and not key.startswith("<f"):
            return None
        return "+".join(mods + [key])
    if k in FKEYS:
        key = FKEYS[k]
    elif k == Qt.Key.Key_Space:
        key = "<space>"
    elif 33 <= k < 127:
        key = chr(k).lower()
    else:
        return None
    if not strong and k not in FKEYS:
        return None  # без модификатора глобально занимать клавишу нельзя
    return "+".join(mods + [key])


class HotkeyEdit(QPushButton):
    """Кнопка записи сочетания: клик, затем нажми нужные клавиши. Esc отменяет."""
    picked = pyqtSignal(str)
    on_record = None  # App отключает свои хоткеи на время записи, иначе нажатое сочетание сделало бы снимок

    def __init__(self, combo):
        super().__init__()
        self.combo = combo
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # потеря фокуса завершает запись
        self.recording = False
        self.setStyleSheet(KEY_CSS)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(30)  # одинаковая высота плашек во всех окнах
        self.clicked.connect(self._start)
        self._show()

    def set_combo(self, combo):
        self.combo = combo
        self._show()

    def _show(self, text=None):
        self.setText(text or pretty_hotkey(self.combo))

    def _start(self):
        if self.recording:
            return
        self.setFocus()  # запись в соседнем поле, если шла, на этом закончится
        self.recording = True
        if HotkeyEdit.on_record:
            HotkeyEdit.on_record(True)
        self.setStyleSheet(KEY_REC_CSS)
        self._show("Нажми сочетание…")
        self.grabKeyboard()

    def _stop(self):
        self.recording = False
        self.releaseKeyboard()
        self.setStyleSheet(KEY_CSS)
        self._show()
        if HotkeyEdit.on_record:
            HotkeyEdit.on_record(False)

    def keyPressEvent(self, e):
        if not self.recording:
            return super().keyPressEvent(e)
        if e.key() == Qt.Key.Key_Escape:
            return self._stop()
        combo = hotkey_from_event(e)
        if combo:
            self._stop()
            self.picked.emit(combo)
        elif e.key() not in (Qt.Key.Key_Shift, Qt.Key.Key_Control, Qt.Key.Key_Meta, Qt.Key.Key_Alt):
            self._show("Добавь ⌘, ⌃ или ⌥")

    def hideEvent(self, e):
        if self.recording:  # окно закрыли посреди записи
            self._stop()
        super().hideEvent(e)

    def focusOutEvent(self, e):
        if self.recording:
            self._stop()
        super().focusOutEvent(e)

    def flash(self, text):
        self._show(text)
        QTimer.singleShot(1200, self._show)


class GlassWindow(QWidget):
    """Окно со «стеклом» macOS: NSVisualEffectView позади + тонировка с настраиваемой прозрачностью."""
    RADIUS = 14
    MATERIAL = 13  # hudWindow
    TITLED = False

    def __init__(self, flags):
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._vev = None
        prefs.changed.connect(self._theme_changed)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._attach)

    def _attach(self):
        if self._vev is None and self.isVisible():
            self._vev = mac_glass(self, self.MATERIAL, self.RADIUS, self.TITLED) or False
            mac_set_appearance(self)

    def _theme_changed(self):
        mac_set_appearance(self)
        self.apply_theme()
        self.update()

    def apply_theme(self):
        pass

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.RADIUS:
            path = QPainterPath()
            path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), self.RADIUS, self.RADIUS)
            p.fillPath(path, glass_tint())
            p.setPen(QPen(QColor(255, 255, 255, 45) if is_dark() else QColor(0, 0, 0, 30), 1))
            p.drawPath(path)
        else:
            p.fillRect(self.rect(), glass_tint())


BRAND_A, BRAND_B = "#1a6df0", "#0a5fd6"  # фирменный синий; белый текст на нём читается (контраст 4.7 и 5.8 : 1)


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


class Btn(QToolButton):
    """Единая кнопка: иконка (+ подпись), фирменная заливка для выбранного и главного действия.
    panel=True: вариант для всегда тёмной панели в вырезе."""

    def __init__(self, kind="", text="", tip="", primary=False, size=36, panel=False):
        super().__init__()
        self.kind, self.primary, self.value, self.panel = kind, primary, None, panel
        self.hover_color = None
        self.setToolTip(tip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoRaise(True)
        self._size = size
        self.set_label(text)

    def free(self):
        """Снимает фиксированный размер: геометрию задаёт панель."""
        self.setMinimumSize(0, 0)
        self.setMaximumSize(16777215, 16777215)

    def set_label(self, text):
        self.label = text
        if text:
            fm = QFontMetrics(self._font())
            w = 12 + (27 if self.kind else 0) + fm.horizontalAdvance(text) + 14
            self.setFixedSize(w, 34)
        else:
            self.setFixedSize(self._size, self._size)
        self.update()

    @staticmethod
    def _font():
        f = QFont()
        f.setPixelSize(13)
        f.setWeight(QFont.Weight.DemiBold)
        return f

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        radius = min(10, r.height() / 2)
        lit = self.primary or self.isChecked()
        hot = self.underMouse() or self.isDown()
        p.setPen(Qt.PenStyle.NoPen)
        if lit:
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0, QColor(BRAND_A))
            g.setColorAt(1, QColor(BRAND_B))
            p.setBrush(g)
            p.drawRoundedRect(r, radius, radius)
            if self.isDown():
                p.setBrush(QColor(0, 0, 0, 40))
                p.drawRoundedRect(r, radius, radius)
            fg = QColor("white")
        elif self.panel:
            fg = QColor("#f5f5f7")
            hover = QColor(self.hover_color) if self.hover_color else QColor(255, 255, 255, 56)
            p.setBrush(hover if hot else QColor(255, 255, 255, 28))
            p.drawRoundedRect(r, radius, radius)
        else:
            fg = QColor(fg_color())
            if hot:
                p.setBrush(QColor(255, 255, 255, 46) if is_dark() else QColor(0, 0, 0, 30))
                p.drawRoundedRect(r, radius, radius)
        icon = 18 if self.label else (17 if self.height() < 26 else 20)
        if self.panel and self.label and self.kind:  # в панели содержимое по центру
            total = icon + 9 + QFontMetrics(self._font()).horizontalAdvance(self.label)
            x = r.center().x() - total / 2
        else:
            x = r.x() + 10 if self.label else r.center().x() - icon / 2
        if self.kind:
            draw_icon(p, self.kind, QRectF(x, r.center().y() - icon / 2, icon, icon), fg, self)
        if self.label:
            p.setFont(self._font())
            p.setPen(fg)
            tx = x + icon + 9 if self.kind else r.x()
            align = Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignLeft if self.kind
                                                     else Qt.AlignmentFlag.AlignHCenter)
            p.drawText(QRectF(tx, r.y(), r.right() - tx if self.kind else r.width(), r.height()),
                       int(align.value), self.label)


class Dot(QToolButton):
    """Кружок выбора цвета; выбранный обведён."""

    def __init__(self, overlay, color):
        super().__init__()
        self.ov, self.col = overlay, color
        self.setFixedSize(27, 27)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        if self.ov.color == self.col:
            p.setPen(QPen(QColor(fg_color()), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 12, 12)
        p.setPen(QPen(QColor(0, 0, 0, 50), 1))
        p.setBrush(self.col)
        p.drawEllipse(c, 9, 9)


class Sep(QWidget):
    def __init__(self, vertical=False):
        super().__init__()
        self.vertical = vertical
        self.setFixedSize(*((1, 22) if vertical else (28, 1)))

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), QColor(255, 255, 255, 40) if is_dark() else QColor(0, 0, 0, 30))


class Toolbar(GlassWindow):
    """Панель инструментов редактора: отдельное окно над оверлеем, чтобы размывать снимок под собой."""
    RADIUS = 12

    def __init__(self):
        super().__init__(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.apply_theme()

    def apply_theme(self):
        pass


class ToolRail(Toolbar):
    """Боковая вертикальная панель инструментов рисования."""


KEY_CSS = ("QPushButton{background:rgba(128,128,128,0.22);border:none;border-radius:7px;padding:0 12px;"
           "font-size:13px;font-weight:600;min-width:84px;min-height:30px;max-height:30px;}"
           "QPushButton:hover{background:rgba(128,128,128,0.36);}")
KEY_REC_CSS = KEY_CSS + "QPushButton{background:#1a6df0;color:white;}"


class Row(QWidget):
    """Строка карточки: название (и пояснение) слева, элемент управления справа, волосяная линия сверху.
    stack=True: элемент управления под названием на всю ширину (для ползунков с подписями)."""

    def __init__(self, title, control, sub="", sep=True, stack=False):
        super().__init__()
        self.sep = sep
        self.setMinimumHeight(56 if sub else 46)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)  # высота = содержимое
        text = QWidget()
        tl = QVBoxLayout(text)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(2)
        tl.addWidget(QLabel(title))
        if sub:
            sub_lbl = Muted(sub, elide=True)
            sub_lbl.setToolTip(sub)  # полный текст виден при наведении, если не поместился
            tl.addWidget(sub_lbl)
        if stack:
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 10, 14, 12)
            lay.setSpacing(8)
            lay.addWidget(text)
            lay.addWidget(control)
        else:
            lay = QHBoxLayout(self)
            lay.setContentsMargins(14, 10, 14, 10)
            lay.setSpacing(12)
            lay.addWidget(text, 1, Qt.AlignmentFlag.AlignVCenter)  # подпись по центру строки, как и элемент справа
            lay.addWidget(control, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def paintEvent(self, _):
        if self.sep:
            p = QPainter(self)
            p.setPen(QColor(255, 255, 255, 28) if is_dark() else QColor(0, 0, 0, 22))
            p.drawLine(14, 0, self.width() - 14, 0)


class Card(QWidget):
    """Скруглённая карточка с группой строк, как секция в «Системных настройках»."""

    def __init__(self, rows):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)  # не сжимается: окно прокручивается
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        for i, (title, control, sub, *stack) in enumerate(rows):
            lay.addWidget(Row(title, control, sub, sep=i > 0, stack=bool(stack and stack[0])))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        p.fillPath(path, QColor(255, 255, 255, 20) if is_dark() else QColor(255, 255, 255, 150))
        p.setPen(QPen(QColor(255, 255, 255, 30) if is_dark() else QColor(0, 0, 0, 25), 1))
        p.drawPath(path)


class SettingsWindow(GlassWindow):
    RADIUS = 0
    MATERIAL = 7  # sidebar
    TITLED = True

    def __init__(self):
        super().__init__(Qt.WindowType.Window | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowCloseButtonHint)
        self.setWindowTitle("Настройки Shotter")
        self.setStyleSheet(ui_css())  # стиль до создания элементов: размеры считаются уже с ним
        self.pages = QStackedWidget()
        self.tabs = QButtonGroup(self)
        tab_row = QHBoxLayout()
        tab_row.setContentsMargins(22, 44, 22, 0)
        tab_row.setSpacing(6)
        roots = {}
        for i, name in enumerate(("Снимок", "Сохранение", "Приватность", "Клавиши")):
            page = QWidget()
            roots[name] = QVBoxLayout(page)
            roots[name].setContentsMargins(22, 6, 22, 8)
            roots[name].setSpacing(4)
            self.pages.addWidget(page)
            tab = QPushButton(name)
            tab.setCheckable(True)
            tab.setChecked(i == 0)
            tab.setStyleSheet("QPushButton{padding:0 12px;}")
            self.tabs.addButton(tab, i)
            tab_row.addWidget(tab)  # без равных долей: у длинных названий кнопка шире
        self.tabs.idClicked.connect(self.pages.setCurrentIndex)
        root = roots["Снимок"]

        self.fmt = QComboBox()
        for key, (label, _, _) in FORMATS.items():
            self.fmt.addItem(label, key)
        self.fmt.currentIndexChanged.connect(self._fmt)
        self.quality = QSlider(Qt.Orientation.Horizontal)
        self.quality.setRange(40, 100)
        self.quality.setFixedWidth(150)
        self.quality.valueChanged.connect(self._quality)
        self.q_val = QLabel()
        self.q_val.setMinimumWidth(26)
        self.dir_lbl = Muted("", 13, elide=True)
        self.dir_lbl.setMinimumWidth(96)
        pick = QPushButton("Выбрать…")
        pick.clicked.connect(self._pick_dir)
        self.ask = QCheckBox()
        self.ask.toggled.connect(lambda v: setattr(prefs, "ask", v))
        self.after = QComboBox()
        for key, label in (("editor", "Открывать редактор"), ("copy", "Сразу копировать"),
                           ("save", "Сразу сохранять")):
            self.after.addItem(label, key)
        self.after.currentIndexChanged.connect(lambda: setattr(prefs, "after_capture", self.after.currentData()))
        self._section(root, "После снимка", [
            ("Что делать после выделения", self.after, "С ⌥ откроется редактор"),
        ])

        self.backdrop = QComboBox()
        self.backdrop.addItem("Без фона", "")
        for key, (name, _a, _b) in BACKDROPS.items():
            self.backdrop.addItem(name, key)
        self.backdrop.currentIndexChanged.connect(lambda: setattr(prefs, "backdrop", self.backdrop.currentData()))
        self.pad = QSlider(Qt.Orientation.Horizontal)
        self.pad.setRange(10, 120)
        self.pad.setFixedWidth(150)
        self.pad.valueChanged.connect(lambda v: setattr(prefs, "backdrop_pad", v))
        self._section(root, "Красивый снимок", [
            ("Фон под снимком", self.backdrop, "Градиент, поля и мягкая тень; быстро выбирается в редакторе"),
            ("Поля", self.pad, "Расстояние от снимка до края"),
        ])

        root = roots["Сохранение"]
        self._section(root, "Файл", [
            ("Формат", self.fmt, ""),
            ("Качество", self._box(self.quality, self.q_val), "Для JPEG, HEIC и WebP"),
            ("Папка", self._box(self.dir_lbl, pick), ""),
            ("Спрашивать, куда сохранять", self.ask, "Иначе сохранится сразу в папку"),
        ])

        self.glass = QSlider(Qt.Orientation.Horizontal)
        self.glass.setRange(0, 100)
        self.glass.setMinimumWidth(120)
        self.glass.valueChanged.connect(lambda v: setattr(prefs, "glass", v))
        root = roots["Снимок"]
        self._section(root, "Внешний вид", [
            ("Прозрачность стекла", self._box(self._hint("матовое"), self.glass, self._hint("прозрачное")),
             "Тема и прозрачность берутся из системных настроек", True),
        ])

        self.auto_blur = QCheckBox()
        self.auto_blur.toggled.connect(self._auto_blur_toggled)
        kinds = QWidget()
        kg = QGridLayout(kinds)
        kg.setContentsMargins(0, 0, 0, 0)
        kg.setHorizontalSpacing(18)
        kg.setVerticalSpacing(8)
        self.bl_checks = {}
        for i, (attr, label) in enumerate(KIND_LABELS.items()):
            cb = QCheckBox(label)
            cb.toggled.connect(lambda v, a=attr: setattr(prefs, a, v))
            self.bl_checks[attr] = cb
            kg.addWidget(cb, i // 2, i % 2)
        self.kinds_box = kinds
        self.blur_style = QComboBox()
        for key, label in (("blur", "Размытие"), ("pixel", "Пикселизация")):
            self.blur_style.addItem(label, key)
        self.blur_style.currentIndexChanged.connect(
            lambda: (setattr(prefs, "blur_style", self.blur_style.currentData()), self.parent_update()))
        root = roots["Приватность"]
        self._section(root, "Скрытие данных", [
            ("Скрывать конфиденциальные данные", self.auto_blur, "Закрываются при выделении"),
            ("Стиль скрытия", self.blur_style, "Размытие мягкое, пикселизация крупными квадратами"),
            ("Что скрывать", kinds, "Отключи типы, которые закрываются зря", True),
        ])

        self.hk_edits = {}
        rows = []
        for attr, label in (("hk_region", "Выделить область"), ("hk_full", "Весь экран"),
                            ("hk_ocr", "Текст с экрана")):
            edit = HotkeyEdit(getattr(prefs, attr))
            edit.picked.connect(lambda combo, a=attr: self._set_hotkey(a, combo))
            self.hk_edits[attr] = edit
            rows.append((label, edit, ""))
        self._section(roots["Клавиши"], "Горячие клавиши", rows)
        for lay in roots.values():
            lay.addStretch(1)
        quit_btn = QPushButton("Выйти из Shotter")
        quit_btn.setToolTip("Cmd+Q")
        quit_btn.clicked.connect(QApplication.quit)
        foot = QHBoxLayout()
        foot.setContentsMargins(22, 8, 22, 18)
        foot.addStretch(1)
        foot.addWidget(quit_btn)
        QShortcut(QKeySequence.StandardKey.Quit, self, activated=QApplication.quit)
        # содержимое прокручивается, если не помещается на экране
        scroll = QScrollArea(self)
        scroll.setWidget(self.pages)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        self.pages.setAutoFillBackground(False)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addLayout(tab_row)
        outer.addWidget(scroll, 1)
        outer.addLayout(foot)
        self.apply_theme()  # стиль до расчёта размеров: он меняет высоту галочек и полей
        for i in range(self.pages.count()):
            self.pages.widget(i).layout().activate()
        avail = QGuiApplication.primaryScreen().availableGeometry().height()
        need = self.pages.sizeHint().height()
        self.pages.setMinimumHeight(need)
        chrome = tab_row.sizeHint().height() + foot.sizeHint().height()
        self.setFixedSize(480, min(need + chrome, int(avail * 0.88)))
        self.apply_theme()

    @staticmethod
    def _hint(text):
        return Muted(text)

    @staticmethod
    def _box(*widgets):
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        for x in widgets:
            lay.addWidget(x)
        return w

    @staticmethod
    def _section(root, title, rows):
        cap = Muted(title.upper())
        f = cap.font()
        f.setWeight(QFont.Weight.DemiBold)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
        cap.setFont(f)
        cap.setContentsMargins(6, 12, 0, 2)
        root.addWidget(cap)
        root.addWidget(Card(rows))

    def _set_hotkey(self, attr, combo):
        if any(getattr(prefs, a) == combo for a in self.hk_edits if a != attr):
            self.hk_edits[attr].flash("Уже занято")
            return
        setattr(prefs, attr, combo)
        self.hk_edits[attr].set_combo(combo)

    def apply_theme(self):
        self.setStyleSheet(ui_css())

    def showEvent(self, e):
        for w, setter in ((self.fmt, lambda: self.fmt.setCurrentIndex(self.fmt.findData(prefs.fmt))),
                           (self.after, lambda: self.after.setCurrentIndex(self.after.findData(prefs.after_capture))),
                           (self.backdrop, lambda: self.backdrop.setCurrentIndex(self.backdrop.findData(prefs.backdrop))),
                           (self.pad, lambda: self.pad.setValue(prefs.backdrop_pad)),
                           (self.blur_style, lambda: self.blur_style.setCurrentIndex(self.blur_style.findData(prefs.blur_style))),
                           (self.quality, lambda: self.quality.setValue(prefs.quality)),
                           (self.glass, lambda: self.glass.setValue(prefs.glass)),
                           (self.auto_blur, lambda: self.auto_blur.setChecked(prefs.auto_blur)),
                           (self.ask, lambda: self.ask.setChecked(prefs.ask))):
            w.blockSignals(True)
            setter()
            w.blockSignals(False)
        for attr, cb in self.bl_checks.items():
            cb.blockSignals(True)
            cb.setChecked(getattr(prefs, attr))
            cb.blockSignals(False)
        self.kinds_box.setEnabled(prefs.auto_blur)
        self.q_val.setText(str(prefs.quality))
        self.quality.setEnabled(FORMATS[prefs.fmt][2])
        self.dir_lbl.setText(Path(prefs.quick_dir).name or prefs.quick_dir)
        super().showEvent(e)

    def parent_update(self):
        _BLUR_CACHE.clear()

    def _auto_blur_toggled(self, v):
        prefs.auto_blur = v
        self.kinds_box.setEnabled(v)

    def _fmt(self):
        prefs.fmt = self.fmt.currentData()
        self.quality.setEnabled(FORMATS[prefs.fmt][2])

    def _quality(self, v):
        prefs.quality = v
        self.q_val.setText(str(v))

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Папка для снимков", prefs.quick_dir)
        if d:
            prefs.quick_dir = d
            self.dir_lbl.setText(Path(d).name)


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


def contrast(color):
    """Чёрный или белый: что лучше читается рядом с этим цветом."""
    lum = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
    return QColor("black") if lum > 150 else QColor("white")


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


BACKDROPS = {"sunset": ("Закат", "#ff9a8b", "#ff5e8a"), "ocean": ("Океан", "#2193b0", "#6dd5ed"),
             "forest": ("Лес", "#0f9b8e", "#38ef7d"), "dusk": ("Сумерки", "#667eea", "#764ba2"),
             "graphite": ("Графит", "#232526", "#515558"), "snow": ("Снег", "#f5f7fa", "#c3cfe2")}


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


def visible_windows():
    """Видимые окна приложений сверху вниз в координатах экрана: для выбора окна кликом."""
    if not is_cocoa():
        return []
    try:
        import Quartz
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        out, me = [], os.getpid()
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID):
            if w.get("kCGWindowLayer") != 0 or w.get("kCGWindowOwnerPID") == me or w.get("kCGWindowAlpha", 1) < 0.05:
                continue
            b = w["kCGWindowBounds"]
            r = QRect(int(b["X"]), int(b["Y"]), int(b["Width"]), int(b["Height"]))
            if r.width() >= 60 and r.height() >= 40:
                out.append(r)
        return out
    except Exception as ex:
        log.warning("список окон недоступен: %s", ex)
        return []


class EscLineEdit(QLineEdit):
    escaped = pyqtSignal()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.escaped.emit()
            return
        super().keyPressEvent(e)
        # QLineEdit пропускает Enter и стрелки вверх/вниз дальше: редактор под ним скопировал бы снимок и закрылся
        enter = e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if enter or not e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            e.accept()


class ScanJob:
    """Поиск конфиденциальных данных в отдельном потоке. Результат забирает основной поток (ready / wait)."""

    def __init__(self, img, kinds, sel):
        self.sel, self.boxes, self.failed = QRect(sel), [], True  # пока не доказано обратное: не проверено; sel: где стояла рамка в момент запуска
        self._args = (img, kinds)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        try:
            self.boxes, self.failed = find_sensitive(*self._args), False
        except ScanError as ex:
            self.boxes = ex.boxes

    def ready(self):
        return not self._thread.is_alive()

    def wait(self):
        self._thread.join()


class Overlay(QWidget):
    done = pyqtSignal()
    result = pyqtSignal(str, str)  # (сообщение для выреза, путь к картинке или "")
    pinned = pyqtSignal(QImage, QRect, float)  # (картинка, место на экране, масштаб экрана)
    text_ready = pyqtSignal(str, list)  # распознанный текст и QR-коды, чтобы показать их в окне
    share_requested = pyqtSignal(str)  # путь к файлу для системного меню «Поделиться»
    scroll_requested = pyqtSignal(QRect)  # место на экране, с которого снимать длинный снимок
    chart_requested = pyqtSignal(QImage)  # чистый фрагмент снимка: из таблицы на нём построят график

    def __init__(self, shot: QPixmap, geometry: QRect, ocr_mode=False, scroll_mode=False):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.ocr_mode, self.scroll_mode = ocr_mode, scroll_mode
        self.host: EditorHost | None = None  # окно вокруг готовой картинки; у снимка экрана его нет
        self._tb_ready = False
        self.shot = shot
        self.shot_img = shot.toImage()
        self.shot_img.setDevicePixelRatio(1.0)  # дальше работаем в пикселях
        self.dpr = shot.devicePixelRatio()
        self.setGeometry(geometry)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.sel = QRect()
        self.anns: list[Ann] = []
        self.cur: Ann | None = None
        self.tool: str | None = None
        self.color = PALETTE[0]
        self.pen_w = WIDTHS[1]
        self.drag = None
        self.edit = None
        self.cursor_pos = None
        self.title_text = ""  # заголовок снимка (полоса над ним)
        self._prev_tool = None
        self._undo, self._redo = [], []  # снимки набора объектов
        self.sel_ann = None  # выбранный нарисованный объект
        self.ann_drag = None  # перетаскивание объекта или его конца
        self._ann_pre = None
        self.windows, self.hover_win, self._click_win = [], None, None  # выбор окна кликом
        self.space_down = False
        self._last_pos = QPoint()
        self.hide_on = None  # выбор кнопкой «Скрыть» для этого снимка; None: как в настройках
        self._dismissed: list[QRect] = []  # автоскрытие, которое пользователь удалил как лишнее
        self.scan_failed = False  # проверка на данные не удалась: говорим об этом, а не молчим
        self.notice = ""  # предупреждение прямо на снимке
        self.info = ""  # короткий ответ на действие, гаснет сам
        self._forced = False  # проверку запустили кнопкой: отвечаем, даже если ничего не нашлось
        self._info_timer = QTimer(self, singleShot=True, interval=2500)
        self._info_timer.timeout.connect(lambda: self._say(""))
        self._scan = QTimer(self, singleShot=True)
        self._scan.timeout.connect(self.auto_blur)
        self._job: ScanJob | None = None
        self._rescan = False  # пока шла проверка, рамка изменилась: нужна ещё одна
        self._poll = QTimer(self, interval=40)
        self._poll.timeout.connect(self._scan_tick)
        self.toolbar = self._build_toolbar()
        self.toolbar.hide()

    # ---- место на экране: снимок экрана занимает его целиком, готовая картинка лежит в окне с прокруткой ----
    def _view(self):
        """Видимая часть картинки в её координатах."""
        if self.host is None:
            return self.rect()
        return QRect(-self.pos(), self.host.scroll.viewport().size()).intersected(self.rect())

    def _bounds(self):
        """Где могут стоять панели: весь экран в координатах картинки."""
        return self.rect() if self.host is None else QRect(self.mapFrom(self.host, QPoint(0, 0)), self.host.size())

    def _src(self, r):
        """Прямоугольник картинки в пикселях. Вся картинка целиком отдаётся без потери крайних пикселей."""
        if r == self.rect():
            return self.shot_img.rect()
        d = self.dpr
        return QRect(int(r.x() * d), int(r.y() * d), int(r.width() * d), int(r.height() * d)).intersected(self.shot_img.rect())

    # ---- панели инструментов: слева вертикальная полоса с рисованием, снизу действия ----
    def _build_toolbar(self):
        rail = self.rail = ToolRail()
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(6, 8, 6, 8)
        rl.setSpacing(2)
        self.tool_btns = {}
        self.select_btn = Btn("select", tip="Выбор и перемещение (V)", size=32)
        self.select_btn.setCheckable(True)
        self.select_btn.setChecked(True)
        self.select_btn.clicked.connect(lambda: self._choose_tool(None))
        rl.addWidget(self.select_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        for kind, _label, tip in TOOLS:
            b = Btn(kind, tip=tip, size=32)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=kind: self._set_tool(k))
            self.tool_btns[kind] = b
            rl.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        rl.addWidget(Sep(), 0, Qt.AlignmentFlag.AlignHCenter)
        self.width_btns = {}
        for w in WIDTHS:
            b = Btn("thick", tip=f"Толщина {w} px", size=30)
            b.value = w
            b.setCheckable(True)
            b.setChecked(w == self.pen_w)
            b.clicked.connect(lambda _=False, v=w: self._set_width(v))
            self.width_btns[w] = b
            rl.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        self.style_btn = self._action("text_outline", "", "", self._next_text_style, size=30)
        rl.addWidget(self.style_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        dots = QWidget()
        grid = QGridLayout(dots)
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setSpacing(2)
        self.color_dots = []
        for i, col in enumerate(PALETTE):
            d = Dot(self, col)
            d.clicked.connect(lambda _=False, c=col: self._pick_color(c))
            self.color_dots.append(d)
            grid.addWidget(d, i // 2, i % 2)
        picker = Btn("picker", tip="Пипетка: взять цвет с экрана", size=27)
        picker.setCheckable(True)
        picker.clicked.connect(lambda: self._set_tool("picker"))
        self.tool_btns["picker"] = picker
        grid.addWidget(picker, 3, 0, Qt.AlignmentFlag.AlignCenter)
        self.custom_dot = Dot(self, QColor("#888888"))  # последний взятый пипеткой цвет
        self.custom_dot.clicked.connect(lambda: self._pick_color(self.custom_dot.col))
        self.custom_dot.hide()
        grid.addWidget(self.custom_dot, 4, 0, Qt.AlignmentFlag.AlignCenter)
        more = Btn("plus", tip="Свой цвет…", size=27)
        more.clicked.connect(self._custom_color)
        grid.addWidget(more, 3, 1, Qt.AlignmentFlag.AlignCenter)
        rl.addWidget(dots, 0, Qt.AlignmentFlag.AlignHCenter)
        rl.addWidget(Sep(), 0, Qt.AlignmentFlag.AlignHCenter)
        rl.addWidget(self._action("undo", "", "Отменить (Cmd+Z)", self.undo, size=32), 0, Qt.AlignmentFlag.AlignHCenter)
        rl.addWidget(self._action("redo", "", "Повторить (Cmd+Shift+Z)", self.redo, size=32), 0, Qt.AlignmentFlag.AlignHCenter)
        rail.hide()

        tb = Toolbar()
        lay = QHBoxLayout(tb)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(3)
        # группа 1: работа с содержимым
        lay.addWidget(self._action("ocr", "Текст", "Распознать текст и скопировать", self.ocr))
        self.hide_btn = self._action("shield", "Скрыть", "Скрыть данные. Повторное нажатие вернёт всё как было",
                                     self.toggle_hide)
        self.hide_btn.setCheckable(True)
        lay.addWidget(self.hide_btn)
        lay.addSpacing(5)
        lay.addWidget(Sep(True))
        lay.addSpacing(5)
        # остальное: оформление, отправка, формат
        self.more_btn = self._action("more", "Ещё", "Заголовок, фон, закрепить, поделиться, график, печать, формат",
                                     self._show_more)
        self.more_btn.setCheckable(True)
        lay.addWidget(self.more_btn)
        lay.addSpacing(5)
        lay.addWidget(Sep(True))
        lay.addSpacing(5)
        # итог
        self.save_btn = self._action("save", "Сохранить", "", self.save)
        lay.addWidget(self.save_btn)
        lay.addWidget(self._action("copy", "Копировать", "Копировать (Enter)", self.copy, primary=True))
        lay.addWidget(self._action("close", "", "Закрыть (Esc)", self.close, size=34))
        self._upd_buttons()
        prefs.changed.connect(self._upd_buttons)
        return tb

    def _action(self, kind, text, tip, slot, primary=False, size=36):
        b = Btn(kind, text, tip, primary, size)
        b.clicked.connect(slot)
        return b

    def _over_more(self, w):
        """Всплывающее окно над кнопкой «Ещё», а если сверху нет места, под ней."""
        w.adjustSize()
        g = self.more_btn.mapToGlobal(QPoint(0, 0))
        screen = QGuiApplication.screenAt(g) or QGuiApplication.primaryScreen()
        above = g.y() - w.height() - 12
        w.popup(QPoint(g.x(), above if above >= screen.availableGeometry().top() else g.y() + self.more_btn.height() + 12))

    def _after_menu(self, make):
        """Следующее окошко открывается, когда меню уже закрылось: иначе смена фокуса закроет и его."""
        def show():
            if not sip.isdeleted(self) and self.isVisible():
                self._over_more(make())

        QTimer.singleShot(90, show)

    def _show_more(self):
        self._upd_buttons()  # клик переключил подсветку кнопки: возвращаем
        title = self.title_text if len(self.title_text) <= 24 else self.title_text[:23] + "…"
        self._over_more(PopupMenu([
            ("title", f"Заголовок: {title}" if title else "Заголовок…", self._edit_title),
            ("backdrop", f"Фон: {BACKDROPS[prefs.backdrop][0]}" if prefs.backdrop in BACKDROPS else "Фон…",
             self._pick_backdrop),
            None,
            ("pin", "Закрепить на экране", self.pin),
            ("share", "Поделиться…", self.share),
            ("chart", "График из таблицы", self.make_chart),
            ("print", "Печать…", self.print_),
            *([("scroll", "Длинный снимок", self.scroll_shot)] if self.host is None else []),
            None,
            ("save", f"Формат файла: {FORMATS[prefs.fmt][0]}", self._pick_format),
        ]))

    def _pick_format(self):
        """Выбор формата сохранения во всплывающем меню приложения; у текущего формата галочка."""
        self._after_menu(lambda: PopupMenu([("check" if k == prefs.fmt else "", label, lambda k=k: setattr(prefs, "fmt", k))
                                            for k, (label, _, _) in FORMATS.items()]))

    def _edit_title(self):
        self._after_menu(lambda: TitleInput(self.title_text, self._set_title))

    def _set_title(self, text):
        self.title_text = text.strip()
        self._upd_buttons()
        self.update()

    def _pick_backdrop(self):
        self._after_menu(BackdropPicker)

    def _upd_buttons(self):
        """«Ещё» подсвечена, если у снимка есть заголовок или фон: они попадут в результат."""
        try:
            self.more_btn.setChecked(bool(self.title_text) or prefs.backdrop in BACKDROPS)
            self.save_btn.setToolTip(f"Сохранить в {FORMATS[prefs.fmt][0]} (Cmd+S)")
            self.style_btn.kind = f"text_{prefs.text_style}"
            self.style_btn.setToolTip(f"Текст {TEXT_STYLES[prefs.text_style]}. Нажми, чтобы сменить")
            self.style_btn.update()
        except RuntimeError:  # панель уже закрыта
            pass

    def _activate(self, kind):
        self.tool = kind
        for k, b in self.tool_btns.items():
            b.setChecked(k == kind)
        self.select_btn.setChecked(kind is None)
        if kind is not None:
            self.sel_ann = None
        self.update()

    def _choose_tool(self, kind):
        """Прямой выбор инструмента (клавиши и кнопка выбора): без переключения туда-обратно."""
        self._commit_text()
        if kind == "picker" and self.tool != "picker":
            self._prev_tool = self.tool
        self._activate(kind)

    def _set_tool(self, kind):
        self._commit_text()
        if kind == "picker" and self.tool != "picker":
            self._prev_tool = self.tool
        self._activate(None if self.tool == kind else kind)

    def _pick_at(self, pos):
        """Пипетка: берёт точный цвет пикселя снимка и возвращает прежний инструмент."""
        d, img = self.dpr, self.shot_img
        c = img.pixelColor(min(max(int(pos.x() * d), 0), img.width() - 1),
                           min(max(int(pos.y() * d), 0), img.height() - 1))
        c.setAlpha(255)
        self.color = c
        self.custom_dot.col = c
        self.custom_dot.show()
        for dot in self.color_dots + [self.custom_dot]:
            dot.update()
        self._activate(self._prev_tool)

    def _custom_color(self):
        """Системная палитра: оверлей на время скрывается, чтобы не закрывать окно выбора цвета."""
        self._commit_text()
        self.window().hide()
        self._hide_panels()
        c = QColorDialog.getColor(self.color, None, "Цвет")
        self.window().show()
        self._place_toolbar()
        self.activateWindow()
        if c.isValid():
            self.custom_dot.col = QColor(c)
            self.custom_dot.show()
            self._pick_color(QColor(c))

    def _pick_color(self, color):
        self.color = color
        for d in self.color_dots + [self.custom_dot]:
            d.update()
        if self.edit:
            le, pos, _c, w, ann = self.edit
            self.edit = (le, pos, QColor(color), w, ann)
            self._restyle_edit()
        a = self.sel_ann
        if a is not None and a.kind not in ("blur", "focus"):  # цвет применяется и к выбранному объекту
            self._push_undo()
            a.color = QColor(color)
            self.update()

    def _set_width(self, w):
        self.pen_w = w
        for v, b in self.width_btns.items():
            b.setChecked(v == w)
        if self.edit:
            le, pos, c, _w, ann = self.edit
            self.edit = (le, pos, c, w, ann)
            self._restyle_edit()
        a = self.sel_ann
        if a is not None and a.kind not in ("blur", "focus"):  # толщина тоже
            self._push_undo()
            a.width = w
            self.update()

    def _hide_panels(self):
        self.toolbar.hide()
        self.rail.hide()

    def _layout_panels(self):
        """Места для нижней и боковой панелей (в координатах оверлея). Панели не должны перекрываться,
        даже если выделение маленькое: нижняя панель сдвигается вправо от боковой, а при нехватке места
        боковая переезжает левее нижней."""
        self.toolbar.adjustSize()
        self.rail.adjustSize()
        w, h = self.toolbar.width(), self.toolbar.height()
        rw, rh = self.rail.width(), self.rail.height()
        area, s = self._bounds(), self.sel
        if self.host is not None:  # картинка прокручена: панели стоят у видимой части
            s = s.intersected(self._view()) if s.intersects(self._view()) else self._view()
        left, top, right, bottom = area.left(), area.top(), area.left() + area.width(), area.top() + area.height()
        x = max(left + 8, min(s.right() - w, right - w - 8))
        y = s.bottom() + 8
        if y + h > bottom:
            y = s.top() - h - 8
        if y < top:
            y = s.bottom() - h - 8
        rx = s.left() - rw - 10
        if rx < left + 8:
            rx = s.right() + 10
        if rx + rw > right - 8:
            rx = s.left() + 8
        ry = max(top + 8, min(s.top(), bottom - rh - 8))
        bar, rail = QRect(x, y, w, h), QRect(rx, ry, rw, rh)
        gap, screen = 10, area

        def apart(a, b):
            return not a.adjusted(-gap, -gap, gap, gap).intersects(b)

        if not apart(bar, rail):
            # от предпочтительных вариантов (боковая остаётся рядом с выделением) к запасным
            right_of_rail, left_of_bar, right_of_bar = QRect(bar), QRect(rail), QRect(rail)
            right_of_rail.moveLeft(rail.right() + gap + 1)  # 1) нижняя правее боковой
            left_of_bar.moveLeft(bar.left() - rw - gap)  # 2) боковая левее нижней
            right_of_bar.moveLeft(bar.right() + gap + 1)  # 5) боковая правее нижней
            rail_top, bar_below = QRect(rail), QRect(bar)
            rail_top.moveTop(top + 8)  # 3) боковая прижата к верху, нижняя под ней
            bar_below.moveTop(rail_top.bottom() + gap + 1)
            rail_bottom, bar_above = QRect(rail), QRect(bar)
            rail_bottom.moveTop(bottom - rh - 8)  # 4) боковая прижата к низу, нижняя над ней
            bar_above.moveTop(rail_bottom.top() - h - gap - 1)
            for b2, r2 in ((right_of_rail, rail), (bar, left_of_bar), (bar_below, rail_top),
                           (bar_above, rail_bottom), (bar, right_of_bar)):
                if screen.contains(b2) and screen.contains(r2) and apart(b2, r2):
                    bar, rail = b2, r2
                    break
        return bar, rail

    def _place_toolbar(self):
        bar, rail = self._layout_panels()
        self.toolbar.move(self.mapToGlobal(bar.topLeft()))
        self.rail.move(self.mapToGlobal(rail.topLeft()))
        self.toolbar.show()
        self.rail.show()
        if not self._tb_ready:
            self._tb_ready = True
            for win in (self.toolbar, self.rail):
                mac_prepare_window(win, win.geometry(), level=1002)

    # ---- мышь ----
    def _hit(self, pos):
        r = self.sel
        cx, cy = r.center().x(), r.center().y()
        pts = {"tl": r.topLeft(), "t": QPoint(cx, r.top()), "tr": r.topRight(), "r": QPoint(r.right(), cy),
               "br": r.bottomRight(), "b": QPoint(cx, r.bottom()), "bl": r.bottomLeft(), "l": QPoint(r.left(), cy)}
        for name in HANDLES:
            if (pts[name] - pos).manhattanLength() <= 10:
                return name
        return "move" if r.contains(pos) else None

    def _ann_at(self, pos):
        for a in reversed(self.anns):
            if ann_hit(a, pos):
                return a
        return None

    def _handle_at(self, pos):
        """Ручка конца выбранной линии, стрелки, рамки или эллипса (0 или -1)."""
        a = self.sel_ann
        if a is not None and a.kind in TWO_POINT and len(a.points) >= 2:
            for idx in (0, -1):
                if (a.points[idx] - pos).manhattanLength() <= 12:
                    return idx
        return None

    def _window_at(self, pos):
        for r in self.windows:
            if r.contains(pos):
                return r
        return None

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pos = e.position().toPoint()
        self._commit_text()
        self._last_pos = pos
        if self.tool == "picker" and not self.sel.isNull():
            self._pick_at(pos)
            return
        if self.sel.isNull():
            self._click_win = self.hover_win  # клик без перетаскивания выделит окно под курсором
            self.sel = QRect(pos, pos)
            self.drag = ("new", pos, QRect())
            return
        mode = self._hit(pos)
        if not self.tool:  # режим выбора: ручки и сами нарисованные объекты
            h = self._handle_at(pos)
            if h is not None:
                self._ann_pre = self._snapshot()
                self.ann_drag = ("end", h, None)
                return
            if self.sel.contains(pos) and not (mode and mode != "move"):
                hit = self._ann_at(pos)
                if hit is not None:
                    self.sel_ann = hit
                    self._ann_pre = self._snapshot()
                    self.ann_drag = ("move", pos, [QPoint(q) for q in hit.points])
                    self.update()
                    return
            if self.sel_ann is not None and (mode == "move" or mode is None):
                self.sel_ann = None
                self.update()
        if mode and mode != "move":
            self.drag = (mode, pos, QRect(self.sel))
            self._hide_panels()
        elif self.tool and self.sel.contains(pos):
            if self.tool == "text":
                hit = self._ann_at(pos)  # клик по готовой надписи правит её, а не ставит новую поверх
                self._start_text(pos, hit if hit is not None and hit.kind == "text" else None)
            elif self.tool == "badge":
                self._push_undo()
                n = 1 + max((int(a.text) for a in self.anns if a.kind == "badge"), default=0)
                self.anns.append(Ann("badge", self.color, self.pen_w, [pos], str(n)))
                self.update()
            else:
                self.cur = Ann(self.tool, self.color, self.pen_w, [pos])
        elif mode == "move":
            self.drag = ("move", pos, QRect(self.sel))
            self._hide_panels()

    def mouseMoveEvent(self, e):
        pos = e.position().toPoint()
        shift = bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        old = self._loupe_rect() if self._loupe_active() else None
        self.cursor_pos = pos
        if self.host is not None and (self.drag or self.cur or self.ann_drag):  # тянем к краю: картинка едет следом
            self.host.scroll.ensureVisible(pos.x(), pos.y(), 0, 12)
        new = self._loupe_rect() if self._loupe_active() else None
        if (old or new) and not self.drag:  # при перетаскивании и так перерисовывается всё
            self.update((old or new).united(new or old))
        if self.ann_drag:
            kind, arg, orig = self.ann_drag
            a = self.sel_ann
            if kind == "move":
                d = pos - arg
                a.points = [q + d for q in orig]
            else:
                other = a.points[-1 if arg == 0 else 0]
                a.points[arg] = constrain(other, pos, a.kind) if shift else pos
            self.update()
            return
        if self.drag:
            mode, start, orig = self.drag
            if mode == "new":
                if self.space_down:  # пробел во время выделения двигает рамку целиком
                    delta = pos - self._last_pos
                    r = self.sel.translated(delta)
                    r.moveLeft(max(0, min(r.left(), self.width() - r.width())))
                    r.moveTop(max(0, min(r.top(), self.height() - r.height())))
                    delta = r.topLeft() - self.sel.topLeft()
                    self.sel = r
                    self.drag = ("new", start + delta, orig)
                else:
                    end = constrain(start, pos, "rect") if shift else pos  # Shift: квадрат
                    self.sel = QRect(start, end).normalized().intersected(self.rect())
            elif mode == "move":
                r = orig.translated(pos - start)
                r.moveLeft(max(0, min(r.left(), self.width() - r.width())))
                r.moveTop(max(0, min(r.top(), self.height() - r.height())))
                self.sel = r
            else:
                r = QRect(orig)
                if "l" in mode:
                    r.setLeft(pos.x())
                if "r" in mode:
                    r.setRight(pos.x())
                if "t" in mode:
                    r.setTop(pos.y())
                if "b" in mode:
                    r.setBottom(pos.y())
                self.sel = r.normalized().intersected(self.rect())
            self._last_pos = pos
            self.update()
        elif self.cur:
            pts = self.cur.points
            if self.cur.kind in ("pen", "marker"):
                pts.append(pos)
            else:
                pts[1:] = [constrain(pts[0], pos, self.cur.kind) if shift else pos]
            self.update()
        elif self.sel.isNull():
            w = self._window_at(pos)
            if w != self.hover_win:
                self.hover_win = w
                self.update()
        else:
            mode = self._hit(pos)
            if mode in HANDLE_CURSORS:
                self.setCursor(HANDLE_CURSORS[mode])
            elif not self.tool and self._handle_at(pos) is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            elif mode == "move" and not self.tool:
                self.setCursor(Qt.CursorShape.OpenHandCursor if self._ann_at(pos) else Qt.CursorShape.SizeAllCursor)
            else:
                self.setCursor(Qt.CursorShape.CrossCursor)
        self._last_pos = pos

    def mouseReleaseEvent(self, e):
        if self.ann_drag:
            self.ann_drag = None
            if ann_sig(self.anns) != ann_sig(self._ann_pre or []):
                self._undo.append(self._ann_pre)
                self._redo.clear()
            self.update()
            return
        if self.drag:
            mode = self.drag[0]
            self.drag = None
            small = self.sel.width() < 5 or self.sel.height() < 5
            if small and mode == "new" and self._click_win is not None:  # клик по окну выделяет его целиком
                self.sel = QRect(self._click_win).intersected(self.rect())
                small = False
            self._click_win = None
            if small:
                self.sel = QRect()
                self.update()
                return
            if mode == "new":
                self._after_selection(bool(e.modifiers() & Qt.KeyboardModifier.AltModifier))
            else:
                self._place_toolbar()
                self._scan.start(30)
        elif self.cur:
            a, self.cur = self.cur, None
            if a.kind in TWO_POINT and (len(a.points) < 2 or (a.points[0] - a.points[-1]).manhattanLength() < 3):
                self.update()  # случайный клик без протяжки: пустую фигуру не создаём
                return
            self._push_undo()
            self.anns.append(a)
            self.update()

    def _after_selection(self, alt):
        """Что делать сразу после выделения: открыть редактор, скопировать или сохранить (⌥ открывает редактор)."""
        mode = prefs.after_capture
        if self.scroll_mode:
            self.scroll_shot()
        elif self.ocr_mode:
            self._place_toolbar()
            self.ocr()
        elif mode in ("copy", "save") and not alt:
            self.auto_blur()  # copy и _save_quick дождутся результата
            self.copy() if mode == "copy" else self._save_quick()
        else:
            self._place_toolbar()
            self._scan.start(30)

    # ---- отмена и повтор: снимки набора объектов ----
    def _snapshot(self):
        return [copy_ann(a) for a in self.anns]

    def _push_undo(self):
        self._undo.append(self._snapshot())
        del self._undo[:-100]
        self._redo.clear()

    def undo(self):
        self._commit_text()
        if self._undo:
            self._redo.append(self._snapshot())
            self._restore(self._undo.pop())

    def redo(self):
        self._commit_text()
        if self._redo:
            self._undo.append(self._snapshot())
            self._restore(self._redo.pop())

    def _restore(self, anns):
        had = any(a.auto for a in self.anns)
        self.anns = anns
        now = any(a.auto for a in anns)
        if had != now:  # отмена убрала или вернула скрытие: следующая проверка должна это учитывать
            self.hide_on = now
        self.sel_ann = None
        self.update()
        self._sync_hide_btn()

    def _delete_selected(self):
        a = self.sel_ann
        if a is not None and any(x is a for x in self.anns):
            self._push_undo()
            if a.auto:
                self._dismissed.append(QRect(a.points[0], a.points[-1]).normalized())
            self.anns = [x for x in self.anns if x is not a]
            self.sel_ann = None
            self.update()
            self._sync_hide_btn()

    def _nudge(self, dx, dy):
        a = self.sel_ann
        if a is not None:
            self._push_undo()
            a.points = [q + QPoint(dx, dy) for q in a.points]
        elif not self.sel.isNull():
            r = self.sel.translated(dx, dy)
            r.moveLeft(max(0, min(r.left(), self.width() - r.width())))
            r.moveTop(max(0, min(r.top(), self.height() - r.height())))
            self.sel = r
            self._place_toolbar()
            self._scan.start(250)  # в рамку могло попасть новое; пауза, чтобы не проверять на каждый пиксель
        self.update()

    def keyPressEvent(self, e):
        mods = e.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)  # на macOS это Cmd
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        key = e.key()
        # по физической клавише: сочетания работают и в русской раскладке
        name = KEYNAMES.get(e.nativeVirtualKey()) if is_cocoa() else (chr(key).lower() if 32 <= key < 127 else None)
        have_sel = not self.sel.isNull()
        if key == Qt.Key.Key_Escape:  # Esc по шагам: снять выбор, выключить инструмент, закрыть
            if self.sel_ann is not None:
                self.sel_ann = None
                self.update()
            elif self.tool:
                self._activate(None)
            else:
                self.close()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and have_sel:
            self.copy()
        elif ctrl and name == "z":
            self.redo() if shift else self.undo()
        elif ctrl and name == "c" and have_sel:
            self.copy()
        elif ctrl and name == "s" and have_sel:
            self.save()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._delete_selected()
        elif key == Qt.Key.Key_Space:
            self.space_down = True
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            step = 10 if shift else 1
            dx = {Qt.Key.Key_Left: -step, Qt.Key.Key_Right: step}.get(key, 0)
            dy = {Qt.Key.Key_Up: -step, Qt.Key.Key_Down: step}.get(key, 0)
            self._nudge(dx, dy)
        elif have_sel and not ctrl and name in TOOL_KEYS:
            self._choose_tool(TOOL_KEYS[name])
        elif have_sel and not ctrl and name in ("1", "2", "3", "4"):
            self._set_width(WIDTHS[int(name) - 1])
        elif self.host is not None:  # PageUp, PageDown листают длинную картинку
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self.space_down = False
        super().keyReleaseEvent(e)

    # ---- текст ----
    def _start_text(self, pos, ann=None):
        """Новая надпись или правка готовой (ann): поле ввода встаёт на её место."""
        le = EscLineEdit(self)
        if ann is not None:
            pos, color, width = ann.points[0], QColor(ann.color), ann.width
            self.sel_ann = None
            le.setText(ann.text)
        else:
            color, width = QColor(self.color), self.pen_w
        self.edit = (le, pos, color, width, ann)
        le.move(pos)
        self._restyle_edit()
        le.show()
        le.setFocus()
        le.textChanged.connect(self._restyle_edit)
        le.returnPressed.connect(self._commit_text)
        le.escaped.connect(self._cancel_text)
        self.update()

    def _restyle_edit(self, *_):
        """Поле ввода показывает выбранный цвет и размер и растёт вместе с текстом."""
        le, pos, color, width, _ann = self.edit
        f = text_font(width)
        le.setFont(f)
        back = contrast(color)
        le.setStyleSheet(f"background:rgba({back.red()},{back.green()},{back.blue()},150);color:{color.name()};"
                         "border:1px dashed #888;border-radius:0;padding:0 2px;min-height:0;")
        need = QFontMetrics(f).horizontalAdvance(le.text()) + 40
        le.resize(max(60, min(max(220, need), self.width() - pos.x() - 4)), le.sizeHint().height())

    def _commit_text(self):
        if not self.edit:
            return
        le, pos, color, width, ann = self.edit
        self.edit = None
        text = le.text().strip()
        le.deleteLater()
        if ann is None:
            if text:
                self._push_undo()
                self.anns.append(Ann("text", color, width, [pos], text, style=prefs.text_style))
        elif not text:  # всё стёрли: надпись удаляется
            self._push_undo()
            self.anns = [x for x in self.anns if x is not ann]
        elif (text, color, width) != (ann.text, ann.color, ann.width):
            self._push_undo()
            ann.text, ann.color, ann.width = text, color, width
        self.setFocus()
        self.update()

    def _cancel_text(self):
        if self.edit:
            self.edit[0].deleteLater()
            self.edit = None
            self.setFocus()
            self.update()

    def _next_text_style(self):
        """Обводка, подложка, без фона: для новых надписей и для выбранной."""
        keys = list(TEXT_STYLES)
        a = self.sel_ann if self.sel_ann is not None and self.sel_ann.kind == "text" else \
            (self.edit[4] if self.edit else None)
        now = a.style if a is not None else prefs.text_style
        new = keys[(keys.index(now) + 1) % len(keys)]
        prefs.text_style = new
        if a is not None:
            self._push_undo()
            a.style = new
        self._upd_buttons()
        self._say(f"Текст {TEXT_STYLES[new]}")

    def mouseDoubleClickEvent(self, e):
        pos = e.position().toPoint()
        hit = self._ann_at(pos) if e.button() == Qt.MouseButton.LeftButton and not self.sel.isNull() else None
        if hit is not None and hit.kind == "text" and not self.tool:
            self.ann_drag = None
            self._start_text(pos, hit)
        else:
            self.mousePressEvent(e)

    # ---- отрисовка ----
    def paintEvent(self, _):
        p = QPainter(self)
        if self.host is not None:  # масштаб картинки может быть дробным
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawPixmap(0, 0, self.shot)
        p.fillRect(self.rect(), QColor(0, 0, 0, 110))
        if not self.sel.isNull():
            self._paint_selection(p)
        elif self.hover_win is not None and not self.drag:
            self._paint_window(p)
        if self._loupe_active():
            self._draw_loupe(p)

    def set_windows(self, rects):
        """Окна приложений (в координатах экрана), которые можно выбрать кликом."""
        origin = self.geometry().topLeft()
        self.windows = [r.translated(-origin) for r in rects if r.intersects(self.geometry())]

    def showEvent(self, e):
        super().showEvent(e)
        self.cursor_pos = self.mapFromGlobal(QCursor.pos())
        self.hover_win = self._window_at(self.cursor_pos)

    # ---- лупа: увеличенная область у курсора, координаты, размер выделения и цвет пикселя ----
    LOUPE_N, LOUPE_Z = 15, 8

    def _loupe_active(self):
        if self.cursor_pos is None:
            return False
        if self.sel.isNull() or self.tool == "picker":
            return True
        return bool(self.drag) and self.drag[0] != "move"

    def _loupe_rect(self):
        side = self.LOUPE_N * self.LOUPE_Z
        w, h = side + 8, side + 8 + 40
        pos = self.cursor_pos
        x, y = pos.x() + 24, pos.y() + 24
        view = self._view()
        if x + w > view.x() + view.width():
            x = pos.x() - 24 - w
        if y + h > view.y() + view.height():
            y = pos.y() - 24 - h
        return QRect(x, y, w, h)

    def _draw_loupe(self, p):
        N, Z = self.LOUPE_N, self.LOUPE_Z
        side, d, img, pos = N * Z, self.dpr, self.shot_img, self.cursor_pos
        cx = min(max(int(pos.x() * d), 0), img.width() - 1)
        cy = min(max(int(pos.y() * d), 0), img.height() - 1)
        src = QImage(N, N, QImage.Format.Format_ARGB32_Premultiplied)
        src.fill(QColor("black"))
        sp = QPainter(src)
        sp.drawImage(QPoint(0, 0), img, QRect(cx - N // 2, cy - N // 2, N, N))
        sp.end()
        big = src.scaled(side, side, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation)
        r = self._loupe_rect()
        lens = QRect(r.x() + 4, r.y() + 4, side, side)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QPainterPath()
        box.addRoundedRect(QRectF(r), 12, 12)
        p.fillPath(box, QColor(0, 0, 0, 220))
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(lens), 9, 9)
        p.setClipPath(clip)
        p.drawImage(lens, big)
        p.setClipping(False)
        cell = QRect(lens.x() + (N // 2) * Z, lens.y() + (N // 2) * Z, Z, Z)  # пиксель под курсором
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("black"), 1))
        p.drawRect(cell.adjusted(-1, -1, 1, 1))
        p.setPen(QPen(QColor("white"), 1))
        p.drawRect(cell)
        sizing = not self.sel.isNull() and self.drag and self.drag[0] != "move"
        px_size = self._src(self.sel).size()
        line1 = f"{px_size.width()} × {px_size.height()}" if sizing else f"{cx}, {cy}"
        f = QFont()
        f.setPixelSize(12)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(QRect(r.x() + 8, lens.bottom() + 5, r.width() - 16, 16), int(Qt.AlignmentFlag.AlignLeft.value), line1)
        px = img.pixelColor(cx, cy)
        p.setPen(QPen(QColor(255, 255, 255, 120), 1))
        p.setBrush(px)
        p.drawRoundedRect(QRectF(r.x() + 8, lens.bottom() + 24, 12, 12), 3, 3)
        f.setBold(False)
        f.setPixelSize(11)
        p.setFont(f)
        p.setPen(QColor("#dddddd"))
        p.drawText(QRect(r.x() + 26, lens.bottom() + 22, r.width() - 34, 16), int(Qt.AlignmentFlag.AlignLeft.value),
                   px.name().upper())
        p.restore()

    def _paint_window(self, p):
        """Окно под курсором подсвечивается: клик выделит его целиком."""
        r, d = self.hover_win.intersected(self.rect()), self.dpr
        p.drawPixmap(r, self.shot, QRect(int(r.x() * d), int(r.y() * d), int(r.width() * d), int(r.height() * d)))
        p.setPen(QPen(QColor(10, 132, 255, 130), 2))  # приглушённая рамка и почти прозрачная заливка
        p.setBrush(QColor(10, 132, 255, 10))
        p.drawRect(r.adjusted(1, 1, -1, -1))
        label = f"{int(r.width() * d)} × {int(r.height() * d)}"
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 150))
        ly = r.top() + 8
        p.drawRoundedRect(QRectF(r.left() + 8, ly, 86, 20), 6, 6)
        p.setPen(QColor("white"))
        p.drawText(r.left() + 16, ly + 14, label)

    def _paint_sel_ann(self, p):
        a = self.sel_ann
        if a is None or not any(x is a for x in self.anns):
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor("#ffffff"), 1.4, Qt.PenStyle.DashLine))
        p.drawRect(ann_rect(a))
        if a.kind in TWO_POINT and len(a.points) >= 2:
            p.setPen(QPen(QColor(BRAND_B), 2))
            p.setBrush(QColor("white"))
            for idx in (0, -1):
                p.drawEllipse(QPointF(a.points[idx]), 5, 5)

    def _paint_selection(self, p):
        s = self.sel
        d = self.dpr
        src = self._src(s)
        p.drawPixmap(s, self.shot, src)
        p.setClipRect(s)
        editing = self.edit[4] if self.edit else None
        draw_anns(p, [a for a in self.anns + ([self.cur] if self.cur else []) if a is not editing],
                  self.shot_img, d, s)
        self._paint_sel_ann(p)
        p.setClipping(False)
        if self.title_text:  # так заголовок будет выглядеть над снимком
            h = 46
            r = QRect(s.left(), s.top() - h if s.top() >= h else s.top(), s.width(), h)
            p.fillRect(r, QColor(28, 28, 30, 235))
            p.fillRect(r.left(), r.bottom() - 2, r.width(), 3, QColor(BRAND_A))
            f = QFont()
            f.setPixelSize(21)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(245, 245, 247))
            p.drawText(QRectF(r.left() + 18, r.top(), r.width() - 36, h - 3),
                       int(Qt.AlignmentFlag.AlignLeft.value | Qt.AlignmentFlag.AlignVCenter.value),
                       QFontMetrics(f).elidedText(self.title_text, Qt.TextElideMode.ElideRight, r.width() - 36))
        p.setPen(QPen(QColor("#0a84ff"), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(s)
        p.setBrush(QColor("#0a84ff"))
        cx, cy = s.center().x(), s.center().y()
        for q in (s.topLeft(), QPoint(cx, s.top()), s.topRight(), QPoint(s.right(), cy),
                  s.bottomRight(), QPoint(cx, s.bottom()), s.bottomLeft(), QPoint(s.left(), cy)):
            p.drawRect(q.x() - 3, q.y() - 3, 6, 6)
        label = f"{src.width()} × {src.height()}"
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 175))
        band = 46 if self.title_text else 0  # полоса заголовка занимает место над выделением
        if s.top() - band > 26:
            ly = s.top() - band - 24
        else:
            ly = s.top() + band + 6
        if self.host is not None:  # размер и сообщения видны и на прокрученной картинке
            ly = max(ly, self._view().top() + 6)
        p.drawRoundedRect(QRectF(s.left(), ly, 96, 20), 6, 6)
        p.setPen(QColor("white"))
        p.drawText(s.left() + 10, ly + 14, label)
        note = "Проверяю данные…" if self._job is not None else self.notice or self.info
        if note:
            f = QFont()
            f.setPixelSize(12)
            f.setBold(True)
            p.setFont(f)
            pill = QRectF(s.left(), ly + 26, QFontMetrics(f).horizontalAdvance(note) + 20, 24)
            pill.moveLeft(max(4.0, min(pill.left(), self.width() - pill.width() - 4)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#c62828") if note == self.notice else QColor(0, 0, 0, 190))
            p.drawRoundedRect(pill, 7, 7)
            p.setPen(QColor("white"))
            p.drawText(pill, int(Qt.AlignmentFlag.AlignCenter.value), note)

    # ---- действия ----
    def _sync_hide_btn(self):
        """Кнопка подсвечена, пока на снимке есть автоматически скрытые данные."""
        try:
            self.hide_btn.setChecked(any(a.auto for a in self.anns))
        except (AttributeError, RuntimeError):
            pass

    def toggle_hide(self):
        """Первое нажатие скрывает найденные данные, второе убирает скрытие: снимок как был (свои пометки остаются)."""
        self._commit_text()
        if any(a.auto for a in self.anns):
            self._push_undo()
            self.anns = [a for a in self.anns if not a.auto]
            self.sel_ann = None
            self.hide_on = False  # после изменения рамки скрытие само не вернётся
            self._scan.stop()
            self._say("Скрытие убрано")
        else:
            self._dismissed.clear()
            self.auto_blur(force=True)
        self._sync_hide_btn()

    def auto_blur(self, force=False):
        """Запускает поиск почт, телефонов, карт, токенов на выделенной области. Идёт в фоне: редактор не замирает,
        а копирование и сохранение дождутся результата (_finish_scan)."""
        self._scan.stop()
        if force:
            self.hide_on = self._forced = True
            if not prefs.blur_kinds():
                self._forced = False
                self._say("Все типы данных выключены в настройках")
                return
        if self.sel.isNull() or not self._want_hide():
            return
        if self._job is not None:  # вторую проверку рядом не запускаем: они только мешали бы друг другу
            self._rescan = self._job.sel != self.sel
            return
        s = self.sel
        crop = self.shot_img.copy(self._src(s))
        self.scan_failed, self.notice = False, ""
        self._job = ScanJob(crop, prefs.blur_kinds(), s)
        self._poll.start()
        self.update()

    def _say(self, text):
        self.info = text
        self._info_timer.start() if text else self._info_timer.stop()
        self.update()

    def _want_hide(self):
        return prefs.auto_blur if self.hide_on is None else self.hide_on

    def _scan_tick(self):
        if self._job is None:
            self._poll.stop()
        elif self._job.ready() and not (self.ann_drag or self.cur or self.drag):  # посреди движения мыши не вмешиваемся
            self._apply_scan()

    def _apply_scan(self):
        job, self._job = self._job, None
        again, self._rescan = self._rescan, False
        self._poll.stop()
        self.update()
        if not self._want_hide():  # пока шла проверка, скрытие выключили
            return
        self.scan_failed = job.failed
        self.notice = "Не удалось проверить снимок: скройте данные вручную" if job.failed else ""
        s, before = job.sel, sum(a.auto for a in self.anns)
        old = [QRect(a.points[0], a.points[-1]).normalized() for a in self.anns if a.auto]
        # удалённое вручную не возвращаем (если только его не вернула отмена)
        skip = [r for r in self._dismissed if not any(_overlap(r, q) > 0.5 for q in old)]
        anns = [a for a in self.anns if not a.auto]
        for fx, fy, fw, fh in job.boxes:
            p0 = QPoint(int(s.x() + fx * s.width()) - 5, int(s.y() + fy * s.height()) - 3)
            p1 = QPoint(int(s.x() + (fx + fw) * s.width()) + 5, int(s.y() + (fy + fh) * s.height()) + 3)
            if not any(_overlap(QRect(p0, p1), r) > 0.5 for r in skip):
                anns.append(Ann("blur", self.color, 6, [p0, p1], auto=True))
        if ann_sig(anns) != ann_sig(self.anns):
            self._push_undo()
            self.anns = anns
            if not any(a is self.sel_ann for a in anns):
                self.sel_ann = None
        self._sync_hide_btn()
        if again:
            self.auto_blur()
            return
        forced, self._forced = self._forced, False
        n = sum(a.auto for a in self.anns)
        if n and (forced or n != before):
            self._say(f"Скрыто: {n}")
        elif forced and not n and not job.failed:
            self._say("Данных для скрытия не найдено")

    def _finish_scan(self):
        """Перед любой отдачей снимка: проверка текущей области должна закончиться, иначе данные уйдут открытыми."""
        if self._scan.isActive() or self.drag:
            self.auto_blur()
        if self._job is None:
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            while self._job is not None:  # второй круг, если рамку успели изменить
                self._job.wait()
                self._apply_scan()
        finally:
            QApplication.restoreOverrideCursor()

    def _done_msg(self, text):
        return text + "\nданные не проверены" if self.scan_failed else text

    def print_(self):
        """Печать через системный диалог macOS: подгоняется под страницу с сохранением пропорций."""
        self._commit_text()
        img = self.render_final()
        from PyQt6.QtPrintSupport import QPrintDialog, QPrinter
        self.window().hide()
        self._hide_panels()
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        if QPrintDialog(printer).exec():
            p = QPainter(printer)
            page = p.viewport()
            size = img.size().scaled(page.size(), Qt.AspectRatioMode.KeepAspectRatio)
            p.setViewport(page.x(), page.y(), size.width(), size.height())
            p.setWindow(img.rect())
            p.drawImage(0, 0, img)
            p.end()
            self.result.emit(self._done_msg("Отправлено на печать"), "")
            self.close()
        else:
            self.window().show()
            self._place_toolbar()
            self.activateWindow()

    def make_chart(self):
        """Строит график из таблицы на выделенном фрагменте (по кнопке, не автоматически)."""
        self._commit_text()
        s = self.sel
        crop = self.shot_img.copy(self._src(s))
        self.chart_requested.emit(crop)  # без пометок: цифры под размытием не распознать
        self.close()

    def scroll_shot(self):
        """Длинный снимок: рамка остаётся на экране, а страницу под ней прокручивает пользователь."""
        self.scroll_requested.emit(QRect(self.mapToGlobal(self.sel.topLeft()), self.sel.size()))
        self.close()

    def share(self):
        """Системное меню «Поделиться» (сообщения, почта, AirDrop...) для готового снимка."""
        self._commit_text()
        self.share_requested.emit(save_history(self.render_final()))
        self.close()

    def pin(self):
        """Закрепляет выделение плавающим окном поверх всего на экране."""
        self._commit_text()
        img = self.render_final()
        size = QSize(round(img.width() / self.dpr), round(img.height() / self.dpr))
        top_left = self.mapToGlobal(self.sel.topLeft()) - QPoint((size.width() - self.sel.width()) // 2,
                                                                  (size.height() - self.sel.height()) // 2)
        room = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        if size.width() > room.width() or size.height() > room.height():  # длинный снимок уменьшаем до экрана
            size = size.scaled(room.size() * 0.92, Qt.AspectRatioMode.KeepAspectRatio)
            top_left = room.center() - QPoint(size.width() // 2, size.height() // 2)
        self.pinned.emit(img, QRect(top_left, size), img.width() / max(1, size.width()))
        self.result.emit(self._done_msg("Закреплено на экране"), "")
        self.close()

    def render_final(self) -> QImage:
        """Изображение для копирования, сохранения, печати и закрепления: с фоном, если он выбран."""
        self._finish_scan()
        img = self.render_image()
        if self.title_text:
            img = with_title(img, self.title_text, self.dpr)
        return beautify(img, prefs.backdrop, self.dpr) if prefs.backdrop in BACKDROPS else img

    def render_image(self) -> QImage:
        s, d = self.sel, self.dpr
        img = self.shot_img.copy(self._src(s))
        img = img.convertToFormat(QImage.Format.Format_ARGB32)
        img.setDevicePixelRatio(1.0)
        p = QPainter(img)
        p.scale(d, d)
        p.translate(-s.x(), -s.y())
        draw_anns(p, self.anns, self.shot_img, d, s)
        p.end()
        return img

    def copy(self):
        self._commit_text()
        img = self.render_final()
        path = save_history(img)
        QGuiApplication.clipboard().setImage(img)
        self.result.emit(self._done_msg("Скопировано"), path)
        self.close()

    def _save_quick(self):
        """Сохранение без вопросов в папку из настроек (режим «после снимка: сохранять»)."""
        img = self.render_final()
        fmt = prefs.fmt
        _label, ext, _ = FORMATS[fmt]
        path = str(Path(prefs.quick_dir) / f"shot_{datetime.now():%Y%m%d_%H%M%S}.{ext}")
        self._finish_save(make_dir(prefs.quick_dir) and write_image(img, path, fmt, prefs.quality), path, fmt)

    def _finish_save(self, ok, path, fmt):
        """Сохранено: закрываемся. Не вышло: снимок остаётся в редакторе, чтобы его не потерять."""
        if ok:
            self.result.emit(self._done_msg(f"Сохранено · {FORMATS[fmt][0]}"), path if fmt not in ("pdf", "heic") else "")
            self.close()
            return
        log.warning("не удалось сохранить снимок в %s", Path(path).parent)
        self.notice = f"Не удалось сохранить в «{Path(path).parent.name}». Выберите другую папку или скопируйте снимок"
        self.window().show()
        self._place_toolbar()
        self.activateWindow()
        self.update()

    def ocr(self):
        self._commit_text()
        self._finish_scan()
        text, codes = read_image(self.render_image())
        if text is None and not codes:
            self.result.emit("Не удалось распознать текст", "")
        elif text or codes:
            msg, path = deliver_text(text, codes)
            self.result.emit(msg, path)
            self.text_ready.emit(text or "", codes)
        else:
            self.result.emit("Текст не найден", "")
        self.close()

    def save(self):
        self._commit_text()
        img = self.render_final()
        fmt = prefs.fmt
        label, ext, _ = FORMATS[fmt]
        name = f"shot_{datetime.now():%Y%m%d_%H%M%S}.{ext}"
        ready = make_dir(prefs.quick_dir)
        path = str((Path(prefs.quick_dir) if ready else Path.home() / "Pictures") / name)
        if prefs.ask or not ready:  # папка из настроек недоступна (отключён диск): спрашиваем, куда сохранить
            self.window().hide()
            self._hide_panels()
            filters = ";;".join(f"{l} (*.{e})" for l, e, _ in FORMATS.values())
            path, chosen = QFileDialog.getSaveFileName(None, "Сохранить скриншот", path, filters,
                                                       f"{label} (*.{ext})")
            if not path:
                self.window().show()
                self._place_toolbar()
                self.activateWindow()
                return
            suffix = Path(path).suffix.lower().lstrip(".")
            alias = {"jpeg": "jpg", "tif": "tiff"}.get(suffix, suffix)
            fmt = next((k for k, (_, e, _) in FORMATS.items() if e == alias), None)
            if fmt is None:  # расширение не набрано: берём из выбранного фильтра
                fmt = next(k for k, (l, _, _) in FORMATS.items() if chosen.startswith(l))
                path += "." + FORMATS[fmt][1]
        self._finish_save(write_image(img, path, fmt, prefs.quality), path, fmt)

    def closeEvent(self, e):
        self.toolbar.close()
        self.rail.close()
        self.done.emit()
        super().closeEvent(e)


class EditorHost(QWidget):
    """Готовая картинка в редакторе: затемнённый экран, на нём картинка. Большая уменьшается, длинная прокручивается."""
    MAX_SIDE = 30_000  # длиннее Qt не рисует

    def __init__(self, img: QImage, screen):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        full, free = screen.geometry(), screen.availableGeometry()
        self.setGeometry(full)
        if max(img.width(), img.height()) > self.MAX_SIDE:
            img = img.scaled(self.MAX_SIDE, self.MAX_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        # вокруг картинки место для боковой панели слева и нижней под ней
        room = QRect(free.topLeft() - full.topLeft(), free.size()).adjusted(100, 14, -100, -74)
        d = max(screen.devicePixelRatio(), img.width() / room.width())
        tall = img.height() / room.height()
        if d < tall <= d * 1.6:  # немного не влезла по высоте: уменьшаем, иначе прокрутка
            d = tall
        size = QSize(max(1, math.ceil(img.width() / d - 0.01)), max(1, math.ceil(img.height() / d - 0.01)))
        shot = QPixmap.fromImage(img)
        shot.setDevicePixelRatio(d)
        ov = self.overlay = Overlay(shot, QRect(QPoint(0, 0), size))
        ov.setWindowFlags(Qt.WindowType.Widget)
        ov.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.scroll = QScrollArea(self)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet(
            "QScrollArea{background:transparent;}"
            "QScrollBar:vertical{background:transparent;width:12px;margin:0;}"
            "QScrollBar::handle:vertical{background:rgba(255,255,255,0.45);border-radius:4px;min-height:36px;margin:2px;}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0;}"
            "QScrollBar::add-page,QScrollBar::sub-page{background:transparent;}")
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setWidget(ov)
        long = size.height() > room.height()
        if not long:
            self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        view = QSize(size.width() + (12 if long else 0), min(size.height(), room.height()))
        self.scroll.setGeometry(QRect(room.center() - QPoint(view.width() // 2, view.height() // 2), view))
        ov.host = self
        ov.sel = ov.rect()
        ov.done.connect(self.close)
        self.scroll.verticalScrollBar().valueChanged.connect(self._scrolled)

    def _scrolled(self, *_):
        ov = self.overlay
        ov.update()
        if ov.toolbar.isVisible():
            ov._place_toolbar()

    def start(self):
        """Окно показано: ставим панели и, если так настроено, ищем конфиденциальное."""
        self.overlay.setFocus()
        self.overlay._place_toolbar()
        self.overlay._scan.start(30)

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), QColor(0, 0, 0, 165))


class Stitcher:
    """Склейка длинного снимка из кадров одной и той же области, под которой прокручивают страницу.

    Кадр сводится к строкам по 64 серых точки в четырёх полосах. Одинаковые строки двух кадров голосуют за сдвиг,
    поэтому анимация, боковое меню и закреплённая шапка не мешают: они голосуют за ноль или не голосуют вовсе."""
    COLS, BANDS = 64, 4
    MAX_H, MAX_PX = EditorHost.MAX_SIDE, 60_000_000

    def __init__(self, scrollbar=20):
        self.scrollbar = scrollbar  # справа полоса прокрутки: она едет сама по себе, в сравнении не участвует
        self.canvas = None
        self.prev, self.pos, self.end, self.full = None, 0, 0, False
        self.heads = collections.Counter()  # какой высоты шапка получалась в прошлых кадрах

    def _rows(self, img):
        """По полосам: список строк, строка: 16 байт яркости."""
        g = img.scaled(self.COLS, img.height(), Qt.AspectRatioMode.IgnoreAspectRatio,
                       Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_Grayscale8)
        bits = g.constBits()
        bits.setsize(g.sizeInBytes())
        raw, step, w = bytes(bits), g.bytesPerLine(), self.COLS // self.BANDS
        last = self.COLS - min(w - 4, math.ceil(self.COLS * self.scrollbar / max(1, img.width())))
        return [[raw[y * step + x:y * step + min(x + w, last)] for y in range(g.height())]
                for x in range(0, self.COLS, w)]

    @staticmethod
    def _close(a, b):
        return a == b or max(abs(x - y) for x, y in zip(a, b)) <= 4

    @staticmethod
    def _votes(prev, new):
        """Точное совпадение строк, которые в каждом кадре встречаются один раз."""
        votes, fixed = collections.Counter(), 0
        for p, q in zip(prev, new):
            cp, cq = collections.Counter(p), collections.Counter(q)
            where = {r: i for i, r in enumerate(p) if cp[r] == 1}
            for i, r in enumerate(q):
                if cq[r] == 1 and r in where:
                    if where[r] == i:
                        fixed += 1
                    else:
                        votes[where[r] - i] += 1
        return votes, fixed

    def _soft_votes(self, prev, new):
        """Запасной путь: при дробной прокрутке сглаживание букв чуть меняется, точных совпадений нет."""
        votes, asked = collections.Counter(), 0
        for p, q in zip(prev, new):
            by_mean = collections.defaultdict(list)
            for i, r in enumerate(p):
                if max(r) - min(r) > 24:
                    by_mean[sum(r) // len(r)].append(i)
            rows = [i for i, r in enumerate(q) if max(r) - min(r) > 24]
            for i in rows[::max(1, len(rows) // 60)]:
                m, asked = sum(q[i]) // len(q[i]), asked + 1
                hits = [j for k in range(m - 2, m + 3) for j in by_mean.get(k, ()) if self._close(p[j], q[i])]
                if len(hits) <= 6:  # строка, похожая на всё подряд, ничего не доказывает
                    votes.update(j - i for j in hits)
        return votes, asked

    def _shift(self, prev, new):
        """Сдвиг содержимого между кадрами: 0, если кадр не изменился, None, если общего места не нашлось."""
        if prev == new:
            return 0
        votes, fixed = self._votes(prev, new)
        if votes:
            dy, n = votes.most_common(1)[0]
            if n >= 8 and n >= 0.3 * sum(votes.values()):
                return dy
        if fixed >= 8 and fixed > 4 * sum(votes.values()):
            return 0
        votes, asked = self._soft_votes(prev, new)
        still = votes.pop(0, 0)
        if votes:
            dy, n = votes.most_common(1)[0]
            rival = max((v for d, v in votes.items() if abs(d - dy) > 3), default=0)
            if n >= max(10, 0.3 * asked) and n > 2 * rival and n > still:
                return dy
        return 0 if still >= max(10, 0.5 * asked) else None

    def _header(self, prev, new, dy):
        """Сколько строк сверху не прокрутилось (закреплённая шапка). Лишнего лучше прихватить: эти строки страницы
        уже есть в снимке из прошлых кадров, а вот кусок шапки посреди снимка был бы заметен."""
        n, head = len(new[0]), None
        for p, q in zip(prev, new):
            run = []
            for i in range(max(0, -dy), min(n, n - dy)):
                if max(q[i]) - min(q[i]) <= 24:
                    continue  # пустая строка ничего не доказывает
                run.append((i, self._close(q[i], p[i + dy]) and not self._close(q[i], p[i])))
                if len(run) > 12:
                    run.pop(0)
                if len(run) == 12 and run[0][1] and sum(ok for _i, ok in run) >= 9:
                    head = run[0][0] if head is None else min(head, run[0][0])
                    break
        if head is not None:
            self.heads[head] += 1
        # сквозь полупрозрачную шапку видна прокрутка, и отдельный кадр может её не заметить: сверяемся с обычной высотой
        usual, times = self.heads.most_common(1)[0] if self.heads else (0, 0)
        return min(max(head or 0, usual if times > 2 or head is None else 0), max(0, n - abs(dy)))

    def add(self, img) -> str:
        """Новый кадр: "new" дополнил снимок, "same" ничего нового, "lost" не совпал с прошлым, "full" предел длины."""
        img = img.convertToFormat(QImage.Format.Format_RGB32)
        img.setDevicePixelRatio(1.0)
        rows = self._rows(img)
        if self.canvas is None:
            self.canvas, self.prev, self.end = img.copy(), rows, img.height()
            return "new"
        if img.width() != self.canvas.width() or len(rows[0]) != len(self.prev[0]):
            return "lost"
        dy = self._shift(self.prev, rows)
        if dy is None:
            return "lost"
        if dy == 0:
            return "same"
        head = self._header(self.prev, rows, dy)
        self.prev, self.pos = rows, self.pos + dy
        end = self.pos + img.height()
        if end <= self.end:
            return "same"  # вернулись назад: это место уже снято
        limit = min(self.MAX_H, self.MAX_PX // img.width())
        if end > limit:
            self.full = True
            return "full"
        if end > self.canvas.height():
            grown = QImage(img.width(), min(limit, max(end, self.canvas.height() * 2)), QImage.Format.Format_RGB32)
            p = QPainter(grown)
            p.drawImage(0, 0, self.canvas, 0, 0, img.width(), self.end)
            p.end()
            self.canvas = grown
        p = QPainter(self.canvas)  # кадр целиком, кроме шапки: он закрывает и нижнюю панель прошлого кадра
        p.drawImage(0, self.pos + head, img, 0, head, img.width(), img.height() - head)
        p.end()
        self.end = end
        return "new"

    def result(self):
        return self.canvas.copy(0, 0, self.canvas.width(), self.end)


class ScrollFrame(QWidget):
    """Рамка вокруг снимаемой области. Мышь её не замечает: прокрутка попадает в страницу под ней."""

    def __init__(self, rect):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.WindowTransparentForInput)
        for attr in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                     Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow, Qt.WidgetAttribute.WA_DeleteOnClose):
            self.setAttribute(attr)
        self.setGeometry(rect.adjusted(-4, -4, 4, 4))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(QPen(QColor(BRAND_B), 2))
        p.drawRect(QRectF(self.rect()).adjusted(1, 1, -1, -1))


class ScrollPanel(Toolbar):
    """Подсказка и кнопки рядом с рамкой."""

    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 7, 10, 7)
        lay.setSpacing(8)
        self.label = Muted("", 13)
        self.label.setMinimumWidth(330)
        self.done_btn = Btn("check", "Готово", "Закончить и открыть снимок в редакторе", True, 36)
        self.stop_btn = Btn("close", tip="Отменить", size=34)
        for w in (self.label, self.done_btn, self.stop_btn):
            lay.addWidget(w)
        self.say("Прокручивайте страницу вниз, не спеша")

    def say(self, text):
        if self.label.text() != text:
            self.label.setText(text)


class ScrollCapture(QObject):
    """Длинный снимок: пока пользователь прокручивает страницу, снимает область под рамкой и склеивает кадры."""
    finished = pyqtSignal(QImage)  # пустая картинка: отменили

    def __init__(self, screen, rect, grab=None):
        super().__init__()
        self.screen, area = screen, screen.availableGeometry()
        self.panel = ScrollPanel()
        self.panel.adjustSize()
        w, h = self.panel.width(), self.panel.height()
        rect = rect.intersected(screen.geometry())
        x = max(area.left() + 8, min(rect.center().x() - w // 2, area.right() - w - 8))
        if rect.bottom() + 12 + h <= area.bottom():
            y = rect.bottom() + 12
        elif rect.top() - 12 - h >= area.top():
            y = rect.top() - 12 - h
        else:  # рамка почти во весь экран: укорачиваем снизу, иначе панель попала бы в снимок
            y = area.bottom() - h - 6
            rect.setBottom(y - 10)
        self.rect = rect
        self.panel.move(x, y)
        self.frame = ScrollFrame(rect)
        self.stitch = Stitcher(round(20 * screen.devicePixelRatio()))
        self._grab = grab or self._grab_screen
        self._over = False
        self.panel.done_btn.clicked.connect(self.finish)
        self.panel.stop_btn.clicked.connect(self.cancel)
        self.timer = QTimer(self, interval=70)
        self.timer.timeout.connect(self.tick)

    def _grab_screen(self):
        r = self.rect.translated(-self.screen.geometry().topLeft())
        return self.screen.grabWindow(0, r.x(), r.y(), r.width(), r.height()).toImage()

    def start(self):
        for w in (self.frame, self.panel):
            w.show()
            mac_prepare_window(w, w.geometry(), level=1002)
        self.timer.start()

    def tick(self):
        img = self._grab()
        if img.isNull():
            self.panel.say("Не удалось снять экран")
            return
        state = self.stitch.add(img)
        if state == "full":
            self.finish()
        elif state == "lost":
            self.panel.say("Слишком быстро: прокрутите немного назад")
        elif self.stitch.end > img.height():
            self.panel.say(f"Снято {self.stitch.end} px. Прокручивайте дальше")

    def finish(self):
        if self._over:
            return
        if not self.stitch.full:
            self.tick()  # последнее положение страницы
            if self._over:
                return
        self._close(self.stitch.result() if self.stitch.canvas is not None else QImage())

    def cancel(self):
        if not self._over:
            self._close(QImage())

    def _close(self, img):
        self._over = True
        self.timer.stop()
        self.frame.close()
        self.panel.close()
        self.finished.emit(img)


def load_image(path) -> QImage:
    """Картинка из файла с учётом поворота камеры."""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    return reader.read()


IMAGE_FILES = "Изображения (*.png *.jpg *.jpeg *.heic *.tif *.tiff *.bmp *.webp)"


def clipboard_image() -> QImage:
    """Картинка из буфера. Скопированный в Finder файл открываем сам: вместо него в буфере лежит только значок."""
    mime = QGuiApplication.clipboard().mimeData()
    for url in mime.urls() if mime is not None else []:
        img = load_image(url.toLocalFile()) if url.isLocalFile() else QImage()
        if not img.isNull():
            return img
    return QGuiApplication.clipboard().image()


def make_icon():
    """Монохромная иконка: на macOS это template-маска, сама подстраивается под тёмный/светлый меню-бар."""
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


def mac_prepare_window(widget, geo: QRect, level=1000, activate=False, shadow=False):
    """macOS: окно поверх меню-бара и выреза (notch), на всех Spaces и над полноэкранными приложениями."""
    if not is_cocoa():
        return
    try:
        import objc
        from AppKit import NSApplication, NSScreen
        win = objc.objc_object(c_void_p=int(widget.winId())).window()
        win.setLevel_(level)  # выше меню-бара
        win.setHidesOnDeactivate_(False)
        if activate:  # приложение без значка в Dock иначе не получает клавиатуру
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        win.setCollectionBehavior_((1 << 0) | (1 << 3) | (1 << 8))  # all spaces | stationary | fullscreen aux
        win.setHasShadow_(shadow)
        top = NSScreen.screens()[0].frame().size.height
        win.setFrame_display_(((geo.x(), top - geo.y() - geo.height()), (geo.width(), geo.height())), True)
    except Exception as ex:
        print(f"macOS-настройка окна не удалась: {ex}")


def mac_glass(widget, material=13, radius=14, titled=False):
    """Кладёт NSVisualEffectView (настоящее размытие macOS) под Qt-содержимое окна."""
    if not is_cocoa():
        return None
    try:
        import objc
        from AppKit import NSColor, NSVisualEffectView
        view = objc.objc_object(c_void_p=int(widget.winId()))
        win, frame = view.window(), view.superview()
        if titled:  # контент под прозрачным заголовком, как у системных настроек
            win.setTitlebarAppearsTransparent_(True)
            win.setStyleMask_(win.styleMask() | (1 << 15))
        else:
            win.setOpaque_(False)
            win.setBackgroundColor_(NSColor.clearColor())
            win.setHasShadow_(True)
        vev = NSVisualEffectView.alloc().initWithFrame_(frame.bounds())
        vev.setAutoresizingMask_(18)  # растягивается по ширине и высоте
        vev.setMaterial_(material)
        vev.setBlendingMode_(0)  # размывать то, что за окном
        vev.setState_(1)  # всегда активное стекло
        if radius:
            vev.setWantsLayer_(True)
            vev.layer().setCornerRadius_(radius)
            vev.layer().setMasksToBounds_(True)
        frame.addSubview_positioned_relativeTo_(vev, -1, view)
        win.invalidateShadow()
        return vev
    except Exception as ex:
        print(f"Стекло недоступно: {ex}")
        return None


def mac_set_appearance(widget):
    if not is_cocoa():
        return
    try:
        import objc
        from AppKit import NSAppearance
        win = objc.objc_object(c_void_p=int(widget.winId())).window()
        win.setAppearance_(None)  # без принудительной темы: окно следует за системой
    except Exception:
        pass


def mac_set_frame(widget, geo: QRect):
    """Ставит NSWindow ровно в geo (координаты Qt), в обход смещения под меню-бар."""
    if not is_cocoa():
        return
    try:
        import objc
        from AppKit import NSScreen
        win = objc.objc_object(c_void_p=int(widget.winId())).window()
        top = NSScreen.screens()[0].frame().size.height
        win.setFrame_display_(((geo.x(), top - geo.y() - geo.height()), (geo.width(), geo.height())), True)
    except Exception as ex:
        log.warning("не удалось поставить окно: %s", ex)


def mac_frame(widget):
    """Где окно стоит на самом деле, в координатах Qt; None, если узнать не у кого."""
    if not is_cocoa():
        return None
    try:
        import objc
        from AppKit import NSScreen
        f = objc.objc_object(c_void_p=int(widget.winId())).window().frame()
        top = NSScreen.screens()[0].frame().size.height
        return QRect(int(f.origin.x), int(top - f.origin.y - f.size.height), int(f.size.width), int(f.size.height))
    except Exception:
        return None


def mac_has_screen_access():
    if not is_cocoa():
        return True
    try:
        import ctypes
        lib = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        lib.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(lib.CGPreflightScreenCaptureAccess())
    except Exception:
        return True


def mac_request_screen_access():
    """Показывает системный запрос «Запись экрана» при первом запуске."""
    if not is_cocoa():
        return
    try:
        import ctypes
        lib = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        if not lib.CGPreflightScreenCaptureAccess():
            lib.CGRequestScreenCaptureAccess()
    except Exception:
        pass


def _prune_history():
    for old in recent_history(10_000)[HISTORY_KEEP:]:
        Path(old).unlink(missing_ok=True)
    clean_index()


def save_history(img: QImage) -> str:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    path = HISTORY_DIR / f"shot_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
    img.save(str(path))
    _prune_history()
    return str(path)


def save_text_history(text: str) -> str:
    """Распознанный текст тоже попадает в историю, чтобы его можно было найти и скопировать снова."""
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    path = HISTORY_DIR / f"ocr_{datetime.now():%Y%m%d_%H%M%S_%f}.txt"
    path.write_text(text, encoding="utf-8")
    _prune_history()
    return str(path)


def recent_history(n):
    """Последние снимки и распознанные тексты, новые первыми."""
    if not HISTORY_DIR.exists():
        return []
    files = [f for pat in ("shot_*.png", "ocr_*.txt") for f in HISTORY_DIR.glob(pat)]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return [str(f) for f in files[:n]]


def load_index():
    """Распознанный текст по снимкам: {имя файла: текст}. Нужен для поиска в библиотеке."""
    try:
        return json.loads((HISTORY_DIR / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def trash(path) -> bool:
    """Удаление по команде пользователя: в Корзину, чтобы можно было вернуть."""
    if not Path(path).exists():
        return True
    ok = QFile.moveToTrash(str(path))
    ok = ok[0] if isinstance(ok, tuple) else ok
    if not ok:
        log.warning("не удалось переместить в Корзину: %s", path)
    return ok


def clear_history():
    """Вся история одной папкой в Корзину: так её легко вернуть. Сколько записей убрано; None, если не вышло."""
    files = recent_history(1_000_000)
    if not files:
        return 0
    box, moved = SAVE_DIR / f"Shotter, история {datetime.now():%Y-%m-%d %H.%M.%S}", []
    try:
        box.mkdir()
        for f in files:
            Path(f).rename(box / Path(f).name)
            moved.append(f)
        ok = trash(box)
    except OSError as ex:
        log.warning("история не очищена: %s", ex)
        ok = False
    if not ok:  # всё или ничего: возвращаем на место
        try:
            for f in moved:
                (box / Path(f).name).rename(f)
            box.rmdir()
        except OSError as ex:
            log.error("часть истории осталась в %s: %s", box, ex)
        return None
    clean_index()  # вместе со снимками уходит и распознанный с них текст
    return len(moved)


def clean_index():
    """Текст удалённых снимков на диске не остаётся."""
    index = load_index()
    if any(not (HISTORY_DIR / name).exists() for name in index):
        save_index(index)


def save_index(index):
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    for name in [n for n in index if not (HISTORY_DIR / n).exists()]:
        del index[name]
    tmp = HISTORY_DIR / "index.json.tmp"
    tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    tmp.replace(HISTORY_DIR / "index.json")


def read_text_file(path, limit=100_000):
    try:
        return Path(path).read_text(encoding="utf-8")[:limit]
    except OSError:
        return ""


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


DATE_LIKE = re.compile(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{4}-\d{1,2}-\d{1,2}")
IPV4 = re.compile(r"(?:\d{1,3}\.){3}\d{1,3}")
TLDS = {"com", "net", "org", "ru", "su", "рф", "io", "dev", "app", "cloud", "local", "internal", "corp", "lan",
        "ua", "by", "kz", "de", "uk", "fr", "es", "it", "nl", "pl", "cz", "ch", "eu", "us", "info", "biz",
        "online", "site", "tech", "xyz", "me", "co", "ai", "cc", "tv", "gov", "edu", "ru.net", "cn", "jp"}


def _phone_ok(text, m):
    t = m.group()
    digits = re.sub(r"\D", "", t)
    if not 10 <= len(digits) <= 15 or DATE_LIKE.search(t) or IPV4.fullmatch(t.strip()):
        return False  # дата, время и IP-адрес телефоном не считаются
    if t.isdigit() and len(digits) >= 13:
        return False  # длинный номер заказа или отметка времени
    if re.fullmatch(r"\d{1,3}(?:\s\d{3})+", t):
        return False  # сумма с разрядами: «1 234 567 890»
    return text[m.end():m.end() + 1] != ":"  # «21.10.2026 15:30» — это время, а не номер


def _card_ok(text, m):
    """Сплошной номер должен сойтись по контрольной сумме. Записанный группами закрываем в любом случае:
    распознавание могло ошибиться в цифре, а пропустить настоящую карту хуже, чем скрыть лишнее."""
    t = m.group().strip()
    if re.fullmatch(r"\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}|\d{4}[ -]\d{6}[ -]\d{5}", t):
        return True
    nums = [int(ch) for ch in reversed(re.sub(r"\D", "", t))]
    total = sum(nums[::2]) + sum(sum(divmod(n * 2, 10)) for n in nums[1::2])
    return total > 0 and total % 10 == 0


def _ip_ok(text, m):
    return all(int(o) <= 255 for o in m.group().split("."))


def _domain_ok(text, m):
    labels = m.group().lower().split(".")
    return len(labels) >= 2 and labels[-1] in TLDS and not all(x.isdigit() for x in labels)


# первое слово названий вида «слово-цифра», которые точно не имена хостов: модели, устройства, стандарты
NOT_HOSTS = {"claude", "gpt", "chatgpt", "gemini", "gemma", "llama", "mistral", "qwen", "deepseek", "grok", "opus",
             "sonnet", "haiku", "iphone", "ipad", "macbook", "airpods", "galaxy", "pixel", "python", "windows", "utf",
             "iso", "sha", "rfc", "cve", "covid", "rtx", "gtx", "usb", "hdmi"}


def _host_ok(text, m):
    t = m.group().lower()
    if t.split("-")[0] in NOT_HOSTS or re.fullmatch(r"(?:us|eu|ap|sa|ca|me|af|ru)-[a-z]+-\d[a-z]?", t):
        return False
    return len(t) >= 8 and any(ch.isdigit() for ch in t) and any(ch.isalpha() for ch in t)


def _aws_ok(text, m):
    t = m.group()  # путь к файлу такой же длины ключом не считается
    return (any(c.isdigit() for c in t) and any(c.isupper() for c in t) and any(c.islower() for c in t)
            and t.count("/") <= 3 and not t.startswith("/"))


# (тип, шаблон, чем склеивать перенесённые строки, проверка). Пустая склейка для почты и ключей: перенос режет их
# посреди слова. Порядок важен: более широкие находки (почта, домен) идут раньше узких (хост внутри домена).
SENSITIVE = [
    ("email", re.compile(r"[\w.+-]+\s?@\s?[\w-]+\.[\w.-]+"), ("",), None),  # OCR иногда вставляет пробел у @
    ("phone", re.compile(r"\+?\d[\d\s().-]{8,}\d"), (" ",), _phone_ok),
    ("card", re.compile(r"\b(?:\d[ -]?){13,19}\b"), ("", " "), _card_ok),
    ("token", re.compile(r"\b(?:(?:sk|pk)-[\w-]{16,}|gh[po]_\w{20,}|xox[bap]-[\w-]{10,}|AKIA[0-9A-Z]{16}|eyJ[\w-]{10,})"),
     ("",), None),
    ("token", re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"), ("",), None),
    # ключ AWS: 40 знаков, внутри бывают «/» и «+»
    ("token", re.compile(r"(?<![A-Za-z0-9/+=])[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])"), ("",), _aws_ok),
    # значение бывает в кавычках ("password": "..."), а имя с хвостом (AWS_SECRET_ACCESS_KEY=...)
    ("secret", re.compile(r"(?i)(?:pass(?:word)?|пароль|token|токен|secret|api[_ -]?key|ключ)(?:[_-](?:access|key|id))*"
                          r"[\"'“”«»]?\s*[:=]\s*[\"'“”«»]?((?<=\")[^\"]+|(?<=')[^']+|\S+)"),
     (" ",), None),
    ("ip", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), (" ",), _ip_ok),
    ("domain", re.compile(r"(?i)\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-zа-я]{2,}\b"), ("",), _domain_ok),
    ("host", re.compile(r"(?i)\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b"), ("",), _host_ok),
]


def _line_boxes(lines):
    """Для строк Vision: (текст, объект строки, рамка в долях картинки с началом слева сверху)."""
    out = []
    for c, top, k in lines:
        text = c.string()
        obs = c.boundingBoxForRange_error_((0, len(text)), None)[0]
        if obs is None or not text.strip():
            continue
        b = obs.boundingBox()
        out.append({"text": text, "obj": c, "x": b.origin.x, "w": b.size.width,
                    "t": top + k * (1 - b.origin.y - b.size.height), "h": k * b.size.height, "top": top, "k": k})
    return out


def _paragraphs(items):
    """Склеивает идущие друг под другом строки в абзацы: перенос и столбик считаются одним текстом."""
    paras = []
    for it in items:  # строки уже идут сверху вниз
        best, best_gap = None, None
        for para in paras:
            last = para[-1]
            gap = it["t"] - (last["t"] + last["h"])
            overlap = min(it["x"] + it["w"], last["x"] + last["w"]) - max(it["x"], last["x"])
            if -0.5 * last["h"] <= gap <= 0.9 * max(last["h"], it["h"]) and overlap > 0:
                if best is None or gap < best_gap:
                    best, best_gap = para, gap
        if best is not None:
            best.append(it)
        else:
            paras.append([it])
    return paras


def find_sensitive(img: QImage, enabled=None):
    """Прямоугольники (x, y, w, h в долях картинки, начало слева сверху) с конфиденциальным текстом.
    Находит и то, что перенесено на несколько строк или записано в столбик. Если проверка сорвалась: ScanError."""
    boxes = []
    enabled = prefs.blur_kinds() if enabled is None else enabled
    if not enabled:
        return boxes

    def add(box):
        x, y, w, h = box
        inner = []
        for old in boxes:  # не дублируем уже закрытое; более широкая находка заменяет узкую внутри неё
            bx, by, bw, bh = old
            ix = min(x + w, bx + bw) - max(x, bx)
            iy = min(y + h, by + bh) - max(y, by)
            if ix > 0 and iy > 0 and ix * iy > 0.6 * min(w * h, bw * bh):
                if w * h <= bw * bh:
                    return
                inner.append(old)
        for old in inner:
            boxes.remove(old)
        boxes.append(box)

    try:
        cg = _cg_image(img)
        for para in _paragraphs(_line_boxes(_read_lines(cg))):
            for kind, rx, joins, ok in SENSITIVE:
                if kind not in enabled:
                    continue
                for joiner in joins if len(para) > 1 else joins[:1]:
                    right = max(it["x"] + it["w"] for it in para)
                    text, spans, prev = "", [], None
                    for it in para:
                        if text:
                            # без пробела склеиваем только реально перенесённое: строка дошла до правого края абзаца
                            wrapped = prev["x"] + prev["w"] >= right - 0.05
                            text += joiner if wrapped else " "
                        spans.append((len(text), len(text) + len(it["text"]), it))
                        text += it["text"]
                        prev = it
                    for m in rx.finditer(text):
                        if ok and not ok(text, m):
                            continue
                        g = 1 if rx.groups else 0
                        ms, me = m.start(g), m.end(g)
                        for s0, s1, it in spans:  # каждая часть находки закрывается на своей строке
                            a, b = max(ms, s0), min(me, s1)
                            if b <= a:
                                continue
                            obs = it["obj"].boundingBoxForRange_error_((a - s0, b - a), None)[0]
                            if obs is None:
                                continue
                            bb = obs.boundingBox()
                            add((bb.origin.x, it["top"] + it["k"] * (1 - bb.origin.y - bb.size.height),
                                 bb.size.width, it["k"] * bb.size.height))
        if "face" in enabled:
            for x, y, w, h in find_faces(cg):  # рамка чуть шире лица: волосы и подбородок тоже закрываются
                add((max(0.0, x - w * 0.12), max(0.0, y - h * 0.15), min(1.0, w * 1.24), min(1.0, h * 1.3)))
    except Exception as ex:
        log.exception("поиск конфиденциального не сработал")
        raise ScanError(boxes) from ex
    return boxes


def hide_boxes(img: QImage, boxes) -> QImage:
    """Закрывает найденные рамки (в долях картинки) на готовом снимке, как в редакторе."""
    d, out = img.devicePixelRatio(), img.convertToFormat(QImage.Format.Format_ARGB32)
    out.setDevicePixelRatio(1.0)
    base = QImage(out)
    w, h = out.width() / d, out.height() / d
    p = QPainter(out)
    p.scale(d, d)
    for x, y, bw, bh in boxes:
        pts = [QPoint(int(x * w) - 5, int(y * h) - 3), QPoint(int((x + bw) * w) + 5, int((y + bh) * h) + 3)]
        draw_ann(p, Ann("blur", QColor("black"), 6, pts), base, d)
    p.end()
    out.setDevicePixelRatio(d)
    return out


def ns_screens():
    """Экраны по данным macOS: [(место в координатах Qt, высота выреза, ширина выреза)], первый с меню-баром.
    Qt при подключении и отключении монитора узнаёт о новых координатах позже, поэтому место выреза берём не у него."""
    if not is_cocoa():
        return []
    try:
        from AppKit import NSScreen
        out, screens = [], NSScreen.screens()
        for ns in screens:
            f, top = ns.frame(), ns.safeAreaInsets().top
            y = screens[0].frame().size.height - f.origin.y - f.size.height  # у macOS ось вверх, у Qt вниз
            cut = f.size.width - ns.auxiliaryTopLeftArea().size.width - ns.auxiliaryTopRightArea().size.width if top > 0 else 0
            out.append((QRect(int(f.origin.x), int(y), int(f.size.width), int(f.size.height)), int(top), int(cut)))
        return out
    except Exception as ex:
        log.warning("список экранов недоступен: %s", ex)
        return []


def notch_place():
    """Где стоять панели: (место экрана, (есть вырез, ширина, высота)). Без выреза: тонкая полоска по центру."""
    screens = ns_screens()
    for geo, top, cut in screens:
        if top > 0:
            return geo, (True, cut, top)
    return screens[0][0] if screens else QGuiApplication.primaryScreen().geometry(), (False, 200, 6)


def set_login_item(on: bool):
    if not on:
        LAUNCH_PLIST.unlink(missing_ok=True)
        return
    args = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(Path(__file__).resolve())]
    LAUNCH_PLIST.parent.mkdir(parents=True, exist_ok=True)
    LAUNCH_PLIST.write_bytes(plistlib.dumps({"Label": "com.shotter.app", "ProgramArguments": args,
                                             "RunAtLoad": True}))


BTN_CSS = ("QToolButton{background:rgba(255,255,255,0.11);color:#f5f5f7;border:none;border-radius:9px;"
           "font-size:12px;font-weight:600;}"
           "QToolButton:hover{background:rgba(255,255,255,0.22);}"
           "QToolButton:pressed{background:rgba(255,255,255,0.30);}")
ACCENT_CSS = "QToolButton{background:#0a84ff;} QToolButton:hover{background:#3395ff;}"
LBL_CSS = "color:#a1a1a6;background:transparent;"  # 8.2:1 на чёрном


_LIVE = set()  # всплывающие окна без родителя: держим ссылку, пока открыты, иначе их удалит сборщик мусора


class MenuRow(QWidget):
    """Строка меню в стиле панели: иконка того же штриха, подсветка при наведении."""
    clicked = pyqtSignal()

    def __init__(self, kind, text, destructive=False):
        super().__init__()
        self.kind, self.text, self.destructive, self.hot = kind, text, destructive, False
        self.setFixedHeight(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        f = QFont()
        f.setPixelSize(13)
        f.setWeight(QFont.Weight.Medium)
        self.setFont(f)
        self.setMinimumWidth(QFontMetrics(f).horizontalAdvance(text) + 62)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        fg = QColor("#ff6961") if self.destructive else QColor("#f5f5f7")
        if self.hot:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 69, 58, 56) if self.destructive else QColor(255, 255, 255, 36))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        draw_icon(p, self.kind, QRectF(11, 6, 18, 18), fg)
        p.setPen(fg)
        p.setFont(self.font())
        p.drawText(QRectF(38, 0, self.width() - 46, self.height()), int(Qt.AlignmentFlag.AlignVCenter.value), self.text)

    def enterEvent(self, e):
        self.hot = True
        self.update()

    def leaveEvent(self, e):
        self.hot = False
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()


class MenuLine(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(9)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(QColor(255, 255, 255, 40))
        p.drawLine(10, 4, self.width() - 10, 4)


class PopupMenu(QWidget):
    """Контекстное меню в дизайне приложения. entries: (иконка, текст, действие[, опасное]) или None для линии."""
    closed = pyqtSignal()

    def __init__(self, entries):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(1)
        for e in entries:
            if e is None:
                lay.addWidget(MenuLine())
                continue
            kind, text, action, *rest = e
            row = MenuRow(kind, text, bool(rest and rest[0]))
            row.clicked.connect(lambda a=action: (self.close(), a()))
            lay.addWidget(row)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 13, 13)
        p.fillPath(path, QColor(26, 26, 28, 250))
        p.setPen(QPen(QColor(255, 255, 255, 46), 1))
        p.drawPath(path)

    def popup(self, pos):
        self.adjustSize()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        x = min(max(pos.x(), area.left() + 6), area.right() - self.width() - 6)
        y = min(max(pos.y(), area.top() + 6), area.bottom() - self.height() - 6)
        self.move(x, y)
        _LIVE.add(self)
        self.show()
        mac_prepare_window(self, self.geometry(), level=1003, shadow=True)  # выше панели выреза

    def closeEvent(self, e):
        _LIVE.discard(self)
        self.closed.emit()
        super().closeEvent(e)


class TitleInput(QWidget):
    """Маленькое окошко для заголовка снимка: Enter применяет, пустая строка убирает заголовок."""

    def __init__(self, text, callback):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.callback = callback
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 10, 12, 10)
        col.setSpacing(6)
        title = QLabel("Заголовок снимка")
        title.setStyleSheet("color:#a1a1a6;font-size:11px;font-weight:600;background:transparent;")
        col.addWidget(title)
        self.edit = QLineEdit(text)
        self.edit.setPlaceholderText("Например: Продажи за июнь")
        self.edit.setFixedSize(320, 34)
        self.edit.setStyleSheet(
            "QLineEdit{background:rgba(255,255,255,0.08);border:1px solid rgba(255,255,255,0.18);"
            "border-radius:8px;padding:0 10px;color:#f5f5f7;font-size:14px;selection-background-color:#0a5fd6;}"
            "QLineEdit:focus{border:1px solid #3d8bff;}")
        self.edit.returnPressed.connect(self._apply)
        col.addWidget(self.edit)
        hint = QLabel("Enter применяет, пустая строка убирает")
        hint.setStyleSheet("color:#8e8e93;font-size:11px;background:transparent;")
        col.addWidget(hint)

    def _apply(self):
        self.callback(self.edit.text())
        self.close()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 14, 14)
        p.fillPath(path, QColor(26, 26, 28, 250))
        p.setPen(QPen(QColor(255, 255, 255, 46), 1))
        p.drawPath(path)

    def popup(self, pos):
        self.adjustSize()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(min(max(pos.x(), area.left() + 6), area.right() - self.width() - 6),
                  min(max(pos.y(), area.top() + 6), area.bottom() - self.height() - 6))
        _LIVE.add(self)
        self.show()
        mac_prepare_window(self, self.geometry(), level=1003, shadow=True, activate=True)
        self.edit.setFocus()
        self.edit.selectAll()

    def closeEvent(self, e):
        _LIVE.discard(self)
        super().closeEvent(e)


class Chip(QWidget):
    """Образец фона: градиентный квадрат; у выбранного белое кольцо."""
    picked = pyqtSignal(str)

    def __init__(self, key):
        super().__init__()
        self.key = key
        self.setFixedSize(38, 38)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(BACKDROPS[key][0] if key else "Без фона")

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        if self.key:
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0, QColor(BACKDROPS[self.key][1]))
            g.setColorAt(1, QColor(BACKDROPS[self.key][2]))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 110), 1.4))
            p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, 9, 9)
        if not self.key:  # перечёркнутый квадрат: «без фона»
            p.drawLine(QPointF(r.left() + 6, r.bottom() - 6), QPointF(r.right() - 6, r.top() + 6))
        if prefs.backdrop == self.key:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("white"), 2))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 11, 11)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.picked.emit(self.key)


class BackdropPicker(QWidget):
    """Быстрый выбор фона под снимок: образцы в одну строку, как всплывающее меню приложения."""

    def __init__(self):
        super().__init__(None, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 10, 12, 12)
        col.setSpacing(8)
        title = QLabel("Фон снимка")
        title.setStyleSheet("color:#a1a1a6;font-size:11px;font-weight:600;background:transparent;")
        col.addWidget(title)
        row = QHBoxLayout()
        row.setSpacing(6)
        for key in ("",) + tuple(BACKDROPS):
            chip = Chip(key)
            chip.picked.connect(self._pick)
            row.addWidget(chip)
        col.addLayout(row)

    def _pick(self, key):
        prefs.backdrop = key
        self.close()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 14, 14)
        p.fillPath(path, QColor(26, 26, 28, 250))
        p.setPen(QPen(QColor(255, 255, 255, 46), 1))
        p.drawPath(path)

    def popup(self, pos):
        self.adjustSize()
        screen = QGuiApplication.screenAt(pos) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(min(max(pos.x(), area.left() + 6), area.right() - self.width() - 6),
                  min(max(pos.y(), area.top() + 6), area.bottom() - self.height() - 6))
        _LIVE.add(self)
        self.show()
        mac_prepare_window(self, self.geometry(), level=1003, shadow=True)

    def closeEvent(self, e):
        _LIVE.discard(self)
        super().closeEvent(e)


class Thumb(QWidget):
    """Миниатюра: клик копирует, перетаскивание отдаёт файл в любое приложение, правый клик открывает меню."""

    def __init__(self, panel, path, kind):
        super().__init__(panel)
        self.panel, self.path, self.kind = panel, path, kind
        self.press = None
        self.hover = False
        self.setFixedSize(70, 48)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(Path(path).name)
        self.text = read_text_file(path, 400) if path.endswith(".txt") else ""
        if self.text:
            self.setToolTip(self.text[:300])
        pm = QPixmap(path)
        if not pm.isNull():
            pm = pm.scaled(140, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            pm.setDevicePixelRatio(2.0)
        self.pm = pm

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(0, 0, self.width(), self.height(), 8, 8)
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor("#2c2c2e"))
        if not self.pm.isNull():
            w, h = self.pm.width() / 2, self.pm.height() / 2
            p.drawPixmap(int((self.width() - w) / 2), int((self.height() - h) / 2), self.pm)
        elif self.text:  # распознанный текст: первые строки и метка «Aa»
            f = p.font()
            f.setPixelSize(9)
            p.setFont(f)
            p.setPen(QColor("#e5e5ea"))
            flags = int(Qt.AlignmentFlag.AlignTop.value) | int(Qt.AlignmentFlag.AlignLeft.value) | int(Qt.TextFlag.TextWordWrap.value)
            body = self.rect().adjusted(5, 4, -5, -13)  # снизу место под метку «Aa»
            p.setClipRect(body)
            p.drawText(body, flags, self.text.replace("\n", " "))
            p.setClipping(False)
            f.setBold(True)
            p.setFont(f)
            p.setPen(QColor(BRAND_A).lighter(150))
            p.drawText(self.rect().adjusted(0, 0, -5, -3), int(Qt.AlignmentFlag.AlignBottom.value) | int(Qt.AlignmentFlag.AlignRight.value), "Aa")
        else:
            p.setPen(QColor("#ddd"))
            flags = int(Qt.AlignmentFlag.AlignCenter.value) | int(Qt.TextFlag.TextWordWrap.value)
            p.drawText(self.rect().adjusted(4, 2, -4, -2), flags, Path(self.path).name)
        if self.hover:
            p.setClipping(False)
            p.setPen(QPen(QColor("#0a84ff"), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(1, 1, self.width() - 2, self.height() - 2), 8, 8)

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.press = e.position().toPoint()

    def mouseMoveEvent(self, e):
        if self.press and (e.position().toPoint() - self.press).manhattanLength() > 8:
            self.press = None
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(self.path)])
            drag = QDrag(self)
            drag.setMimeData(mime)
            if not self.pm.isNull():
                drag.setPixmap(self.pm)
            self.panel.busy += 1
            drag.exec(Qt.DropAction.CopyAction)
            self.panel.busy -= 1

    def mouseReleaseEvent(self, e):
        if self.press is not None and e.button() == Qt.MouseButton.LeftButton:
            self.press = None
            self.panel.copy_path(self.path)

    def contextMenuEvent(self, e):
        entries = [("copy", "Копировать", lambda: self.panel.copy_path(self.path))]
        if not self.pm.isNull():
            entries.append(("pen", "Открыть в редакторе", lambda: self.panel.edit_path(self.path)))
            entries.append(("ocr", "Распознать текст", lambda: self.panel.ocr_path(self.path)))
            entries.append(("chart", "Построить график", lambda: self.panel.chart_path(self.path)))
        entries += [("open", "Открыть", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.path))),
                    ("folder", "Показать в Finder", lambda: subprocess.run(["open", "-R", self.path])),
                    None,
                    ("trash", "В Корзину" if self.kind == "history" else "Убрать с полки",
                     lambda: self.panel.discard(self), True)]
        menu = PopupMenu(entries)
        self.panel.busy += 1  # пока меню открыто, панель не сворачивается
        menu.closed.connect(lambda: setattr(self.panel, "busy", max(0, self.panel.busy - 1)))
        menu.popup(e.globalPos())


class NotchPanel(QWidget):
    """Панель в вырезе: свёрнута в чёрную «таблетку» ровно по вырезу, при наведении раскрывается."""
    WIDTH = 500
    EAR = 14  # плавные «уши» по бокам

    def __init__(self, callbacks):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAcceptDrops(True)
        self.callbacks = callbacks
        self.mode = "collapsed"
        self.busy = 0
        self.shelf: list[str] = []
        self.thumbs: list[Thumb] = []
        self.history_n = 0
        self.toast_has_pic = False
        self.content_on = False
        self.drag_over = False
        self.anim = QPropertyAnimation(self, b"geometry", self)
        self.anim.setDuration(220)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.finished.connect(self._anim_done)
        self.leave_timer = QTimer(self, singleShot=True, interval=400)
        self.leave_timer.timeout.connect(self._leave)
        self.toast_timer = QTimer(self, singleShot=True, interval=2200)
        self.toast_timer.timeout.connect(self._toast_done)
        self._settle_left: list[int] = []
        self._settle_timer = QTimer(self, singleShot=True)
        self._settle_timer.timeout.connect(self._settle)
        self._build()
        self.reposition()

    # ---- сборка ----
    def _label(self, text, css="color:white;background:transparent;", spaced=False):
        lbl = QLabel(text.upper() if spaced else text, self)
        if spaced:
            f = QFont()
            f.setPixelSize(10)
            f.setWeight(QFont.Weight.DemiBold)
            f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.9)
            lbl.setFont(f)
        lbl.setStyleSheet(css)
        lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        return lbl

    def _build(self):
        self.btns = []
        for key, kind, label in (("region", "region", "Область"), ("full", "screen", "Экран"),
                                 ("timer", "timer", "Через 3 с"), ("ocr", "ocr", "Текст")):
            b = Btn(kind, label, primary=key == "region", panel=True)
            b.free()
            b.setParent(self)
            b.clicked.connect(lambda _=False, k=key: self._run(k))
            self.btns.append(b)
        self.gear = Btn("gear", tip="Настройки", panel=True)
        self.lib_btn = Btn("library", tip="Библиотека снимков", panel=True)
        for b, key in ((self.gear, "settings"), (self.lib_btn, "library")):
            b.free()
            b.setParent(self)
            b.clicked.connect(lambda _=False, k=key: self._run(k))
        self.hist_lbl = self._label("История", LBL_CSS, True)
        self.shelf_lbl = self._label("Полка", LBL_CSS, True)
        self.toast_pic = QLabel(self)
        self.toast_pic.setFixedSize(70, 48)
        self.toast_txt = self._label("", "color:white;font-size:15px;font-weight:600;background:transparent;")
        self.full_widgets = self.btns + [self.gear, self.lib_btn, self.hist_lbl, self.shelf_lbl]
        self.toast_widgets = [self.toast_pic, self.toast_txt]

    def _layout_children(self):
        e, top = self.EAR, self.top
        bw = (self.WIDTH - 32 - 3 * 8) // 4
        for i, b in enumerate(self.btns):
            b.setGeometry(e + 16 + i * (bw + 8), top + 10, bw, 30)
        hdr = top + 50  # заголовок «История» + шестерёнка и выход: ниже ряда кнопок (он кончается на top+40)
        self.hist_y = hdr + 28
        shelf_hdr = self.hist_y + 48 + 10
        self.shelf_y = shelf_hdr + 18
        self.gear.setGeometry(e + self.WIDTH - 16 - 30, hdr, 30, 22)
        self.lib_btn.setGeometry(e + self.WIDTH - 16 - 30 - 6 - 30, hdr, 30, 22)
        self.hist_lbl.setGeometry(e + 16, hdr + 5, 200, 12)
        self.shelf_lbl.setGeometry(e + 16, shelf_hdr + 2, 200, 12)
        self.toast_pic.move(e + 16, top + 10)
        self.toast_txt.setGeometry(e + (96 if self.toast_has_pic else 16), top + 10, 190 if self.toast_has_pic else 268, 48)

    # ---- положение и размер ----
    def reposition(self):
        self.geo, self.notch = notch_place()
        self.top = self.notch[2] if self.notch[0] else 10
        self._layout_children()
        self._set_mode(self.mode, animate=False)

    def screens_changed(self):
        """Экран подключили, отключили или передвинули. macOS расставляет экраны и окна не сразу и в несколько приёмов,
        поэтому место проверяется ещё несколько раз."""
        self._settle_left = [150, 350, 1000, 2500]
        self._settle_timer.start(0)

    def _settle(self):
        if self._settle_left:
            self._settle_timer.start(self._settle_left.pop(0))
        if self.anim.state() == QPropertyAnimation.State.Running and notch_place() == (self.geo, self.notch):
            return  # панель раскрывается на своём месте: не дёргаем, следующая проверка уже назначена
        real = mac_frame(self) if self.isVisible() else None
        if notch_place() != (self.geo, self.notch) or (real is not None and real != self._target()):
            log.info("панель выреза: экраны изменились, была %s", real and real.getRect())
            self.reposition()
            log.info("панель выреза: теперь %s", self._target().getRect())

    def _target(self):
        _, nw, nh = self.notch
        e = self.EAR
        w, h = {"collapsed": (nw, nh), "toast": (300 + 2 * e, self.top + 68),
                "full": (self.WIDTH + 2 * e, self.top + 216)}[self.mode]
        return QRect(self.geo.x() + (self.geo.width() - w) // 2, self.geo.y(), w, h)

    def pin(self):
        """Qt при показе сдвигает окно под меню-бар: принудительно ставим его на y=0, над вырезом."""
        if self.isVisible():
            mac_set_frame(self, self._target())

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self.pin)

    def _anim_done(self):
        self.pin()
        self._show_children(True)

    def _set_mode(self, mode, animate=True):
        self.mode = mode
        self._show_children(False)
        self.anim.stop()
        if animate and self.isVisible():
            self.anim.setStartValue(self.geometry())
            self.anim.setEndValue(self._target())
            self.anim.start()
        else:
            self.setGeometry(self._target())
            self.pin()
            self._show_children(True)
        self.update()

    def _show_children(self, on):
        full, toast = on and self.mode == "full", on and self.mode == "toast"
        self.content_on = full
        for w in self.full_widgets + self.thumbs:
            w.setVisible(full)
        for w in self.toast_widgets:
            w.setVisible(toast and (self.toast_has_pic or w is not self.toast_pic))
        self.update()

    def _shape(self):
        w, h, coll = self.width(), self.height(), self.notch[1]
        e = max(0, min(self.EAR, (w - coll) // 2))
        r = int(10 + 14 * min(1.0, max(0, w - coll) / 60))
        r = min(r, h // 2, max(1, (w - 2 * e) // 2))
        path = QPainterPath()
        path.moveTo(0, 0)
        if e:
            path.arcTo(QRectF(-e, 0, 2 * e, 2 * e), 90, -90)  # левое «ухо»
        else:
            path.lineTo(0, 0)
        path.lineTo(e, h - r)
        path.arcTo(QRectF(e, h - 2 * r, 2 * r, 2 * r), 180, 90)
        path.lineTo(w - e - r, h)
        path.arcTo(QRectF(w - e - 2 * r, h - 2 * r, 2 * r, 2 * r), 270, 90)
        path.lineTo(w - e, e)
        if e:
            path.arcTo(QRectF(w - e, 0, 2 * e, 2 * e), 180, -90)  # правое «ухо»
        path.closeSubpath()
        return path

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.mode == "collapsed" and not self.notch[0] and self.width() <= self.notch[1] + 2:
            p.fillRect(self.rect(), QColor(0, 0, 0, 2))  # почти невидимая зона наведения
            return
        p.fillPath(self._shape(), QColor(0, 0, 0))
        if self.mode == "full" and self.content_on:
            e = self.EAR
            for y, empty, text, hot in ((self.hist_y, not self.history_n, "Снимки появятся здесь", False),
                                        (self.shelf_y, not self.shelf, "Перетащи сюда файлы или картинки",
                                         self.drag_over)):
                if not empty and not hot:
                    continue
                box = QRectF(e + 16, y, self.WIDTH - 32, 48)
                p.setPen(QPen(QColor("#0a84ff") if hot else QColor(255, 255, 255, 55), 1.2,
                              Qt.PenStyle.DashLine))
                p.setBrush(QColor(10, 132, 255, 40) if hot else Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(box, 10, 10)
                p.setPen(QColor("#0a84ff") if hot else QColor("#98989d"))
                f = p.font()
                f.setPixelSize(12)
                p.setFont(f)
                p.drawText(box, int(Qt.AlignmentFlag.AlignCenter.value), text)

    # ---- содержимое ----
    def refresh(self):
        for t in self.thumbs:
            t.hide()
            t.deleteLater()
        self.thumbs = []
        hist = recent_history(6)
        self.history_n = len(hist)
        for items, kind, y in ((hist, "history", self.hist_y), (self.shelf[-6:], "shelf", self.shelf_y)):
            for i, path in enumerate(items):
                t = Thumb(self, path, kind)
                t.move(self.EAR + 16 + i * 78, y)
                t.setVisible(self.mode == "full")
                self.thumbs.append(t)
        self._show_children(self.mode != "collapsed" and not self.anim.state() == QPropertyAnimation.State.Running)

    def copy_path(self, path):
        if path.endswith(".txt"):
            QGuiApplication.clipboard().setText(read_text_file(path))
            self.flash("Текст скопирован", path)
            return
        img = QImage(path)
        cb = QGuiApplication.clipboard()
        if not img.isNull():
            cb.setImage(img)
        else:
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(path)])
            cb.setMimeData(mime)
        self.flash("Скопировано", path)

    def edit_path(self, path):
        self._set_mode("collapsed")
        self.callbacks["edit_path"](path)

    def ocr_path(self, path):
        self._set_mode("collapsed")
        self.callbacks["ocr_path"](path)

    def chart_path(self, path):
        self._set_mode("collapsed")
        self.callbacks["chart_path"](path)

    def discard(self, thumb):
        if thumb.kind == "history":
            if not trash(thumb.path):
                self.flash("Не удалось удалить")
                return
            clean_index()
        elif thumb.path in self.shelf:
            self.shelf.remove(thumb.path)
        self.refresh()

    def flash(self, text, path=""):
        """Короткое уведомление в вырезе: миниатюра + «Скопировано»."""
        if not self.isVisible():
            return
        pm = QPixmap(path) if path else QPixmap()
        self.toast_has_pic = not pm.isNull()
        if self.toast_has_pic:
            pm = pm.scaled(140, 96, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            pm.setDevicePixelRatio(2.0)
            self.toast_pic.setPixmap(pm)
        snippet = " ".join(read_text_file(path, 300).split()) if path.endswith(".txt") else ""
        if snippet:  # у распознанного текста в уведомлении виден его фрагмент, обрезанный по ширине
            f = QFont()
            f.setPixelSize(12)
            snippet = QFontMetrics(f).elidedText(snippet, Qt.TextElideMode.ElideRight, 250)
            self.toast_txt.setTextFormat(Qt.TextFormat.RichText)
            self.toast_txt.setText(f"✓ {html.escape(text)}<br><span style='font-size:12px;font-weight:400;"
                                   f"color:#a1a1a6'>{html.escape(snippet)}</span>")
        else:
            self.toast_txt.setTextFormat(Qt.TextFormat.PlainText)
            self.toast_txt.setText(f"✓ {text}")
        self._layout_children()
        self.refresh()
        self._set_mode("toast")
        self.toast_timer.start()

    def drop_in(self):
        """Запуск: «капля» выезжает из выреза с упругим overshoot и показывает приложение."""
        if not self.isVisible() or self.mode != "collapsed":
            return
        self.refresh()
        self.anim.setEasingCurve(QEasingCurve.Type.OutBack)
        self.anim.setDuration(750)
        self._set_mode("full")
        QTimer.singleShot(3500, self._intro_done)

    def _intro_done(self):
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.setDuration(220)
        if self.mode == "full" and not self.underMouse() and not self.busy:
            self._set_mode("collapsed")

    def _toast_done(self):
        if self.mode == "toast":
            self._set_mode("full" if self.underMouse() else "collapsed")

    def _run(self, key):
        self._set_mode("collapsed")
        self.callbacks[key]()

    # ---- события ----
    def enterEvent(self, e):
        self.leave_timer.stop()
        if self.mode != "full":
            self.toast_timer.stop()
            self.refresh()
            self._set_mode("full")

    def leaveEvent(self, e):
        self.leave_timer.start()

    def _leave(self):
        if self.busy:
            self.leave_timer.start()
        elif self.mode == "full" and not self.underMouse():
            self._set_mode("collapsed")

    def dragEnterEvent(self, e):
        m = e.mimeData()
        if m.hasUrls() or m.hasImage():
            e.acceptProposedAction()
            self.leave_timer.stop()
            self.drag_over = True
            if self.mode != "full":
                self.refresh()
                self._set_mode("full")
            self.update()

    def dragLeaveEvent(self, e):
        self.drag_over = False
        self.leave_timer.start(600)
        self.update()

    def dropEvent(self, e):
        self.drag_over = False
        m = e.mimeData()
        files = [u.toLocalFile() for u in m.urls() if u.isLocalFile()]
        for f in files:
            if f not in self.shelf:
                self.shelf.append(f)
        if not files and m.hasImage():  # из браузера вместе с картинкой приходит её веб-адрес
            img = QImage(m.imageData())
            if not img.isNull():
                self.shelf.append(save_history(img))
        e.acceptProposedAction()
        self.refresh()


log = logging.getLogger("shotter")


class CarbonHotkeys:
    """Глобальные хоткеи через Carbon RegisterEventHotKey: без прав «Универсального доступа»."""

    class _EventTypeSpec(ctypes.Structure):
        _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

    class _HotKeyID(ctypes.Structure):
        _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

    def __init__(self, callback):
        self.callback = callback
        self.refs, self.names = [], {}
        lib = self.lib = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        lib.GetApplicationEventTarget.restype = ctypes.c_void_p
        lib.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, self._HotKeyID, ctypes.c_void_p,
                                            ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        lib.RegisterEventHotKey.restype = ctypes.c_int32
        lib.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        lib.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                          ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
        proc_t = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        self._proc = proc_t(self._on_event)  # ссылку держим, иначе сборщик мусора убьёт обработчик
        spec = self._EventTypeSpec(0x6B657962, 5)  # 'keyb', kEventHotKeyPressed
        lib.InstallEventHandler.argtypes = [ctypes.c_void_p, proc_t, ctypes.c_ulong, ctypes.c_void_p,
                                            ctypes.c_void_p, ctypes.c_void_p]
        lib.InstallEventHandler(lib.GetApplicationEventTarget(), self._proc, 1, ctypes.byref(spec), None, None)

    def _on_event(self, _call, event, _user):
        hid = self._HotKeyID()
        self.lib.GetEventParameter(event, 0x2D2D2D2D, 0x686B6964, None, ctypes.sizeof(hid), None,
                                   ctypes.byref(hid))  # '----', 'hkid'
        name = self.names.get(hid.id)
        log.info("хоткей нажат: %s", name)
        if name:
            self.callback(name)
        return 0

    def set(self, mapping):
        """mapping: «<ctrl>+<shift>+a» -> имя действия. Возвращает {сочетание: код ошибки} для неудавшихся."""
        for ref in self.refs:
            self.lib.UnregisterEventHotKey(ref)
        self.refs, self.names, errors = [], {}, {}
        for i, (combo, name) in enumerate(mapping.items(), start=1):
            *mods, key = combo.split("+")
            code = KEYCODES.get(key)
            if code is None or any(m not in CARBON_MODS for m in mods):
                errors[combo] = -1
                continue
            ref = ctypes.c_void_p()
            err = self.lib.RegisterEventHotKey(code, sum(CARBON_MODS[m] for m in mods),
                                               self._HotKeyID(0x53485452, i), self.lib.GetApplicationEventTarget(),
                                               0, ctypes.byref(ref))
            if err:
                errors[combo] = err
            else:
                self.refs.append(ref)
                self.names[i] = name
        return errors


def front_app():
    """Приложение, в котором сейчас работает пользователь (не Shotter), или None."""
    if not is_cocoa():
        return None
    from AppKit import NSWorkspace
    a = NSWorkspace.sharedWorkspace().frontmostApplication()
    return a if a is not None and a.processIdentifier() != os.getpid() else None


def activate_app():
    """Приложение без значка в Dock иначе не выводит свои окна на передний план."""
    if is_cocoa():
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass


class LibraryWindow(QWidget):
    """Все снимки и распознанные тексты с поиском по тексту на снимках. Индекс строится в фоне."""
    indexed = pyqtSignal(str, str)  # (имя файла, распознанный текст); пустое имя: индексация закончена

    def __init__(self, app):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.WindowTitleHint
                         | Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowMinimizeButtonHint)
        self.app = app
        self.setWindowTitle("Библиотека Shotter")
        self.setStyleSheet(ui_css())  # стиль до создания элементов: размеры считаются уже с ним
        self.resize(940, 660)
        self.index = load_index()
        self.thumbs, self._busy, self._done = {}, False, 0
        self._todo = collections.deque()  # снимки, для которых ещё нет миниатюры
        self._loader = QTimer(self, interval=0)
        self._loader.timeout.connect(self._load_thumbs)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.search = QLineEdit()
        self.search.setMinimumHeight(32)
        self.search.setPlaceholderText("Поиск по тексту на снимках")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.status = Muted("", 12)
        top.addWidget(self.search, 1)
        self.kind, kinds = "", QButtonGroup(self)
        for ext, label in (("", "Все"), (".png", "Снимки"), (".txt", "Тексты")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(not ext)
            b.clicked.connect(lambda _=False, x=ext: self._set_kind(x))
            kinds.addButton(b)
            top.addWidget(b)
        top.addWidget(self.status)
        self.clear_btn = QPushButton("Очистить…")
        self.clear_btn.setToolTip("Переместить всю историю в Корзину")
        self.clear_btn.clicked.connect(lambda: self.app.clear_history())
        top.addWidget(self.clear_btn)
        lay.addLayout(top)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(QSize(176, 116))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setWordWrap(True)
        self.list.setSpacing(0)  # отступы внутри ячейки: заголовок дня должен занимать всю строку
        self.list.setStyleSheet(
            "QListWidget{background:transparent;border:none;outline:none;}"
            "QListWidget::item{border-radius:12px;padding:6px 4px;}"
            "QListWidget::item:selected{background:rgba(10,132,255,0.32);}"
            "QListWidget::item:hover:!selected:enabled{background:rgba(128,128,128,0.16);}")
        self.list.itemDoubleClicked.connect(lambda it: self._edit(it.data(Qt.ItemDataRole.UserRole)))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        lay.addWidget(self.list, 1)
        self.hover_btn = Btn("copy", tip="Копировать", primary=True, size=30)  # появляется на снимке под курсором
        self.hover_btn.setParent(self.list.viewport())
        self.hover_btn.hide()
        self.hover_btn.clicked.connect(self._copy_hovered)
        self.edit_btn = Btn("pen", tip="Открыть в редакторе", primary=True, size=30)
        self.edit_btn.setParent(self.list.viewport())
        self.edit_btn.hide()
        self.edit_btn.clicked.connect(lambda: self._edit(self._hovered))
        self._hovered = None
        self.list.setMouseTracking(True)
        self.list.itemEntered.connect(self._hover)
        self.list.viewportEntered.connect(lambda: self._hover(None))
        self.list.verticalScrollBar().valueChanged.connect(lambda *_: self._hover(None))
        self.list.viewport().installEventFilter(self)
        self.empty = QLabel()  # пустое состояние: вместо голого белого поля
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setStyleSheet("color:gray;font-size:14px;")
        lay.addWidget(self.empty, 1)
        self.empty.hide()
        self.indexed.connect(self._on_indexed)
        QShortcut(QKeySequence("Return"), self, activated=lambda: self._copy(self._current()))
        # клавиша ⌫ на маке: Backspace; только когда фокус на снимках, чтобы не мешать правке поиска
        for key in ("Delete", "Backspace"):
            QShortcut(QKeySequence(key), self.list, activated=lambda: self._delete(self._current()),
                      context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.search.setFocus)
        style_window(self)
        fit_window(self)

    # ---- содержимое ----
    def showEvent(self, e):
        super().showEvent(e)
        self.reload()

    def reload(self):
        self.list.clear()
        self._todo.clear()
        blank = QPixmap(176, 116)
        blank.fill(QColor(128, 128, 128, 40))
        self._hover(None)
        day = None
        for f in recent_history(HISTORY_KEEP):
            if self._day(f) != day:
                day = self._day(f)
                self._add_header(day)
            it = QListWidgetItem(QIcon(self.thumbs.get(f, blank)), self._caption(f))
            if f not in self.thumbs:
                self._todo.append((it, f))
            it.setData(Qt.ItemDataRole.UserRole, f)
            cap_font = QFont()
            cap_font.setPixelSize(11)
            it.setFont(cap_font)
            it.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            it.setSizeHint(QSize(198, 154))
            self.list.addItem(it)
        self._filter()
        self._loader.start()
        self._start_index()

    def _load_thumbs(self):
        """Миниатюры порциями, новые первыми: окно открывается сразу и не зависает."""
        until = time.monotonic() + 0.012
        while self._todo and time.monotonic() < until:
            it, path = self._todo.popleft()
            if not sip.isdeleted(it):
                it.setIcon(QIcon(self._thumb(path)))
        if not self._todo:
            self._loader.stop()

    def closeEvent(self, e):
        self._loader.stop()
        self._todo.clear()
        self.list.clear()
        self.thumbs.clear()  # миниатюры на 200 снимков занимают десятки мегабайт: закрытому окну они не нужны
        super().closeEvent(e)

    @staticmethod
    def _day(path):
        m = re.search(r"_(\d{8})_", Path(path).name)
        days = (datetime.now().date() - datetime.strptime(m.group(1), "%Y%m%d").date()).days if m else 2
        return "Сегодня" if days <= 0 else "Вчера" if days == 1 else "Раньше"

    def _add_header(self, text):
        """Заголовок дня: строка на всю ширину, выбрать её нельзя."""
        it = QListWidgetItem()
        it.setFlags(Qt.ItemFlag.NoItemFlags)
        it.setSizeHint(QSize(self._header_w(), 34))
        self.list.addItem(it)
        lbl = Muted(text, 13)
        lbl.setContentsMargins(12, 0, 0, 0)
        f = lbl.font()
        f.setWeight(QFont.Weight.DemiBold)
        lbl.setFont(f)
        self.list.setItemWidget(it, lbl)

    def _header_w(self):
        return max(198, self.list.width() - 24)  # без ширины полосы прокрутки, чтобы её появление не меняло раскладку

    def _set_kind(self, ext):
        self.kind = ext
        self._filter()

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Type.Leave:
            self._hover(None)
        elif e.type() == QEvent.Type.Resize:
            for i in range(self.list.count()):
                it = self.list.item(i)
                if it.data(Qt.ItemDataRole.UserRole) is None and it.sizeHint().width() != self._header_w():
                    it.setSizeHint(QSize(self._header_w(), 34))
        return super().eventFilter(obj, e)

    def _hover(self, it):
        path = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        self._hovered = path
        self.edit_btn.setVisible(path is not None and path.endswith(".png"))
        if path is None:
            self.hover_btn.hide()
            return
        r = self.list.visualItemRect(it)
        self.hover_btn.kind = "copy"
        self.hover_btn.move(r.center().x() + 88 - 30 - 5, r.top() + 12)
        self.hover_btn.show()
        self.hover_btn.raise_()
        self.edit_btn.move(self.hover_btn.x() - 35, self.hover_btn.y())
        self.edit_btn.raise_()

    def _copy_hovered(self):
        self._copy(self._hovered)
        self.hover_btn.kind = "check"
        self.hover_btn.update()

    @staticmethod
    def _caption(path):
        m = re.search(r"(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})", Path(path).name)
        when = f"{m.group(4)}:{m.group(5)}" if m else ""
        if m and LibraryWindow._day(path) == "Раньше":
            when = f"{m.group(3)}.{m.group(2)} {when}"
        return ("Текст · " if path.endswith(".txt") else "") + when

    def _thumb(self, path):
        pm = self.thumbs.get(path)
        if pm is None:
            d = self.devicePixelRatioF()
            pm = QPixmap(round(176 * d), round(116 * d))
            pm.setDevicePixelRatio(d)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(0, 0, 176, 116), 10, 10)
            p.setClipPath(clip)
            p.fillRect(QRect(0, 0, 176, 116), QColor("#2c2c2e"))
            if path.endswith(".txt"):
                f = p.font()
                f.setPixelSize(12)
                p.setFont(f)
                p.setPen(QColor("#e5e5ea"))
                flags = int(Qt.AlignmentFlag.AlignTop.value) | int(Qt.AlignmentFlag.AlignLeft.value) | int(Qt.TextFlag.TextWordWrap.value)
                p.drawText(QRect(10, 8, 156, 90), flags, " ".join(read_text_file(path, 300).split()))
                p.setPen(QColor(BRAND_A).lighter(150))
                p.drawText(QRect(0, 0, 168, 110), int(Qt.AlignmentFlag.AlignBottom.value) | int(Qt.AlignmentFlag.AlignRight.value), "Aa")
            else:
                img = QPixmap(path)
                if not img.isNull():  # заполняем карточку, но от верхнего левого угла: там обычно текст
                    img = img.scaled(pm.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                     Qt.TransformationMode.SmoothTransformation)
                    img.setDevicePixelRatio(d)
                    p.drawPixmap(0, 0, img)
            p.setClipping(False)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(128, 128, 128, 90), 1))
            p.drawRoundedRect(QRectF(0.5, 0.5, 175, 115), 10, 10)
            p.end()
            self.thumbs[path] = pm
        return pm

    def _text_of(self, path):
        return read_text_file(path, 5000) if path.endswith(".txt") else self.index.get(Path(path).name, "")

    def _filter(self, *_):
        q = self.search.text().strip().lower()
        shown = total = 0
        header = None  # заголовок дня виден, только если под ним что-то осталось
        self._hover(None)
        for i in range(self.list.count()):
            it = self.list.item(i)
            path = it.data(Qt.ItemDataRole.UserRole)
            if path is None:
                header = it
                header.setHidden(True)
                continue
            total += 1
            hit = path.endswith(self.kind) and (
                not q or q in (self._text_of(path) + " " + Path(path).name + " " + it.text()).lower())
            it.setHidden(not hit)
            shown += hit
            if hit and header is not None:
                header.setHidden(False)
                header = None
        note = "  ·  индексация…" if self._busy else ""
        self.status.setText(f"{shown} из {total}{note}")
        self.clear_btn.setEnabled(total > 0)
        if shown == 0:
            self.empty.setText("Ничего не найдено" if total else
                               "Здесь появятся снимки и распознанные тексты")
        self.list.setVisible(shown > 0)
        self.empty.setVisible(shown == 0)

    # ---- индексация: распознавание в фоне, чтобы окно не зависало ----
    def _start_index(self):
        todo = [f for f in recent_history(HISTORY_KEEP) if f.endswith(".png") and Path(f).name not in self.index]
        if not todo or self._busy:
            return
        self._busy = True
        threading.Thread(target=self._worker, args=(todo,), daemon=True).start()

    def _worker(self, files):
        for f in files:
            text = ocr_file_text(f)
            if text is not None:
                self.indexed.emit(Path(f).name, text)
        self.indexed.emit("", "")

    def _on_indexed(self, name, text):
        if not name:
            self._busy = False
            save_index(self.index)
            self._filter()
            return
        self.index[name] = text
        self._done += 1
        if self._done % 5 == 0 and self.search.text().strip():
            self._filter()

    # ---- действия ----
    def _current(self):
        it = self.list.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _open(self, path):
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _edit(self, path):
        """Двойной клик: снимок в редактор, текст в программу по умолчанию."""
        if path and path.endswith(".png"):
            self.app.edit_path(path)
        else:
            self._open(path)

    def _copy(self, path):
        if path:
            self.app.copy_history(path)

    def _delete(self, path):
        if not path:
            return
        if not trash(path):
            self.app.notify("Не удалось переместить снимок в Корзину")
            return
        self.thumbs.pop(path, None)
        self.index.pop(Path(path).name, None)
        save_index(self.index)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == path:
                self.list.takeItem(i)
                break
        self._filter()

    def _menu(self, pos):
        it = self.list.itemAt(pos)
        if not it or it.data(Qt.ItemDataRole.UserRole) is None:
            return
        self.list.setCurrentItem(it)
        path = it.data(Qt.ItemDataRole.UserRole)
        entries = [("copy", "Копировать", lambda: self._copy(path))]
        if path.endswith(".png"):
            entries.append(("pen", "Открыть в редакторе", lambda: self._edit(path)))
            entries.append(("ocr", "Распознать текст", lambda: self.app.ocr_path(path)))
            entries.append(("chart", "Построить график", lambda: self.app.chart_path(path)))
        entries += [("open", "Открыть в «Просмотре»" if path.endswith(".png") else "Открыть", lambda: self._open(path)),
                    ("folder", "Показать в Finder", lambda: subprocess.run(["open", "-R", path])),
                    None, ("trash", "В Корзину", lambda: self._delete(path), True)]
        PopupMenu(entries).popup(self.list.mapToGlobal(pos))


# ===== таблица на скриншоте -> данные -> график =====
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


class ChartWindow(QWidget):
    """Быстрая визуализация: данные из таблицы на снимке, ряды, тип графика, тема и готовая картинка."""

    def __init__(self, app, ds):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.WindowTitleHint
                         | Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowMinimizeButtonHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setStyleSheet(ui_css())  # стиль до создания элементов: размеры считаются уже с ним
        self.app, self.ds, self.kind, self.image = app, ds, "bar", None
        self.checked, self._names = {}, []
        self.setWindowTitle("График из таблицы")
        self.resize(1260, 660)
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(0)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 14, 0)
        left.setSpacing(8)
        left.addWidget(Muted("Заголовок", 12))
        self.title = QLineEdit(ds.get("title", ""))
        self.title.setPlaceholderText("Без заголовка")
        self.title.textChanged.connect(self._schedule)
        left.addWidget(self.title)
        left.addWidget(Muted("Данные: двойной клик по ячейке, чтобы поправить", 12, elide=True))
        self.table = QTableWidget()
        self.table.horizontalHeader().hide()
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setAlternatingRowColors(True)
        self.table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.table.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked | QTableWidget.EditTrigger.SelectedClicked
                                   | QTableWidget.EditTrigger.EditKeyPressed | QTableWidget.EditTrigger.AnyKeyPressed)
        self.table.setMinimumHeight(220)
        self._fill_table(ds["rows"])
        self.table.itemChanged.connect(self._schedule)
        left.addWidget(self.table, 1)
        ops = QGridLayout()  # 2×2: так подписи не обрезаются даже на широких шрифтах
        ops.setSpacing(8)
        for i, (text, slot) in enumerate((("+ строка", self._add_row), ("− строка", self._del_row),
                                          ("+ столбец", self._add_col), ("− столбец", self._del_col))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            ops.addWidget(b, i // 2, i % 2)
        left.addLayout(ops)
        left.addWidget(Muted("Что показывать на графике", 12))
        self.series_box = QVBoxLayout()
        self.series_box.setSpacing(2)
        left.addLayout(self.series_box)
        lw = QWidget()
        lw.setLayout(left)
        lw.setMinimumWidth(380)

        right = QVBoxLayout()
        right.setContentsMargins(14, 0, 0, 0)
        right.setSpacing(12)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        group = QButtonGroup(self)
        for key, label in (("bar", "Столбцы"), ("line", "Линия"), ("pie", "Круг")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(key == "bar")
            b.clicked.connect(lambda _=False, k=key: self._set_kind(k))
            group.addButton(b)
            bar.addWidget(b)
        bar.addSpacing(18)
        self.dark_cb = QCheckBox("Тёмный")
        self.dark_cb.setChecked(is_dark())
        self.dark_cb.toggled.connect(self._schedule)
        self.values_cb = QCheckBox("Подписи значений")
        self.values_cb.setChecked(True)
        self.values_cb.toggled.connect(self._schedule)
        bar.addWidget(self.dark_cb)
        bar.addSpacing(10)
        bar.addWidget(self.values_cb)
        bar.addStretch(1)
        right.addLayout(bar)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.preview.setMinimumSize(420, 260)
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        right.addWidget(self.preview, 1)
        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.status = Muted("", 12)
        foot.addWidget(self.status, 1)
        for text, slot, default in (("Закрепить", self._pin, False), ("Сохранить…", self._save, False),
                                    ("Копировать", self._copy, True)):
            b = QPushButton(text)
            b.setDefault(default)
            b.clicked.connect(slot)
            foot.addWidget(b)
        right.addLayout(foot)
        rw = QWidget()
        rw.setLayout(right)

        split = QSplitter(Qt.Orientation.Horizontal)  # границу между таблицей и графиком можно двигать
        split.addWidget(lw)
        split.addWidget(rw)
        split.setChildrenCollapsible(False)
        split.setSizes([470, 740])
        root.addWidget(split, 1)
        self.timer = QTimer(self, singleShot=True, interval=220)
        self.timer.timeout.connect(self._render)
        style_window(self)
        fit_window(self)
        self._render()

    # ---- таблица ----
    def _item(self, text="", bold=False):
        it = QTableWidgetItem(text)
        if bold:
            f = it.font()
            f.setBold(True)
            it.setFont(f)
        return it

    def _fill_table(self, rows):
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        self.table.setColumnCount(max(len(r) for r in rows))
        for i, row in enumerate(rows):
            for j, text in enumerate(row):
                self.table.setItem(i, j, self._item(text, bold=i == 0))
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setMinimumSectionSize(72)
        self.table.blockSignals(False)

    def _rows(self):
        return [[(self.table.item(i, j).text() if self.table.item(i, j) else "")
                 for j in range(self.table.columnCount())] for i in range(self.table.rowCount())]

    def _add_row(self):
        r = self.table.currentRow()
        r = self.table.rowCount() - 1 if r < 0 else r
        self.table.blockSignals(True)
        self.table.insertRow(r + 1)
        for j in range(self.table.columnCount()):
            self.table.setItem(r + 1, j, self._item())
        self.table.blockSignals(False)
        self.table.setCurrentCell(r + 1, 0)
        self._schedule()

    def _del_row(self):
        r = self.table.currentRow()
        if r > 0 and self.table.rowCount() > 2:  # заголовок (строку 0) удалять нельзя
            self.table.removeRow(r)
            self._schedule()

    def _add_col(self):
        c = self.table.currentColumn()
        c = self.table.columnCount() - 1 if c < 0 else c
        self.table.blockSignals(True)
        self.table.insertColumn(c + 1)
        for i in range(self.table.rowCount()):
            self.table.setItem(i, c + 1, self._item(bold=i == 0))
        self.table.blockSignals(False)
        self.table.setCurrentCell(0, c + 1)
        self._schedule()

    def _del_col(self):
        c = self.table.currentColumn()
        if c >= 0 and self.table.columnCount() > 2:
            self.table.removeColumn(c)
            self._schedule()

    # ---- ряды и график ----
    def _sync_series(self, ds):
        """Флажки рядов: по умолчанию снимаются ряды, которые в разы мельче остальных (иначе их не видно)."""
        names = [s["name"] for s in ds["series"]]
        if names == self._names:
            return
        self._names = names
        biggest = max((max(abs(v) for v in s["values"]) for s in ds["series"]), default=1) or 1
        while self.series_box.count():
            w = self.series_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        for s in ds["series"]:
            small = len(ds["series"]) > 1 and max(abs(v) for v in s["values"]) < 0.05 * biggest
            self.checked.setdefault(s["name"], not small)
            cb = QCheckBox(s["name"])
            cb.setChecked(self.checked[s["name"]])
            cb.toggled.connect(lambda v, n=s["name"]: (self.checked.__setitem__(n, v), self._schedule()))
            self.series_box.addWidget(cb)

    def _schedule(self, *_):
        self.timer.start()

    def _set_kind(self, kind):
        self.kind = kind
        self._render()

    def _render(self):
        ds = dataset_from_rows(self._rows(), self.title.text())
        if ds is None:
            self.status.setText("В таблице нужен хотя бы один столбец с числами")
            return
        self.ds = ds
        self._sync_series(ds)
        plot = dict(ds)
        plot["series"] = [s for s in ds["series"] if self.checked.get(s["name"], True)] or ds["series"][:1]
        self.image = render_chart(plot, self.kind, self.title.text(), self.dark_cb.isChecked(), 2.0,
                                  self.values_cb.isChecked())
        self.status.setText("")
        self._show()

    def _show(self):
        if self.image is not None:
            self.preview.setPixmap(QPixmap.fromImage(self.image).scaled(
                self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._show()

    def _copy(self):
        if self.image is None:
            return
        QGuiApplication.clipboard().setImage(self.image)
        save_history(self.image)  # график тоже попадает в историю и библиотеку
        self.status.setText("Скопировано, график добавлен в историю")

    def _pin(self):
        if self.image is not None:
            self.app.pin_image(self.image)

    def _save(self):
        if self.image is None:
            return
        label, ext, _ = FORMATS[prefs.fmt]
        start = str(Path(prefs.quick_dir) / f"chart_{datetime.now():%Y%m%d_%H%M%S}.{ext}")
        filters = ";;".join(f"{l} (*.{e})" for l, e, _ in FORMATS.values())
        path, _chosen = QFileDialog.getSaveFileName(self, "Сохранить график", start, filters, f"{label} (*.{ext})")
        if path:
            suffix = {"jpeg": "jpg", "tif": "tiff"}.get(Path(path).suffix.lower().lstrip("."),
                                                        Path(path).suffix.lower().lstrip("."))
            fmt = next((k for k, (_, x, _) in FORMATS.items() if x == suffix), prefs.fmt)
            self.status.setText("Сохранено" if write_image(self.image, path, fmt, prefs.quality) else "Не удалось сохранить")


class OnboardingWindow(GlassWindow):
    """Первое знакомство: доступ к записи экрана, хоткеи, вырез и автозапуск на одном экране."""
    RADIUS = 0
    MATERIAL = 7
    TITLED = True

    def __init__(self, app):
        super().__init__(Qt.WindowType.Window | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowCloseButtonHint)
        self.app = app
        self.setWindowTitle("Добро пожаловать в Shotter")
        self.setStyleSheet(ui_css())  # стиль до создания элементов: размеры считаются уже с ним
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 48, 26, 22)
        root.setSpacing(6)
        head = QLabel("Shotter готов к работе")
        f = head.font()
        f.setPixelSize(22)
        f.setBold(True)
        head.setFont(f)
        root.addWidget(head)
        root.addWidget(Muted("Пара шагов, и снимки работают одним сочетанием клавиш", 13))

        self.status = QLabel()
        open_btn = QPushButton("Настройки…")
        open_btn.clicked.connect(lambda: subprocess.run(
            ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"]))
        restart_btn = QPushButton("Перезапустить")
        restart_btn.setToolTip("Разрешение начинает действовать после перезапуска")
        restart_btn.clicked.connect(app.restart)
        access = QWidget()
        al = QHBoxLayout(access)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        for w in (self.status, open_btn, restart_btn):
            al.addWidget(w)
        self._section(root, "1. Разрешение", [
            ("Запись экрана", access, "Без неё macOS отдаёт только обои. После выдачи доступа перезапусти", True),
        ])

        keys = []
        self.hk_edits = {}
        for attr, label in (("hk_region", "Выделить область"), ("hk_full", "Весь экран"), ("hk_ocr", "Текст с экрана")):
            edit = HotkeyEdit(getattr(prefs, attr))
            edit.picked.connect(lambda combo, a=attr: self._set_hotkey(a, combo))
            self.hk_edits[attr] = edit
            keys.append((label, edit, "Нажми на сочетание, затем набери новое" if attr == "hk_region" else ""))
        keys.append(("Выбор окна", Muted("наведи и кликни", 12), "Окно подсвечивается, клик выделяет его целиком"))
        self._section(root, "2. Сочетания клавиш", keys)

        self.login = QCheckBox()
        self.login.setChecked(LAUNCH_PLIST.exists())
        self.login.toggled.connect(set_login_item)
        self._section(root, "3. Удобство", [
            ("Панель в вырезе", Muted("наведи курсор на вырез", 12), "Кнопки съёмки, история, полка для файлов"),
            ("Запускать при входе", self.login, "Тогда сочетания клавиш работают всегда"),
        ])

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 14, 0, 0)
        foot.addStretch(1)
        done = QPushButton("Готово")
        done.clicked.connect(self.close)
        try_btn = QPushButton("Попробовать снимок")
        try_btn.setDefault(True)
        try_btn.clicked.connect(lambda: (self.close(), app.run("region")))
        foot.addWidget(done)
        foot.addWidget(try_btn)
        root.addLayout(foot)
        self.apply_theme()  # стиль до расчёта размеров
        self.layout().activate()
        self.setFixedSize(520, self.sizeHint().height())
        self.timer = QTimer(self, interval=1200)
        self.timer.timeout.connect(self._refresh)
        self._refresh()
        self.apply_theme()

    def apply_theme(self):
        self.setStyleSheet(ui_css())

    _section = staticmethod(SettingsWindow._section)

    def _set_hotkey(self, attr, combo):
        """Меняет сочетание сразу, не заходя в настройки; занятое другим действием не принимает."""
        if any(getattr(prefs, a) == combo for a in self.hk_edits if a != attr):
            self.hk_edits[attr].flash("Уже занято")
            return
        setattr(prefs, attr, combo)
        self.hk_edits[attr].set_combo(combo)

    def _refresh(self):
        ok = mac_has_screen_access()
        green, red = ("#30d158", "#ff453a") if is_dark() else ("#1a7f37", "#d70015")
        self.status.setText("Разрешено" if ok else "Не разрешено")
        self.status.setStyleSheet(f"color:{green if ok else red};font-weight:600;")

    def showEvent(self, e):
        self.timer.start()
        super().showEvent(e)

    def closeEvent(self, e):
        self.timer.stop()
        self.app.settings.setValue("onboarded", True)
        super().closeEvent(e)


class Translator(QObject):
    """Перевод на устройстве системным Translation (macOS 26). Он доступен только из Swift, поэтому работает
    отдельная программа рядом с приложением; в сеть текст не уходит. Языки macOS докачивает сама, спросив разрешения."""
    done = pyqtSignal(str, str)  # (перевод, "") или ("", что пошло не так)
    ERRORS = {"unsupported": "macOS не умеет переводить с этого языка", "cancelled": "Перевод отменён: языки не скачаны",
              "old": "Для перевода на устройстве нужна macOS 26", "empty": "Нечего переводить"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None

    @staticmethod
    def program():
        here = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent / "build"
        path = here / "shotter-translate"
        return str(path) if path.exists() else ""

    def run(self, text):
        self.stop()
        program = self.program()
        if not program:
            self.done.emit("", "Перевод недоступен в этой сборке")
            return
        p = self.proc = QProcess(self)
        p.finished.connect(lambda *_: self._finished(p))
        p.errorOccurred.connect(lambda err: self._failed(p, err))
        p.start(program, [])
        p.write(json.dumps({"text": text}).encode())
        p.closeWriteChannel()

    def _failed(self, p, err):
        if err == QProcess.ProcessError.FailedToStart and p is self.proc:
            self.proc = None
            log.error("переводчик не запустился: %s", p.errorString())
            self.done.emit("", "Не удалось запустить перевод")

    def _finished(self, p):
        if p is not self.proc:
            return
        self.proc = None
        try:
            answer = json.loads(bytes(p.readAllStandardOutput()).decode())
        except ValueError:
            answer = {"error": "crash"}
        if answer.get("text"):
            self.done.emit(answer["text"], "")
            return
        err = answer.get("error", "")
        log.warning("перевод не удался: %s", err)
        self.done.emit("", self.ERRORS.get(err, "Не удалось перевести"))

    def stop(self):
        p, self.proc = self.proc, None
        if p is not None:
            p.kill()
            p.waitForFinished(500)


class CodeRow(QWidget):
    """Содержимое QR-кода: целиком в подсказке, чтобы ссылку можно было проверить до перехода."""

    def __init__(self, code, copy):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        label = Muted("QR: " + " ".join(code.split()), 13, elide=True)
        label.setToolTip(html.escape(code[:600]))
        lay.addWidget(label, 1)
        link = is_link(code)
        b = QPushButton("Копировать ссылку" if link else "Копировать")
        b.clicked.connect(lambda: copy(code))
        lay.addWidget(b)
        if link:
            go = QPushButton("Открыть")
            go.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(code)))
            lay.addWidget(go)


class TextResultWindow(QWidget):
    """Окно с распознанным текстом: можно поправить, скопировать целиком или частями."""

    def __init__(self, text, codes=()):
        text = text or "\n".join(codes)  # на снимке один QR-код: показываем его содержимое
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.WindowTitleHint
                         | Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Распознанный текст")
        self.setStyleSheet(ui_css())  # стиль до создания элементов: размеры считаются уже с ним
        self.resize(580, 380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        self.edit = QPlainTextEdit(text)
        self.edit.document().setDocumentMargin(14)
        f = self.edit.font()
        f.setPixelSize(14)
        self.edit.setFont(f)
        lay.addWidget(self.edit, 1)
        for code in list(codes)[:4]:
            lay.addWidget(CodeRow(code, self._copy_code))
        row = QHBoxLayout()
        self.info = Muted(self._counts(text), 12, elide=True)
        row.addWidget(self.info, 1)
        self.original = None  # текст до перевода; None: на экране оригинал
        self.translator = Translator(self)
        self.translator.done.connect(self._translated)
        self.tr_btn = QPushButton("Перевести")
        self.tr_btn.setToolTip("Перевод на этом Mac, без интернета. С русского на английский, с остальных на русский")
        self.tr_btn.clicked.connect(self._translate)
        row.addWidget(self.tr_btn)
        copy = QPushButton("Копировать всё")
        copy.setDefault(True)
        copy.clicked.connect(self._copy)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.close)
        row.addWidget(copy)
        row.addWidget(close)
        lay.addLayout(row)
        QShortcut(QKeySequence("Esc"), self, activated=self.close)
        self.edit.textChanged.connect(lambda: self.info.setText(self._counts(self.edit.toPlainText())))
        style_window(self)
        fit_window(self)

    @staticmethod
    def _counts(text):
        return f"{len(text)} симв., {len(text.split())} слов. Уже скопировано в буфер обмена"

    def _copy(self):
        QGuiApplication.clipboard().setText(self.edit.toPlainText())
        self.info.setText("Скопировано")

    def _copy_code(self, code):
        QGuiApplication.clipboard().setText(code)
        self.info.setText("Ссылка скопирована" if is_link(code) else "Скопировано")

    def _translate(self):
        if self.original is not None:  # уже переведено: возвращаем оригинал
            text, self.original = self.original, None
            self.edit.setPlainText(text)
            self.tr_btn.setText("Перевести")
            self.info.setText("Оригинал")
            return
        if self.edit.toPlainText().strip():
            self.tr_btn.setEnabled(False)
            self.edit.setReadOnly(True)  # иначе правки, сделанные за время перевода, пропали бы
            self.info.setText("Перевожу…")
            self.translator.run(self.edit.toPlainText())

    def _translated(self, text, error):
        self.tr_btn.setEnabled(True)
        self.edit.setReadOnly(False)
        if error:
            self.info.setText(error)
            return
        self.original = self.edit.toPlainText()
        self.edit.setPlainText(text)
        self.tr_btn.setText("Оригинал")
        self.info.setText("Переведено на этом Mac")

    def closeEvent(self, e):
        self.translator.stop()
        super().closeEvent(e)


class PinWindow(QWidget):
    """Закреплённый снимок: плавающее окно поверх всего. Тянется мышью, колесо меняет размер,
    двойной клик или Esc закрывают, правый клик: копировать, сохранить, прозрачность."""
    closed = pyqtSignal()

    def __init__(self, img: QImage, rect: QRect, dpr: float):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.img = img
        self.base = QSize(max(1, round(img.width() / dpr)), max(1, round(img.height() / dpr)))
        self.scale = 1.0
        self.hover = False
        self.grab_off = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setGeometry(rect)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(self.rect(), self.img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 110), 1))
        p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if self.hover:  # кнопка закрытия появляется при наведении
            c = QPointF(self.width() - 14, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 175))
            p.drawEllipse(c, 10, 10)
            p.setPen(QPen(QColor("white"), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(c.x() - 3.5, c.y() - 3.5), QPointF(c.x() + 3.5, c.y() + 3.5))
            p.drawLine(QPointF(c.x() + 3.5, c.y() - 3.5), QPointF(c.x() - 3.5, c.y() + 3.5))

    def _on_close(self, pos):
        return self.hover and (QPointF(pos) - QPointF(self.width() - 14, 14)).manhattanLength() <= 16

    def enterEvent(self, e):
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self.hover = False
        self.update()

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        if self._on_close(e.position().toPoint()):
            self.close()
            return
        self.grab_off = e.globalPosition().toPoint() - self.frameGeometry().topLeft()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self.grab_off is not None:
            self.move(e.globalPosition().toPoint() - self.grab_off)

    def mouseReleaseEvent(self, e):
        self.grab_off = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseDoubleClickEvent(self, e):
        self.close()

    def wheelEvent(self, e):
        delta = e.angleDelta().y()
        if not delta:
            return
        new = min(max(self.scale * 1.1 ** (delta / 120), 0.1), 6.0)
        ratio = new / self.scale
        anchor = e.globalPosition().toPoint()
        g = self.geometry()
        w, h = round(self.base.width() * new), round(self.base.height() * new)
        # точка под курсором остаётся на месте
        x = anchor.x() - round((anchor.x() - g.x()) * ratio)
        y = anchor.y() - round((anchor.y() - g.y()) * ratio)
        self.scale = new
        self.setGeometry(x, y, w, h)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()
        elif e.key() == Qt.Key.Key_C and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            QGuiApplication.clipboard().setImage(self.img)

    def contextMenuEvent(self, e):
        faint = self.windowOpacity() >= 0.99
        PopupMenu([
            ("copy", "Копировать", lambda: QGuiApplication.clipboard().setImage(self.img)),
            ("save", "Сохранить как…", self._save),
            ("pin", "Сделать полупрозрачным" if faint else "Сделать непрозрачным",
             lambda: self.setWindowOpacity(0.55 if faint else 1.0)),
            None,
            ("close", "Закрыть", self.close, True),
        ]).popup(e.globalPos())

    def _save(self):
        label, ext, _ = FORMATS[prefs.fmt]
        start = str(Path(prefs.quick_dir) / f"pin_{datetime.now():%Y%m%d_%H%M%S}.{ext}")
        filters = ";;".join(f"{l} (*.{e})" for l, e, _ in FORMATS.values())
        path, _chosen = QFileDialog.getSaveFileName(None, "Сохранить скриншот", start, filters, f"{label} (*.{ext})")
        if path:
            suffix = {"jpeg": "jpg", "tif": "tiff"}.get(Path(path).suffix.lower().lstrip("."),
                                                        Path(path).suffix.lower().lstrip("."))
            fmt = next((k for k, (_, x, _) in FORMATS.items() if x == suffix), prefs.fmt)
            if not write_image(self.img, path, fmt, prefs.quality):
                QMessageBox.warning(None, "Shotter", "Не удалось сохранить снимок в эту папку.")

    def closeEvent(self, e):
        self.closed.emit()
        super().closeEvent(e)


def _menu_target_class():
    """Объект-получатель команд меню: Cocoa вызывает fire: и мы переходим в Python-функцию."""
    import objc
    from Foundation import NSObject

    class ShotterMenuTarget(NSObject):
        @objc.typedSelector(b"v@:@")
        def fire_(self, sender):
            try:
                self.cbs[sender.tag()](sender)
            except Exception:
                log.exception("ошибка в пункте меню")

    return ShotterMenuTarget


class MacStatusItem:
    """Значок и меню в строке меню через NSStatusItem. QSystemTrayIcon на macOS 26 значок не показывает."""

    def __init__(self, icon: QIcon):
        from AppKit import NSImage, NSMenu, NSStatusBar, NSVariableStatusItemLength
        from Foundation import NSData
        pm = icon.pixmap(36, 36)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pm.save(buf, "PNG")
        img = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(bytes(ba), len(ba)))
        img.setSize_((18, 18))
        img.setTemplate_(True)  # подстраивается под тёмный и светлый меню-бар
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.item.button().setImage_(img)
        self.item.button().setToolTip_("Shotter")
        self.menu = NSMenu.alloc().init()
        self.menu.setAutoenablesItems_(False)
        self.target = _menu_target_class().alloc().init()
        self.target.cbs = {}
        self._tag = 0
        self.item.setMenu_(self.menu)

    def add(self, title, callback, checked=None):
        from AppKit import NSMenuItem
        self._tag += 1
        mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "fire:", "")
        mi.setTarget_(self.target)
        mi.setTag_(self._tag)
        self.target.cbs[self._tag] = callback
        if checked is not None:
            mi.setState_(1 if checked else 0)
        self.menu.addItem_(mi)
        return mi

    def separator(self):
        from AppKit import NSMenuItem
        self.menu.addItem_(NSMenuItem.separatorItem())


class App(QObject):
    hotkey = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.settings = QSettings("Shotter", "Shotter")
        self.overlays: list = []
        self.pins: list = []
        self.notch: NotchPanel | None = None
        self.pending = None
        self.scroller: ScrollCapture | None = None  # идёт длинный снимок
        self.tray = None
        self.status = None
        if is_cocoa():
            self._build_native_menu()
        if self.status is None:
            self._build_qt_tray()
        self.hotkey.connect(self.do)
        self._start_hotkey()
        HotkeyEdit.on_record = self._recording
        clean_index()
        prefs.changed.connect(self._prefs_changed)
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: prefs.changed.emit())
        self.set_notch(self.settings.value("notch", True, type=bool))
        if not self.settings.value("onboarded", False, type=bool):
            QTimer.singleShot(1800, self.show_onboarding)
        self._watch_screens()

    def _watch_screens(self):
        changed = lambda *_: self.notch and self.notch.screens_changed()
        app = QGuiApplication.instance()
        for sig in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            sig.connect(changed)
        if is_cocoa():  # приходит и когда экран остался, но сменил место или разрешение; Qt об этом сигналов выше не шлёт
            from AppKit import NSApplicationDidChangeScreenParametersNotification
            from Foundation import NSNotificationCenter, NSOperationQueue
            self._screen_watch = NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
                NSApplicationDidChangeScreenParametersNotification, None, NSOperationQueue.mainQueue(), changed)

    def _build_native_menu(self):
        try:
            st = self.status = MacStatusItem(make_icon())
            self.hk_items = {
                "hk_region": st.add("", lambda mi: self.run("region")),
                "hk_full": st.add("", lambda mi: self.run("full")),
                "hk_ocr": st.add("", lambda mi: self.run("ocr")),
            }
            st.add("Длинный снимок с прокруткой", lambda mi: self.run("scroll"))
            st.separator()
            st.add("Библиотека…", lambda mi: self.show_library())
            st.add("Открыть в редакторе…", lambda mi: self.edit_file())
            st.add("Буфер обмена в редактор", lambda mi: self.edit_clipboard())
            st.add("Текст из буфера обмена", lambda mi: self.ocr_clipboard())
            st.add("График из буфера обмена", lambda mi: self.chart_clipboard())
            st.add("Текст из файла…", lambda mi: self.ocr_file())
            st.separator()
            st.add("Открыть папку со снимками", lambda mi: self.open_dir())
            st.add("Очистить историю…", lambda mi: self.clear_history())
            st.add("Закрыть все закреплённые", lambda mi: self.close_pins())
            st.add("Проверить разрешения…", lambda mi: self.check_access())
            st.separator()
            st.add("Настройки…", lambda mi: self.show_settings())
            st.add("Как пользоваться…", lambda mi: self.show_onboarding())

            def toggle(mi, handler):
                new = mi.state() == 0
                mi.setState_(1 if new else 0)
                handler(new)

            st.add("Панель в вырезе", lambda mi: toggle(mi, self.set_notch),
                   checked=self.settings.value("notch", True, type=bool))
            st.add("Запускать при входе", lambda mi: toggle(mi, set_login_item), checked=LAUNCH_PLIST.exists())
            st.separator()
            st.add("Выход", lambda mi: QApplication.quit())
            log.info("значок в строке меню создан (NSStatusItem)")
        except Exception:
            log.exception("системный значок не создан, пробую Qt")
            self.status = None

    def _build_qt_tray(self):
        self.tray = QSystemTrayIcon(make_icon())
        menu = QMenu()
        self.hk_actions = {
            "hk_region": menu.addAction("", lambda *_: self.run("region")),
            "hk_full": menu.addAction("", lambda *_: self.run("full")),
            "hk_ocr": menu.addAction("", lambda *_: self.run("ocr")),
        }
        menu.addAction("Длинный снимок с прокруткой", lambda *_: self.run("scroll"))
        menu.addSeparator()
        menu.addAction("Библиотека…", self.show_library)
        menu.addAction("Открыть в редакторе…", self.edit_file)
        menu.addAction("Буфер обмена в редактор", self.edit_clipboard)
        menu.addAction("Текст из буфера обмена", self.ocr_clipboard)
        menu.addAction("График из буфера обмена", self.chart_clipboard)
        menu.addAction("Текст из файла…", self.ocr_file)
        menu.addSeparator()
        menu.addAction("Открыть папку со снимками", self.open_dir)
        menu.addAction("Очистить историю…", lambda *_: self.clear_history())
        menu.addAction("Закрыть все закреплённые", self.close_pins)
        menu.addAction("Проверить разрешения…", lambda *_: self.check_access())
        menu.addSeparator()
        menu.addAction("Настройки…", lambda *_: self.show_settings())
        menu.addAction("Как пользоваться…", lambda *_: self.show_onboarding())
        notch_act = menu.addAction("Панель в вырезе")
        notch_act.setCheckable(True)
        notch_act.setChecked(self.settings.value("notch", True, type=bool))
        notch_act.toggled.connect(self.set_notch)
        login_act = menu.addAction("Запускать при входе")
        login_act.setCheckable(True)
        login_act.setChecked(LAUNCH_PLIST.exists())
        login_act.toggled.connect(set_login_item)
        menu.addSeparator()
        menu.addAction("Выход", QApplication.quit)
        self.tray.setContextMenu(menu)
        self.menu = menu
        self.tray.activated.connect(
            lambda r: self.run("region") if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

    def build_chart(self, img):
        """Распознаёт таблицу на картинке и открывает окно с графиком; если таблицы нет, говорит об этом."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            table = build_table(ocr_words(img))
            ds = dataset_from_rows(with_header(table["rows"]), table["title"]) if table else None
        except Exception:
            log.exception("не удалось построить график")
            ds = None
        finally:
            QApplication.restoreOverrideCursor()
        if ds is None:
            self.notify("Не нашёл таблицу с числами. Выделите область, где есть подписи и числа")
            return
        log.info("график: %d категорий, %d рядов", len(ds["categories"]), len(ds["series"]))
        w = ChartWindow(self, ds)
        self._track("chart_wins", w)
        w.show()
        w.raise_()
        activate_app()
        w.activateWindow()

    def chart_path(self, path):
        self.build_chart(load_image(path))

    def chart_clipboard(self):
        img = clipboard_image()
        if img.isNull():
            self.notify("В буфере обмена нет изображения. Скопируйте скриншот с таблицей и повторите")
        else:
            self.build_chart(img)

    def pin_image(self, img):
        """Закрепляет готовую картинку (например, график) по центру экрана."""
        w = min(820.0, img.width() / 2)
        h = w * img.height() / img.width()
        c = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).geometry().center()
        self._pin(img, QRect(int(c.x() - w / 2), int(c.y() - h / 2), int(w), int(h)), img.width() / w)

    def show_library(self):
        if getattr(self, "library", None) is None:
            self.library = LibraryWindow(self)
        self.library.show()
        self.library.raise_()
        activate_app()
        self.library.activateWindow()

    def clear_history(self):
        """Очистка истории с подтверждением."""
        files = recent_history(1_000_000)
        if not files:
            self.notify("История уже пуста")
            return
        texts = sum(f.endswith(".txt") for f in files)
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Shotter")
        box.setText("Очистить историю?")
        box.setInformativeText(
            f"Снимков: {len(files) - texts}, распознанных текстов: {texts}. Они переместятся в Корзину одной папкой, "
            "оттуда их можно вернуть. Файлы, которые вы сохранили сами, останутся на месте.")
        yes = box.addButton("Очистить", QMessageBox.ButtonRole.DestructiveRole)
        no = box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        activate_app()
        box.exec()
        if box.clickedButton() is not yes:
            return
        n = clear_history()
        log.info("очистка истории: %s", n)
        lib = getattr(self, "library", None)
        if n and lib is not None:
            lib.index.clear()
            lib.thumbs.clear()
            if lib.isVisible():
                lib.reload()
        msg = "Не удалось очистить историю" if n is None else "История очищена"
        if self.notch:
            self.notch.shelf = [f for f in self.notch.shelf if Path(f).exists()]  # картинки с полки могли лежать в истории
            self.notch.refresh()
        if self.notch and self.notch.isVisible():
            self.notch.flash(msg)
        else:
            self.notify(msg)

    def copy_history(self, path):
        """Копирует запись из истории: картинку как изображение, текст как текст."""
        if path.endswith(".txt"):
            QGuiApplication.clipboard().setText(read_text_file(path))
            self.pending = ("Текст скопирован", path)
        else:
            QGuiApplication.clipboard().setImage(QImage(path))
            self.pending = ("Скопировано", path)
        self._deliver()

    def show_onboarding(self):
        if getattr(self, "onboarding", None) is None or not self.onboarding.isVisible():
            self.onboarding = OnboardingWindow(self)
        self.onboarding.show()
        self.onboarding.raise_()
        activate_app()
        self.onboarding.activateWindow()

    def restart(self):
        """Перезапуск нужен после выдачи доступа к записи экрана."""
        exe = Path(sys.executable)
        if getattr(sys, "frozen", False) and exe.parents[2].suffix == ".app":
            cmd = f'sleep 1; open "{exe.parents[2]}"'
        else:
            cmd = f'sleep 1; "{sys.executable}" "{Path(__file__).resolve()}"'
        subprocess.Popen(["/bin/sh", "-c", cmd])
        QApplication.quit()

    def _track(self, attr, w):
        """Держит ссылку на открытое окно; закрытые удаляет Qt, обращаться к ним уже нельзя."""
        def prune(*_):
            setattr(self, attr, [x for x in getattr(self, attr, []) if not sip.isdeleted(x)])

        prune()
        getattr(self, attr).append(w)
        w.destroyed.connect(prune)

    def show_text(self, text, codes=()):
        w = TextResultWindow(text, codes)
        self._track("text_wins", w)
        w.show()
        w.raise_()
        activate_app()
        w.activateWindow()

    def recognize(self, img):
        """Распознаёт текст на готовой картинке: копирует, сохраняет в историю и показывает в окне."""
        if img.isNull():
            self.notify("Не удалось прочитать изображение")
            return
        text, codes = read_image(img)
        if not text and not codes:
            self.notify("Не удалось распознать текст" if text is None else "Текст не найден")
            return
        deliver_text(text, codes)
        log.info("распознан текст: %d симв., QR-кодов: %d", len(text or ""), len(codes))
        self.show_text(text or "", codes)
        if self.notch and self.notch.mode == "full":
            self.notch.refresh()

    def edit_image(self, img):
        """Готовая картинка в редакторе. Результат уходит в историю новым снимком, исходный остаётся как был."""
        if self.overlays or self.scroller:
            self.notify("Сначала закройте открытый снимок")
            return
        if img.isNull():
            self.notify("Не удалось прочитать изображение")
            return
        scr = self._screen()
        host = EditorHost(img, scr)
        self._wire(host.overlay)
        self.overlays.append((host.overlay, scr))
        if self.notch:
            self.notch.hide()
        host.show()
        mac_prepare_window(host, scr.geometry(), activate=True)
        host.raise_()
        host.activateWindow()
        host.start()
        log.info("картинка в редакторе: %dx%d", img.width(), img.height())

    def edit_path(self, path):
        self.edit_image(load_image(path))

    def edit_clipboard(self):
        img = clipboard_image()
        if img.isNull():
            self.notify("В буфере обмена нет изображения. Скопируйте картинку и повторите")
        else:
            self.edit_image(img)

    def edit_file(self):
        activate_app()
        path, _ = QFileDialog.getOpenFileName(None, "Выберите изображение", str(Path.home() / "Desktop"), IMAGE_FILES)
        if path:
            self.edit_path(path)

    def ocr_path(self, path):
        self.recognize(load_image(path))

    def ocr_clipboard(self):
        img = clipboard_image()
        if img.isNull():
            self.notify("В буфере обмена нет изображения. Скопируйте скриншот и повторите")
        else:
            self.recognize(img)

    def ocr_file(self):
        activate_app()
        path, _ = QFileDialog.getOpenFileName(None, "Выберите изображение с текстом", str(Path.home() / "Desktop"),
                                              IMAGE_FILES)
        if path:
            self.recognize(load_image(path))

    def notify(self, msg):
        if self.tray:
            self.tray.showMessage("Shotter", msg)
        else:  # системное уведомление без внешних зависимостей
            subprocess.Popen(["osascript", "-e",
                              f"display notification {json.dumps(msg, ensure_ascii=False)} with title \"Shotter\""])

    def _start_hotkey(self):
        self._hk_state = (prefs.hk_region, prefs.hk_full, prefs.hk_ocr)
        titles = {"hk_region": "Выделить область", "hk_full": "Весь экран", "hk_ocr": "Распознать текст"}
        for attr in ("hk_region", "hk_full", "hk_ocr"):
            hint = pretty_hotkey(getattr(prefs, attr))
            if self.status:
                self.hk_items[attr].setTitle_(f"{titles[attr]}   {hint}")
            else:
                self.hk_actions[attr].setText(f"{titles[attr]}\t{hint}")
        if not is_cocoa():
            return
        if not hasattr(self, "_carbon"):
            # выходим из обработчика Carbon, прежде чем открывать окна
            self._carbon = CarbonHotkeys(lambda name: QTimer.singleShot(0, lambda: self.do(name)))
        errors = self._carbon.set({prefs.hk_region: "region", prefs.hk_full: "full", prefs.hk_ocr: "ocr"})
        log.info("хоткеи зарегистрированы, ошибки: %s", errors)
        if errors:
            bad = ", ".join(pretty_hotkey(c) for c in errors)
            self.notify(f"Сочетание уже занято другим приложением: {bad}. Выберите другое в настройках.")

    def _recording(self, on):
        if not hasattr(self, "_carbon"):
            return
        if on:
            self._carbon.set({})
        else:
            self._start_hotkey()

    def _prefs_changed(self):
        if self._hk_state != (prefs.hk_region, prefs.hk_full, prefs.hk_ocr):
            self._start_hotkey()

    def set_notch(self, on):
        self.settings.setValue("notch", on)
        if on and not self.notch:
            cbs = {k: (lambda k=k: self.run(k)) for k in ("region", "full", "timer", "ocr")}
            cbs["settings"] = self.show_settings
            cbs["ocr_path"] = self.ocr_path
            cbs["edit_path"] = self.edit_path
            cbs["chart_path"] = self.chart_path
            cbs["library"] = self.show_library
            self.notch = NotchPanel(cbs)
            self.notch.show()
            mac_prepare_window(self.notch, self.notch._target(), level=1001)
            QTimer.singleShot(500, self.notch.drop_in)
        elif not on and self.notch:
            self.notch.hide()
            self.notch.deleteLater()
            self.notch = None

    def show_settings(self):
        if not hasattr(self, "settings_win"):
            self.settings_win = SettingsWindow()
        self.settings_win.show()
        self.settings_win.raise_()
        self.settings_win.activateWindow()
        if sys.platform == "darwin":
            try:
                from AppKit import NSApplication
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                pass

    def run(self, kind):
        """Запуск с задержкой, чтобы успели скрыться меню и раскрытая панель."""
        QTimer.singleShot(3000 if kind == "timer" else 250, lambda: self.do("region" if kind == "timer" else kind))

    def do(self, kind):
        if self.scroller:  # любое сочетание во время длинного снимка завершает его
            self.scroller.finish()
            return
        {"region": self.capture, "full": self.capture_full, "ocr": lambda: self.capture(ocr=True),
         "scroll": lambda: self.capture(scroll=True)}[kind]()

    def _screen(self):
        return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()

    def _access_ok(self):
        """Без разрешения macOS отдаёт только обои. Говорим об этом явно и даём способы выхода."""
        if mac_has_screen_access():
            return True
        log.warning("нет доступа к записи экрана (приложение: %s)", sys.executable)
        mac_request_screen_access()
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Shotter")
        box.setText("Нет доступа к записи экрана")
        box.setInformativeText(
            "Без него macOS отдаёт только обои вместо снимка.\n\n"
            "Если Shotter в списке «Запись экрана» уже включён, запись в системе осталась от прежней "
            "версии приложения. Нажмите «Сбросить разрешение», откройте Shotter снова, разрешите запись "
            "экрана и перезапустите приложение, когда macOS предложит.")
        open_btn = box.addButton("Открыть настройки", QMessageBox.ButtonRole.AcceptRole)
        reset_btn = box.addButton("Сбросить разрешение", QMessageBox.ButtonRole.DestructiveRole)
        force_btn = box.addButton("Всё равно снять", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        if is_cocoa():
            try:
                from AppKit import NSApplication
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                pass
        box.exec()
        clicked = box.clickedButton()
        if clicked is open_btn:
            subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"])
        elif clicked is reset_btn:
            r = subprocess.run(["tccutil", "reset", "ScreenCapture", "com.shotter.app"], capture_output=True, text=True)
            log.info("сброс разрешения записи экрана: код %s %s", r.returncode, r.stderr.strip())
            QMessageBox.information(None, "Shotter", "Разрешение сброшено. Приложение закроется: откройте его "
                                                      "снова и разрешите запись экрана.")
            QApplication.quit()
        return clicked is force_btn

    def check_access(self):
        if mac_has_screen_access():
            QMessageBox.information(None, "Shotter", "Запись экрана разрешена, снимки должны работать.")
        else:
            self._access_ok()

    def _hide_notch(self, retry):
        """Раскрытая панель или уведомление попали бы в снимок: прячем и снимаем, когда экран обновится."""
        if not self.notch or not self.notch.isVisible() or self.notch.mode == "collapsed":
            return False
        self.notch._set_mode("collapsed", animate=False)
        self.notch.hide()
        QTimer.singleShot(120, retry)
        return True

    def _wire(self, ov):
        ov.done.connect(self._cleared)
        ov.result.connect(lambda msg, path: setattr(self, "pending", (msg, path)))
        ov.pinned.connect(self._pin)
        ov.share_requested.connect(self._share)
        ov.chart_requested.connect(self.build_chart)
        ov.text_ready.connect(self.show_text)
        ov.scroll_requested.connect(self._start_scroll)

    def _start_scroll(self, rect):
        if rect.height() < 120:
            self.pending = ("Для длинного снимка\nвыделите область повыше", "")
            return
        screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
        self.scroller = ScrollCapture(screen, rect)
        self.scroller.finished.connect(self._scroll_done)
        front = getattr(self, "_front", None)
        if front is not None:  # страницу можно листать и клавишами
            QTimer.singleShot(60, lambda: front.activateWithOptions_(0))
        QTimer.singleShot(300, self.scroller.start)  # окно выделения должно уйти с экрана
        log.info("длинный снимок: область %s", self.scroller.rect.getRect())

    def _scroll_done(self, img):
        self.scroller = None
        if img.isNull():
            self._deliver()
        else:
            log.info("длинный снимок готов: %dx%d", img.width(), img.height())
            QTimer.singleShot(0, lambda: self.edit_image(img))

    def capture(self, ocr=False, scroll=False):
        """На каждом мониторе своё окно со снимком, закрывается любое, закрываются все."""
        if self.overlays:
            return
        if not self._access_ok():
            return
        if self._hide_notch(lambda: self.capture(ocr, scroll)):
            return
        self._front = front_app()  # до показа своих окон: длинный снимок вернёт ему фокус
        current = self._screen()
        log.info("захват области, экранов: %d, ocr=%s, доступ: %s", len(QGuiApplication.screens()), ocr,
                 mac_has_screen_access())
        shots = [(scr, scr.grabWindow(0)) for scr in QGuiApplication.screens()]  # снимаем всё до показа окон
        windows = visible_windows()
        for scr, shot in shots:
            ov = Overlay(shot, scr.geometry(), ocr_mode=ocr, scroll_mode=scroll)
            ov.set_windows(windows)
            self._wire(ov)
            self.overlays.append((ov, scr))
        if self.notch:
            self.notch.hide()
        for ov, scr in self.overlays:
            ov.show()
            mac_prepare_window(ov, scr.geometry(), activate=scr is current)
            ov.raise_()
            if scr is current:
                ov.activateWindow()
        log.info("окна выделения: %s", [(ov.isVisible(), ov.geometry().getRect()) for ov, _ in self.overlays])

    def _pin(self, img, rect, dpr):
        w = PinWindow(img, rect, dpr)
        self.pins.append(w)
        w.closed.connect(lambda w=w: self.pins.remove(w) if w in self.pins else None)
        w.show()
        mac_prepare_window(w, rect, level=25, shadow=True)
        log.info("закреплён снимок %sx%s", rect.width(), rect.height())

    def _share(self, path):
        """Меню «Поделиться» привязывается к невидимому якорю у курсора: сам оверлей к этому моменту закрыт."""
        if not is_cocoa():
            return
        try:
            import objc
            from AppKit import NSSharingServicePicker
            from Foundation import NSURL
            pos = QCursor.pos()
            anchor = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                             | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
            anchor.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            anchor.setGeometry(pos.x(), pos.y(), 4, 4)
            anchor.show()
            mac_prepare_window(anchor, anchor.geometry(), level=1004)
            view = objc.objc_object(c_void_p=int(anchor.winId()))
            picker = NSSharingServicePicker.alloc().initWithItems_([NSURL.fileURLWithPath_(path)])
            picker.showRelativeToRect_ofView_preferredEdge_(view.bounds(), view, 1)
            self._share_refs = (anchor, picker)
            QTimer.singleShot(120_000, lambda: setattr(self, "_share_refs", None))
            log.info("меню «Поделиться» открыто")
        except Exception:
            log.exception("не удалось открыть меню «Поделиться»")
            self.notify("Не удалось открыть меню «Поделиться»")

    def close_pins(self):
        for w in list(self.pins):
            w.close()

    def capture_full(self):
        if self.overlays:
            return
        if not self._access_ok():
            return
        if self._hide_notch(self.capture_full):
            return
        log.info("снимок всего экрана")
        img = self._screen().grabWindow(0).toImage()
        if self.notch:
            self.notch.show()
        kinds = prefs.blur_kinds() if prefs.auto_blur else set()
        if not kinds:
            self._full_done(img, [], False)
            return

        job, poll = ScanJob(img, kinds, QRect()), QTimer(self, interval=40)  # на большом экране проверка идёт секунды

        def tick():
            if job.ready():
                poll.stop()
                poll.deleteLater()
                self._full_done(img, job.boxes, job.failed)

        poll.timeout.connect(tick)
        poll.start()

    def _full_done(self, img, boxes, failed):
        if boxes:
            img = hide_boxes(img, boxes)
        path = save_history(img)
        QGuiApplication.clipboard().setImage(img)
        self.pending = ("Экран скопирован" + ("\nданные не проверены" if failed else ""), path)
        if self.overlays:
            return  # уже открыто выделение: уведомление покажем, когда оно закроется
        self._deliver()

    def _cleared(self):
        if not self.overlays:
            return
        overlays, self.overlays = self.overlays, []
        for ov, _ in overlays:
            if ov is not self.sender():
                ov.close()
        self._deliver()

    def _deliver(self):
        lib = getattr(self, "library", None)
        if lib is not None and lib.isVisible():  # новый снимок сразу виден в открытой библиотеке
            lib.reload()
        if self.scroller:  # панель выреза могла бы попасть в длинный снимок
            return
        if self.notch:
            self.notch.show()
        if self.pending:
            msg, path = self.pending
            self.pending = None
            if self.notch:
                self.notch.flash(msg, path)
            else:
                self.notify(msg)

    def open_dir(self):
        folder = next((d for d in (prefs.quick_dir, str(SAVE_DIR)) if make_dir(d)), None)
        if folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        else:
            self.notify("Папка со снимками недоступна")


TOOLTIP_CSS = ("QToolTip{background:#262628;color:#f5f5f7;border:1px solid rgba(255,255,255,0.18);"
               "border-radius:8px;padding:6px 10px;font-size:12px;}")


def main():
    log_file = Path.home() / "Library" / "Logs" / "Shotter.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=str(log_file), level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    # необработанная ошибка в слоте PyQt6 по умолчанию роняет приложение: пишем в лог и живём дальше
    sys.excepthook = lambda t, v, tb: log.error("необработанная ошибка", exc_info=(t, v, tb))
    log.info("запуск Shotter")
    app = QApplication(sys.argv)
    app.setStyleSheet(TOOLTIP_CSS)  # подсказки при наведении: тёмные, со скруглением, как остальной интерфейс
    app.setQuitOnLastWindowClosed(False)
    mac_request_screen_access()
    keep = App()  # noqa: F841
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
