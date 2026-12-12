"""Отчёты дежурного, сигналы расхода и уборка папок. Всё строится кодом из журнала.

Время принимается параметром `now` (aware); границы дней и месяцев — по Алматы (UTC+5).
Тексты короткие, на русском, без персональных данных (в журнале их и нет).
"""
from __future__ import annotations

import logging
import os
import shutil
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from journal_db import _iso, share_as_is, spend

log = logging.getLogger("kezekshi.reports")

ALMATY = timezone(timedelta(hours=5))

# Порог этапа 2: не меньше 90% без правок и не меньше 10 отметок за 14 дней.
STAGE2_SHARE = 0.9  # только для текста; сравнение — в ready_scenarios
STAGE2_MIN_MARKS = 10
WINDOW_DAYS = 14


def _almaty(now: datetime) -> datetime:
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(ALMATY)


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=ALMATY)


# Пропуски (не обращение: path='skip') — не случаи: в счёт случаев и «без отметки» не идут,
# их стоимость в цене дня остаётся.
NOT_SKIP = "COALESCE(path, '') != 'skip'"


def _pct(part: int, whole: int) -> str:
    return f"{round(100 * part / whole)}%" if whole else "—"


def count_day(conn, day: date) -> int:
    lo, hi = _iso(_day_start(day)), _iso(_day_start(day + timedelta(days=1)))
    return conn.execute(f"SELECT COUNT(*) FROM cases WHERE received_at >= ? AND received_at < ? AND {NOT_SKIP}",
                        (lo, hi)).fetchone()[0]


def evening_report(conn, day: date) -> str:
    """Отчёт за календарный день по Алматы."""
    lo, hi = _iso(_day_start(day)), _iso(_day_start(day + timedelta(days=1)))
    period = "received_at >= ? AND received_at < ?"
    where = f"{period} AND {NOT_SKIP}"
    cost = conn.execute(f"SELECT COALESCE(SUM(cost_usd), 0) FROM cases WHERE {period}", (lo, hi)).fetchone()[0]
    total = conn.execute(f"SELECT COUNT(*) FROM cases WHERE {where}", (lo, hi)).fetchone()[0]
    lines = [f"Отчёт кезекші за {day.isoformat()}", f"Случаев: {total}"]
    if total:
        by_scenario = conn.execute(
            f"SELECT COALESCE(scenario_id, 'без сценария'), COUNT(*) FROM cases WHERE {where} "
            "GROUP BY 1 ORDER BY 2 DESC, 1", (lo, hi)).fetchall()
        lines.append("По сценариям: " + ", ".join(f"{s}: {n}" for s, n in by_scenario))
        acts = dict(conn.execute(
            f"SELECT COALESCE(duty_action, 'none'), COUNT(*) FROM cases WHERE {where} GROUP BY 1",
            (lo, hi)).fetchall())
        lines.append(f"Отправлено как есть: {acts.get('sent_as_is', 0)}, с правкой: {acts.get('sent_edited', 0)}, "
                     f"сам: {acts.get('self', 0)}, без отметки: {acts.get('none', 0)}")
        fixes = conn.execute(
            f"SELECT COUNT(*) FROM cases WHERE {where} AND fix_status IS NOT NULL", (lo, hi)).fetchone()[0]
        lines.append(f"Предложено правок кнопкой: {fixes}")
    lines.append(f"Цена дня: ${cost:.2f}")
    return "\n".join(lines)


def ready_scenarios(conn, now: datetime) -> list[str]:
    """Сценарии, прошедшие порог этапа 2 за 14 дней."""
    since = _iso(now - timedelta(days=WINDOW_DAYS))
    ids = [r[0] for r in conn.execute(
        "SELECT DISTINCT scenario_id FROM cases WHERE scenario_id IS NOT NULL AND received_at >= ? "
        "AND duty_action IS NOT NULL ORDER BY 1", (since,))]
    ready = []
    for sid in ids:
        as_is, marks = share_as_is(conn, sid, WINDOW_DAYS, now)
        if marks >= STAGE2_MIN_MARKS and as_is * 10 >= marks * 9:  # целочисленно: 90% без погрешности float
            ready.append(sid)
    return ready


