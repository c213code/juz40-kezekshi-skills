#!/usr/bin/env python3
"""Пары «вопрос → ответ владельца» из экспорта Telegram Desktop (JSON).

Использование:
  python3 tools/tg_export/pairs.py <export.json>... [--owner-id <id>] \
      --since 2026-09-01 --out <файл.jsonl>

Результат содержит чужие персональные данные, поэтому --out внутри
этого или любого другого git-репозитория или worktree (есть `.git` выше по
пути) запрещён (код возврата 2). git для проверки не нужен.
"""
import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

CONFIG_PATH = Path.home() / ".claude" / "tg-inbox" / "config.json"


@dataclass
class Pair:
    chat: str
    question_id: int
    question: str
    question_at: str
    has_photo: bool
    answer: str
    answer_at: str


def message_text(msg: dict) -> str:
    """Текст сообщения; список сущностей Telegram склеивается в строку."""
    text = msg.get("text", "")
    if isinstance(text, str):
        return text
    parts = []
    for part in text:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict):
            parts.append(str(part.get("text", "")))
    return "".join(parts)


def has_photo(msg: dict) -> bool:
    return bool(msg.get("photo")) or msg.get("media_type") == "photo"


def extract_pairs(export: dict, owner_id: str, since: str) -> list[Pair]:
    """Ответы владельца (reply) на сообщения не владельца, обе даты >= since.

    since — строка ISO-даты; ISO-даты экспорта сравниваются как строки.
    """
    chat = export.get("name", "")
    by_id = {m["id"]: m for m in export.get("messages", [])
             if m.get("type") == "message"}
    result = []
    for ans in by_id.values():
        target = ans.get("reply_to_message_id")
        if target is None or ans.get("from_id") != owner_id:
            continue
        question = by_id.get(target)
        if question is None or question.get("from_id") == owner_id:
            continue
        if ans["date"] < since or question["date"] < since:
            continue
        answer_text = message_text(ans).strip()
        if not answer_text:
            continue
        question_text = message_text(question).strip()
        photo = has_photo(question)
        if not question_text and not photo:
            continue  # ни текста, ни фото — пара бесполезна
        result.append(Pair(
            chat=chat,
            question_id=question["id"],
            question=question_text,
            question_at=question["date"],
            has_photo=photo,
            answer=answer_text,
            answer_at=ans["date"],
        ))
    return result


def git_root_of(path: Path) -> Path | None:
    """Ближайшая папка с `.git` (каталог репозитория или файл worktree) у path и выше.

    Без вызова git: проверка не должна открываться, если git не установлен.
    """
    for p in (path, *path.parents):
        if (p / ".git").exists():
            return p
    return None


def repo_root() -> Path | None:
    """Корень git-репозитория (или worktree), в котором лежит этот скрипт."""
    return git_root_of(Path(__file__).resolve().parent)


def is_inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def read_owner_id() -> str:
    """Читает ТОЛЬКО поле owner_id; остальное содержимое конфига не трогаем."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        owner = data["owner_id"]
    except (OSError, ValueError, KeyError):
        raise SystemExit(
            "Не удалось прочитать owner_id из ~/.claude/tg-inbox/config.json; "
            "укажите --owner-id")
    return str(owner)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("exports", nargs="+", help="result.json из Telegram Desktop")
    ap.add_argument("--owner-id", help="число из user<число>; по умолчанию из конфига")
    ap.add_argument("--since", required=True, help="дата ISO, например 2026-09-01")
    ap.add_argument("--out", required=True, help="файл .jsonl вне репозитория")
    args = ap.parse_args(argv)

    out = Path(args.out).expanduser().resolve()
    root = repo_root()
    inside = root if root is not None and is_inside(out, root) else git_root_of(out.parent)
    if inside is not None:
        print(f"Отказ: --out внутри git-репозитория ({inside}); в файле чужие "
              "персональные данные. Укажите путь вне любого репозитория.",
              file=sys.stderr)
        return 2

    owner = args.owner_id or read_owner_id()
    owner_id = owner if owner.startswith("user") else f"user{owner}"

    rows = []
    for number, path in enumerate(args.exports, 1):
        with open(Path(path).expanduser(), encoding="utf-8") as f:
            export = json.load(f)
        found = extract_pairs(export, owner_id, args.since)
        print(f"экспорт №{number}: {len(found)} пар, "
              f"с фото: {sum(p.has_photo for p in found)}", file=sys.stderr)
        rows.extend(found)

    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for p in rows:
            f.write(json.dumps(asdict(p), ensure_ascii=False) + "\n")
    print(f"Всего пар: {len(rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
