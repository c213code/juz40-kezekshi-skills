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


def check_text(name: str, text: str) -> list:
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

    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8")
        violations.extend(check_text(relative, text))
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
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).parent.parent / "references"
    violations = check_tree(root)
    for line in violations:
        print(line)
    print(f"{len(violations)} нарушений" if violations else "нарушений нет")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
