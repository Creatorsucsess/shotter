"""Приложение: связывает окна, хоткеи и снимки."""
import json
import logging
import subprocess
import sys
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QObject, QRect, QSettings, QTimer, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QCursor, QDesktopServices, QGuiApplication, QImage
from PyQt6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QSystemTrayIcon, QWidget

from .chart_window import ChartWindow
from .charts import build_table, dataset_from_rows, with_header
from .config import LAUNCHER, LOG_FILE, NOTCH_NAME, SAVE_DIR, WINDOWS, log, prefs
from .editor import EditorHost
from .files import (IMAGE_FILES, clean_index, clear_history, clipboard_image, load_image, make_dir, read_text_file,
                    recent_history, save_history)
from .hotkeys import CarbonHotkeys, KEYCODES, pretty_hotkey
from .icons import make_icon
from .library import LibraryWindow
from .mac import activate_app, is_cocoa, mac_has_screen_access, mac_prepare_window, mac_request_screen_access
from .menubar import MacStatusItem
from .notch import NotchPanel
from .onboarding import OnboardingWindow
from .overlay import Overlay, ScanJob
from .pin import PinWindow
from .scroll import ScrollCapture
from .sensitive import hide_boxes
from .settings_window import SettingsWindow
from .system import focus_app, front_app, login_item_on, only_instance, set_login_item, visible_windows
from .text_window import TextResultWindow
from .theme import TOOLTIP_CSS
from .vision import deliver_text, ocr_words, read_image
from .widgets import HotkeyEdit

if WINDOWS:
    from .win import WinHotkeys


