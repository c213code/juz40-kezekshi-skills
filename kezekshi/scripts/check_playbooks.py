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

from build_playbooks import FIELDS, has_field, read_front_matter  # noqa: E402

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
_EVICT_OK = re.compile(rf"(?:\w+|<[^<>]+>)::(?:\*_)?{_SEGMENT}(?:_{_SEGMENT})*_?")
_PLACEHOLDER = re.compile(r"<[^<>]+>")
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
    code = _SQL_LITERAL.sub("''", _SQL_COMMENT.sub("", text))
    statements = [s for s in code.split(";") if s.strip()]
    if len(statements) != 1:
        violations.append(f"queries/{name}:1: в файле должен быть ровно один запрос")
    if statements and not re.match(r"\s*(select|with)\b", statements[0], re.IGNORECASE):
        violations.append(f"queries/{name}:1: запрос должен начинаться с SELECT или WITH")
    if _WRITE_SQL.search(code):
        violations.append(f"queries/{name}:1: запрос пишет в базу, а должен только читать")
    return violations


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


def check_text(name: str, text: str, queries=None) -> list:
    violations = []
    lines = text.splitlines()

    for number, line in enumerate(lines, 1):
        for kind in _personal_data(line):
            violations.append(f"{name}:{number}: персональные данные ({kind}), заменить заглушкой")

    def check_block(start, block, tag):
        if any("evicting" in item for item in block):
            for offset, item in enumerate(block):
                if _evict_problem(item):
                    violations.append(f"{name}:{start + 1 + offset}: сброс кеша с пустым, недописанным или слишком широким ключом")
        if tag not in PROSE_FENCES:
            for problem in _write_sql_problems("\n".join(block), tag in ("sql", "postgresql", "pgsql", "psql", "")):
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


def check_tree(root: Path) -> list:
    root = Path(root)
    violations = []
    playbooks = root / "playbooks"
    queries = set()
    for path in sorted((root / "queries").glob("*.sql")) if (root / "queries").is_dir() else []:
        queries.add(path.stem)
        violations.extend(check_query(path.name, path.read_text(encoding="utf-8")))

    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        violations.extend(check_text(relative, text, queries))
        if path.parent.parent == playbooks and not _is_auxiliary(path.name):
            section = read_front_matter(text).get("section")
            if section and section != path.parent.name:
                violations.append(f"{relative}:1: section в шапке ({section}) не совпадает с папкой")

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
