"""Автоматическая проверка интерфейса Shotter на дефекты: слипшиеся и вылезающие элементы, обрезанный текст,
низкие контролы, нажатие каждой кнопки, окна во всех темах и шрифтах.
Запуск: QT_QPA_PLATFORM=offscreen .venv/bin/python tests/ui_audit.py"""
import asyncio  # до подмены Popen: в Windows asyncio наследует от него свой класс
import os, sys, tempfile, shutil, time, traceback
from pathlib import Path
os.environ["SHOTTER_DIR"] = tempfile.mkdtemp(prefix="shotter_test_")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from PyQt6.QtWidgets import (QApplication, QWidget, QCheckBox, QPushButton, QLineEdit, QComboBox, QSlider, QLabel, QToolButton,
                             QFileDialog, QColorDialog, QMessageBox, QAbstractScrollArea, QAbstractButton, QTableWidget)
from PyQt6.QtGui import QImage, QPixmap, QColor, QPainter, QFont, QFontMetrics, QPalette
from PyQt6.QtCore import QRect, QPoint, QTimer, Qt
from PyQt6 import QtCore


class TestSettings(QtCore.QSettings):
    """Настройки теста лежат в его временной папке: настоящие настройки пользователя тест не читает и не стирает."""
    def __init__(self, *_):
        super().__init__(os.path.join(os.environ["SHOTTER_DIR"], "prefs.ini"), QtCore.QSettings.Format.IniFormat)


QtCore.QSettings = TestSettings  # до импорта кода: он создаёт настройки при загрузке
from whole import main
main.Translator.program = staticmethod(lambda: "")  # аудит нажимает все кнопки: без настоящего перевода и загрузки языков
main.QDesktopServices.openUrl = staticmethod(lambda url: True)  # и без открытия ссылок в браузере
assert Path(main.prefs.s.fileName()).parent.resolve() == Path(os.environ["SHOTTER_DIR"]).resolve(), "тест не изолирован от настоящих настроек"

ERRORS = []
sys.excepthook = lambda t, v, tb: ERRORS.append("".join(traceback.format_exception(t, v, tb))[-400:])
app = QApplication([]); app.setQuitOnLastWindowClosed(False); app.setStyleSheet(main.TOOLTIP_CSS); main.prefs.s.clear()
# модальные окна и внешние действия заглушены, чтобы тест не зависал
QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: ("", "")); QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: ("", ""))
QFileDialog.getExistingDirectory = staticmethod(lambda *a, **k: ""); QColorDialog.getColor = staticmethod(lambda *a, **k: QColor("#12abef"))
QMessageBox.exec = lambda self: 0
main.subprocess.run = lambda *a, **k: None; main.subprocess.Popen = lambda *a, **k: None
main.QDesktopServices.openUrl = staticmethod(lambda u: True); QApplication.quit = staticmethod(lambda: None)
try:
    from PyQt6.QtPrintSupport import QPrintDialog
    QPrintDialog.exec = lambda self: 0
except Exception: pass

RESULTS = {"проверок": 0, "замечаний": 0}
SEEN = set()
WHERE = {}
FAILS = []
def fail(ctx, msg):
    RESULTS["замечаний"] += 1; FAILS.append(f"[{ctx}] {msg}")
def ok_count(n=1): RESULTS["проверок"] += n

tbl = QImage(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "audit_table.png"))
if tbl.isNull():  # таблица для тестов: рисуем сами
    pm = QPixmap(900, 360); pm.fill(QColor("white")); p = QPainter(pm); p.setFont(QFont("Helvetica", 22))
    hdr = ["Месяц", "Выручка", "Расходы", "Рост"]; data = [["Январь", "1 245 300", "845 000", "4,5%"], ["Февраль", "1 390 800", "910 400", "11,7%"], ["Март", "1 120 000", "880 000", "-19,5%"], ["Апрель", "1 560 200", "990 300", "39,3%"]]
    for ri, row in enumerate([hdr] + data):
        for ci, v in enumerate(row): p.drawText(QRect(30 + ci * 210, 20 + ri * 56, 190, 46), int((Qt.AlignmentFlag.AlignLeft if ci == 0 else Qt.AlignmentFlag.AlignRight).value | Qt.AlignmentFlag.AlignVCenter.value), v)
    p.end(); tbl = pm.toImage()
