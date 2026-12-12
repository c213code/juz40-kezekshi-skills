import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
import reports  # noqa: E402
from journal_db import open_journal, record, set_action  # noqa: E402
from model import FixProposal  # noqa: E402
from test_journal_db import mk_answer, mk_task  # noqa: E402

NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)  # 17:00 по Алматы
DAY = date(2026, 12, 12)


def add(conn, tid, minutes_ago, scenario="s1", cost=0.01, action=None, path="scenario", fix=None, latency=2.0):
    a = mk_answer(tid, scenario, cost, fix=fix)
    a.path = path
    record(conn, a, mk_task(tid), NOW - timedelta(minutes=minutes_ago), latency, [], {})
    if action:
        set_action(conn, tid, action)


class EveningTest(unittest.TestCase):
    def setUp(self):
        self.conn = open_journal(Path(":memory:"))

    def test_counts_and_cost(self):
        add(self.conn, "a", 10, action="sent_as_is", cost=0.10)
        add(self.conn, "b", 20, action="sent_edited", cost=0.20)
        add(self.conn, "c", 30, scenario="s2", action="self", path="agent", cost=0.30)
        add(self.conn, "d", 40, scenario="s2", cost=0.40)
        fix = FixProposal("f", "s1", 2, {}, 1, "s", "sql")
        add(self.conn, "e", 50, fix=fix, cost=0.50)
        text = reports.evening_report(self.conn, DAY)
        self.assertIn("Случаев: 5", text)
        self.assertIn("s1: 3", text)
        self.assertIn("s2: 2", text)
        self.assertIn("как есть: 1", text)
        self.assertIn("с правкой: 1", text)
        self.assertIn("сам: 1", text)
        self.assertIn("без отметки: 2", text)
        self.assertIn("Предложено правок кнопкой: 1", text)
        self.assertIn("$1.50", text)

    def test_skip_not_counted_as_case_but_cost_kept(self):
        add(self.conn, "a", 10, action="sent_as_is", cost=0.10)
        add(self.conn, "s", 20, path="skip", scenario=None, cost=0.02)
        text = reports.evening_report(self.conn, DAY)
        self.assertIn("Случаев: 1", text)
        self.assertIn("без отметки: 0", text)
        self.assertNotIn("без сценария", text)
        self.assertIn("$0.12", text)
        self.assertEqual(reports.count_day(self.conn, DAY), 1)

    def test_other_day_not_counted(self):
        add(self.conn, "old", 60 * 30)  # 30 часов назад
        self.assertIn("Случаев: 0", reports.evening_report(self.conn, DAY))

    def test_day_boundaries_are_almaty(self):
        # 23:30 по Алматы 11.12 = 18:30 UTC 11.12 -> не наш день; 00:10 по Алматы 12.12 = 19:10 UTC 11.12 -> наш
        for tid, t in (("x", datetime(2026, 12, 11, 18, 30, tzinfo=timezone.utc)),
                       ("y", datetime(2026, 12, 11, 19, 10, tzinfo=timezone.utc))):
            record(self.conn, mk_answer(tid), mk_task(tid), t, 1.0, [], {})
        self.assertIn("Случаев: 1", reports.evening_report(self.conn, DAY))


