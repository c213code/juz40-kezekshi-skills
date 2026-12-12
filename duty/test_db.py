import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
import run_scenario  # noqa: E402
from db import (  # noqa: E402
    QueryError, load_query, make_executor, normalize_row, run_select,
    select_problems, to_driver_sql,
)


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self.description = None
        self._rows = []

    def execute(self, sql, params=None):
        self.conn.log.append((sql, params))
        if sql.lstrip().lower().startswith(("select", "with")):
            self.description = [(n,) for n in self.conn.columns]
            self._rows = list(self.conn.rows)
        return self

    def fetchmany(self, size):
        out, self._rows = self._rows[:size], self._rows[size:]
        return out

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConn:
    def __init__(self, columns=("id",), rows=()):
        self.columns, self.rows = columns, rows
        self.log = []
        self.closed = False
        self._autocommit = False

    @property
    def autocommit(self):
        return self._autocommit

    @autocommit.setter
    def autocommit(self, value):
        self._autocommit = value
        self.log.append(("autocommit=%s" % value, None))

    def cursor(self):
        return FakeCursor(self)

    def close(self):
        self.closed = True


class ParamTest(unittest.TestCase):
    def test_param_substitution(self):
        sql = "where id = cast(:student_id as uuid) and x::text = ':y'"
        out = to_driver_sql(sql, {"student_id": "1"})
        self.assertEqual(out, "where id = cast(%(student_id)s as uuid) and x::text = ':y'")

    def test_comment_untouched(self):
        out = to_driver_sql("select 1 -- :nope\n, :a", {"a": "1"})
        self.assertIn("-- :nope", out)
        self.assertIn("%(a)s", out)

    def test_percent_escaped(self):
        self.assertEqual(to_driver_sql("x like 'a%'", {}), "x like 'a%%'")

    def test_missing_param_named(self):
        with self.assertRaises(QueryError) as cm:
            to_driver_sql("select :student_id", {})
        self.assertIn("student_id", str(cm.exception))


class LoadQueryTest(unittest.TestCase):
    def test_bad_id(self):
        for bad in ("../x", "A", "a/b", ""):
            with self.assertRaises(QueryError):
                load_query(Path("/nonexistent"), bad)

    def test_load(self):
        import tempfile
        root = Path(tempfile.mkdtemp())
        (root / "q-1.sql").write_text("select 1", encoding="utf-8")
        self.assertEqual(load_query(root, "q-1"), "select 1")
        with self.assertRaises(QueryError):
            load_query(root, "q-2")


class ExecutorTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "q-one.sql").write_text("select id from t where id = :sid", encoding="utf-8")

    def _exec(self, conn, **kw):
        return make_executor(lambda: conn, self.tmp, **kw)

    def test_read_only_and_timeout(self):
        conn = FakeConn(rows=[("a",)])
        rows = self._exec(conn)("q-one", {"sid": "5"})
        self.assertEqual(rows, [{"id": "a"}])
        log = [e for e in conn.log if not e[0].startswith("autocommit")]
        self.assertEqual(log[0][0], "BEGIN READ ONLY")
        self.assertEqual(log[1][0], "SET LOCAL statement_timeout = 5000")
        self.assertEqual(log[2][1], {"sid": "5"})
        self.assertEqual(conn.log[-1][0], "ROLLBACK")
        self.assertTrue(conn.closed)

    def test_autocommit_enabled_before_begin(self):
        conn = FakeConn(rows=[("a",)])
        self.assertFalse(conn.autocommit)
        self._exec(conn)("q-one", {"sid": "5"})
        self.assertEqual(conn.log[0][0], "autocommit=True")
        self.assertEqual(conn.log[1][0], "BEGIN READ ONLY")

    def test_too_many_rows_raises(self):
        conn = FakeConn(rows=[(i,) for i in range(1001)])
        with self.assertRaises(QueryError):
            self._exec(conn, row_limit=1000)("q-one", {"sid": "5"})
        self.assertTrue(conn.closed)

    def test_exactly_limit_ok(self):
        conn = FakeConn(rows=[(i,) for i in range(1000)])
        self.assertEqual(len(self._exec(conn, row_limit=1000)("q-one", {"sid": "5"})), 1000)


