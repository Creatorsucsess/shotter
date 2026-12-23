"""Окно графика."""
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtGui import QGuiApplication, QPixmap
from PyQt6.QtWidgets import (QButtonGroup, QCheckBox, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QPushButton, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem,
                             QVBoxLayout, QWidget)

from .charts import dataset_from_rows, render_chart
from .config import FORMATS, prefs
from .files import save_history, write_image
from .theme import fit_window, is_dark, style_window, ui_css
from .widgets import Muted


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
