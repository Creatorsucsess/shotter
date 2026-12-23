"""Цвета, стили и общий вид окон."""
import tempfile
import weakref
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPen, QPixmap, QPolygonF

from .config import WINDOWS, prefs
from .mac import reduce_transparency


def is_dark():
    """Тема строго как в системе (и меняется вместе с ней)."""
    return QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light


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


def top_gap(px):
    """Отступ сверху: на macOS содержимое заходит под прозрачный заголовок окна, в Windows заголовок отдельный."""
    return px - 30 if WINDOWS else px


def muted_color():
    """Вторичный текст: как secondaryLabel в macOS, но плотнее (контраст >= 4.5:1 на тонировке стекла)."""
    return QColor(235, 235, 245, 178) if is_dark() else QColor(60, 60, 67, 190)


def glass_tint():
    alpha = 255 if reduce_transparency() else int(255 * (0.55 + 0.40 * (1 - prefs.glass / 100)))
    return QColor(28, 28, 30, alpha) if is_dark() else QColor(246, 246, 248, alpha)


BRAND_A, BRAND_B = "#1a6df0", "#0a5fd6"  # фирменный синий; белый текст на нём читается (контраст 4.7 и 5.8 : 1)

KEY_CSS = ("QPushButton{background:rgba(128,128,128,0.22);border:none;border-radius:7px;padding:0 12px;"
           "font-size:13px;font-weight:600;min-width:84px;min-height:30px;max-height:30px;}"
           "QPushButton:hover{background:rgba(128,128,128,0.36);}")
KEY_REC_CSS = KEY_CSS + "QPushButton{background:#1a6df0;color:white;}"


def contrast(color):
    """Чёрный или белый: что лучше читается рядом с этим цветом."""
    lum = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
    return QColor("black") if lum > 150 else QColor("white")


BTN_CSS = ("QToolButton{background:rgba(255,255,255,0.11);color:#f5f5f7;border:none;border-radius:9px;"
           "font-size:12px;font-weight:600;}"
           "QToolButton:hover{background:rgba(255,255,255,0.22);}"
           "QToolButton:pressed{background:rgba(255,255,255,0.30);}")
ACCENT_CSS = "QToolButton{background:#0a84ff;} QToolButton:hover{background:#3395ff;}"
LBL_CSS = "color:#a1a1a6;background:transparent;"  # 8.2:1 на чёрном

TOOLTIP_CSS = ("QToolTip{background:#262628;color:#f5f5f7;border:1px solid rgba(255,255,255,0.18);"
               "border-radius:8px;padding:6px 10px;font-size:12px;}")
