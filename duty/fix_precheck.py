"""Предпроверка правки: заново выполняет `fix.precheck` на реплике и сверяет число строк.

Выполняется дважды: при ревью (до показа кнопки) и сразу после нажатия «Выполнить».
Обновляются только алиасы шагов с запросом `fix.precheck`; остальные результаты берутся из файла правки.
Если данные ученика изменились между этими моментами, правка не выполняется.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import _paths  # noqa: F401
from conditions import evaluate_count
from db import _used_params, load_query
from run_scenario import Executor
from scenario import Scenario

QUERIES_ROOT = Path(__file__).resolve().parent.parent / "kezekshi" / "references" / "queries"


@dataclass
class Precheck:
    expected: int  # сколько строк получилось при повторном расчёте (-1, если расчёт не удался)
    ok: bool
    reason: str


def _failed(error: object) -> Precheck:
    return Precheck(expected=-1, ok=False, reason=f"предпроверка не выполнилась: {error}")


def precheck(s: Scenario, outcome: int, saved: dict, execute: Executor,
             row_limit: int = 200, queries_root: Path = QUERIES_ROOT) -> Precheck:
    try:
        fix = s.outcomes[outcome].fix
        if fix is None:
            raise ValueError(f"у исхода {outcome} нет раздела fix")
        # Параметры запроса — из сохранённых параметров правки, только те имена, что он использует.
        params = _used_params(load_query(Path(queries_root), fix.precheck), saved["params"])
        rows = execute(fix.precheck, params)
        # Копия: файл правки не меняем, подмена нужна только для расчёта.
        results = dict(saved["results"])
        for step in s.steps:
            if step.query == fix.precheck:
                results[step.alias] = rows
        now = evaluate_count(fix.expected_rows, results)
        was = saved["expected_rows"]
    except Exception as e:  # любой сбой — отказ, а не падение процесса правок
        return _failed(str(e) or type(e).__name__)
    if now != was:
        return Precheck(now, False, f"данные изменились: было {was}, сейчас {now}")
    if now == 0:
        return Precheck(now, False, "0 строк — править нечего")
    if now > row_limit:
        return Precheck(now, False, f"больше {row_limit} строк — только с ноутбука")
    return Precheck(now, True, "")
