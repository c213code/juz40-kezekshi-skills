"""Формат фикстур сценариев v3 (`eval/scenarios/<id>/<имя>.yaml`) и его проверка.

Живёт рядом с check_playbooks.py, чтобы структуру фикстур проверял и он, и eval-тесты.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from scenario import FALLBACKS

KEYS = {"text", "results", "expect"}


class FixtureError(Exception):
    """Фикстура не прошла проверку формата."""


@dataclass
class Fixture:
    path: Path
    text: str
    results: dict[str, list[dict]]
    expect: dict


def _fail(path: Path, msg: str):
    raise FixtureError(f"{path.parent.name}/{path.name}: {msg}")


def _check_expect(path: Path, expect) -> dict:
    if not isinstance(expect, dict):
        _fail(path, "expect: ожидается словарь")
    reason = expect.get("reason")
    main = {k: v for k, v in expect.items() if k != "reason"}
    if len(main) != 1:
        _fail(path, "expect: ровно один ключ из outcome, fallback, missing_contact")
    if "reason" in expect and "fallback" not in main:
        _fail(path, "expect.reason: допустим только вместе с fallback")
    key, value = next(iter(main.items()))
    if key == "outcome":
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            _fail(path, "expect.outcome: ожидается номер исхода (целое, от 0)")
    elif key == "fallback":
        if value not in FALLBACKS:
            _fail(path, f"expect.fallback: допустимо {sorted(FALLBACKS)}")
        if reason is not None and (not isinstance(reason, str) or not reason):
            _fail(path, "expect.reason: ожидается непустая строка")
    elif key == "missing_contact":
        if value is not True:
            _fail(path, "expect.missing_contact: допустимо только true")
    else:
        _fail(path, f"expect.{key}: неизвестный ключ (outcome, fallback, missing_contact)")
    return expect


def load_fixture(path: Path) -> Fixture:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        _fail(path, f"не YAML: {e}")
    if not isinstance(raw, dict):
        _fail(path, "ожидается словарь")
    for key in raw:
        if key not in KEYS:
            _fail(path, f"{key}: неизвестный ключ")
    for key in sorted(KEYS):
        if key not in raw:
            _fail(path, f"{key}: обязательное поле отсутствует")
    if not isinstance(raw["text"], str):
        _fail(path, "text: ожидается строка")
    results = raw["results"]
    if not isinstance(results, dict) or not all(
        isinstance(rows, list) and all(isinstance(r, dict) for r in rows) for rows in results.values()
    ):
        _fail(path, "results: ожидается словарь «id запроса -> список строк-словарей»")
    return Fixture(path, raw["text"], results, _check_expect(path, raw["expect"]))
