import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agent_tools import (  # noqa: E402
    SENTRY_ORG, ToolLog, make_tools, path_allowed,
)
from config import Config  # noqa: E402


def make_cfg(root: Path, **over) -> Config:
    base = dict(
        support_url="https://support.example.com",
        support_token="SUPPORT-SECRET",
        ro_dsn="postgresql://ro:DB-SECRET@db.example.com/app",
        anthropic_api_key="sk-ant-SECRET",
        repo_root=root / "repo",
        mirrors=[root / "mirror"],
        cases_dir=root / "cases",
        fixes_dir=root / "fixes",
        journal_path=root / "journal.sqlite",
        logs_env={"LOGS_SERVICE_URL": "https://logs.example.com", "LOGS_SERVICE_TOKEN": "LOGS-SECRET"},
        sentry_token=None,
    )
    base.update(over)
    return Config(**base)


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.description = None
        self._left = []

    def execute(self, sql, params=None):
        if sql.lstrip().lower().startswith(("select", "with")):
            self.description = [("id",)]
            self._left = list(self.rows)

    def fetchmany(self, n):
        out, self._left = self._left[:n], self._left[n:]
        return out


class FakeConn:
    def __init__(self, rows):
        self.rows = rows
        self.autocommit = False

    def cursor(self):
        return FakeCursor(self.rows)

    def close(self):
        pass


def call(tools, name, args):
    tool = next(t for t in tools if t.name == name)
    return asyncio.run(tool.handler(args))


def text_of(result) -> str:
    return result["content"][0]["text"]


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()
        (self.root / "mirror").mkdir()
        (self.root / "repo" / "kezekshi" / "references" / "queries").mkdir(parents=True)
        self.case = self.root / "cases" / "c1"
        self.case.mkdir(parents=True)
        self.cfg = make_cfg(self.root)

    def tearDown(self):
        self._tmp.cleanup()


class PathAllowedTest(Base):
    def test_path_allowed_symlink_escape(self):
        secret_dir = self.root / "etc-kezekshi"
        secret_dir.mkdir()
        (secret_dir / "executor.env").write_text("RO_DSN=x")
        link = self.case / "kezekshi"
        os.symlink(secret_dir, link)
        self.assertFalse(path_allowed(str(link / "executor.env"), [self.case]))
        self.assertFalse(path_allowed(str(link), [self.case]))

    def test_path_allowed_etc(self):
        self.assertFalse(path_allowed("/etc/kezekshi/executor.env", [self.case]))

    def test_path_allowed_dotdot(self):
        self.assertFalse(path_allowed(str(self.case / ".." / ".." / "fixes"), [self.case]))

    def test_path_allowed_prefix_sibling(self):
        sibling = self.root / "cases" / "c1-other"
        sibling.mkdir()
        self.assertFalse(path_allowed(str(sibling / "x"), [self.case]))

    def test_path_allowed_mirror_file(self):
        f = self.root / "mirror" / "backend" / "A.java"
        f.parent.mkdir(parents=True)
        f.write_text("class A {}")
        self.assertTrue(path_allowed(str(f), [self.case, self.root / "mirror"]))
        self.assertTrue(path_allowed(str(self.root / "mirror"), [self.root / "mirror"]))

    def test_path_allowed_relative_to_cwd_is_resolved(self):
        # Относительный путь считается от текущей папки процесса, а не от корня.
        self.assertFalse(path_allowed("../../etc/passwd", [self.case]))

    def test_path_allowed_empty(self):
        self.assertFalse(path_allowed("", [self.case]))


