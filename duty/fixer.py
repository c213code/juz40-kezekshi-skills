"""Процесс правок `kezekshi-fixer`: `python duty/fixer.py --env /etc/kezekshi/fixer.env`.

Работает под своим Unix-пользователем `kezekshi-fix` из своей копии репозитория навыков. Только у
него пароль роли записи `kezekshi_fix` (основная база) и токен платформы. Забирает из Support
задания по одному (`POST /api/duty/fixes/claim`):

- `review` — SQL-ревью правки: C1 разбор шаблона (`fix_sql`) → C2 план на основной базе в
  `BEGIN READ ONLY` и первичный ключ у каждой таблицы (`fix_plan`, `fix_exec.primary_key`) →
  C3 предпроверка на реплике (`fix_precheck`) → C4 второе мнение Opus (`fix_opinion`).
  Первый отказ останавливает цепочку; «warn» второго мнения уходит в `warnings`.
- `execute` — подставить `executor.user_id` (платформенный id нажавшего дежурного) → C1 ещё раз →
  C3 ещё раз → лимит «не больше 20 правок за последний час» → C5 выполнение с резервными копиями
  и проверкой `fix.verify` на основной базе (только чтение).
- `rollback` — откат по резервным копиям (`fix_exec.rollback_fix`), не позже 24 ч.

Сброс кеша (`kind = "evict"`): ревью — ключ (`evict_problems`) и кеш из сценария; выполнение —
ровно один вызов `evict()` в счёт того же лимита; откатить сброс нельзя.

SQL и таблицы берутся только из сценария своей копии репозитория (по `scenario_id`/`outcome` из
файла правки `<fixes_dir>/<fix_id>.json`, группа `kezekshi-fix` его только читает). Из файла
берутся лишь значения параметров, число строк и результаты шагов. Любой исход, в том числе
сбой, уходит в Support отказом или результатом: молча задание не пропадает.

Параллельно: отметка «жив» раз в 60 с и уборка копий старше 30 дней раз в сутки.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import re
import signal
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from check_playbooks import read_write_tables  # noqa: E402
from config import ConfigError, _required, load_env_file  # noqa: E402,F401
from evict import evict_problems  # noqa: E402
from fix_exec import BACKUP_TABLE, ROLLBACK_PREFIX, ExecResult  # noqa: E402
from fix_plan import plan_problems  # noqa: E402
from fix_precheck import QUERIES_ROOT, precheck  # noqa: E402
from fix_sql import FixSqlError, param_kind, split_fix, stmt_problems  # noqa: E402
from run_scenario import EXECUTOR_PLACEHOLDERS  # noqa: E402
from scenario import Scenario, load  # noqa: E402
from support import FixJob, SupportClient  # noqa: E402

log = logging.getLogger("kezekshi.fixer")

RATE_LIMIT = 20
RATE_WINDOW = timedelta(hours=1)
POST_ATTEMPTS = 3
# Заглушка на время ревью: EXPLAIN и разбор требуют валидный uuid, настоящий id появится при «Выполнить».
REVIEW_USER_ID = "00000000-0000-0000-0000-000000000000"
NO_PLATFORM_USER = "у дежурного нет платформенного id (uuid) — /duty add"
_FIX_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_SCENARIO_ID = re.compile(r"[a-z0-9-]+")


@dataclass(frozen=True)
class FixerConfig:
    support_url: str
    support_token: str = field(repr=False)
    rw_dsn: str = field(repr=False)
    ro_dsn: str = field(repr=False)
    anthropic_api_key: str = field(repr=False)
    platform_url: str
    platform_token: str = field(repr=False)
    repo_root: Path
    fixes_dir: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "FixerConfig":
        return cls(
            support_url=_required(env, "SUPPORT_URL"),
            support_token=_required(env, "SUPPORT_FIXER_TOKEN"),
            rw_dsn=_required(env, "RW_DSN"),
            ro_dsn=_required(env, "RO_DSN"),
            anthropic_api_key=_required(env, "ANTHROPIC_API_KEY"),
            platform_url=_required(env, "PLATFORM_URL"),
            platform_token=_required(env, "PLATFORM_ADMIN_TOKEN"),
            repo_root=Path(_required(env, "KEZEKSHI_REPO")),
            fixes_dir=Path(_required(env, "KEZEKSHI_FIXES_DIR")),
        )

    @classmethod
    def from_file(cls, path: Path) -> "FixerConfig":
        """Читает файл сам, не через окружение процесса."""
        return cls.from_env(load_env_file(path))


class Refusal(Exception):
    """Правку (или откат) выполнять нельзя; причина уходит дежурному."""


def _db_error(e: Exception) -> str:
    # Текст ошибки базы не берём: в нём бывают значения строк (персональные данные).
    return getattr(e, "sqlstate", None) or type(e).__name__


# --- база -----------------------------------------------------------------

class PgDb:
    """Основная база ролью `kezekshi_fix`: на каждый вызов своё соединение в autocommit."""

    def __init__(self, connect: Callable[[], Any], queries_root: Path):
        from db import make_executor
        self._connect = connect
        self._verify = make_executor(connect, queries_root)  # BEGIN READ ONLY … ROLLBACK

    @contextmanager
    def _conn(self):
        conn = self._connect()
        try:
            conn.autocommit = True
            yield conn
        finally:
            conn.close()

    def explain(self, stmt, params):
        from fix_plan import explain
        with self._conn() as conn:
            return explain(conn, stmt, params)

    def primary_key(self, table: str) -> list[str]:
        from fix_exec import primary_key
        with self._conn() as conn:
            return primary_key(conn, table)

    def recent_fix_ids(self, since: datetime) -> list[str]:
        """Правки (не откаты) с резервными копиями после `since`."""
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT DISTINCT fix_id FROM {BACKUP_TABLE} WHERE created_at >= %s AND fix_id NOT LIKE %s",
                        (since, ROLLBACK_PREFIX + "%"))
            return [r[0] for r in cur.fetchall()]

    def execute(self, fix_id, stmts, params, expected, verify) -> ExecResult:
        from fix_exec import execute_fix
        with self._conn() as conn:
            return execute_fix(conn, fix_id, stmts, params, expected, verify)

    def verify(self, query_id: str, params: dict) -> list[dict]:
        return self._verify(query_id, params)

    def rollback(self, fix_id: str, now: datetime) -> ExecResult:
        from fix_exec import rollback_fix
        with self._conn() as conn:
            return rollback_fix(conn, fix_id, now)

    def cleanup(self) -> int:
        """Резервные копии храним 30 дней."""
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute(f"DELETE FROM {BACKUP_TABLE} WHERE created_at < now() - interval '30 days'")
            return cur.rowcount


# --- одно задание -----------------------------------------------------------

def repo_scenario_loader(repo_root: Path) -> Callable[[str], Scenario]:
    """Сценарий по id из своей копии репозитория; читается заново на каждое задание (копия обновляется)."""
    root = Path(repo_root) / "kezekshi" / "references" / "scenarios"

    def load_scenario(scenario_id: str) -> Scenario:
        if not isinstance(scenario_id, str) or not _SCENARIO_ID.fullmatch(scenario_id):
            raise Refusal(f"недопустимый id сценария {scenario_id!r}")
        paths = sorted(root.glob(f"*/{scenario_id}.yaml"))
        if len(paths) != 1:
            raise Refusal(f"сценария {scenario_id} нет в репозитории процесса правок")
        return load(paths[0])
    return load_scenario


class Fixer:
    """Обработка заданий. Все вызовы синхронные: цикл зовёт `handle` в потоке."""

    def __init__(self, *, fixes_dir: Path, load_scenario: Callable[[str], Scenario],
                 write_tables: Callable[[], set], db: Any, ro_execute: Callable, opinion: Callable,
                 evict: Callable[[str], int], support: Any, now: Callable[[], datetime],
                 queries_root: Path = QUERIES_ROOT, sleep: Callable[[float], None] = time.sleep):
        self.fixes_dir = Path(fixes_dir)
        self.load_scenario = load_scenario
        self.write_tables = write_tables
        self.db = db
        self.ro_execute = ro_execute
        self.opinion = opinion
        self.evict = evict
        self.support = support
        self.now = now
        self.queries_root = Path(queries_root)
        self.sleep = sleep
        self._local: list[tuple[datetime, str]] = []  # свои правки и сбросы кеша (сбросов в копиях нет)

    # --- вход ---

    def handle(self, job: FixJob) -> None:
        """Одно задание; итог всегда уходит в Support."""
        try:
            if job.job == "review":
                self._review(job)
            elif job.job == "execute":
                self._execute(job)
            elif job.job == "rollback":
                self._rollback(job)
            else:
                self._result(job, ExecResult(False, 0, f"неизвестное задание {job.job!r}"))
        except Exception as e:  # noqa: BLE001 — сбой не должен оставить задание без ответа
            log.exception("правка %s (%s): сбой", job.id, job.job)
            name = type(e).__name__
            if job.job == "review":
                self._post(self.support.post_review, job.id, False, 0, [], f"сбой проверки ({name})")
            else:
                self._post(self.support.post_result, job.id, False, 0, "",
                           f"сбой процесса правок ({name}): проверь вручную, выполнилось ли действие", job.job)

    def _post(self, fn: Callable, *args) -> None:
        for attempt in range(POST_ATTEMPTS):
            try:
                fn(*args)
                return
            except Exception as e:  # noqa: BLE001
                log.warning("Support не принял итог правки (попытка %d): %s", attempt + 1, e)
                if attempt + 1 < POST_ATTEMPTS:
                    self.sleep(2 ** attempt)
        log.error("итог правки %s не доставлен в Support", args[0] if args else "?")

    def _review_out(self, job: FixJob, ok: bool, rows: int, warnings: list[str], refusal: str | None) -> None:
        self._post(self.support.post_review, job.id, ok, rows, warnings, refusal)

    def _result(self, job: FixJob, res: ExecResult, verify_text: str = "") -> None:
        self._post(self.support.post_result, job.id, res.ok, res.rows, verify_text, res.reason, job.job)

    # --- общее ---

    def _load(self, job: FixJob) -> tuple[dict, Scenario, Any]:
        """Файл правки, сценарий и его исход. SQL берётся только из сценария."""
        if not isinstance(job.id, str) or not _FIX_ID.fullmatch(job.id):
            raise Refusal("недопустимый id правки")
        path = self.fixes_dir / f"{job.id}.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise Refusal(f"файл правки не читается ({type(e).__name__})") from None
        if not isinstance(data, dict) or not isinstance(data.get("params"), dict):
            raise Refusal("файл правки не того вида")
        s = self.load_scenario(data.get("scenario_id"))
        outcome = data.get("outcome")
        if not isinstance(outcome, int) or isinstance(outcome, bool) or not 0 <= outcome < len(s.outcomes):
            raise Refusal(f"у сценария {s.id} нет исхода {outcome!r}")
        expected = data.get("expected_rows")
        if not isinstance(expected, int) or isinstance(expected, bool):
            raise Refusal("в файле правки нет числа строк")
        if job.expected_rows is not None and job.expected_rows != expected:
            raise Refusal(f"число строк в Support ({job.expected_rows}) не совпадает с файлом правки ({expected})")
        return data, s, s.outcomes[outcome]

    def _params(self, fix: Any, raw: dict, user_id: str) -> dict[str, str]:
        """Значения из файла; заглушка `<executor.user_id>` → `user_id`, и только там, где её ставит сценарий."""
        executor_keys = {k for k, ref in fix.params.items() if ref in EXECUTOR_PLACEHOLDERS}
        placeholders = set(EXECUTOR_PLACEHOLDERS.values())
        params: dict[str, str] = {}
        for key, value in raw.items():
            value = str(value)
            if key in executor_keys:
                if value != EXECUTOR_PLACEHOLDERS[fix.params[key]]:
                    raise Refusal(f"параметр {key}: id исполнителя подставляет только процесс правок")
                value = user_id
            elif value in placeholders:
                raise Refusal(f"параметр {key}: заглушка исполнителя там, где её нет в сценарии")
            params[key] = value
        return params

    def _c1(self, fix: Any, params: dict[str, str]) -> list:
        try:
            stmts = split_fix(fix.sql)
        except FixSqlError as e:
            raise Refusal(str(e)) from None
        tables = set(fix.tables) & set(self.write_tables())
        problems = stmt_problems(stmts, tables, params)
        if problems:
            raise Refusal("; ".join(problems))
        return stmts

    def _c3(self, s: Scenario, outcome: int, data: dict, params: dict[str, str]):
        pc = precheck(s, outcome, dict(data, params=params), self.ro_execute, queries_root=self.queries_root)
        if not pc.ok:
            raise Refusal(pc.reason)
        return pc

    def _limit(self, job: FixJob) -> None:
        """Не больше RATE_LIMIT правок за час: копии в базе плюс свои действия (сбросы кеша копий не оставляют)."""
        now = self.now()
        since = now - RATE_WINDOW
        self._local = [(t, i) for t, i in self._local if t >= since]
        ids = set(self.db.recent_fix_ids(since)) | {i for _, i in self._local}
        if len(ids) >= RATE_LIMIT:
            try:
                self.support.notify("owner", f"Процесс правок: за последний час уже {len(ids)} правок, "
                                             f"правка {job.id} отклонена (лимит {RATE_LIMIT} в час)")
            except Exception as e:  # noqa: BLE001 — отказ дежурному важнее сигнала
                log.warning("сигнал владельцу о лимите не ушёл: %s", e)
            raise Refusal(f"лимит {RATE_LIMIT} правок в час исчерпан, владелец получил сигнал")

    def _evict_key(self, data: dict, outcome: Any) -> str:
        if not outcome.evict:
            raise Refusal("у исхода сценария нет сброса кеша")
        key = data["params"].get("key")
        problems = evict_problems(key)
        if problems:
            raise Refusal("; ".join(problems))
        want = outcome.evict.partition("::")[0]
        got = key.partition("::")[0]
        if got != want:
            raise Refusal(f"кеш ключа {got} не совпадает с кешем сценария {want}")
        return key

    # --- задания ---

    def _review(self, job: FixJob) -> None:
        try:
            rows, warnings = self._review_checks(job)
        except Refusal as e:
            self._review_out(job, False, 0, [], str(e))
            return
        self._review_out(job, True, rows, warnings, None)

    def _review_checks(self, job: FixJob) -> tuple[int, list[str]]:
        data, s, outcome = self._load(job)
        if job.kind == "evict":
            self._evict_key(data, outcome)
            return 0, []
        fix = outcome.fix
        if fix is None:
            raise Refusal("у исхода сценария нет раздела fix")
        params = self._params(fix, data["params"], REVIEW_USER_ID)
        stmts = self._c1(fix, params)                                     # C1
        plans = []
        for st in stmts:                                                  # C2
            if not self.db.primary_key(st.table):
                raise Refusal(f"у таблицы {st.table} нет первичного ключа: копию строк не снять")
            try:
                info = self.db.explain(st, params)
            except Exception as e:  # noqa: BLE001
                raise Refusal(f"EXPLAIN не выполнился ({_db_error(e)})") from None
            problems = plan_problems(info)
            if problems:
                raise Refusal("; ".join(problems))
            plans.append(info)
        pc = self._c3(s, data["outcome"], data, data["params"])           # C3
        op = self.opinion(s, data["outcome"], stmts, data["params"], plans, data.get("results") or {})  # C4
        if op.verdict == "stop":
            raise Refusal("второе мнение: " + "; ".join(op.reasons))
        return pc.expected, list(op.reasons) if op.verdict == "warn" else []

    def _execute(self, job: FixJob) -> None:
        try:
            data, s, outcome = self._load(job)
            if job.kind == "evict":
                key = self._evict_key(data, outcome)
                self._limit(job)
                self._run_evict(job, key)
                return
            user = job.platform_user_id
            if not isinstance(user, str) or param_kind(user) != "uuid":
                raise Refusal(NO_PLATFORM_USER)
            fix = outcome.fix
            if fix is None:
                raise Refusal("у исхода сценария нет раздела fix")
            params = self._params(fix, data["params"], user)
            stmts = self._c1(fix, params)                                 # C1 ещё раз
            self._c3(s, data["outcome"], data, params)                    # C3 ещё раз
            self._limit(job)
        except Refusal as e:
            self._result(job, ExecResult(False, 0, str(e)))
            return
        self._local.append((self.now(), job.id))
        res = self.db.execute(job.id, stmts, params, data["expected_rows"],
                              lambda: self.db.verify(fix.verify, params))
        if not res.ok:
            self._result(job, res)
        elif res.reason:  # правка применена, проверка не выполнилась
            self._result(job, res, "проверка не выполнилась")
        else:
            # Только число строк: значения проверки (персональные данные) в Telegram не идут.
            self._result(job, res, f"проверка: {len(res.verify)} строк")

    def _run_evict(self, job: FixJob, key: str) -> None:
        self._local.append((self.now(), job.id))  # запрос мог дойти до Redis даже при ошибке
        try:
            status = self.evict(key)
        except Exception as e:  # noqa: BLE001 — без повтора: второй вызов = второй Redis KEYS
            self._result(job, ExecResult(False, 0, f"запрос к платформе не прошёл ({type(e).__name__}), "
                                                   "повторять только вручную"))
            return
        if 200 <= status < 300:
            self._result(job, ExecResult(True, 0, ""), "кеш сброшен")
        else:
            self._result(job, ExecResult(False, 0, f"платформа ответила HTTP {status}"))

    def _rollback(self, job: FixJob) -> None:
        if job.kind == "evict":
            self._result(job, ExecResult(False, 0, "сброс кеша не откатывается"))
            return
        if not isinstance(job.id, str) or not _FIX_ID.fullmatch(job.id):
            self._result(job, ExecResult(False, 0, "недопустимый id правки"))
            return
        res = self.db.rollback(job.id, self.now())
        self._result(job, ExecResult(res.ok, res.rows, res.reason))


# --- цикл -------------------------------------------------------------------

async def _sleep(stop: asyncio.Event, seconds: float) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def _every(stop: asyncio.Event, seconds: float, name: str, fn: Callable[[], Any]) -> None:
    """Сначала выполнить, потом ждать: первая отметка и уборка — сразу при запуске."""
    while True:
        try:
            await asyncio.to_thread(fn)
        except Exception as e:  # noqa: BLE001 — побочная задача не роняет процесс
            log.warning("%s: %s", name, e)
        await _sleep(stop, seconds)
        if stop.is_set():
            return


def build_fixer(cfg: FixerConfig, support: SupportClient, platform_http: Any) -> Fixer:
    """Зависимости из настроек (только на VM: нужны anthropic и psycopg)."""
    from functools import partial

    import anthropic

    from agent_tools import _psycopg_connect
    from db import make_executor
    from evict import evict
    from fix_opinion import second_opinion

    repo = Path(cfg.repo_root)
    queries = repo / "kezekshi" / "references" / "queries"
    scenarios = repo / "kezekshi" / "references" / "scenarios"
    client = anthropic.Anthropic(api_key=cfg.anthropic_api_key)
    return Fixer(
        fixes_dir=cfg.fixes_dir, load_scenario=repo_scenario_loader(repo),
        write_tables=lambda: read_write_tables(scenarios / "write-tables.txt"),
        db=PgDb(_psycopg_connect(cfg.rw_dsn), queries),
        ro_execute=make_executor(_psycopg_connect(cfg.ro_dsn), queries),
        opinion=partial(second_opinion, client),
        evict=lambda key: evict(platform_http, cfg.platform_url, cfg.platform_token, key),
        support=support, now=lambda: datetime.now(timezone.utc), queries_root=queries)


async def fixer_loop(cfg: FixerConfig | None, support: Any, stop: asyncio.Event, *, fixer: Fixer | None = None,
                     idle: float = 5.0, heartbeat_every: float = 60.0, cleanup_every: float = 86400.0,
                     backoff_start: float = 1.0, backoff_max: float = 60.0) -> None:
    """Один поток заданий, по одному. `fixer` передают тесты; без него собирается из `cfg` (`build_fixer`)."""
    platform_http = None
    if fixer is None:
        import httpx
        # Платформе — отдельный клиент без повторов: повтор сброса кеша = второй Redis KEYS.
        platform_http = httpx.Client()
        fixer = build_fixer(cfg, support, platform_http)
    side = [asyncio.create_task(_every(stop, heartbeat_every, "heartbeat", support.heartbeat)),
            asyncio.create_task(_every(stop, cleanup_every, "уборка копий", fixer.db.cleanup))]
    delay = backoff_start
    try:
        while not stop.is_set():
            try:
                job = await asyncio.to_thread(support.claim_fix)
                if job is None:
                    delay = backoff_start
                    await _sleep(stop, idle)
                    continue
                await asyncio.to_thread(fixer.handle, job)
                delay = backoff_start
            except Exception as e:  # noqa: BLE001 — сеть и Support не роняют процесс
                log.warning("цикл правок: %s (пауза %.0f с)", e, delay)
                await _sleep(stop, delay)
                delay = min(delay * 2, backoff_max)
    finally:
        stop.set()
        await asyncio.gather(*side, return_exceptions=True)
        if platform_http is not None:
            platform_http.close()


async def _amain(env_path: Path) -> None:
    import httpx

    cfg = FixerConfig.from_file(env_path)
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    with httpx.Client(timeout=30.0) as http:
        await fixer_loop(cfg, SupportClient(cfg.support_url, cfg.support_token, http), stop)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Процесс правок Кезекші")
    ap.add_argument("--env", required=True, type=Path, help="файл настроек, режим 0600")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(_amain(args.env))


if __name__ == "__main__":
    main()
