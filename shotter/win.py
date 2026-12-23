"""Всё, что говорит с Windows напрямую: горячие клавиши, окна, автозапуск. Аналог mac.py."""
import ctypes
import os
import subprocess
import sys
from ctypes import wintypes

from PyQt6.QtCore import QAbstractNativeEventFilter, QCoreApplication, QPoint, QRect
from PyQt6.QtGui import QGuiApplication

from .config import LAUNCHER, log

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_MUTEX = "ShotterApp"  # это же имя проверяет установщик, чтобы не заменять файлы открытого приложения


def user32():
    return ctypes.WinDLL("user32", use_last_error=True)


def only_instance():
    """False, если Shotter уже запущен: второй не смог бы занять горячие клавиши."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    only_instance.handle = kernel.CreateMutexW(None, False, APP_MUTEX)  # живёт до конца работы приложения
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


# ---- автозапуск ----
def login_item_on():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, "Shotter")[0])
    except OSError:
        return False


def set_login_item(on: bool):
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if on:
            args = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(LAUNCHER)]
            winreg.SetValueEx(key, "Shotter", 0, winreg.REG_SZ, subprocess.list2cmdline(args))
        else:
            try:
                winreg.DeleteValue(key, "Shotter")
            except FileNotFoundError:
                pass


# ---- окна ----
def _logical(rect: wintypes.RECT):
    """Рамка окна в пикселях -> координаты Qt: у каждого экрана свой масштаб."""
    r = QRect(QPoint(rect.left, rect.top), QPoint(rect.right - 1, rect.bottom - 1))
    for s in QGuiApplication.screens():
        d, g = s.devicePixelRatio(), s.geometry()
        if QRect(g.x(), g.y(), round(g.width() * d), round(g.height() * d)).contains(r.center()):
            return QRect(round(g.x() + (r.x() - g.x()) / d), round(g.y() + (r.y() - g.y()) / d),
                         round(r.width() / d), round(r.height() / d))
    return r


def visible_windows():
    """Видимые окна приложений сверху вниз в координатах экрана: для выбора окна кликом."""
    try:
        u, dwm, out, me = user32(), ctypes.WinDLL("dwmapi"), [], os.getpid()

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            pid, cloaked, rect = wintypes.DWORD(), wintypes.DWORD(), wintypes.RECT()
            u.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            if pid.value == me or not u.IsWindowVisible(wintypes.HWND(hwnd)) or u.IsIconic(wintypes.HWND(hwnd)):
                return True
            dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(cloaked), 4)  # окно на другом столе
            name = ctypes.create_unicode_buffer(64)
            u.GetClassNameW(wintypes.HWND(hwnd), name, 64)
            if cloaked.value or name.value in ("Progman", "WorkerW"):  # рабочий стол
                return True
            if dwm.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)):
                u.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect))  # 9: рамка без невидимой тени
            r = _logical(rect)
            if r.width() >= 60 and r.height() >= 40:
                out.append(r)
            return True

        u.EnumWindows(each, 0)
        return out
    except Exception as ex:
        log.warning("список окон недоступен: %s", ex)
        return []


def front_app():
    """Окно, в котором сейчас работает пользователь (не Shotter), или None."""
    u = user32()
    u.GetForegroundWindow.restype = wintypes.HWND
    hwnd, pid = u.GetForegroundWindow(), wintypes.DWORD()
    if not hwnd:
        return None
    u.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return hwnd if pid.value != os.getpid() else None


def focus_app(hwnd):
    user32().SetForegroundWindow(wintypes.HWND(hwnd))


def reveal(path):
    """Показывает файл в Проводнике."""
    subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')


# ---- горячие клавиши ----
class WinHotkeys(QAbstractNativeEventFilter):
    """Глобальные хоткеи через RegisterHotKey. Нажатие приходит сообщением WM_HOTKEY в поток с окнами."""
    MODS = {"<alt>": 1, "<ctrl>": 2, "<shift>": 4, "<cmd>": 8}
    NO_REPEAT = 0x4000

    def __init__(self, callback, keycodes):
        super().__init__()
        self.callback, self.keycodes, self.names, self.user32 = callback, keycodes, {}, user32()
        self.user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        self.user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        QCoreApplication.instance().installNativeEventFilter(self)

    def nativeEventFilter(self, _kind, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == 0x0312:  # WM_HOTKEY
            name = self.names.get(msg.wParam)
            log.info("хоткей нажат: %s", name)
            if name:
                self.callback(name)
                return True, 0
        return False, 0

    def set(self, mapping):
        """mapping: «<ctrl>+<alt>+a» -> имя действия. Возвращает {сочетание: код ошибки} для неудавшихся."""
        for i in self.names:
            self.user32.UnregisterHotKey(None, i)
        self.names, errors = {}, {}
        for i, (combo, name) in enumerate(mapping.items(), start=1):
            *mods, key = combo.split("+")
            code = self.keycodes.get(key)
            if code is None or any(m not in self.MODS for m in mods):
                errors[combo] = -1
            elif self.user32.RegisterHotKey(None, i, sum(self.MODS[m] for m in mods) | self.NO_REPEAT, code):
                self.names[i] = name
            else:
                errors[combo] = ctypes.get_last_error()
        return errors
