"""Цикл исполнителя на VM: `python duty/main.py --env /etc/kezekshi/executor.env`.

Четыре независимых asyncio-задачи: отметка «жив» (раз в 60 с), отметки дежурного из Support
(раз в минуту → журнал и `final.txt`), планировщик отчётов (вечерний отчёт 18:00 по Алматы, сводка
по понедельникам 09:00, сигналы расхода раз в 10 мин, уборка раз в сутки) и забор заданий по одному. Блокирующие вызовы
(HTTP, SQLite не в счёт) уходят в потоки; журнал открыт одним соединением и используется
только из потока цикла.

Папки на диске:
- фото задания (до 3) качаются во временную `cases_dir/.photos-<id>` до `handle` и
  удаляются после; pipeline копирует их в `<случай>/photos/` (внутри разрешённых папок агента);
- `case_index.jsonl` рядом с журналом: строки `{"taskId", "caseRef"}`, чтобы отметка
  дежурного нашла папку случая и после перезапуска (папка = cases_dir/<caseRef>);
- `feedback_cursor.txt` рядом с журналом: курсор `after` для `/api/duty/feedback`;
- `reports_state.json` рядом с журналом: ключи уже отправленных отчётов и сигналов (день/месяц),
  чтобы перезапуск ничего не слал повторно.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import shutil
import signal
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
import reports  # noqa: E402
from journal_db import open_journal, set_action  # noqa: E402
from model import Answer, Task  # noqa: E402
from pipeline import Deps  # noqa: E402
from pipeline import handle as pipeline_handle  # noqa: E402
from support import SupportClient, SupportError  # noqa: E402

log = logging.getLogger("kezekshi.executor")

MAX_PHOTOS = 3
ANSWER_ATTEMPTS = 3
FEEDBACK_PAGES_PER_TICK = 10
HANDLE_TIMEOUT = 600.0
EVENING_HOUR = 18
WEEKLY_HOUR = 9  # понедельник
COST_CHECK_EVERY = timedelta(minutes=10)

Handle = Callable[..., Awaitable[Answer]]


def _cursor_path(deps: Deps) -> Path:
    return Path(deps.cfg.journal_path).with_name("feedback_cursor.txt")


def _index_path(deps: Deps) -> Path:
    return Path(deps.cfg.journal_path).with_name("case_index.jsonl")


def _load_index(deps: Deps) -> dict[str, str]:
    index: dict[str, str] = {}
    try:
        lines = _index_path(deps).read_text(encoding="utf-8").splitlines()
    except OSError:
        return index
    for line in lines:
        try:
            d = json.loads(line)
            index[d["taskId"]] = d["caseRef"]
        except (ValueError, KeyError, TypeError):
            continue
    return index


def _remember_case(deps: Deps, index: dict[str, str], task_id: str, case_ref: str) -> None:
    if not case_ref or index.get(task_id) == case_ref:
        return
    index[task_id] = case_ref
    at = deps.now().isoformat()
    with _index_path(deps).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"taskId": task_id, "caseRef": case_ref, "at": at}, ensure_ascii=False) + "\n")


def _prune_index(deps: Deps, now: datetime, days: int = 30) -> int:
    """Убирает из case_index.jsonl строки старше `days` (по полю `at`; у старых строк без `at` —
    если папки случая уже нет). Переписывает файл атомарно. Возвращает число убранных строк."""
    path = _index_path(deps)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    cutoff = now - timedelta(days=days)
    keep: list[str] = []
    for line in lines:
        try:
            d = json.loads(line)
            at = d.get("at")
            if at:
                when = datetime.fromisoformat(at)
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                if when < cutoff:
                    continue
            elif not (Path(deps.cfg.cases_dir) / str(d["caseRef"])).is_dir():
                continue
        except (ValueError, KeyError, TypeError, AttributeError):
            continue  # битая строка
        keep.append(line)
    dropped = len(lines) - len(keep)
    if dropped:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text("".join(k + "\n" for k in keep), encoding="utf-8")
        os.replace(tmp, path)
    return dropped


async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    """Пауза, которую прерывает остановка."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def _heartbeat(support: SupportClient, stop: asyncio.Event, every: float) -> None:
    while not stop.is_set():
        try:
            await asyncio.to_thread(support.heartbeat)
        except Exception as e:  # noqa: BLE001 — отметка не должна ронять процесс
            log.warning("heartbeat: %s", e)
        await _sleep(stop, every)