class WriteNoteTest(Base):
    def test_write_note_bad_name(self):
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: None)
        for bad in ("../x", "a/b", "..", ".", "", "x\n"):
            res = call(tools, "write_note", {"name": bad, "text": "t"})
            self.assertTrue(res.get("is_error"), bad)
        self.assertFalse((self.case.parent / "x").exists())
        self.assertEqual([(n, ok) for n, ok in log.calls], [("write_note", False)] * 6)

    def test_write_note_ok(self):
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: None)
        res = call(tools, "write_note", {"name": "answer.md", "text": "привет"})
        self.assertFalse(res.get("is_error"))
        self.assertEqual((self.case / "answer.md").read_text(encoding="utf-8"), "привет")

    def test_write_note_no_overwrite_foreign(self):
        (self.case / "task.json").write_text("orig")
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: None)
        res = call(tools, "write_note", {"name": "task.json", "text": "x"})
        self.assertTrue(res.get("is_error"))
        self.assertEqual((self.case / "task.json").read_text(), "orig")
        # свой файл можно переписать
        self.assertFalse(call(tools, "write_note", {"name": "a.md", "text": "1"}).get("is_error"))
        self.assertFalse(call(tools, "write_note", {"name": "a.md", "text": "2"}).get("is_error"))
        self.assertEqual((self.case / "a.md").read_text(), "2")

    def test_write_note_symlink_in_case_refused(self):
        outside = self.root / "outside.txt"
        outside.write_text("old")
        os.symlink(outside, self.case / "note.md")
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: None)
        res = call(tools, "write_note", {"name": "note.md", "text": "new"})
        self.assertTrue(res.get("is_error"))
        self.assertEqual(outside.read_text(), "old")


class SqlToolsTest(Base):
    def test_sql_select_rejects_update(self):
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: FakeConn([(1,)]))
        res = call(tools, "sql_select", {"sql": "update users set name = 'x'"})
        self.assertTrue(res.get("is_error"))
        self.assertEqual(log.calls, [("sql_select", False)])
        self.assertFalse(log.confirmed)

    def test_sql_select_ok_json_with_truncated(self):
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: FakeConn([(i,) for i in range(150)]))
        res = call(tools, "sql_select", {"sql": "select id from users"})
        self.assertFalse(res.get("is_error"))
        data = json.loads(text_of(res))
        self.assertEqual(len(data["rows"]), 100)
        self.assertTrue(data["truncated"])
        self.assertEqual(log.calls, [("sql_select", True)])

    def test_sql_select_json_limited(self):
        log = ToolLog()
        big = "x" * 1000
        conn = FakeConn([(big,) for _ in range(100)])
        tools = make_tools(self.cfg, self.case, log, connect=lambda: conn)
        res = call(tools, "sql_select", {"sql": "select id from users"})
        self.assertLessEqual(len(text_of(res)), 20_000)
        data = json.loads(text_of(res))
        self.assertTrue(data["truncated"])
        self.assertLess(len(data["rows"]), 100)

    def test_sql_select_db_error_is_tool_error(self):
        def broken():
            raise RuntimeError("connection refused")
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=broken)
        res = call(tools, "sql_select", {"sql": "select 1"})
        self.assertTrue(res.get("is_error"))
        self.assertEqual(log.calls, [("sql_select", False)])

    def test_run_query_ok_logs_query_id(self):
        q = self.root / "repo" / "kezekshi" / "references" / "queries" / "user-by-id.sql"
        q.write_text("select id from users where id = :id")
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: FakeConn([(7,)]))
        res = call(tools, "run_query", {"query_id": "user-by-id", "params": {"id": "7"}})
        self.assertFalse(res.get("is_error"), text_of(res))
        self.assertEqual(json.loads(text_of(res))["rows"], [{"id": 7}])
        self.assertEqual(log.calls, [("run_query", True)])
        self.assertEqual(log.query_ids, ["user-by-id"])

    def test_run_query_bad_id(self):
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: FakeConn([]))
        res = call(tools, "run_query", {"query_id": "../x", "params": {}})
        self.assertTrue(res.get("is_error"))
        self.assertEqual(log.calls, [("run_query", False)])

    def test_confirmed_needs_successful_query(self):
        log = ToolLog()
        self.assertFalse(log.confirmed)
        log.add("write_note", True)
        log.add("logs", True)
        log.add("sql_select", False)
        self.assertFalse(log.confirmed)
        log.add("run_query", True)
        self.assertTrue(log.confirmed)
        log2 = ToolLog()
        log2.add("sql_select", True)
        self.assertTrue(log2.confirmed)


