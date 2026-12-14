"""Обработка одного задания: сортировка → сценарий или агент → проверка → журнал.

Порядок — дизайн, «Поток одного обращения». Любое исключение превращается в ответ
с флагом `executor_error`: дежурный должен увидеть сбой, а не тишину.
"""
from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import re
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable
from uuid import uuid4

import _paths  # noqa: F401
from case import new_case
from guard import answer_flags, request_flags, risk_for
from inputs import extract
from journal_db import record, same_scenario_last_hour
from model import Answer, FixProposal, Task
from polish import MODEL as POLISH_MODEL
from polish import polish
from db import param_matches
from run_scenario import EXECUTOR_PLACEHOLDERS, MISSING_CONTACT, Executor, Result, filled_values, run
from scenario import Scenario
from triage import MODEL as TRIAGE_MODEL
from triage import triage

if TYPE_CHECKING:
    from agent import AgentResult
    from config import Config

AGENT_MODEL = "claude-sonnet-5-5"
CASE_WHO = "executor"
SUMMARY_CHARS = 120
PASSWORD_LINE = "в обращении пароль: посоветуй сменить"
FOLLOWUP_HINT = "продолжение разбора: куратор дописал в ветке"


@dataclass
class Deps:
    cfg: "Config"
    client: Any  # anthropic.Anthropic
    scenarios: dict[str, Scenario]
    index: str
    execute: Executor
    journal: sqlite3.Connection
    agent: Callable[..., Awaitable["AgentResult"]]
    now: Callable[[], datetime]


@dataclass
class _Run:
    """Что накопилось за обработку: цены по моделям и id запросов для журнала."""
    costs: dict[str, float] = dataclasses.field(default_factory=dict)
    queries: list[str] = dataclasses.field(default_factory=list)
    case_ref: str = ""
    # Файл правки пишется последним, когда журнал и answer.md уже записаны.
    fix_file: tuple[str, dict] | None = None

    def spend(self, model: str, usd: float) -> None:
        self.costs[model] = self.costs.get(model, 0.0) + usd

    @property
    def total(self) -> float:
        return sum(self.costs.values())


# --- папка случая -------------------------------------------------------------

def _case_dir(cfg: "Config", task: Task) -> Path:
    """Продолжение — в папку родительского случая, если она есть; иначе новый случай."""
    if task.case_ref and str(task.case_ref).isdigit():
        folder = Path(cfg.cases_dir) / str(task.case_ref)
        if folder.is_dir():
            return folder
    return new_case(Path(cfg.cases_dir), CASE_WHO)


def _previous_texts(case_dir: Path) -> list[str]:
    path = case_dir / "task.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    texts = data.get("texts")
    return [t for t in texts if isinstance(t, str)] if isinstance(texts, list) else []


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8")


# --- правка -----------------------------------------------------------------

_SENTENCE_END = re.compile(r"[.!?](?:\s|$)")


def _summary(duty: str) -> str:
    """Первая фраза `duty`: до конца предложения («.», «!», «?» перед пробелом или концом),
    не длиннее SUMMARY_CHARS. Точки внутри «v1.2», «16.11» фразу не заканчивают."""
    text = duty.strip()
    m = _SENTENCE_END.search(text)
    if m:
        text = text[:m.start()]
    return text[:SUMMARY_CHARS].strip()


def _write_fix_file(cfg: "Config", fix_id: str, data: dict) -> None:
    """Файл правки для процесса `kezekshi-fixer`: режим 0640, без перезаписи."""
    fixes = Path(cfg.fixes_dir)
    fixes.mkdir(parents=True, exist_ok=True)
    path = fixes / f"{fix_id}.json"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    try:
        os.fchmod(fd, 0o640)  # umask мог срезать права группы
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            fd = -1
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
            f.write("\n")
    finally:
        if fd != -1:
            os.close(fd)


