"""Процесс правок: ревью, выполнение, откат, сброс кеша (фейки Support и базы)."""
import asyncio
import copy
import dataclasses
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import _paths  # noqa: E402,F401
from fix_exec import ExecResult  # noqa: E402
from fix_opinion import Opinion  # noqa: E402
from fix_plan import PlanInfo  # noqa: E402
from scenario import load  # noqa: E402
from support import FixJob, SupportClient  # noqa: E402

import fixer as fx  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCENARIO = ROOT / "kezekshi" / "references" / "scenarios" / "streak" / "streak-restore.yaml"
FIXTURE = ROOT / "eval" / "scenarios" / "streak-restore" / "4-glued.yaml"
OUTCOME = 4  # склейка: три оператора, executor.user_id в duty_user_id
STUDENT = "11111111-1111-1111-1111-111111111111"
DUTY = "22222222-2222-2222-2222-222222222222"
FIX_ID = "33333333-3333-3333-3333-333333333333"
NOW = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
EVICT_KEY = "lessonCache::44444444-4444-4444-4444-444444444444"


def fix_file(**over):
    results = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))["results"]
    data = {
        "scenario_id": "streak-restore", "outcome": OUTCOME,
        "params": {"student_id": STUDENT, "duty_user_id": "<executor.user_id>", "unwaived_from": "2026-12-05",
                   "gap_to": "2026-12-05", "streak_before": "12", "restore_to": "16", "cur_streak": "4"},
        "expected_rows": 3, "results": results, "case_ref": "x",
    }
    data.update(over)
    return data


class FakeExec:
    """Реплика: отвечает на streak-restore-plan с заданным total."""

    def __init__(self, total=3):
        self.total, self.calls = total, []

    def __call__(self, query_id, params):
        self.calls.append((query_id, dict(params)))
        row = copy.deepcopy(fix_file()["results"][query_id][0])
        row["total"] = self.total
        return [row]


class FakeDb:
    def __init__(self, plan=None, pk=("id",), recent=(), exec_result=None, exec_error=None, rollback=None):
        self.plan = plan or PlanInfo(3, 10.0, [])
        self.pk, self.recent = list(pk), list(recent)
        self.exec_result = exec_result or ExecResult(True, 3, "", [])
        self.exec_error, self.rollback_result = exec_error, rollback
        self.explained, self.executed, self.rolled_back, self.verified, self.cleaned = [], [], [], [], 0

    def explain(self, stmt, params):
        self.explained.append((stmt.sql, dict(params)))
        return self.plan

    def primary_key(self, table):
        return self.pk

    def recent_fix_ids(self, since):
        return list(self.recent) + [e[0] for e in self.executed]

    def has_backup(self, fix_id):
        return any(e[0] == fix_id for e in self.executed)

    def execute(self, fix_id, stmts, params, expected, verify):
        if self.exec_error:
            raise self.exec_error
        self.executed.append((fix_id, [s.sql for s in stmts], dict(params), expected))
        r = self.exec_result
        return ExecResult(r.ok, r.rows, r.reason, verify() if r.ok else [])

    def verify(self, query_id, params):
        self.verified.append((query_id, dict(params)))
        return [{"current_streak": 16}]

    def rollback(self, fix_id, now):
        self.rolled_back.append(fix_id)
        return self.rollback_result or ExecResult(True, 3, "", [])

    def cleanup(self):
        self.cleaned += 1
        return 0


class FakeSupport:
    def __init__(self, jobs=()):
        self.jobs = list(jobs)
        self.reviews, self.results, self.notes, self.beats = [], [], [], 0
        self.error = None  # исключение, которым Support отвечает на итоги

    def _maybe_fail(self):
        if self.error is not None:
            raise self.error

    def claim_fix(self):
        return self.jobs.pop(0) if self.jobs else None

    def post_review(self, fix_id, ok, rows, warnings, refusal):
        self._maybe_fail()
        self.reviews.append({"id": fix_id, "ok": ok, "rows": rows, "warnings": list(warnings), "refusal": refusal})

    def post_result(self, fix_id, ok, rows, verify_text, reason, job):
        self._maybe_fail()
        self.results.append({"id": fix_id, "job": job, "ok": ok, "rows": rows, "verifyText": verify_text,
                             "reason": reason})

    def notify(self, to, text):
        self.notes.append((to, text))

    def heartbeat(self):
        self.beats += 1


