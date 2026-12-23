"""Функции, которые есть в обеих системах, но устроены по-разному: берём нужную реализацию."""
from .config import WINDOWS

if WINDOWS:
    from .win import focus_app, front_app, login_item_on, only_instance, reveal, set_login_item, visible_windows
else:
    from .mac import focus_app, front_app, login_item_on, only_instance, reveal, set_login_item, visible_windows

__all__ = ["focus_app", "front_app", "login_item_on", "only_instance", "reveal", "set_login_item", "visible_windows"]
FILES = "Проводнике" if WINDOWS else "Finder"
CTRL = "Ctrl" if WINDOWS else "Cmd"
