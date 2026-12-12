"""Проверка ответа кодом и метки риска.

На этапе 1 всё идёт через дежурного, поэтому флаги и метки только
показываются. Отправку прячут лишь `foreign_contact` и `secret`.
"""
import re
from urllib.parse import urlparse

import _paths  # noqa: F401
from check_playbooks import _EMAIL, _IIN, _PHONE

ALLOWED_DOMAINS = ("juz40-edu.kz", "juz40.kz")
MAX_SENTENCES = 3
MAX_CHARS = 400

_SECRET = re.compile(
    r"sk-[A-Za-z0-9_-]{10,}"
    r"|glpat-[A-Za-z0-9_-]{10,}"
    r"|\bBearer\s+\S+"
    r"|postgres(?:ql)?://"
    r"|(?<![^\W\d_])password\s*=",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s<>\"'()]+", re.IGNORECASE)
# Конец предложения: знак препинания, за которым пробел или конец текста
# (точки внутри «16.11» и «juz40-edu.kz/x» предложение не заканчивают).
_SENTENCE_END = re.compile(r"[.!?…]+(?:\s+|$)")


def _norm_phone(raw: str) -> str:
    """Только цифры; 11-значный номер с 8 в начале приводится к 7."""
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    return digits


def _contacts(text: str) -> set[str]:
    # Точка в конце — знак препинания предложения, а не часть адреса.
    found = {m.group(0).rstrip(".").lower() for m in _EMAIL.finditer(text)}
    found |= {_norm_phone(m.group(0)) for m in _PHONE.finditer(text)}
    found |= {m.group(0) for m in _IIN.finditer(text)}
    return found


def _sentence_count(text: str) -> int:
    parts = _SENTENCE_END.split(text.strip())
    return len([p for p in parts if p.strip()])


def _host_allowed(url: str) -> bool:
    try:
        host = (urlparse(url.rstrip(".,;:!?")).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS)


def answer_flags(answer: str, request_text: str) -> list[str]:
    flags: list[str] = []
    if _contacts(answer) - _contacts(request_text):
        flags.append("foreign_contact")
    if _SECRET.search(answer):
        flags.append("secret")
    if any(not _host_allowed(m.group(0)) for m in _URL.finditer(answer)):
        flags.append("link")
    if len(answer) > MAX_CHARS or _sentence_count(answer) > MAX_SENTENCES:
        flags.append("too_long")
    return flags


# --- Метки обращения ---------------------------------------------------------
# \b в Python тоже зависит от \w, но для кириллицы работает; нужные границы
# слова задаём явно через [^\W\d_] (буква) и \d, как в textClean.ts Support.
_LETTER = r"[^\W\d_]"
_NOT_WORD = r"(?<![^\W_])"  # перед меткой нет буквы/цифры

_PASSWORD_LABEL = r"(?:пароль|құпия\s+сөз|password)"
_AFTER = rf"(?!{_LETTER}|\d)"
# «пароль: Abc12345», «құпия сөз Qwerty2024»: значение — токен с цифрой, @ или _.
_LABEL_THEN_VALUE = re.compile(
    rf"{_NOT_WORD}{_PASSWORD_LABEL}\s*[:\-]?\s*(?=[^\s,]*[\d@_])[^\s,]+",
    re.IGNORECASE,
)
# «Balausa10 пароль»: значение перед меткой.
_VALUE_THEN_LABEL = re.compile(
    rf"(?<![^\s,])(?=[^\s,]*[\d@_])[^\s,]+\s+{_PASSWORD_LABEL}{_AFTER}",
    re.IGNORECASE,
)
# Голая строка из одного токена, где есть и буквы, и цифры (BARE_CREDENTIAL_LINE
# в textClean.ts Support): так присылают пароль следом за почтой.
_BARE_CREDENTIAL_LINE = re.compile(
    rf"^(?=\S*{_LETTER})(?=\S*\d)[^\W]+(?:[.-][^\W]+)*$"
)

_MONEY_ROOTS = (
    "төле", "оплат", "ақша", "возврат", "доплат", "баға", "цен",
    "kaspi", "каспи", "рассрочк",
)
_MONEY = re.compile("|".join(_MONEY_ROOTS), re.IGNORECASE)


def _has_password(text: str) -> bool:
    if _LABEL_THEN_VALUE.search(text) or _VALUE_THEN_LABEL.search(text):
        return True
    for line in text.splitlines():
        line = line.strip()
        if 6 <= len(line) <= 32 and _BARE_CREDENTIAL_LINE.match(line):
            return True
    return False


def request_flags(text: str) -> list[str]:
    flags: list[str] = []
    if _has_password(text):
        flags.append("password")
    if _MONEY.search(text):
        flags.append("money")
    return flags


def risk_for(scenario_risk: str | None, flags: list[str],
             same_scenario_last_hour: int) -> str | None:
    """Метка риска: риск сценария, затем массовость (с текущим случаем), затем деньги."""
    if scenario_risk:
        return scenario_risk
    if same_scenario_last_hour >= 3:
        return "mass"
    if "money" in flags:
        return "money"
    return None