class Env:
    """Fixer с фейками; файл правки — во временной папке."""

    def __init__(self, data=None, scenario=None, opinion=None, **db):
        self.tmp = tempfile.TemporaryDirectory()
        self.fixes = Path(self.tmp.name) / "fixes"
        self.fixes.mkdir()
        self.state = Path(self.tmp.name) / "state"
        self.write(data if data is not None else fix_file())
        self.db = FakeDb(**db)
        self.ro = FakeExec()
        self.support = FakeSupport()
        self.opinions = []
        self.evicted = []
        self.opinion = opinion or Opinion("ok", [], 0.1)
        s = scenario or load(SCENARIO)
        self.fixer = fx.Fixer(
            fixes_dir=self.fixes, state_dir=self.state, load_scenario=lambda sid: s, write_tables=lambda: {
                "student_streaks", "student_streak_days", "student_streak_waivers"},
            db=self.db, ro_execute=self.ro, opinion=self._opinion, evict=self._evict,
            support=self.support, now=lambda: NOW)

    def write(self, data):
        (self.fixes / f"{FIX_ID}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _opinion(self, s, outcome, stmts, params, plans, results):
        self.opinions.append(params)
        return self.opinion

    def _evict(self, key):
        self.evicted.append(key)
        return 200

    def reviewed(self, kind="sql", expected=3):
        """Ревью проходит и пишет запись; «Выполнить» без неё отказывает."""
        self.fixer.handle(job(kind=kind, expected=expected))
        assert self.support.reviews[-1]["ok"], self.support.reviews[-1]

    def close(self):
        self.tmp.cleanup()


def job(kind="sql", j="review", user=DUTY, expected=3):
    return FixJob(id=FIX_ID, job=j, kind=kind, expected_rows=expected, platform_user_id=user)


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)

    def test_review_uses_repo_sql_not_file(self):
        bad = fix_file(sql="DELETE FROM users WHERE true", fix={"sql": "DELETE FROM users WHERE true"})
        self.env.write(bad)
        self.env.fixer.handle(job())
        review = self.env.support.reviews[-1]
        self.assertTrue(review["ok"], review)
        explained = [sql for sql, _ in self.env.db.explained]
        self.assertEqual(len(explained), 3)
        self.assertTrue(all("users" not in sql.replace("student", "") for sql in explained), explained)
        self.assertIn("student_streaks", explained[-1])

    def test_review_ok_posts_rows_and_warnings(self):
        self.env.opinion = Opinion("warn", ["проверь месяц"], 0.1)
        self.env.fixer.handle(job())
        self.assertEqual(self.env.support.reviews, [
            {"id": FIX_ID, "ok": True, "rows": 3, "warnings": ["проверь месяц"], "refusal": None}])
        # на ревью заглушку заменяет нулевой uuid: EXPLAIN нужен валидный тип
        self.assertTrue(all(p.get("duty_user_id") != "<executor.user_id>" for _, p in self.env.db.explained))

    def test_opinion_cost_logged_with_fix_id(self):
        self.env.opinion = Opinion("ok", [], 0.0123)
        with self.assertLogs("kezekshi.fixer", "INFO") as cm:
            self.env.fixer.handle(job())
        self.assertTrue(any(FIX_ID in m and "0.0123" in m for m in cm.output), cm.output)

    def test_refusal_stops_chain(self):
        env = Env(plan=PlanInfo(5.0, 1e6, [("student_streaks", 5e6)]))
        self.addCleanup(env.close)
        env.fixer.handle(job())
        review = env.support.reviews[-1]
        self.assertFalse(review["ok"])
        self.assertIn("полный просмотр таблицы student_streaks", review["refusal"])
        self.assertEqual(env.opinions, [])  # C4 не вызывался
        self.assertEqual(env.ro.calls, [])  # C3 тоже

    def test_c1_table_outside_write_tables_refused(self):
        self.env.fixer.write_tables = lambda: {"student_streaks"}
        self.env.fixer.handle(job())
        review = self.env.support.reviews[-1]
        self.assertFalse(review["ok"])
        self.assertIn("нет в fix.tables", review["refusal"])
        self.assertEqual(self.env.db.explained, [])

    def test_no_primary_key_refused(self):
        env = Env(pk=())
        self.addCleanup(env.close)
        env.fixer.handle(job())
        self.assertIn("первичного ключа", env.support.reviews[-1]["refusal"])
        self.assertEqual(env.opinions, [])

    def test_precheck_changed_refused(self):
        self.env.ro.total = 5
        self.env.fixer.handle(job())
        review = self.env.support.reviews[-1]
        self.assertEqual(review["refusal"], "данные изменились: было 3, сейчас 5")
        self.assertEqual(self.env.opinions, [])

    def test_opinion_stop_refused(self):
        self.env.opinion = Opinion("stop", ["заденет чужих"], 0.1)
        self.env.fixer.handle(job())
        review = self.env.support.reviews[-1]
        self.assertFalse(review["ok"])
        self.assertIn("заденет чужих", review["refusal"])

    def test_missing_file_refused(self):
        (self.env.fixes / f"{FIX_ID}.json").unlink()
        self.env.fixer.handle(job())
        self.assertFalse(self.env.support.reviews[-1]["ok"])
        self.assertIn("файл правки", self.env.support.reviews[-1]["refusal"])

    def test_bad_fix_id_refused_without_reading(self):
        self.env.fixer.handle(dataclasses.replace(job(), id="../../etc/passwd"))
        self.assertFalse(self.env.support.reviews[-1]["ok"])

    def test_expected_rows_mismatch_with_support_refused(self):
        self.env.fixer.handle(job(expected=7))
        self.assertIn("не совпадает", self.env.support.reviews[-1]["refusal"])

    def test_placeholder_in_non_executor_param_refused(self):
        data = fix_file()
        data["params"]["student_id"] = "<executor.user_id>"
        self.env.write(data)
        self.env.fixer.handle(job())
        self.assertFalse(self.env.support.reviews[-1]["ok"])

    def test_exception_still_posts_review(self):
        self.env.db.primary_key = lambda table: (_ for _ in ()).throw(RuntimeError("boom"))
        with self.assertLogs("kezekshi.fixer", "ERROR"):
            self.env.fixer.handle(job())
        review = self.env.support.reviews[-1]
        self.assertFalse(review["ok"])
        self.assertTrue(review["refusal"])


class ExecuteTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)
        self.env.reviewed()

    def mk(self, **db):
        env = Env(**db)
        self.addCleanup(env.close)
        env.reviewed()
        return env

    def test_execute_substitutes_platform_user(self):
        self.env.fixer.handle(job(j="execute"))
        fix_id, sqls, params, expected = self.env.db.executed[-1]
        self.assertEqual((fix_id, expected, params["duty_user_id"]), (FIX_ID, 3, DUTY))
        self.assertEqual(self.env.support.results, [
            {"id": FIX_ID, "job": "execute", "ok": True, "rows": 3, "verifyText": "проверка: 1 строк", "reason": ""}])
        self.assertEqual(self.env.db.verified[0][0], "streak-last-break")
        self.assertEqual(len(self.env.ro.calls), 2)  # C3 на ревью и ещё раз перед выполнением

    def test_review_and_execute_pass_same_params_to_precheck(self):
        self.env.fixer.handle(job(j="execute"))
        (_, at_review), (_, at_execute) = self.env.ro.calls
        self.assertEqual(at_review, at_execute)

    def test_missing_platform_user_refused(self):
        for user in (None, "", "12345"):
            self.env.fixer.handle(job(j="execute", user=user))
            r = self.env.support.results[-1]
            self.assertFalse(r["ok"])
            self.assertIn("платформенн", r["reason"])
        self.assertEqual(self.env.db.executed, [])

    def test_expected_rows_none_refused(self):
        self.env.fixer.handle(job(j="execute", expected=None))
        self.assertFalse(self.env.support.results[-1]["ok"])
        self.assertEqual(self.env.db.executed, [])

    def test_execute_without_review_refused(self):
        env = Env()
        self.addCleanup(env.close)
        env.fixer.handle(job(j="execute"))
        self.assertEqual(env.support.results[-1]["reason"], fx.NOT_REVIEWED)
        self.assertEqual(env.db.executed, [])

    def test_failed_review_leaves_no_record(self):
        env = Env()
        self.addCleanup(env.close)
        env.ro.total = 5
        env.fixer.handle(job())
        self.assertFalse(env.support.reviews[-1]["ok"])
        env.ro.total = 3
        env.fixer.handle(job(j="execute"))
        self.assertEqual(env.support.results[-1]["reason"], fx.NOT_REVIEWED)

    def test_review_refusal_drops_previous_record(self):
        self.env.ro.total = 5
        self.env.fixer.handle(job())  # повторное ревью отказало
        self.assertFalse(self.env.support.reviews[-1]["ok"])
        self.assertFalse((self.env.state / "reviewed" / f"{FIX_ID}.json").exists())
        self.env.ro.total = 3
        self.env.fixer.handle(job(j="execute"))
        self.assertEqual(self.env.support.results[-1]["reason"], fx.NOT_REVIEWED)

    def test_review_crash_drops_previous_record(self):
        self.env.db.primary_key = lambda table: (_ for _ in ()).throw(RuntimeError("boom"))
        with self.assertLogs("kezekshi.fixer", "ERROR"):
            self.env.fixer.handle(job())
        self.assertFalse((self.env.state / "reviewed" / f"{FIX_ID}.json").exists())

    def test_cleanup_prunes_state_older_than_30_days(self):
        st = self.env.fixer.state
        old_review = self.env.state / "reviewed" / f"{FIX_ID}.json"
        old_ts = (NOW - timedelta(days=31)).timestamp()
        os.utime(old_review, (old_ts, old_ts))
        st.save_review("55555555-5555-5555-5555-555555555555", "x")
        st.log_evict("old", NOW - timedelta(days=31))
        st.log_evict("new", NOW - timedelta(days=1))
        self.env.fixer.cleanup()
        self.assertEqual(self.env.db.cleaned, 1)
        self.assertFalse(old_review.exists())
        self.assertIsNotNone(st.review_digest("55555555-5555-5555-5555-555555555555"))
        self.assertFalse(st.evicted("old"))
        self.assertTrue(st.evicted("new"))

    def test_params_changed_after_review_refused(self):
        data = fix_file()
        data["params"]["restore_to"] = "17"
        self.env.write(data)
        self.env.fixer.handle(job(j="execute"))
        self.assertEqual(self.env.support.results[-1]["reason"], fx.NOT_REVIEWED)
        self.assertEqual(self.env.db.executed, [])

    def test_scenario_sql_changed_after_review_refused(self):
        s = load(SCENARIO)
        outs = list(s.outcomes)
        outs[OUTCOME] = dataclasses.replace(outs[OUTCOME], fix=dataclasses.replace(
            outs[OUTCOME].fix, sql=outs[OUTCOME].fix.sql.replace("version = version + 1", "version = version + 2")))
        self.env.fixer.load_scenario = lambda sid: dataclasses.replace(s, outcomes=outs)
        self.env.fixer.handle(job(j="execute"))
        self.assertEqual(self.env.support.results[-1]["reason"], fx.NOT_REVIEWED)

    def test_second_execute_refused(self):
        self.env.fixer.handle(job(j="execute"))
        self.env.fixer.handle(job(j="execute"))
        self.assertEqual(self.env.support.results[-1]["reason"], fx.ALREADY_DONE)
        self.assertEqual(len(self.env.db.executed), 1)

    def test_twenty_first_fix_refused(self):
        env = self.mk(recent=[f"f{i}" for i in range(20)])
        env.fixer.handle(job(j="execute"))
        r = env.support.results[-1]
        self.assertFalse(r["ok"])
        self.assertIn("20", r["reason"])
        self.assertEqual(env.db.executed, [])
        self.assertEqual([to for to, _ in env.support.notes], ["owner"])

    def test_twentieth_fix_allowed(self):
        env = self.mk(recent=[f"f{i}" for i in range(19)])
        env.fixer.handle(job(j="execute"))
        self.assertTrue(env.support.results[-1]["ok"])

    def test_evict_log_counts_toward_sql_limit(self):
        env = self.mk(recent=[f"f{i}" for i in range(19)])
        env.fixer.state.log_evict("e1", NOW - timedelta(minutes=5))
        env.fixer.state.log_evict("e0", NOW - timedelta(hours=2))  # вне окна
        env.fixer.handle(job(j="execute"))
        self.assertIn("лимит", env.support.results[-1]["reason"])

    def test_precheck_changed_before_execute(self):
        self.env.ro.total = 4
        self.env.fixer.handle(job(j="execute"))
        r = self.env.support.results[-1]
        self.assertEqual((r["ok"], r["reason"]), (False, "данные изменились: было 3, сейчас 4"))
        self.assertEqual(self.env.db.executed, [])

    def test_precheck_db_error_shows_sqlstate_only(self):
        class DbErr(Exception):
            sqlstate = "57014"

        def boom(query_id, params):
            raise DbErr("значение строки ученика b@example.com")
        self.env.fixer.ro_execute = fx.safe_executor(boom)
        self.env.fixer.handle(job(j="execute"))
        reason = self.env.support.results[-1]["reason"]
        self.assertIn("57014", reason)
        self.assertNotIn("example.com", reason)

    def test_exec_refusal_posted(self):
        env = self.mk(exec_result=ExecResult(False, 5, "изменилось бы 5 строк вместо 3", []))
        env.fixer.handle(job(j="execute"))
        r = env.support.results[-1]
        self.assertEqual((r["ok"], r["rows"], r["reason"]), (False, 5, "изменилось бы 5 строк вместо 3"))

    def test_execute_posts_result_on_exception(self):
        env = self.mk(exec_error=RuntimeError("сеть b@example.com"))
        with self.assertLogs("kezekshi.fixer", "ERROR") as logs:
            env.fixer.handle(job(j="execute"))
        r = env.support.results[-1]
        self.assertFalse(r["ok"])
        self.assertIn("RuntimeError", r["reason"])
        self.assertEqual(r["job"], "execute")
        self.assertNotIn("example.com", "\n".join(logs.output))


