import asyncio
import json
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
import main  # noqa: E402
from journal_db import open_journal, record  # noqa: E402
from model import Answer  # noqa: E402
from pipeline import Deps  # noqa: E402
from support import SupportClient  # noqa: E402
from test_journal_db import mk_answer, mk_task  # noqa: E402
from test_support import TASK_JSON  # noqa: E402

FAST = dict(idle=0.01, heartbeat_every=0.02, feedback_every=0.02, backoff_start=0.01, backoff_max=0.02)


class Cfg:
    def __init__(self, d):
        self.cases_dir = Path(d) / "cases"
        self.journal_path = Path(d) / "journal.sqlite"
        self.fixes_dir = Path(d) / "fixes"
        self.agent_home = Path(d) / "agent-home"
        self.day_alert_usd, self.month_alert_usd = 5.0, 150.0
        self.cases_dir.mkdir()
        self.fixes_dir.mkdir()


class Server:
    """Фальшивый Support: очередь заданий и счётчики вызовов."""

    def __init__(self, tasks=(), fail_first=0, feedback=None, answer_statuses=()):
        self.answer_statuses, self.answer_attempts, self.notifications = list(answer_statuses), 0, []
        self.tasks, self.fail_first, self.calls = list(tasks), fail_first, []
        self.answers, self.feedback = [], feedback or []
        self.feedback_after = []
        self.photo_requests = []

    def __call__(self, r: httpx.Request):
        path = r.url.path
        self.calls.append(path)
        if path == "/api/duty/claim":
            if self.fail_first > 0:
                self.fail_first -= 1
                return httpx.Response(500)
            return httpx.Response(200, json=self.tasks.pop(0)) if self.tasks else httpx.Response(204)
        if path == "/api/duty/notify":
            self.notifications.append(json.loads(r.content))
            return httpx.Response(200, json={"ok": True})
        if path.endswith("/answer"):
            self.answer_attempts += 1
            self.answers.append(json.loads(r.content))
            if self.answer_statuses:
                st = self.answer_statuses.pop(0)
                if st >= 400:
                    return httpx.Response(st)
            return httpx.Response(200, json={"ok": True})
        if path == "/api/duty/heartbeat":
            return httpx.Response(200, json={"ok": True})
        if path == "/api/duty/feedback":
            self.feedback_after.append(r.url.params.get("after"))
            items, self.feedback = self.feedback, []
            return httpx.Response(200, json={"items": items, "next": "2026-12-12T11:00:00.000Z" if items else
                                             (r.url.params.get("after") or "2026-01-01T00:00:00.000Z")})
        if path.startswith("/api/duty/files/"):
            self.photo_requests.append(path)
            return httpx.Response(200, content=b"IMG")
        return httpx.Response(404)


class MainTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Cfg(self.tmp.name)
        self.journal = open_journal(self.cfg.journal_path)
        self.handled = []

        async def fake_handle(task, deps, photos=None):
            self.handled.append((task, [Path(p).read_bytes() for p in photos or []]))
            return Answer(task_id=task.id, case_ref="7", chat="ок", duty="разбор", reason="", risk=None, flags=[],
                          path="agent", scenario_id=None, outcome=None, fix=None, cost_usd=0.0, session_id=None)
        self.fake_handle = fake_handle

    def deps(self):
        return Deps(cfg=self.cfg, client=None, scenarios={}, index="", execute=None, journal=self.journal,
                    agent=None, now=lambda: datetime(2026, 12, 12, tzinfo=timezone.utc))

    async def run_until(self, server, cond, timeout=3.0, **extra):
        support = SupportClient("https://s.example.com", "tok", httpx.Client(transport=httpx.MockTransport(server)))
        stop = asyncio.Event()
        t = asyncio.create_task(main.loop(self.deps(), support, stop, handle=self.fake_handle, **{**FAST, **extra}))
        for _ in range(int(timeout / 0.01)):
            if cond():
                break
            await asyncio.sleep(0.01)
        stop.set()
        await asyncio.wait_for(t, 2)

    async def test_task_handled_and_answered(self):
        s = Server([TASK_JSON])
        await self.run_until(s, lambda: s.answers)
        self.assertEqual([t.id for t, _ in self.handled], ["t1"])
        self.assertEqual(s.answers[0]["taskId"], "t1")

    async def test_manual_fix_sent_after_answer(self):
        async def with_sql(task, deps, photos=None):
            a = await self.fake_handle(task, deps, photos)
            a.manual_fix = "UPDATE progresses SET status = 'X' WHERE id = 'p1';"
            return a
        s = Server([TASK_JSON])
        support = SupportClient("https://s.example.com", "tok", httpx.Client(transport=httpx.MockTransport(s)))
        stop = asyncio.Event()
        t = asyncio.create_task(main.loop(self.deps(), support, stop, handle=with_sql, **FAST))
        for _ in range(200):
            if s.notifications:
                break
            await asyncio.sleep(0.01)
        stop.set()
        await asyncio.wait_for(t, 2)
        self.assertEqual(len(s.answers), 1)
        self.assertNotIn("manual", json.dumps(s.answers[0]))
        self.assertEqual(s.notifications[0]["to"], "duty")
        self.assertIn("WHERE id = 'p1'", s.notifications[0]["text"])

    def test_manual_fix_never_truncated(self):
        a = Answer(task_id="t", case_ref="7", chat=None, duty="", reason="", risk=None, flags=[], path="scenario",
                   scenario_id=None, outcome=None, fix=None, cost_usd=0.0, session_id=None,
                   manual_fix="SELECT 1;" * 600)
        task = SimpleNamespace(chat_title="Кураторы", message_link="https://t.me/c/1/2")
        text = main.manual_fix_message(task, a)
        self.assertLessEqual(len(text), main.NOTIFY_MAX)
        self.assertNotIn("SELECT 1;", text)
        self.assertIn("answer.md", text)

    async def test_loop_survives_500(self):
        s = Server([TASK_JSON], fail_first=3)
        await self.run_until(s, lambda: s.answers)
        self.assertEqual(len(s.answers), 1)

    async def test_heartbeat_independent_of_slow_task(self):
        async def slow(task, deps, photos=None):
            await asyncio.sleep(0.3)
            return await self.fake_handle(task, deps, photos)
        s = Server([TASK_JSON])
        support = SupportClient("https://s.example.com", "tok", httpx.Client(transport=httpx.MockTransport(s)))
        stop = asyncio.Event()
        t = asyncio.create_task(main.loop(self.deps(), support, stop, handle=slow, **FAST))
        await asyncio.sleep(0.2)
        beats = s.calls.count("/api/duty/heartbeat")
        stop.set()
        await asyncio.wait_for(t, 2)
        self.assertGreaterEqual(beats, 3)  # задание ещё идёт, а отметки приходят

    async def test_photos_downloaded_max3_and_cleaned(self):
        task = {**TASK_JSON, "photos": ["a", "b", "c", "d"]}
        s = Server([task])
        await self.run_until(s, lambda: s.answers)
        self.assertEqual(len(s.photo_requests), 3)
        self.assertEqual(self.handled[0][1], [b"IMG"] * 3)
        self.assertEqual(list(self.cfg.cases_dir.iterdir()), [])  # временная папка убрана

    async def test_photo_failure_does_not_block_task(self):
        s = Server([{**TASK_JSON, "photos": ["a"]}])
        orig = s.__call__
        s2 = lambda r: httpx.Response(500) if r.url.path.startswith("/api/duty/files/") else orig(r)  # noqa: E731
        await self.run_until(s2, lambda: s.answers)
        self.assertEqual(self.handled[0][1], [])

    async def test_feedback_sets_action_and_final_txt(self):
        record(self.journal, mk_answer("t1"), mk_task("t1"), datetime(2026, 12, 12, tzinfo=timezone.utc), 1.0, [], {})
        case = self.cfg.cases_dir / "7"
        case.mkdir()
        s = Server([TASK_JSON], feedback=[])
        # сначала обработка (запомнит t1 → 7), потом приходит отметка
        await self.run_until(s, lambda: s.answers)
        s.feedback = [{"taskId": "t1", "action": "sent_edited", "finalText": "итог"}]
        await self.run_until(s, lambda: (case / "final.txt").exists() and not s.feedback)
        self.assertEqual((case / "final.txt").read_text(encoding="utf-8"), "итог")
        row = self.journal.execute("SELECT duty_action FROM cases WHERE task_id='t1'").fetchone()
        self.assertEqual(row[0], "sent_edited")

    async def test_feedback_unknown_task_skipped_and_cursor_saved(self):
        s = Server(feedback=[{"taskId": "nope", "action": "self", "finalText": None}])
        await self.run_until(s, lambda: (self.cfg.journal_path.with_name("feedback_cursor.txt")).exists())
        self.assertEqual(self.cfg.journal_path.with_name("feedback_cursor.txt").read_text().strip(),
                         "2026-12-12T11:00:00.000Z")

    async def test_answer_409_is_done_without_retry(self):
        s = Server([TASK_JSON], answer_statuses=[409])
        await self.run_until(s, lambda: s.answers)
        await asyncio.sleep(0.1)
        self.assertEqual(s.answer_attempts, 1)
        self.assertEqual(s.notifications, [])

    async def test_answer_other_4xx_not_retried_and_duty_notified(self):
        s = Server([TASK_JSON], answer_statuses=[400, 200, 200])
        await self.run_until(s, lambda: s.notifications)
        self.assertEqual(s.answer_attempts, 1)
        self.assertEqual(s.notifications[0]["to"], "duty")
        self.assertIn(TASK_JSON["messageLink"], s.notifications[0]["text"])

    async def test_answer_5xx_retried_then_lost_notifies(self):
        s = Server([TASK_JSON], answer_statuses=[500, 500, 500])
        await self.run_until(s, lambda: s.notifications)
        self.assertEqual(s.answer_attempts, main.ANSWER_ATTEMPTS)
        self.assertIn("Агент не смог отправить разбор", s.notifications[0]["text"])

    async def test_5xx_then_ok_no_notification(self):
        s = Server([TASK_JSON], answer_statuses=[500])
        await self.run_until(s, lambda: s.answer_attempts >= 2)
        await asyncio.sleep(0.1)
        self.assertEqual(s.notifications, [])

    async def test_handle_timeout_posts_executor_timeout_answer(self):
        async def hang(task, deps, photos=None):
            await asyncio.sleep(30)
        self.fake_handle = hang
        s = Server([TASK_JSON])
        await self.run_until(s, lambda: s.answers, handle_timeout=0.05)
        a = s.answers[0]
        self.assertIsNone(a["chat"])
        self.assertEqual(a["flags"], ["executor_timeout"])
        self.assertEqual(a["taskId"], "t1")
        self.assertNotEqual(a["path"], "skip")
        self.assertEqual(a["path"], "agent")

    async def test_handle_timeout_followup_keeps_case_ref(self):
        async def hang(task, deps, photos=None):
            await asyncio.sleep(30)
        self.fake_handle = hang
        s = Server([dict(TASK_JSON, kind="followup", parentTaskId="t0", caseRef="17")])
        await self.run_until(s, lambda: s.answers, handle_timeout=0.05)
        self.assertEqual(s.answers[0]["caseRef"], "17")
        self.assertEqual(s.answers[0]["path"], "agent")

    async def test_feedback_bad_item_does_not_block_cursor_or_others(self):
        record(self.journal, mk_answer("t1"), mk_task("t1"), datetime(2026, 12, 12, tzinfo=timezone.utc), 1.0, [], {})
        s = Server(feedback=[{"taskId": "t1", "action": "self", "finalText": None}, "мусор",
                             {"taskId": ["x"], "action": "self"}])
        cur = self.cfg.journal_path.with_name("feedback_cursor.txt")
        await self.run_until(s, lambda: cur.exists())
        self.assertEqual(cur.read_text().strip(), "2026-12-12T11:00:00.000Z")
        self.assertFalse(cur.with_name(cur.name + ".tmp").exists())
        row = self.journal.execute("SELECT duty_action FROM cases WHERE task_id='t1'").fetchone()
        self.assertEqual(row[0], "self")

    async def test_cursor_used_on_restart(self):
        self.cfg.journal_path.with_name("feedback_cursor.txt").write_text("2026-12-12T08:00:00.000Z\n")
        s = Server()
        await self.run_until(s, lambda: s.feedback_after)
        self.assertEqual(s.feedback_after[0], "2026-12-12T08:00:00.000Z")


