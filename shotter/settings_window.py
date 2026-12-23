"""Окно настроек."""
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout,
                             QHBoxLayout, QLabel, QPushButton, QScrollArea, QSlider, QStackedWidget, QVBoxLayout,
                             QWidget)

from .config import BACKDROPS, FORMATS, KIND_LABELS, WINDOWS, prefs
from .drawing import _BLUR_CACHE
from .system import CTRL
from .theme import top_gap, ui_css
from .widgets import Card, GlassWindow, HotkeyEdit, Muted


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
        tab_row.setContentsMargins(22, top_gap(44), 22, 0)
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
            ("Что делать после выделения", self.after, "С Alt откроется редактор" if WINDOWS else "С ⌥ откроется редактор"),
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
            ("Качество", self._box(self.quality, self.q_val), "Для JPEG и WebP" if WINDOWS else "Для JPEG, HEIC и WebP"),
            ("Папка", self._box(self.dir_lbl, pick), ""),
            ("Спрашивать, куда сохранять", self.ask, "Иначе сохранится сразу в папку"),
        ])

        self.glass = QSlider(Qt.Orientation.Horizontal)
        self.glass.setRange(0, 100)
        self.glass.setMinimumWidth(120)
        self.glass.valueChanged.connect(lambda v: setattr(prefs, "glass", v))
        root = roots["Снимок"]
        glass_row = self._box(self._hint("матовое"), self.glass, self._hint("прозрачное"))
        if WINDOWS:
            glass_row.setParent(self)
            glass_row.hide()
        else:
            self._section(root, "Внешний вид", [
                ("Прозрачность стекла", glass_row, "Тема и прозрачность берутся из системных настроек", True),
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
        quit_btn.setToolTip(f"{CTRL}+Q")
        quit_btn.clicked.connect(QApplication.quit)
        foot = QHBoxLayout()
        foot.setContentsMargins(22, 8, 22, 18)
        foot.addStretch(1)
        foot.addWidget(quit_btn)
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=QApplication.quit)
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
