"""Панель в вырезе экрана."""
import html
import subprocess
from pathlib import Path

from PyQt6.QtCore import QEasingCurve, QMimeData, QPropertyAnimation, QRect, QRectF, QTimer, QUrl, Qt
from PyQt6.QtGui import (QColor, QDesktopServices, QDrag, QFont, QFontMetrics, QGuiApplication, QImage, QPainter,
                         QPainterPath, QPen, QPixmap)
from PyQt6.QtWidgets import QLabel, QWidget

from .config import log
from .files import clean_index, read_text_file, recent_history, save_history, trash
from .mac import mac_frame, mac_set_frame, notch_place
from .theme import BRAND_A, LBL_CSS
from .widgets import Btn, PopupMenu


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
