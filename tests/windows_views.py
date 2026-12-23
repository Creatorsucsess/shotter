"""Снимки всех окон Shotter в Windows для просмотра глазами. Запуск: python tests/windows_views.py папка"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["SHOTTER_DIR"] = tempfile.mkdtemp(prefix="shotter_views_")
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
from PyQt6.QtCore import QRect, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

app = QApplication([])
app.setQuitOnLastWindowClosed(False)
from whole import main

app.setStyleSheet(main.TOOLTIP_CSS)
OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
stub = type("A", (), {"settings": main.QSettings("ShotterViews", "ShotterViews"), "restart": lambda s: None})()
img = main.sample()
for _ in range(4):
    main.save_history(img)
    QTest.qWait(15)
main.save_text_history("Распознанный текст про отпуск")
rows = [["Месяц", "Выручка", "Расходы"], ["Январь", "1 245", "845"], ["Февраль", "1 390", "910"], ["Март", "1 120", "880"]]
windows = {"settings": main.SettingsWindow, "onboarding": lambda: main.OnboardingWindow(stub),
           "library": lambda: main.LibraryWindow(stub), "scroll_panel": main.ScrollPanel,
           "text": lambda: main.TextResultWindow("Привет, мир", ["https://example.com/shotter"]),
           "chart": lambda: main.ChartWindow(stub, main.dataset_from_rows(rows, "Продажи"))}


def save(name):
    QTest.qWait(700)
    app.primaryScreen().grabWindow(0).save(str(OUT / f"{name}.png"))


for name, make in windows.items():
    w = make()
    w.move(120, 60)
    w.show()
    save(name)
    if name == "settings":
        for i in range(1, 4):
            w.tabs.button(i).click()
            save(f"settings_{i}")
    w.close()
panel = main.NotchPanel({k: (lambda *a: None) for k in ("region", "full", "timer", "ocr", "settings", "ocr_path",
                                                      "edit_path", "library", "chart_path")})
panel.show()
panel.refresh()
panel._set_mode("full")
save("panel")
panel.close()
host = main.EditorHost(img, app.primaryScreen())
host.show()
host.start()
save("image_editor")
host.close()
print("готово:", len(list(OUT.glob("*.png"))))
os._exit(0)
