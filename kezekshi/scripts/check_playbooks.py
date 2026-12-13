#!/usr/bin/env python3
"""Проверяет плейбуки скилла kezekshi перед тем, как они попадут в репозиторий.

    check_playbooks.py [kezekshi/references]

Ловит: персональные данные (почта, телефон, ИИН), SQL на изменение вне
транзакции или без WHERE, сброс кеша с пустым, недописанным или слишком
широким ключом, сломанный шаблон плейбука и расхождение оглавления с файлами.
Код выхода 0, если нарушений нет.

Чего проверка НЕ видит: имена людей, логины, пароли и идентификаторы,
записанные словами. Это остаётся на том, кто добавляет плейбук.
"""
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from build_playbooks import (  # noqa: E402
    FIELDS, SCENARIO_INDEX_HEAD, has_field, read_front_matter, scenario_row)
from conditions import check_syntax  # noqa: E402
from fixture_format import FixtureError, load_fixture  # noqa: E402
from scenario import Scenario, ScenarioError, load as load_scenario  # noqa: E402

AUXILIARY = {"pitfalls.md", "glossary.md", "INDEX.md"}
FRONT_MATTER_KEYS = ("id", "section", "title", "seen")
# Кеши, которые разрешено сбрасывать целиком. Сюда попадает только кеш без
# ключей по пользователям и с известным малым числом записей.
# streamsLandingInfo: четыре ключа (true, false, v2_true, v2_false), StreamAppService.
REVIEWED_WHOLE_CACHE_PREFIXES = {"streamsLandingInfo::"}
# Блоки с такой меткой считаются текстом, а не кодом для выполнения.
PROSE_FENCES = {"text", "txt", "java", "ts", "typescript", "json", "log", "http"}

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(
    r"(?<![\w.-])\+?[78]\d{10}(?![\w-]|\.\d)"
    r"|\+998\d{9}(?!\d)"
    r"|\+\d[\d\s()\-]{8,}\d"
    r"|(?<![\w.+-])8[\s(]+7\d{2}[\s)\-]+\d{3}[\s\-]*\d{2}[\s\-]*\d{2}"
)
_IIN = re.compile(r"(?<![\w.+-])\d{12}(?![\w-]|\.\d)")

_FENCE = re.compile(r"^\s*(```|~~~)\s*([\w+-]*)")
_INLINE = re.compile(r"`([^`]+)`")
_SQL_COMMENT = re.compile(r"--[^\n]*")
_SQL_LITERAL = re.compile(r"'(?:[^']|'')*'")
_SQL_TOKEN = re.compile(r"'(?:[^']|'')*'|--[^\n]*")


def _sql_clean(text: str, keep_length: bool = False) -> str:
    """Один проход: комментарии `--` выброшены, строки в кавычках стали `''`. `--` внутри строки и апостроф
    внутри комментария друг друга не ломают. keep_length: вместо этого заменять пробелами (позиции сохраняются)."""
    def repl(m):
        tok = m.group(0)
        if keep_length:
            return " " * len(tok)
        return "''" if tok.startswith("'") else ""
    return _SQL_TOKEN.sub(repl, text)
_DO_BLOCK = re.compile(r"\bdo\s+\$(\w*)\$.*?\$\1\$", re.IGNORECASE | re.DOTALL)
_UPDATE_OR_DELETE = re.compile(
    r"\bupdate\s+(?:only\s+)?[\w.\"]+(?:\s+(?:as\s+)?(?!set\b)\w+)?\s+set\b|\bdelete\s+from\b", re.IGNORECASE)
_WRITE_SQL = re.compile(
    _UPDATE_OR_DELETE.pattern + r"|\binsert\s+into\b|\btruncate\s+\w|\bdrop\s+(?:table|index|column)\b|\balter\s+table\b",
    re.IGNORECASE,
)
_INLINE_STATEMENT = re.compile(
    r"\bupdate\s+[\w.\"]+(?:\s+\w+)?\s+set\s+[\w.\"]+\s*=|\bdelete\s+from\s+\w|\binsert\s+into\b.*\b(?:values|select)\b",
    re.IGNORECASE | re.DOTALL,
)
_ROLLBACK_HINT = re.compile(r"ткат|rollback", re.IGNORECASE)
_BEGIN = re.compile(r"\bbegin\b", re.IGNORECASE)
_COMMIT = re.compile(r"\bcommit\b", re.IGNORECASE)
_WHERE = re.compile(r"\bwhere\b", re.IGNORECASE)

_EVICT_VALUE = re.compile(r"(?:prefix|\$\{?B\}?)=([^\s\"'`&;)]*)")
_EVICT_INLINE_KEY = re.compile(r"`([A-Za-z<][^`\s]*::[^`\s]*)`")
_SEGMENT = r"(?:[\w-]+|<[^<>*$]+>)"
EVICT_OK = re.compile(rf"(?:\w+|<[^<>]+>)::(?:\*_)?{_SEGMENT}(?:_{_SEGMENT})*_?")
_EVICT_OK = EVICT_OK  # прежнее имя
_PLACEHOLDER = re.compile(r"<[^<>]+>")
# кеши, которые кнопкой не сбрасываются: сессии и несданные черновики (pitfalls.md, «Кеш»)
EVICT_FORBIDDEN_CACHES = {"jwtDeviceCache", "userSessionCache", "studentQuizAnswersCache"}
_INDEX_ROW = re.compile(r"^\| (\d+-\d+) \|")


def _is_auxiliary(name: str) -> bool:
    base = Path(name).name
    return base.startswith("_") or base in AUXILIARY or not re.fullmatch(r"\d+-\d+\.md", base)


def _personal_data(line: str) -> list:
    found = []
    if _EMAIL.search(line):
        found.append("почта")
    if _PHONE.search(line):
        found.append("телефон")
    if _IIN.search(line):
        found.append("12 цифр подряд, похоже на ИИН")
    return found


