"""Прогон сценария v3: входы -> шаги -> исход -> заполненный шаблон ответа.

Модуль чистый: исполнитель запросов (id запроса + параметры -> строки)
передаётся снаружи. Любая ошибка данных (пустой результат, нет поля,
ошибка исполнителя) даёт `fallback="agent"` с причиной, а не падение
и не ответ с пустой подстановкой.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from conditions import ConditionError, evaluate
from inputs import extract
from scenario import Scenario

Executor = Callable[[str, dict[str, str]], list[dict]]

MISSING_CONTACT = "Оқушының логинін (пошта немесе телефон) жіберіңізші."

_PLACEHOLDER = re.compile(r"\{(\w+)\.(\w+)(?:\|(\w+))?\}")
_ALMATY = timedelta(hours=5)


class FillError(Exception):
    """Подстановка невозможна: нет значения, неверный фильтр или не дата."""


@dataclass
class Result:
    scenario_id: str
    outcome: int | None
    answer: str | None
    duty: str
    risk: str | None
    fallback: str | None
    fix_params: dict | None
    results: dict[str, list[dict]] = field(default_factory=dict)
    reason: str = ""


def _lookup(alias: str, name: str, results: dict[str, list[dict]], inputs: dict[str, str]):
    """Значение `input.<name>` или поля первой строки результата `alias`."""
    if alias == "input":
        if name not in inputs:
            raise FillError(f"нет входа input.{name}")
        return inputs[name]
    rows = results.get(alias)
    if not rows:
        raise FillError(f"результат {alias} пуст или шаг не выполнялся: нет {alias}.{name}")
    if name not in rows[0]:
        raise FillError(f"в результате {alias} нет поля {alias}.{name}")
    return rows[0][name]


def _to_datetime(value, ref: str) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError as e:
            raise FillError(f"{ref}: не дата: {value!r}") from e
    else:
        raise FillError(f"{ref}: не дата: {value!r}")
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _apply_filter(value, flt: str | None, ref: str) -> str:
    if flt is None:
        return str(value)
    if flt == "date":
        return _to_datetime(value, ref).strftime("%d.%m")
    if flt == "almaty":
        return (_to_datetime(value, ref) + _ALMATY).strftime("%d.%m %H:%M")
    raise FillError(f"{ref}: неизвестный фильтр |{flt}")


def _is_empty(value) -> bool:
    """None и пустая строка — пустое значение; 0 и False — нормальные."""
    return value is None or (isinstance(value, str) and not value.strip())


def fill(template: str, results: dict[str, list[dict]], inputs: dict[str, str]) -> str:
    """Подставляет `{alias.поле}`, `{input.имя}` и фильтры `|date`, `|almaty`."""
    def sub(m: re.Match) -> str:
        alias, name, flt = m.groups()
        ref = f"{alias}.{name}"
        value = _lookup(alias, name, results, inputs)
        if _is_empty(value):
            raise FillError(f"{ref}: пустое значение")
        return _apply_filter(value, flt, ref)
    return _PLACEHOLDER.sub(sub, template)


def _resolve_params(params: dict[str, str], results, inputs) -> dict[str, str]:
    out = {}
    for key, ref in params.items():
        alias, _, name = ref.partition(".")
        value = _lookup(alias, name, results, inputs)
        if _is_empty(value):
            raise FillError(f"{ref}: пустое значение")
        out[key] = str(value)
    return out


def _depends_on_empty(params: dict[str, str], results: dict[str, list[dict]]) -> bool:
    """Ссылка на алиас без строк (пустой или пропущенный шаг)."""
    for ref in params.values():
        alias = ref.partition(".")[0]
        if alias != "input" and not results.get(alias):
            return True
    return False


def run(s: Scenario, text: str, execute: Executor) -> Result:
    def agent(reason: str, results=None) -> Result:
        return Result(s.id, None, None, "", None, "agent", None, results or {}, reason)

    found = extract(text, s.inputs)
    for spec in s.inputs:
        if spec.required and not found[spec.name]:
            return Result(s.id, None, MISSING_CONTACT, "", None, None, None, {}, f"нет входа {spec.name}")
    for name, values in found.items():
        if len(values) > 1:
            return agent(f"неоднозначный контакт: {name} = {', '.join(values)}")
    inputs = {name: values[0] for name, values in found.items() if values}

    results: dict[str, list[dict]] = {}
    try:
        for step in s.steps:
            if _depends_on_empty(step.params, results):
                # шаг не от чего считать (ученик не найден): результата нет,
                # условия, которые его читают, дадут agent, остальные работают
                continue
            params = _resolve_params(step.params, results, inputs)
            results[step.alias] = execute(step.query, params)
        for i, o in enumerate(s.outcomes):
            if not evaluate(o.when, results):
                continue
            if o.fallback:
                reason = f"исход {i}: {o.fallback}"
                try:
                    duty = fill(o.duty, results, inputs)
                except FillError as e:
                    duty = o.duty
                    reason += f"; duty не заполнен: {e}"
                return Result(s.id, i, None, duty, o.risk, o.fallback, None, results, reason)
            answer = fill(o.answer, results, inputs) if o.answer is not None else None
            duty = fill(o.duty, results, inputs)
            fix_params = None
            if o.fix:
                fix_params = _resolve_params(o.fix.params, results, inputs)
                fix_params["expected_rows"] = evaluate(o.fix.expected_rows, results)
            return Result(s.id, i, answer, duty, o.risk, None, fix_params, results, "")
        return agent("ни одно условие не подошло", results)
    except (ConditionError, FillError) as e:
        return agent(str(e), results)
    except Exception as e:  # исполнитель: любая ошибка -> дежурный, а не падение
        return agent(f"ошибка исполнителя: {type(e).__name__}: {e}", results)
