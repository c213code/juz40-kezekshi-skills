"""Фикстуры сценариев v3: загрузка, покрытие исходов, прогон через `run`.

Фикстура — `eval/scenarios/<id сценария>/<имя>.yaml` с ключами `text`, `results`, `expect`
(формат — в `eval/scenarios/README.md`). Исполнитель запросов строится из `results`:
id запроса -> заранее заданные строки. Запроса нет в `results` — исполнитель падает,
`run` превращает это в `fallback: agent`.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kezekshi" / "scripts"))

from conditions import OTHERWISE  # noqa: E402
from run_scenario import MISSING_CONTACT, run  # noqa: E402
from scenario import FALLBACKS, Scenario  # noqa: E402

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
    if not isinstance(expect, dict) or len(expect) != 1:
        _fail(path, "expect: ровно один ключ из outcome, fallback, missing_contact")
    key, value = next(iter(expect.items()))
    if key == "outcome":
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            _fail(path, "expect.outcome: ожидается номер исхода (целое, от 0)")
    elif key == "fallback":
        if value not in FALLBACKS:
            _fail(path, f"expect.fallback: допустимо {sorted(FALLBACKS)}")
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


def _paths(fixtures_root: Path, scenario_id: str) -> list[Path]:
    return sorted((Path(fixtures_root) / scenario_id).glob("*.yaml"))


def covered_outcomes(scenario_id: str, fixtures_root: Path) -> set[int]:
    """Исходы, на которые есть читаемая фикстура с `expect: {outcome: N}`."""
    covered = set()
    for path in _paths(fixtures_root, scenario_id):
        try:
            expect = load_fixture(path).expect
        except FixtureError:
            continue
        if "outcome" in expect:
            covered.add(expect["outcome"])
    return covered


def missing_fixtures(scenarios: list[Scenario], fixtures_root: Path) -> list[str]:
    """Сообщения «<id>: нет фикстуры на исход N» для исходов, кроме `otherwise`."""
    out = []
    for s in scenarios:
        covered = covered_outcomes(s.id, fixtures_root)
        for i, o in enumerate(s.outcomes):
            if o.when != OTHERWISE and i not in covered:
                out.append(f"{s.id}: нет фикстуры на исход {i}")
    return out


def unknown_folders(scenarios: list[Scenario], fixtures_root: Path) -> list[str]:
    """Папки фикстур, имя которых не совпадает ни с одним id сценария."""
    root = Path(fixtures_root)
    if not root.is_dir():
        return []
    known = {s.id for s in scenarios}
    return [f"{p.name}: нет сценария с таким id"
            for p in sorted(root.iterdir()) if p.is_dir() and p.name not in known]


def _executor(results: dict[str, list[dict]]):
    def execute(query: str, params: dict[str, str]) -> list[dict]:
        if query not in results:
            raise KeyError(f"в фикстуре нет results для запроса {query}")
        return results[query]
    return execute


def _mismatch(result, expect: dict) -> str | None:
    if "outcome" in expect:
        if result.outcome != expect["outcome"]:
            return (f"ожидался исход {expect['outcome']}, получен {result.outcome}"
                    f" (fallback={result.fallback}; {result.reason})")
    elif "fallback" in expect:
        if result.fallback != expect["fallback"]:
            return f"ожидался fallback {expect['fallback']}, получен {result.fallback} (исход {result.outcome})"
    elif result.answer != MISSING_CONTACT or result.outcome is not None:
        return f"ожидалась просьба прислать логин, получено: исход {result.outcome}, fallback {result.fallback}"
    return None


def check_fixtures(scenarios: list[Scenario], fixtures_root: Path) -> list[str]:
    """Прогоняет `run` на каждой фикстуре известных сценариев; возвращает расхождения."""
    problems = []
    for s in scenarios:
        for path in _paths(fixtures_root, s.id):
            name = f"{s.id}/{path.name}"
            try:
                fixture = load_fixture(path)
            except FixtureError as e:
                problems.append(str(e))
                continue
            bad = _mismatch(run(s, fixture.text, _executor(fixture.results)), fixture.expect)
            if bad:
                problems.append(f"{name}: {bad}")
    return problems
