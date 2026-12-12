"""Прогон сценария v3: входы -> шаги -> исход -> заполненный шаблон ответа.

Модуль чистый: исполнитель запросов (id запроса + параметры -> строки)
передаётся снаружи. Любая ошибка данных (пустой результат, нет поля,
ошибка исполнителя) даёт `fallback="agent"` с причиной, а не падение
и не ответ с пустой подстановкой.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from conditions import ConditionError, evaluate_count, evaluate_when
from inputs import extract
from scenario import Scenario, ScenarioError, load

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
    evict_key: str | None = None  # ключ кеша для сброса кнопкой (исход с `evict`)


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


def _substitute(template: str, results: dict[str, list[dict]], inputs: dict[str, str], on_value=None) -> str:
    """Общий цикл подстановки; `on_value` получает каждое подставленное значение по порядку."""
    def sub(m: re.Match) -> str:
        alias, name, flt = m.groups()
        ref = f"{alias}.{name}"
        value = _lookup(alias, name, results, inputs)
        if _is_empty(value):
            raise FillError(f"{ref}: пустое значение")
        text = _apply_filter(value, flt, ref)
        if on_value is not None:
            on_value(text)
        return text
    return _PLACEHOLDER.sub(sub, template)


def fill(template: str, results: dict[str, list[dict]], inputs: dict[str, str]) -> str:
    """Подставляет `{alias.поле}`, `{input.имя}` и фильтры `|date`, `|almaty`."""
    return _substitute(template, results, inputs)


def filled_values(template: str, results: dict[str, list[dict]], inputs: dict[str, str]) -> list[str]:
    """Значения каждой подстановки после фильтров, по порядку (для проверки выровненного ответа)."""
    values: list[str] = []
    _substitute(template, results, inputs, values.append)
    return values


# fix.params из исполнителя «Правки»: сценарий их не знает, кнопка подставляет сама (executor.user_id — аккаунт
# того, кто нажал). Заглушка не uuid: если её не заменили, cast(... as uuid) уронит правку, а не запишет чужое имя.
EXECUTOR_PLACEHOLDERS = {"executor.user_id": "<executor.user_id>"}


def _resolve_params(params: dict[str, str], results, inputs, executor_ok: bool = False) -> dict[str, str]:
    out = {}
    for key, ref in params.items():
        if executor_ok and ref in EXECUTOR_PLACEHOLDERS:
            out[key] = EXECUTOR_PLACEHOLDERS[ref]
            continue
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
            if not evaluate_when(o.when, results):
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
                fix_params = _resolve_params(o.fix.params, results, inputs, executor_ok=True)
                fix_params["expected_rows"] = evaluate_count(o.fix.expected_rows, results)
            # пустая подстановка в ключе -> FillError -> дежурному (как у answer): пустой ключ нельзя отдавать кнопке
            evict_key = fill(o.evict, results, inputs) if o.evict is not None else None
            return Result(s.id, i, answer, duty, o.risk, None, fix_params, results, "", evict_key)
        return agent("ни одно условие не подошло", results)
    except (ConditionError, FillError) as e:
        return agent(str(e), results)
    except Exception as e:  # исполнитель: любая ошибка -> дежурный, а не падение
        return agent(f"ошибка исполнителя: {type(e).__name__}: {e}", results)


# ---------- CLI ----------

EXIT_UNKNOWN = 2
EXIT_NEED_QUERY = 3
EXIT_FALLBACK = 4
EXIT_REPEATED_QUERY = 5


class _MissingResult(Exception):
    """В results.json нет строк для запроса (внутренний сигнал CLI)."""


def _format(s: Scenario, r: Result) -> str:
    """Ответ в формате скилла: «Ответ в чат» / «Тебе» / «Причина»."""
    if r.fallback:
        # не «Ответ в чат»: этот текст нельзя вставлять в чат
        lines = ["**Сценарий не подошёл**", r.reason]
    else:
        lines = ["**Ответ в чат**", r.answer or ""]
    if r.outcome is None and not r.fallback:
        # нет контакта: просить автора, дежурному делать нечего
        lines.append("**Тебе:** жди логин от автора")
        lines.append(f"**Причина:** {s.title}, {r.reason}")
        return "\n".join(lines)
    base = r.duty or "продолжай по плейбукам"
    duty = f"[risk: {r.risk}] {base}" if r.risk else base
    lines.append(f"**Тебе:** {duty}")
    if r.fix_params:
        lines.append("```json")
        lines.append(json.dumps(r.fix_params, ensure_ascii=False, sort_keys=True, indent=2))
        lines.append("```")
    where = f"исход {r.outcome}" if r.outcome is not None else "без исхода"
    lines.append(f"**Причина:** {s.title}, {where}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Прогон сценария v3 по результатам запросов")
    ap.add_argument("id")
    ap.add_argument("--text", required=True, help="файл с текстом обращения")
    ap.add_argument("--results", required=True, help="results.json: id запроса -> строки")
    ap.add_argument("--root", default=str(Path(__file__).resolve().parent.parent / "references"))
    args = ap.parse_args(argv)

    matches = sorted(Path(args.root).glob(f"scenarios/*/{args.id}.yaml"))
    if not matches:
        print(f"сценарий не найден: {args.id}", file=sys.stderr)
        return EXIT_UNKNOWN
    try:
        s = load(matches[0])
    except ScenarioError as e:
        print(f"сценарий не загружается: {e}", file=sys.stderr)
        return EXIT_UNKNOWN
    try:
        text = Path(args.text).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"не удалось прочитать --text {args.text}: {e}", file=sys.stderr)
        return EXIT_UNKNOWN
    try:
        data = json.loads(Path(args.results).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        print(f"не удалось прочитать --results {args.results}: {e}", file=sys.stderr)
        return EXIT_UNKNOWN
    if not isinstance(data, dict):
        print("results.json: верхний уровень должен быть объектом {id запроса: строки}", file=sys.stderr)
        return EXIT_UNKNOWN
    for q, rows in data.items():
        if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
            print(f"results.json: значение {q!r} должно быть списком объектов", file=sys.stderr)
            return EXIT_UNKNOWN

    missing: list[tuple[str, dict]] = []
    asked: dict[str, dict] = {}
    repeated: list[str] = []

    def execute(query: str, params: dict[str, str]) -> list[dict]:
        if query in asked and asked[query] != params:
            repeated.append(query)
            raise _MissingResult(query)
        asked[query] = params
        if query not in data:
            missing.append((query, params))
            raise _MissingResult(query)
        return data[query]

    r = run(s, text, execute)
    if repeated:
        print(f"запрос {repeated[0]} вызван дважды с разными параметрами", file=sys.stderr)
        return EXIT_REPEATED_QUERY
    if missing:
        query, params = missing[0]
        print(f"нужен запрос: {query} {json.dumps(params, ensure_ascii=False, sort_keys=True)}")
        return EXIT_NEED_QUERY
    print(_format(s, r))
    return EXIT_FALLBACK if r.fallback else 0


if __name__ == "__main__":
    sys.exit(main())