def _apply_feedback(deps: Deps, index: dict[str, str], items: list[dict]) -> None:
    """Ошибка одной отметки логируется и пропускается: курсор не должен застревать на ней."""
    for it in items:
        try:
            tid, action = it.get("taskId"), it.get("action")
            try:
                set_action(deps.journal, tid, action)  # идемпотентно: дубль на границе страницы не страшен
            except (KeyError, ValueError):
                log.warning("отметка для неизвестного задания или действия: %s %s", tid, action)
                continue
            final, ref = it.get("finalText"), index.get(tid)
            if final and ref:
                folder = Path(deps.cfg.cases_dir) / ref
                if folder.is_dir():
                    (folder / "final.txt").write_text(final, encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            log.warning("отметка пропущена (%s): %s", type(e).__name__, e)


async def _feedback(deps: Deps, support: SupportClient, index: dict[str, str],
                    stop: asyncio.Event, every: float) -> None:
    path = _cursor_path(deps)
    try:
        cursor: str | None = path.read_text(encoding="utf-8").strip() or None
    except OSError:
        cursor = None
    while not stop.is_set():
        try:
            for _ in range(FEEDBACK_PAGES_PER_TICK):
                items, nxt = await asyncio.to_thread(support.feedback, cursor)
                _apply_feedback(deps, index, items)  # журнал — только из потока цикла
                if nxt and nxt != cursor:
                    cursor = nxt
                    tmp = path.with_name(path.name + ".tmp")  # атомарно: обрыв не оставит половину файла
                    tmp.write_text(cursor + "\n", encoding="utf-8")
                    os.replace(tmp, path)
                if not items:
                    break
        except Exception as e:  # noqa: BLE001
            log.warning("feedback: %s", e)
        await _sleep(stop, every)


def _state_path(deps: Deps) -> Path:
    return Path(deps.cfg.journal_path).with_name("reports_state.json")


def _load_sent(path: Path) -> set[str]:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return set()


KEY_KEEP_DAYS = 60
_KEY_DATE = re.compile(r"(\d{4})-(\d{2})(?:-(\d{2}))?$")


def _prune_sent(sent: set[str], today: date) -> None:
    """Выбрасывает ключи старше 60 дней (дата или месяц — в конце ключа)."""
    limit = today - timedelta(days=KEY_KEEP_DAYS)
    for key in list(sent):
        m = _KEY_DATE.search(key)
        if not m:
            continue
        try:
            when = date(int(m[1]), int(m[2]), int(m[3] or 1))
        except ValueError:
            continue
        if when < limit:
            sent.discard(key)


def _save_sent(path: Path, sent: set[str]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(sorted(sent), ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


NOTIFY_MAX = 3900  # предел Telegram 4096, с запасом на оформление в Support


def _clip(text: str, limit: int = NOTIFY_MAX) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


async def scheduler_tick(deps: Deps, support: SupportClient, now: datetime, sent: set[str],
                         last_cost_check: datetime | None) -> datetime | None:
    """Один проход планировщика; `now` — параметр (aware). Ключ попадает в `sent` и на диск
    только после успешной отправки, иначе следующий проход попробует снова.
    Возвращает время последней проверки расхода."""
    local = now.astimezone(reports.ALMATY)
    today = local.date().isoformat()
    path = _state_path(deps)
    _prune_sent(sent, local.date())

    async def send(to: str, text: str, *keys: str) -> None:
        await asyncio.to_thread(support.notify, to, _clip(text))
        sent.update(keys)
        _save_sent(path, sent)

    async def step(name: str, coro_fn) -> None:
        try:
            await coro_fn()
        except Exception as e:  # noqa: BLE001 — один сбой не мешает остальным шагам
            log.warning("планировщик, %s: %s", name, e)

    async def evening() -> None:
        key = f"evening:{today}"
        if local.hour < EVENING_HOUR or key in sent:
            return
        if reports.count_day(deps.journal, local.date()) == 0:
            sent.add(key)  # пустой день: отчёт не шлём
            _save_sent(path, sent)
            return
        await send("duty", reports.evening_report(deps.journal, local.date()), key)

    async def weekly() -> None:
        key = f"weekly:{today}"
        if local.weekday() != 0 or local.hour < WEEKLY_HOUR or key in sent:
            return
        await send("owner", reports.weekly_summary(deps.journal, now), key)

    async def cleanup() -> None:
        key = f"cleanup:{today}"
        if key in sent:
            return
        n = await asyncio.to_thread(reports.cleanup, Path(deps.cfg.cases_dir), Path(deps.cfg.fixes_dir), now,
                                    agent_home=Path(deps.cfg.agent_home))
        n_index = _prune_index(deps, now)  # в потоке цикла: пишет в тот же файл, что _remember_case
        log.info("уборка: удалено %d, строк индекса случаев %d", n, n_index)
        sent.add(key)
        _save_sent(path, sent)

    async def costs() -> None:
        nonlocal last_cost_check
        if last_cost_check is not None and now - last_cost_check < COST_CHECK_EVERY:
            return
        last_cost_check = now
        trial = set(sent)
        alerts = reports.cost_alerts(deps.journal, now, deps.cfg.day_alert_usd, deps.cfg.month_alert_usd, trial)
        if alerts:  # ключи сигналов закрепляются только после отправки
            await send("owner", "\n".join(alerts), *(trial - sent))

    for name, fn in (("вечерний отчёт", evening), ("недельная сводка", weekly),
                     ("расход", costs), ("уборка", cleanup)):
        await step(name, fn)
    return last_cost_check


async def _scheduler(deps: Deps, support: SupportClient, stop: asyncio.Event, every: float) -> None:
    sent = _load_sent(_state_path(deps))
    last_cost: datetime | None = None
    while not stop.is_set():
        try:
            last_cost = await scheduler_tick(deps, support, deps.now(), sent, last_cost)
        except Exception as e:  # noqa: BLE001
            log.warning("планировщик: %s", e)
        await _sleep(stop, every)


async def _download_photos(support: SupportClient, task: Task, cases_dir: Path) -> tuple[list[Path], Path | None]:
    """До 3 фото во временную папку; сбой одного фото не мешает заданию."""
    if not task.photos:
        return [], None
    tmp = Path(cases_dir) / f".photos-{task.id}"
    tmp.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for i, file_id in enumerate(task.photos[:MAX_PHOTOS], 1):
        try:
            paths.append(await asyncio.to_thread(support.photo, file_id, tmp / f"photo{i}.jpg"))
        except Exception as e:  # noqa: BLE001
            log.warning("фото %s задания %s не скачано: %s", file_id, task.id, e)
    return paths, tmp


def _timeout_answer(task: Task, index: dict[str, str] | None = None) -> Answer:
    # path="agent", а не "skip": Support превращает skip в SKIPPED без карточки,
    # и дежурный не увидел бы, что обращение осталось без разбора.
    case_ref = task.case_ref or (index or {}).get(task.parent_task_id or "", "") or ""
    return Answer(task_id=task.id, case_ref=str(case_ref), chat=None,
                  duty="Агент не уложился во время обработки, разбери сам", reason="", risk=None,
                  flags=["executor_timeout"], path="agent", scenario_id=None, outcome=None, fix=None,
                  cost_usd=0.0, session_id=None)


async def _process(deps: Deps, support: SupportClient, index: dict[str, str], task: Task,
                   handle: Handle, backoff_start: float, stop: asyncio.Event,
                   handle_timeout: float = HANDLE_TIMEOUT) -> None:
    photos, tmp = await _download_photos(support, task, Path(deps.cfg.cases_dir))
    try:
        try:
            answer = await asyncio.wait_for(handle(task, deps, photos), timeout=handle_timeout)
        except asyncio.TimeoutError:
            log.error("задание %s: обработка дольше %.0f с", task.id, handle_timeout)
            answer = _timeout_answer(task, index)
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
    _remember_case(deps, index, task.id, answer.case_ref)
    delay = backoff_start
    for attempt in range(1, ANSWER_ATTEMPTS + 1):
        try:
            await asyncio.to_thread(support.answer, answer)
            await _send_manual_fix(support, task, answer)
            return
        except Exception as e:  # noqa: BLE001
            status = e.status if isinstance(e, SupportError) else None
            if status == 409:  # Support уже принял ответ на это задание
                return
            log.warning("ответ по заданию %s не принят (%d/%d): %s", task.id, attempt, ANSWER_ATTEMPTS, e)
            if status is not None and 400 <= status < 500:
                break  # повтор не поможет
            if attempt < ANSWER_ATTEMPTS:
                await _sleep(stop, delay)
                delay *= 2
    log.error("ответ по заданию %s потерян", task.id)
    try:
        await asyncio.to_thread(support.notify, "duty", f"Агент не смог отправить разбор: {task.message_link}")
    except Exception as e:  # noqa: BLE001
        log.warning("уведомление о потерянном ответе не ушло: %s", e)


NOTIFY_MAX = 4000  # лимит /api/duty/notify


def manual_fix_message(task: Task, answer: Answer) -> str:
    """Сообщение дежурному с готовым SQL. Не обрезается: длиннее лимита — только ссылка на случай."""
    head = f"🛠 Правка вручную · {answer.case_ref} · {task.chat_title or 'чат'}\n{task.message_link}\n\n"
    text = head + (answer.manual_fix or "")
    if len(text) <= NOTIFY_MAX:
        return text
    return head + ("SQL длиннее сообщения Telegram: он в answer.md случая на VM. "
                   "Обрезанный SQL не присылаю, чтобы его не выполнили по частям.")


async def _send_manual_fix(support: SupportClient, task: Task, answer: Answer) -> None:
    if not answer.manual_fix:
        return
    try:
        await asyncio.to_thread(support.notify, "duty", manual_fix_message(task, answer))
    except Exception as e:  # noqa: BLE001 — карточка уже у дежурного, SQL есть в answer.md
        log.warning("SQL правки по заданию %s не ушёл: %s", task.id, e)


async def loop(deps: Deps, support: SupportClient, stop: asyncio.Event, *, handle: Handle = pipeline_handle,
               idle: float = 5.0, heartbeat_every: float = 60.0, feedback_every: float = 60.0, schedule_every: float = 30.0,
               backoff_start: float = 1.0, backoff_max: float = 60.0,
               handle_timeout: float = HANDLE_TIMEOUT) -> None:
    """Главный цикл. Параметры времени переопределяются в тестах."""
    index = _load_index(deps)
    side = [asyncio.create_task(_heartbeat(support, stop, heartbeat_every)),
            asyncio.create_task(_feedback(deps, support, index, stop, feedback_every)),
            asyncio.create_task(_scheduler(deps, support, stop, schedule_every))]
    delay = backoff_start
    try:
        while not stop.is_set():
            try:
                task = await asyncio.to_thread(support.claim)
                if task is None:
                    delay = backoff_start
                    await _sleep(stop, idle)
                    continue
                await _process(deps, support, index, task, handle, backoff_start, stop, handle_timeout)
                delay = backoff_start
            except Exception as e:  # noqa: BLE001 — сеть и Support не роняют процесс
                log.warning("цикл: %s (пауза %.0f с)", e, delay)
                await _sleep(stop, delay)
                delay = min(delay * 2, backoff_max)
    finally:
        stop.set()
        await asyncio.gather(*side, return_exceptions=True)


def build_deps(cfg: Any) -> Deps:
    """Собирает зависимости из настроек (только на VM: нужны anthropic и psycopg)."""
    from datetime import datetime, timezone

    import anthropic

    from agent import run_agent
    from agent_tools import _psycopg_connect
    from db import make_executor
    from scenario import load_all
    from triage import build_index

    scenarios = load_all(Path(cfg.repo_root) / "kezekshi" / "references" / "scenarios")
    queries = Path(cfg.repo_root) / "kezekshi" / "references" / "queries"
    return Deps(cfg=cfg, client=anthropic.Anthropic(api_key=cfg.anthropic_api_key),
                scenarios={s.id: s for s in scenarios}, index=build_index(scenarios),
                execute=make_executor(_psycopg_connect(cfg.ro_dsn), queries),
                journal=open_journal(Path(cfg.journal_path)), agent=run_agent,
                now=lambda: datetime.now(timezone.utc))


async def _amain(env_path: Path) -> None:
    import httpx

    from config import Config

    cfg = Config.from_file(env_path)
    deps = build_deps(cfg)
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    with httpx.Client(timeout=30.0) as http:
        await loop(deps, SupportClient(cfg.support_url, cfg.support_token, http), stop)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Исполнитель дежурного Кезекші")
    ap.add_argument("--env", required=True, type=Path, help="файл настроек, режим 0600")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(_amain(args.env))


if __name__ == "__main__":
    main()