def _evict_problem(line: str) -> bool:
    """True, если в строке есть ключ сброса кеша в недопустимой форме."""
    candidates = [m.group(1) for m in _EVICT_VALUE.finditer(line)]
    candidates += [m.group(1) for m in _EVICT_INLINE_KEY.finditer(line)]
    for value in candidates:
        if value in REVIEWED_WHOLE_CACHE_PREFIXES:
            continue
        value = value.rstrip(".,")
        if _PLACEHOLDER.fullmatch(value) or _EVICT_OK.fullmatch(value):
            continue
        return True
    return False


def _write_sql_problems(raw: str, strip_literals: bool) -> list:
    code = _SQL_COMMENT.sub("", raw)
    if strip_literals:
        code = _SQL_LITERAL.sub("''", code)
    if not _WRITE_SQL.search(code):
        return []
    problems = []
    outside_do = _DO_BLOCK.sub(" ", code)  # DO $$ … $$ выполняется одним оператором
    writes = [m.start() for m in _WRITE_SQL.finditer(outside_do)]
    if writes:
        begin = _BEGIN.search(outside_do)
        commits = [m.start() for m in _COMMIT.finditer(outside_do)]
        if not (begin and commits and begin.start() < writes[0] and commits[-1] > writes[-1]):
            problems.append("SQL на изменение вне транзакции: нужен BEGIN до и COMMIT после, либо DO-блок")
    for statement in code.split(";"):
        match = _UPDATE_OR_DELETE.search(statement)
        if match and not _WHERE.search(statement[match.start():]):
            problems.append("UPDATE или DELETE без WHERE")
            break
    return problems


V2_KEYS = ("id", "format", "section", "title", "seen", "signs", "inputs", "queries", "fills", "code", "logs", "verified")
V2_SECTIONS = ("## Проверка", "## Исходы", "## Ответы", "## Правка", "## Почему")
MAX_CHAT_CHARS = 250
MAX_CHAT_SENTENCES = 2
MAX_TEBE_CHARS = 120
NO_CHAT_REPLY = "не нужен"
# Приветствие и «мы проверили» не несут смысла; дежурный добавит приветствие сам, если нужно.
CHAT_FILLER = ("қайырлы", "сәлеметсіз", "тексердік", "тексеріп көрдік", "мы проверили")
PROD_BRANCH = {"juz40": "origin/master", "juz40-front": "origin/main"}

_OUTCOME_ROW = re.compile(r"^\|\s*(\d+)\s*\|\s*([^|]*?)\s*\|")
_ANSWER_HEAD = re.compile(r"^###\s+(\d+)\s*$")
_FILL = re.compile(r"<([^<>]+)>")
_SENTENCE_END = re.compile(r"[.!?…;]+(?=\s|$|[А-ЯӘҒҚҢӨҰҮІA-Z])")


def is_v2(text: str) -> bool:
    return str(read_front_matter(text).get("format")) == "2"


def _section(lines, title):
    """Строки раздела «## …» до следующего «## »."""
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == title)
    except StopIteration:
        return []
    out = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        out.append(line)
    return out


