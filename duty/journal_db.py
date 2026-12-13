"""Журнал случаев (SQLite): без текстов ответов и персональных данных, бессрочно.

Тексты и данные учеников лежат в папке случая. Время хранится строкой ISO в UTC
фиксированного формата, чтобы окна считались сравнением строк.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable

from model import Answer, Task

ACTIONS = ("sent_as_is", "sent_edited", "self")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    task_id TEXT PRIMARY KEY,
    received_at TEXT NOT NULL,
    chat_title TEXT,
    message_link TEXT,
    stage INTEGER,
    path TEXT,
    scenario_id TEXT,
    outcome INTEGER,
    queries TEXT,
    risk TEXT,
    flags TEXT,
    cost_usd REAL,
    costs TEXT,
    latency_s REAL,
    duty_action TEXT,
    fix_status TEXT
);
CREATE INDEX IF NOT EXISTS cases_received_at ON cases (received_at);
"""

# Этап работ, к которому относится запись журнала (этап 3 — исполнитель на VM).
STAGE = 3


def _iso(dt: datetime) -> str:
    """Время в UTC одним форматом; наивное время считаем UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def open_journal(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.executescript(_SCHEMA)
    conn.commit()
    return conn


def record(conn: sqlite3.Connection, answer: Answer, task: Task, received_at: datetime,
           latency_s: float, queries: list[str], costs: dict[str, float]) -> None:
    """Записать случай. Повторная запись того же задания обновляет данные, но не стирает
    отметку дежурного (`duty_action`)."""
    conn.execute(
        """
        INSERT INTO cases (task_id, received_at, chat_title, message_link, stage, path, scenario_id,
                           outcome, queries, risk, flags, cost_usd, costs, latency_s, fix_status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(task_id) DO UPDATE SET
            received_at=excluded.received_at, chat_title=excluded.chat_title,
            message_link=excluded.message_link, stage=excluded.stage, path=excluded.path,
            scenario_id=excluded.scenario_id, outcome=excluded.outcome, queries=excluded.queries,
            risk=excluded.risk, flags=excluded.flags, cost_usd=excluded.cost_usd,
            costs=excluded.costs, latency_s=excluded.latency_s, fix_status=excluded.fix_status
        """,
        (
            task.id, _iso(received_at), task.chat_title, task.message_link, STAGE, answer.path,
            answer.scenario_id, answer.outcome, json.dumps(queries, ensure_ascii=False),
            answer.risk, json.dumps(answer.flags, ensure_ascii=False), answer.cost_usd,
            json.dumps(costs, ensure_ascii=False), latency_s,
            "proposed" if answer.fix is not None else None,
        ),
    )
    conn.commit()


def set_action(conn: sqlite3.Connection, task_id: str, action: str) -> None:
    if action not in ACTIONS:
        raise ValueError(f"неизвестное действие дежурного: {action!r}")
    cur = conn.execute("UPDATE cases SET duty_action = ? WHERE task_id = ?", (action, task_id))
    if cur.rowcount == 0:
        raise KeyError(task_id)
    conn.commit()


def same_scenario_last_hour(conn: sqlite3.Connection, scenario_id: str, now: datetime,
                            exclude: Iterable[str] = ()) -> int:
    """Случаи сценария за час. `exclude` — id заданий, которые не считать (текущее и его
    родитель: продолжение — тот же инцидент, а не второй)."""
    since = _iso(now - timedelta(hours=1))
    skip = sorted({t for t in exclude if t})
    sql = "SELECT COUNT(*) FROM cases WHERE scenario_id = ? AND received_at > ?"
    if skip:
        sql += f" AND task_id NOT IN ({', '.join('?' * len(skip))})"
    row = conn.execute(sql, (scenario_id, since, *skip)).fetchone()
    return row[0]


def spend(conn: sqlite3.Connection, since: datetime) -> float:
    row = conn.execute(
        "SELECT COALESCE(SUM(cost_usd), 0) FROM cases WHERE received_at >= ?", (_iso(since),)
    ).fetchone()
    return float(row[0])


def share_as_is(conn: sqlite3.Connection, scenario_id: str | None, days: int,
                now: datetime) -> tuple[int, int]:
    """(отправлено без правок, всего с отметкой) за `days` дней; `scenario_id=None` — все сценарии.
    В «всего» входят sent_as_is, sent_edited и self (ответ агента не пригодился как есть);
    случаи без отметки дежурного в счёт не идут."""
    sql = ("SELECT COALESCE(SUM(duty_action = 'sent_as_is'), 0), COUNT(*) FROM cases "
           "WHERE duty_action IN ('sent_as_is', 'sent_edited', 'self') AND received_at >= ?")
    args: list = [_iso(now - timedelta(days=days))]
    if scenario_id is not None:
        sql += " AND scenario_id = ?"
        args.append(scenario_id)
    as_is, total = conn.execute(sql, args).fetchone()
    return int(as_is), int(total)