def weekly_summary(conn, now: datetime) -> str:
    since = _iso(now - timedelta(days=WINDOW_DAYS))
    total, agent, latency = conn.execute(
        "SELECT COUNT(*), COALESCE(SUM(path = 'agent'), 0), AVG(latency_s) "
        f"FROM cases WHERE received_at >= ? AND {NOT_SKIP}", (since,)).fetchone()
    cost = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM cases WHERE received_at >= ?",
                        (since,)).fetchone()[0]
    as_is, marks = share_as_is(conn, None, WINDOW_DAYS, now)
    lines = [f"Сводка кезекші за {WINDOW_DAYS} дней", f"Случаев: {total}",
             f"Без правок: {_pct(as_is, marks)} ({as_is} из {marks} с отметкой)",
             f"Доля нетиповых: {_pct(int(agent), total)}",
             f"Цена: ${cost:.2f}",
             f"Среднее время ответа: {round(latency)} с" if latency is not None else "Среднее время ответа: —"]
    ids = [r[0] for r in conn.execute(
        "SELECT DISTINCT scenario_id FROM cases WHERE scenario_id IS NOT NULL AND received_at >= ? "
        "AND duty_action IS NOT NULL ORDER BY 1", (since,))]
    if ids:
        parts = []
        for sid in ids:
            a, m = share_as_is(conn, sid, WINDOW_DAYS, now)
            parts.append(f"{sid}: {a} из {m} ({_pct(a, m)})")
        lines.append("Без правок по сценариям: " + "; ".join(parts))
    ready = ready_scenarios(conn, now)
    lines.append("Прошли порог этапа 2: " + (", ".join(ready) if ready else "нет")
                 + f" (не меньше {round(STAGE2_SHARE * 100)}% и {STAGE2_MIN_MARKS} отметок)")
    return "\n".join(lines)


def cost_alerts(conn, now: datetime, day_usd: float, month_usd: float, sent: set[str]) -> list[str]:
    """Сигналы о расходе: по одному на день и на месяц. Ключи отправленных кладёт в `sent`."""
    local = _almaty(now)
    out = []
    day_key = f"cost-day:{local.date().isoformat()}"
    if day_key not in sent:
        day_cost = spend(conn, _day_start(local.date()))
        if day_cost > day_usd:
            sent.add(day_key)
            out.append(f"Расход дежурного за день ${day_cost:.2f} — больше порога ${day_usd:.2f}. Работа не остановлена.")
    month_key = f"cost-month:{local.strftime('%Y-%m')}"
    if month_key not in sent:
        month_cost = spend(conn, _day_start(local.date().replace(day=1)))
        if month_cost > month_usd:
            sent.add(month_key)
            out.append(f"Расход дежурного за месяц ${month_cost:.2f} — больше порога ${month_usd:.2f}. "
                       "Работа не остановлена.")
    return out


def _older(entry: os.DirEntry, cutoff: float) -> bool:
    return entry.stat(follow_symlinks=False).st_mtime < cutoff


TMP_DAYS = 1  # временные папки фото `.photos-*`


def _prune_tree(root: Path, cutoff: float) -> int:
    """Удаляет обычные файлы старше `cutoff` по mtime во всём дереве `root`, затем пустые папки
    (сам `root` остаётся). По ссылкам не ходит и ссылки не трогает."""
    removed = 0
    for dirpath, dirnames, filenames in os.walk(root, topdown=False, followlinks=False):
        for name in filenames:
            p = os.path.join(dirpath, name)
            try:
                st = os.lstat(p)
                if not os.path.islink(p) and st.st_mtime < cutoff and os.path.isfile(p):
                    os.unlink(p)
                    removed += 1
            except OSError as err:
                log.warning("уборка: %s не удалён: %s", p, err)
        if os.path.realpath(dirpath) != os.path.realpath(root):
            try:
                if not os.path.islink(dirpath) and not os.listdir(dirpath):
                    os.rmdir(dirpath)
            except OSError:
                pass  # не пусто или нет прав — не важно
    return removed


def cleanup(cases_dir: Path, fixes_dir: Path, now: datetime, days: int = 30,
            agent_home: Path | None = None) -> int:
    """Удаляет папки случаев (имя — число) и файлы правок `*.json` старше `days` по mtime, а также
    временные папки `.photos-*` старше суток. В `agent_home` (сессии Agent SDK с данными учеников)
    удаляет файлы старше `days`. Символические ссылки не обходятся и не удаляются.
    Возвращает число удалённого."""
    cutoff = (now - timedelta(days=days)).timestamp()
    tmp_cutoff = (now - timedelta(days=TMP_DAYS)).timestamp()
    removed = 0
    for root, want_dirs in ((Path(cases_dir), True), (Path(fixes_dir), False)):
        try:
            entries = list(os.scandir(root))
        except FileNotFoundError:
            continue
        except OSError as e:
            log.warning("уборка: не прочитать %s: %s", root, e)
            continue
        for e in entries:
            try:
                if e.is_symlink():
                    continue
                if want_dirs:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                    if e.name.isdigit():
                        limit = cutoff
                    elif e.name.startswith(".photos-"):
                        limit = tmp_cutoff
                    else:
                        continue
                    if _older(e, limit):
                        shutil.rmtree(e.path)  # rmtree не идёт по ссылкам внутри
                        removed += 1
                elif e.name.endswith(".json") and e.is_file(follow_symlinks=False) and _older(e, cutoff):
                    os.unlink(e.path)
                    removed += 1
            except OSError as err:
                log.warning("уборка: %s не удалён: %s", e.path, err)  # в следующий раз
    if agent_home is not None and Path(agent_home).is_dir() and not Path(agent_home).is_symlink():
        removed += _prune_tree(Path(agent_home), cutoff)
    return removed