class App(QObject):
    hotkey = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.settings = QSettings("Shotter", "Shotter")
        self.overlays: list = []
        self.pins: list = []
        self.notch: NotchPanel | None = None
        self.pending = None
        self.scroller: ScrollCapture | None = None  # идёт длинный снимок
        self.tray = None
        self.status = None
        if is_cocoa():
            self._build_native_menu()
        if self.status is None:
            self._build_qt_tray()
        self.hotkey.connect(self.do)
        self._start_hotkey()
        HotkeyEdit.on_record = self._recording
        clean_index()
        prefs.changed.connect(self._prefs_changed)
        QGuiApplication.styleHints().colorSchemeChanged.connect(lambda *_: prefs.changed.emit())
        self.set_notch(self.settings.value("notch", not WINDOWS, type=bool))
        if not self.settings.value("onboarded", False, type=bool):
            QTimer.singleShot(1800, self.show_onboarding)
        self._watch_screens()

    def _watch_screens(self):
        changed = lambda *_: self.notch and self.notch.screens_changed()
        app = QGuiApplication.instance()
        for sig in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            sig.connect(changed)
        if is_cocoa():  # приходит и когда экран остался, но сменил место или разрешение; Qt об этом сигналов выше не шлёт
            from AppKit import NSApplicationDidChangeScreenParametersNotification
            from Foundation import NSNotificationCenter, NSOperationQueue
            self._screen_watch = NSNotificationCenter.defaultCenter().addObserverForName_object_queue_usingBlock_(
                NSApplicationDidChangeScreenParametersNotification, None, NSOperationQueue.mainQueue(), changed)
        else:
            watch = lambda screen: screen.geometryChanged.connect(changed)
            app.screenAdded.connect(watch)
            for screen in app.screens():
                watch(screen)

    def _build_native_menu(self):
        try:
            st = self.status = MacStatusItem(make_icon())
            self.hk_items = {
                "hk_region": st.add("", lambda mi: self.run("region")),
                "hk_full": st.add("", lambda mi: self.run("full")),
                "hk_ocr": st.add("", lambda mi: self.run("ocr")),
            }
            st.add("Длинный снимок с прокруткой", lambda mi: self.run("scroll"))
            st.separator()
            st.add("Библиотека…", lambda mi: self.show_library())
            st.add("Открыть в редакторе…", lambda mi: self.edit_file())
            st.add("Буфер обмена в редактор", lambda mi: self.edit_clipboard())
            st.add("Текст из буфера обмена", lambda mi: self.ocr_clipboard())
            st.add("График из буфера обмена", lambda mi: self.chart_clipboard())
            st.add("Текст из файла…", lambda mi: self.ocr_file())
            st.separator()
            st.add("Открыть папку со снимками", lambda mi: self.open_dir())
            st.add("Очистить историю…", lambda mi: self.clear_history())
            st.add("Закрыть все закреплённые", lambda mi: self.close_pins())
            st.add("Проверить разрешения…", lambda mi: self.check_access())
            st.separator()
            st.add("Настройки…", lambda mi: self.show_settings())
            st.add("Как пользоваться…", lambda mi: self.show_onboarding())

            def toggle(mi, handler):
                new = mi.state() == 0
                mi.setState_(1 if new else 0)
                handler(new)

            st.add(NOTCH_NAME, lambda mi: toggle(mi, self.set_notch),
                   checked=self.settings.value("notch", not WINDOWS, type=bool))
            st.add("Запускать при входе", lambda mi: toggle(mi, set_login_item), checked=login_item_on())
            st.separator()
            st.add("Выход", lambda mi: QApplication.quit())
            log.info("значок в строке меню создан (NSStatusItem)")
        except Exception:
            log.exception("системный значок не создан, пробую Qt")
            self.status = None

    def _build_qt_tray(self):
        self.tray = QSystemTrayIcon(make_icon())
        menu = QMenu()
        self.hk_actions = {
            "hk_region": menu.addAction("", lambda *_: self.run("region")),
            "hk_full": menu.addAction("", lambda *_: self.run("full")),
            "hk_ocr": menu.addAction("", lambda *_: self.run("ocr")),
        }
        menu.addAction("Длинный снимок с прокруткой", lambda *_: self.run("scroll"))
        menu.addSeparator()
        menu.addAction("Библиотека…", self.show_library)
        menu.addAction("Открыть в редакторе…", self.edit_file)
        menu.addAction("Буфер обмена в редактор", self.edit_clipboard)
        menu.addAction("Текст из буфера обмена", self.ocr_clipboard)
        menu.addAction("График из буфера обмена", self.chart_clipboard)
        menu.addAction("Текст из файла…", self.ocr_file)
        menu.addSeparator()
        menu.addAction("Открыть папку со снимками", self.open_dir)
        menu.addAction("Очистить историю…", lambda *_: self.clear_history())
        menu.addAction("Закрыть все закреплённые", self.close_pins)
        if not WINDOWS:
            menu.addAction("Проверить разрешения…", lambda *_: self.check_access())
        menu.addSeparator()
        menu.addAction("Настройки…", lambda *_: self.show_settings())
        menu.addAction("Как пользоваться…", lambda *_: self.show_onboarding())
        notch_act = menu.addAction(NOTCH_NAME)
        notch_act.setCheckable(True)
        notch_act.setChecked(self.settings.value("notch", not WINDOWS, type=bool))
        notch_act.toggled.connect(self.set_notch)
        login_act = menu.addAction("Запускать при входе")
        login_act.setCheckable(True)
        login_act.setChecked(login_item_on())
        login_act.toggled.connect(set_login_item)
        menu.addSeparator()
        menu.addAction("Выход", QApplication.quit)
        self.tray.setContextMenu(menu)
        self.menu = menu
        self.tray.activated.connect(
            lambda r: self.run("region") if r == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

    def build_chart(self, img):
        """Распознаёт таблицу на картинке и открывает окно с графиком; если таблицы нет, говорит об этом."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            table = build_table(ocr_words(img))
            ds = dataset_from_rows(with_header(table["rows"]), table["title"]) if table else None
        except Exception:
            log.exception("не удалось построить график")
            ds = None
        finally:
            QApplication.restoreOverrideCursor()
        if ds is None:
            self.notify("Не нашёл таблицу с числами. Выделите область, где есть подписи и числа")
            return
        log.info("график: %d категорий, %d рядов", len(ds["categories"]), len(ds["series"]))
        w = ChartWindow(self, ds)
        self._track("chart_wins", w)
        w.show()
        w.raise_()
        activate_app()
        w.activateWindow()

    def chart_path(self, path):
        self.build_chart(load_image(path))

    def chart_clipboard(self):
        img = clipboard_image()
        if img.isNull():
            self.notify("В буфере обмена нет изображения. Скопируйте скриншот с таблицей и повторите")
        else:
            self.build_chart(img)

    def pin_image(self, img):
        """Закрепляет готовую картинку (например, график) по центру экрана."""
        w = min(820.0, img.width() / 2)
        h = w * img.height() / img.width()
        c = (QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()).geometry().center()
        self._pin(img, QRect(int(c.x() - w / 2), int(c.y() - h / 2), int(w), int(h)), img.width() / w)

    def show_library(self):
        if getattr(self, "library", None) is None:
            self.library = LibraryWindow(self)
        self.library.show()
        self.library.raise_()
        activate_app()
        self.library.activateWindow()

    def clear_history(self):
        """Очистка истории с подтверждением."""
        files = recent_history(1_000_000)
        if not files:
            self.notify("История уже пуста")
            return
        texts = sum(f.endswith(".txt") for f in files)
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Shotter")
        box.setText("Очистить историю?")
        box.setInformativeText(
            f"Снимков: {len(files) - texts}, распознанных текстов: {texts}. Они переместятся в Корзину одной папкой, "
            "оттуда их можно вернуть. Файлы, которые вы сохранили сами, останутся на месте.")
        yes = box.addButton("Очистить", QMessageBox.ButtonRole.DestructiveRole)
        no = box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        activate_app()
        box.exec()
        if box.clickedButton() is not yes:
            return
        n = clear_history()
        log.info("очистка истории: %s", n)
        lib = getattr(self, "library", None)
        if n and lib is not None:
            lib.index.clear()
            lib.thumbs.clear()
            if lib.isVisible():
                lib.reload()
        msg = "Не удалось очистить историю" if n is None else "История очищена"
        if self.notch:
            self.notch.shelf = [f for f in self.notch.shelf if Path(f).exists()]  # картинки с полки могли лежать в истории
            self.notch.refresh()
        if self.notch and self.notch.isVisible():
            self.notch.flash(msg)
        else:
            self.notify(msg)

    def copy_history(self, path):
        """Копирует запись из истории: картинку как изображение, текст как текст."""
        if path.endswith(".txt"):
            QGuiApplication.clipboard().setText(read_text_file(path))
            self.pending = ("Текст скопирован", path)
        else:
            QGuiApplication.clipboard().setImage(QImage(path))
            self.pending = ("Скопировано", path)
        self._deliver()

    def show_onboarding(self):
        if getattr(self, "onboarding", None) is None or not self.onboarding.isVisible():
            self.onboarding = OnboardingWindow(self)
        self.onboarding.show()
        self.onboarding.raise_()
        activate_app()
        self.onboarding.activateWindow()

    def restart(self):
        """Перезапуск нужен после выдачи доступа к записи экрана."""
        exe = Path(sys.executable)
        if getattr(sys, "frozen", False) and exe.parents[2].suffix == ".app":
            cmd = f'sleep 1; open "{exe.parents[2]}"'
        else:
            cmd = f'sleep 1; "{sys.executable}" "{LAUNCHER}"'
        subprocess.Popen(["/bin/sh", "-c", cmd])
        QApplication.quit()

    def _track(self, attr, w):
        """Держит ссылку на открытое окно; закрытые удаляет Qt, обращаться к ним уже нельзя."""
        def prune(*_):
            setattr(self, attr, [x for x in getattr(self, attr, []) if not sip.isdeleted(x)])

        prune()
        getattr(self, attr).append(w)
        w.destroyed.connect(prune)

    def show_text(self, text, codes=()):
        w = TextResultWindow(text, codes)
        self._track("text_wins", w)
        w.show()
        w.raise_()
        activate_app()
        w.activateWindow()

    def recognize(self, img):
        """Распознаёт текст на готовой картинке: копирует, сохраняет в историю и показывает в окне."""
        if img.isNull():
            self.notify("Не удалось прочитать изображение")
            return
        text, codes = read_image(img)
        if not text and not codes:
            self.notify("Не удалось распознать текст" if text is None else "Текст не найден")
            return
        deliver_text(text, codes)
        log.info("распознан текст: %d симв., QR-кодов: %d", len(text or ""), len(codes))
        self.show_text(text or "", codes)
        if self.notch and self.notch.mode == "full":
            self.notch.refresh()

    def edit_image(self, img):
        """Готовая картинка в редакторе. Результат уходит в историю новым снимком, исходный остаётся как был."""
        if self.overlays or self.scroller:
            self.notify("Сначала закройте открытый снимок")
            return
        if img.isNull():
            self.notify("Не удалось прочитать изображение")
            return
        scr = self._screen()
        host = EditorHost(img, scr)
        self._wire(host.overlay)
        self.overlays.append((host.overlay, scr))
        if self.notch:
            self.notch.hide()
        host.show()
        mac_prepare_window(host, scr.geometry(), activate=True)
        host.raise_()
        host.activateWindow()
        host.start()
        log.info("картинка в редакторе: %dx%d", img.width(), img.height())

    def edit_path(self, path):
        self.edit_image(load_image(path))

    def edit_clipboard(self):
        img = clipboard_image()
        if img.isNull():
            self.notify("В буфере обмена нет изображения. Скопируйте картинку и повторите")
        else:
            self.edit_image(img)

    def edit_file(self):
        activate_app()
        path, _ = QFileDialog.getOpenFileName(None, "Выберите изображение", str(Path.home() / "Desktop"), IMAGE_FILES)
        if path:
            self.edit_path(path)

    def ocr_path(self, path):
        self.recognize(load_image(path))

    def ocr_clipboard(self):
        img = clipboard_image()
        if img.isNull():
            self.notify("В буфере обмена нет изображения. Скопируйте скриншот и повторите")
        else:
            self.recognize(img)

    def ocr_file(self):
        activate_app()
        path, _ = QFileDialog.getOpenFileName(None, "Выберите изображение с текстом", str(Path.home() / "Desktop"),
                                              IMAGE_FILES)
        if path:
            self.recognize(load_image(path))

    def notify(self, msg):
        if self.tray:
            self.tray.showMessage("Shotter", msg)
        else:  # системное уведомление без внешних зависимостей
            subprocess.Popen(["osascript", "-e",
                              f"display notification {json.dumps(msg, ensure_ascii=False)} with title \"Shotter\""])

    def _start_hotkey(self):
        self._hk_state = (prefs.hk_region, prefs.hk_full, prefs.hk_ocr)
        titles = {"hk_region": "Выделить область", "hk_full": "Весь экран", "hk_ocr": "Распознать текст"}
        for attr in ("hk_region", "hk_full", "hk_ocr"):
            hint = pretty_hotkey(getattr(prefs, attr))
            if self.status:
                self.hk_items[attr].setTitle_(f"{titles[attr]}   {hint}")
            else:
                self.hk_actions[attr].setText(f"{titles[attr]}\t{hint}")
        if QGuiApplication.platformName() not in ("cocoa", "windows"):
            return
        if not hasattr(self, "_keys"):
            # выходим из системного обработчика, прежде чем открывать окна
            pressed = lambda name: QTimer.singleShot(0, lambda: self.do(name))
            self._keys = WinHotkeys(pressed, KEYCODES) if WINDOWS else CarbonHotkeys(pressed)
        errors = self._keys.set({prefs.hk_region: "region", prefs.hk_full: "full", prefs.hk_ocr: "ocr"})
        log.info("хоткеи зарегистрированы, ошибки: %s", errors)
        if errors:
            bad = ", ".join(pretty_hotkey(c) for c in errors)
            self.notify(f"Сочетание уже занято другим приложением: {bad}. Выберите другое в настройках.")

    def _recording(self, on):
        if not hasattr(self, "_keys"):
            return
        if on:
            self._keys.set({})
        else:
            self._start_hotkey()

    def _prefs_changed(self):
        if self._hk_state != (prefs.hk_region, prefs.hk_full, prefs.hk_ocr):
            self._start_hotkey()

    def set_notch(self, on):
        self.settings.setValue("notch", on)
        if on and not self.notch:
            cbs = {k: (lambda k=k: self.run(k)) for k in ("region", "full", "timer", "ocr")}
            cbs["settings"] = self.show_settings
            cbs["ocr_path"] = self.ocr_path
            cbs["edit_path"] = self.edit_path
            cbs["chart_path"] = self.chart_path
            cbs["library"] = self.show_library
            self.notch = NotchPanel(cbs)
            self.notch.show()
            mac_prepare_window(self.notch, self.notch._target(), level=1001)
            QTimer.singleShot(500, self.notch.drop_in)
        elif not on and self.notch:
            self.notch.hide()
            self.notch.deleteLater()
            self.notch = None

    def show_settings(self):
        if not hasattr(self, "settings_win"):
            self.settings_win = SettingsWindow()
        self.settings_win.show()
        self.settings_win.raise_()
        self.settings_win.activateWindow()
        if sys.platform == "darwin":
            try:
                from AppKit import NSApplication
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                pass

    def run(self, kind):
        """Запуск с задержкой, чтобы успели скрыться меню и раскрытая панель."""
        QTimer.singleShot(3000 if kind == "timer" else 250, lambda: self.do("region" if kind == "timer" else kind))

    def do(self, kind):
        if self.scroller:  # любое сочетание во время длинного снимка завершает его
            self.scroller.finish()
            return
        {"region": self.capture, "full": self.capture_full, "ocr": lambda: self.capture(ocr=True),
         "scroll": lambda: self.capture(scroll=True)}[kind]()

    def _screen(self):
        return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()

    def _access_ok(self):
        """Без разрешения macOS отдаёт только обои. Говорим об этом явно и даём способы выхода."""
        if mac_has_screen_access():
            return True
        log.warning("нет доступа к записи экрана (приложение: %s)", sys.executable)
        mac_request_screen_access()
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Shotter")
        box.setText("Нет доступа к записи экрана")
        box.setInformativeText(
            "Без него macOS отдаёт только обои вместо снимка.\n\n"
            "Если Shotter в списке «Запись экрана» уже включён, запись в системе осталась от прежней "
            "версии приложения. Нажмите «Сбросить разрешение», откройте Shotter снова, разрешите запись "
            "экрана и перезапустите приложение, когда macOS предложит.")
        open_btn = box.addButton("Открыть настройки", QMessageBox.ButtonRole.AcceptRole)
        reset_btn = box.addButton("Сбросить разрешение", QMessageBox.ButtonRole.DestructiveRole)
        force_btn = box.addButton("Всё равно снять", QMessageBox.ButtonRole.ActionRole)
        box.addButton("Отмена", QMessageBox.ButtonRole.RejectRole)
        if is_cocoa():
            try:
                from AppKit import NSApplication
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            except Exception:
                pass
        box.exec()
        clicked = box.clickedButton()
        if clicked is open_btn:
            subprocess.run(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"])
        elif clicked is reset_btn:
            r = subprocess.run(["tccutil", "reset", "ScreenCapture", "com.shotter.app"], capture_output=True, text=True)
            log.info("сброс разрешения записи экрана: код %s %s", r.returncode, r.stderr.strip())
            QMessageBox.information(None, "Shotter", "Разрешение сброшено. Приложение закроется: откройте его "
                                                      "снова и разрешите запись экрана.")
            QApplication.quit()
        return clicked is force_btn

    def check_access(self):
        if mac_has_screen_access():
            QMessageBox.information(None, "Shotter", "Запись экрана разрешена, снимки должны работать.")
        else:
            self._access_ok()

    def _hide_notch(self, retry):
        """Раскрытая панель или уведомление попали бы в снимок: прячем и снимаем, когда экран обновится."""
        if not self.notch or not self.notch.isVisible() or self.notch.mode == "collapsed":
            return False
        self.notch._set_mode("collapsed", animate=False)
        self.notch.hide()
        QTimer.singleShot(120, retry)
        return True

    def _wire(self, ov):
        ov.done.connect(self._cleared)
        ov.result.connect(lambda msg, path: setattr(self, "pending", (msg, path)))
        ov.pinned.connect(self._pin)
        ov.share_requested.connect(self._share)
        ov.chart_requested.connect(self.build_chart)
        ov.text_ready.connect(self.show_text)
        ov.scroll_requested.connect(self._start_scroll)

    def _start_scroll(self, rect):
        if rect.height() < 120:
            self.pending = ("Для длинного снимка\nвыделите область повыше", "")
            return
        screen = QGuiApplication.screenAt(rect.center()) or QGuiApplication.primaryScreen()
        self.scroller = ScrollCapture(screen, rect)
        self.scroller.finished.connect(self._scroll_done)
        front = getattr(self, "_front", None)
        if front is not None:  # страницу можно листать и клавишами
            QTimer.singleShot(60, lambda: focus_app(front))
        QTimer.singleShot(300, self.scroller.start)  # окно выделения должно уйти с экрана
        log.info("длинный снимок: область %s", self.scroller.rect.getRect())

    def _scroll_done(self, img):
        self.scroller = None
        if img.isNull():
            self._deliver()
        else:
            log.info("длинный снимок готов: %dx%d", img.width(), img.height())
            QTimer.singleShot(0, lambda: self.edit_image(img))

    def capture(self, ocr=False, scroll=False):
        """На каждом мониторе своё окно со снимком, закрывается любое, закрываются все."""
        if self.overlays:
            return
        if not self._access_ok():
            return
        if self._hide_notch(lambda: self.capture(ocr, scroll)):
            return
        self._front = front_app()  # до показа своих окон: длинный снимок вернёт ему фокус
        current = self._screen()
        log.info("захват области, экранов: %d, ocr=%s, доступ: %s", len(QGuiApplication.screens()), ocr,
                 mac_has_screen_access())
        shots = [(scr, scr.grabWindow(0)) for scr in QGuiApplication.screens()]  # снимаем всё до показа окон
        windows = visible_windows()
        for scr, shot in shots:
            ov = Overlay(shot, scr.geometry(), ocr_mode=ocr, scroll_mode=scroll)
            ov.set_windows(windows)
            self._wire(ov)
            self.overlays.append((ov, scr))
        if self.notch:
            self.notch.hide()
        for ov, scr in self.overlays:
            ov.show()
            mac_prepare_window(ov, scr.geometry(), activate=scr is current)
            ov.raise_()
            if scr is current:
                ov.activateWindow()
        log.info("окна выделения: %s", [(ov.isVisible(), ov.geometry().getRect()) for ov, _ in self.overlays])

    def _pin(self, img, rect, dpr):
        w = PinWindow(img, rect, dpr)
        self.pins.append(w)
        w.closed.connect(lambda w=w: self.pins.remove(w) if w in self.pins else None)
        w.show()
        mac_prepare_window(w, rect, level=25, shadow=True)
        log.info("закреплён снимок %sx%s", rect.width(), rect.height())

    def _share(self, path):
        """Меню «Поделиться» привязывается к невидимому якорю у курсора: сам оверлей к этому моменту закрыт."""
        if not is_cocoa():
            return
        try:
            import objc
            from AppKit import NSSharingServicePicker
            from Foundation import NSURL
            pos = QCursor.pos()
            anchor = QWidget(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                             | Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
            anchor.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            anchor.setGeometry(pos.x(), pos.y(), 4, 4)
            anchor.show()
            mac_prepare_window(anchor, anchor.geometry(), level=1004)
            view = objc.objc_object(c_void_p=int(anchor.winId()))
            picker = NSSharingServicePicker.alloc().initWithItems_([NSURL.fileURLWithPath_(path)])
            picker.showRelativeToRect_ofView_preferredEdge_(view.bounds(), view, 1)
            self._share_refs = (anchor, picker)
            QTimer.singleShot(120_000, lambda: setattr(self, "_share_refs", None))
            log.info("меню «Поделиться» открыто")
        except Exception:
            log.exception("не удалось открыть меню «Поделиться»")
            self.notify("Не удалось открыть меню «Поделиться»")

    def close_pins(self):
        for w in list(self.pins):
            w.close()

    def capture_full(self):
        if self.overlays:
            return
        if not self._access_ok():
            return
        if self._hide_notch(self.capture_full):
            return
        log.info("снимок всего экрана")
        img = self._screen().grabWindow(0).toImage()
        if self.notch:
            self.notch.show()
        kinds = prefs.blur_kinds() if prefs.auto_blur else set()
        if not kinds:
            self._full_done(img, [], False)
            return

        job, poll = ScanJob(img, kinds, QRect()), QTimer(self, interval=40)  # на большом экране проверка идёт секунды

        def tick():
            if job.ready():
                poll.stop()
                poll.deleteLater()
                self._full_done(img, job.boxes, job.failed)

        poll.timeout.connect(tick)
        poll.start()

    def _full_done(self, img, boxes, failed):
        if boxes:
            img = hide_boxes(img, boxes)
        path = save_history(img)
        QGuiApplication.clipboard().setImage(img)
        self.pending = ("Экран скопирован" + ("\nданные не проверены" if failed else ""), path)
        if self.overlays:
            return  # уже открыто выделение: уведомление покажем, когда оно закроется
        self._deliver()

    def _cleared(self):
        if not self.overlays:
            return
        overlays, self.overlays = self.overlays, []
        for ov, _ in overlays:
            if ov is not self.sender():
                ov.close()
        self._deliver()

    def _deliver(self):
        lib = getattr(self, "library", None)
        if lib is not None and lib.isVisible():  # новый снимок сразу виден в открытой библиотеке
            lib.reload()
        if self.scroller:  # панель выреза могла бы попасть в длинный снимок
            return
        if self.notch:
            self.notch.show()
        if self.pending:
            msg, path = self.pending
            self.pending = None
            if self.notch:
                self.notch.flash(msg, path)
            else:
                self.notify(msg)

    def open_dir(self):
        folder = next((d for d in (prefs.quick_dir, str(SAVE_DIR)) if make_dir(d)), None)
        if folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
        else:
            self.notify("Папка со снимками недоступна")


def main():
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=str(LOG_FILE), level=logging.INFO, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(message)s")
    # необработанная ошибка в слоте PyQt6 по умолчанию роняет приложение: пишем в лог и живём дальше
    sys.excepthook = lambda t, v, tb: log.error("необработанная ошибка", exc_info=(t, v, tb))
    if len(sys.argv) > 2 and sys.argv[1] == "--check":  # проверка готовой сборки: пишет отчёт в файл и выходит
        from .selfcheck import check
        sys.exit(check(sys.argv[2]))
    if not only_instance():
        sys.exit(0)
    log.info("запуск Shotter")
    app = QApplication(sys.argv)
    if WINDOWS:
        app.setWindowIcon(make_icon())
    app.setStyleSheet(TOOLTIP_CSS)  # подсказки при наведении: тёмные, со скруглением, как остальной интерфейс
    app.setQuitOnLastWindowClosed(False)
    mac_request_screen_access()
    keep = App()  # noqa: F841
    sys.exit(app.exec())
