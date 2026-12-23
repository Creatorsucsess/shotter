"""Длинный снимок с прокруткой."""
import collections
import math

from PyQt6.QtCore import QObject, QRectF, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QPainter, QPen
from PyQt6.QtWidgets import QHBoxLayout, QWidget

from .editor import EditorHost
from .mac import mac_prepare_window
from .theme import BRAND_B
from .widgets import Btn, Muted, Toolbar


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
