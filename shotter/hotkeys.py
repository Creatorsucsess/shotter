"""Сочетания клавиш: разбор, показ и глобальная регистрация через Carbon."""
import ctypes
import sys

from PyQt6.QtCore import Qt

from .config import log
from .mac import is_cocoa

SYMBOLS = {"<cmd>": "⌘", "<ctrl>": "⌃", "<alt>": "⌥", "<shift>": "⇧", "<space>": "Space", "<enter>": "↩",
           "<tab>": "⇥"}
FKEYS = {getattr(Qt.Key, f"Key_F{i}"): f"<f{i}>" for i in range(1, 13)}
# физические коды клавиш macOS (ANSI): хоткеи работают в любой раскладке, в том числе русской
KEYCODES = {"a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
            "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
            "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34,
            "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
            ".": 47, "`": 50, "<enter>": 36, "<tab>": 48, "<space>": 49,
            "<f1>": 122, "<f2>": 120, "<f3>": 99, "<f4>": 118, "<f5>": 96, "<f6>": 97, "<f7>": 98, "<f8>": 100,
            "<f9>": 101, "<f10>": 109, "<f11>": 103, "<f12>": 111}
KEYNAMES = {v: k for k, v in KEYCODES.items()}
CARBON_MODS = {"<cmd>": 0x100, "<shift>": 0x200, "<alt>": 0x800, "<ctrl>": 0x1000}


def pretty_hotkey(combo: str) -> str:
    parts = combo.split("+")
    mods = [SYMBOLS.get(p, p) for p in parts[:-1]]
    key = parts[-1]
    return "".join(mods) + SYMBOLS.get(key, key.strip("<>").upper())


def hotkey_from_event(e):
    """QKeyEvent -> строка pynput («<cmd>+<shift>+2») или None, если сочетание неполное."""
    m, mac = e.modifiers(), sys.platform == "darwin"
    mods = []
    # в Qt на macOS Control = Cmd, а Meta = Ctrl
    if m & Qt.KeyboardModifier.ControlModifier:
        mods.append("<cmd>" if mac else "<ctrl>")
    if m & Qt.KeyboardModifier.MetaModifier:
        mods.append("<ctrl>" if mac else "<cmd>")
    if m & Qt.KeyboardModifier.AltModifier:
        mods.append("<alt>")
    if m & Qt.KeyboardModifier.ShiftModifier:
        mods.append("<shift>")
    strong = [m for m in mods if m != "<shift>"]  # один Shift не годится: он перехватил бы заглавные буквы везде
    k = e.key()
    if is_cocoa():  # по физической клавише, чтобы раскладка не мешала
        key = KEYNAMES.get(e.nativeVirtualKey())
        if key is None:
            return None
        if not strong and not key.startswith("<f"):
            return None
        return "+".join(mods + [key])
    if k in FKEYS:
        key = FKEYS[k]
    elif k == Qt.Key.Key_Space:
        key = "<space>"
    elif 33 <= k < 127:
        key = chr(k).lower()
    else:
        return None
    if not strong and k not in FKEYS:
        return None  # без модификатора глобально занимать клавишу нельзя
    return "+".join(mods + [key])


class CarbonHotkeys:
    """Глобальные хоткеи через Carbon RegisterEventHotKey: без прав «Универсального доступа»."""

    class _EventTypeSpec(ctypes.Structure):
        _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]

    class _HotKeyID(ctypes.Structure):
        _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]

    def __init__(self, callback):
        self.callback = callback
        self.refs, self.names = [], {}
        lib = self.lib = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        lib.GetApplicationEventTarget.restype = ctypes.c_void_p
        lib.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, self._HotKeyID, ctypes.c_void_p,
                                            ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        lib.RegisterEventHotKey.restype = ctypes.c_int32
        lib.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
        lib.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                          ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
        proc_t = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        self._proc = proc_t(self._on_event)  # ссылку держим, иначе сборщик мусора убьёт обработчик
        spec = self._EventTypeSpec(0x6B657962, 5)  # 'keyb', kEventHotKeyPressed
        lib.InstallEventHandler.argtypes = [ctypes.c_void_p, proc_t, ctypes.c_ulong, ctypes.c_void_p,
                                            ctypes.c_void_p, ctypes.c_void_p]
        lib.InstallEventHandler(lib.GetApplicationEventTarget(), self._proc, 1, ctypes.byref(spec), None, None)

    def _on_event(self, _call, event, _user):
        hid = self._HotKeyID()
        self.lib.GetEventParameter(event, 0x2D2D2D2D, 0x686B6964, None, ctypes.sizeof(hid), None,
                                   ctypes.byref(hid))  # '----', 'hkid'
        name = self.names.get(hid.id)
        log.info("хоткей нажат: %s", name)
        if name:
            self.callback(name)
        return 0

    def set(self, mapping):
        """mapping: «<ctrl>+<shift>+a» -> имя действия. Возвращает {сочетание: код ошибки} для неудавшихся."""
        for ref in self.refs:
            self.lib.UnregisterEventHotKey(ref)
        self.refs, self.names, errors = [], {}, {}
        for i, (combo, name) in enumerate(mapping.items(), start=1):
            *mods, key = combo.split("+")
            code = KEYCODES.get(key)
            if code is None or any(m not in CARBON_MODS for m in mods):
                errors[combo] = -1
                continue
            ref = ctypes.c_void_p()
            err = self.lib.RegisterEventHotKey(code, sum(CARBON_MODS[m] for m in mods),
                                               self._HotKeyID(0x53485452, i), self.lib.GetApplicationEventTarget(),
                                               0, ctypes.byref(ref))
            if err:
                errors[combo] = err
            else:
                self.refs.append(ref)
                self.names[i] = name
        return errors
