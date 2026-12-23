"""Весь код Shotter одним объектом: тесты берут из него любое имя и подменяют его сразу во всех модулях.

Модули импортируют функции друг у друга по имени, поэтому подмена только в одном из них не дошла бы до остальных."""
import importlib
import pkgutil
import sys

import shotter

OTHER = "vision_mac" if sys.platform == "win32" else "vision_win"  # распознавание чужой системы здесь не загрузится
MODULES = [importlib.import_module(f"shotter.{m.name}") for m in pkgutil.iter_modules(shotter.__path__) if m.name != OTHER]


class Whole:
    def __getattr__(self, name):
        for m in MODULES:
            if name in vars(m):
                return vars(m)[name]
        raise AttributeError(name)

    def __setattr__(self, name, value):
        found = [m for m in MODULES if name in vars(m)]
        if not found:
            raise AttributeError(f"в коде нет имени {name}: подмена ничего бы не изменила")
        for m in found:
            setattr(m, name, value)


main = Whole()
