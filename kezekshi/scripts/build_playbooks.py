#!/usr/bin/env python3
"""Режет заметку с кейсами дежурства на плейбуки скилла kezekshi.

    build_playbooks.py <duty-cases.md> <kezekshi/references/playbooks>
    build_playbooks.py --index-only <kezekshi/references/playbooks>
    build_playbooks.py --force <duty-cases.md> <...>   перезаписать и файлы с ручными правками
    build_playbooks.py --scenarios <kezekshi/references>   пересобрать scenarios/INDEX.md (нужен PyYAML)

Текст случаев переносится без изменений: скрипт только раскладывает его по
файлам, добавляет шапку и строит оглавление. Только стандартная библиотека.
"""
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

SECTIONS = {
    1: "commerce-credit",
    2: "commerce-payments",
    3: "groups-access",
    4: "accounts",
    5: "lessons-progress",
    6: "methodist-unt",
    7: "parents-misc",
    8: "surveys",
    9: "streak-rating",
}
FIELDS = ["Признак", "Причина", "Как проверить", "Решение", "Ответ в чат"]

_SECTION_RE = re.compile(r"^## (\d+)\. ")
_CASE_RE = re.compile(r"^### (\d+)\.(\d+) (.*)$")
_SEEN_RE = re.compile(r"\s*\(встречал\w*\s+(\d+)\s+раз[^)]*\)\s*$")
_INDEX_HEAD = "| id | название | встречалось | признаки |\n|---|---|---|---|\n"


@dataclass
class Case:
    id: str
    section: str
    title: str
    seen: int
    body: str
    missing: list = field(default_factory=list)


@dataclass
class Parsed:
    cases: list
    section_pitfalls: dict
    section_intro: dict
    rules: str
    pitfalls: str
    glossary: str
    skipped: list


def has_field(text: str, name: str) -> bool:
    return any(line.lstrip().startswith(f"- **{name}") for line in text.splitlines())


def _join(lines) -> str:
    return "\n".join(lines).strip("\n") + "\n" if any(s.strip() for s in lines) else ""


def parse(text: str) -> Parsed:
    cases, raw_cases = [], []
    section_pitfalls, section_intro, general, glossary, rules, skipped = {}, {}, [], [], [], []
    section = None
    sink = None
    whole_section = False  # «Общие ловушки» и словарь идут до следующего «## »
    in_fence = False

    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            if sink is not None:
                sink.append(line)
            continue
        if not in_fence and line.startswith("## "):
            m = _SECTION_RE.match(line)
            section = SECTIONS.get(int(m.group(1)), f"section-{m.group(1)}") if m else None
            whole_section = False
            # текст до первого случая раздела (общие таблицы и запросы) идёт во вводную часть
            sink = section_intro.setdefault(section, []) if section else None
            if line.startswith("## Действующие правила"):
                sink, whole_section = rules, True
            elif line.startswith("## Общие ловушки"):
                sink, whole_section = general, True
            elif line.startswith("## Словарь сокращений"):
                sink, whole_section = glossary, True
            continue
        if not in_fence and line.startswith("### ") and not whole_section:
            m = _CASE_RE.match(line)
            if m and section:
                heading = m.group(3).strip()
                seen = _SEEN_RE.search(heading)
                body = []
                raw_cases.append((
                    f"{int(m.group(1))}-{int(m.group(2)):02d}",
                    section,
                    _SEEN_RE.sub("", heading).strip(),
                    int(seen.group(1)) if seen else 1,
                    body,
                ))
                sink = body
            elif line.startswith("### Ловушки раздела") and section:
                sink = section_pitfalls.setdefault(section, [])
            else:
                skipped.append(line)
                sink = None
            continue
        if sink is not None:
            sink.append(line)

    for case_id, sec, title, seen, body in raw_cases:
        text_body = _join(body)
        missing = [name for name in FIELDS if not has_field(text_body, name)]
        cases.append(Case(case_id, sec, title, seen, text_body, missing))
    return Parsed(
        cases,
        {sec: _join(lines) for sec, lines in section_pitfalls.items()},
        {sec: _join(lines) for sec, lines in section_intro.items()},
        _join(rules),
        _join(general),
        _join(glossary),
        skipped,
    )


def parse_cases(text: str) -> list:
    return parse(text).cases


def render(case: Case) -> str:
    return (
        "---\n"
        f"id: {case.id}\n"
        f"section: {case.section}\n"
        f"title: {json.dumps(case.title, ensure_ascii=False)}\n"
        f"seen: {case.seen}\n"
        "---\n"
        f"# {case.title}\n\n"
        f"{case.body}"
    )