class FakeSupport:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def notify(self, to, text):
        if self.fail:
            raise RuntimeError("нет сети")
        self.sent.append((to, text))


def utc(day, hour, minute=0, month=12):
    """Время в Алматы (UTC+5) -> aware UTC. 2026-12-14 — понедельник."""
    return datetime(2026, month, day, hour, minute, tzinfo=timezone(timedelta(hours=5))).astimezone(timezone.utc)


class SchedulerTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = Cfg(self.tmp.name)
        self.journal = open_journal(self.cfg.journal_path)
        self.deps = Deps(cfg=self.cfg, client=None, scenarios={}, index="", execute=None, journal=self.journal,
                         agent=None, now=lambda: utc(12, 12))
        self.support = FakeSupport()
        self.sent: set[str] = set()
        record(self.journal, mk_answer("t1"), mk_task("t1"), utc(12, 10), 1.0, [], {})

    async def tick(self, now, last=None, support=None):
        return await main.scheduler_tick(self.deps, support or self.support, now, self.sent, last)

    def to(self, who):
        return [t for w, t in self.support.sent if w == who]

    async def test_evening_report_at_18_once(self):
        await self.tick(utc(12, 17, 59))
        self.assertEqual(self.to("duty"), [])
        await self.tick(utc(12, 18, 0))
        await self.tick(utc(12, 18, 30))
        self.assertEqual(len(self.to("duty")), 1)
        self.assertIn("Случаев: 1", self.to("duty")[0])

    async def test_evening_not_resent_after_restart(self):
        await self.tick(utc(12, 18, 0))
        self.sent = main._load_sent(main._state_path(self.deps))  # «перезапуск»
        await self.tick(utc(12, 19, 0))
        self.assertEqual(len(self.to("duty")), 1)

    async def test_evening_skipped_on_empty_day(self):
        await self.tick(utc(13, 18, 0))
        self.assertEqual(self.to("duty"), [])
        await self.tick(utc(13, 19, 0))
        self.assertEqual(self.to("duty"), [])

    async def test_weekly_monday_9_to_owner(self):
        await self.tick(utc(14, 8, 59))
        self.assertEqual(self.to("owner"), [])
        await self.tick(utc(14, 9, 0))
        await self.tick(utc(14, 9, 40))
        self.assertEqual(len(self.to("owner")), 1)
        self.assertIn("Сводка", self.to("owner")[0])

    async def test_weekly_not_on_other_days(self):
        await self.tick(utc(13, 10, 0))  # воскресенье
        self.assertEqual(self.to("owner"), [])

    async def test_cost_alert_to_owner_once_per_day(self):
        record(self.journal, mk_answer("big", cost=9.0), mk_task("big"), utc(12, 11), 1.0, [], {})
        last = await self.tick(utc(12, 12, 0))
        self.assertEqual(len(self.to("owner")), 1)
        self.assertEqual(last, utc(12, 12, 0))
        await self.tick(utc(12, 12, 11), last)
        self.assertEqual(len(self.to("owner")), 1)

    async def test_cost_checked_every_10_minutes(self):
        last = await self.tick(utc(12, 12, 0))
        record(self.journal, mk_answer("big", cost=9.0), mk_task("big"), utc(12, 12, 1), 1.0, [], {})
        last = await self.tick(utc(12, 12, 5), last)  # рано
        self.assertEqual(self.to("owner"), [])
        await self.tick(utc(12, 12, 10), last)
        self.assertEqual(len(self.to("owner")), 1)

    async def test_failed_send_retried_next_tick(self):
        record(self.journal, mk_answer("big", cost=9.0), mk_task("big"), utc(12, 11), 1.0, [], {})
        await self.tick(utc(12, 18, 0), support=FakeSupport(fail=True))
        self.assertEqual(self.sent & {"evening:2026-12-12"}, set())
        self.assertFalse(any(k.startswith("cost-") for k in self.sent))
        await self.tick(utc(12, 18, 30))
        self.assertEqual(len(self.to("duty")), 1)
        self.assertEqual(len(self.to("owner")), 1)

    async def test_cleanup_daily_removes_old_case(self):
        old = self.cfg.cases_dir / "55"
        old.mkdir()
        t = (utc(12, 12) - timedelta(days=40)).timestamp()
        os.utime(old, (t, t))
        await self.tick(utc(12, 12))
        self.assertFalse(old.exists())
        self.assertIn("cleanup:2026-12-12", self.sent)

    async def test_cleanup_prunes_agent_home_and_case_index(self):
        home = self.cfg.agent_home / "projects" / "p"
        home.mkdir(parents=True)
        transcript = home / "s.jsonl"
        transcript.write_text("{}")
        t = (utc(12, 12) - timedelta(days=40)).timestamp()
        os.utime(transcript, (t, t))
        (self.cfg.cases_dir / "7").mkdir()
        idx = self.cfg.journal_path.with_name("case_index.jsonl")
        idx.write_text("\n".join([
            json.dumps({"taskId": "old", "caseRef": "1", "at": "2026-10-01T00:00:00+00:00"}),
            json.dumps({"taskId": "new", "caseRef": "2", "at": "2026-12-10T00:00:00+00:00"}),
            json.dumps({"taskId": "legacy-gone", "caseRef": "3"}),
            json.dumps({"taskId": "legacy-kept", "caseRef": "7"}),
        ]) + "\n")
        await self.tick(utc(12, 12))
        self.assertFalse(transcript.exists())
        kept = [json.loads(x)["taskId"] for x in idx.read_text().splitlines()]
        self.assertEqual(kept, ["new", "legacy-kept"])

    def test_remember_case_writes_timestamp(self):
        main._remember_case(self.deps, {}, "t9", "12")
        line = self.cfg.journal_path.with_name("case_index.jsonl").read_text().splitlines()[-1]
        self.assertEqual(json.loads(line)["at"], utc(12, 12).isoformat())

    async def test_long_report_truncated_before_notify(self):
        from unittest import mock
        with mock.patch("main.reports.weekly_summary", return_value="я" * 5000):
            await self.tick(utc(14, 9, 30))
        sent = self.to("owner")
        self.assertEqual(len(sent), 1)
        self.assertLessEqual(len(sent[0]), 3900)
        self.assertTrue(sent[0].endswith("…"))

    async def test_old_state_keys_pruned(self):
        self.sent.update({"evening:2026-09-01", "cost-month:2026-09", "evening:2026-12-01", "cost-month:2026-11"})
        await self.tick(utc(12, 12))
        self.assertNotIn("evening:2026-09-01", self.sent)
        self.assertNotIn("cost-month:2026-09", self.sent)
        self.assertIn("evening:2026-12-01", self.sent)
        self.assertIn("cost-month:2026-11", self.sent)

    async def test_scheduler_runs_inside_loop(self):
        s = Server()
        support = SupportClient("https://s.example.com", "tok", httpx.Client(transport=httpx.MockTransport(s)))
        deps = Deps(cfg=self.cfg, client=None, scenarios={}, index="", execute=None, journal=self.journal,
                    agent=None, now=lambda: utc(12, 18, 5))
        stop = asyncio.Event()
        t = asyncio.create_task(main.loop(deps, support, stop, schedule_every=0.02, **FAST))
        for _ in range(300):
            if s.notifications:
                break
            await asyncio.sleep(0.01)
        stop.set()
        await asyncio.wait_for(t, 2)
        self.assertEqual(s.notifications[0]["to"], "duty")
        self.assertTrue(main._state_path(deps).exists())


class BuildDepsTest(unittest.TestCase):
    def test_build_deps_makes_no_connections(self):
        from test_agent_tools import make_cfg
        repo = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryDirectory() as d:
            cfg = make_cfg(Path(d), repo_root=repo, ro_dsn="postgresql://ro:x@127.0.0.1:1/none")
            deps = main.build_deps(cfg)  # недоступный адрес: упало бы, если бы подключались
            self.assertTrue(deps.scenarios)
            self.assertTrue(deps.index)
            self.assertTrue(callable(deps.execute))
            self.assertTrue(cfg.journal_path.exists())
            deps.journal.close()


if __name__ == "__main__":
    unittest.main()