def _fix_proposal(result: Result, case_ref: str, acc: _Run) -> FixProposal | None:
    """`fix` сценария → правка SQL; ключ кеша (задача C7) → сброс кеша."""
    evict_key = getattr(result, "evict_key", None)
    if result.fix_params:
        params = {k: str(v) for k, v in result.fix_params.items() if k != "expected_rows"}
        expected_rows = int(result.fix_params["expected_rows"])
        kind = "sql"
    elif evict_key:
        params, expected_rows, kind = {"key": str(evict_key)}, 0, "evict"
    else:
        return None
    fix_id = str(uuid4())
    acc.fix_file = (fix_id, {
        "scenario_id": result.scenario_id,
        "outcome": result.outcome,
        "params": params,
        "expected_rows": expected_rows,
        "results": result.results,
        "case_ref": case_ref,
    })
    return FixProposal(fix_id=fix_id, scenario_id=result.scenario_id, outcome=result.outcome,
                       params=params, expected_rows=expected_rows, summary=_summary(result.duty),
                       kind=kind)


_INT = re.compile(r"-?\d+")


def _sql_literal(value: str) -> str:
    """Значение для показа в SQL: целое как есть, остальное — строкой в кавычках."""
    return value if _INT.fullmatch(value) else "'" + value.replace("'", "''") + "'"


def manual_fix_text(fix, proposal: FixProposal) -> str:
    """Готовый SQL для ручного выполнения (KEZEKSHI_FIXES=off): шаблон сценария с
    подставленными значениями. Только для показа дежурному: сам код его не выполняет."""
    if proposal.kind == "evict":
        return (f"Сбросить кеш вручную: POST /v1/test/evicting?prefix={proposal.params['key']} — "
                "один вызов, не в цикле.")
    executor = set(EXECUTOR_PLACEHOLDERS.values())
    values = {k: v for k, v in proposal.params.items()}
    out, pos = [], 0
    sql = fix.sql.strip()
    for m in param_matches(sql):
        name = m.group(1)
        value = values.get(name)
        out.append(sql[pos:m.start()])
        if value is None or value in executor:
            out.append(f":{name}")  # подставляет дежурный (например, свой id для waived_by)
        else:
            out.append(_sql_literal(value))
        pos = m.end()
    out.append(sql[pos:])
    left = sorted({k for k, v in values.items() if v in executor})
    note = f" Подставь сам: {', '.join(':' + k for k in left)} (твой user id)." if left else ""
    return (f"Правка вручную (ожидается строк: {proposal.expected_rows}).{note} "
            "Сначала проверь число строк SELECT-ом с тем же WHERE.\n\n" + "".join(out))


# --- пути -----------------------------------------------------------------

async def _scenario_answer(deps: Deps, s: Scenario, text: str, result: Result, case_ref: str,
                     acc: _Run) -> Answer:
    flags: list[str] = []
    chat = result.answer
    template = s.outcomes[result.outcome].answer
    if chat is not None and template is not None:
        inputs = {k: v[0] for k, v in extract(text, s.inputs).items() if v}
        values = filled_values(template, result.results, inputs)
        chat, price, accepted = await asyncio.to_thread(polish, deps.client, chat, values)
        acc.spend(POLISH_MODEL, price)
        if not accepted:
            flags.append("polish_rejected")
    fix = _fix_proposal(result, case_ref, acc)
    duty, manual = result.duty, None
    if fix is not None and not deps.cfg.fixes_enabled:
        # Без процесса правок кнопки «Выполнить» нет: файл правки не пишем,
        # готовый SQL уходит дежурному отдельным сообщением (main.py).
        acc.fix_file = None
        manual = manual_fix_text(s.outcomes[result.outcome].fix, fix)
        duty = f"{duty}\nПравка вручную — SQL отдельным сообщением."
        fix = None
    return Answer(task_id="", case_ref=case_ref, chat=chat, duty=duty,
                  reason=f"{s.title}, исход {result.outcome}", risk=result.risk, flags=flags,
                  path="scenario", scenario_id=s.id, outcome=result.outcome, fix=fix,
                  cost_usd=0.0, session_id=None, manual_fix=manual)


