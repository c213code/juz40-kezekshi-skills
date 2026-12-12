"""Формат сценария v3 и его загрузка из YAML.

Сценарий — один файл `scenarios/<area>/<id>.yaml`. Код проверяет структуру
строго: неизвестный ключ на любом уровне — ошибка с путём к полю.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

INPUT_KINDS = {"email", "phone", "email_or_phone", "uuid", "lesson"}
INPUT_SOURCES = {"text"}
FALLBACKS = {"agent"}


class ScenarioError(Exception):
    """Сценарий не прошёл проверку формата."""


@dataclass
class InputSpec:
    name: str
    kind: str
    required: bool


@dataclass
class Step:
    query: str
    alias: str
    params: dict[str, str]


@dataclass
class Fix:
    sql: str
    params: dict[str, str]
    tables: list[str]
    precheck: str
    expected_rows: str
    verify: str


@dataclass
class Outcome:
    when: str
    answer: str | None
    duty: str
    risk: str | None
    fallback: str | None
    fix: Fix | None
    evict: str | None = None  # сброс кеша кнопкой: "<кеш>::<ключ с подстановками>"


@dataclass
class Scenario:
    id: str
    title: str
    area: str
    signs: list[str]
    inputs: list[InputSpec]
    steps: list[Step]
    outcomes: list[Outcome]
    examples: list[str]
    verified: dict
    path: Path


class _Ctx:
    """Имя файла для сообщений об ошибках."""

    def __init__(self, path: Path):
        self.name = path.name

    def fail(self, where: str, msg: str):
        raise ScenarioError(f"{self.name}: {where}: {msg}")


def _mapping(c: _Ctx, where: str, value, required: set, optional: set = frozenset()) -> dict:
    if not isinstance(value, dict):
        c.fail(where, "ожидается словарь")
    for key in value:
        if key not in required | set(optional):
            c.fail(f"{where}.{key}" if where else str(key), "неизвестный ключ")
    for key in sorted(required):
        if key not in value:
            c.fail(f"{where}.{key}" if where else key, "обязательное поле отсутствует")
    return value


def _str(c: _Ctx, where: str, value, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        c.fail(where, "ожидается непустая строка")
    return value


def _str_list(c: _Ctx, where: str, value) -> list[str]:
    if not isinstance(value, list):
        c.fail(where, "ожидается список")
    return [_str(c, f"{where}[{i}]", v) for i, v in enumerate(value)]


def _str_dict(c: _Ctx, where: str, value) -> dict[str, str]:
    if not isinstance(value, dict):
        c.fail(where, "ожидается словарь")
    return {_str(c, f"{where}.{k}", k): _str(c, f"{where}.{k}", v) for k, v in value.items()}


def _inputs(c: _Ctx, raw) -> list[InputSpec]:
    if not isinstance(raw, dict):
        c.fail("inputs", "ожидается словарь")
    result = []
    for name, spec in raw.items():
        where = f"inputs.{name}"
        spec = _mapping(c, where, spec, {"kind"}, {"from", "required"})
        if spec.get("from", "text") not in INPUT_SOURCES:
            c.fail(f"{where}.from", f"допустимо: {sorted(INPUT_SOURCES)}")
        if spec["kind"] not in INPUT_KINDS:
            c.fail(f"{where}.kind", f"допустимо: {sorted(INPUT_KINDS)}, получено {spec['kind']!r}")
        required = spec.get("required", True)
        if not isinstance(required, bool):
            c.fail(f"{where}.required", "ожидается true или false")
        result.append(InputSpec(str(name), spec["kind"], required))
    return result


def _steps(c: _Ctx, raw) -> list[Step]:
    if not isinstance(raw, list) or not raw:
        c.fail("steps", "ожидается непустой список")
    result = []
    for i, item in enumerate(raw):
        where = f"steps[{i}]"
        item = _mapping(c, where, item, {"query", "as"}, {"params"})
        params = _str_dict(c, f"{where}.params", item.get("params", {}))
        result.append(Step(_str(c, f"{where}.query", item["query"]),
                           _str(c, f"{where}.as", item["as"]), params))
    aliases = [s.alias for s in result]
    for a in set(aliases):
        if aliases.count(a) > 1:
            c.fail("steps", f"повторяется as: {a}")
    return result


def _fix(c: _Ctx, where: str, raw) -> Fix:
    raw = _mapping(c, where, raw, {"sql", "precheck", "expected_rows", "verify"},
                   {"params", "tables"})
    return Fix(
        sql=_str(c, f"{where}.sql", raw["sql"]),
        params=_str_dict(c, f"{where}.params", raw.get("params", {})),
        tables=_str_list(c, f"{where}.tables", raw.get("tables", [])),
        precheck=_str(c, f"{where}.precheck", raw["precheck"]),
        expected_rows=_str(c, f"{where}.expected_rows", raw["expected_rows"]),
        verify=_str(c, f"{where}.verify", raw["verify"]),
    )


def _outcomes(c: _Ctx, raw) -> list[Outcome]:
    if not isinstance(raw, list) or not raw:
        c.fail("outcomes", "ожидается непустой список")
    result = []
    for i, item in enumerate(raw):
        where = f"outcomes[{i}]"
        item = _mapping(c, where, item, {"when"},
                        {"answer", "duty", "risk", "fallback", "fix", "evict"})
        fallback = item.get("fallback")
        if fallback is not None and fallback not in FALLBACKS:
            c.fail(f"{where}.fallback", f"допустимо: {sorted(FALLBACKS)}")
        result.append(Outcome(
            when=_str(c, f"{where}.when", item["when"]),
            answer=_str(c, f"{where}.answer", item["answer"]) if "answer" in item else None,
            duty=_str(c, f"{where}.duty", item["duty"]) if "duty" in item else "",
            risk=_str(c, f"{where}.risk", item["risk"]) if "risk" in item else None,
            fallback=fallback,
            fix=_fix(c, f"{where}.fix", item["fix"]) if "fix" in item else None,
            evict=_str(c, f"{where}.evict", item["evict"]) if "evict" in item else None,
        ))
    return result


def load(path: Path) -> Scenario:
    path = Path(path)
    c = _Ctx(path)
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ScenarioError(f"{path.name}: ошибка YAML: {e}") from e
    data = _mapping(c, "", data, {"id", "title", "area", "signs", "steps", "outcomes"},
                    {"inputs", "examples", "verified"})
    sid = _str(c, "id", data["id"])
    area = _str(c, "area", data["area"])
    if sid != path.stem:
        c.fail("id", f"{sid!r} не совпадает с именем файла {path.stem!r}")
    if area != path.parent.name:
        c.fail("area", f"{area!r} не совпадает с папкой {path.parent.name!r}")
    verified = data.get("verified", {})
    if not isinstance(verified, dict):
        c.fail("verified", "ожидается словарь")
    return Scenario(
        id=sid,
        title=_str(c, "title", data["title"]),
        area=area,
        signs=_str_list(c, "signs", data["signs"]),
        inputs=_inputs(c, data.get("inputs", {})),
        steps=_steps(c, data["steps"]),
        outcomes=_outcomes(c, data["outcomes"]),
        examples=_str_list(c, "examples", data.get("examples", [])),
        verified=verified,
        path=path,
    )


def load_all(root: Path) -> list[Scenario]:
    """Загружает все `<root>/*/*.yaml`."""
    return [load(p) for p in sorted(Path(root).glob("*/*.yaml"))]
