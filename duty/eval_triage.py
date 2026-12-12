"""Проверка сортировки на фикстурах: `python duty/eval_triage.py <fixtures_root> [scenarios_root]`.

Каждая фикстура `<fixtures_root>/<id>/*.yaml` должна дать scenario_id == <id>.
Ходит в настоящий API (нужен ANTHROPIC_API_KEY). Порог приёмки — 90%.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from fixture_format import load_fixture  # noqa: E402
from scenario import load_all  # noqa: E402
from triage import build_index, triage  # noqa: E402

THRESHOLD = 0.90
DEFAULT_SCENARIOS = Path(__file__).resolve().parent.parent / "kezekshi" / "references" / "scenarios"


def evaluate(client, fixtures_root: Path, scenarios_root: Path):
    scenarios = load_all(scenarios_root)
    index, ids = build_index(scenarios), {s.id for s in scenarios}
    total = hits = 0
    spent = 0.0
    misses = []
    for path in sorted(Path(fixtures_root).glob("*/*.yaml")):
        expected = path.parent.name
        total += 1
        try:
            result = triage(client, load_fixture(path).text, index, ids)
        except Exception as e:  # сеть, формат фикстуры: считаем промахом и идём дальше
            misses.append((f"{expected}/{path.name}", f"error: {type(e).__name__}: {e}"))
            continue
        spent += result.cost_usd
        if result.is_request and result.scenario_id == expected:
            hits += 1
        else:
            misses.append((f"{expected}/{path.name}", result.scenario_id))
    return total, hits, spent, misses


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    import anthropic

    scenarios_root = Path(argv[2]) if len(argv) == 3 else DEFAULT_SCENARIOS
    total, hits, spent, misses = evaluate(anthropic.Anthropic(), Path(argv[1]), scenarios_root)
    if not total:
        print("Фикстур не найдено")
        return 2
    accuracy = hits / total
    print(f"Точность: {hits}/{total} = {accuracy:.1%}, расход ${spent:.4f}")
    for name, got in misses:
        print(f"  промах: {name} -> {got}")
    return 0 if accuracy >= THRESHOLD else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