class OutboxTest(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.addCleanup(self.env.close)

    def test_undelivered_review_goes_to_outbox_and_is_resent(self):
        from support import SupportError
        self.env.support.error = SupportError("HTTP 502", 502)
        self.env.fixer.handle(job())
        self.assertEqual(len(self.env.fixer.state.outbox()), 1)
        self.assertEqual(self.env.fixer.flush_outbox(), 0)  # всё ещё 502 — лежит
        self.assertEqual(len(self.env.fixer.state.outbox()), 1)
        self.env.support.error = None
        self.assertEqual(self.env.fixer.flush_outbox(), 1)
        self.assertEqual(self.env.fixer.state.outbox(), [])
        self.assertTrue(self.env.support.reviews[-1]["ok"])

    def test_owner_alert_after_five_failed_flushes_once(self):
        from support import SupportError
        sup = self.env.support
        sup.error = SupportError("HTTP 503", 503)
        self.env.fixer.handle(job())
        alerts = lambda: [t for to, t in sup.notes if to == "owner" and t == fx.FLUSH_ALERT]  # noqa: E731
        for _ in range(4):
            self.env.fixer.flush_outbox()
        self.assertEqual(alerts(), [])
        for _ in range(3):
            self.env.fixer.flush_outbox()
        self.assertEqual(len(alerts()), 1)  # один раз, не на каждой неудаче
        sup.error = None
        self.env.fixer.flush_outbox()  # успех сбрасывает счёт
        sup.error = ConnectionError("нет сети")
        self.env.fixer.handle(job())
        for _ in range(5):
            self.env.fixer.flush_outbox()
        self.assertEqual(len(alerts()), 2)

    def test_rejected_4xx_moved_to_bad_with_owner_alert(self):
        from support import SupportError
        for status in (400, 404, 422):
            with self.subTest(status=status):
                env = Env()
                self.addCleanup(env.close)
                env.support.error = SupportError(f"HTTP {status}", status)
                env.fixer.handle(job(j="rollback"))
                self.assertEqual(len(env.fixer.state.outbox()), 1)
                self.assertEqual(env.fixer.flush_outbox(), 0)
                self.assertEqual(env.fixer.state.outbox(), [])  # очередь не держится
                self.assertEqual(len(list((env.state / "outbox" / "bad").glob("*.json"))), 1)
                owner = [t for to, t in env.support.notes if to == "owner"]
                self.assertEqual(len(owner), 1)
                self.assertIn(f"HTTP {status}", owner[0])

    def test_5xx_and_network_stay_in_outbox(self):
        from support import SupportError
        for err in (SupportError("HTTP 500", 500), SupportError("сеть", None), ConnectionError("нет сети")):
            with self.subTest(err=repr(err)):
                env = Env()
                self.addCleanup(env.close)
                env.support.error = err
                env.fixer.handle(job(j="rollback"))
                env.fixer.flush_outbox()
                self.assertEqual(len(env.fixer.state.outbox()), 1)
                self.assertFalse((env.state / "outbox" / "bad").exists())

    def test_unreadable_outbox_file_moved_to_bad(self):
        from support import SupportError
        self.env.support.error = SupportError("HTTP 502", 502)
        self.env.fixer.handle(job(j="rollback"))
        outbox = self.env.state / "outbox"
        (outbox / "00000000T000000000000-result-broken.json").write_text("{не json", encoding="utf-8")
        self.env.support.error = None
        self.assertEqual(self.env.fixer.flush_outbox(), 1)  # очередь пошла дальше
        self.assertEqual(self.env.fixer.state.outbox(), [])
        self.assertTrue((outbox / "bad" / "00000000T000000000000-result-broken.json").exists())
        self.assertEqual([to for to, _ in self.env.support.notes], ["owner"])

    def test_409_counts_as_delivered(self):
        from support import SupportError
        self.env.support.error = SupportError("HTTP 409", 409)
        self.env.fixer.handle(job(j="rollback"))
        self.assertEqual(self.env.fixer.state.outbox(), [])

    def test_outbox_result_keeps_job(self):
        self.env.support.error = ConnectionError("нет сети")
        self.env.fixer.handle(job(j="rollback"))
        self.env.support.error = None
        self.env.fixer.flush_outbox()
        self.assertEqual(self.env.support.results[-1]["job"], "rollback")

    def test_bad_claim_with_id_posts_failed_result(self):
        from support import BadFixJob

        class Claims(FakeSupport):
            def __init__(self):
                super().__init__()
                self.n = 0

            def claim_fix(self):
                self.n += 1
                if self.n == 1:
                    raise BadFixJob(FIX_ID, "execute", "kind")
                return None
        support = Claims()
        self.env.fixer.support = support

        async def run():
            stop = asyncio.Event()

            async def stopper():
                while not support.results:
                    await asyncio.sleep(0.01)
                stop.set()
            await asyncio.gather(fx.fixer_loop(None, support, stop, fixer=self.env.fixer, idle=0.01), stopper())
        with self.assertLogs("kezekshi.fixer", "ERROR"):
            asyncio.run(asyncio.wait_for(run(), 5))
        r = support.results[0]
        self.assertEqual((r["id"], r["job"], r["ok"]), (FIX_ID, "execute", False))
        self.assertIn("задание не выполнялось", r["reason"])
        self.assertNotIn("выполнилось ли", r["reason"])


class RollbackTest(unittest.TestCase):
    def test_rollback_path(self):
        env = Env(rollback=ExecResult(True, 3, "", []))
        self.addCleanup(env.close)
        env.fixer.handle(job(j="rollback"))
        self.assertEqual(env.db.rolled_back, [FIX_ID])
        self.assertEqual(env.support.results, [
            {"id": FIX_ID, "job": "rollback", "ok": True, "rows": 3, "verifyText": "", "reason": ""}])

    def test_rollback_refusal(self):
        env = Env(rollback=ExecResult(False, 0, "правку уже откатывали", []))
        self.addCleanup(env.close)
        env.fixer.handle(job(j="rollback"))
        self.assertEqual(env.support.results[-1]["reason"], "правку уже откатывали")
        self.assertEqual(env.support.results[-1]["job"], "rollback")

    def test_evict_rollback_refused(self):
        env = Env()
        self.addCleanup(env.close)
        env.fixer.handle(job(kind="evict", j="rollback"))
        self.assertFalse(env.support.results[-1]["ok"])
        self.assertEqual(env.db.rolled_back, [])


def evict_scenario():
    s = load(SCENARIO)
    outs = list(s.outcomes)
    outs[0] = dataclasses.replace(outs[0], fix=None, evict="lessonCache::{student.id}")
    return dataclasses.replace(s, outcomes=outs)


def evict_file(key=EVICT_KEY):
    return {"scenario_id": "streak-restore", "outcome": 0, "params": {"key": key}, "expected_rows": 0,
            "results": {}, "case_ref": "x"}


class EvictTest(unittest.TestCase):
    def env(self, key=EVICT_KEY, **kw):
        env = Env(data=evict_file(key), scenario=evict_scenario(), **kw)
        self.addCleanup(env.close)
        return env

    def test_evict_review_ok(self):
        env = self.env()
        env.fixer.handle(job(kind="evict", expected=0))
        self.assertEqual(env.support.reviews, [{"id": FIX_ID, "ok": True, "rows": 0, "warnings": [], "refusal": None}])
        self.assertEqual(env.evicted, [])

    def test_evict_review_bad_key(self):
        env = self.env(key="lessonCache::*")
        env.fixer.handle(job(kind="evict", expected=0))
        self.assertFalse(env.support.reviews[-1]["ok"])

    def test_evict_review_other_cache_refused(self):
        env = self.env(key="otherCache::44444444-4444-4444-4444-444444444444")
        env.fixer.handle(job(kind="evict", expected=0))
        self.assertIn("кеш", env.support.reviews[-1]["refusal"])

    def reviewed(self, **kw):
        env = self.env(**kw)
        env.reviewed(kind="evict", expected=0)
        return env

    def test_evict_execute_one_call(self):
        env = self.reviewed()
        env.fixer.handle(job(kind="evict", j="execute", expected=0))
        self.assertEqual(env.evicted, [EVICT_KEY])
        self.assertEqual(env.support.results[-1], {"id": FIX_ID, "job": "execute", "ok": True, "rows": 0,
                                                   "verifyText": "кеш сброшен", "reason": ""})

    def test_evict_without_review_refused(self):
        env = self.env()
        env.fixer.handle(job(kind="evict", j="execute", expected=0))
        self.assertEqual(env.support.results[-1]["reason"], fx.NOT_REVIEWED)
        self.assertEqual(env.evicted, [])

    def test_evict_key_changed_after_review_refused(self):
        env = self.reviewed()
        env.write(evict_file("lessonCache::55555555-5555-5555-5555-555555555555"))
        env.fixer.handle(job(kind="evict", j="execute", expected=0))
        self.assertEqual(env.support.results[-1]["reason"], fx.NOT_REVIEWED)
        self.assertEqual(env.evicted, [])

    def test_second_evict_refused_even_after_restart(self):
        env = self.reviewed()
        env.fixer.handle(job(kind="evict", j="execute", expected=0))
        env.fixer.state = fx.State(env.state)  # новый процесс читает тот же журнал
        env.fixer.handle(job(kind="evict", j="execute", expected=0))
        self.assertEqual(env.support.results[-1]["reason"], fx.ALREADY_EVICTED)
        self.assertEqual(env.evicted, [EVICT_KEY])

    def test_evict_log_is_durable_and_counted(self):
        env = self.reviewed(recent=[f"f{i}" for i in range(19)])
        fx.State(env.state).log_evict("other", NOW - timedelta(minutes=1))
        env.fixer.handle(job(kind="evict", j="execute", expected=0))
        self.assertIn("лимит", env.support.results[-1]["reason"])
        self.assertEqual(env.evicted, [])

    def test_evict_counts_toward_limit(self):
        env = self.reviewed(recent=[f"f{i}" for i in range(20)])
        env.fixer.handle(job(kind="evict", j="execute", expected=0))
        self.assertFalse(env.support.results[-1]["ok"])
        self.assertEqual(env.evicted, [])
        self.assertEqual([to for to, _ in env.support.notes], ["owner"])

    def test_evict_http_error_posted(self):
        env = self.reviewed()
        env.fixer.evict = lambda key: 503
        env.fixer.handle(job(kind="evict", j="execute", expected=0))
        r = env.support.results[-1]
        self.assertEqual((r["ok"], r["reason"]), (False, "платформа ответила HTTP 503"))
        self.assertTrue(env.fixer.state.evicted(FIX_ID))  # попытка записана: повтор только вручную


class ConnectTest(unittest.TestCase):
    def test_pg_connect_timeouts(self):
        from unittest import mock
        calls, executed = [], []

        class Conn:
            def execute(self, sql):
                executed.append(sql)

            def close(self):
                pass
        fake = mock.MagicMock()
        fake.connect = lambda dsn, **kw: calls.append((dsn, kw)) or Conn()
        with mock.patch.dict(sys.modules, {"psycopg": fake}):
            fx.pg_connect("host=db")()
        self.assertEqual(calls, [("host=db", {"connect_timeout": 5, "autocommit": True})])
        self.assertEqual(executed, ["SET statement_timeout = '10s'"])

    def test_state_dir_config(self):
        base = {"SUPPORT_URL": "u", "SUPPORT_FIXER_TOKEN": "t", "RW_DSN": "d", "RO_DSN": "d", "ANTHROPIC_API_KEY": "k",
                "PLATFORM_URL": "p", "PLATFORM_ADMIN_TOKEN": "t", "KEZEKSHI_REPO": "/r", "KEZEKSHI_FIXES_DIR": "/f"}
        self.assertEqual(fx.FixerConfig.from_env(base).state_dir, Path("/var/lib/kezekshi/fixer-state"))
        self.assertEqual(fx.FixerConfig.from_env(dict(base, KEZEKSHI_FIXER_STATE="/s")).state_dir, Path("/s"))


class LoopTest(unittest.TestCase):
    def test_loop_handles_job_and_beats(self):
        env = Env()
        self.addCleanup(env.close)
        env.support.jobs = [job()]

        async def run():
            stop = asyncio.Event()

            async def stopper():
                while not env.support.reviews:
                    await asyncio.sleep(0.01)
                stop.set()
            await asyncio.gather(fx.fixer_loop(None, env.support, stop, fixer=env.fixer, idle=0.01),
                                 stopper())
        asyncio.run(asyncio.wait_for(run(), 5))
        self.assertEqual(len(env.support.reviews), 1)
        self.assertGreaterEqual(env.support.beats, 1)
        self.assertEqual(env.db.cleaned, 1)


class ConfigTest(unittest.TestCase):
    def test_from_file_hides_secrets(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "fixer.env"
            p.write_text("\n".join([
                "SUPPORT_URL=https://support.example.com", "SUPPORT_FIXER_TOKEN=tok-secret",
                "RW_DSN=host=db password=rw-secret", "RO_DSN=host=ro password=ro-secret",
                "ANTHROPIC_API_KEY=sk-secret", "PLATFORM_URL=https://api.example.com",
                "PLATFORM_ADMIN_TOKEN=plat-secret", "KEZEKSHI_REPO=/opt/kezekshi-fix/repo",
                "KEZEKSHI_FIXES_DIR=/var/lib/kezekshi/fixes"]), encoding="utf-8")
            os.chmod(p, 0o600)
            cfg = fx.FixerConfig.from_file(p)
        self.assertEqual(cfg.rw_dsn, "host=db password=rw-secret")
        self.assertEqual(cfg.fixes_dir, Path("/var/lib/kezekshi/fixes"))
        text = repr(cfg)
        for secret in ("tok-secret", "rw-secret", "ro-secret", "sk-secret", "plat-secret"):
            self.assertNotIn(secret, text)

    def test_missing_required(self):
        from config import ConfigError
        with self.assertRaises(ConfigError):
            fx.FixerConfig.from_env({"SUPPORT_URL": "x"})


class SupportFixTest(unittest.TestCase):
    def client(self, handler):
        return SupportClient("https://support.example.com", "fixtok", httpx.Client(transport=httpx.MockTransport(handler)))

    def test_claim_fix(self):
        seen = {}

        def h(r):
            seen["url"], seen["auth"] = str(r.url), r.headers["authorization"]
            return httpx.Response(200, json={"id": FIX_ID, "job": "execute", "kind": "sql", "expectedRows": 3,
                                             "platformUserId": DUTY})
        got = self.client(h).claim_fix()
        self.assertEqual(seen, {"url": "https://support.example.com/api/duty/fixes/claim", "auth": "Bearer fixtok"})
        self.assertEqual(got, FixJob(FIX_ID, "execute", "sql", 3, DUTY))

    def test_claim_fix_unparsable_raises_with_id(self):
        from support import BadFixJob
        c = self.client(lambda r: httpx.Response(200, json={"id": FIX_ID, "job": "execute", "kind": "weird",
                                                            "expectedRows": 3, "platformUserId": DUTY}))
        with self.assertRaises(BadFixJob) as cm:
            c.claim_fix()
        self.assertEqual((cm.exception.fix_id, cm.exception.job), (FIX_ID, "execute"))

    def test_claim_fix_204(self):
        self.assertIsNone(self.client(lambda r: httpx.Response(204)).claim_fix())

    def test_post_review_and_result(self):
        seen = []

        def h(r):
            seen.append((r.url.path, json.loads(r.content)))
            return httpx.Response(200, json={"ok": True})
        c = self.client(h)
        c.post_review(FIX_ID, False, 0, [], "причина")
        c.post_result(FIX_ID, True, 3, "проверка: 1 строк", "", "execute")
        c.post_result(FIX_ID, False, 0, "", "правку уже откатывали", "rollback")
        self.assertEqual(seen, [
            (f"/api/duty/fixes/{FIX_ID}/review", {"ok": False, "rows": 0, "warnings": [], "refusal": "причина"}),
            (f"/api/duty/fixes/{FIX_ID}/result", {"job": "execute", "ok": True, "rows": 3,
                                                 "verifyText": "проверка: 1 строк", "reason": ""}),
            (f"/api/duty/fixes/{FIX_ID}/result", {"job": "rollback", "ok": False, "rows": 0, "verifyText": "",
                                                 "reason": "правку уже откатывали"}),
        ])


# --- настоящая база (только с KEZEKSHI_TEST_DSN) ---

DSN = os.environ.get("KEZEKSHI_TEST_DSN")


@unittest.skipUnless(DSN, "нужен KEZEKSHI_TEST_DSN (dev-база)")
class PgDbTest(unittest.TestCase):
    """Своя схема на время теста; PgDb открывает соединение на каждый вызов."""

    def setUp(self):
        import uuid

        import psycopg
        from fix_sql import Stmt
        self.Stmt = Stmt
        self.schema = "kezekshi_fixer_" + uuid.uuid4().hex[:8]
        opts = f"-c search_path={self.schema}"
        self.conn = psycopg.connect(DSN, autocommit=True)
        self.conn.execute(f"CREATE SCHEMA {self.schema}")
        self.conn.execute(f"SET search_path = {self.schema}")
        self.conn.execute("CREATE TABLE t (id int PRIMARY KEY, a int)")
        self.conn.execute("""CREATE TABLE kezekshi_fix_backup (id bigserial primary key, fix_id text not null,
            table_name text not null, op text not null, pk jsonb not null, old_row jsonb, new_row jsonb,
            created_at timestamptz not null default now())""")
        self.conn.execute("INSERT INTO t VALUES (1, 10), (2, 10), (3, 30)")
        self.tmp = tempfile.TemporaryDirectory()
        Path(self.tmp.name, "t-check.sql").write_text("SELECT id FROM t WHERE a = :a", encoding="utf-8")
        self.db = fx.PgDb(fx.pg_connect(f"{DSN} options='{opts}'"), Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()
        self.conn.execute(f"DROP SCHEMA {self.schema} CASCADE")
        self.conn.close()

    def test_execute_verify_count_rollback_cleanup(self):
        st = self.Stmt("update", "t", "UPDATE t SET a = %(a)s WHERE a = %(old)s", "a = %(old)s")
        self.assertEqual(self.db.primary_key("t"), ["id"])
        self.assertGreaterEqual(self.db.explain(st, {"a": "11", "old": "10"}).est_rows, 0)
        params = {"a": "11", "old": "10"}
        res = self.db.execute("f1", [st], params, 2, lambda: self.db.verify("t-check", params))
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(len(res.verify), 2)
        since = datetime.now(timezone.utc) - timedelta(hours=1)
        self.assertEqual(self.db.recent_fix_ids(since), ["f1"])
        self.assertTrue(self.db.has_backup("f1"))
        self.assertFalse(self.db.has_backup("f2"))
        with self.db._conn() as c:
            self.assertEqual(c.execute("SHOW statement_timeout").fetchone()[0], "10s")
        back = self.db.rollback("f1", datetime.now(timezone.utc))
        self.assertTrue(back.ok, back.reason)
        self.assertEqual(self.db.recent_fix_ids(since), ["f1"])  # откат (rollback:f1) в лимит не идёт
        self.conn.execute("UPDATE kezekshi_fix_backup SET created_at = now() - interval '31 days' WHERE fix_id = 'f1'")
        self.assertEqual(self.db.cleanup(), 2)
        self.assertEqual(self.conn.execute("SELECT count(*) FROM kezekshi_fix_backup").fetchone()[0], 2)  # копии отката (rollback:f1) свежие


if __name__ == "__main__":
    unittest.main()
