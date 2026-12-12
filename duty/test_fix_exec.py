import importlib.util
import os
import sys
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: F401,E402
from fix_sql import Stmt  # noqa: E402
import fix_exec  # noqa: E402
from fix_exec import LOCK_KEY, ExecResult, execute_fix, inverse, primary_key, rollback_fix  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def _load_gen():
    spec = importlib.util.spec_from_file_location("gen_fixer_grants", ROOT / "deploy" / "gen_fixer_grants.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# --- поддельное подключение ------------------------------------------------

class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._rows = []

    def execute(self, sql, params=None):
        c = self.conn
        c.log.append((sql, params))
        err = next((e for k, e in c.raise_on.items() if k in sql), None)
        if err is not None:
            raise err
        if "pg_try_advisory_xact_lock" in sql:
            self._rows = [(c.lock_ok,)]
        elif "indisprimary" in sql:
            self._rows = [(x,) for x in c.pk.get(params["t"], [])]
        elif "attgenerated" in sql:
            self._rows = [(x,) for x in c.generated.get(params["t"], [])]
        elif "FOR UPDATE" in sql:
            self._rows = [(r,) for r in (c.locked.pop(0) if c.locked else [])]
        elif "RETURNING" in sql:
            self._rows = [(r,) for r in (c.returning.pop(0) if c.returning else [])]
        elif "min(created_at)" in sql:
            info = c.fixes.get(params[0])
            self._rows = [info] if info else [(None, 0)]
        elif "FROM kezekshi_fix_backup" in sql:
            self._rows = list(c.backups)
        else:
            self._rows = []

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class FakeConn:
    def __init__(self, pk=None, locked=None, returning=None, lock_ok=True, raise_on=None,
                 backups=None, generated=None, fixes=None):
        self.pk = pk if pk is not None else {'"users"': ["id"]}
        self.locked = list(locked or [])
        self.returning = list(returning or [])
        self.lock_ok = lock_ok
        self.raise_on = raise_on or {}
        self.backups = backups or []
        self.generated = generated or {}
        self.fixes = fixes or {}
        self.log = []
        self.autocommit = False

    def cursor(self):
        return FakeCursor(self)

    def sqls(self):
        return [s for s, _ in self.log]


UPD = Stmt("update", "users", "UPDATE users SET a = %(a)s WHERE id = %(id)s", "id = %(id)s")
DEL = Stmt("delete", "users", "DELETE FROM users WHERE id = %(id)s", "id = %(id)s")
INS = Stmt("insert", "users", "INSERT INTO users (id, a) VALUES (%(id)s, %(a)s)", None)
PARAMS = {"a": "1", "id": "5", "лишний": "x"}


def _obj(v):
    return getattr(v, "obj", v)


class ExecuteFixFakeTest(unittest.TestCase):
    def test_update_statement_sequence(self):
        conn = FakeConn(locked=[[{"id": 5, "a": 0}]], returning=[[{"id": 5, "a": 1}]])
        verified = []
        res = execute_fix(conn, "f1", [UPD], PARAMS, 1, lambda: verified.append(1) or [{"ok": True}])
        self.assertEqual(res, ExecResult(True, 1, "", [{"ok": True}]))
        self.assertTrue(conn.autocommit)
        s = conn.sqls()
        self.assertEqual(s[0], "BEGIN")
        self.assertEqual(s[1], "SET LOCAL lock_timeout = '2s'")
        self.assertEqual(s[2], "SET LOCAL statement_timeout = '10s'")
        self.assertEqual(conn.log[3], ("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,)))
        self.assertIn("indisprimary", s[4])
        self.assertEqual(conn.log[5], ('SELECT to_jsonb("users".*) FROM "users" WHERE id = %(id)s FOR UPDATE', {"id": "5"}))
        self.assertEqual(conn.log[6], ('UPDATE users SET a = %(a)s WHERE id = %(id)s RETURNING to_jsonb("users".*)',
                                       {"a": "1", "id": "5"}))
        self.assertTrue(s[7].startswith("INSERT INTO kezekshi_fix_backup"))
        self.assertEqual([_obj(v) for v in conn.log[7][1]],
                         ["f1", "users", "update", {"id": 5}, {"id": 5, "a": 0}, {"id": 5, "a": 1}])
        self.assertEqual(s[8:], ["COMMIT"])
        self.assertEqual(verified, [1])

    def test_mismatch_rolls_back(self):
        conn = FakeConn(locked=[[{"id": 5, "a": 0}, {"id": 6, "a": 0}]],
                        returning=[[{"id": 5, "a": 1}, {"id": 6, "a": 1}]])
        called = []
        res = execute_fix(conn, "f1", [UPD], PARAMS, 1, lambda: called.append(1) or [])
        self.assertFalse(res.ok)
        self.assertEqual(res.reason, "изменилось бы 2 строк вместо 1")
        self.assertEqual(res.rows, 2)
        self.assertEqual(conn.sqls()[-1], "ROLLBACK")
        self.assertNotIn("COMMIT", conn.sqls())
        self.assertEqual(called, [])

    def test_lock_busy(self):
        conn = FakeConn(lock_ok=False)
        res = execute_fix(conn, "f1", [UPD], PARAMS, 1, lambda: [])
        self.assertEqual((res.ok, res.reason), (False, "уже идёт другая правка"))
        self.assertEqual(conn.sqls()[-1], "ROLLBACK")
        self.assertFalse(any("FOR UPDATE" in s or s.startswith("UPDATE") for s in conn.sqls()))

    def test_no_primary_key_refused(self):
        conn = FakeConn(pk={})
        res = execute_fix(conn, "f1", [UPD], PARAMS, 1, lambda: [])
        self.assertFalse(res.ok)
        self.assertIn("первичного ключа", res.reason)
        self.assertEqual(conn.sqls()[-1], "ROLLBACK")

    def test_other_kind_refused(self):
        conn = FakeConn()
        res = execute_fix(conn, "f1", [Stmt("other", "", "TRUNCATE users", None)], {}, 0, lambda: [])
        self.assertFalse(res.ok)
        self.assertEqual(conn.sqls()[-1], "ROLLBACK")
        self.assertNotIn("TRUNCATE users", conn.sqls())

    def test_delete_and_insert_backups(self):
        conn = FakeConn(locked=[[{"id": 5, "a": 0}]],
                        returning=[[{"id": 5, "a": 0}], [{"id": 7, "a": 1}]])
        res = execute_fix(conn, "f2", [DEL, INS], {"id": "5", "a": "1"}, 2, lambda: [])
        self.assertTrue(res.ok, res.reason)
        backups = [[_obj(v) for v in p] for s, p in conn.log if s.startswith("INSERT INTO kezekshi_fix_backup")]
        self.assertEqual(backups, [["f2", "users", "delete", {"id": 5}, {"id": 5, "a": 0}, None],
                                   ["f2", "users", "insert", {"id": 7}, None, {"id": 7, "a": 1}]])
        # у INSERT нет SELECT … FOR UPDATE
        self.assertEqual(sum("FOR UPDATE" in s for s in conn.sqls()), 1)
        self.assertIn('INSERT INTO users (id, a) VALUES (%(id)s, %(a)s) RETURNING to_jsonb("users".*)', conn.sqls())

    def test_update_changing_primary_key_refused(self):
        conn = FakeConn(locked=[[{"id": 5, "a": 0}]], returning=[[{"id": 9, "a": 0}]])
        res = execute_fix(conn, "f1", [UPD], PARAMS, 1, lambda: [])
        self.assertFalse(res.ok)
        self.assertIn("первичный ключ", res.reason)
        self.assertEqual(conn.sqls()[-1], "ROLLBACK")

    def test_lock_timeout_error(self):
        import psycopg.errors as pe
        conn = FakeConn(raise_on={"FOR UPDATE": pe.LockNotAvailable("lock timeout")})
        res = execute_fix(conn, "f1", [UPD], PARAMS, 1, lambda: [])
        self.assertFalse(res.ok)
        self.assertIn("2 с", res.reason)
        self.assertEqual(conn.sqls()[-1], "ROLLBACK")

    def test_statement_timeout_error(self):
        import psycopg.errors as pe
        conn = FakeConn(locked=[[{"id": 5, "a": 0}]], raise_on={"RETURNING": pe.QueryCanceled("timeout")})
        res = execute_fix(conn, "f1", [UPD], PARAMS, 1, lambda: [])
        self.assertFalse(res.ok)
        self.assertIn("10 с", res.reason)

    def test_verify_error_keeps_commit(self):
        conn = FakeConn(locked=[[{"id": 5, "a": 0}]], returning=[[{"id": 5, "a": 1}]])

        def boom():
            raise RuntimeError("нет связи")
        res = execute_fix(conn, "f1", [UPD], PARAMS, 1, boom)
        self.assertTrue(res.ok)
        self.assertIn("COMMIT", conn.sqls())
        self.assertIn("проверка", res.reason)

    def test_schema_qualified_table_quoted(self):
        st = Stmt("delete", "public.users", "DELETE FROM public.users WHERE id = %(id)s", "id = %(id)s")
        conn = FakeConn(pk={'"public"."users"': ["id"]}, locked=[[{"id": 5}]], returning=[[{"id": 5}]])
        res = execute_fix(conn, "f1", [st], {"id": "5"}, 1, lambda: [])
        self.assertTrue(res.ok, res.reason)
        self.assertIn('SELECT to_jsonb("public"."users".*) FROM "public"."users" WHERE id = %(id)s FOR UPDATE',
                      conn.sqls())


class PrimaryKeyTest(unittest.TestCase):
    def test_order_and_param(self):
        conn = FakeConn(pk={'"users"': ["a", "b"]})
        self.assertEqual(primary_key(conn, "users"), ["a", "b"])
        sql, params = conn.log[0]
        self.assertIn("indisprimary", sql)
        self.assertEqual(params, {"t": '"users"'})

    def test_quote_escapes(self):
        self.assertEqual(fix_exec.quote_table('we"ird.t'), '"we""ird"."t"')


# --- обратные операторы ----------------------------------------------------

def _backup(id_, op, pk, old, new, table="users"):
    return (id_, table, op, pk, old, new)


class InverseTest(unittest.TestCase):
    def test_update_back_only_changed_columns(self):
        conn = FakeConn(backups=[_backup(3, "update", {"id": 5}, {"id": 5, "a": 0, "b": "x"},
                                         {"id": 5, "a": 1, "b": "x"})])
        pairs = inverse(conn, "f1")
        self.assertEqual(len(pairs), 1)
        st, p = pairs[0]
        self.assertEqual((st.kind, st.table), ("update", "users"))
        self.assertEqual(
            st.sql,
            'UPDATE "users" SET "a" = (jsonb_populate_record(NULL::"users", %(old_3)s))."a"'
            ' WHERE ' + st.where_sql)
        self.assertEqual(
            st.where_sql,
            '"id" = (jsonb_populate_record(NULL::"users", %(pk_3)s))."id"'
            ' AND (to_jsonb("users".*) -> \'a\') = (%(new_3)s::jsonb -> \'a\')')
        self.assertEqual({k: _obj(v) for k, v in p.items()},
                         {"old_3": {"id": 5, "a": 0, "b": "x"}, "pk_3": {"id": 5}, "new_3": {"id": 5, "a": 1, "b": "x"}})
        sql, params = conn.log[0]
        self.assertIn("kezekshi_fix_backup", sql)
        self.assertIn("ORDER BY id DESC", sql)
        self.assertEqual(params, ("f1",))

    def test_delete_inserted_only_if_unchanged(self):
        conn = FakeConn(backups=[_backup(4, "insert", {"id": 7}, None, {"id": 7, "a": 1})])
        (st, p), = inverse(conn, "f1")
        self.assertEqual(st.kind, "delete")
        self.assertEqual(st.sql, 'DELETE FROM "users" WHERE ' + st.where_sql)
        self.assertEqual(st.where_sql, '"id" = (jsonb_populate_record(NULL::"users", %(pk_4)s))."id"'
                                       ' AND to_jsonb("users".*) = %(new_4)s::jsonb')
        self.assertEqual(set(p), {"pk_4", "new_4"})

    def test_insert_deleted_skips_generated(self):
        conn = FakeConn(backups=[_backup(5, "delete", {"id": 5}, {"id": 5, "a": 0, "g": 10}, None)],
                        generated={'"users"': ["g"]})
        (st, p), = inverse(conn, "f1")
        self.assertEqual((st.kind, st.where_sql), ("insert", None))
        self.assertEqual(st.sql, 'INSERT INTO "users" ("id", "a") OVERRIDING SYSTEM VALUE'
                                 ' SELECT r."id", r."a" FROM jsonb_populate_record(NULL::"users", %(old_5)s) r')
        self.assertEqual(_obj(p["old_5"]), {"id": 5, "a": 0, "g": 10})

    def test_order_follows_backup_desc_and_noop_skipped(self):
        conn = FakeConn(backups=[
            _backup(9, "update", {"id": 5}, {"id": 5, "a": 1}, {"id": 5, "a": 2}),
            _backup(8, "update", {"id": 6}, {"id": 6, "a": 1}, {"id": 6, "a": 1}),  # ничего не поменялось
            _backup(7, "update", {"id": 5}, {"id": 5, "a": 0}, {"id": 5, "a": 1}),
        ])
        pairs = inverse(conn, "f1")
        self.assertEqual([sorted(p) for _, p in pairs], [["new_9", "old_9", "pk_9"], ["new_7", "old_7", "pk_7"]])

    def test_composite_key_and_quoted_columns(self):
        conn = FakeConn(backups=[_backup(1, "insert", {"a": 1, 'b"c': 2}, None, {"a": 1, 'b"c': 2})])
        (st, _), = inverse(conn, "f1")
        self.assertIn('"a" = (jsonb_populate_record(NULL::"users", %(pk_1)s))."a" AND '
                      '"b""c" = (jsonb_populate_record(NULL::"users", %(pk_1)s))."b""c"', st.where_sql)

    def test_column_name_with_quote_in_literal(self):
        conn = FakeConn(backups=[_backup(2, "update", {"id": 1}, {"id": 1, "it's": 0}, {"id": 1, "it's": 1})])
        (st, _), = inverse(conn, "f1")
        self.assertIn("-> 'it''s'", st.where_sql)
        self.assertIn('SET "it\'s" =', st.sql)


class RollbackFixFakeTest(unittest.TestCase):
    def _conn(self, created, backups, **kw):
        return FakeConn(fixes={"f1": (created, len(backups))}, backups=backups, **kw)

    def test_refused_after_24h(self):
        conn = self._conn(NOW - timedelta(hours=24, minutes=1), [_backup(1, "insert", {"id": 7}, None, {"id": 7})])
        res = rollback_fix(conn, "f1", NOW)
        self.assertFalse(res.ok)
        self.assertIn("24 ч", res.reason)
        self.assertNotIn("BEGIN", conn.sqls())

    def test_no_backups(self):
        conn = FakeConn()
        res = rollback_fix(conn, "f1", NOW)
        self.assertFalse(res.ok)
        self.assertIn("нет резервных копий", res.reason)

    def test_already_rolled_back(self):
        conn = self._conn(NOW - timedelta(hours=1), [_backup(1, "insert", {"id": 7}, None, {"id": 7})])
        conn.fixes["rollback:f1"] = (NOW - timedelta(minutes=5), 1)
        res = rollback_fix(conn, "f1", NOW)
        self.assertFalse(res.ok)
        self.assertIn("уже", res.reason)

    def test_foreign_change_message(self):
        conn = self._conn(NOW - timedelta(hours=1), [_backup(1, "insert", {"id": 7}, None, {"id": 7, "a": 1})],
                          returning=[[]])
        res = rollback_fix(conn, "f1", NOW)
        self.assertFalse(res.ok)
        self.assertEqual(res.reason, "строку уже меняли после правки, откат только с ноутбука")
        self.assertEqual(conn.sqls()[-1], "ROLLBACK")

    def test_success_backups_under_rollback_id(self):
        conn = self._conn(NOW - timedelta(hours=1), [_backup(1, "insert", {"id": 7}, None, {"id": 7, "a": 1})],
                          locked=[[{"id": 7, "a": 1}]], returning=[[{"id": 7, "a": 1}]])
        res = rollback_fix(conn, "f1", NOW)
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(res.rows, 1)
        backups = [p for s, p in conn.log if s.startswith("INSERT INTO kezekshi_fix_backup")]
        self.assertEqual(_obj(backups[0][0]), "rollback:f1")
        self.assertEqual(conn.sqls()[-1], "COMMIT")


class GenGrantsTest(unittest.TestCase):
    def test_lines(self):
        gen = _load_gen()
        out = gen.render(["# комментарий", "", "users", "  progresses  "])
        self.assertIn("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.users TO kezekshi_fix;", out)
        self.assertIn("GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.progresses TO kezekshi_fix;", out)
        self.assertNotIn("комментарий", out.split("\n")[-1])
        self.assertIn("pg_get_serial_sequence", out)
        self.assertIn("\\gexec", out)

    def test_bad_name(self):
        gen = _load_gen()
        with self.assertRaises(ValueError):
            gen.render(["users; DROP TABLE x"])

    def test_real_file(self):
        gen = _load_gen()
        out = gen.render(gen.read_tables(ROOT / "kezekshi" / "references" / "scenarios" / "write-tables.txt"))
        self.assertIn("ON TABLE public.student_streak_waivers TO kezekshi_fix;", out)
        self.assertEqual(out.count("GRANT SELECT, INSERT, UPDATE, DELETE"), 20)


# --- настоящая база (только с KEZEKSHI_TEST_DSN; dev — test-dev@localhost) ---

DSN = os.environ.get("KEZEKSHI_TEST_DSN")


@unittest.skipUnless(DSN, "нужен KEZEKSHI_TEST_DSN (dev-база)")
class ExecuteFixDbTest(unittest.TestCase):
    """Своя схема на время теста: и таблица, и kezekshi_fix_backup живут в ней и удаляются в конце."""

    def setUp(self):
        import psycopg
        self.schema = "kezekshi_test_" + uuid.uuid4().hex[:8]
        opts = f"-c search_path={self.schema}"
        self.conn = psycopg.connect(DSN, autocommit=True, options=opts)
        self.other = psycopg.connect(DSN, autocommit=True, options=opts)
        self.conn.execute(f"CREATE SCHEMA {self.schema}")
        self.conn.execute("CREATE TABLE t (id int PRIMARY KEY, a int, b text)")
        self.conn.execute("""CREATE TABLE kezekshi_fix_backup (id bigserial primary key, fix_id text not null,
            table_name text not null, op text not null, pk jsonb not null, old_row jsonb, new_row jsonb,
            created_at timestamptz not null default now())""")
        self.conn.execute("INSERT INTO t VALUES (1, 10, 'x'), (2, 10, 'y'), (3, 30, 'z')")

    def tearDown(self):
        self.other.close()
        self.conn.execute(f"DROP SCHEMA {self.schema} CASCADE")
        self.conn.close()

    def rows(self):
        return self.conn.execute("SELECT id, a, b FROM t ORDER BY id").fetchall()

    def backups(self):
        return self.conn.execute("SELECT count(*) FROM kezekshi_fix_backup").fetchone()[0]

    UPD = Stmt("update", "t", "UPDATE t SET a = %(a)s WHERE a = %(old)s", "a = %(old)s")

    def test_expected_mismatch_rolls_back(self):
        before = self.rows()
        res = execute_fix(self.conn, "f1", [self.UPD], {"a": "11", "old": "10"}, 1, lambda: [])
        self.assertFalse(res.ok)
        self.assertEqual(res.reason, "изменилось бы 2 строк вместо 1")
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.backups(), 0)

    def test_backup_and_rollback(self):
        before = self.rows()
        ins = Stmt("insert", "t", "INSERT INTO t (id, a, b) VALUES (%(id)s, %(a)s, 'n')", None)
        dele = Stmt("delete", "t", "DELETE FROM t WHERE id = %(del)s", "id = %(del)s")
        res = execute_fix(self.conn, "f1", [self.UPD, ins, dele], {"a": "11", "old": "10", "id": "4", "del": "3"}, 4,
                          lambda: self.conn.execute("SELECT count(*) AS n FROM t WHERE a = 11").fetchall())
        self.assertTrue(res.ok, res.reason)
        self.assertEqual(self.backups(), 4)
        self.assertNotEqual(self.rows(), before)
        back = rollback_fix(self.conn, "f1", datetime.now(timezone.utc))
        self.assertTrue(back.ok, back.reason)
        self.assertEqual(back.rows, 4)
        self.assertEqual(self.rows(), before)

    def test_rollback_refuses_after_foreign_change(self):
        res = execute_fix(self.conn, "f1", [Stmt("update", "t", "UPDATE t SET a = 99 WHERE id = 1", "id = 1")], {}, 1,
                          lambda: [])
        self.assertTrue(res.ok, res.reason)
        self.other.execute("UPDATE t SET a = 77 WHERE id = 1")
        back = rollback_fix(self.conn, "f1", datetime.now(timezone.utc))
        self.assertFalse(back.ok)
        self.assertEqual(back.reason, "строку уже меняли после правки, откат только с ноутбука")
        self.assertEqual(self.rows()[0], (1, 77, "x"))

    def test_lock_timeout(self):
        self.other.execute("BEGIN")
        self.other.execute("SELECT * FROM t WHERE id = 1 FOR UPDATE")
        try:
            t0 = time.monotonic()
            res = execute_fix(self.conn, "f1", [Stmt("update", "t", "UPDATE t SET a = 1 WHERE id = 1", "id = 1")], {},
                              1, lambda: [])
            took = time.monotonic() - t0
        finally:
            self.other.execute("ROLLBACK")
        self.assertFalse(res.ok)
        self.assertIn("2 с", res.reason)
        self.assertGreater(took, 1.5)
        self.assertLess(took, 5)

    def test_second_fix_waits_lock(self):
        self.other.execute("BEGIN")
        self.other.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        try:
            res = execute_fix(self.conn, "f1", [Stmt("update", "t", "UPDATE t SET a = 1 WHERE id = 1", "id = 1")], {},
                              1, lambda: [])
        finally:
            self.other.execute("ROLLBACK")
        self.assertEqual((res.ok, res.reason), (False, "уже идёт другая правка"))
        self.assertEqual(self.rows()[0], (1, 10, "x"))

    def test_rollback_after_24h_refused(self):
        res = execute_fix(self.conn, "f1", [Stmt("update", "t", "UPDATE t SET a = 99 WHERE id = 1", "id = 1")], {}, 1,
                          lambda: [])
        self.assertTrue(res.ok, res.reason)
        back = rollback_fix(self.conn, "f1", datetime.now(timezone.utc) + timedelta(hours=25))
        self.assertFalse(back.ok)
        self.assertIn("24 ч", back.reason)
        self.assertEqual(self.rows()[0], (1, 99, "x"))


if __name__ == "__main__":
    unittest.main()