STUB = type("A", (), {"settings": main.QSettings("Shotter", "Shotter"), "restart": lambda s: None, "run": lambda s, k: None, "copy_history": lambda s, p: None, "clear_history": lambda s: None,
                      "ocr_path": lambda s, p: None, "edit_path": lambda s, p: None, "chart_path": lambda s, p: None, "pin_image": lambda s, i: None, "_pin": lambda s, *a: None})()

def seed_history():
    for i in range(6):
        pm = QPixmap(640, 360); pm.fill(QColor(["#fff4d6", "#4a90d9", "white"][i % 3])); p = QPainter(pm); p.setFont(QFont("Helvetica", 26)); p.drawText(30, 80, f"Снимок {i} договор"); p.end()
        main.save_history(pm.toImage()); time.sleep(0.015)
    main.save_text_history("Распознанный текст про отпуск и билеты в Сочи на июль")

def dataset(rows): return main.dataset_from_rows(main.with_header(rows), "Заголовок")

def make_windows():
    w = {}
    w["Настройки"] = main.SettingsWindow()
    w["Знакомство"] = main.OnboardingWindow(STUB)
    w["Библиотека"] = main.LibraryWindow(STUB)
    ds = dataset(main.build_table(main.ocr_words(tbl))["rows"]) if main.build_table(main.ocr_words(tbl)) else None
    w["График"] = main.ChartWindow(STUB, ds)
    wide = [["Название заказа очень длинное", "Дата поставки", "Количество штук", "Цена за единицу", "Сумма всего", "Скидка", "Налог", "Итог", "Статус", "Комментарий менеджера"]] + \
           [[f"Позиция номер {i} с длинным названием", f"{i:02d}.07.2026", str(i), f"{i * 1000}", f"{i * 5000}", f"{i}%", f"{i * 120}", f"{i * 4900}", "Доставлен", "ок"] for i in range(1, 31)]
    w["График: широкая таблица 10×31"] = main.ChartWindow(STUB, dataset(wide))
    w["Текст"] = main.TextResultWindow("Очень длинная строка " * 40 + "\n" + "Короткая")
    w["Текст с QR"] = main.TextResultWindow("Оплата", ["https://example.com/" + "x" * 300, "WIFI:S:home;P:1;;"])
    w["Длинный снимок"] = main.ScrollPanel()
    return w

def polished(c):
    c.ensurePolished(); return c

def text_of(c):
    if isinstance(c, main.Btn): return c.label
    t = getattr(c, "text", None)
    return t() if callable(t) else ""

def inside_scroll(c):
    p = c.parentWidget()
    while p is not None:
        if isinstance(p, QAbstractScrollArea) and p is not c: return True
        p = p.parentWidget()
    return False

def native_menus():
    return [w for w in app.topLevelWidgets() if isinstance(w, main.QMenu) and w.isVisible()]


def close_popups():
    for w in app.topLevelWidgets():
        if isinstance(w, (main.PopupMenu, main.BackdropPicker, main.TitleInput)):
            try: w.close()
            except RuntimeError: pass


