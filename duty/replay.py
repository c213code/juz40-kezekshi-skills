"""Прогон исполнителя без Telegram (приёмка части A).

    python duty/replay.py fixtures --env /etc/kezekshi/executor.env
    python duty/replay.py cases --env /etc/kezekshi/executor.env --source ~/.claude/tg-inbox/inbox

`fixtures` — каждая фикстура `eval/scenarios/<сценарий>/<имя>.yaml` через `pipeline.handle` с
исполнителем из её `results`; агент — заглушка, в API не ходит. Настоящие вызовы — только
сортировка (Haiku) и выравнивание (Sonnet). `cases` — тексты `eval/cases/E*.md` на живой реплике;
сырые ответы — в `eval/results/runs/<дата>-vm/` (папка в .gitignore: в ответах личные данные),
сводка `summary.md` рядом — в формате `eval/results/*.md` (текст для чата в блоке кода), её
считает `eval/score.py`. Она лежит в `runs/` и не коммитится: в ней личные данные. Запись прогона
`eval/results/<дата>-vm.md` владелец пишет вручную, без личных данных.

Журнал, папки случаев и файлы правок прогона — во временной папке: настоящий журнал и очередь
процесса правок прогон не трогает.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
import yaml  # noqa: E402
from fixture_format import Fixture, FixtureError, load_fixture  # noqa: E402
from model import Answer, Task  # noqa: E402
from pipeline import Deps, _answer_md  # noqa: E402
from scenario import Scenario  # noqa: E402
from pipeline import handle as pipeline_handle  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
DEFAULT_INBOX = Path.home() / ".claude" / "tg-inbox" / "inbox"


@dataclass
class Mismatch:
    fixture: str  # «<сценарий>/<файл>.yaml»
    expected: str
    got: str


def _task(task_id: str, text: str) -> Task:
    return Task(id=task_id, text=text, chat_title="replay", message_link="", photos=[],
                parent_task_id=None, case_ref=None, session_id=None, kind="chat")


def _describe(a: Answer) -> str:
    if a.path == "scenario":
        return f"сценарий {a.scenario_id}, исход {a.outcome}"
    if a.path == "agent":
        return f"агент (сценарий {a.scenario_id})" if a.scenario_id else "агент без сценария"
    if a.path == "missing_contact":
        return f"просьба прислать логин (сценарий {a.scenario_id})"
    return f"путь {a.path}"


def _check(folder: str, fx: Fixture, a: Answer, scenario: Scenario | None) -> str | None:
    """Описание ожидания, если ответ ему не соответствует; иначе None."""
    expect = fx.expect
    if "outcome" in expect:
        n = expect["outcome"]
        want = f"сценарий {folder}, исход {n}"
        outcomes = scenario.outcomes if scenario else []
        if 0 <= n < len(outcomes) and outcomes[n].fallback == "agent":
            # исход «отдать агенту»: засчитываем, если конвейер дошёл до агента внутри сценария
            ok = a.path == "agent" and a.scenario_id == folder
        else:
            ok = a.path == "scenario" and a.scenario_id == folder and a.outcome == n
    elif "fallback" in expect:
        # исход «агент»: конвейер дошёл до агента-заглушки уже внутри этого сценария
        want = f"агент (сценарий {folder})"
        ok = a.path == "agent" and a.scenario_id == folder
    else:
        want = f"просьба прислать логин (сценарий {folder})"
        ok = a.path == "missing_contact" and a.scenario_id == folder
    return None if ok else want


def replay_fixtures(fixtures_root: Path, make_deps: Callable[[Fixture], Deps]) -> list[Mismatch]:
    """Каждая фикстура — через `handle`; ожидание: сортировка дала id папки, исход = `expect`."""
    out: list[Mismatch] = []
    root = Path(fixtures_root)
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        for path in sorted(folder.glob("*.yaml")):
            name = f"{folder.name}/{path.name}"
            try:
                fx = load_fixture(path)
            except FixtureError as e:
                out.append(Mismatch(name, "читаемая фикстура", str(e)))
                continue
            deps = make_deps(fx)
            answer = asyncio.run(pipeline_handle(_task(f"replay-{folder.name}-{path.stem}", fx.text),
                                                 deps))
            want = _check(folder.name, fx, answer, deps.scenarios.get(folder.name))
            if want:
                flags = f" [{', '.join(answer.flags)}]" if "executor_error" in answer.flags else ""
                out.append(Mismatch(name, want, _describe(answer) + flags))
    return out


# --- кейсы eval/cases ---------------------------------------------------------

def _front_matter(path: Path) -> dict:
    parts = path.read_text(encoding="utf-8").split("---", 2)
    data = yaml.safe_load(parts[1]) if len(parts) >= 3 else None
    return data if isinstance(data, dict) else {}


def _fenced(a: Answer, md: str) -> str:
    """Текст для чата — в блоке кода, чтобы `eval/score.py` взял его целиком, как в старых прогонах."""
    if a.chat is None:
        return md
    return md.replace(f"**Ответ в чат**\n{a.chat}", f"**Ответ в чат**\n\n```\n{a.chat}\n```", 1)


def replay_cases(cases: list[Path], source: Path, deps: Deps, out_dir: Path | None = None) -> Path:
    """Тексты кейсов через живую реплику. Возвращает путь к `summary.md`."""
    return _run_cases(cases, source, deps, out_dir)[0]


def _run_cases(cases: list[Path], source: Path, deps: Deps,
               out_dir: Path | None) -> tuple[Path, int, int]:
    """Возвращает (summary, пропущено, всего).

    `source` — папка, где лежат `<source кейса>/task.md` (на Mac владельца это
    `~/.claude/tg-inbox/inbox`, на VM её переносит владелец). Фото кейсов не передаются.
    """
    if out_dir is None:
        out_dir = REPO / "eval" / "results" / "runs" / f"{deps.now().date().isoformat()}-vm"
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    blocks: list[str] = []
    skipped = total = 0
    for case in sorted(Path(c) for c in cases):
        total += 1
        meta = _front_matter(case)
        case_id = str(meta.get("id") or case.stem)
        task_file = Path(source) / str(meta.get("source", "")) / "task.md"
        if not meta.get("source") or not task_file.is_file():
            skipped += 1
            blocks.append(f"### {case_id}\n\nнет task.md в папке `{meta.get('source')}`: кейс пропущен\n")
            continue
        answer = asyncio.run(pipeline_handle(
            _task(f"replay-{case_id}", task_file.read_text(encoding="utf-8")), deps))
        md = _fenced(answer, _answer_md(answer))
        ref = f"сценарий {answer.scenario_id}" if answer.scenario_id else "без сценария"
        footer = (f"{ref}, путь {answer.path}; плейбук кейса {meta.get('playbook')}; "
                  f"расход ${answer.cost_usd:.3f}\n")
        (out_dir / f"{case_id}.md").write_text(md + "\n" + footer, encoding="utf-8")
        blocks.append(f"### {case_id}\n\n{md}\n{footer}")
    summary = out_dir / "summary.md"
    summary.write_text(f"# Прогон кейсов на VM, {out_dir.name}\n\n" + "\n".join(blocks),
                       encoding="utf-8")
    return summary, skipped, total


# --- запуск -------------------------------------------------------------------

class _NoApiAgent:
    """Агент-заглушка режима fixtures: API не вызывает, ответ — пустой разбор."""

    def __init__(self) -> None:
        self.calls = 0

    async def __call__(self, cfg, task, case_dir, hint, resume):
        from agent import AgentResult
        self.calls += 1
        return AgentResult(chat=None, duty="заглушка прогона", reason=hint, confirmed=False,
                           cost_usd=0.0, session_id="", stopped=None)


def _isolated(cfg, tmp: Path):
    return dataclasses.replace(cfg, cases_dir=tmp / "cases", fixes_dir=tmp / "fixes",
                               journal_path=tmp / "journal.sqlite")


def _fixture_deps_factory(cfg, tmp: Path) -> Callable[[Fixture], Deps]:
    import anthropic
    from datetime import datetime, timezone

    from journal_db import open_journal
    from scenario import load_all
    from triage import build_index

    scenarios = load_all(Path(cfg.repo_root) / "kezekshi" / "references" / "scenarios")
    index = build_index(scenarios)
    by_id = {s.id: s for s in scenarios}
    client = anthropic.Anthropic(api_key=cfg.anthropic_api_key)
    journal = open_journal(Path(cfg.journal_path))
    agent = _NoApiAgent()

    def make(fx: Fixture) -> Deps:
        def execute(query: str, params: dict) -> list[dict]:
            if query not in fx.results:
                raise KeyError(f"в фикстуре нет results для запроса {query}")
            return fx.results[query]
        return Deps(cfg=cfg, client=client, scenarios=by_id, index=index, execute=execute,
                    journal=journal, agent=agent, now=lambda: datetime.now(timezone.utc))
    return make


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Прогон исполнителя без Telegram")
    sub = ap.add_subparsers(dest="mode", required=True)
    for name in ("fixtures", "cases"):
        p = sub.add_parser(name)
        p.add_argument("--env", required=True, type=Path, help="executor.env, режим 0600")
    sub.choices["fixtures"].add_argument("--root", type=Path, default=REPO / "eval" / "scenarios")
    sub.choices["cases"].add_argument("--source", type=Path, default=DEFAULT_INBOX,
                                      help="папка пересылки с <source>/task.md")
    sub.choices["cases"].add_argument("--cases", type=Path, default=REPO / "eval" / "cases")
    args = ap.parse_args(argv)

    from config import Config

    cfg = Config.from_file(args.env)
    with tempfile.TemporaryDirectory(prefix="kezekshi-replay-") as tmp_name:
        tmp = Path(tmp_name)
        cfg = _isolated(cfg, tmp)
        cfg.cases_dir.mkdir()
        if args.mode == "fixtures":
            bad = replay_fixtures(args.root, _fixture_deps_factory(cfg, tmp))
            for m in bad:
                print(f"{m.fixture}: ожидалось «{m.expected}», получено «{m.got}»")
            print(f"расхождений: {len(bad)}")
            return 1 if bad else 0
        from main import build_deps
        deps = build_deps(cfg)
        summary, skipped, total = _run_cases(sorted(args.cases.glob("E*.md")), args.source,
                                             deps, None)
        print(f"сводка: {summary}; пропущено кейсов: {skipped} из {total}")
        return 1 if total == 0 or skipped == total else 0


if __name__ == "__main__":
    sys.exit(main())
