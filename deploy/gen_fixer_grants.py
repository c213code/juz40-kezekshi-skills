#!/usr/bin/env python3
"""Печатает GRANT для роли правок по списку write-tables.txt.

Запуск (вывод выполняет администратор базы в psql после deploy/fixer-role.sql):

    python3 deploy/gen_fixer_grants.py [путь к write-tables.txt] > grants.sql
    psql -f grants.sql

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


def render(lines: list[str]) -> str:
    """Строки файла (с комментариями и пустыми) → текст для psql. Странное имя таблицы — ValueError."""
    tables: list[str] = []
    for raw in lines:
        name = raw.strip()
        if not name or name.startswith("#"):
            continue
        if not _NAME.fullmatch(name):
            raise ValueError(f"недопустимое имя таблицы в write-tables.txt: {name!r}")
        if name not in tables:
            tables.append(name)
    out = [f"-- Сгенерировано deploy/gen_fixer_grants.py: {len(tables)} таблиц из write-tables.txt"]
    out += [f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {SCHEMA}.{t} TO {ROLE};" for t in tables]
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
    path = Path(argv[1]) if len(argv) > 1 else DEFAULT_FILE
    try:
        print(render(read_tables(path)))
    except (OSError, ValueError) as e:
        print(f"ошибка: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
