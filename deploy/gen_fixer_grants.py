#!/usr/bin/env python3
"""Печатает GRANT для роли правок по списку write-tables.txt.

Запуск (вывод выполняет администратор базы в psql после deploy/fixer-role.sql):

    python3 deploy/gen_fixer_grants.py [путь к write-tables.txt] [--read-tables файл] > grants.sql
    psql -f grants.sql

`--read-tables` — таблицы, которые правка только читает: подзапросы в WHERE шаблона и
проверочный запрос (verify) на основной базе. Им даётся только SELECT. Формат тот же:
одна таблица в строке, # — комментарий. Таблица из обоих списков получает полные права.

Ничего не подключает и не выполняет сам.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROLE = "kezekshi_fix"
SCHEMA = "public"
DEFAULT_FILE = Path(__file__).resolve().parent.parent / "kezekshi" / "references" / "scenarios" / "write-tables.txt"
_NAME = re.compile(r"[a-z_][a-z0-9_]*")


def read_tables(path: Path) -> list[str]:
    return Path(path).read_text(encoding="utf-8").splitlines()


def _names(lines: list[str], source: str) -> list[str]:
    tables: list[str] = []
    for raw in lines:
        name = raw.strip()
        if not name or name.startswith("#"):
            continue
        if not _NAME.fullmatch(name):
            raise ValueError(f"недопустимое имя таблицы в {source}: {name!r}")
        if name not in tables:
            tables.append(name)
    return tables


def render(lines: list[str], read_lines: list[str] = ()) -> str:
    """Строки файлов (с комментариями и пустыми) → текст для psql. Странное имя таблицы — ValueError."""
    tables = _names(lines, "write-tables.txt")
    readonly = [t for t in _names(read_lines, "--read-tables") if t not in tables]
    out = [f"-- Сгенерировано deploy/gen_fixer_grants.py: {len(tables)} таблиц из write-tables.txt"]
    out += [f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {SCHEMA}.{t} TO {ROLE};" for t in tables]
    if readonly:
        out.append(f"-- Только чтение (WHERE и проверочные запросы правок): {len(readonly)} таблиц")
        out += [f"GRANT SELECT ON TABLE {SCHEMA}.{t} TO {ROLE};" for t in readonly]
    if tables:
        names = ", ".join(f"'{t}'" for t in tables)
        out += [
            "-- Последовательности serial-столбцов этих таблиц (без них INSERT шаблона не получит id).",
            "SELECT format('GRANT USAGE ON SEQUENCE %s TO " + ROLE + ";', s)",
            "  FROM (SELECT DISTINCT pg_get_serial_sequence(c.oid::regclass::text, a.attname) AS s",
            "          FROM pg_class c",
            "          JOIN pg_namespace n ON n.oid = c.relnamespace",
            "          JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped",
            f"         WHERE n.nspname = '{SCHEMA}' AND c.relname IN ({names})) q",
            " WHERE s IS NOT NULL",
            "\\gexec",
        ]
    return "\n".join(out)


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="GRANT для роли kezekshi_fix")
    ap.add_argument("write_tables", nargs="?", default=str(DEFAULT_FILE))
    ap.add_argument("--read-tables", dest="read_tables", default=None)
    args = ap.parse_args(argv[1:])
    try:
        read = read_tables(Path(args.read_tables)) if args.read_tables else []
        print(render(read_tables(Path(args.write_tables)), read))
    except (OSError, ValueError) as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
