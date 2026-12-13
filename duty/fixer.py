"""Процесс правок `kezekshi-fixer`: `python duty/fixer.py --env /etc/kezekshi/fixer.env`.

Работает под своим Unix-пользователем `kezekshi-fix` из своей копии репозитория навыков. Только у
него пароль роли записи `kezekshi_fix` (основная база) и токен платформы. Забирает из Support
задания по одному (`POST /api/duty/fixes/claim`):

- `review` — SQL-ревью правки: C1 разбор шаблона (`fix_sql`) → C2 план на основной базе в
  `BEGIN READ ONLY` и первичный ключ у каждой таблицы (`fix_plan`, `fix_exec.primary_key`) →
  C3 предпроверка на реплике (`fix_precheck`) → C4 второе мнение Opus (`fix_opinion`).
  Первый отказ останавливает цепочку; «warn» второго мнения уходит в `warnings`. Пройденное ревью
  записывается в своё хранилище: fix_id → sha256 (SQL операторов, параметры без executor.*, число строк).
- `execute` — подставить `executor.user_id` (платформенный id нажавшего дежурного) → C1 ещё раз →
  сверка с записью ревью (нет записи или хеш другой — отказ) → копий этой правки в базе ещё нет →
  C3 ещё раз → лимит «не больше 20 правок за последний час» → C5 выполнение с резервными копиями
  и проверкой `fix.verify` на основной базе (только чтение).
- `rollback` — откат по резервным копиям (`fix_exec.rollback_fix`), не позже 24 ч.

Сброс кеша (`kind = "evict"`): ревью — ключ (`evict_problems`) и кеш из сценария; выполнение —
сверка с записью ревью, этот fix_id ещё не сбрасывали (журнал `evicts.jsonl`), лимит, ровно один
вызов `evict()`; откатить сброс нельзя. Журнал сбросов на диске: из него лимит считает сбросы.

SQL и таблицы берутся только из сценария своей копии репозитория (по `scenario_id`/`outcome` из
файла правки `<fixes_dir>/<fix_id>.json`, группа `kezekshi-fix` его только читает). Из файла
берутся лишь значения параметров, число строк и результаты шагов. Любой исход, в том числе
сбой, уходит в Support отказом или результатом: что Support не принял, ложится в `outbox/`
каталога состояния и отправляется из цикла заново, пока Support не примет (409 — уже принято;
400/404/422 — отклонено насовсем: файл уходит в `outbox/bad/`, владельцу сигнал).

Каталог состояния (`KEZEKSHI_FIXER_STATE`, по умолчанию /var/lib/kezekshi/fixer-state, владелец
kezekshi-fix, 0700): `reviewed/<fix_id>.json`, `evicts.jsonl`, `outbox/*.json`.

Параллельно: отметка «жив» раз в 60 с и уборка копий старше 30 дней раз в сутки.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import re
import signal
import sys
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial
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
from support import BadFixJob, FixJob, SupportClient, SupportError  # noqa: E402

log = logging.getLogger("kezekshi.fixer")

RATE_LIMIT = 20
RATE_WINDOW = timedelta(hours=1)
DEFAULT_STATE_DIR = Path("/var/lib/kezekshi/fixer-state")
CONNECT_TIMEOUT_S = 5
SESSION_STATEMENT_TIMEOUT = "SET statement_timeout = '10s'"
# Заглушка на время ревью: EXPLAIN и разбор требуют валидный uuid, настоящий id появится при «Выполнить».
REVIEW_USER_ID = "00000000-0000-0000-0000-000000000000"
NO_PLATFORM_USER = "у дежурного нет платформенного id (uuid) — /duty add"
NOT_REVIEWED = "правка не проходила ревью процесса правок или изменилась после него"
ALREADY_DONE = "эту правку уже выполняли"
ALREADY_EVICTED = "этот сброс кеша уже выполняли"
KEEP = timedelta(days=30)
FLUSH_ALERT_AFTER = 5  # подряд неудачных повторов outbox до сигнала владельцу
# Ответы Support, после которых повтор итога из outbox бессмыслен: тело или правка не те.
# 5xx, сбой сети и 429 остаются в outbox; 409 — переход уже применён (файл просто удаляется).
REJECTED_FOR_GOOD = frozenset({400, 404, 422})
FLUSH_ALERT = "процесс правок не может отправить результат в Support, приём правок остановлен"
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
    state_dir: Path = DEFAULT_STATE_DIR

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
            state_dir=Path(env.get("KEZEKSHI_FIXER_STATE", "").strip() or DEFAULT_STATE_DIR),
        )

    @classmethod
    def from_file(cls, path: Path) -> "FixerConfig":
        """Читает файл сам, не через окружение процесса."""
        return cls.from_env(load_env_file(path))


class Refusal(Exception):
    """Правку (или откат) выполнять нельзя; причина уходит дежурному."""


class DbFailed(Exception):
    """Ошибка базы без её текста (в тексте бывают значения строк — персональные данные)."""


def _db_error(e: BaseException) -> str:
    return getattr(e, "sqlstate", None) or type(e).__name__


def pg_connect(dsn: str) -> Callable[[], Any]:
    """Соединение с таймаутом подключения 5 с и statement_timeout 10 с на всю сессию (autocommit)."""
    def connect():
        import psycopg  # только на VM; тестам база не нужна
        conn = psycopg.connect(dsn, connect_timeout=CONNECT_TIMEOUT_S, autocommit=True)
        try:
            conn.execute(SESSION_STATEMENT_TIMEOUT)
        except BaseException:
            conn.close()
            raise
        return conn
    return connect


def safe_executor(execute: Callable) -> Callable:
    """Запросы на реплике: ошибка базы → только sqlstate. Свои QueryError (без данных) — как есть."""
    from db import QueryError

    def run(query_id: str, params: dict) -> list[dict]:
        try:
            return execute(query_id, params)
        except QueryError:
            raise
        except Exception as e:  # noqa: BLE001
            raise DbFailed(f"ошибка базы {_db_error(e)}") from None
    return run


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

    def has_backup(self, fix_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.cursor()
            cur.execute(f"SELECT 1 FROM {BACKUP_TABLE} WHERE fix_id = %s LIMIT 1", (fix_id,))
            return cur.fetchone() is not None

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


# --- состояние на диске -----------------------------------------------------

def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)


class State:
    """Записи ревью, журнал сбросов кеша и неотправленные итоги."""

    def __init__(self, root: Path):
        self.root = Path(root)

    # ревью
    def save_review(self, fix_id: str, digest: str) -> None:
        _write_atomic(self.root / "reviewed" / f"{fix_id}.json", json.dumps({"sha256": digest}) + "\n")

    def drop_review(self, fix_id: str) -> None:
        if isinstance(fix_id, str) and _FIX_ID.fullmatch(fix_id):
            (self.root / "reviewed" / f"{fix_id}.json").unlink(missing_ok=True)

    def prune(self, now: datetime, keep: timedelta) -> int:
        """Записи ревью и строки журнала сбросов старше `keep`; возвращает число удалённых."""
        removed = 0
        cutoff = now - keep
        for path in (self.root / "reviewed").glob("*.json"):
            try:
                if datetime.fromtimestamp(path.stat().st_mtime, timezone.utc) < cutoff:
                    path.unlink()
                    removed += 1
            except FileNotFoundError:
                continue
        log_path = self.root / "evicts.jsonl"
        if log_path.exists():
            keep_lines = []
            for e in self._evicts():
                try:
                    fresh = datetime.fromisoformat(e["at"]) >= cutoff
                except (KeyError, TypeError, ValueError):
                    fresh = False
                if fresh:
                    keep_lines.append(json.dumps(e) + "\n")
                else:
                    removed += 1
            _write_atomic(log_path, "".join(keep_lines))
        return removed

    def review_digest(self, fix_id: str) -> str | None:
        try:
            return json.loads((self.root / "reviewed" / f"{fix_id}.json").read_text(encoding="utf-8"))["sha256"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    # сбросы кеша
    def _evicts(self) -> list[dict]:
        try:
            lines = (self.root / "evicts.jsonl").read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue  # недописанная строка после сбоя питания
        return out

    def log_evict(self, fix_id: str, at: datetime) -> None:
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.root / "evicts.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps({"fixId": fix_id, "at": at.isoformat()}) + "\n")
            f.flush()
            os.fsync(f.fileno())

    def evicted(self, fix_id: str) -> bool:
        return any(e.get("fixId") == fix_id for e in self._evicts())

    def evicts_since(self, since: datetime) -> set[str]:
        ids = set()
        for e in self._evicts():
            try:
                if datetime.fromisoformat(e["at"]) >= since:
                    ids.add(e["fixId"])
            except (KeyError, TypeError, ValueError):
                continue
        return ids

    # неотправленные итоги
    def outbox_put(self, kind: str, fix_id: str, body: dict, now: datetime) -> None:
        name = f"{now.strftime('%Y%m%dT%H%M%S%f')}-{kind}-{fix_id}.json"
        _write_atomic(self.root / "outbox" / name, json.dumps({"kind": kind, "id": fix_id, "body": body},
                                                              ensure_ascii=False) + "\n")

    def outbox(self) -> list[Path]:
        return sorted((self.root / "outbox").glob("*.json"))


def review_digest(stmts: list, params: dict[str, str], executor_keys: set[str], expected_rows: int) -> str:
    """sha256 того, что одобрило ревью: SQL операторов, параметры без executor.*, число строк."""
    doc = {"sql": [st.sql for st in stmts],
           "params": {k: str(v) for k, v in sorted(params.items()) if k not in executor_keys},
           "expected_rows": expected_rows}
    return hashlib.sha256(json.dumps(doc, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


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


def _executor_keys(fix: Any) -> set[str]:
    return {k for k, ref in fix.params.items() if ref in EXECUTOR_PLACEHOLDERS}


class Fixer:
    """Обработка заданий. Все вызовы синхронные: цикл зовёт `handle` в потоке."""

    def __init__(self, *, fixes_dir: Path, state_dir: Path, load_scenario: Callable[[str], Scenario],
                 write_tables: Callable[[], set], db: Any, ro_execute: Callable, opinion: Callable,
                 evict: Callable[[str], int], support: Any, now: Callable[[], datetime],
                 queries_root: Path = QUERIES_ROOT):
        self.fixes_dir = Path(fixes_dir)
        self.state = State(state_dir)
        self.load_scenario = load_scenario
        self.write_tables = write_tables
        self.db = db
        self.ro_execute = safe_executor(ro_execute)
        self.opinion = opinion
        self.evict = evict
        self.support = support
        self.now = now
        self.queries_root = Path(queries_root)
        self._flush_failures = 0
        self._flush_alerted = False  # сигнал один раз, до первого успешного повтора

    def cleanup(self) -> None:
        """Раз в сутки: копии строк в базе, записи ревью и журнал сбросов старше 30 дней."""
        self.db.cleanup()
        self.state.prune(self.now(), KEEP)

    # --- вход ---

    def handle(self, job: FixJob) -> None:
        """Одно задание; итог всегда уходит в Support (или в outbox до приёма)."""
        try:
            if job.job == "review":
                self._review(job)
            elif job.job == "execute":
                self._execute(job)
            elif job.job == "rollback":
                self._rollback(job)
            else:
                log.error("правка %s: неизвестное задание %r", job.id, job.job)
        except Exception as e:  # noqa: BLE001 — сбой не должен оставить задание без ответа
            # Без трассировки и текста: в ошибках базы бывают значения строк.
            log.error("правка %s (%s): сбой %s", job.id, job.job, _db_error(e))
            self.fail(job.id, job.job, f"сбой ({_db_error(e)})")

    def fail(self, fix_id: str, job: str, what: str, *, started: bool = True) -> None:
        """Отказ по забранному заданию. `started=False` — задание не начинали (неразобранный ответ claim)."""
        tail = "проверь вручную, выполнилось ли действие" if started else "задание не выполнялось"
        if job == "review":
            self._send("review", fix_id, {"ok": False, "rows": 0, "warnings": [],
                                          "refusal": f"{what}: проверка не завершена"})
        elif job in ("execute", "rollback"):
            self._send("result", fix_id, {"job": job, "ok": False, "rows": 0, "verifyText": "",
                                          "reason": f"{what}: {tail}"})
        else:
            log.error("правка %s: задание %r не разобрано, ответить некуда", fix_id, job)
            try:
                self.support.notify("owner", f"Процесс правок: задание {fix_id} не разобрано, проверь вручную")
            except Exception as e:  # noqa: BLE001
                log.warning("сигнал владельцу не ушёл: %s", _db_error(e))

    def _deliver(self, kind: str, fix_id: str, body: dict) -> None:
        if kind == "review":
            self.support.post_review(fix_id, body["ok"], body["rows"], body["warnings"], body["refusal"])
        else:
            self.support.post_result(fix_id, body["ok"], body["rows"], body["verifyText"], body["reason"],
                                     body["job"])

    def _send(self, kind: str, fix_id: str, body: dict) -> None:
        """Одна попытка; не принято — в outbox (повтор из цикла)."""
        try:
            self._deliver(kind, fix_id, body)
            return
        except SupportError as e:
            if e.status == 409:  # переход уже применён
                return
            log.warning("Support не принял итог правки %s: %s — в outbox", fix_id, e)
        except Exception as e:  # noqa: BLE001
            log.warning("Support не принял итог правки %s: %s — в outbox", fix_id, type(e).__name__)
        self.state.outbox_put(kind, fix_id, body, self.now())

    def flush_outbox(self) -> int:
        """Отправить неотправленное по порядку; первая неудача останавливает до следующего раза.

        После FLUSH_ALERT_AFTER неудач подряд — один сигнал владельцу; успешный повтор сбрасывает счёт.
        """
        sent = self._flush()
        if self.state.outbox():
            self._flush_failures += 1
            if self._flush_failures >= FLUSH_ALERT_AFTER and not self._flush_alerted:
                self._flush_alerted = True
                try:
                    self.support.notify("owner", FLUSH_ALERT)
                except Exception as e:  # noqa: BLE001 — Support недоступен: сигнал тоже не дойдёт
                    log.error("сигнал владельцу об outbox не ушёл: %s", type(e).__name__)
        else:
            self._flush_failures, self._flush_alerted = 0, False
        return sent

    def _flush(self) -> int:
        sent = 0
        for path in self.state.outbox():
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                if item["kind"] not in ("review", "result") or not isinstance(item["body"], dict):
                    raise ValueError("kind/body")
                str(item["id"])
            except (OSError, ValueError, KeyError, TypeError):
                self._quarantine(path)
                continue
            try:
                self._deliver(item["kind"], item["id"], item["body"])
            except SupportError as e:
                if e.status in REJECTED_FOR_GOOD:  # повтор не поможет — не держать очередь
                    self._quarantine(path, f"Support отклонил его (HTTP {e.status})")
                    continue
                if e.status != 409:
                    return sent
            except Exception:  # noqa: BLE001
                return sent
            path.unlink(missing_ok=True)
            sent += 1
        return sent

    def _quarantine(self, path: Path, why: str = "не читается") -> None:
        """Нечитаемый или отклонённый Support файл outbox — в outbox/bad/, чтобы очередь шла
        дальше; владельцу сигнал."""
        log.error("outbox: файл %s %s, перенесён в bad/", path.name, why)
        bad = path.parent / "bad"
        bad.mkdir(mode=0o700, exist_ok=True)
        path.replace(bad / path.name)
        try:
            self.support.notify("owner", f"Процесс правок: неотправленный итог {path.name} {why}, "
                                         "перенесён в outbox/bad — разбери вручную")
        except Exception as e:  # noqa: BLE001
            log.error("сигнал владельцу о bad/ не ушёл: %s", type(e).__name__)

    def _review_out(self, job: FixJob, ok: bool, rows: int, warnings: list[str], refusal: str | None) -> None:
        self._send("review", job.id, {"ok": ok, "rows": rows, "warnings": list(warnings), "refusal": refusal})

    def _result(self, job: FixJob, res: ExecResult, verify_text: str = "") -> None:
        self._send("result", job.id, {"job": job.job, "ok": res.ok, "rows": res.rows,
                                      "verifyText": verify_text, "reason": res.reason})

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
        executor_keys = _executor_keys(fix)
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
        """Не больше RATE_LIMIT правок за час: правки — по копиям в базе, сбросы кеша — по журналу сбросов."""
        since = self.now() - RATE_WINDOW
        ids = set(self.db.recent_fix_ids(since)) | self.state.evicts_since(since)
        if len(ids) >= RATE_LIMIT:
            try:
                self.support.notify("owner", f"Процесс правок: за последний час уже {len(ids)} правок, "
                                             f"правка {job.id} отклонена (лимит {RATE_LIMIT} в час)")
            except Exception as e:  # noqa: BLE001 — отказ дежурному важнее сигнала
                log.warning("сигнал владельцу о лимите не ушёл: %s", type(e).__name__)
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

    def _check_reviewed(self, job: FixJob, digest: str) -> None:
        if self.state.review_digest(job.id) != digest:
            raise Refusal(NOT_REVIEWED)

    # --- задания ---

    def _review(self, job: FixJob) -> None:
        # Любой отказ или сбой удаляет прежнюю запись ревью: «Выполнить» по старому одобрению невозможно.
        try:
            rows, warnings, digest = self._review_checks(job)
        except Refusal as e:
            self.state.drop_review(job.id)
            self._review_out(job, False, 0, [], str(e))
            return
        except BaseException:
            self.state.drop_review(job.id)
            raise
        self.state.save_review(job.id, digest)  # до ответа: «Выполнить» появится только после записи
        self._review_out(job, True, rows, warnings, None)

    def _review_checks(self, job: FixJob) -> tuple[int, list[str], str]:
        data, s, outcome = self._load(job)
        if job.kind == "evict":
            key = self._evict_key(data, outcome)
            return 0, [], review_digest([], {"key": key}, set(), data["expected_rows"])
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
        pc = self._c3(s, data["outcome"], data, params)                   # C3 (те же params, что при выполнении)
        op = self.opinion(s, data["outcome"], stmts, data["params"], plans, data.get("results") or {})  # C4
        log.info("правка %s: второе мнение %s, стоимость $%.4f", job.id, op.verdict, float(op.cost_usd or 0.0))
        if op.verdict == "stop":
            raise Refusal("второе мнение: " + "; ".join(op.reasons))
        digest = review_digest(stmts, params, _executor_keys(fix), data["expected_rows"])
        return pc.expected, list(op.reasons) if op.verdict == "warn" else [], digest

    def _execute(self, job: FixJob) -> None:
        try:
            if job.expected_rows is None:
                raise Refusal("Support не прислал число строк правки")
            data, s, outcome = self._load(job)
            if job.kind == "evict":
                key = self._evict_key(data, outcome)
                self._check_reviewed(job, review_digest([], {"key": key}, set(), data["expected_rows"]))
                if self.state.evicted(job.id):
                    raise Refusal(ALREADY_EVICTED)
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
            self._check_reviewed(job, review_digest(stmts, params, _executor_keys(fix), data["expected_rows"]))
            if self.db.has_backup(job.id):
                raise Refusal(ALREADY_DONE)
            self._c3(s, data["outcome"], data, params)                    # C3 ещё раз
            self._limit(job)
        except Refusal as e:
            self._result(job, ExecResult(False, 0, str(e)))
            return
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
        self.state.log_evict(job.id, self.now())  # до вызова: запрос мог дойти до Redis даже при ошибке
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
            log.warning("%s: %s", name, _db_error(e))
        await _sleep(stop, seconds)
        if stop.is_set():
            return


def build_fixer(cfg: FixerConfig, support: SupportClient, platform_http: Any) -> Fixer:
    """Зависимости из настроек (только на VM: нужны anthropic и psycopg)."""
    import anthropic

    from db import make_executor
    from evict import evict
    from fix_opinion import second_opinion

    repo = Path(cfg.repo_root)
    queries = repo / "kezekshi" / "references" / "queries"
    scenarios = repo / "kezekshi" / "references" / "scenarios"
    client = anthropic.Anthropic(api_key=cfg.anthropic_api_key)
    return Fixer(
        fixes_dir=cfg.fixes_dir, state_dir=cfg.state_dir, load_scenario=repo_scenario_loader(repo),
        write_tables=lambda: read_write_tables(scenarios / "write-tables.txt"),
        db=PgDb(pg_connect(cfg.rw_dsn), queries),
        ro_execute=make_executor(pg_connect(cfg.ro_dsn), queries),
        opinion=partial(second_opinion, client),
        evict=lambda key: evict(platform_http, cfg.platform_url, cfg.platform_token, key),
        support=support, now=lambda: datetime.now(timezone.utc), queries_root=queries)


async def fixer_loop(cfg: FixerConfig | None, support: Any, stop: asyncio.Event, *, fixer: Fixer | None = None,
                     idle: float = 5.0, heartbeat_every: float = 60.0, cleanup_every: float = 86400.0,
                     backoff_start: float = 1.0, backoff_max: float = 60.0) -> None:
    """Один поток заданий, по одному. `fixer` передают тесты; без него собирается из `cfg` (`build_fixer`).

    Перед каждым забором — повтор неотправленных итогов: новое задание не берём, пока outbox не пуст.
    """
    platform_http = None
    if fixer is None:
        import httpx
        # Платформе — отдельный клиент без повторов: повтор сброса кеша = второй Redis KEYS.
        platform_http = httpx.Client()
        fixer = build_fixer(cfg, support, platform_http)
    side = [asyncio.create_task(_every(stop, heartbeat_every, "heartbeat", support.heartbeat)),
            asyncio.create_task(_every(stop, cleanup_every, "уборка", fixer.cleanup))]
    delay = backoff_start
    try:
        while not stop.is_set():
            try:
                await asyncio.to_thread(fixer.flush_outbox)
                if fixer.state.outbox():
                    raise RuntimeError("Support не принимает итоги правок")
                try:
                    job = await asyncio.to_thread(support.claim_fix)
                except BadFixJob as e:
                    log.error("claim: %s", e)
                    if e.fix_id:
                        await asyncio.to_thread(partial(fixer.fail, e.fix_id, e.job, "задание не разобрано",
                                                                started=False))
                    continue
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
