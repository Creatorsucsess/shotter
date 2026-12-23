"""Окно выделения области и редактор снимка."""
import threading
from datetime import datetime
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QImage, QPainter, QPainterPath, QPen,
                         QPixmap)
from PyQt6.QtWidgets import (QApplication, QColorDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QVBoxLayout, QWidget)

from .config import (BACKDROPS, FORMATS, HANDLES, HANDLE_CURSORS, PALETTE, TOOLS, TOOL_KEYS, TWO_POINT, WIDTHS,
                     WINDOWS, log, prefs)
from .drawing import (Ann, TEXT_STYLES, _overlap, ann_hit, ann_rect, ann_sig, beautify, constrain, copy_ann,
                      draw_anns, text_font, with_title)
from .files import make_dir, save_history, write_image
from .hotkeys import physical_key
from .mac import mac_prepare_window
from .sensitive import find_sensitive
from .system import CTRL
from .theme import BRAND_A, BRAND_B, contrast
from .vision import ScanError, deliver_text, read_image
from .widgets import Btn, Chip, Dot, EscLineEdit, PopupMenu, Sep, ToolRail, Toolbar, _LIVE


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
        for kind, _label, tip in TOOLS:
            b = Btn(kind, tip=tip, size=32)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=kind: self._set_tool(k))
            self.tool_btns[kind] = b
        self._tools_grid = self._rail_grid(rl)
        rl.addWidget(Sep(), 0, Qt.AlignmentFlag.AlignHCenter)
        self.width_btns = {}
        for w in WIDTHS:
            b = Btn("thick", tip=f"Толщина {w} px", size=30)
            b.value = w
            b.setCheckable(True)
            b.setChecked(w == self.pen_w)
            b.clicked.connect(lambda _=False, v=w: self._set_width(v))
            self.width_btns[w] = b
        self.style_btn = self._action("text_outline", "", "", self._next_text_style, size=30)
        self._widths_grid = self._rail_grid(rl)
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
        self._undo_grid = self._rail_grid(rl)
        self._undo_btns = [self._action("undo", "", f"Отменить ({CTRL}+Z)", self.undo, size=32),
                           self._action("redo", "", f"Повторить ({CTRL}+Shift+Z)", self.redo, size=32)]
        self._rail_cols = 0
        self._arrange_rail(1)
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
            *([] if WINDOWS else [("share", "Поделиться…", self.share)]),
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
            self.save_btn.setToolTip(f"Сохранить в {FORMATS[prefs.fmt][0]} ({CTRL}+S)")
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

    @staticmethod
    def _rail_grid(column):
        grid = QGridLayout()
        grid.setSpacing(2)
        column.addLayout(grid)
        return grid

    def _arrange_rail(self, cols):
        """Боковая панель в один столбец, а на низком экране в два."""
        if cols == self._rail_cols:
            return
        self._rail_cols = cols
        for grid, btns in ((self._tools_grid, [self.select_btn] + [self.tool_btns[t[0]] for t in TOOLS]),
                           (self._widths_grid, [*self.width_btns.values(), self.style_btn]),
                           (self._undo_grid, self._undo_btns)):
            for i, b in enumerate(btns):
                grid.addWidget(b, i // cols, i % cols, Qt.AlignmentFlag.AlignCenter)
        self.rail.layout().activate()

    def _layout_panels(self):
        """Места для нижней и боковой панелей (в координатах оверлея). Панели не должны перекрываться,
        даже если выделение маленькое: нижняя панель сдвигается вправо от боковой, а при нехватке места
        боковая переезжает левее нижней."""
        self.toolbar.adjustSize()
        self._arrange_rail(1)
        self.rail.adjustSize()
        if self.rail.height() + 16 > self._bounds().height():
            self._arrange_rail(2)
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
        name = physical_key(e)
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
