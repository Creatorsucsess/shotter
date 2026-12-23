"""Всё, что говорит с macOS напрямую: окна, экраны, вырез, разрешения, автозапуск."""
import os
import plistlib
import subprocess
import sys

from PyQt6.QtCore import QRect
from PyQt6.QtGui import QGuiApplication

from .config import LAUNCHER, LAUNCH_PLIST, WINDOWS, log


def is_cocoa():
    return sys.platform == "darwin" and QGuiApplication.platformName() == "cocoa"


def only_instance():
    """Второй экземпляр macOS не запускает сама."""
    return True


def reduce_transparency():
    """Системная опция «Уменьшить прозрачность» (Универсальный доступ). В Windows размытого стекла нет вовсе."""
    if not is_cocoa():
        return WINDOWS
    try:
        from AppKit import NSWorkspace
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency())
    except Exception:
        return False


def visible_windows():
    """Видимые окна приложений сверху вниз в координатах экрана: для выбора окна кликом."""
    if not is_cocoa():
        return []
    try:
        import Quartz
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        out, me = [], os.getpid()
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID):
            if w.get("kCGWindowLayer") != 0 or w.get("kCGWindowOwnerPID") == me or w.get("kCGWindowAlpha", 1) < 0.05:
                continue
            b = w["kCGWindowBounds"]
            r = QRect(int(b["X"]), int(b["Y"]), int(b["Width"]), int(b["Height"]))
            if r.width() >= 60 and r.height() >= 40:
                out.append(r)
        return out
    except Exception as ex:
        log.warning("список окон недоступен: %s", ex)
        return []


def mac_prepare_window(widget, geo: QRect, level=1000, activate=False, shadow=False):
    """macOS: окно поверх меню-бара и выреза (notch), на всех Spaces и над полноэкранными приложениями."""
    if not is_cocoa():
        return
    try:
        import objc
        from AppKit import NSApplication, NSScreen
        win = objc.objc_object(c_void_p=int(widget.winId())).window()
        win.setLevel_(level)  # выше меню-бара
        win.setHidesOnDeactivate_(False)
        if activate:  # приложение без значка в Dock иначе не получает клавиатуру
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        win.setCollectionBehavior_((1 << 0) | (1 << 3) | (1 << 8))  # all spaces | stationary | fullscreen aux
        win.setHasShadow_(shadow)
        top = NSScreen.screens()[0].frame().size.height
        win.setFrame_display_(((geo.x(), top - geo.y() - geo.height()), (geo.width(), geo.height())), True)
    except Exception as ex:
        print(f"macOS-настройка окна не удалась: {ex}")


def mac_glass(widget, material=13, radius=14, titled=False):
    """Кладёт NSVisualEffectView (настоящее размытие macOS) под Qt-содержимое окна."""
    if not is_cocoa():
        return None
    try:
        import objc
        from AppKit import NSColor, NSVisualEffectView
        view = objc.objc_object(c_void_p=int(widget.winId()))
        win, frame = view.window(), view.superview()
        if titled:  # контент под прозрачным заголовком, как у системных настроек
            win.setTitlebarAppearsTransparent_(True)
            win.setStyleMask_(win.styleMask() | (1 << 15))
        else:
            win.setOpaque_(False)
            win.setBackgroundColor_(NSColor.clearColor())
            win.setHasShadow_(True)
        vev = NSVisualEffectView.alloc().initWithFrame_(frame.bounds())
        vev.setAutoresizingMask_(18)  # растягивается по ширине и высоте
        vev.setMaterial_(material)
        vev.setBlendingMode_(0)  # размывать то, что за окном
        vev.setState_(1)  # всегда активное стекло
        if radius:
            vev.setWantsLayer_(True)
            vev.layer().setCornerRadius_(radius)
            vev.layer().setMasksToBounds_(True)
        frame.addSubview_positioned_relativeTo_(vev, -1, view)
        win.invalidateShadow()
        return vev
    except Exception as ex:
        print(f"Стекло недоступно: {ex}")
        return None


def mac_set_appearance(widget):
    if not is_cocoa():
        return
    try:
        import objc
        from AppKit import NSAppearance
        win = objc.objc_object(c_void_p=int(widget.winId())).window()
        win.setAppearance_(None)  # без принудительной темы: окно следует за системой
    except Exception:
        pass