def check_v2(name: str, text: str, queries=None) -> list:
    """Схема плейбука v2: шапка, разделы, исходы, ответы, подстановки, запросы."""
    violations = []
    meta = read_front_matter(text)
    for key in V2_KEYS:
        if key not in meta:
            violations.append(f"{name}:1: в шапке v2 нет ключа {key}")
    for key in ("signs", "inputs", "queries", "fills", "code"):
        if key in meta and not isinstance(meta[key], list):
            violations.append(f"{name}:1: {key} должен быть списком в JSON: [\"…\"]")
    logs = meta.get("logs")
    if "logs" in meta:
        if not isinstance(logs, list) or not logs:
            violations.append(f"{name}:1: logs — непустой список поисков logs.py или [\"нет: <почему логи не помогут>\"]")
        elif not (len(logs) == 1 and str(logs[0]).startswith("нет:")) and not all(str(x).startswith("--") for x in logs):
            violations.append(f"{name}:1: logs: каждая строка — аргументы logs.py, начинается с «--» (или одна строка «нет: …»)")
    if isinstance(meta.get("signs"), list) and not meta["signs"]:
        violations.append(f"{name}:1: signs пуст: без признаков плейбук не найти")
    if "verified" in meta and not (isinstance(meta["verified"], dict) and meta["verified"].get("date")):
        violations.append(f"{name}:1: verified должен быть объектом с date и коммитами репозиториев")
    if meta.get("id") and meta["id"] != Path(name).stem:
        violations.append(f"{name}:1: id в шапке ({meta['id']}) не совпадает с именем файла")

    lines = text.splitlines()
    positions = []
    for title in V2_SECTIONS:
        found = [i for i, line in enumerate(lines) if line.strip() == title]
        if not found:
            violations.append(f"{name}:1: нет раздела «{title}»")
        else:
            positions.append(found[0])
    if positions != sorted(positions):
        violations.append(f"{name}:1: разделы не в порядке: " + ", ".join(V2_SECTIONS))

    rows = [(int(m.group(1)), m.group(2)) for m in map(_OUTCOME_ROW.match, _section(lines, "## Исходы")) if m]
    if not rows:
        violations.append(f"{name}:1: в «Исходах» нет строк таблицы")
    elif rows[-1][1].lower().strip(" .«»\"`*") != "иначе":
        violations.append(f"{name}:1: последняя строка исходов должна быть «иначе»: без неё шаблон подгоняют под чужие данные")

    numbers = [number for number, _ in rows]
    if numbers and numbers != list(range(1, len(numbers) + 1)):
        violations.append(f"{name}:1: номера исходов должны идти 1, 2, 3… без повторов и пропусков")

    answers, current = {}, None
    for line in _section(lines, "## Ответы"):
        head = _ANSWER_HEAD.match(line.strip())
        if head:
            current = int(head.group(1))
            answers[current] = []
        elif current is not None:
            answers[current].append(line)
    fills = set(meta.get("fills") or []) if isinstance(meta.get("fills"), list) else set()
    for number, _condition in rows[:-1]:
        body = answers.get(number)
        if body is None:
            violations.append(f"{name}:1: исход {number}: нет ответа «### {number}» в разделе «Ответы»")
            continue
        chat_at = [i for i, l in enumerate(body) if l.startswith("Ответ в чат:")]
        chat = [body[i] for i in chat_at]
        tebe = [i for i, l in enumerate(body) if l.startswith("Тебе:")]
        if not chat:
            violations.append(f"{name}:1: исход {number}: нет строки «Ответ в чат:»")
        else:
            if len(chat) > 1:
                violations.append(f"{name}:1: исход {number}: строка «Ответ в чат:» встречается {len(chat)} раза")
            nxt = chat_at[0] + 1
            if nxt < len(body) and body[nxt].strip() and not body[nxt].startswith("Тебе:"):
                violations.append(f"{name}:1: исход {number}: ответ в чат должен быть одной строкой")
            reply = chat[0].split(":", 1)[1].strip().strip("«»\"").strip()
            if not reply:
                violations.append(f"{name}:1: исход {number}: ответ в чат пуст; если он не нужен, напиши «{NO_CHAT_REPLY}»")
            elif reply != NO_CHAT_REPLY:
                sentences = [s for s in _SENTENCE_END.split(reply) if s.strip()]
                if len(sentences) > MAX_CHAT_SENTENCES:
                    violations.append(f"{name}:1: исход {number}: ответ в чат длиннее {MAX_CHAT_SENTENCES} предложений")
                water = [w for w in CHAT_FILLER if w in reply.lower()]
                if water:
                    violations.append(f"{name}:1: исход {number}: вода в ответе в чат: {', '.join(water)}")
                if len(reply) > MAX_CHAT_CHARS:
                    violations.append(f"{name}:1: исход {number}: ответ в чат длиннее {MAX_CHAT_CHARS} символов ({len(reply)})")
        if not tebe:
            violations.append(f"{name}:1: исход {number}: нет строки «Тебе:»")
        else:
            i = tebe[0]
            if len(body[i]) - len("Тебе:") > MAX_TEBE_CHARS:
                violations.append(f"{name}:1: исход {number}: «Тебе» длиннее {MAX_TEBE_CHARS} символов")
            if any(l.strip() and not l.startswith("Ответ в чат:") for l in body[i + 1:]):
                violations.append(f"{name}:1: исход {number}: «Тебе» должно быть одной строкой, после него в блоке ничего")
        for line in chat + [body[i] for i in tebe]:
            for fill in _FILL.findall(line):
                if fill not in fills:
                    violations.append(f"{name}:1: исход {number}: подстановка <{fill}> не объявлена в fills")
    if queries is not None and isinstance(meta.get("queries"), list):
        for query in meta["queries"]:
            if query not in queries:
                violations.append(f"{name}:1: запроса {query} нет в references/queries")
    return violations


def check_query(name: str, text: str) -> list:
    """Общий запрос: шапка -- id / -- params, один оператор, только чтение."""
    violations = []
    head = {}
    for line in text.splitlines():
        m = re.match(r"^--\s*(\w+):\s*(.*)$", line)
        if m:
            head.setdefault(m.group(1), m.group(2).strip())
    if head.get("id") != Path(name).stem:
        violations.append(f"queries/{name}:1: «-- id:» должен совпадать с именем файла")
    if "params" not in head:
        violations.append(f"queries/{name}:1: нет строки «-- params:»")
    code = _sql_clean(text)
    statements = [s for s in code.split(";") if s.strip()]
    if len(statements) != 1:
        violations.append(f"queries/{name}:1: в файле должен быть ровно один запрос")
    if statements and not re.match(r"\s*(select|with)\b", statements[0], re.IGNORECASE):
        violations.append(f"queries/{name}:1: запрос должен начинаться с SELECT или WITH")
    if _WRITE_SQL.search(code):
        violations.append(f"queries/{name}:1: запрос пишет в базу, а должен только читать")
    violations.extend(f"queries/{name}:1: {problem}" for problem in _progresses_deleted_problems(code))
    return violations


_RESERVED_AFTER_TABLE = {"where", "join", "left", "right", "inner", "full", "cross", "on", "group", "order", "limit",
                         "union", "using", "lateral", "natural", "having", "window", "offset", "fetch", "for",
                         "except", "intersect", "set"}
_PROGRESSES_REF = re.compile(r"\bprogresses\b(?:\s+(?:as\s+)?(\w+))?", re.IGNORECASE)


def _paren_spans(code: str) -> list:
    """Пары (начало, конец) всех скобок: блок подзапроса, CTE или выражения."""
    spans, stack = [], []
    for i, ch in enumerate(code):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            spans.append((stack.pop(), i + 1))
    return spans


def _progresses_scope(code: str, pos: int, alias: str, spans: list) -> str:
    """Текст, где действует алиас progresses: самый внутренний блок со ссылкой на таблицу, без вложенных блоков,
    которые тем же алиасом называют другую таблицу (`from payment_histories p` в подзапросе)."""
    inner = [sp for sp in spans if sp[0] < pos < sp[1]]
    lo, hi = max(inner, key=lambda sp: sp[0]) if inner else (0, len(code))
    other = re.compile(rf"\b(?:from|join)\s+(?!progresses\b)\w+\s+(?:as\s+)?{alias}\b", re.IGNORECASE)
    hidden = [sp for sp in spans if lo < sp[0] and sp[1] <= hi and not sp[0] < pos < sp[1]
              and other.search(code, sp[0], sp[1])]
    chars = list(code[lo:hi])
    for a, b in hidden:
        chars[a - lo:b - lo] = " " * (b - a)
    return "".join(chars)