def check_widget_tree(ctx, root):
    ok_count()
    for c in [root] + root.findChildren(QWidget):
        if c.isVisible(): SEEN.add(type(c).__name__); WHERE.setdefault(type(c).__name__, ctx)
    allw = [root] + [c for c in root.findChildren(QWidget) if c.isVisible()]
    for parent in allw:
        kids = [c for c in parent.children() if isinstance(c, QWidget) and c.isVisible() and not c.isWindow()]
        if isinstance(parent, QAbstractScrollArea) or inside_scroll(parent) and not isinstance(parent, QWidget): continue
        for i, a in enumerate(kids):
            ga = a.geometry()
            if not inside_scroll(a) and not isinstance(parent, QAbstractScrollArea):
                pr = parent.rect().adjusted(-1, -1, 1, 1)
                if not pr.contains(ga) and ga.width() > 0 and not isinstance(parent, (QTableWidget,)):
                    # вылезание за родителя допустимо только внутри прокрутки
                    if not inside_scroll(parent) and not any(isinstance(x, QAbstractScrollArea) for x in [parent]):
                        fail(ctx, f"{type(a).__name__}«{text_of(a)[:24]}» выходит за пределы {type(parent).__name__}: {ga.getRect()} из {parent.rect().getRect()}")
            for b in kids[i + 1:]:
                gb = b.geometry(); ia = ga.intersected(gb)
                if ia.width() > 2 and ia.height() > 2 and not ga.contains(gb) and not gb.contains(ga):
                    fail(ctx, f"наложение {type(a).__name__}«{text_of(a)[:20]}» × {type(b).__name__}«{text_of(b)[:20]}» {ia.width()}×{ia.height()}")
    for row in root.findChildren(main.Row):
        if not row.isVisible(): continue
        kids = [k for k in row.children() if isinstance(k, QWidget) and k.isVisible()]
        if kids:
            top = min(k.geometry().top() for k in kids); bottom = row.height() - max(k.geometry().bottom() for k in kids) - 1
            if top < 6 or bottom < 6: fail(ctx, f"в строке «{text_of(row.findChildren(QLabel)[0]) if row.findChildren(QLabel) else ''}» мало отступа: сверху {top}, снизу {bottom}")
    for row in root.findChildren(main.Row):  # подпись и элемент справа стоят на одной линии
        if not row.isVisible() or len(row.children()) < 3: continue
        kids = [k for k in row.children() if isinstance(k, QWidget) and k.isVisible()]
        if len(kids) == 2 and kids[0].geometry().height() < row.height():
            d = abs(kids[0].geometry().center().y() - kids[1].geometry().center().y())
            if d > 4 and kids[0].geometry().right() < kids[1].geometry().left(): fail(ctx, f"в строке подпись и элемент справа не на одной линии: разница {d} px")
    for hk in root.findChildren(main.HotkeyEdit):
        if hk.isVisible() and hk.height() != 30: fail(ctx, f"плашка сочетания {hk.height()} px вместо 30")
    for c in root.findChildren(QWidget):
        if not c.isVisible(): continue
        polished(c)
        t = text_of(c)
        fm = QFontMetrics(c.font())
        if isinstance(c, QCheckBox) and t:
            need = 18 + 9 + fm.horizontalAdvance(t) + 4
            if c.width() < need: fail(ctx, f"галочка «{t}» обрезает текст: нужно {need}, есть {c.width()}")
            if c.height() < 22: fail(ctx, f"галочка «{t}» ниже 22 px: {c.height()}")
        elif isinstance(c, QPushButton) and t and not c.objectName():
            if isinstance(c, main.HotkeyEdit): continue
            need = fm.horizontalAdvance(t) + 24
            if c.width() < need: fail(ctx, f"кнопка «{t}» обрезает текст: нужно {need}, есть {c.width()}")
            if c.height() < 28: fail(ctx, f"кнопка «{t}» ниже 28 px: {c.height()}")
        elif isinstance(c, (QLineEdit, QComboBox)) and c.height() < 28 and not c.objectName() and c.window() is root:
            fail(ctx, f"{type(c).__name__} ниже 28 px: {c.height()}")
        elif isinstance(c, QSlider) and c.orientation() == Qt.Orientation.Horizontal and c.height() < 20:
            fail(ctx, f"ползунок ниже 20 px: {c.height()}")
        elif isinstance(c, QLabel) and t and not isinstance(c, main.Muted) and not c.wordWrap() and c.pixmap().isNull() if isinstance(c, QLabel) else False:
            if c.width() + 2 < fm.horizontalAdvance(t) and not c.toolTip(): fail(ctx, f"подпись «{t[:30]}» не помещается: нужно {fm.horizontalAdvance(t)}, есть {c.width()}")
        elif isinstance(c, main.Muted) and not c.elide and t:
            if c.width() + 2 < QFontMetrics(c.font()).horizontalAdvance(t): fail(ctx, f"пояснение «{t[:30]}» не помещается: нужно {QFontMetrics(c.font()).horizontalAdvance(t)}, есть {c.width()}")
    scr = QRect(0, 0, 1280, 800)  # самый маленький экран, который поддерживаем
    if root.isWindow() and root.windowFlags() & Qt.WindowType.WindowTitleHint and (root.width() > scr.width() or root.height() > scr.height()):
        fail(ctx, f"окно больше экрана: {root.width()}×{root.height()} при экране {scr.width()}×{scr.height()}")

