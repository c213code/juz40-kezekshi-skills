"""Покрытие обращений сценариями по меткам labels.jsonl.

Метка — {"chat": str, "question_id": int, "scenario": str | null}.
"not-a-request" (благодарности, организационное) в знаменатель не входит;
null — настоящее обращение без сценария, в знаменатель входит.

Запуск:
  python3 tools/tg_export/coverage.py <labels.jsonl> --top N
  python3 tools/tg_export/coverage.py <labels.jsonl> --scenarios <папка сценариев>
"""
import argparse
import collections
import json
import sys
from pathlib import Path

NOT_REQUEST = "not-a-request"
TOTAL = "всего"


def _share(covered: int, total: int) -> float:
    # Доля в процентах с округлением до 0,1; пустой знаменатель — 0
    return round(100.0 * covered / total, 1) if total else 0.0


def coverage(labels: list[dict], scenarios: set[str]) -> dict[str, float]:
    """Доля обращений, попавших в сценарии, по каждому чату и «всего»."""
    total = collections.Counter()
    covered = collections.Counter()
    chats = []
    for row in labels:
        chat = row["chat"]
        if chat not in total:
            chats.append(chat)
            total[chat] = 0
        if row.get("scenario") == NOT_REQUEST:
            continue
        total[chat] += 1
        if row.get("scenario") in scenarios:
            covered[chat] += 1
    res = {chat: _share(covered[chat], total[chat]) for chat in chats}
    res[TOTAL] = _share(sum(covered.values()), sum(total.values()))
    return res


def top_scenarios(labels: list[dict], n: int) -> list[str]:
    """N самых частых сценариев; при равной частоте — по алфавиту."""
    freq = collections.Counter(
        row["scenario"] for row in labels
        if row.get("scenario") and row["scenario"] != NOT_REQUEST)
    return [sid for sid, _ in sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:n]]


def scenario_ids(folder: Path) -> set[str]:
    """Идентификаторы сценариев: имена файлов <папка>/<area>/<id>.yaml."""
    return {p.stem for p in Path(folder).glob("*/*.yaml")}


def read_labels(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("labels", type=Path, help="labels.jsonl")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--top", type=int, metavar="N", help="N самых частых сценариев из меток")
    mode.add_argument("--scenarios", type=Path, metavar="ПАПКА", help="папка сценариев <area>/<id>.yaml")
    args = ap.parse_args(argv)

    labels = read_labels(args.labels)
    if args.top is not None:
        ids = top_scenarios(labels, args.top)
    else:
        ids = sorted(scenario_ids(args.scenarios))
    print("сценарии: " + ", ".join(ids))
    res = coverage(labels, set(ids))
    for chat, share in res.items():
        print(f"{chat}: {share}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