def mac_set_frame(widget, geo: QRect):
    """Ставит NSWindow ровно в geo (координаты Qt), в обход смещения под меню-бар."""
    if not is_cocoa():
        return
    try:
        import objc
        from AppKit import NSScreen
        win = objc.objc_object(c_void_p=int(widget.winId())).window()
        top = NSScreen.screens()[0].frame().size.height
        win.setFrame_display_(((geo.x(), top - geo.y() - geo.height()), (geo.width(), geo.height())), True)
    except Exception as ex:
        log.warning("не удалось поставить окно: %s", ex)


def mac_frame(widget):
    """Где окно стоит на самом деле, в координатах Qt; None, если узнать не у кого."""
    if not is_cocoa():
        return None
    try:
        import objc
        from AppKit import NSScreen
        f = objc.objc_object(c_void_p=int(widget.winId())).window().frame()
        top = NSScreen.screens()[0].frame().size.height
        return QRect(int(f.origin.x), int(top - f.origin.y - f.size.height), int(f.size.width), int(f.size.height))
    except Exception:
        return None


def mac_has_screen_access():
    if not is_cocoa():
        return True
    try:
        import ctypes
        lib = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        lib.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(lib.CGPreflightScreenCaptureAccess())
    except Exception:
        return True


def mac_request_screen_access():
    """Показывает системный запрос «Запись экрана» при первом запуске."""
    if not is_cocoa():
        return
    try:
        import ctypes
        lib = ctypes.cdll.LoadLibrary(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        if not lib.CGPreflightScreenCaptureAccess():
            lib.CGRequestScreenCaptureAccess()
    except Exception:
        pass


def ns_screens():
    """Экраны по данным macOS: [(место в координатах Qt, высота выреза, ширина выреза)], первый с меню-баром.
    Qt при подключении и отключении монитора узнаёт о новых координатах позже, поэтому место выреза берём не у него."""
    if not is_cocoa():
        return []
    try:
        from AppKit import NSScreen
        out, screens = [], NSScreen.screens()
        for ns in screens:
            f, top = ns.frame(), ns.safeAreaInsets().top
            y = screens[0].frame().size.height - f.origin.y - f.size.height  # у macOS ось вверх, у Qt вниз
            cut = f.size.width - ns.auxiliaryTopLeftArea().size.width - ns.auxiliaryTopRightArea().size.width if top > 0 else 0
            out.append((QRect(int(f.origin.x), int(y), int(f.size.width), int(f.size.height)), int(top), int(cut)))
        return out
    except Exception as ex:
        log.warning("список экранов недоступен: %s", ex)
        return []


def notch_place():
    """Где стоять панели: (место экрана, (есть вырез, ширина, высота)). Без выреза: тонкая полоска по центру."""
    screens = ns_screens()
    for geo, top, cut in screens:
        if top > 0:
            return geo, (True, cut, top)
    return screens[0][0] if screens else QGuiApplication.primaryScreen().geometry(), (False, 200, 6)


def login_item_on():
    return LAUNCH_PLIST.exists()


def set_login_item(on: bool):
    if not on:
        LAUNCH_PLIST.unlink(missing_ok=True)
        return
    args = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, str(LAUNCHER)]
    LAUNCH_PLIST.parent.mkdir(parents=True, exist_ok=True)
    LAUNCH_PLIST.write_bytes(plistlib.dumps({"Label": "com.shotter.app", "ProgramArguments": args,
                                             "RunAtLoad": True}))


def front_app():
    """Приложение, в котором сейчас работает пользователь (не Shotter), или None."""
    if not is_cocoa():
        return None
    from AppKit import NSWorkspace
    a = NSWorkspace.sharedWorkspace().frontmostApplication()
    return a if a is not None and a.processIdentifier() != os.getpid() else None


def focus_app(app):
    app.activateWithOptions_(0)


def reveal(path):
    """Показывает файл в Finder."""
    subprocess.run(["open", "-R", path])


def activate_app():
    """Приложение без значка в Dock иначе не выводит свои окна на передний план."""
    if is_cocoa():
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass
