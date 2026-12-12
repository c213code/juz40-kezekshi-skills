"""Разбор шаблона `fix.sql` для SQL-ревью правки (шаг 2 ревью).

Шаг 1 (структура сценария, белый список таблиц) уже сделан на коммите
сценария. Здесь SQL разбирается настоящим парсером PostgreSQL (`pglast`):
код видит дерево, а не регулярные выражения, и может отдельно получить
условие `WHERE` (по нему снимается резервная копия строк одним `SELECT`).

Параметры в шаблоне — `:name`. Для разбора они превращаются в `$n`
(валидный PostgreSQL), а в результате возвращаются как `%(name)s` для драйвера.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

import _paths  # noqa: F401
from check_playbooks import FIX_FUNCTIONS, _sql_clean
from db import param_matches


class FixSqlError(ValueError):
    """Шаблон правки не разбирается как SQL."""


# --- типы значений параметров --------------------------------------------

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_EMAIL = re.compile(r"[^@\s<>'\"]+@[^@\s<>'\"]+\.[^@\s<>'\"]+")
_PHONE = re.compile(r"\+\d{11,12}")
_INT = re.compile(r"-?\d{1,18}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}(?::?\d{2})?)?")
_MAX_VALUE = 200


def param_kind(value: str) -> str | None:
    """Тип значения параметра или None, если такое значение подставлять нельзя."""
    if not isinstance(value, str) or not value or len(value) > _MAX_VALUE or "\n" in value or "\r" in value:
        return None
    if _UUID.fullmatch(value):
        return "uuid"
    if _PHONE.fullmatch(value):
        return "phone"
    if _EMAIL.fullmatch(value):
        return "email"
    if _INT.fullmatch(value):
        return "int"
    if _DATE.fullmatch(value):
        try:
            date.fromisoformat(value)
        except ValueError:
            return None
        return "date"
    if _DATETIME.fullmatch(value):
        try:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return "datetime"
    if value in ("true", "false"):
        return "bool"
    return None


# --- разбор ----------------------------------------------------------------

@dataclass
class Stmt:
    kind: Literal["insert", "update", "delete", "other"]
    table: str          # без кавычек, в нижнем регистре, со схемой, если она указана
    sql: str            # оператор с `%(name)s`, `%` экранирован как `%%`
    where_sql: str | None  # условие WHERE оттуда же (None у INSERT)
    problems: tuple[str, ...] = ()  # то, что нашёл сам разбор дерева; добавляется в stmt_problems


_KIND = {"InsertStmt": "insert", "UpdateStmt": "update", "DeleteStmt": "delete"}
_DML = set(_KIND)
_TX_OK = {"TRANS_STMT_BEGIN", "TRANS_STMT_START", "TRANS_STMT_COMMIT"}
_PLACEHOLDER = re.compile(r"\$(\d+)")
# Синтаксис SQL, который парсер превращает в вызов функции, но в шаблоне он написан как слово/оператор.
_FUNC_ALIASES = {"timezone": "now", "btrim": "trim", "ltrim": "trim", "rtrim": "trim"}


def _to_numbered(sql: str) -> tuple[str, list[str]]:
    """`:name` → `$n` (номер по первому появлению имени); возвращает (sql, имена по номерам)."""
    names: list[str] = []
    out: list[str] = []
    pos = 0
    for m in param_matches(sql):
        name = m.group(1)
        if name not in names:
            names.append(name)
        out.append(sql[pos:m.start()])
        out.append(f"${names.index(name) + 1}")
        pos = m.end()
    out.append(sql[pos:])
    return "".join(out), names


def _to_named(text: str, names: list[str]) -> str:
    """`$n` вне строк → `%(name)s`; остальные `%` экранируются."""
    masked = _sql_clean(text, keep_length=True)
    out: list[str] = []
    pos = 0
    for m in _PLACEHOLDER.finditer(masked):
        out.append(text[pos:m.start()].replace("%", "%%"))
        out.append(f"%({names[int(m.group(1)) - 1]})s")
        pos = m.end()
    out.append(text[pos:].replace("%", "%%"))
    return "".join(out)


def _func_name(call: dict) -> str:
    parts = call.get("funcname", [])
    return parts[-1].get("String", {}).get("sval", "") if parts else ""


def _schema_ok(names: list) -> bool:
    """Имя без схемы или со схемой pg_catalog (парсер сам так пишет trim, at time zone и т. п.)."""
    strs = [n.get("String", {}).get("sval", "") for n in names]
    return len(strs) == 1 or (len(strs) == 2 and strs[0] == "pg_catalog")


def _tree_problems(node: Any, problems: list[str], top: bool = True) -> None:
    """Функции вне белого списка, вложенные DML, блокировки строк."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _DML and not top:
                problems.append(f"вложенный {key[:-4].upper()} (например, в WITH) запрещён")
            elif key == "lockingClause":
                problems.append("запрещены FOR UPDATE / FOR SHARE")
            elif key == "intoClause" and value:
                problems.append("запрещён SELECT INTO")
            elif key == "CurrentOfExpr":
                problems.append("WHERE CURRENT OF запрещён")
            elif key == "A_Expr" and not _schema_ok(value.get("name", [])):
                problems.append("оператор из чужой схемы (OPERATOR(схема.оп)) запрещён")
            elif key == "FuncCall":
                name = _func_name(value)
                if not _schema_ok(value.get("funcname", [])):
                    problems.append(f"функция {name}() из схемы, отличной от pg_catalog, запрещена")
                elif _FUNC_ALIASES.get(name, name) not in FIX_FUNCTIONS:
                    problems.append(f"функции {name}() нет в белом списке ({', '.join(sorted(FIX_FUNCTIONS))})")
            _tree_problems(value, problems, top=False if key in _DML else top and key == "stmt")
    elif isinstance(node, list):
        for item in node:
            _tree_problems(item, problems, top=False)