class LogsToolTest(Base):
    def test_logs_flags_and_env(self):
        seen = {}

        def runner(argv, env, timeout):
            seen.update(argv=argv, env=env, timeout=timeout)
            return 0, "Кезең: ...", ""

        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: None, run_logs=runner)
        res = call(tools, "logs", {"user": "a@example.com", "at": "2026-12-12 10:00",
                                   "minutes": 30, "errors": True, "request_id": None})
        self.assertFalse(res.get("is_error"))
        argv = seen["argv"]
        self.assertTrue(argv[1].endswith("kezekshi/scripts/logs.py"))
        self.assertEqual(argv[2:], ["--user", "a@example.com", "--at", "2026-12-12 10:00",
                                    "--minutes", "30", "--errors"])
        env = seen["env"]
        self.assertEqual(env["LOGS_SERVICE_TOKEN"], "LOGS-SECRET")
        for secret in ("DB-SECRET", "SUPPORT-SECRET", "sk-ant-SECRET"):
            self.assertNotIn(secret, json.dumps(env))
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(log.calls, [("logs", True)])

    def test_logs_needs_filter(self):
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: None,
                           run_logs=lambda *a: (0, "", ""))
        res = call(tools, "logs", {"minutes": 15})
        self.assertTrue(res.get("is_error"))
        self.assertEqual(log.calls, [("logs", False)])

    def test_logs_value_cannot_be_flag(self):
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: None,
                           run_logs=lambda *a: (0, "", ""))
        res = call(tools, "logs", {"user": "--check"})
        self.assertTrue(res.get("is_error"))

    def test_logs_nonzero_exit_is_error(self):
        log = ToolLog()
        tools = make_tools(self.cfg, self.case, log, connect=lambda: None,
                           run_logs=lambda *a: (3, "", "нет доступа"))
        res = call(tools, "logs", {"request_id": "abc"})
        self.assertTrue(res.get("is_error"))
        self.assertIn("нет доступа", text_of(res))
        self.assertEqual(log.calls, [("logs", False)])


class SentryToolTest(Base):
    def names(self, cfg):
        return {t.name for t in make_tools(cfg, self.case, ToolLog(), connect=lambda: None)}

    def test_sentry_only_with_token(self):
        self.assertNotIn("sentry_issues", self.names(self.cfg))
        cfg = make_cfg(self.root, sentry_token="SENTRY-SECRET")
        self.assertIn("sentry_issues", self.names(cfg))
        self.assertEqual(self.names(self.cfg),
                         {"sql_select", "run_query", "logs", "write_note"})

    def test_sentry_request(self):
        seen = {}

        def http_get(url, headers, timeout):
            seen.update(url=url, headers=headers)
            return 200, '[{"id": "1", "title": "NPE"}]'

        cfg = make_cfg(self.root, sentry_token="SENTRY-SECRET")
        log = ToolLog()
        tools = make_tools(cfg, self.case, log, connect=lambda: None, http_get=http_get)
        res = call(tools, "sentry_issues", {"query": "is:unresolved user.email:a@example.com"})
        self.assertFalse(res.get("is_error"))
        self.assertTrue(seen["url"].startswith(
            f"https://sentry.io/api/0/organizations/{SENTRY_ORG}/issues/?query="))
        self.assertNotIn(" ", seen["url"])
        self.assertEqual(seen["headers"]["Authorization"], "Bearer SENTRY-SECRET")
        self.assertIn("NPE", text_of(res))
        self.assertEqual(log.calls, [("sentry_issues", True)])


class PsycopgConnectTest(unittest.TestCase):
    def test_connect_timeout_and_statement_timeout(self):
        from unittest import mock
        import agent_tools
        conn = mock.MagicMock()
        fake = mock.MagicMock()
        fake.connect.return_value = conn
        with mock.patch.dict(sys.modules, {"psycopg": fake}):
            got = agent_tools._psycopg_connect("postgresql://ro@h/db")()
        self.assertIs(got, conn)
        _, kw = fake.connect.call_args
        self.assertEqual(kw["connect_timeout"], 5)
        conn.execute.assert_called_once_with("SET statement_timeout = '10s'")

    def test_connection_closed_when_timeout_setup_fails(self):
        from unittest import mock
        import agent_tools
        conn = mock.MagicMock()
        conn.execute.side_effect = RuntimeError("сбой")
        fake = mock.MagicMock()
        fake.connect.return_value = conn
        with mock.patch.dict(sys.modules, {"psycopg": fake}):
            with self.assertRaises(RuntimeError):
                agent_tools._psycopg_connect("postgresql://ro@h/db")()
        conn.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
