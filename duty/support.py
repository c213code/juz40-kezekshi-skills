"""HTTPS-клиент машинного API Support (`/api/duty/*`). Синхронный: цикл зовёт его через потоки.

Тела — camelCase, как в Support (`src/lib/duty/answerBody.ts`). Параметры правки (`params`)
в Support не уходят: они остаются в файле правки на VM.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import httpx

from model import Answer, Task


class SupportError(Exception):
    """Support вернул ошибку или недоступен. `status` — код HTTP (None при сбое сети)."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class FixJob:
    """Задание процесса правок из `/api/duty/fixes/claim`."""
    id: str
    job: Literal["review", "execute", "rollback"]
    kind: Literal["sql", "evict"]
    expected_rows: int | None
    platform_user_id: str | None


class BadFixJob(Exception):
    """Support выдал задание правки, которое не разбирается. `fix_id` есть — задание уже забрано,
    ему нужен ответ-отказ, иначе оно зависнет в RUNNING/ROLLING_BACK."""

    def __init__(self, fix_id: str | None, job: object, problem: str):
        super().__init__(f"задание правки не разбирается: {problem}")
        self.fix_id, self.job = fix_id, job


class SupportClient:
    def __init__(self, base_url: str, token: str, http: httpx.Client):
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {token}"}
        self._http = http

    def _request(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            r = self._http.request(method, f"{self._base}{path}", headers=self._headers, **kw)
        except httpx.HTTPError as e:
            raise SupportError(f"{method} {path}: {type(e).__name__}") from e
        if r.status_code >= 400:
            raise SupportError(f"{method} {path}: HTTP {r.status_code}", r.status_code)
        return r

    def claim(self) -> Task | None:
        r = self._request("POST", "/api/duty/claim")
        if r.status_code == 204:
            return None
        d = r.json()
        return Task(id=d["id"], text=d["text"], chat_title=d.get("chatTitle") or "",
                    message_link=d.get("messageLink") or "", photos=list(d.get("photos") or []),
                    parent_task_id=d.get("parentTaskId"), case_ref=d.get("caseRef"),
                    session_id=d.get("sessionId"), kind=d.get("kind") or "chat")

    def answer(self, a: Answer) -> None:
        fix = None
        if a.fix is not None:  # без params: параметры правки только на VM
            fix = {"fixId": a.fix.fix_id, "scenarioId": a.fix.scenario_id, "outcome": a.fix.outcome,
                   "expectedRows": a.fix.expected_rows, "summary": a.fix.summary, "kind": a.fix.kind}
        body = {"taskId": a.task_id, "caseRef": a.case_ref, "chat": a.chat, "duty": a.duty,
                "reason": a.reason, "risk": a.risk, "flags": a.flags, "path": a.path,
                "scenarioId": a.scenario_id, "outcome": a.outcome, "fix": fix,
                "costUsd": a.cost_usd, "sessionId": a.session_id}
        self._request("POST", f"/api/duty/tasks/{quote(a.task_id, safe='')}/answer", json=body)

    def heartbeat(self) -> None:
        self._request("POST", "/api/duty/heartbeat")

    def feedback(self, after: str | None) -> tuple[list[dict], str | None]:
        r = self._request("GET", "/api/duty/feedback", params={"after": after} if after else None)
        d = r.json()
        return list(d.get("items") or []), d.get("next")

    def notify(self, to: Literal["duty", "owner"], text: str) -> None:
        self._request("POST", "/api/duty/notify", json={"to": to, "text": text})

    def photo(self, file_id: str, dest: Path) -> Path:
        """Скачивает фото в `dest`; при ошибке файла не остаётся."""
        r = self._request("GET", f"/api/duty/files/{quote(file_id, safe='')}")
        dest = Path(dest)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(r.content)
        tmp.replace(dest)
        return dest

    # --- процесс правок (экземпляр с токеном fixer) ---------------------------

    def claim_fix(self) -> FixJob | None:
        r = self._request("POST", "/api/duty/fixes/claim")
        if r.status_code == 204:
            return None
        try:
            d = r.json()
        except ValueError:
            raise SupportError("POST /api/duty/fixes/claim: ответ не JSON") from None
        fix_id = d.get("id") if isinstance(d, dict) else None
        try:
            expected = d.get("expectedRows")
            if expected is not None and (not isinstance(expected, int) or isinstance(expected, bool)):
                raise ValueError("expectedRows")
            user = d.get("platformUserId")
            if user is not None and not isinstance(user, str):
                raise ValueError("platformUserId")
            if not isinstance(fix_id, str) or not fix_id:
                raise ValueError("id")
            if d.get("job") not in ("review", "execute", "rollback") or d.get("kind") not in ("sql", "evict"):
                raise ValueError("job/kind")
            return FixJob(id=fix_id, job=d["job"], kind=d["kind"], expected_rows=expected,
                          platform_user_id=user or None)
        except (ValueError, AttributeError, TypeError) as e:
            raise BadFixJob(fix_id if isinstance(fix_id, str) else None,
                            d.get("job") if isinstance(d, dict) else None, str(e)) from None

    def post_review(self, fix_id: str, ok: bool, rows: int, warnings: list[str], refusal: str | None) -> None:
        self._request("POST", f"/api/duty/fixes/{quote(fix_id, safe='')}/review",
                      json={"ok": ok, "rows": rows, "warnings": list(warnings), "refusal": refusal})

    def post_result(self, fix_id: str, ok: bool, rows: int, verify_text: str, reason: str,
                    job: Literal["execute", "rollback"]) -> None:
        """`job` — какое задание было забрано: Support по нему решает DONE/FAILED/ROLLED_BACK."""
        self._request("POST", f"/api/duty/fixes/{quote(fix_id, safe='')}/result",
                      json={"job": job, "ok": ok, "rows": rows, "verifyText": verify_text, "reason": reason})
