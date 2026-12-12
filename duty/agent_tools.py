"""Инструменты агента для нетиповых случаев (MCP-сервер `duty` в Agent SDK).

Агент не получает Bash и запись на диск: всё, что он может сделать с внешним
миром, — эти инструменты. Каждый вызов пишется в `ToolLog` (имя и успех,
для `run_query` — id запроса); результаты в журнал не идут.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from claude_agent_sdk import SdkMcpTool, create_sdk_mcp_server, tool

import db
from config import Config

# Организация Sentry; слаг подтверждает владелец при настройке токена.
SENTRY_ORG = "juz40"

ROW_LIMIT = 100
JSON_LIMIT = 20_000
LOGS_TIMEOUT_S = 60
SENTRY_TIMEOUT_S = 20
NOTE_LIMIT = 200_000

_NOTE_NAME = re.compile(r"[\w.-]+")
_CONFIRMING = {"sql_select", "run_query"}


def path_allowed(path: str, roots: list[Path]) -> bool:
    """Путь после раскрытия символических ссылок лежит внутри одного из корней."""
    if not path:
        return False
    real = os.path.realpath(path)
    for root in roots:
        base = os.path.realpath(root)
        if real == base or real.startswith(base.rstrip(os.sep) + os.sep):
            return True
    return False


@dataclass
class ToolLog:
    """Что вызывал агент: `(инструмент, успех)` и id запросов `run_query`."""
    calls: list[tuple[str, bool]] = field(default_factory=list)
    query_ids: list[str] = field(default_factory=list)
    # Файлы, которые write_note создал в этом запуске: чужие файлы случая не перезаписываются.
    notes: set[str] = field(default_factory=set)

    def add(self, tool_name: str, ok: bool) -> None:
        self.calls.append((tool_name, ok))

    @property
    def confirmed(self) -> bool:
        """Был хоть один успешный запрос к базе — вывод агента опирается на данные."""
        return any(ok and name in _CONFIRMING for name, ok in self.calls)


def _ok(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}]}


def _err(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "is_error": True}


def rows_json(rows: list[dict], truncated: bool, limit: int = JSON_LIMIT) -> str:
    """JSON со строками не длиннее limit: лишние строки отбрасываются, truncated=True."""
    rows = list(rows)
    while True:
        text = json.dumps({"rows": rows, "truncated": truncated}, ensure_ascii=False, default=str)
        if len(text) <= limit:
            return text
        if not rows:
            return json.dumps({"rows": [], "truncated": True})
        # Отбрасываем хвост пропорционально превышению, минимум одну строку.
        keep = max(0, min(len(rows) - 1, int(len(rows) * limit / len(text))))
        rows = rows[:keep]
        truncated = True


CONNECT_TIMEOUT_S = 5
SESSION_STATEMENT_TIMEOUT = "SET statement_timeout = '10s'"


def _psycopg_connect(dsn: str) -> Callable[[], Any]:
    """Как fixer.pg_connect: таймаут подключения 5 с и statement_timeout 10 с на сессию
    (запасной предел; db._fetch ставит свой SET LOCAL внутри транзакции)."""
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


def _run_subprocess(argv: list[str], env: dict[str, str], timeout: int) -> tuple[int, str, str]:
    p = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def _urllib_get(url: str, headers: dict[str, str], timeout: int) -> tuple[int, str]:
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def logs_env(cfg: Config) -> dict[str, str]:
    """Минимальное окружение для logs.py: PATH, HOME и доступ к логам, больше ничего."""
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
    if os.environ.get("HOME"):
        env["HOME"] = os.environ["HOME"]
    env.update(cfg.logs_env)
    return env


def _flag_value(name: str, value: Any) -> str:
    text = str(value)
    if not text.strip() or text.startswith("-") or "\n" in text or len(text) > 300:
        raise ValueError(f"недопустимое значение {name}: {text[:40]!r}")
    return text


def make_tools(cfg: Config, case_dir: Path, log: ToolLog, *,
               connect: Callable[[], Any] | None = None,
               run_logs: Callable[[list[str], dict[str, str], int], tuple[int, str, str]] | None = None,
               http_get: Callable[[str, dict[str, str], int], tuple[int, str]] | None = None,
               ) -> list[SdkMcpTool]:
    """Инструменты агента. connect/run_logs/http_get подменяются в тестах."""
    connect = connect or _psycopg_connect(cfg.ro_dsn)
    run_logs = run_logs or _run_subprocess
    http_get = http_get or _urllib_get
    case_dir = Path(case_dir)
    queries_root = Path(cfg.repo_root) / "kezekshi" / "references" / "queries"
    logs_script = Path(cfg.repo_root) / "kezekshi" / "scripts" / "logs.py"

    @tool("sql_select",
          "Один SELECT на реплике (только чтение). Отдаёт не больше 100 строк в JSON "
          "{rows, truncated}. INSERT/UPDATE/DELETE, FOR UPDATE и опасные функции запрещены.",
          {"sql": str})
    async def sql_select(args: dict[str, Any]) -> dict[str, Any]:
        try:
            rows, truncated = await asyncio.to_thread(
                db.run_select, connect, str(args.get("sql", "")), ROW_LIMIT)
        except Exception as e:  # ошибка — агенту, а не падение исполнителя
            log.add("sql_select", False)
            return _err(f"Запрос не выполнен: {e}")
        log.add("sql_select", True)
        return _ok(rows_json(rows, truncated))

    @tool("run_query",
          "Готовый запрос из kezekshi/references/queries/<query_id>.sql с параметрами "
          "(:name → params[name]). Отдаёт JSON {rows, truncated}.",
          {"query_id": str, "params": dict})
    async def run_query(args: dict[str, Any]) -> dict[str, Any]:
        query_id = str(args.get("query_id", ""))
        params = args.get("params") or {}
        try:
            if not isinstance(params, dict):
                raise db.QueryError("params должен быть объектом")
            execute = db.make_executor(connect, queries_root)
            rows = await asyncio.to_thread(
                execute, query_id, {str(k): str(v) for k, v in params.items()})
        except Exception as e:
            log.add("run_query", False)
            return _err(f"Запрос {query_id!r} не выполнен: {e}")
        log.add("run_query", True)
        log.query_ids.append(query_id)
        truncated = len(rows) > ROW_LIMIT
        return _ok(rows_json(rows[:ROW_LIMIT], truncated))

    @tool("logs",
          "Логи бэкенда (kezekshi/scripts/logs.py). Нужен хотя бы один из user, request_id, "
          "mapping. at — время Алматы \"YYYY-MM-DD HH:MM\", minutes — окно ± минут, "
          "errors — только ошибки.",
          {"type": "object",
           "properties": {
               "user": {"type": ["string", "null"]},
               "request_id": {"type": ["string", "null"]},
               "mapping": {"type": ["string", "null"]},
               "at": {"type": ["string", "null"]},
               "minutes": {"type": "integer", "default": 15},
               "errors": {"type": "boolean", "default": False},
           }})
    async def logs(args: dict[str, Any]) -> dict[str, Any]:
        argv = [sys.executable, str(logs_script)]
        try:
            for key, flag in (("user", "--user"), ("request_id", "--request-id"),
                              ("mapping", "--mapping"), ("at", "--at")):
                if args.get(key) is not None:
                    argv += [flag, _flag_value(key, args[key])]
            if not any(args.get(k) is not None for k in ("user", "request_id", "mapping")):
                raise ValueError("нужен хотя бы один из user, request_id, mapping")
            minutes = int(args.get("minutes", 15) or 15)
            if not 1 <= minutes <= 24 * 60:
                raise ValueError("minutes должно быть от 1 до 1440")
            argv += ["--minutes", str(minutes)]
            if args.get("errors"):
                argv.append("--errors")
        except (ValueError, TypeError) as e:
            log.add("logs", False)
            return _err(f"Логи не запрошены: {e}")
        try:
            code, out, err = await asyncio.to_thread(run_logs, argv, logs_env(cfg), LOGS_TIMEOUT_S)
        except Exception as e:
            log.add("logs", False)
            return _err(f"logs.py не запустился: {e}")
        if code != 0:
            log.add("logs", False)
            return _err(f"logs.py вернул код {code}: {(err or out)[-2000:]}")
        log.add("logs", True)
        return _ok(out[:JSON_LIMIT])

    @tool("write_note",
          "Записать файл в папку случая (answer.md, bug.md и т. п.). Имя — только буквы, "
          "цифры, '.', '_', '-'; без папок.",
          {"name": str, "text": str})
    async def write_note(args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name", ""))
        text = str(args.get("text", ""))
        if not _NOTE_NAME.fullmatch(name) or name in (".", ".."):
            log.add("write_note", False)
            return _err(f"Недопустимое имя файла: {name!r}")
        if len(text) > NOTE_LIMIT:
            log.add("write_note", False)
            return _err("Слишком длинный текст")
        target = case_dir / name
        if target.is_symlink() or not path_allowed(str(target), [case_dir]):
            log.add("write_note", False)
            return _err(f"Нельзя писать в {name!r}")
        if os.path.lexists(target) and name not in log.notes:
            log.add("write_note", False)
            return _err(f"Файл {name!r} уже есть и создан не тобой; выбери другое имя")
        try:
            # O_NOFOLLOW: не идём по ссылке, если её подложили между проверкой и записью.
            # Новый файл — O_EXCL: не перезаписать то, что появилось после проверки.
            mode = os.O_TRUNC if name in log.notes else os.O_EXCL
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | mode | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError as e:
            log.add("write_note", False)
            return _err(f"Не записано: {e}")
        log.notes.add(name)
        log.add("write_note", True)
        return _ok(f"Записано: {name}")

    tools = [sql_select, run_query, logs, write_note]

    if cfg.sentry_token:
        token = cfg.sentry_token

        @tool("sentry_issues",
              "Поиск задач Sentry (только чтение). query — строка поиска Sentry, "
              "например \"is:unresolved user.email:...\".",
              {"query": str})
        async def sentry_issues(args: dict[str, Any]) -> dict[str, Any]:
            query = str(args.get("query", ""))
            url = (f"https://sentry.io/api/0/organizations/{SENTRY_ORG}/issues/?"
                   + urllib.parse.urlencode({"query": query}))
            try:
                status, body = await asyncio.to_thread(
                    http_get, url, {"Authorization": f"Bearer {token}"}, SENTRY_TIMEOUT_S)
            except Exception as e:
                log.add("sentry_issues", False)
                return _err(f"Sentry недоступен: {e}")
            if status != 200:
                log.add("sentry_issues", False)
                return _err(f"Sentry ответил {status}: {body[:500]}")
            log.add("sentry_issues", True)
            return _ok(body[:JSON_LIMIT])

        tools.append(sentry_issues)
    return tools


def build_tools(cfg: Config, case_dir: Path, log: ToolLog, **kwargs: Any):
    """MCP-сервер `duty` с инструментами агента (McpSdkServerConfig)."""
    return create_sdk_mcp_server(name="duty", tools=make_tools(cfg, case_dir, log, **kwargs))
