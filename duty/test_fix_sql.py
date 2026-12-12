import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from scenario import load_all  # noqa: E402
from fix_sql import FixSqlError, Stmt, param_kind, split_fix, stmt_problems  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
UUID_A = "11111111-2222-3333-4444-555555555555"


def typed_value(name: str) -> str:
    """Правдоподобное значение параметра по его имени (как подставил бы исполнитель)."""
    n = name.lower()
    if "phone" in n:
        return "+77000000001"
    if n.endswith(("username", "contact", "email")):
        return "a@example.com"
    if n.endswith("_id") or n == "id":
        return UUID_A
    if n.endswith(("_from", "_to", "_date", "date")) or n.startswith("date"):
        return "2026-12-01"
    if "streak" in n or n in {"restore_to", "total", "count"} or n.endswith(("_days", "_count")):
        return "7"
    raise AssertionError(f"нет типового значения для параметра {name}: допиши правило в typed_value")


def problems_for(sql: str, tables: set[str], params: dict[str, str] | None = None) -> list[str]:
    stmts = split_fix(sql)
    names = {n for s in stmts for n in __import__("re").findall(r"%\((\w+)\)s", s.sql)}
    values = {n: typed_value(n) for n in names}
    values.update(params or {})
    return stmt_problems(stmts, tables, values)


class ParamKindTest(unittest.TestCase):
    def test_kinds(self):
        cases = {
            UUID_A: "uuid", "a@example.com": "email", "+77000000001": "phone", "+990900000011": "phone",
            "42": "int", "-5": "int", "2026-12-01": "date", "2026-12-01T10:20:30": "datetime",
            "2026-12-01 10:20:30+00:00": "datetime", "true": "bool", "false": "bool",
        }
        for value, kind in cases.items():
            self.assertEqual(param_kind(value), kind, value)

    def test_rejects(self):
        for value in ["", "abc", "x" * 201, "a@example.com\n", "1\n2", "<executor.user_id>",
                      "2026-13-45", "+7700", "'; drop table users; --"]:
            self.assertIsNone(param_kind(value), repr(value))


class SplitFixTest(unittest.TestCase):
    def test_begin_commit_dropped_and_params(self):
        stmts = split_fix("BEGIN;\nUPDATE users SET a = 1 WHERE id = :uid AND n = ':x' -- :c\n;\nCOMMIT;")
        self.assertEqual(len(stmts), 1)
        s = stmts[0]
        self.assertEqual((s.kind, s.table), ("update", "users"))
        self.assertIn("%(uid)s", s.sql)
        self.assertNotIn("$1", s.sql)
        self.assertEqual(s.where_sql, "id = %(uid)s AND n = ':x'")

    def test_cast_and_percent(self):
        s = split_fix("DELETE FROM t WHERE id = cast(:a as uuid) AND n LIKE '%x' AND k = :a::text")[0]
        self.assertEqual(s.kind, "delete")
        self.assertIn("%(a)s", s.where_sql)
        self.assertIn("'%%x'", s.where_sql)
        self.assertIn("'%%x'", s.sql)

    def test_insert_has_no_where(self):
        s = split_fix("INSERT INTO t (a) SELECT :x WHERE EXISTS (SELECT 1 FROM u)")[0]
        self.assertEqual((s.kind, s.table, s.where_sql), ("insert", "t", None))

    def test_several_statements(self):
        stmts = split_fix("BEGIN; UPDATE a SET x = 1 WHERE id = :i; DELETE FROM b WHERE id = :i; COMMIT;")
        self.assertEqual([(s.kind, s.table) for s in stmts], [("update", "a"), ("delete", "b")])

    def test_unparsable(self):
        with self.assertRaises(FixSqlError):
            split_fix("UPDATE SET WHERE")


class StmtProblemsTest(unittest.TestCase):
    def test_ok(self):
        self.assertEqual(problems_for("UPDATE users SET x = 1 WHERE id = :student_id", {"users"}), [])

    def test_update_without_where(self):
        p = problems_for("update users set x=1", {"users"})
        self.assertTrue(any("WHERE" in x for x in p), p)

    def test_delete_without_where(self):
        self.assertTrue(problems_for("delete from users", {"users"}))

    def test_update_from(self):
        p = problems_for("update a set x=b.x from b where a.id = b.id", {"a"})
        self.assertTrue(any("FROM" in x for x in p), p)

    def test_delete_using(self):
        p = problems_for("delete from a using b where a.id = b.id", {"a"})
        self.assertTrue(any("USING" in x for x in p), p)

    def test_pg_sleep_in_insert_select(self):
        p = problems_for("insert into t (a) select pg_sleep(1)", {"t"})
        self.assertTrue(any("pg_sleep" in x for x in p), p)

    def test_function_in_subquery_where(self):
        p = problems_for("update t set a = 1 where id in (select id from u where pg_sleep(1) is null)", {"t"})
        self.assertTrue(any("pg_sleep" in x for x in p), p)

    def test_table_not_allowed(self):
        p = problems_for("update users set x = 1 where id = :student_id", {"groups"})
        self.assertTrue(any("users" in x for x in p), p)

    def test_returning(self):
        p = problems_for("update users set x = 1 where id = :student_id returning id", {"users"})
        self.assertTrue(any("RETURNING" in x for x in p), p)

    def test_not_dml(self):
        for sql in ("select 1", "truncate users", "drop table users", "set role x"):
            self.assertTrue(problems_for(sql, {"users"}), sql)

    def test_nested_dml_in_cte(self):
        p = problems_for("with d as (delete from b where id = :a_id returning id) update a set x = 1 where id = :a_id",
                         {"a", "b"})
        self.assertTrue(p)

    def test_for_update_lock(self):
        p = problems_for("update a set x = 1 where id in (select id from b for update)", {"a"})
        self.assertTrue(p)

    def test_newline_value(self):
        stmts = split_fix("UPDATE users SET x = 1 WHERE id = :student_id")
        p = stmt_problems(stmts, {"users"}, {"student_id": UUID_A + "\n"})
        self.assertTrue(any("student_id" in x for x in p), p)

    def test_executor_placeholder(self):
        stmts = split_fix("UPDATE users SET x = cast(:duty_user_id as uuid) WHERE id = :student_id")
        p = stmt_problems(stmts, {"users"}, {"duty_user_id": "<executor.user_id>", "student_id": UUID_A})
        self.assertTrue(any("executor.user_id" in x for x in p), p)

    def test_missing_param(self):
        stmts = split_fix("UPDATE users SET x = 1 WHERE id = :student_id")
        p = stmt_problems(stmts, {"users"}, {})
        self.assertTrue(any("student_id" in x for x in p), p)

    def test_stmt_dataclass(self):
        self.assertEqual(Stmt("update", "t", "x", None).where_sql, None)


class LiveScenariosTest(unittest.TestCase):
    def test_every_live_fix_passes(self):
        scenarios = load_all(ROOT / "kezekshi" / "references" / "scenarios")
        checked = 0
        for sc in scenarios:
            for oc in sc.outcomes:
                if oc.fix is None:
                    continue
                checked += 1
                stmts = split_fix(oc.fix.sql)
                self.assertTrue(stmts, sc.id)
                names = {n for s in stmts for n in __import__("re").findall(r"%\((\w+)\)s", s.sql)}
                values = {n: typed_value(n) for n in names}
                self.assertEqual(stmt_problems(stmts, set(oc.fix.tables), values), [], sc.id)
        self.assertGreaterEqual(checked, 8)


if __name__ == "__main__":
    unittest.main()
