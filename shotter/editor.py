"""Готовая картинка в редакторе."""
import math

from PyQt6.QtCore import QPoint, QRect, QSize, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QFrame, QScrollArea, QWidget

from .overlay import Overlay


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
