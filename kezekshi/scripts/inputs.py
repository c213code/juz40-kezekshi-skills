"""Входные данные из текста обращения: email, телефон, uuid.

extract возвращает ВСЕ различные значения в порядке появления и никогда не
выбирает одно: решение «0 — нужен контакт, >1 — неоднозначно» принимает раннер.
"""
import re

from scenario import InputSpec

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
_UUID = re.compile(
    r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
    r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}(?![0-9A-Fa-f])")
# 8/7/+7, затем 10 цифр с необязательными разделителями; либо 10 цифр на 7 без префикса.
# Буква перед номером допустима («тел8701...»), цифра и «+» перед 8/7 без плюса — нет.
_PHONE = re.compile(
    r"(?<!\d)\+7[ \-]?\(?\d{3}\)?[ \-]?\d{3}[ \-]?\d{2}[ \-]?\d{2}(?!\d)"
    r"|(?<![\d+])[87][ \-]?\(?\d{3}\)?[ \-]?\d{3}[ \-]?\d{2}[ \-]?\d{2}(?!\d)"
    r"|(?<![\d+])7\d{9}(?!\d)")

_KINDS = {
    "email": ("email",),
    "phone": ("phone",),
    "email_or_phone": ("email", "phone"),
    "uuid": ("uuid",),
}


def normalize_phone(raw: str) -> str | None:
    """Казахстанский номер -> +7XXXXXXXXXX; иное (в т.ч. 12-значный ИИН) -> None."""
    if not re.fullmatch(r"\+?[\d\s\-()]+", raw.strip()):
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10 and digits[0] == "7":
        return "+7" + digits
    return None


def _scan(text: str) -> list[tuple[int, str, str]]:
    """Находки (позиция, тип, значение); email и uuid вырезаются до поиска телефонов."""
    found = []
    for kind, rx in (("email", _EMAIL), ("uuid", _UUID)):
        for m in rx.finditer(text):
            value = m.group(0).lower()
            found.append((m.start(), kind, value))
            text = text[:m.start()] + " " * len(m.group(0)) + text[m.end():]
    for m in _PHONE.finditer(text):
        phone = normalize_phone(m.group(0))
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
