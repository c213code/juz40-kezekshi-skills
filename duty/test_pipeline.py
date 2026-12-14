import asyncio
import json
import re
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from agent import AgentResult  # noqa: E402
from agent_tools import ToolLog  # noqa: E402
from fixture_format import load_fixture  # noqa: E402
from journal_db import open_journal  # noqa: E402
from model import Task  # noqa: E402
from pipeline import Deps, handle  # noqa: E402
from run_scenario import MISSING_CONTACT  # noqa: E402
from scenario import load_all  # noqa: E402
from test_agent_tools import make_cfg  # noqa: E402
from triage import build_index  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
SCENARIOS = {s.id: s for s in load_all(REPO / "kezekshi" / "references" / "scenarios")}
FIXTURE = load_fixture(REPO / "eval" / "scenarios" / "lesson-locked" / "3-ps-zero.yaml")
NOW = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
FIX_KEYS = {"scenario_id", "outcome", "params", "expected_rows", "results", "case_ref"}


def usage(i=1000, o=100):
    return SimpleNamespace(input_tokens=i, output_tokens=o,
                           cache_read_input_tokens=0, cache_creation_input_tokens=0)


class FakeClient:
    """Сортировка — по заданным is_request/scenario_id; выравнивание возвращает текст как есть."""

    def __init__(self, is_request=True, scenario_id=None, polish_text=None):
        self.is_request, self.scenario_id, self.polish_text = is_request, scenario_id, polish_text
        self.parse_calls, self.create_calls = [], []
        self.messages = self

    def parse(self, **kwargs):
        self.parse_calls.append(kwargs)
        out = SimpleNamespace(is_request=self.is_request, scenario_id=self.scenario_id)
        return SimpleNamespace(parsed_output=out, usage=usage())

    def create(self, **kwargs):
        self.create_calls.append(kwargs)
        user = kwargs["messages"][0]["content"]
        filled = re.search(r"<ответ>\n(.*)\n</ответ>", user, re.S).group(1)
        text = self.polish_text if self.polish_text is not None else filled
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)],
                               stop_reason="end_turn", usage=usage())


def fixture_executor(results):
    def execute(query_id, params):
        return results[query_id]
    return execute


class StubAgent:
    def __init__(self, result=None, error=None):
        self.calls = []
        self.result, self.error = result, error

    async def __call__(self, cfg, task, case_dir, hint, resume):
        self.calls.append(dict(task=task, case_dir=case_dir, hint=hint, resume=resume))
        if self.error:
            raise self.error
        return self.result or agent_result()


def agent_result(**over):
    log = ToolLog()
    log.add("mcp__duty__run_query", True)
    log.query_ids.append("student-by-contact")
    base = dict(chat="Оқушының доступы ашылды.", duty="ничего не нужно", reason="проверил группу",
                confirmed=True, cost_usd=0.12, session_id="sess-1", stopped=None, tool_log=log)
    base.update(over)
    return AgentResult(**base)


