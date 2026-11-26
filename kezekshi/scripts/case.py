#!/usr/bin/env python3
"""Папка случая: общее место для разбора, скрипта правки и баг-репорта.

    case.py new --who <имя>    завести случай, напечатать путь
    case.py path <N>           напечатать путь случая N

Папки лежат в $KEZEKSHI_CASES_DIR (по умолчанию ~/.kezekshi/cases).
По номеру случая разбор, начатый в боте, продолжается в приложении Claude.
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path


def default_base() -> Path:
    return Path(os.environ.get("KEZEKSHI_CASES_DIR") or Path.home() / ".kezekshi" / "cases")


def new_case(base: Path, who: str) -> Path:
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    number = max((int(p.name) for p in base.iterdir() if p.name.isdigit()), default=0) + 1
    while True:
        folder = base / str(number)
        try:
            os.mkdir(folder)  # занимает номер атомарно: второй сеанс получит FileExistsError
            os.chmod(folder, 0o2775)  # случай открывает один дежурный, дописывает другой
            break
        except FileExistsError:
            number += 1
    meta = {"n": number, "who": who, "created": datetime.now().isoformat(timespec="seconds")}
    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False) + "\n", encoding="utf-8")
    return folder


def case_path(base: Path, n: int) -> Path:
    folder = Path(base) / str(int(n))
    if not folder.is_dir():
        raise FileNotFoundError(f"случая {n} нет в {base}")
    return folder


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Папка случая kezekshi")
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new")
    new.add_argument("--who", required=True)
    path = sub.add_parser("path")
    path.add_argument("n", type=int)
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            print(new_case(default_base(), args.who))
        else:
            print(case_path(default_base(), args.n))
    except FileNotFoundError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