async def _agent_answer(deps: Deps, task: Task, case_dir: Path, text: str, hint: str,
                        resume: str | None, photos: list[Path] | None, acc: _Run,
                        scenario_id: str | None) -> Answer:
    # В photos агенту — пути копий в папке случая (build_prompt выводит их вне <обращение>).
    agent_task = dataclasses.replace(task, text=text, photos=[str(p) for p in photos or []])
    res = await deps.agent(deps.cfg, agent_task, case_dir, hint, resume)
    acc.spend(AGENT_MODEL, float(res.cost_usd or 0.0))
    log = res.tool_log
    acc.queries.extend(name for name, _ in log.calls)
    acc.queries.extend(log.query_ids)
    flags: list[str] = []
    chat, duty = res.chat, res.duty
    if not res.confirmed:
        flags.append("unconfirmed")
    if res.stopped:
        flags.append(f"agent_stopped:{res.stopped}")
        chat = None
        done = list(dict.fromkeys([name for name, _ in log.calls] + list(log.query_ids)))
        if done:
            duty = f"{duty}\nАгент успел: {', '.join(done)}"
    return Answer(task_id=task.id, case_ref=case_dir.name, chat=chat, duty=duty,
                  reason=res.reason, risk=None, flags=flags, path="agent",
                  scenario_id=scenario_id, outcome=None, fix=None, cost_usd=0.0,
                  session_id=res.session_id or None)


# --- проверки и запись --------------------------------------------------------

def _finish(answer: Answer, task: Task, deps: Deps, request_text: str,
            scenario_risk: str | None) -> None:
    if answer.chat is not None:
        answer.flags.extend(answer_flags(answer.chat, request_text))
    req = request_flags(request_text)
    answer.flags.extend(req)
    count = 0
    if answer.scenario_id:
        # с текущим случаем: он ещё не записан в журнал
        # продолжение и повтор того же задания — тот же инцидент, а не новый
        count = same_scenario_last_hour(deps.journal, answer.scenario_id, deps.now(),
                                        exclude=[task.id, task.parent_task_id]) + 1
    answer.risk = risk_for(scenario_risk, req, count)
    if "password" in req:
        answer.duty = f"{answer.duty}\n{PASSWORD_LINE}" if answer.duty else PASSWORD_LINE
    answer.flags = list(dict.fromkeys(answer.flags))


def _answer_md(a: Answer) -> str:
    lines = []
    if a.chat is not None:
        lines += ["**Ответ в чат**", a.chat]
    duty = f"[risk: {a.risk}] {a.duty}" if a.risk else a.duty
    lines.append(f"**Тебе:** {duty}")
    lines.append(f"**Причина:** {a.reason}")
    if a.flags:
        lines.append(f"Флаги: {', '.join(a.flags)}")
    if a.fix is not None:
        lines.append(f"Правка ({a.fix.kind}): {a.fix.fix_id} — {a.fix.summary}")
    if a.manual_fix:
        lines += ["**Правка вручную**", a.manual_fix]
    return "\n".join(lines) + "\n"


# --- вход -------------------------------------------------------------------

async def handle(task: Task, deps: Deps, photos: list[Path] | None = None) -> Answer:
    """Разобрать задание. Фото уже скачаны главным циклом; агенту передаются только пути."""
    started = deps.now()
    acc = _Run()
    acc.case_ref = task.case_ref or ""
    try:
        answer = await _handle(task, deps, photos, acc)
    except asyncio.CancelledError:
        # таймаут главного цикла: случай должен остаться в журнале с уже потраченной ценой
        _journal_failure(task, deps, acc, started, "ошибка исполнителя: превышено время", "executor_timeout")
        raise
    except Exception as e:  # noqa: BLE001 — сбой исполнителя, в т. ч. транспорта Agent SDK
        answer = _journal_failure(task, deps, acc, started, f"ошибка исполнителя: {type(e).__name__}",
                                  "executor_error")
    return answer


def _journal_failure(task: Task, deps: Deps, acc: _Run, started: datetime, duty: str, flag: str) -> Answer:
    """Ответ о сбое и запись в журнал (синхронно, чтобы успеть до отмены)."""
    if acc.fix_file is not None:
        # недописанный файл правки не должен попасть к процессу правок
        Path(deps.cfg.fixes_dir, f"{acc.fix_file[0]}.json").unlink(missing_ok=True)
    answer = Answer(task_id=task.id, case_ref=acc.case_ref, chat=None, duty=duty, reason="",
                    risk=None, flags=[flag], path="agent", scenario_id=None, outcome=None, fix=None,
                    cost_usd=acc.total, session_id=None)
    try:
        record(deps.journal, answer, task, started,
               (deps.now() - started).total_seconds(), acc.queries, acc.costs)
    except Exception:  # noqa: BLE001 — журнал не должен скрыть исходный сбой
        pass
    return answer