class NormalizeTest(unittest.TestCase):
    def test_normalize_types(self):
        u = UUID("12345678-1234-5678-1234-567812345678")
        tz = timezone(timedelta(hours=5))
        row = normalize_row({
            "u": u, "i": Decimal("3"), "f": Decimal("2.5"),
            "d": date(2026, 12, 1),
            "t": datetime(2026, 12, 1, 10, 0, 0, tzinfo=tz),
            "l": [Decimal("1"), u], "n": None, "s": "x",
        })
        self.assertEqual(row["u"], str(u))
        self.assertEqual(row["i"], 3)
        self.assertIsInstance(row["i"], int)
        self.assertEqual(row["f"], 2.5)
        self.assertEqual(row["d"], "2026-12-01")
        self.assertEqual(row["t"], "2026-12-01T05:00:00")
        self.assertEqual(row["l"], [1, str(u)])
        self.assertIsNone(row["n"])

    def test_naive_datetime_kept(self):
        self.assertEqual(normalize_row({"t": datetime(2026, 1, 2, 3, 4, 5)})["t"], "2026-01-02T03:04:05")

    def test_normalized_row_passes_fill(self):
        row = normalize_row({"d": datetime(2026, 12, 1, 10, tzinfo=timezone.utc)})
        out = run_scenario.fill("{a.d|date}", {"a": [row]}, {})
        self.assertEqual(out, "01.12")
        row = normalize_row({"d": date(2026, 12, 1)})
        self.assertEqual(run_scenario.fill("{a.d|date}", {"a": [row]}, {}), "01.12")


class SelectProblemsTest(unittest.TestCase):
    def test_bad(self):
        for sql in (
            "delete from users",
            "with x as (update t set a=1 returning 1) select 1",
            "select pg_sleep(10)",
            "select pg_catalog.pg_sleep(10)",
            "select 1; select 2",
            "select * from users for update",
            "select * from users for share",
            "select lo_import('/x')",
            "select * from dblink('a','b')",
            "select set_config('a','b',false)",
            "select * into x from users",
            "selec",
            "",
        ):
            self.assertTrue(select_problems(sql), sql)

    def test_good(self):
        self.assertEqual(select_problems("select id from users where id = 'x'"), [])
        self.assertEqual(select_problems("with a as (select 1) select * from a;"), [])

    def test_run_select_wraps_and_limits(self):
        conn = FakeConn(rows=[(1,)])
        out = run_select(lambda: conn, "select id from users;", limit=7)
        self.assertEqual(out, ([{"id": 1}], False))
        wrapped = [s for s, _ in conn.log if s.lower().startswith("select * from (")][0]
        self.assertTrue(wrapped.rstrip().endswith("limit 8"))

    def test_run_select_truncated(self):
        conn = FakeConn(rows=[(i,) for i in range(4)])
        rows, truncated = run_select(lambda: conn, "select id from users", limit=3)
        self.assertEqual([r["id"] for r in rows], [0, 1, 2])
        self.assertTrue(truncated)

    def test_more_forbidden_funcs(self):
        for f in ("pg_sleep_for('1s')", "pg_stat_file('x')", "pg_ls_logdir()",
                  "pg_advisory_lock(1)", "pg_reload_conf()", "query_to_xml('select 1',true,true,'')"):
            self.assertTrue(select_problems(f"select {f}"), f)

    def test_run_select_rejects(self):
        conn = FakeConn()
        with self.assertRaises(QueryError):
            run_select(lambda: conn, "delete from users")
        self.assertEqual(conn.log, [])


if __name__ == "__main__":
    unittest.main()
