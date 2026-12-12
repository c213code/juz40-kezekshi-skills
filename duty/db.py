"""Запросы на реплике: сценарии (по id файла) и SELECT агента.

Соединение (`connect`) должно быть в режиме autocommit: транзакцию
`BEGIN READ ONLY` модуль открывает сам и всегда откатывает.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from uuid import UUID

import _paths  # noqa: F401
from check_playbooks import _sql_clean
from run_scenario import Executor


class QueryError(Exception):
    """Запрос нельзя выполнить: плохой id, нет параметра, слишком много строк."""


_QUERY_ID = re.compile(r"[a-z0-9-]+")
_PARAM = re.compile(r"(?<!:):([A-Za-z_]\w*)")


def load_query(root: Path, query_id: str) -> str:
    if not _QUERY_ID.fullmatch(query_id or ""):
        raise QueryError(f"Недопустимый id запроса: {query_id!r}")
    path = Path(root) / f"{query_id}.sql"
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise QueryError(f"Нет файла запроса {query_id}.sql") from None


def param_matches(sql: str) -> list[re.Match]:
    """`:name` вне строк и комментариев; позиции относятся к исходному `sql`; `::тип` не параметр."""
    masked = _sql_clean(sql, keep_length=True)  # позиции те же, строки и комментарии — пробелы
    return list(_PARAM.finditer(masked))


def to_driver_sql(sql: str, params: dict[str, str]) -> str:
    """`:name` вне строк и комментариев → `%(name)s`; `::тип` не трогает; `%` → `%%`."""
    out: list[str] = []
    pos = 0
    for m in param_matches(sql):
        name = m.group(1)
        if name not in params:
            raise QueryError(f"Нет значения параметра :{name}")
        out.append(sql[pos:m.start()].replace("%", "%%"))
        out.append(f"%({name})s")
        pos = m.end()
    out.append(sql[pos:].replace("%", "%%"))
    return "".join(out)


def _used_params(sql: str, params: dict[str, str]) -> dict[str, str]:
    names = set(_PARAM.findall(_sql_clean(sql, keep_length=True)))
    return {k: params[k] for k in names}


def _normalize(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, (list, tuple)):
        return [_normalize(v) for v in value]
    return value


def normalize_row(row: dict) -> dict:
    return {k: _normalize(v) for k, v in row.items()}


def _fetch(connect: Callable[[], Any], sql: str, params: dict | None,
           row_limit: int, timeout_ms: int) -> tuple[list[dict], bool]:
    """Возвращает (строки не больше row_limit, были ли строки сверх лимита)."""
    conn = connect()
    try:
        # BEGIN READ ONLY открываем сами, поэтому драйвер не должен начинать свою транзакцию.
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute("BEGIN READ ONLY")
        try:
            cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
            if params is None:
                cur.execute(sql)
            else:
                cur.execute(sql, params)
            names = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(row_limit + 1)
        finally:
            try:
                cur.execute("ROLLBACK")
            except Exception:  # не затирать исходную ошибку
                pass
        overflow = len(rows) > row_limit
        return [normalize_row(dict(zip(names, r))) for r in rows[:row_limit]], overflow
    finally:
        conn.close()


def make_executor(connect: Callable[[], Any], root: Path,
                  row_limit: int = 1000, timeout_ms: int = 5000) -> Executor:
    def execute(query_id: str, params: dict[str, str]) -> list[dict]:
        sql = load_query(root, query_id)
        driver_sql = to_driver_sql(sql, params)
        rows, overflow = _fetch(connect, driver_sql, _used_params(sql, params), row_limit, timeout_ms)
        if overflow:
            # Обрезать нельзя: от этого меняется rows(x) в условиях сценария.
            raise QueryError(f"Запрос вернул больше {row_limit} строк")
        return rows
    return execute


# --- SELECT агента -------------------------------------------------------

_FORBIDDEN_STMT = {"InsertStmt", "UpdateStmt", "DeleteStmt", "MergeStmt"}
_FORBIDDEN_FUNCS = {
    "pg_sleep", "pg_terminate_backend", "pg_cancel_backend", "set_config",
    "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "pg_sleep_for", "pg_sleep_until",
    "pg_stat_file", "query_to_xml", "cursor_to_xml", "pg_reload_conf", "pg_rotate_logfile",
}


def _forbidden_func(name: str) -> bool:
    return name in _FORBIDDEN_FUNCS or name.startswith(("lo_", "dblink", "pg_ls_", "pg_advisory_"))


def _walk(node: Any, problems: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _FORBIDDEN_STMT:
                problems.append(f"запрещён оператор {key}")
            elif key == "lockingClause":
                problems.append("запрещены FOR UPDATE / FOR SHARE")
            elif key == "intoClause" and value:
                problems.append("запрещён SELECT INTO")
            elif key == "FuncCall":
                parts = value.get("funcname", [])
                last = parts[-1].get("String", {}).get("sval", "") if parts else ""
                if _forbidden_func(last.lower()):
                    problems.append(f"запрещена функция {last}")
            _walk(value, problems)
    elif isinstance(node, list):
        for item in node:
            _walk(item, problems)


def select_problems(sql: str) -> list[str]:
    """Пустой список — запрос можно выполнять инструментом агента."""
    import pglast
    from pglast.parser import parse_sql_json

    try:
        tree = json.loads(parse_sql_json(sql))
    except pglast.parser.ParseError as e:
        return [f"не разбирается как SQL: {e}"]
    stmts = tree.get("stmts", [])
    if len(stmts) != 1:
        return [f"нужен ровно один оператор, а не {len(stmts)}"]
    problems: list[str] = []
    if "SelectStmt" not in stmts[0].get("stmt", {}):
        problems.append("разрешён только SELECT")
    _walk(stmts[0], problems)
    return list(dict.fromkeys(problems))


def run_select(connect: Callable[[], Any], sql: str, limit: int = 100) -> tuple[list[dict], bool]:
    """Возвращает (строки, обрезано). Строк больше limit — отдаём первые limit и truncated=True."""
    problems = select_problems(sql)
    if problems:
        raise QueryError("; ".join(problems))
    body = sql.strip().rstrip(";").rstrip()
    wrapped = f"select * from (\n{body}\n) q limit {int(limit) + 1}"
    return _fetch(connect, wrapped, None, limit, 5000)
