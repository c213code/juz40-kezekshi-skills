"""Общие структуры данных исполнителя: задание, правка, ответ."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass
class Task:
    id: str
    text: str
    chat_title: str
    message_link: str
    photos: list[str]
    parent_task_id: str | None
    case_ref: str | None
    session_id: str | None
    kind: Literal["chat", "followup"]


@dataclass
class FixProposal:
    fix_id: str
    scenario_id: str
    outcome: int
    params: dict[str, str]
    expected_rows: int
    summary: str
    kind: Literal["sql", "evict"]


@dataclass
class Answer:
    task_id: str
    case_ref: str
    chat: str | None
    duty: str
    reason: str
    risk: str | None
    flags: list[str]
    path: Literal["scenario", "agent", "skip", "missing_contact"]
    scenario_id: str | None
    outcome: int | None
    fix: FixProposal | None
    cost_usd: float
    session_id: str | None
    # KEZEKSHI_FIXES=off: готовый SQL для дежурного. В тело ответа Support не
    # входит (там поле «Тебе» обрезается) — уходит отдельным сообщением через notify.
    manual_fix: str | None = None
