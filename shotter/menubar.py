"""Значок в строке меню."""
from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QIcon

from .config import log


def _menu_target_class():
    """Объект-получатель команд меню: Cocoa вызывает fire: и мы переходим в Python-функцию."""
    import objc
    from Foundation import NSObject

    class ShotterMenuTarget(NSObject):
        @objc.typedSelector(b"v@:@")
        def fire_(self, sender):
            try:
                self.cbs[sender.tag()](sender)
            except Exception:
                log.exception("ошибка в пункте меню")

    return ShotterMenuTarget


class MacStatusItem:
    """Значок и меню в строке меню через NSStatusItem. QSystemTrayIcon на macOS 26 значок не показывает."""

    def __init__(self, icon: QIcon):
        from AppKit import NSImage, NSMenu, NSStatusBar, NSVariableStatusItemLength
        from Foundation import NSData
        pm = icon.pixmap(36, 36)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pm.save(buf, "PNG")
        img = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(bytes(ba), len(ba)))
        img.setSize_((18, 18))
        img.setTemplate_(True)  # подстраивается под тёмный и светлый меню-бар
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.item.button().setImage_(img)
        self.item.button().setToolTip_("Shotter")
        self.menu = NSMenu.alloc().init()
        self.menu.setAutoenablesItems_(False)
        self.target = _menu_target_class().alloc().init()
        self.target.cbs = {}
        self._tag = 0
        self.item.setMenu_(self.menu)

    def add(self, title, callback, checked=None):
        from AppKit import NSMenuItem
        self._tag += 1
        mi = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "fire:", "")
        mi.setTarget_(self.target)
        mi.setTag_(self._tag)
        self.target.cbs[self._tag] = callback
        if checked is not None:
            mi.setState_(1 if checked else 0)
        self.menu.addItem_(mi)
        return mi

    def separator(self):
        from AppKit import NSMenuItem
        self.menu.addItem_(NSMenuItem.separatorItem())
