"""Сброс кеша кнопкой: проверка ключа и один вызов `POST /v1/test/evicting`.

Внутри платформы это Redis `KEYS` по всему прод-Redis, поэтому: ровно один запрос,
без повторов, никогда в цикле, ключ только полный (с конкретным id).
Процесс правок (`kezekshi-fixer`) ведёт лимит «20 правок в час», общий с SQL-правками.
"""
from __future__ import annotations

import re

import httpx

import _paths  # noqa: F401
from check_playbooks import EVICT_OK, EVICT_FORBIDDEN_CACHES

MIN_KEY_LENGTH = 40
TIMEOUT_S = 10.0
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def evict_problems(key: str) -> list[str]:
    """Причины, по которым ключ нельзя отдавать в Redis `KEYS`; пустой список — можно."""
    if not isinstance(key, str) or not key:
        return ["ключ пуст"]
    if "<" in key or not EVICT_OK.fullmatch(key) or re.search(r"[^A-Za-z0-9_*:-]", key):
        return ["ключ не вида <кеш>::<id>[_<id>…] (допустим только ведущий *_ перед id урока)"]
    problems = []
    cache, _, rest = key.partition("::")
    if cache in EVICT_FORBIDDEN_CACHES:
        problems.append(f"кеш {cache} сбрасывать нельзя (сессии и черновики)")
    if not _UUID.fullmatch(rest.rsplit("_", 1)[-1]):
        problems.append("последний сегмент ключа должен быть uuid")
    if len(key) < MIN_KEY_LENGTH:
        problems.append(f"ключ короче {MIN_KEY_LENGTH} символов ({len(key)})")
    return problems


def evict(http: httpx.Client, platform_url: str, token: str, key: str) -> int:
    """Один `POST {platform_url}/v1/test/evicting?prefix=<key>`, без повторов; возвращает код ответа.

    Решение по коду (0 ключей — не ошибка, 5xx — сообщить дежурному) принимает вызывающий.
    Вызывающий обязан передать httpx.Client без повторяющего транспорта (retry): повтор = второй Redis KEYS.
    Плохой ключ — `ValueError` до любого запроса.
    """
    problems = evict_problems(key)
    if problems:
        raise ValueError("; ".join(problems))
    response = http.post(f"{platform_url.rstrip('/')}/v1/test/evicting", params={"prefix": key},
                         headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT_S)
    return response.status_code