def read_front_matter(text: str) -> dict:
    """Шапка между первыми двумя строками «---». Пустой словарь, если её нет."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    meta = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return meta
        key, sep, value = line.partition(":")
        if sep:
            value = value.strip()
            if value[:1] in ('"', "[", "{"):
                try:
                    value = json.loads(value)
                except ValueError:
                    pass
            meta[key.strip()] = value
    return {}


def first_signs(text: str, limit: int = 2) -> list:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not line.lstrip().startswith("- **Признак"):
            continue
        signs = []
        inline = line.split("**", 2)[-1].lstrip(": ").strip()
        if inline:
            signs.append(inline)
        for nxt in lines[i + 1:]:
            if nxt.startswith("- **") or nxt.startswith("#"):
                break
            if nxt.lstrip().startswith("- "):
                signs.append(nxt.lstrip()[2:].strip())
        return signs[:limit]
    return []


def write_index(out: Path) -> None:
    parts = [
        "# Оглавление плейбуков\n\n"
        "Файл плейбука: `<раздел>/<id>.md`. Ловушки раздела: `<раздел>/_pitfalls.md`.\n"
        "Строится скриптом `scripts/build_playbooks.py --index-only`, руками не править.\n"
        "Пометка «v2»: плейбук с таблицей исходов и готовыми ответами, по нему идти строго.\n"
    ]
    names = list(SECTIONS.values())
    extra = sorted(p.name for p in out.iterdir() if p.is_dir() and p.name not in names)
    for section in names + extra:
        rows = []
        folder = out / section
        if not folder.is_dir():
            continue
        for path in folder.glob("*.md"):
            if path.name.startswith("_"):
                continue
            text = path.read_text(encoding="utf-8")
            meta = read_front_matter(text)
            seen = int(meta["seen"]) if str(meta.get("seen", "")).isdigit() else 1
            signs_list = meta.get("signs") if isinstance(meta.get("signs"), list) else first_signs(text)
            signs = " / ".join(signs_list[:3]).replace("|", "\\|")
            title = str(meta.get("title", path.stem)).replace("|", "\\|")
            if str(meta.get("format")) == "2":
                title += " · v2"

            rows.append((-seen, path.stem, f"| {path.stem} | {title} | {seen} | {signs} |\n"))
        if rows:
            parts.append(f"\n## {section}\n\n{_INDEX_HEAD}" + "".join(r[2] for r in sorted(rows)))
    (out / "INDEX.md").write_text("".join(parts), encoding="utf-8")


SCENARIO_INDEX_HEAD = "| id | название | признаки |\n|---|---|---|\n"


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def scenario_row(s) -> str:
    """Строка оглавления сценария: `| <id> | <title> | <signs через «; »> |`."""
    return f"| {s.id} | {_cell(s.title)} | {'; '.join(_cell(x) for x in s.signs)} |"


def scenario_index_text(scenarios) -> str:
    parts = [
        "# Оглавление сценариев\n\n"
        "Файл сценария: `<область>/<id>.yaml`.\n"
        "Строится скриптом `scripts/build_playbooks.py --scenarios <references>`, руками не править.\n"
    ]
    for area in sorted({s.area for s in scenarios}):
        rows = sorted((s for s in scenarios if s.area == area), key=lambda s: s.id)
        parts.append(f"\n## {area}\n\n{SCENARIO_INDEX_HEAD}" + "".join(scenario_row(s) + "\n" for s in rows))
    return "".join(parts)


def write_scenario_index(root: Path) -> None:
    """Пишет `<root>/scenarios/INDEX.md` по всем сценариям `<root>/scenarios/*/*.yaml`."""
    from scenario import load_all  # PyYAML нужен только здесь

    folder = Path(root) / "scenarios"
    (folder / "INDEX.md").write_text(scenario_index_text(load_all(folder)), encoding="utf-8")


def _build(source: Path, out: Path, force: bool):
    """Пишет дерево. Существующие файлы не трогает, если нет force: в них ручные правки."""
    parsed = parse(Path(source).read_text(encoding="utf-8"))
    out = Path(out)
    kept = []

    def write(path: Path, text: str) -> None:
        if path.exists() and not force:
            kept.append(path)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    for case in parsed.cases:
        write(out / case.section / f"{case.id}.md", render(case))
    for section, text in parsed.section_pitfalls.items():
        if text:
            write(out / section / "_pitfalls.md", f"# Ловушки раздела {section}\n\n{text}")
    for section, text in parsed.section_intro.items():
        if text:
            write(out / section / "_intro.md", f"# Общее для раздела {section}\n\n{text}")
    if parsed.pitfalls:
        write(out.parent / "pitfalls.md", f"# Общие ловушки\n\n{parsed.pitfalls}")
    if parsed.glossary:
        write(out.parent / "glossary.md", f"# Словарь сокращений из чатов\n\n{parsed.glossary}")
    if parsed.rules:
        write(out.parent / "duty-rules.md", f"# Действующие правила дежурства\n\n{parsed.rules}")
    out.mkdir(parents=True, exist_ok=True)
    write_index(out)
    return parsed, kept


def build(source: Path, out: Path, force: bool = False) -> list:
    return _build(source, out, force)[0].cases


def main(argv) -> int:
    args = [a for a in argv[1:] if a != "--force"]
    force = "--force" in argv
    if len(args) == 2 and args[0] == "--scenarios":
        write_scenario_index(Path(args[1]))
        print("scenario index rebuilt")
        return 0
    if len(args) == 2 and args[0] == "--index-only":
        write_index(Path(args[1]))
        print("index rebuilt")
        return 0
    if len(args) != 2:
        print(__doc__)
        return 2
    parsed, kept = _build(Path(args[0]), Path(args[1]), force)
    print(f"{len(parsed.cases)} cases")
    if kept:
        print(f"  {len(kept)} существующих файлов не тронуты (в них могут быть ручные правки); перезаписать: --force")
    for case in parsed.cases:
        if case.missing:
            print(f"  {case.id}: нет поля {', '.join(case.missing)}")
    for line in parsed.skipped:
        print(f"  пропущен заголовок: {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