class WeeklyTest(unittest.TestCase):
    def setUp(self):
        self.conn = open_journal(Path(":memory:"))

    def test_threshold_needs_ten_marks(self):
        for i in range(9):
            add(self.conn, f"n{i}", 10 + i, scenario="few", action="sent_as_is")
        for i in range(10):
            add(self.conn, f"m{i}", 10 + i, scenario="many", action="sent_as_is" if i < 9 else "sent_edited")
        text = reports.weekly_summary(self.conn, NOW)
        self.assertEqual(reports.ready_scenarios(self.conn, NOW), ["many"])
        self.assertIn("Прошли порог этапа 2: many", text)
        self.assertNotIn("порог этапа 2: few", text)

    def test_threshold_needs_ninety_percent(self):
        for i in range(10):
            add(self.conn, f"m{i}", 10 + i, scenario="s", action="sent_as_is" if i < 8 else "sent_edited")
        self.assertEqual(reports.ready_scenarios(self.conn, NOW), [])
        self.assertIn("Прошли порог этапа 2: нет", reports.weekly_summary(self.conn, NOW))

    def test_threshold_exactly_ninety_percent_passes(self):
        for i in range(20):  # 18 из 20 = ровно 90%
            add(self.conn, f"e{i}", 10 + i, scenario="edge", action="sent_as_is" if i < 18 else "sent_edited")
        self.assertEqual(reports.ready_scenarios(self.conn, NOW), ["edge"])

    def test_summary_numbers(self):
        add(self.conn, "a", 10, action="sent_as_is", cost=0.5, latency=10)
        add(self.conn, "b", 20, path="agent", action="self", cost=0.5, latency=20)
        text = reports.weekly_summary(self.conn, NOW)
        self.assertIn("Случаев: 2", text)
        self.assertIn("нетиповых: 50%", text)
        self.assertIn("$1.00", text)
        self.assertIn("15 с", text)
        self.assertIn("s1: 1 из 2", text)

    def test_summary_skips_not_cases(self):
        add(self.conn, "a", 10, action="sent_as_is", cost=0.5, latency=10)
        add(self.conn, "s", 20, path="skip", scenario=None, cost=0.1, latency=100)
        text = reports.weekly_summary(self.conn, NOW)
        self.assertIn("Случаев: 1", text)
        self.assertIn("нетиповых: 0%", text)
        self.assertIn("10 с", text)
        self.assertIn("$0.60", text)

    def test_empty(self):
        self.assertIn("Случаев: 0", reports.weekly_summary(self.conn, NOW))


class CostAlertTest(unittest.TestCase):
    def setUp(self):
        self.conn = open_journal(Path(":memory:"))

    def test_cost_alert_once_per_day(self):
        add(self.conn, "a", 10, cost=6.0)
        sent: set[str] = set()
        first = reports.cost_alerts(self.conn, NOW, 5.0, 150.0, sent)
        self.assertEqual(len(first), 1)
        self.assertIn("за день", first[0])
        self.assertEqual(reports.cost_alerts(self.conn, NOW, 5.0, 150.0, sent), [])
        # на следующий день сигнал возможен снова
        add(self.conn, "b", 10 - 24 * 60 + 0, cost=6.0)  # +1 день от NOW
        nxt = NOW + timedelta(days=1)
        again = reports.cost_alerts(self.conn, nxt, 5.0, 150.0, sent)
        self.assertEqual(len(again), 1)

    def test_below_threshold_silent(self):
        add(self.conn, "a", 10, cost=5.0)  # ровно порог — не «больше»
        self.assertEqual(reports.cost_alerts(self.conn, NOW, 5.0, 150.0, set()), [])

    def test_month_alert_once(self):
        for i in range(4):
            add(self.conn, f"a{i}", 60 * 24 * i + 10, cost=40.0)  # по $40 в день, четыре дня
        sent: set[str] = set()
        out = reports.cost_alerts(self.conn, NOW, 1000.0, 150.0, sent)
        self.assertEqual(len(out), 1)
        self.assertIn("за месяц", out[0])
        self.assertEqual(reports.cost_alerts(self.conn, NOW, 1000.0, 150.0, sent), [])

    def test_month_starts_by_almaty(self):
        # 31.12 20:00 UTC = 01.01 01:00 по Алматы: уже новый месяц
        conn = open_journal(Path(":memory:"))
        record(conn, mk_answer("z", cost=200.0), mk_task("z"),
               datetime(2026, 12, 31, 20, 0, tzinfo=timezone.utc), 1.0, [], {})
        now = datetime(2026, 12, 31, 21, 0, tzinfo=timezone.utc)
        self.assertEqual(len(reports.cost_alerts(conn, now, 1000.0, 150.0, set())), 1)
        record(conn, mk_answer("w", cost=200.0), mk_task("w"),
               datetime(2026, 12, 31, 18, 0, tzinfo=timezone.utc), 1.0, [], {})  # ещё декабрь
        # декабрьский расход в январский счёт не входит: 200, а не 400
        self.assertIn("$200.00", reports.cost_alerts(conn, now, 1000.0, 150.0, set())[0])


class CleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cases = Path(self.tmp.name) / "cases"
        self.fixes = Path(self.tmp.name) / "fixes"
        self.cases.mkdir()
        self.fixes.mkdir()

    def age(self, p: Path, days: float):
        t = (NOW - timedelta(days=days)).timestamp()
        os.utime(p, (t, t), follow_symlinks=False)

    def test_cleanup_keeps_fresh(self):
        old, fresh = self.cases / "101", self.cases / "102"
        for d in (old, fresh):
            d.mkdir()
            (d / "final.txt").write_text("x")
        self.age(old / "final.txt", 40)
        self.age(old, 40)
        self.age(fresh, 5)
        fix_old, fix_new = self.fixes / "a.json", self.fixes / "b.json"
        fix_old.write_text("{}")
        fix_new.write_text("{}")
        self.age(fix_old, 31)
        self.age(fix_new, 1)
        self.assertEqual(reports.cleanup(self.cases, self.fixes, NOW), 2)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertFalse(fix_old.exists())
        self.assertTrue(fix_new.exists())

    def test_non_numeric_names_untouched(self):
        for name in ("notes", "12a"):
            d = self.cases / name
            d.mkdir()
            self.age(d, 90)
        (self.cases / "file.txt").write_text("x")
        self.assertEqual(reports.cleanup(self.cases, self.fixes, NOW), 0)
        self.assertEqual(len(list(self.cases.iterdir())), 3)

    def test_symlinks_never_followed(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("x")
        link = self.cases / "200"
        link.symlink_to(outside, target_is_directory=True)
        self.age(link, 90)
        self.age(outside, 90)
        inner = self.cases / "201"
        inner.mkdir()
        (inner / "lnk").symlink_to(outside, target_is_directory=True)
        self.age(inner, 90)
        flink = self.fixes / "f.json"
        flink.symlink_to(outside / "keep.txt")
        self.age(flink, 90)
        self.age(outside / "keep.txt", 90)
        reports.cleanup(self.cases, self.fixes, NOW)
        self.assertTrue((outside / "keep.txt").exists())
        self.assertTrue(link.is_symlink())
        self.assertTrue(flink.is_symlink())
        self.assertFalse(inner.exists())  # настоящая старая папка удалена, ссылка внутри — без обхода

    def test_photo_tmp_dirs_removed_after_a_day(self):
        old, fresh = self.cases / ".photos-a", self.cases / ".photos-b"
        for d in (old, fresh):
            d.mkdir()
        self.age(old, 2)
        self.age(fresh, 0.1)
        self.assertEqual(reports.cleanup(self.cases, self.fixes, NOW), 1)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    def test_fixes_only_json(self):
        other, js = self.fixes / "notes.txt", self.fixes / "x.json"
        other.write_text("x")
        js.write_text("{}")
        self.age(other, 90)
        self.age(js, 90)
        self.assertEqual(reports.cleanup(self.cases, self.fixes, NOW), 1)
        self.assertTrue(other.exists())

    def test_oserror_logged_not_raised(self):
        d = self.cases / "301"
        d.mkdir()
        self.age(d, 90)
        from unittest import mock
        with mock.patch("reports.shutil.rmtree", side_effect=PermissionError("нет прав")):
            with self.assertLogs("kezekshi.reports", "WARNING"):
                self.assertEqual(reports.cleanup(self.cases, self.fixes, NOW), 0)

    def test_agent_home_old_transcripts_pruned(self):
        home = Path(self.tmp.name) / "agent-home"
        proj = home / "projects" / "-var-lib-kezekshi-cases-101"
        proj.mkdir(parents=True)
        old, fresh, cfg = proj / "s1.jsonl", proj / "s2.jsonl", home / ".claude.json"
        for f in (old, fresh, cfg):
            f.write_text("{}")
        self.age(old, 40)
        self.age(fresh, 3)
        self.assertEqual(reports.cleanup(self.cases, self.fixes, NOW, agent_home=home), 1)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())
        self.assertTrue(cfg.exists())
        fresh.unlink()
        self.age(cfg, 1)
        reports.cleanup(self.cases, self.fixes, NOW, agent_home=home)
        self.assertFalse((home / "projects").exists())  # пустые папки убраны
        self.assertTrue(home.exists())

    def test_agent_home_symlinks_not_followed(self):
        home = Path(self.tmp.name) / "agent-home"
        home.mkdir()
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        keep = outside / "keep.jsonl"
        keep.write_text("x")
        self.age(keep, 90)
        (home / "lnk").symlink_to(outside, target_is_directory=True)
        (home / "f").symlink_to(keep)
        reports.cleanup(self.cases, self.fixes, NOW, agent_home=home)
        self.assertTrue(keep.exists())

    def test_missing_dirs_ok(self):
        self.assertEqual(reports.cleanup(self.cases / "nope", self.fixes / "nope", NOW), 0)


if __name__ == "__main__":
    unittest.main()