def press_everything(ctx, root):
    """Нажимает каждую кнопку, переключает галочки, ползунки и списки: ничего не должно падать."""
    n0 = len(ERRORS)
    for b in root.findChildren(QAbstractButton):
        if not b.isVisible() or not b.isEnabled(): continue
        ok_count()
        try:
            if b.text() in ("Закрыть",): continue
            b.click()
            if native_menus(): fail(ctx, f"кнопка «{text_of(b)}» открыла системное меню вместо меню приложения")
            close_popups()
        except Exception as ex: fail(ctx, f"кнопка «{text_of(b)}» упала: {ex}")
    for cb in root.findChildren(QComboBox):
        for i in range(cb.count()): ok_count(); cb.setCurrentIndex(i)
        if cb.count() > 1 and cb.isVisible():  # в раскрытом списке выбранная строка должна отличаться от остальных
            ok_count(); cb.setCurrentIndex(0); cb.showPopup(); app.processEvents(); view = cb.view()
            img = view.viewport().grab().toImage()
            r0, r1 = view.visualRect(view.model().index(0, 0)), view.visualRect(view.model().index(1, 0))
            sel = img.pixelColor(r0.left() + 4, r0.center().y())  # у левого края строки, где нет букв
            oth = img.pixelColor(r1.left() + 4, r1.center().y())
            diff = abs(sel.red() - oth.red()) + abs(sel.green() - oth.green()) + abs(sel.blue() - oth.blue())
            if diff < 60: fail(ctx, f"список «{cb.currentText()}»: выбранная строка не подсвечена (разница цвета {diff})")
            cb.hidePopup()
    for sl in root.findChildren(QSlider):
        lo, hi = sl.minimum(), sl.maximum(); ok_count(); sl.setValue(lo); sl.setValue(hi); sl.setValue((lo + hi) // 2)
    app.processEvents()
    for e in ERRORS[n0:]: fail(ctx, "исключение при нажатиях: " + e.replace("\n", " | ")[-300:])

def run_windows(theme, family):
    main.is_dark = lambda d=(theme == "dark"): d
    pal = QPalette(); pal.setColor(QPalette.ColorRole.Window, QColor("#2a2a2c" if theme == "dark" else "#f2f2f4")); pal.setColor(QPalette.ColorRole.WindowText, QColor("#f5f5f7" if theme == "dark" else "#1d1d1f")); app.setPalette(pal)
    f = QFont(family, 13) if family else QFont(); app.setFont(f)
    for name, w in make_windows().items():
        ctx = f"{name} | {theme} | {family or 'системный'}"
        w.show(); app.processEvents(); app.processEvents()
        check_widget_tree(ctx, w)
        press_everything(ctx, w)
        w.close()

def run_editor():
    for W, H in ((1097, 617), (1280, 720), (1366, 768), (1280, 800), (1440, 900), (1728, 1117), (2560, 1440)):
        pm = QPixmap(W, H); pm.fill(QColor("#889")); ov = main.Overlay(pm, QRect(0, 0, W, H)); ov.show()
        import random; rnd = random.Random(W)
        for k in range(120):
            sw, sh = rnd.choice([(40, 30), (120, 80), (200, 120), (400, 300), (900, 500), (W - 20, H - 20)]); sw, sh = min(sw, W - 4), min(sh, H - 4)
            sx, sy = rnd.randint(0, W - sw), rnd.randint(0, H - sh)
            ov.sel = QRect(sx, sy, sw, sh); ov.title_text = rnd.choice(["", "Заголовок"]); bar, rail = ov._layout_panels(); ok_count()
            if bar.intersects(rail): fail(f"панели {W}×{H}", f"перекрытие при выделении {ov.sel.getRect()}")
            if not QRect(0, 0, W, H).contains(bar) or not QRect(0, 0, W, H).contains(rail): fail(f"панели {W}×{H}", f"вне экрана при выделении {ov.sel.getRect()}: {bar.getRect()} {rail.getRect()}")
        ov.close()

def run_image_editor():
    """Готовая картинка в редакторе: панели на экране и не перекрываются, картинка не закрыта полосой прокрутки."""
    for w, h in ((40, 30), (900, 600), (2560, 1440), (5000, 3000), (900, 12000), (9000, 300)):
        im = QImage(w, h, QImage.Format.Format_RGB32); im.fill(QColor("white")); ctx = f"картинка {w}×{h}"
        host = main.EditorHost(im, app.primaryScreen()); host.show(); host.start(); app.processEvents(); ov = host.overlay
        for pos in (0, host.scroll.verticalScrollBar().maximum()):
            host.scroll.verticalScrollBar().setValue(pos); bar, rail = ov._layout_panels(); area = ov._bounds(); ok_count()
            if bar.intersects(rail): fail(ctx, "панели перекрываются")
            if not area.contains(bar) or not area.contains(rail): fail(ctx, f"панели вне экрана: {bar.getRect()} {rail.getRect()} из {area.getRect()}")
        ok_count()
        if host.scroll.viewport().width() < ov.width(): fail(ctx, f"край картинки закрыт: видно {host.scroll.viewport().width()} из {ov.width()}")
        ov.close(); app.processEvents()

def run_editor_buttons():
    for theme in ("dark", "light"):
        main.is_dark = lambda d=(theme == "dark"): d
        pm = QPixmap.fromImage(tbl)
        probe = main.Overlay(pm, QRect(0, 0, pm.width(), pm.height())); probe.sel = QRect(0, 0, pm.width(), pm.height()); probe.show(); probe._place_toolbar()
        check_widget_tree(f"Редактор | {theme}", probe.toolbar); check_widget_tree(f"Боковая панель | {theme}", probe.rail)
        total = len(probe.toolbar.findChildren(main.Btn)) + len(probe.rail.findChildren(main.Btn)); probe.close()
        for idx in range(total):  # каждая кнопка на свежем окне: некоторые закрывают редактор
            ov = main.Overlay(pm, QRect(0, 0, pm.width(), pm.height())); ov.sel = QRect(0, 0, pm.width(), pm.height()); ov.show(); ov._place_toolbar()
            btns = ov.toolbar.findChildren(main.Btn) + ov.rail.findChildren(main.Btn)
            b = btns[idx]; ok_count(); n0 = len(ERRORS)
            if b.menu() is not None: fail(f"Редактор кнопка {b.kind or b.label}", "у кнопки системное меню")
            try:
                b.click()
                if native_menus(): fail(f"Редактор кнопка {b.kind or b.label}", "открылось системное меню вместо меню приложения")
                close_popups()
            except Exception as ex: fail(f"Редактор кнопка {b.kind or b.label}", f"упала: {ex}")
            for e in ERRORS[n0:]: fail(f"Редактор кнопка {b.kind or b.label}", e.replace("\n", " | ")[-260:])
            try: ov.close()
            except RuntimeError: pass

def run_onboarding_hotkeys():
    main.is_dark = lambda: True
    w = main.OnboardingWindow(STUB); w.show(); ok_count()
    if len(w.hk_edits) != 3: fail("Знакомство", "нет полей для сочетаний клавиш"); return
    old = {a: getattr(main.prefs, a) for a in w.hk_edits}
    w.hk_edits["hk_full"].picked.emit("<cmd>+<shift>+8"); ok_count()
    if main.prefs.hk_full != "<cmd>+<shift>+8": fail("Знакомство", "сочетание не сохранилось")
    w.hk_edits["hk_ocr"].picked.emit("<cmd>+<shift>+8"); ok_count()
    if main.prefs.hk_ocr == "<cmd>+<shift>+8": fail("Знакомство", "принято сочетание, уже занятое другим действием")
    for a, v in old.items(): setattr(main.prefs, a, v)
    w.close()


def run_static():
    """Системные меню QMenu разрешены только в запасном меню трея; везде должно быть меню приложения."""
    import re
    src = "\n".join(p.read_text(encoding="utf-8") for p in sorted((Path(__file__).resolve().parent.parent / "shotter").glob("*.py")))
    for blk in re.split(r"\n(?=    def |def |class )", src):
        head = blk.splitlines()[0] if blk.splitlines() else ""
        for pat in ("QMenu(", ".setMenu(", ".addMenu("):
            ok_count()
            if pat in blk and "_build_qt_tray" not in head and not head.startswith("class PopupMenu"):
                fail("Системные меню в коде", f"{pat} в «{head.strip()[:60]}»")


def run_popups():
    scr = app.primaryScreen().availableGeometry()
    for pos in (QPoint(0, 0), QPoint(scr.right() - 5, 10), QPoint(scr.right() - 5, scr.bottom() - 5), QPoint(10, scr.bottom() - 5), QPoint(500, 400)):
        for mk in (lambda: main.PopupMenu([("copy", "Копировать", lambda: None), ("ocr", "Распознать текст очень длинной подписью", lambda: None), None, ("trash", "Удалить", lambda: None, True)]),
                   lambda: main.BackdropPicker(), lambda: main.TitleInput("", lambda t: None)):
            w = mk(); w.popup(pos); app.processEvents(); ok_count()
            if not scr.contains(w.geometry()): fail("всплывающие окна", f"{type(w).__name__} вышло за экран при {pos.x(),pos.y()}: {w.geometry().getRect()}")
            check_widget_tree(f"{type(w).__name__}", w); w.close()

def run_notch():
    seed_history()
    for top in (32, 38, 50, 10):
        n = main.NotchPanel({k: (lambda *a: None) for k in ("region", "full", "timer", "ocr", "settings", "ocr_path", "edit_path", "library", "chart_path")})
        n.notch = (top != 10, 278, top); n.top = top; n.geo = QRect(0, 0, 1512, 982)
        n.shelf = [os.path.join(os.environ["SHOTTER_DIR"], "История", f) for f in os.listdir(os.path.join(os.environ["SHOTTER_DIR"], "История")) if f.endswith(".png")][:6]
        n._layout_children(); n.show(); n.refresh(); n.mode = "full"; n._set_mode("full", animate=False); app.processEvents(); ok_count()
        check_widget_tree(f"Вырез top={top}", n)
        for it in n.thumbs:
            r = it.geometry()
            if not n.rect().contains(r): fail(f"Вырез top={top}", f"миниатюра вне панели {r.getRect()}")
        n.toast_has_pic = False; n.toast_txt.setText("✓ Текст скопирован<br>" + "очень длинный фрагмент текста " * 5); n.mode = "toast"; n._set_mode("toast", animate=False); n._layout_children(); app.processEvents(); ok_count()
        if not n.rect().contains(n.toast_txt.geometry()): fail(f"Вырез toast top={top}", f"текст уведомления вне панели {n.toast_txt.geometry().getRect()}")
        n.close()

def run_pin():
    img = tbl; w = main.PinWindow(img, QRect(100, 100, img.width(), img.height()), 1.0); w.show()
    from PyQt6.QtGui import QWheelEvent
    from PyQt6.QtCore import QPointF
    for d in list(range(120, 3000, 400)) + list(range(-120, -4000, -400)):
        w.wheelEvent(QWheelEvent(QPointF(50, 50), QPointF(150, 150), QPoint(0, 0), QPoint(0, d), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)); ok_count()
        if w.width() < 1 or w.height() < 1 or not 0.09 <= w.scale <= 6.01: fail("Закрепление", f"масштаб/размер вышли за границы: {w.scale} {w.size()}")
    w.close()

def run_charts_fuzz():
    import random; rnd = random.Random(7)
    for it in range(80):
        n = rnd.choice([1, 2, 3, 5, 8, 14, 30, 60]); k = rnd.choice([1, 2, 3, 5])
        mode = rnd.choice(["pos", "neg", "mix", "zero", "same", "huge", "tiny", "ints", "frac"])
        def val():
            return {"pos": rnd.uniform(1, 1000), "neg": -rnd.uniform(1, 1000), "mix": rnd.uniform(-500, 800), "zero": 0.0, "same": 42.0, "huge": rnd.uniform(1e8, 9e11), "tiny": rnd.uniform(0.0001, 0.009), "ints": float(rnd.randint(0, 50)), "frac": rnd.uniform(0, 3)}[mode]
        names = ["Янв", "Очень длинное название категории номер", "A", "№ 10", "Q1 2026"]
        ds = {"title": rnd.choice(["", "Короткий", "Очень длинный заголовок графика, который не должен вылезать за края картинки никак"]), "categories": [rnd.choice(names) + (f" {i}" if i % 3 == 0 else "") for i in range(n)],
              "series": [{"name": rnd.choice(["Выручка", "Расходы (руб.)", "Показатель очень длинного названия"]) + str(si), "values": [val() for _ in range(n)]} for si in range(k)], "unit": rnd.choice(["", "%"]), "rows": []}
        for kind in ("bar", "line", "pie"):
            for dark in (False, True):
                ok_count()
                try:
                    img = main.render_chart(ds, kind, None, dark, 1.0, rnd.choice([True, False]))
                    if img.isNull() or img.width() != 1280: fail("Графики", f"битый рендер {kind} n={n} k={k} {mode}")
                except Exception as ex: fail("Графики", f"исключение {kind} n={n} k={k} {mode}: {ex}")
    for text in ("", "abc", "1 234,5", "—", "12%%", "1e5", "٣", "１２３", "(−5,5)", "9" * 40, "1,2,3,4", "0,0", ".5", "5.", "-", "+7", "100 000 000 000", "3,14159", "15 400 руб. за шт", "12.03.2024 14:30"):
        ok_count()
        try: main.parse_number(text)
        except Exception as ex: fail("Разбор чисел", f"исключение на «{text}»: {ex}")

def run_table_extraction():
    """Таблицы разной вёрстки: должны находиться и давать верные ряды."""
    def render(header_lines, rows, widths, aligns, font=20, grid=False, zebra=False, tight=False):
        W = sum(widths) + 60; H = 40 + 60 * len(header_lines) + 56 * len(rows)
        pm = QPixmap(W, H); pm.fill(QColor("white")); p = QPainter(pm); f = QFont("Helvetica", font); y = 20
        def line(vals, yy, bold):
            p.setFont(QFont("Helvetica", font, 75 if bold else 50)); x = 20
            for v, w, al in zip(vals, widths, aligns):
                p.drawText(QRect(x + 8, yy, w - 36, 46), int((Qt.AlignmentFlag.AlignLeft if al == "L" else Qt.AlignmentFlag.AlignRight).value | Qt.AlignmentFlag.AlignVCenter.value), v); x += w
        for hl in header_lines: line(hl, y, True); y += 44
        for i, r in enumerate(rows):
            if zebra and i % 2: p.fillRect(10, y, W - 20, 50, QColor("#f2f2f7"))
            line(r, y, False); y += 56
        if grid:
            p.setPen(QColor("#cccccc")); x = 20
            for w in widths: p.drawLine(x, 10, x, H - 10); x += w
        p.end(); return pm.toImage()
    cases = {
        "заголовок 1 строка, 3 числовых": ([["Месяц", "Выручка", "Расходы", "Прибыль"]], [["Янв", "120 000", "80 000", "40 000"], ["Фев", "150 000", "90 000", "60 000"], ["Мар", "130 000", "95 000", "35 000"]], [150, 170, 170, 170], "LRRR"),
        "заголовок 2 строки": ([["Номер", "", "Цена"], ["заказа", "Товар", "(руб.)"]], [["101", "Ноутбук", "2 500"], ["102", "Мышь", "1 200"], ["103", "Экран", "9 800"]], [150, 200, 160], "LLR"),
        "без заголовка": (None, [["Яблоки", "120"], ["Груши", "85"], ["Бананы", "240"]], [260, 150], "LR"),
        "проценты и минус": ([["Регион", "Доля", "Рост"]], [["Север", "34,5%", "-2,1%"], ["Юг", "28,0%", "3,4%"], ["Запад", "37,5%", "1,0%"]], [180, 150, 150], "LRR"),
        "валюта": ([["Статья", "Сумма"]], [["Аренда", "$1 200"], ["Зарплата", "$8 400"], ["Связь", "$320"]], [220, 160], "LR"),
        "годы как подписи": ([["Год", "Продажи"]], [["2022", "100"], ["2023", "140"], ["2024", "190"]], [140, 160], "LR"),
        "зебра и сетка": ([["Товар", "Кол-во", "Сумма"]], [["Стол", "4", "16 000"], ["Стул", "12", "18 000"], ["Шкаф", "2", "22 000"]], [200, 120, 170], "LRR"),
        "мелкий шрифт": ([["Имя", "Баллы"]], [["Анна", "91"], ["Борис", "78"], ["Вера", "85"], ["Глеб", "66"]], [180, 130], "LR"),
    }
    for name, (hdr, rows, widths, aligns) in cases.items():
        img = render(hdr or [], rows, list(widths), aligns, font=16 if "мелкий" in name else 20, grid="сетка" in name, zebra="зебра" in name)
        ok_count()
        try:
            t = main.build_table(main.ocr_words(img))
            if not t: fail("Таблицы", f"«{name}»: таблица не найдена"); continue
            ds = main.dataset_from_rows(main.with_header(t["rows"]), t["title"])
            if not ds: fail("Таблицы", f"«{name}»: нет числовых рядов, строки={t['rows']}"); continue
            exp_cats = len(rows); got_cats = len(ds["categories"])
            if got_cats != exp_cats: fail("Таблицы", f"«{name}»: категорий {got_cats}, ожидали {exp_cats}: {ds['categories']}")
        except Exception as ex: fail("Таблицы", f"«{name}»: исключение {ex}")

def guarded(fn, *a):
    try: fn(*a)
    except Exception: fail(f"сбой самого прогона в {fn.__name__}{a}", traceback.format_exc()[-500:].replace("\n", " | "))


if __name__ == "__main__":
    t0 = time.time()
    seed_history()
    for theme in ("dark", "light"):
        for family in (None, "Verdana", "Courier New"):
            guarded(run_windows, theme, family)
    app.setFont(QFont()); main.is_dark = lambda: True
    for fn in (run_static, run_editor, run_image_editor, run_onboarding_hotkeys, run_popups, run_notch, run_pin, run_charts_fuzz, run_table_extraction, run_editor_buttons):  # кнопки редактора последними: они удаляют окна
        guarded(fn)
    # опись: каждый вид стандартного элемента должен быть оформлен нашим стилем (UI_CSS) или быть нашим собственным
    styled = {"QWidget", "QLabel", "QPushButton", "QLineEdit", "QComboBox", "QCheckBox", "QSlider", "QScrollBar", "QScrollArea", "QTableWidget",
              "QPlainTextEdit", "QListWidget", "QFrame", "QHeaderView", "QSplitter", "QSplitterHandle", "QTableCornerButton", "QAbstractScrollAreaFilter",
              "QComboBoxPrivateContainer", "QComboBoxListView", "QListView", "QTableView", "QStyledItemDelegate", "QLineEdit", "QPlainTextDocumentLayout",
              "QWidgetLineControl", "QToolButton", "QMenu", "QStackedWidget"}
    own = {n for n in SEEN if hasattr(main, n)}
    unknown = sorted(n for n in SEEN if n not in styled and n not in own)
    for n in unknown: fail("Опись элементов", f"вид элемента «{n}» не оформлен нашим стилем (впервые в: {WHERE.get(n)})")
    uniq = list(dict.fromkeys(FAILS))
    print("Виды элементов в окнах:", ", ".join(sorted(SEEN - own)))
    print(f"\nПроверок выполнено: {RESULTS['проверок']}, замечаний: {len(uniq)} (повторов скрыто: {len(FAILS) - len(uniq)}), время {time.time() - t0:.0f} с")
    for f in uniq[:80]: print("  ✗", f)
    if ERRORS: print("необработанные исключения:", len(ERRORS)); [print("   ", e.replace('\n', ' | ')) for e in ERRORS[:6]]
    shutil.rmtree(os.environ["SHOTTER_DIR"], ignore_errors=True)
