"""Снимок, закреплённый поверх окон."""
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QPointF, QRect, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PyQt6.QtWidgets import QFileDialog, QMessageBox, QWidget

from .config import FORMATS, prefs
from .files import write_image
from .widgets import PopupMenu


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