def make_task(text, **over):
    base = dict(id="t1", text=text, chat_title="Кураторы", message_link="https://t.me/c/1/2",
                photos=[], parent_task_id=None, case_ref=None, session_id=None, kind="chat")
    base.update(over)
    return Task(**base)


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cfg = make_cfg(root)
        self.journal = open_journal(root / "journal.sqlite")
        self.addCleanup(self.journal.close)
        self.addCleanup(self.tmp.cleanup)

    def deps(self, client, agent=None, execute=None):
        return Deps(cfg=self.cfg, client=client, scenarios=SCENARIOS,
                    index=build_index(list(SCENARIOS.values())),
                    execute=execute or fixture_executor(FIXTURE.results), journal=self.journal,
                    agent=agent or StubAgent(), now=lambda: NOW)

    def run_handle(self, task, deps, **kw):
        return asyncio.run(handle(task, deps, **kw))

    def test_fixture_outcome_and_fix_file(self):
        agent = StubAgent()
        deps = self.deps(FakeClient(scenario_id="lesson-locked"), agent)
        answer = self.run_handle(make_task(FIXTURE.text), deps)
        self.assertEqual(answer.path, "scenario")
        self.assertEqual(answer.outcome, FIXTURE.expect["outcome"])
        self.assertEqual(answer.scenario_id, "lesson-locked")
        self.assertIn("№1 ПРАКТИКАЛЫҚ САБАҚ", answer.chat)
        self.assertEqual(agent.calls, [])
        fix = answer.fix
        self.assertIsNotNone(fix)
        self.assertEqual(fix.kind, "sql")
        self.assertEqual(fix.params, {"progress_id": "p1", "student_id": "s1"})
        self.assertEqual(fix.expected_rows, 1)
        self.assertEqual(fix.summary, "ПС SUCCESS с баллом 0 (5-02)")
        path = self.cfg.fixes_dir / f"{fix.fix_id}.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(set(data), FIX_KEYS)
        self.assertEqual(data["outcome"], 3)
        self.assertEqual(data["case_ref"], answer.case_ref)
        self.assertEqual(data["results"]["student"][0]["id"], "s1")
        case_dir = self.cfg.cases_dir / answer.case_ref
        for name in ("task.json", "answer.md", "results.json"):
            self.assertTrue((case_dir / name).is_file(), name)
        row = self.journal.execute(
            "SELECT path, scenario_id, outcome, queries, risk, fix_status, costs FROM cases"
        ).fetchone()
        self.assertEqual(row[:3], ("scenario", "lesson-locked", 3))
        self.assertEqual(json.loads(row[3]), ["student-by-contact", "lessons-locks-state"])
        self.assertEqual((row[4], row[5]), ("data", "proposed"))
        self.assertEqual(set(json.loads(row[6])), {"claude-haiku-5-5", "claude-sonnet-5-5"})

    def test_polish_rejected_flag(self):
        deps = self.deps(FakeClient(scenario_id="lesson-locked", polish_text="совсем другое"))
        answer = self.run_handle(make_task(FIXTURE.text), deps)
        self.assertIn("polish_rejected", answer.flags)
        self.assertIn("№1 ПРАКТИКАЛЫҚ САБАҚ", answer.chat)

    def test_two_contacts_goes_to_agent(self):
        agent = StubAgent()
        deps = self.deps(FakeClient(scenario_id="lesson-locked"), agent)
        text = "a@example.com b@example.com пс үшін 0 балл қойылып кеткен"
        answer = self.run_handle(make_task(text), deps)
        self.assertEqual(answer.path, "agent")
        self.assertEqual(len(agent.calls), 1)
        self.assertIn("неоднозначный контакт", agent.calls[0]["hint"])
        self.assertIsNone(agent.calls[0]["resume"])

    def test_missing_contact(self):
        deps = self.deps(FakeClient(scenario_id="lesson-locked"))
        answer = self.run_handle(make_task("пс үшін 0 балл қойылып кеткен"), deps)
        self.assertEqual(answer.path, "missing_contact")
        self.assertEqual(answer.chat, MISSING_CONTACT)

    def test_no_scenario_goes_to_agent(self):
        agent = StubAgent()
        answer = self.run_handle(make_task("что-то странное"), self.deps(FakeClient(), agent))
        self.assertEqual(answer.path, "agent")
        self.assertEqual(answer.chat, "Оқушының доступы ашылды.")
        self.assertEqual(answer.session_id, "sess-1")
        self.assertAlmostEqual(answer.cost_usd, 0.12 + 0.0001 + 0.00005)
        queries = json.loads(self.journal.execute("SELECT queries FROM cases").fetchone()[0])
        self.assertIn("student-by-contact", queries)

    def test_skip_thanks(self):
        agent = StubAgent()
        answer = self.run_handle(make_task("рахмет!"), self.deps(FakeClient(is_request=False), agent))
        self.assertEqual(answer.path, "skip")
        self.assertIsNone(answer.chat)
        self.assertEqual(answer.duty, "не обращение")
        self.assertEqual(agent.calls, [])

    def test_agent_unconfirmed_flag(self):
        agent = StubAgent(agent_result(confirmed=False))
        answer = self.run_handle(make_task("что-то странное"), self.deps(FakeClient(), agent))
        self.assertIn("unconfirmed", answer.flags)

    def test_budget_stop_has_no_chat(self):
        agent = StubAgent(agent_result(chat=None, stopped="error_max_budget_usd",
                                       duty="Агент остановился (error_max_budget_usd), разбери сам"))
        answer = self.run_handle(make_task("что-то странное"), self.deps(FakeClient(), agent))
        self.assertIsNone(answer.chat)
        self.assertIn("agent_stopped:error_max_budget_usd", answer.flags)
        self.assertIn("разбери сам", answer.duty)
        self.assertIn("student-by-contact", answer.duty)

    def test_followup_resumes_session(self):
        client = FakeClient()
        agent = StubAgent()
        task = make_task("вот почта a@example.com", kind="followup", session_id="sess-0",
                         parent_task_id="t0")
        self.run_handle(task, self.deps(client, agent))
        self.assertEqual(agent.calls[0]["resume"], "sess-0")
        self.assertEqual(client.parse_calls, [])

    def test_followup_scenario_joins_parent_texts(self):
        deps = self.deps(FakeClient(scenario_id="lesson-locked"))
        first = self.run_handle(make_task("пс үшін 0 балл қойылып кеткен"), deps)
        self.assertEqual(first.path, "missing_contact")
        task = make_task("a@example.com", id="t2", kind="followup", parent_task_id="t1",
                         case_ref=first.case_ref)
        answer = self.run_handle(task, deps)
        self.assertEqual(answer.case_ref, first.case_ref)
        self.assertEqual((answer.path, answer.outcome), ("scenario", 3))

    def test_followup_never_skipped(self):
        agent = StubAgent()
        task = make_task("ну что там?", kind="followup", parent_task_id="t0")
        answer = self.run_handle(task, self.deps(FakeClient(is_request=False), agent))
        self.assertNotEqual(answer.path, "skip")
        self.assertEqual(len(agent.calls), 1)

    def test_mass_counts_distinct_incidents(self):
        deps = self.deps(FakeClient(scenario_id="lesson-locked"))
        first = self.run_handle(make_task("пс үшін 0 балл қойылып кеткен"), deps)
        # продолжение того же инцидента и повтор того же задания — не массовость
        task = make_task("ещё раз посмотрите", id="t2", kind="followup", parent_task_id="t1",
                         case_ref=first.case_ref)
        self.run_handle(task, deps)
        answer = self.run_handle(task, deps)
        self.assertEqual(answer.path, "missing_contact")
        self.assertIsNone(answer.risk)
        # три разных задания за час — массовость
        for i in (3, 4):
            last = self.run_handle(make_task("пс үшін 0 балл", id=f"t{i}"), deps)
        self.assertEqual(last.risk, "mass")

    def test_blocking_calls_off_event_loop(self):
        import threading
        main = threading.get_ident()
        seen = {}
        client = FakeClient(scenario_id="lesson-locked")
        parse, create = client.parse, client.create
        client.parse = lambda **kw: (seen.setdefault("triage", threading.get_ident()), parse(**kw))[1]
        client.create = lambda **kw: (seen.setdefault("polish", threading.get_ident()), create(**kw))[1]
        base = fixture_executor(FIXTURE.results)

        def execute(q, p):
            seen.setdefault("run", threading.get_ident())
            return base(q, p)
        self.run_handle(make_task(FIXTURE.text), self.deps(client, execute=execute))
        self.assertEqual(set(seen), {"triage", "polish", "run"})
        self.assertNotIn(main, seen.values())

    def test_fixes_off_gives_manual_sql_instead_of_button(self):
        import dataclasses
        self.cfg = dataclasses.replace(self.cfg, fixes_enabled=False)
        deps = self.deps(FakeClient(scenario_id="lesson-locked"))
        answer = self.run_handle(make_task(FIXTURE.text), deps)
        self.assertEqual(answer.path, "scenario")
        self.assertIsNone(answer.fix)
        self.assertFalse(any(self.cfg.fixes_dir.glob("*.json")) if self.cfg.fixes_dir.exists() else False)
        self.assertIn("Правка вручную", answer.duty)
        sql = answer.manual_fix
        self.assertIn("'p1'", sql)
        self.assertIn("'s1'", sql)
        self.assertNotIn(":progress_id", sql)
        self.assertIn("ожидается строк: 1", sql)
        md = (self.cfg.cases_dir / answer.case_ref / "answer.md").read_text(encoding="utf-8")
        self.assertIn("'p1'", md)

    def test_fix_file_removed_on_failure(self):
        deps = self.deps(FakeClient(scenario_id="lesson-locked"))
        self.journal.close()  # запись в журнал упадёт после сборки правки
        answer = self.run_handle(make_task(FIXTURE.text), deps)
        self.assertEqual(answer.flags, ["executor_error"])
        self.assertEqual(list(self.cfg.fixes_dir.glob("*.json")) if self.cfg.fixes_dir.exists() else [], [])

    def test_summary_cuts_at_sentence_end(self):
        from pipeline import _summary
        self.assertEqual(_summary("Сбой в v1.2 модуле. Дальше текст"), "Сбой в v1.2 модуле")
        self.assertEqual(_summary("Проверь оплату! Потом группу"), "Проверь оплату")
        self.assertEqual(len(_summary("а" * 300)), 120)

    def test_password_line_in_duty(self):
        agent = StubAgent()
        text = "a@example.com пароль: Balausa10 кіре алмай жатыр"
        answer = self.run_handle(make_task(text), self.deps(FakeClient(), agent))
        self.assertIn("password", answer.flags)
        self.assertIn("в обращении пароль: посоветуй сменить", answer.duty)

    def test_photos_paths_go_to_agent(self):
        agent = StubAgent()
        photo = Path(self.tmp.name) / "p1.jpg"
        photo.write_bytes(b"IMG")
        answer = self.run_handle(make_task("что-то странное"), self.deps(FakeClient(), agent), photos=[photo])
        copied = self.cfg.cases_dir / answer.case_ref / "photos" / "p1.jpg"
        self.assertEqual(copied.read_bytes(), b"IMG")
        self.assertEqual(agent.calls[0]["task"].photos, [str(copied)])
        self.assertNotIn(str(photo), agent.calls[0]["task"].text)

    def test_exception_becomes_answer(self):
        agent = StubAgent(error=ConnectionError("транспорт SDK"))
        answer = self.run_handle(make_task("что-то странное"), self.deps(FakeClient(), agent))
        self.assertEqual(answer.path, "agent")
        self.assertIsNone(answer.chat)
        self.assertEqual(answer.duty, "ошибка исполнителя: ConnectionError")
        self.assertEqual(answer.flags, ["executor_error"])
        self.assertTrue((self.cfg.cases_dir / answer.case_ref).is_dir())
        row = self.journal.execute("SELECT flags FROM cases WHERE task_id = 't1'").fetchone()
        self.assertEqual(json.loads(row[0]), ["executor_error"])

    def test_triage_exception_becomes_answer(self):
        client = FakeClient()
        client.parse = lambda **kw: (_ for _ in ()).throw(RuntimeError("сеть"))
        answer = self.run_handle(make_task("что-то"), self.deps(client))
        self.assertEqual(answer.flags, ["executor_error"])
        self.assertEqual(answer.duty, "ошибка исполнителя: RuntimeError")

    def test_timeout_cancellation_is_journaled_and_reraised(self):
        class Hang:
            async def __call__(self, cfg, task, case_dir, hint, resume):
                await asyncio.sleep(30)

        async def go():
            deps = self.deps(FakeClient(), Hang())
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(handle(make_task("что-то странное"), deps), timeout=0.2)

        asyncio.run(go())
        row = self.journal.execute("SELECT flags FROM cases WHERE task_id = 't1'").fetchone()
        self.assertEqual(json.loads(row[0]), ["executor_timeout"])
        cost = self.journal.execute("SELECT cost_usd FROM cases WHERE task_id = 't1'").fetchone()[0]
        self.assertGreater(cost, 0)  # цена сортировки уже потрачена


if __name__ == "__main__":
    unittest.main()
