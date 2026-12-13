"""Выполнение правки, резервные копии строк, откат (шаги 6–7 ревью правки).

Вся правка — одна транзакция на основной базе:

    BEGIN
    SET LOCAL lock_timeout = '2s'; SET LOCAL statement_timeout = '10s'
    pg_try_advisory_xact_lock(LOCK_KEY)        — одна правка одновременно
    для UPDATE/DELETE: SELECT … FOR UPDATE       — старые строки
    оператор шаблона + RETURNING                 — новые строки
    INSERT INTO kezekshi_fix_backup …            — копии
    сумма строк ≠ expected → ROLLBACK, иначе COMMIT, потом verify()

Строки снимаются как текст `to_jsonb(<таблица>.*)::text` и пишутся в копию как
`%s::jsonb`; при откате значения берутся подзапросом из копии прямо на сервере и
восстанавливаются `jsonb_populate_record(NULL::<таблица>, …)`. Python разбирает
текст только для решений (ключ, изменённые столбцы), с Decimal вместо float, —
numeric и прочие типы проходят туда и обратно без потерь.

Соединение должно быть в режиме autocommit: `BEGIN`/`COMMIT`/`ROLLBACK`
модуль пишет сам (как `db.py`).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

import _paths  # noqa: F401
from fix_sql import Stmt

LOCK_KEY = 40072026
BACKUP_TABLE = "kezekshi_fix_backup"
ROLLBACK_WINDOW = timedelta(hours=24)
ROLLBACK_PREFIX = "rollback:"  # копии строк, снятые при откате, лежат под fix_id = rollback:<fix_id>

LOCK_BUSY = "уже идёт другая правка"
FOREIGN_CHANGE = "строку уже меняли после правки, откат только с ноутбука"
ALREADY_ROLLED_BACK = "правку уже откатывали"


@dataclass
class ExecResult:
    ok: bool
    rows: int
    reason: str
    verify: list[dict] = field(default_factory=list)


class _Refuse(Exception):
    """Правку выполнять нельзя: транзакция откатывается, причина уходит дежурному."""


# --- имена -----------------------------------------------------------------

def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def quote_literal(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def quote_table(table: str) -> str:
    """`schema.name` или `name` (как в `Stmt.table`) → `"schema"."name"`."""
    return ".".join(quote_ident(part) for part in table.split("."))


_PK_SQL = (
    "SELECT a.attname FROM pg_index i"
    " JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)"
    " WHERE i.indrelid = %(t)s::regclass AND i.indisprimary"
    " ORDER BY array_position(i.indkey::int2[], a.attnum)"
)
_GENERATED_SQL = (
    "SELECT attname FROM pg_attribute"
    " WHERE attrelid = %(t)s::regclass AND attnum > 0 AND NOT attisdropped AND attgenerated <> ''"
)


def primary_key(conn: Any, table: str) -> list[str]:
    """Столбцы первичного ключа по порядку. Пустой список — ключа нет, правку на такой таблице не делаем."""
    cur = conn.cursor()
    cur.execute(_PK_SQL, {"t": quote_table(table)})
    return [r[0] for r in cur.fetchall()]


def _generated(conn: Any, table: str) -> set[str]:
    cur = conn.cursor()
    cur.execute(_GENERATED_SQL, {"t": quote_table(table)})
    return {r[0] for r in cur.fetchall()}


# --- выполнение --------------------------------------------------------------

def _used(sql: str, params: dict) -> dict:
    """Только параметры, которые есть в тексте оператора."""
    names = set(re.findall(r"%\((\w+)\)s", sql))
    return {k: v for k, v in params.items() if k in names}


def _parse(text: Any) -> dict | None:
    """Текст jsonb → dict только для решений в Python (ключи, какие столбцы поменялись).

    Числа — Decimal: float потерял бы точность numeric. Сами значения в базу из Python
    не возвращаются: копии пишутся и читаются как текст jsonb на стороне сервера.
    """
    if text is None:
        return None
    if not isinstance(text, str):  # драйвер уже разобрал jsonb (не должно быть: берём ::text)
        text = json.dumps(text)
    return json.loads(text, parse_float=Decimal)


def _canon(value: Any) -> str:
    """Сравнимое представление значения столбца; Decimal → строка с исходной точностью и масштабом."""
    return json.dumps(value, default=str, sort_keys=True, ensure_ascii=False)


def _key(row: dict, pk: list[str]) -> str:
    return _canon([row.get(c) for c in pk])


# pk собирается на сервере из текста строки: в Python значения ключа не проходят.
_BACKUP_INSERT = (
    f"INSERT INTO {BACKUP_TABLE} (fix_id, table_name, op, pk, old_row, new_row)"
    " VALUES (%s, %s, %s,"
    " (SELECT jsonb_object_agg(e.key, e.value) FROM jsonb_each(%s::jsonb) e WHERE e.key = ANY(%s)),"
    " %s::jsonb, %s::jsonb)"
)


def _run_stmt(cur: Any, conn: Any, fix_id: str, st: Stmt, params: dict) -> int:
    """Один оператор с копиями строк; возвращает число изменённых строк."""
    if st.kind not in ("insert", "update", "delete"):
        raise _Refuse(f"разрешены только INSERT, UPDATE, DELETE, а не {st.kind}")
    if st.problems:
        raise _Refuse(f"оператор {st.kind.upper()} {st.table} не прошёл разбор: {'; '.join(st.problems)}")
    pk = primary_key(conn, st.table)
    if not pk:
        raise _Refuse(f"у таблицы {st.table} нет первичного ключа: копию строк не снять")
    q = quote_table(st.table)
    old: dict[str, str] = {}  # ключ → текст jsonb старой строки
    if st.kind in ("update", "delete"):
        if not st.where_sql:
            raise _Refuse(f"{st.kind.upper()} без WHERE")
        sel = f"SELECT to_jsonb({q}.*)::text FROM {q} WHERE {st.where_sql} FOR UPDATE"
        cur.execute(sel, _used(sel, params))
        for (text,) in cur.fetchall():
            old[_key(_parse(text), pk)] = text
    sql = st.sql.rstrip().rstrip(";").rstrip() + f" RETURNING to_jsonb({q}.*)::text"
    cur.execute(sql, _used(sql, params))
    new_rows = [r[0] for r in cur.fetchall()]
    for text in new_rows:
        if st.kind == "update":
            before = old.get(_key(_parse(text), pk))
            if before is None:
                raise _Refuse(f"оператор UPDATE {st.table} меняет первичный ключ или задел строку, "
                              "которой не было в копии: правка не выполнена")
            values = (fix_id, st.table, "update", text, pk, before, text)
        elif st.kind == "delete":
            values = (fix_id, st.table, "delete", text, pk, text, None)
        else:
            values = (fix_id, st.table, "insert", text, pk, None, text)
        cur.execute(_BACKUP_INSERT, values)
    return len(new_rows)


def _db_reason(e: Exception) -> str:
    import psycopg.errors as pe
    if isinstance(e, pe.LockNotAvailable):
        return "строки заняты другим запросом дольше 2 с (lock_timeout): правка не выполнена"
    if isinstance(e, pe.QueryCanceled):
        return "оператор не уложился в 10 с (statement_timeout): правка не выполнена"
    # Текст ошибки не берём: в нём бывают значения строк (персональные данные).
    return f"ошибка базы {getattr(e, 'sqlstate', None) or type(e).__name__}: правка не выполнена"


def execute_fix(conn: Any, fix_id: str, stmts: list[Stmt], params: dict, expected: int,
                verify: Callable[[], list[dict]], *, mismatch_reason: str | None = None) -> ExecResult:
    """Выполнить правку одной транзакцией с копиями строк.

    `mismatch_reason` — своя причина вместо «изменилось бы N строк вместо M» (её даёт откат).
    """
    import psycopg

    conn.autocommit = True  # транзакцию открываем сами
    cur = conn.cursor()
    cur.execute("BEGIN")
    total = 0
    try:
        cur.execute("SET LOCAL lock_timeout = '2s'")
        cur.execute("SET LOCAL statement_timeout = '10s'")
        cur.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,))
        if not cur.fetchone()[0]:
            raise _Refuse(LOCK_BUSY)
        for st in stmts:
            total += _run_stmt(cur, conn, fix_id, st, params)
        if total != expected:
            raise _Refuse(mismatch_reason or f"изменилось бы {total} строк вместо {expected}")
        cur.execute("COMMIT")
    except _Refuse as e:
        cur.execute("ROLLBACK")
        return ExecResult(False, total, str(e), [])
    except psycopg.Error as e:
        cur.execute("ROLLBACK")
        if mismatch_reason and isinstance(e, psycopg.errors.UniqueViolation):
            # откат вставляет удалённую строку, а строка с тем же ключом уже появилась
            return ExecResult(False, 0, mismatch_reason, [])
        return ExecResult(False, 0, _db_reason(e), [])
    except BaseException:
        try:
            cur.execute("ROLLBACK")
        except Exception:  # не затирать исходную ошибку
            pass
        raise
    try:
        checked = verify()
    except Exception as e:  # правка уже применена: сообщаем, но не делаем вид, что её нет
        return ExecResult(True, total, f"правка выполнена, но проверка не выполнилась: {type(e).__name__}", [])
    return ExecResult(True, total, "", checked)


# --- откат -------------------------------------------------------------------

_BACKUPS_SQL = (
    f"SELECT id, table_name, op, pk::text, old_row::text, new_row::text FROM {BACKUP_TABLE}"
    " WHERE fix_id = %s ORDER BY id DESC"
)
_FIX_INFO_SQL = f"SELECT min(created_at), count(*) FROM {BACKUP_TABLE} WHERE fix_id = %s"


def _saved(column: str, pname: str) -> str:
    """Подзапрос к копии на сервере: значения не проходят через Python."""
    return f"(SELECT {column} FROM {BACKUP_TABLE} WHERE id = %({pname})s)"


def _pk_match(q: str, pk: list[str], pname: str) -> str:
    rec = f"jsonb_populate_record(NULL::{q}, {_saved('pk', pname)})"
    return " AND ".join(f"{quote_ident(c)} = ({rec}).{quote_ident(c)}" for c in pk)


def inverse(conn: Any, fix_id: str) -> list[tuple[Stmt, dict]]:
    """Обратные операторы по резервным копиям, в обратном порядке.

    Это код, а не шаблон сценария: такие пары возвращает только эта функция; единственный
    параметр каждого оператора — `b_<id>`, номер строки копии (значения берутся из копии на сервере).
    Каждый оператор задевает не больше одной строки и только если она не менялась после правки:
    - UPDATE назад — только изменённые столбцы (без генерируемых),
      `WHERE <pk> AND <эти столбцы> = <новые значения>`;
    - DELETE вставленной строки — `WHERE <pk> AND вся строка = вставленной`;
    - INSERT удалённой — из копии (без генерируемых столбцов; при занятом ключе — ошибка, откат).
    Строки, в которых правка ничего не поменяла, пропускаются.
    """
    cur = conn.cursor()
    cur.execute(_BACKUPS_SQL, (fix_id,))
    rows = cur.fetchall()
    result: list[tuple[Stmt, dict]] = []
    generated: dict[str, set[str]] = {}
    for id_, table, op, pk, old_row, new_row in rows:
        pk, old_row, new_row = _parse(pk), _parse(old_row), _parse(new_row)
        if table not in generated:
            generated[table] = _generated(conn, table)
        gen = generated[table]
        q = quote_table(table)
        b = f"b_{id_}"
        cols = list(pk)
        if op == "update":
            changed = [c for c in old_row if c not in gen and _canon(old_row.get(c)) != _canon(new_row.get(c))]
            if not changed:
                continue
            rec = f"jsonb_populate_record(NULL::{q}, {_saved('old_row', b)})"
            sets = ", ".join(f"{quote_ident(c)} = ({rec}).{quote_ident(c)}" for c in changed)
            same = " AND ".join(
                f"(to_jsonb({q}.*) -> {quote_literal(c)}) = ({_saved('new_row', b)} -> {quote_literal(c)})"
                for c in changed)
            where = f"{_pk_match(q, cols, b)} AND {same}"
            st = Stmt("update", table, f"UPDATE {q} SET {sets} WHERE {where}", where)
        elif op == "insert":
            where = f"{_pk_match(q, cols, b)} AND to_jsonb({q}.*) = {_saved('new_row', b)}"
            st = Stmt("delete", table, f"DELETE FROM {q} WHERE {where}", where)
        elif op == "delete":
            ins_cols = [c for c in old_row if c not in gen]
            names = ", ".join(quote_ident(c) for c in ins_cols)
            picks = ", ".join(f"r.{quote_ident(c)}" for c in ins_cols)
            st = Stmt("insert", table,
                      f"INSERT INTO {q} ({names}) OVERRIDING SYSTEM VALUE"
                      f" SELECT {picks} FROM jsonb_populate_record(NULL::{q}, {_saved('old_row', b)}) r", None)
        else:
            raise ValueError(f"неизвестная операция в копии: {op!r}")
        result.append((st, {b: id_}))
    return result


def _fix_info(conn: Any, fix_id: str) -> tuple[datetime | None, int]:
    cur = conn.cursor()
    cur.execute(_FIX_INFO_SQL, (fix_id,))
    row = cur.fetchone()
    return (row[0], int(row[1] or 0)) if row else (None, 0)


def rollback_fix(conn: Any, fix_id: str, now: datetime) -> ExecResult:
    """Откатить правку по резервным копиям (не позже 24 ч после неё)."""
    conn.autocommit = True  # запросы к копиям не должны открыть транзакцию драйвера
    created, count = _fix_info(conn, fix_id)
    if not count:
        return ExecResult(False, 0, "нет резервных копий этой правки: откатывать нечего", [])
    if _fix_info(conn, ROLLBACK_PREFIX + fix_id)[1]:
        return ExecResult(False, 0, ALREADY_ROLLED_BACK, [])
    if now - created > ROLLBACK_WINDOW:
        return ExecResult(False, 0, "правке больше 24 ч: откат только с ноутбука", [])
    pairs = inverse(conn, fix_id)
    stmts = [st for st, _ in pairs]
    params: dict = {}
    for _, p in pairs:
        params.update(p)
    result = execute_fix(conn, ROLLBACK_PREFIX + fix_id, stmts, params, len(pairs), lambda: [],
                         mismatch_reason=FOREIGN_CHANGE)
    if not result.ok and result.reason == FOREIGN_CHANGE and _fix_info(conn, ROLLBACK_PREFIX + fix_id)[1]:
        # два отката наперегонки: первый успел, второй увидел уже восстановленные строки
        return ExecResult(False, 0, ALREADY_ROLLED_BACK, [])
    return result
