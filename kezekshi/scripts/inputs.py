"""Входные данные из текста обращения: email, телефон (казахстанский, +998, +996), uuid, lesson (id урока).

extract возвращает ВСЕ различные значения в порядке появления и никогда не
выбирает одно: решение «0 — нужен контакт, >1 — неоднозначно» принимает раннер.
"""
import re

from scenario import InputSpec

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_UUID_CORE = (r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
              r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}")
_UUID = re.compile(r"(?<![0-9A-Fa-f])" + _UUID_CORE + r"(?![0-9A-Fa-f])")
# Ссылка: своя (juz40-edu.kz, со схемой или без, www необязательно) или любая другая http(s).
_URL = re.compile(r"(?<![\w.\-])(?:https?://)?(?:www\.)?juz40-edu\.kz(?![\w.\-])\S*|https?://\S+", re.I)
_OWN_HOST = re.compile(r"^(?:https?://)?(?:www\.)?juz40-edu\.kz(?![\w.\-])", re.I)
# Урок в пути ссылки: .../course/<курс>/<урок> или .../methodologist-mode/<курс>/<урок>.
_LESSON_PATH = re.compile(
    r"/(?:course|methodologist-mode)/" + _UUID_CORE + r"/(" + _UUID_CORE + r")(?![0-9A-Fa-f])",
    re.I)
# 8/7/+7, затем 10 цифр с необязательными разделителями; либо 10 цифр на 7 без префикса.
# Буква перед номером допустима («тел8701...»), цифра и «+» перед 8/7 без плюса — нет.
_PHONE = re.compile(
    r"(?<!\d)\+7[ \-]?\(?\d{3}\)?[ \-]?\d{3}[ \-]?\d{2}[ \-]?\d{2}(?!\d)"
    r"|(?<![\d+])[87][ \-]?\(?\d{3}\)?[ \-]?\d{3}[ \-]?\d{2}[ \-]?\d{2}(?!\d)"
    r"|(?<![\d+])7\d{9}(?!\d)")
# Иностранный номер — только с «+» и только соседние коды: +998 Узбекистан (на проде в users.phone_number
# 11.12.2026 их 32, остальные иностранные коды — по 1–2 номера) и +996 Кыргызстан; код страны и 9 цифр
# (раскладки — ниже у _FOREIGN_PHONE). Другие коды не распознаются — разбор дежурным.
# Без «+» 12 цифр могут быть суммой или кодом, поэтому не номер. Хранится как +<цифры> (PhoneUtil
# .formatKzPhoneOrKeep оставляет не-казахстанский номер как есть).
_FOREIGN_CODES = ("998", "996")
# код оператора 2–3 цифры, первая не 0 (можно в скобках), затем 6–7 цифр с разделителями в любой раскладке
# (3-2-2, 3-3, 2-2-2); ровно 12 цифр проверяет normalize_phone.
_FOREIGN_PHONE = re.compile(
    r"(?<![\d+])\+[ ]?(?:" + "|".join(_FOREIGN_CODES) + r")[ \-]?\(?[1-9]\d{1,2}\)?(?:[ \-]?\d){6,7}(?!\d)")
# Последний разделитель внутри номера; если сразу за номером тот же разделитель и группа из 1–2 цифр,
# за которой цифр больше нет («+7 701 123 45 67 89») — это лишняя группа, номер длиннее нужного: не обрезать,
# а не брать. Через тот же разделитель число из 3+ цифр («+7 701 123 45 67 5000 кредит») — сумма, номер берём.
# Слитный номер и число через пробел («87011234567 5000») — разные числа, номер берём.
_LAST_SEP = re.compile(r"([ \-])\d+$")


def _overlong(text: str, m: re.Match) -> bool:
    sep = _LAST_SEP.search(m.group(0))
    if not sep:
        return False
    return bool(re.match(re.escape(sep.group(1)) + r"\d{1,2}(?!\d)", text[m.end():]))

_KINDS = {
    "email": ("email",),
    "phone": ("phone",),
    "email_or_phone": ("email", "phone"),
    "uuid": ("uuid",),
    "lesson": ("lesson",),
}


def normalize_phone(raw: str) -> str | None:
    """Казахстанский номер -> +7XXXXXXXXXX; +998/+996 и 9 цифр -> +<цифры>; иное (в т.ч. ИИН) -> None."""
    if not re.fullmatch(r"\+?[\d\s\-()]+", raw.strip()):
        return None
    digits = re.sub(r"\D", "", raw)
    if raw.strip().startswith("+") and digits[:3] in _FOREIGN_CODES:
        return "+" + digits if len(digits) == 12 else None
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10 and digits[0] == "7":
        return "+7" + digits
    return None


def _scan(text: str) -> list[tuple[int, str, str]]:
    """Находки (позиция, тип, значение); email, uuid и иностранные номера вырезаются до казахстанских."""
    found = []
    # uuid из ссылок: урок берём только из пути «курс/урок» своей ссылки, остальные ссылки
    # (shorturl, банк вопросов, параметры запроса, чужие сайты) для типа lesson не считаются.
    url_spans = []
    for m in _URL.finditer(text):
        url_spans.append((m.start(), m.end()))
        if _OWN_HOST.match(m.group(0)):
            path = re.split(r"[?#]", m.group(0), maxsplit=1)[0]
            for lm in _LESSON_PATH.finditer(path):
                found.append((m.start() + lm.start(1), "lesson", lm.group(1).lower()))
    for kind, rx in (("email", _EMAIL), ("uuid", _UUID)):
        for m in rx.finditer(text):
            value = m.group(0).lower()
            found.append((m.start(), kind, value))
            if kind == "uuid" and not any(a <= m.start() < b for a, b in url_spans):
                found.append((m.start(), "lesson", value))
            text = text[:m.start()] + " " * len(m.group(0)) + text[m.end():]
    for m in _FOREIGN_PHONE.finditer(text):
        phone = None if _overlong(text, m) else normalize_phone(m.group(0))
        if phone:
            found.append((m.start(), "phone", phone))
            text = text[:m.start()] + " " * len(m.group(0)) + text[m.end():]
    for m in _PHONE.finditer(text):
        phone = None if _overlong(text, m) else normalize_phone(m.group(0))
        if phone:
            found.append((m.start(), "phone", phone))
    return sorted(found)


def extract(text: str, specs: list[InputSpec]) -> dict[str, list[str]]:
    found = _scan(text)
    result = {}
    for spec in specs:
        kinds = _KINDS[spec.kind]
        values = []
        for _, kind, value in found:
            if kind in kinds and value not in values:
                values.append(value)
        result[spec.name] = values
    return result
