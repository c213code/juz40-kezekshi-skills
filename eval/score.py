#!/usr/bin/env python3
"""Считает длину и воду в ответах прогона.

    python3 eval/score.py eval/results/<файл>.md

Файл результатов: блоки «### E01» … с ответом скилла как есть. Из блока берётся текст
для чата (первый блок кода после «Ответ в чат»). Верность причины оценивает человек
или проверяющий агент; этот скрипт мерит только форму.
"""
import re
import sys
from pathlib import Path

MAX_SENTENCES = 2
MAX_CHARS = 250
# Слова, которые почти всегда означают воду: приветствие, «мы проверили», перебор вариантов («егер»).
FILLER = ["тексердік", "тексеріп көрдік", "мы проверили", "проверили", "қайырлы кеш", "сәлеметсіз бе", "егер"]
_SENTENCE_END = re.compile(r"[.!?…]+(?=\s|$)")


def chat_reply(block: str) -> str:
    match = re.search(r"(?:Ответ в чат|Чатқа жауап)[^\n]*\n+\s*```[^\n]*\n(.*?)```", block, re.S)
    if match:
        return match.group(1).strip()
    match = re.search(r"(?:Ответ в чат|Чатқа жауап)\**:?\s*«?(.+?)»?\s*$", block, re.M)
    return match.group(1).strip() if match else ""


def score(case_id: str, block: str) -> dict:
    reply = chat_reply(block)
    sentences = len([s for s in _SENTENCE_END.split(reply) if s.strip()])
    lowered = reply.lower()
    filler = [word for word in FILLER if word in lowered]
    ok = bool(reply) and sentences <= MAX_SENTENCES and len(reply) <= MAX_CHARS and not filler
    return {"id": case_id, "chars": len(reply), "sentences": sentences, "filler": filler, "ok": ok}


def main(argv) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    text = Path(argv[1]).read_text(encoding="utf-8")
    blocks = re.split(r"(?m)^### (E\d+)\s*$", text)
    rows = [score(blocks[i], blocks[i + 1]) for i in range(1, len(blocks), 2)]
    print("| случай | символов | предложений | вода | форма ок |")
    print("|---|---|---|---|---|")
    for row in rows:
        print(f"| {row['id']} | {row['chars']} | {row['sentences']} | {', '.join(row['filler']) or '—'} | {'да' if row['ok'] else 'нет'} |")
    if rows:
        good = sum(r["ok"] for r in rows)
        avg = sum(r["chars"] for r in rows) / len(rows)
        print(f"\nИтого: форма в норме у {good} из {len(rows)}, средняя длина ответа {avg:.0f} символов")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
