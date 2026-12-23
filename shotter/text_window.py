"""Окно распознанного текста и перевод."""
import html
import json
import sys
from pathlib import Path

from PyQt6.QtCore import QObject, QProcess, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PyQt6.QtWidgets import QHBoxLayout, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from .config import LAUNCHER, WINDOWS, log
from .theme import fit_window, style_window, ui_css
from .vision import is_link
from .widgets import Muted


class Translator(QObject):
    """Перевод на устройстве системным Translation (macOS 26). Он доступен только из Swift, поэтому работает
    отдельная программа рядом с приложением; в сеть текст не уходит. Языки macOS докачивает сама, спросив разрешения."""
    done = pyqtSignal(str, str)  # (перевод, "") или ("", что пошло не так)
    ERRORS = {"unsupported": "macOS не умеет переводить с этого языка", "cancelled": "Перевод отменён: языки не скачаны",
              "old": "Для перевода на устройстве нужна macOS 26", "empty": "Нечего переводить"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None

    @staticmethod
    def program():
        here = Path(sys.executable).parent if getattr(sys, "frozen", False) else LAUNCHER.parent / "build"
        path = here / "shotter-translate"
        return str(path) if path.exists() else ""

    def run(self, text):
        self.stop()
        program = self.program()
        if not program:
            self.done.emit("", "Перевод недоступен в этой сборке")
            return
        p = self.proc = QProcess(self)
        p.finished.connect(lambda *_: self._finished(p))
        p.errorOccurred.connect(lambda err: self._failed(p, err))
        p.start(program, [])
        p.write(json.dumps({"text": text}).encode())
        p.closeWriteChannel()

    def _failed(self, p, err):
        if err == QProcess.ProcessError.FailedToStart and p is self.proc:
            self.proc = None
            log.error("переводчик не запустился: %s", p.errorString())
            self.done.emit("", "Не удалось запустить перевод")

    def _finished(self, p):
        if p is not self.proc:
            return
        self.proc = None
        try:
            answer = json.loads(bytes(p.readAllStandardOutput()).decode())
        except ValueError:
            answer = {"error": "crash"}
        if answer.get("text"):
            self.done.emit(answer["text"], "")
            return
        err = answer.get("error", "")
        log.warning("перевод не удался: %s", err)
        self.done.emit("", self.ERRORS.get(err, "Не удалось перевести"))

    def stop(self):
        p, self.proc = self.proc, None
        if p is not None:
            p.kill()
            p.waitForFinished(500)


class CodeRow(QWidget):
    """Содержимое QR-кода: целиком в подсказке, чтобы ссылку можно было проверить до перехода."""

    def __init__(self, code, copy):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        label = Muted("QR: " + " ".join(code.split()), 13, elide=True)
        label.setToolTip(html.escape(code[:600]))
        lay.addWidget(label, 1)
        link = is_link(code)
        b = QPushButton("Копировать ссылку" if link else "Копировать")
        b.clicked.connect(lambda: copy(code))
        lay.addWidget(b)
        if link:
            go = QPushButton("Открыть")
            go.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(code)))
            lay.addWidget(go)


class TextResultWindow(QWidget):
    """Окно с распознанным текстом: можно поправить, скопировать целиком или частями."""

    def __init__(self, text, codes=()):
        text = text or "\n".join(codes)  # на снимке один QR-код: показываем его содержимое
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.WindowTitleHint
                         | Qt.WindowType.WindowCloseButtonHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("Распознанный текст")
        self.setStyleSheet(ui_css())  # стиль до создания элементов: размеры считаются уже с ним
        self.resize(580, 380)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        self.edit = QPlainTextEdit(text)
        self.edit.document().setDocumentMargin(14)
        f = self.edit.font()
        f.setPixelSize(14)
        self.edit.setFont(f)
        lay.addWidget(self.edit, 1)
        for code in list(codes)[:4]:
            lay.addWidget(CodeRow(code, self._copy_code))
        row = QHBoxLayout()
        self.info = Muted(self._counts(text), 12, elide=True)
        row.addWidget(self.info, 1)
        self.original = None  # текст до перевода; None: на экране оригинал
        self.translator = Translator(self)
        self.translator.done.connect(self._translated)
        self.tr_btn = QPushButton("Перевести")
        self.tr_btn.setToolTip("Перевод на этом Mac, без интернета. С русского на английский, с остальных на русский")
        self.tr_btn.clicked.connect(self._translate)
        row.addWidget(self.tr_btn)
        self.tr_btn.setVisible(not WINDOWS)  # переводчика, работающего на устройстве, в Windows нет
        copy = QPushButton("Копировать всё")
        copy.setDefault(True)
        copy.clicked.connect(self._copy)
        close = QPushButton("Закрыть")
        close.clicked.connect(self.close)
        row.addWidget(copy)
        row.addWidget(close)
        lay.addLayout(row)
        QShortcut(QKeySequence("Esc"), self, activated=self.close)
        self.edit.textChanged.connect(lambda: self.info.setText(self._counts(self.edit.toPlainText())))
        style_window(self)
        fit_window(self)

    @staticmethod
    def _counts(text):
        return f"{len(text)} симв., {len(text.split())} слов. Уже скопировано в буфер обмена"

    def _copy(self):
        QGuiApplication.clipboard().setText(self.edit.toPlainText())
        self.info.setText("Скопировано")

    def _copy_code(self, code):
        QGuiApplication.clipboard().setText(code)
        self.info.setText("Ссылка скопирована" if is_link(code) else "Скопировано")

    def _translate(self):
        if self.original is not None:  # уже переведено: возвращаем оригинал
            text, self.original = self.original, None
            self.edit.setPlainText(text)
            self.tr_btn.setText("Перевести")
            self.info.setText("Оригинал")
            return
        if self.edit.toPlainText().strip():
            self.tr_btn.setEnabled(False)
            self.edit.setReadOnly(True)  # иначе правки, сделанные за время перевода, пропали бы
            self.info.setText("Перевожу…")
            self.translator.run(self.edit.toPlainText())

    def _translated(self, text, error):
        self.tr_btn.setEnabled(True)
        self.edit.setReadOnly(False)
        if error:
            self.info.setText(error)
            return
        self.original = self.edit.toPlainText()
        self.edit.setPlainText(text)
        self.tr_btn.setText("Оригинал")
        self.info.setText("Переведено на этом Mac")

    def closeEvent(self, e):
        self.translator.stop()
        super().closeEvent(e)