def _statement_bounds(code: str, pos: int) -> tuple:
    """Границы оператора, содержащего pos: режем по `;` вне скобок и строк в кавычках."""
    masked = _sql_clean(code, keep_length=True)
    start, depth = 0, 0
    for i, ch in enumerate(masked):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(depth - 1, 0)
        elif ch == ";" and depth == 0:
            if i < pos:
                start = i + 1
            else:
                return start, i
    return start, len(code)


def _progresses_deleted_problems(code: str) -> list:
    """Только для таблицы progresses: её индекс по student_id частичный, WHERE deleted IS FALSE. `not p.deleted`,
    `not (p.deleted)`, `p.deleted = false`, `p.deleted is not true` под этот предикат не подходят (PostgreSQL 14),
    и запрос идёт по всей таблице; писать `p.deleted is false`. Проверяется только блок, где алиас означает progresses."""
    problems = []
    for m in _PROGRESSES_REF.finditer(code):
        lo, hi = _statement_bounds(code, m.start())
        stmt, offset = code[lo:hi], lo
        spans = _paren_spans(stmt)
        alias = (m.group(1) or "").lower()
        if not alias or alias in _RESERVED_AFTER_TABLE:
            alias, column = "progresses", r"(?:\bprogresses\.)?deleted"
        else:
            column = rf"\b{alias}\.deleted"
        scope = _progresses_scope(stmt, m.start() - offset, alias, spans)
        bad = re.compile(rf"\bnot\s*\(?\s*{column}\b|{column}\s*(?:=\s*false|<>\s*true|!=\s*true"
                         rf"|is\s+not\s+true)\b", re.IGNORECASE)
        if bad.search(scope):
            name = "deleted" if alias == "progresses" else f"{alias}.deleted"
            problem = (f"только для progresses ({alias}): писать «{name} is false» — под него частичный индекс "
                       "idx_progresses_student_course (WHERE deleted IS FALSE)")
            if problem not in problems:
                problems.append(problem)
    return problems


def stale(root: Path, repos: Path) -> list:
    """Плейбуки v2, чей код изменился на прод-ветке после проверки."""
    import subprocess
    found = []
    for path in sorted((Path(root) / "playbooks").glob("*/*.md")):
        text = path.read_text(encoding="utf-8")
        if not is_v2(text):
            continue
        meta = read_front_matter(text)
        verified = meta.get("verified") if isinstance(meta.get("verified"), dict) else {}
        for ref in meta.get("code") or []:
            repo, _, file = str(ref).partition(":")
            commit = verified.get(repo)
            if not commit:
                found.append(f"{path.stem}: нет коммита проверки для {repo}")
                continue
            folder = Path(repos) / repo
            if not (folder / ".git").exists():
                found.append(f"{path.stem}: нет копии {repo} в {repos}")
                continue
            branch = PROD_BRANCH.get(repo, "origin/HEAD")
            result = subprocess.run(
                ["git", "-C", str(folder), "log", "--format=%h %ad", "--date=short", f"{commit}..{branch}", "--", file],
                capture_output=True, text=True)
            if result.returncode != 0:
                found.append(f"{path.stem}: не удалось сравнить {repo} {commit}..{branch}")
            elif result.stdout.strip():
                last = result.stdout.splitlines()[0]
                found.append(f"{path.stem}: {file} менялся после проверки (последний коммит {last}) — перепроверить")
    return found


def check_text(name: str, text: str, queries=None, masked_ok: bool = False) -> list:
    """`masked_ok`: заглушки `@example.com`, `+7700000000X` и `+99890000000X` разрешены (документация сценариев)."""
    violations = []
    lines = text.splitlines()
    personal = _scenario_personal_data if masked_ok else _personal_data

    for number, line in enumerate(lines, 1):
        for kind in personal(line):
            violations.append(f"{name}:{number}: персональные данные ({kind}), заменить заглушкой")

    def check_block(start, block, tag):
        if any("evicting" in item for item in block):
            for offset, item in enumerate(block):
                if _evict_problem(item):
                    violations.append(f"{name}:{start + 1 + offset}: сброс кеша с пустым, недописанным или слишком широким ключом")
        if tag not in PROSE_FENCES:
            for problem in _write_sql_problems("\n".join(block), tag in ("sql", "postgresql", "pgsql", "psql", "")):
                violations.append(f"{name}:{start}: {problem}")
        if tag in ("sql", "postgresql", "pgsql", "psql"):
            code = _sql_clean("\n".join(block))
            for problem in _progresses_deleted_problems(code):
                violations.append(f"{name}:{start}: {problem}")

    fence, start, block, tag = None, 0, [], ""
    for number, line in enumerate(lines, 1):
        match = _FENCE.match(line)
        if match and fence is None:
            fence, start, block, tag = match.group(1), number, [], match.group(2).lower()
            continue
        if fence is not None:
            if match and match.group(1) == fence:
                check_block(start, block, tag)
                fence = None
            else:
                block.append(line)
            continue
        if "evicting" in line and _evict_problem(line):
            violations.append(f"{name}:{number}: сброс кеша с пустым, недописанным или слишком широким ключом")
        for span in _INLINE.finditer(line):
            # Упоминание ключевого слова («drop table») командой не считается, а подсказка
            # отката повторяет скрипт выше и по соглашению остаётся строкой текста.
            if not _INLINE_STATEMENT.search(span.group(1)) or _ROLLBACK_HINT.search(line[:span.start()]):
                continue
            for problem in _write_sql_problems(span.group(1), True):
                violations.append(f"{name}:{number}: {problem} (код в строке текста: вынести в блок)")
    if fence is not None:
        check_block(start, block, tag)

    if _is_auxiliary(name):
        return violations
    if is_v2(text):
        return violations + check_v2(name, text, queries)

    meta = read_front_matter(text)
    for key in FRONT_MATTER_KEYS:
        if key not in meta:
            violations.append(f"{name}:1: в шапке нет ключа {key}")
    if meta.get("id") and meta["id"] != Path(name).stem:
        violations.append(f"{name}:1: id в шапке ({meta['id']}) не совпадает с именем файла")
    if "seen" in meta and not str(meta["seen"]).isdigit():
        violations.append(f"{name}:1: seen должно быть числом")
    for field in FIELDS:
        if not has_field(text, field):
            violations.append(f"{name}:1: нет поля «{field}»")
    return violations

