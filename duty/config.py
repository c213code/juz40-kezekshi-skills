"""Настройки исполнителя: читаются из /etc/kezekshi/executor.env."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping


DEFAULT_AGENT_HOME = Path("/var/lib/kezekshi/agent-home")


class ConfigError(Exception):
    """Настройки неполные или небезопасные."""


def load_env_file(path: Path) -> dict[str, str]:
    """Читает файл `KEY=value`; `#` — комментарий. Права шире 0600 — ошибка."""
    path = Path(path)
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise ConfigError(
            f"Файл {path} доступен другим пользователям (права {mode:04o}); "
            "нужен режим 0600"
        )
    result: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            raise ConfigError(f"Строка без «=» в {path}: {line[:40]!r}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key.strip()] = value
    return result


def _fixes_enabled(env: Mapping[str, str]) -> bool:
    raw = env.get("KEZEKSHI_FIXES", "").strip().lower()
    if raw in ("", "on"):
        return True
    if raw == "off":
        return False
    raise ConfigError(f"KEZEKSHI_FIXES: ожидается on или off, получено {raw!r}")


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ConfigError(f"Не задана обязательная переменная {name}")
    return value


def _number(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"Переменная {name} должна быть числом, а не {raw!r}") from None
    if not math.isfinite(value) or value <= 0:
        raise ConfigError(f"Переменная {name} должна быть конечным числом больше нуля, а не {raw!r}")
    return value


@dataclass(frozen=True)
class Config:
    support_url: str
    support_token: str = field(repr=False)
    ro_dsn: str = field(repr=False)
    anthropic_api_key: str = field(repr=False)
    repo_root: Path
    mirrors: list[Path]
    cases_dir: Path
    fixes_dir: Path
    journal_path: Path
    logs_env: dict[str, str] = field(repr=False)
    sentry_token: str | None = field(repr=False)
    day_alert_usd: float = 5.0
    month_alert_usd: float = 150.0
    # Домашняя папка процесса агента (HOME и CLAUDE_CONFIG_DIR): там Agent SDK хранит
    # сессии для продолжения по уточнениям. В расшифровках есть данные учеников —
    # уборка удаляет файлы старше 30 дней.
    agent_home: Path = DEFAULT_AGENT_HOME
    # KEZEKSHI_FIXES=off — правок кнопкой нет: дежурный получает готовый SQL
    # и выполняет его сам (процесс правок и роль записи не нужны).
    fixes_enabled: bool = True

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Config":
        mirrors = [Path(p) for p in env.get("KEZEKSHI_MIRRORS", "").split(":") if p]
        logs_env = {
            k: env[k] for k in ("LOGS_SERVICE_URL", "LOGS_SERVICE_TOKEN", "ES_URL", "ES_AUTH")
            if env.get(k)
        }
        return cls(
            support_url=_required(env, "SUPPORT_URL"),
            support_token=_required(env, "SUPPORT_EXECUTOR_TOKEN"),
            ro_dsn=_required(env, "RO_DSN"),
            anthropic_api_key=_required(env, "ANTHROPIC_API_KEY"),
            repo_root=Path(_required(env, "KEZEKSHI_REPO")),
            mirrors=mirrors,
            cases_dir=Path(_required(env, "KEZEKSHI_CASES_DIR")),
            fixes_dir=Path(_required(env, "KEZEKSHI_FIXES_DIR")),
            journal_path=Path(_required(env, "KEZEKSHI_JOURNAL")),
            logs_env=logs_env,
            sentry_token=env.get("SENTRY_TOKEN") or None,
            day_alert_usd=_number(env, "DAY_ALERT_USD", 5.0),
            month_alert_usd=_number(env, "MONTH_ALERT_USD", 150.0),
            agent_home=Path(env.get("KEZEKSHI_AGENT_HOME", "").strip() or DEFAULT_AGENT_HOME),
            fixes_enabled=_fixes_enabled(env),
        )

    @classmethod
    def from_file(cls, path: Path) -> "Config":
        """Читает файл сам, не через окружение процесса."""
        return cls.from_env(load_env_file(path))