def _copy_photos(photos: list[Path] | None, case_dir: Path) -> list[Path]:
    """Копирует скачанные фото в `<случай>/photos/`: агент читает только внутри папки случая."""
    if not photos:
        return []
    dest = case_dir / "photos"
    dest.mkdir(exist_ok=True)
    copied: list[Path] = []
    for p in photos:
        p = Path(p)
        if p.is_file():
            target = dest / p.name
            shutil.copyfile(p, target)
            copied.append(target)
    return copied


async def _handle(task: Task, deps: Deps, photos: list[Path] | None, acc: _Run) -> Answer:
    started = deps.now()
    case_dir = _case_dir(deps.cfg, task)
    photos = _copy_photos(photos, case_dir)
    case_ref = acc.case_ref = case_dir.name
    texts = _previous_texts(case_dir) + [task.text]
    _write_json(case_dir / "task.json", {**dataclasses.asdict(task), "texts": texts})
    scenario_risk: str | None = None
    request_text = "\n".join(texts)

    if task.kind == "followup" and task.session_id:
        answer = await _agent_answer(deps, task, case_dir, task.text, FOLLOWUP_HINT,
                                     task.session_id, photos, acc, None)
    else:
        t = await asyncio.to_thread(triage, deps.client, task.text, deps.index,
                                    set(deps.scenarios))
        acc.spend(TRIAGE_MODEL, t.cost_usd)
        # продолжение — всегда обращение: куратор дописал в ветку разбора
        if not t.is_request and task.kind != "followup":
            answer = Answer(task_id=task.id, case_ref=case_ref, chat=None, duty="не обращение",
                            reason="", risk=None, flags=[], path="skip", scenario_id=None,
                            outcome=None, fix=None, cost_usd=0.0, session_id=None)
            return _close(answer, task, deps, case_dir, started, acc, None, task.text)
        scenario_id = t.scenario_id
        if scenario_id is None and task.kind == "followup":
            # продолжение сценарного случая: сценарий родителя из папки
            scenario_id = _parent_scenario(case_dir)
        s = deps.scenarios.get(scenario_id) if scenario_id else None
        if s is None:
            answer = await _agent_answer(deps, task, case_dir, task.text, "", None, photos, acc,
                                         None)
        else:
            text = "\n".join(texts) if task.kind == "followup" else task.text
            request_text = text
            result = await asyncio.to_thread(run, s, text, deps.execute)
            acc.queries.extend(st.query for st in s.steps if st.alias in result.results)
            _write_json(case_dir / "results.json", result.results)
            _write_json(case_dir / "scenario.json", {"scenario_id": s.id})
            if result.outcome is None and result.fallback is None:
                answer = Answer(task_id=task.id, case_ref=case_ref, chat=MISSING_CONTACT,
                                duty="жди логин от автора", reason=f"{s.title}, {result.reason}",
                                risk=None, flags=[], path="missing_contact", scenario_id=s.id,
                                outcome=None, fix=None, cost_usd=0.0, session_id=None)
            elif result.fallback == "agent":
                answer = await _agent_answer(deps, task, case_dir, text, result.reason, None,
                                             photos, acc, s.id)
                scenario_risk = result.risk
            else:
                answer = await _scenario_answer(deps, s, text, result, case_ref, acc)
                scenario_risk = result.risk

    answer.task_id = task.id
    return _close(answer, task, deps, case_dir, started, acc, scenario_risk, request_text)


def _parent_scenario(case_dir: Path) -> str | None:
    path = case_dir / "scenario.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("scenario_id")
    except (OSError, ValueError, AttributeError):
        return None


def _close(answer: Answer, task: Task, deps: Deps, case_dir: Path, started: datetime,
           acc: _Run, scenario_risk: str | None, request_text: str) -> Answer:
    if answer.path != "skip":
        _finish(answer, task, deps, request_text, scenario_risk)
    answer.cost_usd = acc.total
    record(deps.journal, answer, task, started, (deps.now() - started).total_seconds(),
           acc.queries, acc.costs)
    (case_dir / "answer.md").write_text(_answer_md(answer), encoding="utf-8")
    if acc.fix_file is not None:
        _write_fix_file(deps.cfg, *acc.fix_file)
    return answer
