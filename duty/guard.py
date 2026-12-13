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
    r"|sk_(?:live|test)_\w+"
    r"|glpat-[A-Za-z0-9_-]{10,}"
    r"|ghp_[A-Za-z0-9]{10,}"
    r"|github_pat_[A-Za-z0-9_]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|\bBearer\s+\S+"
    r"|(?:postgres(?:ql)?|mysql|redis)://"
    r"|jdbc:"
    r"|\w+://[^\s/@]+:[^\s/@]+@"
    r"|(?<![^\W\d_])(?:token|api[_-]?key|secret|passwd|password)\s*[=:]\s*\S+",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s<>\"'()]+", re.IGNORECASE)
# Конец предложения: знак препинания, за которым пробел или конец текста
# (перенос строки тоже разделяет; точки внутри «16.11» и «juz40-edu.kz/x» предложение не заканчивают).
_BARE_DOMAIN = re.compile(
    r"(?<![\w@.-])(?:[\w-]+\.)+[a-zA-Z]{2,}(?![\w@-])"
)
_SENTENCE_END = re.compile(r"[.!?…]+(?:\s+|$)|\n+")


def _norm_phone(raw: str) -> str:
    """Только цифры; 11-значный номер с 8 в начале приводится к 7."""
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] == "8":
        digits = "7" + digits[1:]
    return digits


# Даты и время не должны склеиваться в «номер»: заменяем их разделителем.
_DATE_TIME = re.compile(r"\d{1,2}\.\d{1,2}(?:\.\d{2,4})?|\d{1,2}:\d{2}(?::\d{2})?")
_DIGIT_RUN = re.compile(r"\d(?:[ \-().]{0,2}\d)+")


def _digit_runs(text: str) -> set[str]:
    """Любые цепочки из 10-12 цифр с пробелами, дефисами, скобками и точками."""
    text = _DATE_TIME.sub("#", text)
    found = set()
    for m in _DIGIT_RUN.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 10 <= len(digits) <= 12:
            found.add(_norm_phone(digits))
    return found


def _contacts(text: str) -> set[str]:
    # Точка в конце — знак препинания предложения, а не часть адреса.
    found = {m.group(0).rstrip(".").lower() for m in _EMAIL.finditer(text)}
    found |= {_norm_phone(m.group(0)) for m in _PHONE.finditer(text)}
    found |= {m.group(0) for m in _IIN.finditer(text)}
    found |= _digit_runs(text)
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


def _has_foreign_link(answer: str) -> bool:
    if any(not _host_allowed(m.group(0)) for m in _URL.finditer(answer)):
        return True
    # Ссылки без схемы: сначала убираем ссылки со схемой и почтовые адреса.
    rest = _EMAIL.sub(" ", _URL.sub(" ", answer))
    return any(not _host_allowed("http://" + m.group(0)) for m in _BARE_DOMAIN.finditer(rest))


def answer_flags(answer: str, request_text: str) -> list[str]:
    flags: list[str] = []
    if _contacts(answer) - _contacts(request_text):
        flags.append("foreign_contact")
    if _SECRET.search(answer):
        flags.append("secret")
    if _has_foreign_link(answer):
        flags.append("link")
    if _password_values(request_text) and any(
            v in answer for v in _password_values(request_text)):
        flags.append("password_repeated")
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
    rf"{_NOT_WORD}{_PASSWORD_LABEL}\s*[:\-]?\s*(?=[^\s,]*[\d@_])(?P<v>[^\s,]+)",
    re.IGNORECASE,
)
# «Balausa10 пароль»: значение перед меткой.
_VALUE_THEN_LABEL = re.compile(
    rf"(?<![^\s,])(?=[^\s,]*[\d@_])(?P<v>[^\s,]+)\s+{_PASSWORD_LABEL}{_AFTER}",
    re.IGNORECASE,
)
# Голая строка из одного токена, где есть и буквы, и цифры (BARE_CREDENTIAL_LINE
# в textClean.ts Support): так присылают пароль следом за почтой.
_BARE_CREDENTIAL_LINE = re.compile(
    rf"^(?=\S*{_LETTER})(?=\S*\d)[^\W]+(?:[.-][^\W]+)*$"
)

_MONEY_ROOTS = (
    "төле", "оплат", "ақша", "возврат", "доплат", "баға", "цен",
    "kaspi", "каспи", "рассрочк", "оплач", "платеж", "платёж", "деньг", "тенге",
)
_MONEY = re.compile("|".join(_MONEY_ROOTS), re.IGNORECASE)


def _password_values(text: str) -> set[str]:
    """Значения паролей из обращения (не короче 4 знаков, чтобы не ловить «123»)."""
    values = set()
    for rx in (_LABEL_THEN_VALUE, _VALUE_THEN_LABEL):
        values |= {m.group("v").rstrip(".,;:!?") for m in rx.finditer(text)}
    for line in text.splitlines():
        line = line.strip()
        if 6 <= len(line) <= 32 and _BARE_CREDENTIAL_LINE.match(line):
            values.add(line)
    return {v for v in values if len(v) >= 4}


def _has_password(text: str) -> bool:
    return bool(_password_values(text))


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
