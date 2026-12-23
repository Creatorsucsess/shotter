"""Знакомство при первом запуске."""
import subprocess

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .config import NOTCH_NAME, WINDOWS, prefs
from .mac import mac_has_screen_access
from .settings_window import SettingsWindow
from .system import login_item_on, set_login_item
from .theme import is_dark, top_gap, ui_css
from .widgets import GlassWindow, HotkeyEdit, Muted


class OnboardingWindow(GlassWindow):
    """Первое знакомство: доступ к записи экрана, хоткеи, вырез и автозапуск на одном экране."""
    RADIUS = 0
    MATERIAL = 7
    TITLED = True

    def __init__(self, app):
        super().__init__(Qt.WindowType.Window | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowCloseButtonHint)
        self.app = app
        self.setWindowTitle("Добро пожаловать в Shotter")
        self.setStyleSheet(ui_css())  # стиль до создания элементов: размеры считаются уже с ним
        root = QVBoxLayout(self)
        root.setContentsMargins(26, top_gap(48), 26, 22)
        root.setSpacing(6)
        head = QLabel("Shotter готов к работе")
        f = head.font()
        f.setPixelSize(22)
        f.setBold(True)
        head.setFont(f)
        root.addWidget(head)
        root.addWidget(Muted("Пара шагов, и снимки работают одним сочетанием клавиш", 13))

        self.status = QLabel()
        open_btn = QPushButton("Настройки…")
        open_btn.clicked.connect(lambda: subprocess.run(
            ["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"]))
        restart_btn = QPushButton("Перезапустить")
        restart_btn.setToolTip("Разрешение начинает действовать после перезапуска")
        restart_btn.clicked.connect(app.restart)
        access = QWidget()
        al = QHBoxLayout(access)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(8)
        for w in (self.status, open_btn, restart_btn):
            al.addWidget(w)
        if WINDOWS:  # снимать экран там можно без разрешений, а вот значок система прячет
            access.setParent(self)
            access.hide()
            self._section(root, "1. Значок", [
                ("Значок Shotter", Muted("у часов, под стрелкой «^»", 12), "Клик делает снимок, правая кнопка открывает меню"),
            ])
        else:
            self._section(root, "1. Разрешение", [
                ("Запись экрана", access, "Без неё macOS отдаёт только обои. После выдачи доступа перезапусти", True),
            ])

        keys = []
        self.hk_edits = {}
        for attr, label in (("hk_region", "Выделить область"), ("hk_full", "Весь экран"), ("hk_ocr", "Текст с экрана")):
            edit = HotkeyEdit(getattr(prefs, attr))
            edit.picked.connect(lambda combo, a=attr: self._set_hotkey(a, combo))
            self.hk_edits[attr] = edit
            keys.append((label, edit, "Нажми на сочетание, затем набери новое" if attr == "hk_region" else ""))
        keys.append(("Выбор окна", Muted("наведи и кликни", 12), "Окно подсвечивается, клик выделяет его целиком"))
        self._section(root, "2. Сочетания клавиш", keys)

        self.login = QCheckBox()
        self.login.setChecked(login_item_on())
        self.login.toggled.connect(set_login_item)
        self._section(root, "3. Удобство", [
            (NOTCH_NAME, Muted("включается в меню значка" if WINDOWS else "наведи курсор на вырез", 12), "Кнопки съёмки, история, полка для файлов"),
            ("Запускать при входе", self.login, "Тогда сочетания клавиш работают всегда"),
        ])

        foot = QHBoxLayout()
        foot.setContentsMargins(0, 14, 0, 0)
        foot.addStretch(1)
        done = QPushButton("Готово")
        done.clicked.connect(self.close)
        try_btn = QPushButton("Попробовать снимок")
        try_btn.setDefault(True)
        try_btn.clicked.connect(lambda: (self.close(), app.run("region")))
        foot.addWidget(done)
        foot.addWidget(try_btn)
        root.addLayout(foot)
        self.apply_theme()  # стиль до расчёта размеров
        self.layout().activate()
        self.setFixedSize(520, self.sizeHint().height())
        self.timer = QTimer(self, interval=1200)
        self.timer.timeout.connect(self._refresh)
        self._refresh()
        self.apply_theme()

    def apply_theme(self):
        self.setStyleSheet(ui_css())

    _section = staticmethod(SettingsWindow._section)

    def _set_hotkey(self, attr, combo):
        """Меняет сочетание сразу, не заходя в настройки; занятое другим действием не принимает."""
        if any(getattr(prefs, a) == combo for a in self.hk_edits if a != attr):
            self.hk_edits[attr].flash("Уже занято")
            return
        setattr(prefs, attr, combo)
        self.hk_edits[attr].set_combo(combo)

    def _refresh(self):
        ok = mac_has_screen_access()
        green, red = ("#30d158", "#ff453a") if is_dark() else ("#1a7f37", "#d70015")
        self.status.setText("Разрешено" if ok else "Не разрешено")
        self.status.setStyleSheet(f"color:{green if ok else red};font-weight:600;")

    def showEvent(self, e):
        self.timer.start()
        super().showEvent(e)

    def closeEvent(self, e):
        self.timer.stop()
        self.app.settings.setValue("onboarded", True)
        super().closeEvent(e)
