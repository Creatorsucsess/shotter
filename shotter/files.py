"""Чтение и запись картинок, история снимков."""
import json
import os
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QFile, QMarginsF, QRect, QSizeF
from PyQt6.QtGui import QGuiApplication, QImage, QImageReader, QPageSize, QPainter, QPdfWriter

from .config import FORMATS, HISTORY_DIR, HISTORY_KEEP, SAVE_DIR, WINDOWS, log


def make_dir(path) -> bool:
    """Создаёт папку; False, если она недоступна (диск отключён, нет прав)."""
    try:
        Path(path).mkdir(parents=True, exist_ok=True)
        return True
    except OSError as ex:
        log.warning("папка недоступна: %s", ex)
        return False


def write_image(img: QImage, path, fmt, quality=92) -> bool:
    path = str(path)
    if fmt == "pdf":
        if not os.access(Path(path).parent, os.W_OK):  # QPdfWriter об ошибке записи не сообщает
            return False
        w = QPdfWriter(path)
        w.setResolution(144)
        w.setPageSize(QPageSize(QSizeF(img.width() / 2, img.height() / 2), QPageSize.Unit.Point))
        w.setPageMargins(QMarginsF(0, 0, 0, 0))
        p = QPainter()
        if not p.begin(w):
            return False
        p.drawImage(QRect(0, 0, w.width(), w.height()), img)
        return p.end() and Path(path).exists()
    if fmt == "heic":  # Qt не умеет HEIC, отдаём системному sips
        tmp = Path(tempfile.gettempdir()) / f"shotter_{os.getpid()}.png"
        img.save(str(tmp), "PNG")
        r = subprocess.run(["sips", "-s", "format", "heic", "-s", "formatOptions", str(quality), str(tmp),
                            "--out", path], capture_output=True)
        tmp.unlink(missing_ok=True)
        return r.returncode == 0 and Path(path).exists()
    if fmt == "jpeg":
        img = img.convertToFormat(QImage.Format.Format_RGB32)
    name = {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "tiff": "TIFF", "bmp": "BMP"}[fmt]
    return img.save(path, name, quality if FORMATS[fmt][2] else -1)


def load_image(path) -> QImage:
    """Картинка из файла с учётом поворота камеры."""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    return reader.read()


IMAGE_FILES = f"Изображения (*.png *.jpg *.jpeg {'' if WINDOWS else '*.heic '}*.tif *.tiff *.bmp *.webp)"


def clipboard_image() -> QImage:
    """Картинка из буфера. Скопированный в Finder файл открываем сам: вместо него в буфере лежит только значок."""
    mime = QGuiApplication.clipboard().mimeData()
    for url in mime.urls() if mime is not None else []:
        img = load_image(url.toLocalFile()) if url.isLocalFile() else QImage()
        if not img.isNull():
            return img
    return QGuiApplication.clipboard().image()


def _prune_history():
    for old in recent_history(10_000)[HISTORY_KEEP:]:
        Path(old).unlink(missing_ok=True)
    clean_index()


def save_history(img: QImage) -> str:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    path = HISTORY_DIR / f"shot_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
    img.save(str(path))
    _prune_history()
    return str(path)


def save_text_history(text: str) -> str:
    """Распознанный текст тоже попадает в историю, чтобы его можно было найти и скопировать снова."""
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    path = HISTORY_DIR / f"ocr_{datetime.now():%Y%m%d_%H%M%S_%f}.txt"
    path.write_text(text, encoding="utf-8")
    _prune_history()
    return str(path)


def recent_history(n):
    """Последние снимки и распознанные тексты, новые первыми."""
    if not HISTORY_DIR.exists():
        return []
    files = [f for pat in ("shot_*.png", "ocr_*.txt") for f in HISTORY_DIR.glob(pat)]
    files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
    return [str(f) for f in files[:n]]


def load_index():
    """Распознанный текст по снимкам: {имя файла: текст}. Нужен для поиска в библиотеке."""
    try:
        return json.loads((HISTORY_DIR / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def trash(path) -> bool:
    """Удаление по команде пользователя: в Корзину, чтобы можно было вернуть."""
    if not Path(path).exists():
        return True
    ok = QFile.moveToTrash(str(path))
    ok = ok[0] if isinstance(ok, tuple) else ok
    if not ok:
        log.warning("не удалось переместить в Корзину: %s", path)
    return ok


def clear_history():
    """Вся история одной папкой в Корзину: так её легко вернуть. Сколько записей убрано; None, если не вышло."""
    files = recent_history(1_000_000)
    if not files:
        return 0
    box, moved = SAVE_DIR / f"Shotter, история {datetime.now():%Y-%m-%d %H.%M.%S}", []
    try:
        box.mkdir()
        for f in files:
            Path(f).rename(box / Path(f).name)
            moved.append(f)
        ok = trash(box)
    except OSError as ex:
        log.warning("история не очищена: %s", ex)
        ok = False
    if not ok:  # всё или ничего: возвращаем на место
        try:
            for f in moved:
                (box / Path(f).name).rename(f)
            box.rmdir()
        except OSError as ex:
            log.error("часть истории осталась в %s: %s", box, ex)
        return None
    clean_index()  # вместе со снимками уходит и распознанный с них текст
    return len(moved)


def clean_index():
    """Текст удалённых снимков на диске не остаётся."""
    index = load_index()
    if any(not (HISTORY_DIR / name).exists() for name in index):
        save_index(index)


def save_index(index):
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    for name in [n for n in index if not (HISTORY_DIR / n).exists()]:
        del index[name]
    tmp = HISTORY_DIR / "index.json.tmp"
    tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    tmp.replace(HISTORY_DIR / "index.json")


def read_text_file(path, limit=100_000):
    try:
        return Path(path).read_text(encoding="utf-8")[:limit]
    except OSError:
        return ""