RISKS = {"money", "data", "mass"}
FILL_FILTERS = {"date", "almaty"}
_FILL_BRACES = re.compile(r"\{([^{}]*)\}")
_FILL_BODY = re.compile(r"(\w+)\.(\w+)(?:\|(\w+))?")
_PARAM_REF = re.compile(r"(\w+)\.(\w+)")
_FIX_REJECT = re.compile(r"\$|/\*|\*/|\\|\"|\r|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|(?<!\w)[eE]'")
_FIX_STATEMENT = re.compile(
    r"(?:update\s+(?:public\.)?([a-z_]\w*)\b(?!\s*\.)|delete\s+from\s+(?:public\.)?([a-z_]\w*)\b(?!\s*\.)"
    r"|insert\s+into\s+(?:public\.)?([a-z_]\w*)\b(?!\s*\.))", re.IGNORECASE)
_FIX_FORBIDDEN = re.compile(r"\bexecute\b", re.IGNORECASE)
_FIX_NESTED_WRITE = re.compile(r"\b(with|insert|update|delete|merge|copy)\b", re.IGNORECASE)
_FIX_CALL = re.compile(r"([A-Za-z_]\w*)\s*\(")
_FIX_WORD_OR_PAREN = re.compile(r"\w+|[()]")
FIX_FUNCTIONS = {"now", "coalesce", "lower", "upper", "trim", "nullif", "greatest", "least",
                 "date_trunc", "gen_random_uuid", "cast"}
FIX_KEYWORDS = {"in", "values", "exists", "any", "all", "and", "or", "not", "select", "from", "where",
                "on", "as", "join", "using", "case", "when", "then", "else", "over"}
# В сценариях разрешены обезличенные почты и телефоны; в плейбуках по-прежнему нельзя.
_SQL_PARAM = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)")
# поле с логином, почтой или телефоном аккаунта: в «Ответ в чат» нельзя (чужой контакт), только в duty
_CONTACT_FIELD = re.compile(r"(?:^|_)(?:username|login|email|mail|phone|phone_number|account|contact|iin)$")
_SAFE_EMAIL = re.compile(r"[\w.+-]+@example\.com(?![\w.-])")
_SAFE_PHONE = re.compile(r"\+(?:7700000000|99890000000)[\dX](?!\d)")  # +7700000000X и иностранный +99890000000X
_SCENARIO_ROW = re.compile(r"^\| ([\w-]+) \| ")


def read_write_tables(path: Path) -> set:
    """Таблицы, которые разрешено менять через `fix`: непустые строки без `#`."""
    if not Path(path).is_file():
        return set()
    lines = (l.strip() for l in Path(path).read_text(encoding="utf-8").splitlines())
    return {l for l in lines if l and not l.startswith("#")}


def sql_params(sql: str) -> set:
    """Имена `:параметров` в SQL без комментариев и строк в кавычках (`::тип` — не параметр)."""
    return set(_SQL_PARAM.findall(_sql_clean(sql)))


def _answer_contact_problems(answer: str) -> list:
    """Подстановки логина, почты или телефона аккаунта в ответе (вход `input.*` — из обращения, можно)."""
    problems = []
    for body in _FILL_BRACES.findall(answer):
        m = _FILL_BODY.fullmatch(body)
        if m and m.group(1) != "input" and _CONTACT_FIELD.search(m.group(2)):
            problems.append(f"подстановка {{{body}}}: логин, почта или телефон аккаунта в ответ не идут, "
                            "только в duty")
    return problems


def _scenario_personal_data(text: str) -> list:
    return _personal_data(_SAFE_PHONE.sub("", _SAFE_EMAIL.sub("", text)))


# Значения, которые подставляет исполнитель «Правки», а не сценарий: executor.user_id — id аккаунта сотрудника,
# который нажимает кнопку (решение владельца 11.12: журнал правки называет дежурного). Только в fix.params.
EXECUTOR_FIELDS = {"user_id"}


def _reference_problem(ref: str, aliases: set, inputs: set, executor_ok: bool = False):
    """Описание ошибки в ссылке `input.<имя>` / `<alias>.<поле>` / `executor.<поле>` или None."""
    m = _PARAM_REF.fullmatch(ref)
    if not m:
        return f"ссылка {ref!r} должна быть input.<имя> или <alias>.<поле>"
    name = m.group(1)
    if name == "executor":
        if not executor_ok:
            return f"{ref}: executor.* подставляет исполнитель правки, только в fix.params"
        return None if m.group(2) in EXECUTOR_FIELDS else f"{ref}: у исполнителя есть только executor.user_id"
    if name == "input":
        return None if m.group(2) in inputs else f"{ref}: вход не объявлен в inputs"
    return None if name in aliases else f"{ref}: нет шага с as: {name} раньше"


def _fill_problems(text: str, aliases: set, inputs: set) -> list:
    problems = []
    for body in _FILL_BRACES.findall(text):
        m = _FILL_BODY.fullmatch(body)
        if not m:
            problems.append(f"подстановка {{{body}}}: нужен вид {{alias.поле}} или {{alias.поле|фильтр}}")
            continue
        name, field, flt = m.groups()
        if name == "input":
            if field not in inputs:
                problems.append(f"подстановка {{{body}}}: вход input.{field} не объявлен в inputs")
        elif name not in aliases:
            problems.append(f"подстановка {{{body}}}: нет шага с as: {name}")
        if flt is not None and flt not in FILL_FILTERS:
            problems.append(f"подстановка {{{body}}}: фильтр {flt} неизвестен (есть {', '.join(sorted(FILL_FILTERS))})")
    return problems