def _relation(rel: dict) -> str:
    name = rel.get("relname", "")  # без .lower(): парсер сам приводит неквотированные имена к нижнему регистру
    schema = rel.get("schemaname")
    return f"{schema}.{name}" if schema else name


def split_fix(sql: str) -> list[Stmt]:
    """Операторы шаблона по порядку. `BEGIN`/`COMMIT` отбрасываются: транзакцию ведёт код.

    Не разбирается как SQL — `FixSqlError`.
    """
    import pglast
    from pglast.parser import parse_sql_json
    from pglast.stream import RawStream

    if re.search(r"\$(?:\d|\w*\$)", _sql_clean(sql, keep_length=True)):
        raise FixSqlError("в шаблоне нельзя писать $n и $$…$$: параметры задаются как :name")
    numbered, names = _to_numbered(sql)
    try:
        tree = json.loads(parse_sql_json(numbered))
        raws = pglast.parse_sql(numbered)
    except pglast.parser.ParseError as e:
        raise FixSqlError(f"не разбирается как SQL: {e}") from None
    result: list[Stmt] = []
    for raw_json, raw in zip(tree.get("stmts", []), raws):
        body = raw_json["stmt"]
        node_type, node = next(iter(body.items()))
        if node_type == "TransactionStmt" and node.get("kind") in _TX_OK:
            continue
        # Текст оператора — deparse дерева, а не срез исходной строки: libpg_query даёт байтовые
        # смещения, на кириллице срез по str ломается. Комментарии при этом отбрасываются.
        text = _to_named(RawStream()(raw.stmt), names)
        found: list[str] = []
        _tree_problems(raw_json, found)
        kind = _KIND.get(node_type)
        if kind is None:
            result.append(Stmt("other", "", text, None, (f"разрешены только INSERT, UPDATE, DELETE, а не {node_type}",) + tuple(found)))
            continue
        where = raw.stmt.whereClause if kind != "insert" else None
        where_sql = _to_named(RawStream()(where), names) if where is not None else None
        if kind != "insert" and node["relation"].get("alias"):
            found.append("алиас у изменяемой таблицы запрещён")
        if kind == "insert" and node.get("onConflictClause"):
            found.append("INSERT ... ON CONFLICT запрещён")
        if kind == "update" and node.get("fromClause"):
            found.append("UPDATE ... FROM запрещён: копию строк нельзя снять одним SELECT")
        if kind == "delete" and node.get("usingClause"):
            found.append("DELETE ... USING запрещён: копию строк нельзя снять одним SELECT")
        if node.get("returningList") or node.get("returningClause"):
            found.append("RETURNING в шаблоне запрещён: его добавляет код")
        if kind != "insert" and where_sql is None:
            found.append(f"{kind.upper()} без WHERE")
        result.append(Stmt(kind, _relation(node["relation"]), text, where_sql, tuple(dict.fromkeys(found))))
    return result


_NAMED = re.compile(r"%\((\w+)\)s")


def stmt_problems(stmts: list[Stmt], tables: set[str], params: dict[str, str]) -> list[str]:
    """Пустой список — шаблон можно ставить на ревью дальше."""
    problems: list[str] = []
    if not stmts:
        problems.append("в шаблоне нет ни одного оператора")
    allowed = set(tables)
    used: list[str] = []
    for i, st in enumerate(stmts, 1):
        label = f"оператор {i} ({st.kind.upper()}{' ' + st.table if st.table else ''})"
        problems.extend(f"{label}: {p}" for p in st.problems)
        if st.kind != "other" and st.table not in allowed:
            problems.append(f"{label}: таблицы {st.table} нет в fix.tables")
        used.extend(n for n in _NAMED.findall(_sql_clean(st.sql, keep_length=True)))
    for name in dict.fromkeys(used):
        if name not in params:
            problems.append(f"параметр {name}: нет значения")
        elif "executor.user_id" in str(params[name]):
            problems.append(f"параметр {name}: заглушка <executor.user_id> не заменена")
        elif param_kind(params[name]) is None:
            problems.append(f"параметр {name}: недопустимое значение (тип не опознан, длиннее 200 символов или с переводом строки)")
    return problems
