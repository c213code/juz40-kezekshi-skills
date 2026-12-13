"""План запроса правки (шаг 3 SQL-ревью): `EXPLAIN` без выполнения.

`EXPLAIN (FORMAT JSON)` без `ANALYZE` оператор не запускает. Он идёт в
`BEGIN READ ONLY … ROLLBACK` на основной базе ролью `kezekshi_fix`; параметры
подставляет драйвер. Оценки планировщика шумные, поэтому здесь отсекаются
только грубые случаи: полный просмотр большой таблицы и явно слишком много
строк. Точное число строк проверяют предпроверка и выполнение (C3, C5).

Соединение должно быть в режиме autocommit: транзакцию модуль открывает сам.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import _paths  # noqa: F401
from fix_sql import Stmt

_NAMED = re.compile(r"%\((\w+)\)s")


@dataclass
class PlanInfo:
    est_rows: float
    total_cost: float
    seq_scans: list[tuple[str, float]] = field(default_factory=list)  # (таблица, reltuples)


def _seq_scan_tables(node: Any, found: list[tuple[str | None, str]]) -> None:
    """Все Seq Scan в дереве, включая SubPlan и CTE (они лежат в «Plans» дочерних узлов)."""
    if not isinstance(node, dict):
        return
    if node.get("Node Type") == "Seq Scan" and node.get("Relation Name"):
        item = (node.get("Schema"), node["Relation Name"])
        if item not in found:
            found.append(item)
    for child in node.get("Plans") or []:
        _seq_scan_tables(child, found)


_STATS_WITH_SCHEMA = (
    "SELECT c.reltuples, c.relpages, coalesce(pg_partition_root(c.oid), c.oid)::regclass::text "
    "FROM pg_class c WHERE c.oid = to_regclass(quote_ident(%(s)s) || '.' || quote_ident(%(t)s))"
)
_STATS_NO_SCHEMA = (
    "SELECT c.reltuples, c.relpages, coalesce(pg_partition_root(c.oid), c.oid)::regclass::text "
    "FROM pg_class c WHERE c.oid = to_regclass(quote_ident(%(t)s))"
)


def _top_rows(plan: dict) -> float:
    rows = float(plan.get("Plan Rows") or 0)
    if rows == 0:
        # У ModifyTable своё «Plan Rows» бывает 0: реальные строки у дочернего узла.
        children = plan.get("Plans") or []
        if children:
            rows = max(float(c.get("Plan Rows") or 0) for c in children)
    return rows


def explain(conn: Any, stmt: Stmt, params: dict) -> PlanInfo:
    """План оператора. Ошибка базы (нет таблицы, плохой тип) уходит наверх как есть."""
    conn.autocommit = True  # BEGIN READ ONLY открываем сами
    cur = conn.cursor()
    used = {n: params[n] for n in dict.fromkeys(_NAMED.findall(stmt.sql)) if n in params}
    cur.execute("BEGIN READ ONLY")
    try:
        cur.execute("SET LOCAL lock_timeout = '2s'")
        cur.execute("SET LOCAL statement_timeout = '10s'")
        cur.execute("EXPLAIN (FORMAT JSON) " + stmt.sql, used)
        raw = cur.fetchone()[0]
        doc = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        plan = doc[0]["Plan"]
        tables: list[tuple[str | None, str]] = []
        _seq_scan_tables(plan, tables)
        # Партиции складываются по корню: полный просмотр всех листьев — это просмотр всей таблицы.
        groups: dict[str, float] = {}
        for schema, name in tables:
            if schema:
                cur.execute(_STATS_WITH_SCHEMA, {"s": schema, "t": name})
            else:
                cur.execute(_STATS_NO_SCHEMA, {"t": name})
            row = cur.fetchone()
            if not row or row[0] is None:
                root, tuples = (f"{schema}.{name}" if schema else name), -1.0
            else:
                root, tuples = row[2], float(row[0])
                # reltuples = 0 при relpages > 0: таблицу ни разу не анализировали (старый PG), размер неизвестен.
                if tuples < 0 or (tuples == 0 and (row[1] or 0) > 0):
                    tuples = -1.0
            prev = groups.get(root, 0.0)
            groups[root] = -1.0 if (prev < 0 or tuples < 0) else prev + tuples
        seq = list(groups.items())
        return PlanInfo(_top_rows(plan), float(plan.get("Total Cost") or 0), seq)
    finally:
        try:
            cur.execute("ROLLBACK")
        except Exception:  # не затирать исходную ошибку
            pass


def plan_problems(info: PlanInfo, row_limit: int = 200, big_table: int = 100_000) -> list[str]:
    """Пустой список — план приемлем."""
    problems: list[str] = []
    for table, tuples in info.seq_scans:
        if tuples < 0:
            problems.append(f"полный просмотр таблицы {table}: статистика не собрана, размер неизвестен")
        elif tuples > big_table:
            problems.append(f"полный просмотр таблицы {table} (около {tuples:.0f} строк): нужен индекс по условию")
    if info.est_rows > 10 * row_limit:
        problems.append(f"планировщик ждёт около {info.est_rows:.0f} строк, больше {10 * row_limit}: условие слишком широкое")
    return problems
