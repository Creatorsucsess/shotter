"""Общие элементы интерфейса: кнопки, панели, строки, меню."""
from PyQt6.QtCore import QPointF, QRectF, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QToolButton, QVBoxLayout,
                             QWidget)

from .config import BACKDROPS, WINDOWS, prefs
from .hotkeys import hotkey_from_event, pretty_hotkey
from .icons import draw_icon
from .mac import mac_glass, mac_prepare_window, mac_set_appearance
from .theme import BRAND_A, BRAND_B, KEY_CSS, KEY_REC_CSS, fg_color, glass_tint, is_dark, muted_color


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
            self._show("Добавь Ctrl, Alt или Win" if WINDOWS else "Добавь ⌘, ⌃ или ⌥")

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
        if not (WINDOWS and self.TITLED):  # окно Windows с заголовком прозрачным быть не может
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