def _answer_problems(answer: str) -> list:
    problems = []
    plain = _FILL_BRACES.sub("X", answer)  # точка внутри {alias.поле} не конец предложения
    if len([s for s in _SENTENCE_END.split(plain) if s.strip()]) > MAX_CHAT_SENTENCES:
        problems.append(f"ответ длиннее {MAX_CHAT_SENTENCES} предложений")
    water = [w for w in CHAT_FILLER if w in answer.lower()]
    if water:
        problems.append(f"вода в ответе: {', '.join(water)}")
    if len(answer) > MAX_CHAT_CHARS:
        problems.append(f"ответ длиннее {MAX_CHAT_CHARS} символов ({len(answer)})")
    return problems


def _fix_statements(sql: str):
    """Один проход: литералы '…' и комментарии -- обезвреживаются, режем по `;`. -> (операторы, ошибка)."""
    statements, current, i, n = [], [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "'":
            i += 1
            while True:
                if i >= n:
                    return statements, "незакрытая строка в кавычках"
                if sql[i] == "'":
                    if sql[i + 1:i + 2] == "'":
                        i += 2
                        continue
                    break
                i += 1
            current.append("''")
        elif sql.startswith("--", i):
            while i < n and sql[i] != "\n":
                i += 1
            continue
        elif c == ";":
            statements.append("".join(current).strip())
            current = []
        elif ord(c) > 127:
            return statements, "не-ASCII символ вне строки в кавычках"
        else:
            current.append(c)
        i += 1
    statements.append("".join(current).strip())
    return [s for s in statements if s], None


def _where_problems(statement: str) -> list:
    """WHERE на верхнем уровне скобок, и до RETURNING, если он есть."""
    depth, where, returning = 0, None, None
    for pos, token in enumerate(_FIX_WORD_OR_PAREN.findall(statement)):
        if token == "(":
            depth += 1
        elif token == ")":
            depth -= 1
            if depth < 0:
                return [f"fix.sql: лишняя закрывающая скобка: {statement[:40]!r}"]
        elif depth == 0 and token.lower() == "where" and where is None:
            where = pos
        elif depth == 0 and token.lower() == "returning" and returning is None:
            returning = pos
    if depth != 0:
        return [f"fix.sql: скобки не сходятся: {statement[:40]!r}"]
    if where is None or (returning is not None and returning < where):
        return [f"fix.sql: UPDATE или DELETE без WHERE на верхнем уровне (до RETURNING): {statement[:40]!r}"]
    return []


def _fix_sql_problems(sql: str, tables: list, write_tables: set) -> list:
    """Белый список для fix.sql: BEGIN; UPDATE/DELETE/INSERT по таблицам из fix.tables; COMMIT."""
    if _FIX_REJECT.search(sql):
        return ["fix.sql: нельзя $, /* */, обратную косую, двойные кавычки, E-строки, \\r и управляющие символы"]
    statements, error = _fix_statements(sql)
    if error:
        return [f"fix.sql: {error}"]
    problems = []
    if len(statements) < 3 or statements[0].upper() != "BEGIN" or statements[-1].upper() != "COMMIT":
        problems.append("fix.sql: вне транзакции: первым BEGIN, последним COMMIT и хотя бы один оператор между ними")
    targets = set()
    last = len(statements) - 1
    for i, st in enumerate(statements):
        if (i == 0 and st.upper() == "BEGIN") or (i == last and st.upper() == "COMMIT"):
            continue
        m = _FIX_STATEMENT.match(st)
        if not m:
            problems.append(f"fix.sql: оператор не разрешён: {st[:40]!r} (можно UPDATE, DELETE FROM, INSERT INTO)")
            continue
        target = next(g for g in m.groups() if g).lower()
        if target == "only":
            problems.append(f"fix.sql: оператор не разрешён: {st[:40]!r} (ONLY не допускается)")
            continue
        targets.add(target)
        if _FIX_NESTED_WRITE.search(st[m.end():]):
            problems.append(f"fix.sql: вложенная запись (WITH/INSERT/UPDATE/DELETE внутри оператора): {st[:40]!r}")
        if not st.upper().startswith("INSERT"):
            problems.extend(_where_problems(st))
        if _FIX_FORBIDDEN.search(st):
            problems.append(f"fix.sql: запрещено EXECUTE: {st[:40]!r}")
        allowed = FIX_FUNCTIONS | FIX_KEYWORDS | ({target} if st.upper().startswith("INSERT") else set())
        for name in sorted({n.lower() for n in _FIX_CALL.findall(st)} - allowed):
            problems.append(f"fix.sql: запрещена функция {name}(), её нет в белом списке ({', '.join(sorted(FIX_FUNCTIONS))})")
    declared = {x.lower() for x in tables}
    if not declared:
        problems.append("fix.tables пуст: перечисли таблицы, которые меняет fix.sql")
    for table in sorted(targets - declared):
        problems.append(f"fix.sql пишет в таблицу {table}, а её нет в fix.tables")
    for table in tables:
        if table not in write_tables:
            problems.append(f"fix.tables: таблица {table} не в write-tables.txt")
    return problems


def _executor_param_problems(name: str, sql: str) -> list:
    """executor.* подставляет исполнитель; не подставленная заглушка должна падать, а не писаться в данные:
    это гарантирует только `cast(:<param> as uuid)`."""
    clean = _sql_clean(sql)
    ref = re.compile(rf"(?<![:\w]):{re.escape(name)}\b")
    cast = re.compile(rf"\bcast\s*\(\s*:{re.escape(name)}\s+as\s+uuid\s*\)", re.IGNORECASE)
    if len(ref.findall(clean)) == len(cast.findall(clean)):
        return []
    return [f"fix.sql: параметр :{name} (executor.*) можно использовать только как cast(:{name} as uuid) — "
            "незаполненная заглушка должна падать, а не записываться"]


def _fix_problems(fix, query_ids: set, write_tables: set, aliases: set, inputs: set,
                  query_params: dict | None = None) -> list:
    problems = []
    for key, query in (("precheck", fix.precheck), ("verify", fix.verify)):
        if query not in query_ids:
            problems.append(f"fix.{key}: запроса {query} нет в references/queries")
        elif query_params is not None:
            for name in sorted(query_params.get(query, set()) - set(fix.params)):
                problems.append(f"fix.{key}: запросу {query} нужен :{name}, его нет в fix.params")
    statements, error = _fix_statements(fix.sql)
    if not error:
        for name in sorted(sql_params(";".join(statements)) - set(fix.params)):
            problems.append(f"fix.sql: параметр :{name} не задан в fix.params")
    for key, ref in fix.params.items():
        issue = _reference_problem(ref, aliases, inputs, executor_ok=True)
        if issue:
            problems.append(f"fix.params.{key}: {issue}")
        elif ref.startswith("executor."):
            problems.extend(_executor_param_problems(key, fix.sql))
    for issue in check_syntax(fix.expected_rows, aliases):
        problems.append(f"fix.expected_rows: {issue}")
    problems.extend(_fix_sql_problems(fix.sql, fix.tables, write_tables))
    return problems


def _evict_template_problems(template: str, aliases: set, inputs: set) -> list:
    """Шаблон `evict: <кеш>::<ключ с подстановками>`: подстановки заменяем на `<x>` и сверяем с `_EVICT_OK`."""
    problems = list(_fill_problems(template, aliases, inputs))
    shape = _FILL_BRACES.sub("<x>", template)
    cache, sep, key = shape.partition("::")
    if not sep or not _EVICT_OK.fullmatch(shape):
        problems.append(f"evict {template!r}: нужен вид <кеш>::<ключ с подстановками>, без пустого ключа и без * кроме ведущего *_")
        return problems
    if "{" in template.partition("::")[0]:
        problems.append("evict: имя кеша должно быть буквальным, без подстановки")
    if re.search(r"[^A-Za-z0-9_*:-]", shape.replace("<x>", "")):
        problems.append("evict: в ключе только ASCII [A-Za-z0-9_-]")
    if cache in EVICT_FORBIDDEN_CACHES:
        problems.append(f"evict: кеш {cache} кнопкой сбрасывать нельзя (сессии и черновики)")
    if not template.endswith("}"):
        problems.append("evict: ключ должен заканчиваться подстановкой {alias.поле}, а не пустым хвостом или *")
    elif not key.endswith("<x>"):
        problems.append("evict: ключ должен заканчиваться подстановкой {alias.поле}")
    return problems


def check_scenario(s: Scenario, query_ids: set, write_tables: set, query_params: dict | None = None) -> list:
    """Смысловые правила сценария v3; формат уже проверил `scenario.load`."""
    name = f"scenarios/{s.area}/{s.id}.yaml"
    out = []

    def add(msg: str, where: str = "") -> None:
        out.append(f"{name}:1: {where + ': ' if where else ''}{msg}")

    inputs = {i.name for i in s.inputs}
    aliases = {st.alias for st in s.steps}
    if "input" in aliases:
        add("alias input зарезервирован под входы")
    if "executor" in aliases:
        add("alias executor зарезервирован под исполнителя правки")
    earlier = set()
    seen_queries = set()
    for i, step in enumerate(s.steps):
        if step.query in seen_queries:
            add(f"запрос {step.query} встречается в шагах больше одного раза", f"шаг {i}")
        seen_queries.add(step.query)
        if step.query not in query_ids:
            add(f"запроса {step.query} нет в references/queries", f"шаг {i}")
        for key, ref in step.params.items():
            issue = _reference_problem(ref, earlier, inputs)
            if issue:
                add(f"params.{key}: {issue}", f"шаг {i}")
        earlier.add(step.alias)

    last = len(s.outcomes) - 1
    if s.outcomes[last].when != "otherwise":
        add("последний исход должен быть otherwise (when: otherwise)")
    for i, o in enumerate(s.outcomes):
        where = f"исход {i}"
        if i != last and re.search(r"\botherwise\b", o.when):
            add("otherwise только последним исходом", where)
        elif o.when != "otherwise":
            for issue in check_syntax(o.when, aliases):
                add(f"условие {o.when!r}: {issue}", where)
        if o.fallback is None and o.answer is None:
            add("нет ни answer, ни fallback", where)
        if o.risk is not None and o.risk not in RISKS:
            add(f"risk {o.risk} недопустим (есть {', '.join(sorted(RISKS))})", where)
        if o.fix is not None:
            if o.risk != "data":
                add("fix требует risk: data", where)
            for issue in _fix_problems(o.fix, query_ids, write_tables, aliases, inputs, query_params):
                add(issue, where)
        if o.fix is not None and o.evict is not None:
            # исполнитель отдаёт одну кнопку на исход: при обоих сброс кеша потерялся бы
            add("fix и evict в одном исходе нельзя: одна кнопка на исход", where)
        if o.evict is not None:
            if o.risk != "data":
                add("evict требует risk: data", where)
            for issue in _evict_template_problems(o.evict, aliases, inputs):
                add(issue, where)
        for field, text in (("answer", o.answer), ("duty", o.duty)):
            if not text:
                continue
            for issue in _fill_problems(text, aliases, inputs):
                add(f"{field}: {issue}", where)
            for kind in _scenario_personal_data(text):
                add(f"{field}: персональные данные ({kind}), заменить заглушкой", where)
        if o.answer is not None:
            for issue in _answer_problems(o.answer):
                add(issue, where)
            for issue in _answer_contact_problems(o.answer):
                add(f"answer: {issue}", where)
    for i, example in enumerate(s.examples):
        for kind in _scenario_personal_data(example):
            add(f"персональные данные ({kind}), заменить заглушкой", f"examples[{i}]")
    return out


def _check_scenarios(root: Path, query_ids: set) -> list:
    folder = root / "scenarios"
    if not folder.is_dir():
        return []
    query_params = {q: sql_params((root / "queries" / f"{q}.sql").read_text(encoding="utf-8"))
                    for q in query_ids}
    violations, loaded = [], []
    write_tables = read_write_tables(folder / "write-tables.txt")
    paths = sorted(folder.glob("*/*.yaml"))
    for path in paths:
        try:
            loaded.append(load_scenario(path))
        except ScenarioError as e:
            violations.append(f"scenarios/{path.parent.name}/{e}")
    seen = {}
    for s in loaded:
        if s.id in seen:
            violations.append(f"scenarios/{s.area}/{s.id}.yaml:1: id {s.id} повторяется (уже есть в {seen[s.id]})")
        seen.setdefault(s.id, s.area)
        violations.extend(check_scenario(s, query_ids, write_tables, query_params))

    index = folder / "INDEX.md"
    if not paths and not index.exists():
        return violations
    if not index.exists():
        violations.append("scenarios/INDEX.md:1: оглавления нет")
        return violations
    listed = {}
    for line in index.read_text(encoding="utf-8").splitlines():
        m = _SCENARIO_ROW.match(line)
        if m and line != SCENARIO_INDEX_HEAD.splitlines()[0]:
            listed[m.group(1)] = line
    for s in loaded:
        if s.id not in listed:
            violations.append(f"scenarios/INDEX.md:1: сценарий {s.id} есть, а в оглавлении его нет")
        elif listed[s.id] != scenario_row(s):
            violations.append(f"scenarios/INDEX.md:1: строка сценария {s.id} устарела")
    for orphan in sorted(set(listed) - {p.stem for p in paths}):
        violations.append(f"scenarios/INDEX.md:1: в оглавлении есть {orphan}, а файла нет")
    return violations


def _check_fixtures_tree(folder: Path | None, scenario_ids: set) -> list:
    """Фикстуры `eval/scenarios`: лишние файлы, неизвестные папки, формат, персональные данные.

    Сами фикстуры не прогоняются — это делают тесты eval.
    """
    if folder is None or not Path(folder).is_dir():
        return []
    folder = Path(folder)
    out = []
    for path in sorted(folder.rglob("*")):
        if path.is_dir():
            continue
        rel = path.relative_to(folder)
        name = f"eval/scenarios/{rel.as_posix()}"
        if len(rel.parts) == 1 and path.name == "README.md":
            continue
        if len(rel.parts) != 2 or path.suffix != ".yaml":
            out.append(f"{name}:1: лишний файл: фикстуры — только <id сценария>/<имя>.yaml")
            continue
        if rel.parts[0] not in scenario_ids:
            out.append(f"{name}:1: нет сценария с id {rel.parts[0]}")
        try:
            load_fixture(path)
        except FixtureError as e:
            out.append(f"{name}:1: {e}")
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for kind in _scenario_personal_data(line):
                out.append(f"{name}:{number}: персональные данные ({kind}), заменить заглушкой")
    return out


def check_tree(root: Path, eval_scenarios: Path | None = None) -> list:
    root = Path(root)
    if eval_scenarios is None:
        parents = root.resolve().parents
        candidate = parents[1] / "eval" / "scenarios" if len(parents) > 1 else None
        eval_scenarios = candidate if candidate and candidate.is_dir() else None
    violations = []
    playbooks = root / "playbooks"
    queries = set()
    for path in sorted((root / "queries").glob("*.sql")) if (root / "queries").is_dir() else []:
        queries.add(path.stem)
        violations.extend(check_query(path.name, path.read_text(encoding="utf-8")))

    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        violations.extend(check_text(relative, text, queries, masked_ok=relative.startswith("scenarios/")))
        if path.parent.parent == playbooks and not _is_auxiliary(path.name):
            section = read_front_matter(text).get("section")
            if section and section != path.parent.name:
                violations.append(f"{relative}:1: section в шапке ({section}) не совпадает с папкой")

    violations.extend(_check_scenarios(root, queries))
    scenario_ids = {p.stem for p in (root / "scenarios").glob("*/*.yaml")}
    violations.extend(_check_fixtures_tree(eval_scenarios, scenario_ids))

    if not playbooks.is_dir():
        return violations
    files = {p.stem for p in playbooks.glob("*/*.md") if not _is_auxiliary(p.name)}
    index = playbooks / "INDEX.md"
    if not index.exists():
        violations.append("playbooks/INDEX.md:1: оглавления нет")
        return violations
    listed = set()
    for line in index.read_text(encoding="utf-8").splitlines():
        match = _INDEX_ROW.match(line)
        if match:
            listed.add(match.group(1))
    for missing in sorted(files - listed):
        violations.append(f"playbooks/INDEX.md:1: плейбук {missing} есть, а в оглавлении его нет")
    for orphan in sorted(listed - files):
        violations.append(f"playbooks/INDEX.md:1: в оглавлении есть {orphan}, а файла нет")
    return violations


def main(argv) -> int:
    args = [a for a in argv[1:] if a != "--stale"]
    root = Path(args[0]) if args else Path(__file__).parent.parent / "references"
    violations = check_tree(root)
    for line in violations:
        print(line)
    if "--stale" in argv:
        repos = Path(os.environ.get("KEZEKSHI_REPOS") or Path(__file__).resolve().parents[3])
        warnings = stale(root, repos)
        for line in warnings:
            print(f"проверить: {line}")
        print(f"{len(warnings)} плейбуков проверить" if warnings else "устаревших плейбуков нет")
    print(f"{len(violations)} нарушений" if violations else "нарушений нет")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
