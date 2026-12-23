"""Библиотека снимков."""
import collections
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QRect, QRectF, QSize, QTimer, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPainter, QPainterPath, QPen, QPixmap,
                         QShortcut)
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                             QPushButton, QVBoxLayout, QWidget)

from .config import HISTORY_KEEP, WINDOWS
from .files import load_index, read_text_file, recent_history, save_index, trash
from .system import FILES, reveal
from .theme import BRAND_A, fit_window, style_window, ui_css
from .vision import ocr_file_text
from .widgets import Btn, Muted, PopupMenu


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
        entries += [("open", "Открыть в «Просмотре»" if path.endswith(".png") and not WINDOWS else "Открыть", lambda: self._open(path)),
                    ("folder", f"Показать в {FILES}", lambda: reveal(path)),
                    None, ("trash", "В Корзину", lambda: self._delete(path), True)]
        PopupMenu(entries).popup(self.list.mapToGlobal(pos))
