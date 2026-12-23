"""Живая проверка готовой сборки в Windows: горячие клавиши, выделение мышью, буфер, история. Снимки экрана
складываются в папку, указанную первым аргументом. Нажимает настоящие клавиши, поэтому рассчитана на сервер сборки.
Запуск: python tests/windows_live.py папка_для_снимков путь_к_Shotter.exe"""
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel

OUT, EXE = Path(sys.argv[1]), sys.argv[2]
OUT.mkdir(parents=True, exist_ok=True)
work = Path(tempfile.mkdtemp(prefix="shotter_live_"))
app = QApplication([])
u, results = ctypes.windll.user32, {}
CTRL, ALT, ENTER, ESC = 0x11, 0x12, 0x0D, 0x1B


def keys(*codes):
    for c in codes:
        u.keybd_event(c, 0, 0, 0)
        QTest.qWait(30)
    for c in reversed(codes):
        u.keybd_event(c, 0, 2, 0)
        QTest.qWait(30)


def drag(x0, y0, x1, y1):
    u.SetCursorPos(x0, y0)
    QTest.qWait(100)
    u.mouse_event(2, 0, 0, 0, 0)
    for i in range(1, 11):
        u.SetCursorPos(x0 + (x1 - x0) * i // 10, y0 + (y1 - y0) * i // 10)
        QTest.qWait(20)
    u.mouse_event(4, 0, 0, 0, 0)


def shot(name):
    QTest.qWait(300)
    app.primaryScreen().grabWindow(0).save(str(OUT / f"{name}.png"))


def history(pattern="shot_*.png"):
    return sorted((work / "История").glob(pattern))


def wait_for(cond, ms=8000):
    end = time.time() + ms / 1000
    while time.time() < end:
        if cond():
            return True
        QTest.qWait(100)
    return False


page = QLabel("Shotter live test\nmail: person@example.com\nTotal 12345")
page.setWindowTitle("Страница")
f = QFont()
f.setPixelSize(40)
page.setFont(f)
page.setAlignment(Qt.AlignmentFlag.AlignCenter)
page.setStyleSheet("background:white;color:black;")
page.setGeometry(60, 80, 760, 420)
page.show()
QTest.qWait(500)
proc = subprocess.Popen([EXE], env={**os.environ, "SHOTTER_DIR": str(work)})
try:
    QTest.qWait(6000)
    results["running"] = proc.poll() is None
    shot("1_start")  # знакомство при первом запуске
    second = subprocess.run([EXE], env={**os.environ, "SHOTTER_DIR": str(work)}, timeout=30)
    results["second_copy_exits"] = second.returncode == 0 and proc.poll() is None
    keys(CTRL, ALT, ord("A"))
    QTest.qWait(1500)
    shot("2_overlay")
    drag(90, 130, 790, 470)
    QTest.qWait(2500)
    shot("3_editor")
    keys(ord("A"))  # стрелка
    drag(200, 400, 420, 300)
    shot("4_arrow")
    QApplication.clipboard().clear()
    keys(ENTER)
    results["history_after_copy"] = wait_for(lambda: len(history()) == 1)
    results["clipboard_image"] = wait_for(lambda: not QApplication.clipboard().image().isNull())
    shot("5_copied")
    keys(CTRL, ALT, ord("S"))
    results["full_screen"] = wait_for(lambda: len(history()) == 2)
    keys(CTRL, ALT, ord("T"))
    QTest.qWait(1500)
    drag(90, 130, 790, 470)
    results["ocr_history"] = wait_for(lambda: len(history("ocr_*.txt")) == 1, 15000)
    results["ocr_text"] = history("ocr_*.txt")[0].read_text(encoding="utf-8") if results["ocr_history"] else ""
    QTest.qWait(1000)
    shot("6_text")
    results["ok"] = all(v for v in results.values())
finally:
    proc.kill()
    (OUT / "live.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=1))
sys.exit(0 if results.get("ok") else 1)
