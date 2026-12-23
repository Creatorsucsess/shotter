"""Поиск личных данных на снимке, которые стоит скрыть."""
import re

from PyQt6.QtCore import QPoint
from PyQt6.QtGui import QColor, QImage, QPainter

from .config import log, prefs
from .drawing import Ann, draw_ann
from .vision import ScanError, _read_lines, engine, find_faces

DATE_LIKE = re.compile(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}|\d{4}-\d{1,2}-\d{1,2}")
IPV4 = re.compile(r"(?:\d{1,3}\.){3}\d{1,3}")
TLDS = {"com", "net", "org", "ru", "su", "рф", "io", "dev", "app", "cloud", "local", "internal", "corp", "lan",
        "ua", "by", "kz", "de", "uk", "fr", "es", "it", "nl", "pl", "cz", "ch", "eu", "us", "info", "biz",
        "online", "site", "tech", "xyz", "me", "co", "ai", "cc", "tv", "gov", "edu", "ru.net", "cn", "jp"}


def _phone_ok(text, m):
    t = m.group()
    digits = re.sub(r"\D", "", t)
    if not 10 <= len(digits) <= 15 or DATE_LIKE.search(t) or IPV4.fullmatch(t.strip()):
        return False  # дата, время и IP-адрес телефоном не считаются
    if t.isdigit() and len(digits) >= 13:
        return False  # длинный номер заказа или отметка времени
    if re.fullmatch(r"\d{1,3}(?:\s\d{3})+", t):
        return False  # сумма с разрядами: «1 234 567 890»
    return text[m.end():m.end() + 1] != ":"  # «21.10.2026 15:30» — это время, а не номер


def _card_ok(text, m):
    """Сплошной номер должен сойтись по контрольной сумме. Записанный группами закрываем в любом случае:
    распознавание могло ошибиться в цифре, а пропустить настоящую карту хуже, чем скрыть лишнее."""
    t = m.group().strip()
    if re.fullmatch(r"\d{4}([ -])\d{4}\1\d{4}\1\d{1,7}|\d{4}[ -]\d{6}[ -]\d{5}", t):
        return True
    nums = [int(ch) for ch in reversed(re.sub(r"\D", "", t))]
    total = sum(nums[::2]) + sum(sum(divmod(n * 2, 10)) for n in nums[1::2])
    return total > 0 and total % 10 == 0


def _ip_ok(text, m):
    return all(int(o) <= 255 for o in m.group().split("."))


def _domain_ok(text, m):
    labels = m.group().lower().split(".")
    return len(labels) >= 2 and labels[-1] in TLDS and not all(x.isdigit() for x in labels)


# первое слово названий вида «слово-цифра», которые точно не имена хостов: модели, устройства, стандарты
NOT_HOSTS = {"claude", "gpt", "chatgpt", "gemini", "gemma", "llama", "mistral", "qwen", "deepseek", "grok", "opus",
             "sonnet", "haiku", "iphone", "ipad", "macbook", "airpods", "galaxy", "pixel", "python", "windows", "utf",
             "iso", "sha", "rfc", "cve", "covid", "rtx", "gtx", "usb", "hdmi"}


def _host_ok(text, m):
    t = m.group().lower()
    if t.split("-")[0] in NOT_HOSTS or re.fullmatch(r"(?:us|eu|ap|sa|ca|me|af|ru)-[a-z]+-\d[a-z]?", t):
        return False
    return len(t) >= 8 and any(ch.isdigit() for ch in t) and any(ch.isalpha() for ch in t)


def _aws_ok(text, m):
    t = m.group()  # путь к файлу такой же длины ключом не считается
    return (any(c.isdigit() for c in t) and any(c.isupper() for c in t) and any(c.islower() for c in t)
            and t.count("/") <= 3 and not t.startswith("/"))


# (тип, шаблон, чем склеивать перенесённые строки, проверка). Пустая склейка для почты и ключей: перенос режет их
# посреди слова. Порядок важен: более широкие находки (почта, домен) идут раньше узких (хост внутри домена).
SENSITIVE = [
    ("email", re.compile(r"[\w.+-]+\s?@\s?[\w-]+\.[\w.-]+"), ("",), None),  # OCR иногда вставляет пробел у @
    ("phone", re.compile(r"\+?\d[\d\s().-]{8,}\d"), (" ",), _phone_ok),
    ("card", re.compile(r"\b(?:\d[ -]?){13,19}\b"), ("", " "), _card_ok),
    ("token", re.compile(r"\b(?:(?:sk|pk)-[\w-]{16,}|gh[po]_\w{20,}|xox[bap]-[\w-]{10,}|AKIA[0-9A-Z]{16}|eyJ[\w-]{10,})"),
     ("",), None),
    ("token", re.compile(r"\b[A-Za-z0-9_\-]{32,}\b"), ("",), None),
    # ключ AWS: 40 знаков, внутри бывают «/» и «+»
    ("token", re.compile(r"(?<![A-Za-z0-9/+=])[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+=])"), ("",), _aws_ok),
    # значение бывает в кавычках ("password": "..."), а имя с хвостом (AWS_SECRET_ACCESS_KEY=...)
    ("secret", re.compile(r"(?i)(?:pass(?:word)?|пароль|token|токен|secret|api[_ -]?key|ключ)(?:[_-](?:access|key|id))*"
                          r"[\"'“”«»]?\s*[:=]\s*[\"'“”«»]?((?<=\")[^\"]+|(?<=')[^']+|\S+)"),
     (" ",), None),
    ("ip", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), (" ",), _ip_ok),
    ("domain", re.compile(r"(?i)\b(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-zа-я]{2,}\b"), ("",), _domain_ok),
    ("host", re.compile(r"(?i)\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+\b"), ("",), _host_ok),
]


