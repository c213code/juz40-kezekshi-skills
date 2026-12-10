"""Фикстуры сценариев v3: загрузка, покрытие исходов, прогон через `run`.

Готовый ответ (после подстановки значений фикстуры) проверяется теми же правилами,
что и шаблон: не больше двух предложений и 250 символов, без воды.

Фикстура — `eval/scenarios/<id сценария>/<имя>.yaml` с ключами `text`, `results`, `expect`
(формат — в `eval/scenarios/README.md`, разбор — `kezekshi/scripts/fixture_format.py`). Исполнитель запросов строится из `results`:
id запроса -> заранее заданные строки. Запроса нет в `results` — исполнитель падает,
`run` превращает это в `fallback: agent`.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kezekshi" / "scripts"))

from check_playbooks import _answer_problems  # noqa: E402
from conditions import OTHERWISE  # noqa: E402
from run_scenario import MISSING_CONTACT, run  # noqa: E402
from fixture_format import Fixture, FixtureError, load_fixture  # noqa: E402,F401
from scenario import Scenario  # noqa: E402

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
        if expect.get("reason") and expect["reason"] not in result.reason:
            return f"причина fallback не содержит {expect['reason']!r}: {result.reason!r}"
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
            result = run(s, fixture.text, _executor(fixture.results))
            bad = _mismatch(result, fixture.expect)
            if bad:
                problems.append(f"{name}: {bad}")
            if result.answer and result.answer != MISSING_CONTACT:
                # шаблон проверяет check_playbooks; здесь — готовый текст на значениях фикстуры
                for issue in _answer_problems(result.answer):
                    problems.append(f"{name}: ответ после подстановки: {issue}")
    return problems
