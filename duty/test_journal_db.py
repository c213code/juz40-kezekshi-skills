import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from journal_db import open_journal, record, same_scenario_last_hour, set_action, share_as_is, spend  # noqa: E402
from model import Answer, FixProposal, Task  # noqa: E402

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def mk_task(tid="t1"):
    return Task(id=tid, text="секретный текст обращения", chat_title="Чат 1", message_link="https://t.me/c/1/2",
                photos=[], parent_task_id=None, case_ref=None, session_id=None, kind="chat")


def mk_answer(tid="t1", scenario="s1", cost=0.01, fix=None):
    return Answer(task_id=tid, case_ref="c", chat="текст ответа куратору", duty="разбор для дежурного",
                  reason="причина", risk="low", flags=["f1"], path="scenario", scenario_id=scenario,
                  outcome=2, fix=fix, cost_usd=cost, session_id=None)


def add(conn, tid, minutes_ago, scenario="s1", cost=0.01, action=None):
    record(conn, mk_answer(tid, scenario, cost), mk_task(tid), NOW - timedelta(minutes=minutes_ago),
           1.5, ["q1", "tool:x"], {"haiku": cost})
    if action:
        set_action(conn, tid, action)


class JournalTest(unittest.TestCase):
    def setUp(self):
        self.conn = open_journal(Path(":memory:"))

    def test_record_has_no_text_columns(self):
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(cases)")}
        for bad in ("text", "chat", "duty", "reason", "answer", "final"):
            self.assertNotIn(bad, cols)
        add(self.conn, "t1", 5)
        row = self.conn.execute("SELECT * FROM cases").fetchone()
        dump = json.dumps([str(v) for v in row], ensure_ascii=False)
        self.assertNotIn("секретный", dump)
        self.assertNotIn("текст ответа", dump)

    def test_record_fields(self):
        fix = FixProposal("f", "s1", 2, {}, 1, "s", "sql")
        record(self.conn, mk_answer(fix=fix), mk_task(), NOW, 2.5, ["q1"], {"sonnet": 0.02, "haiku": 0.01})
        r = self.conn.execute("SELECT * FROM cases").fetchone()
        d = dict(zip([c[0] for c in self.conn.execute("SELECT * FROM cases").description], r))
        self.assertEqual(d["scenario_id"], "s1")
        self.assertEqual(d["outcome"], 2)
        self.assertEqual(json.loads(d["queries"]), ["q1"])
        self.assertEqual(json.loads(d["flags"]), ["f1"])
        self.assertEqual(json.loads(d["costs"]), {"sonnet": 0.02, "haiku": 0.01})
        self.assertEqual(d["latency_s"], 2.5)
        self.assertIsNone(d["duty_action"])
        self.assertEqual(d["fix_status"], "proposed")

    def test_reopen_file_keeps_data(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "j.sqlite"
            c = open_journal(p)
            add(c, "t1", 1)
            c.close()
            c = open_journal(p)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM cases").fetchone()[0], 1)

    def test_record_twice_keeps_action(self):
        add(self.conn, "t1", 5, action="sent_as_is")
        add(self.conn, "t1", 5)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT duty_action FROM cases").fetchone()[0], "sent_as_is")

    def test_same_scenario_last_hour_window(self):
        add(self.conn, "a", 10)
        add(self.conn, "b", 59)
        add(self.conn, "c", 61)
        add(self.conn, "d", 5, scenario="other")
        self.assertEqual(same_scenario_last_hour(self.conn, "s1", NOW), 2)

    def test_same_scenario_last_hour_exclude(self):
        add(self.conn, "a", 10)
        add(self.conn, "b", 20)
        add(self.conn, "c", 30)
        self.assertEqual(same_scenario_last_hour(self.conn, "s1", NOW, exclude=["a", "b", None]), 1)
        self.assertEqual(same_scenario_last_hour(self.conn, "s1", NOW, exclude=[]), 3)

    def test_window_with_other_timezone(self):
        tz5 = timezone(timedelta(hours=5))
        record(self.conn, mk_answer("a"), mk_task("a"), (NOW - timedelta(minutes=30)).astimezone(tz5), 1, [], {})
        record(self.conn, mk_answer("b"), mk_task("b"), (NOW - timedelta(minutes=90)).astimezone(tz5), 1, [], {})
        self.assertEqual(same_scenario_last_hour(self.conn, "s1", NOW.astimezone(tz5)), 1)

    def test_spend(self):
        add(self.conn, "a", 10, cost=0.5)
        add(self.conn, "b", 100, cost=0.25)
        add(self.conn, "c", 600, cost=1.0)
        self.assertAlmostEqual(spend(self.conn, NOW - timedelta(hours=2)), 0.75)
        self.assertEqual(spend(self.conn, NOW + timedelta(hours=1)), 0.0)

    def test_share_as_is(self):
        for i in range(3):
            add(self.conn, f"a{i}", 10, action="sent_as_is")
        add(self.conn, "e", 10, action="sent_edited")
        add(self.conn, "n", 10)
        self.assertEqual(share_as_is(self.conn, "s1", 7, NOW), (3, 4))
        self.assertEqual(share_as_is(self.conn, None, 7, NOW), (3, 4))

    def test_share_as_is_filters(self):
        add(self.conn, "a", 10, action="sent_as_is")
        add(self.conn, "b", 10, scenario="s2", action="sent_edited")
        add(self.conn, "old", 60 * 24 * 10, action="sent_as_is")
        add(self.conn, "me", 10, action="self")
        self.assertEqual(share_as_is(self.conn, "s1", 7, NOW), (1, 2))
        self.assertEqual(share_as_is(self.conn, None, 7, NOW), (1, 3))
        self.assertEqual(share_as_is(self.conn, None, 30, NOW), (2, 4))

    def test_share_as_is_self_in_denominator(self):
        add(self.conn, "a", 10, action="sent_as_is")
        add(self.conn, "s", 10, action="self")
        add(self.conn, "n", 10)
        self.assertEqual(share_as_is(self.conn, None, 7, NOW), (1, 2))

    def test_set_action_validates(self):
        add(self.conn, "a", 1)
        with self.assertRaises(ValueError):
            set_action(self.conn, "a", "bogus")
        with self.assertRaises(KeyError):
            set_action(self.conn, "nope", "self")


if __name__ == "__main__":
    unittest.main()