def _line_boxes(lines):
    """Для распознанных строк: (текст, объект строки, рамка в долях картинки с началом слева сверху)."""
    out = []
    for c, top, k in lines:
        text = c.string()
        obs = c.boundingBoxForRange_error_((0, len(text)), None)[0]
        if obs is None or not text.strip():
            continue
        b = obs.boundingBox()
        out.append({"text": text, "obj": c, "x": b.origin.x, "w": b.size.width,
                    "t": top + k * (1 - b.origin.y - b.size.height), "h": k * b.size.height, "top": top, "k": k})
    return out


def _paragraphs(items):
    """Склеивает идущие друг под другом строки в абзацы: перенос и столбик считаются одним текстом."""
    paras = []
    for it in items:  # строки уже идут сверху вниз
        best, best_gap = None, None
        for para in paras:
            last = para[-1]
            gap = it["t"] - (last["t"] + last["h"])
            overlap = min(it["x"] + it["w"], last["x"] + last["w"]) - max(it["x"], last["x"])
            if -0.5 * last["h"] <= gap <= 0.9 * max(last["h"], it["h"]) and overlap > 0:
                if best is None or gap < best_gap:
                    best, best_gap = para, gap
        if best is not None:
            best.append(it)
        else:
            paras.append([it])
    return paras


def find_sensitive(img: QImage, enabled=None):
    """Прямоугольники (x, y, w, h в долях картинки, начало слева сверху) с конфиденциальным текстом.
    Находит и то, что перенесено на несколько строк или записано в столбик. Если проверка сорвалась: ScanError."""
    boxes = []
    enabled = prefs.blur_kinds() if enabled is None else enabled
    if not enabled:
        return boxes

    def add(box):
        x, y, w, h = box
        inner = []
        for old in boxes:  # не дублируем уже закрытое; более широкая находка заменяет узкую внутри неё
            bx, by, bw, bh = old
            ix = min(x + w, bx + bw) - max(x, bx)
            iy = min(y + h, by + bh) - max(y, by)
            if ix > 0 and iy > 0 and ix * iy > 0.6 * min(w * h, bw * bh):
                if w * h <= bw * bh:
                    return
                inner.append(old)
        for old in inner:
            boxes.remove(old)
        boxes.append(box)

    try:
        pic = engine.picture(img)
        for para in _paragraphs(_line_boxes(_read_lines(pic))):
            for kind, rx, joins, ok in SENSITIVE:
                if kind not in enabled:
                    continue
                for joiner in joins if len(para) > 1 else joins[:1]:
                    right = max(it["x"] + it["w"] for it in para)
                    text, spans, prev = "", [], None
                    for it in para:
                        if text:
                            # без пробела склеиваем только реально перенесённое: строка дошла до правого края абзаца
                            wrapped = prev["x"] + prev["w"] >= right - 0.05
                            text += joiner if wrapped else " "
                        spans.append((len(text), len(text) + len(it["text"]), it))
                        text += it["text"]
                        prev = it
                    for m in rx.finditer(text):
                        if ok and not ok(text, m):
                            continue
                        g = 1 if rx.groups else 0
                        ms, me = m.start(g), m.end(g)
                        for s0, s1, it in spans:  # каждая часть находки закрывается на своей строке
                            a, b = max(ms, s0), min(me, s1)
                            if b <= a:
                                continue
                            obs = it["obj"].boundingBoxForRange_error_((a - s0, b - a), None)[0]
                            if obs is None:
                                continue
                            bb = obs.boundingBox()
                            add((bb.origin.x, it["top"] + it["k"] * (1 - bb.origin.y - bb.size.height),
                                 bb.size.width, it["k"] * bb.size.height))
        if "face" in enabled:
            for x, y, w, h in find_faces(pic):  # рамка чуть шире лица: волосы и подбородок тоже закрываются
                add((max(0.0, x - w * 0.12), max(0.0, y - h * 0.15), min(1.0, w * 1.24), min(1.0, h * 1.3)))
    except Exception as ex:
        log.exception("поиск конфиденциального не сработал")
        raise ScanError(boxes) from ex
    return boxes


def hide_boxes(img: QImage, boxes) -> QImage:
    """Закрывает найденные рамки (в долях картинки) на готовом снимке, как в редакторе."""
    d, out = img.devicePixelRatio(), img.convertToFormat(QImage.Format.Format_ARGB32)
    out.setDevicePixelRatio(1.0)
    base = QImage(out)
    w, h = out.width() / d, out.height() / d
    p = QPainter(out)
    p.scale(d, d)
    for x, y, bw, bh in boxes:
        pts = [QPoint(int(x * w) - 5, int(y * h) - 3), QPoint(int((x + bw) * w) + 5, int((y + bh) * h) + 3)]
        draw_ann(p, Ann("blur", QColor("black"), 6, pts), base, d)
    p.end()
    out.setDevicePixelRatio(d)
    return out
