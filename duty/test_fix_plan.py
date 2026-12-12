import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fix_plan import PlanInfo, explain, plan_problems  # noqa: E402
from fix_sql import Stmt  # noqa: E402

# Сохранённые планы (EXPLAIN (FORMAT JSON)), сокращённые до нужных полей.
INDEX_PLAN = [{"Plan": {
    "Node Type": "ModifyTable", "Operation": "Update", "Relation Name": "users",
    "Total Cost": 8.5, "Plan Rows": 0,
    "Plans": [{"Node Type": "Index Scan", "Relation Name": "users", "Index Name": "users_pkey",
               "Total Cost": 8.3, "Plan Rows": 1}],
}}]
SEQ_PLAN = [{"Plan": {
    "Node Type": "ModifyTable", "Operation": "Update", "Relation Name": "payment_histories",
    "Total Cost": 2500000.0, "Plan Rows": 0,
    "Plans": [{"Node Type": "Seq Scan", "Relation Name": "payment_histories",
               "Total Cost": 2499999.0, "Plan Rows": 3}],
}}]
MANY_ROWS_PLAN = [{"Plan": {
    "Node Type": "Index Scan", "Relation Name": "lessons", "Total Cost": 900.0, "Plan Rows": 5000,
}}]
INSERT_PLAN = [{"Plan": {
    "Node Type": "ModifyTable", "Operation": "Insert", "Relation Name": "notes",
    "Total Cost": 0.01, "Plan Rows": 0,
    "Plans": [{"Node Type": "Result", "Total Cost": 0.01, "Plan Rows": 1}],
}}]
NESTED_SEQ_PLAN = [{"Plan": {
    "Node Type": "Nested Loop", "Total Cost": 100.0, "Plan Rows": 2,
    "Plans": [
        {"Node Type": "Index Scan", "Relation Name": "users", "Total Cost": 8.0, "Plan Rows": 1},
        {"Node Type": "Seq Scan", "Relation Name": "small_dict", "Total Cost": 5.0, "Plan Rows": 2},
    ],
}}]


class FakeCursor:
    def __init__(self, conn):
        self.conn = conn
        self._result = None

    def execute(self, sql, params=None):
        self.conn.log.append((sql, params))
        if sql.startswith("EXPLAIN"):
            self._result = [(self.conn.plan,)]
        elif "pg_class" in sql:
            self.conn.stats_params.append(params)
            v = self.conn.reltuples.get(params["t"])
            if v is None:
                self._result = []
            elif isinstance(v, tuple):
                self._result = [v]
            else:
                self._result = [(v, 1, params["t"])]
        else:
            self._result = []

    def fetchone(self):
        return self._result[0] if self._result else None


class FakeConn:
    def __init__(self, plan, reltuples=None, as_text=False):
        self.plan = json.dumps(plan) if as_text else plan
        self.reltuples = reltuples or {}
        self.log = []
        self.stats_params = []
        self.autocommit = False

    def cursor(self):
        return FakeCursor(self)


def stmt(kind="update", table="users"):
    return Stmt(kind, table, "UPDATE users SET a = %(a)s WHERE id = %(id)s", "id = %(id)s")


PART_PLAN = [{"Plan": {
    "Node Type": "ModifyTable", "Operation": "Update", "Relation Name": "events",
    "Total Cost": 900.0, "Plan Rows": 0,
    "Plans": [{"Node Type": "Append", "Total Cost": 900.0, "Plan Rows": 10, "Plans": [
        {"Node Type": "Seq Scan", "Schema": "public", "Relation Name": "events_p1", "Total Cost": 400.0, "Plan Rows": 5},
        {"Node Type": "Seq Scan", "Schema": "public", "Relation Name": "events_p2", "Total Cost": 400.0, "Plan Rows": 5},
    ]}],
}}]
SUBPLAN_PLAN = [{"Plan": {
    "Node Type": "Index Scan", "Relation Name": "users", "Total Cost": 20.0, "Plan Rows": 1,
    "Plans": [{"Node Type": "CTE Scan", "Parent Relationship": "InitPlan", "Plan Rows": 1, "Total Cost": 5.0,
               "Plans": [{"Node Type": "Seq Scan", "Relation Name": "audit_log", "Total Cost": 5.0, "Plan Rows": 1}]}],
}}]


class ExplainTest(unittest.TestCase):
    def test_index_plan_no_problems(self):
        conn = FakeConn(INDEX_PLAN)
        info = explain(conn, stmt(), {"a": "x", "id": "1"})
        self.assertEqual(info.est_rows, 1)  # у ModifyTable 0 — берём строки ребёнка
        self.assertEqual(info.total_cost, 8.5)
        self.assertEqual(info.seq_scans, [])
        self.assertEqual(plan_problems(info), [])

    def test_seq_scan_big_table(self):
        conn = FakeConn(SEQ_PLAN, {"payment_histories": 106_000_000.0})
        info = explain(conn, stmt(table="payment_histories"), {"a": "x", "id": "1"})
        self.assertEqual(info.seq_scans, [("payment_histories", 106_000_000.0)])
        problems = plan_problems(info)
        self.assertEqual(len(problems), 1)
        self.assertIn("payment_histories", problems[0])

    def test_seq_scan_small_table_ok(self):
        conn = FakeConn(NESTED_SEQ_PLAN, {"small_dict": 40.0})
        info = explain(conn, stmt(), {})
        self.assertEqual(info.seq_scans, [("small_dict", 40.0)])
        self.assertEqual(plan_problems(info), [])

    def test_many_rows(self):
        info = explain(FakeConn(MANY_ROWS_PLAN), stmt(), {})
        self.assertEqual(info.est_rows, 5000)
        problems = plan_problems(info)
        self.assertEqual(len(problems), 1)
        self.assertIn("5000", problems[0])

    def test_rows_at_threshold_ok(self):
        info = PlanInfo(est_rows=2000, total_cost=1.0, seq_scans=[])
        self.assertEqual(plan_problems(info), [])
        self.assertEqual(len(plan_problems(PlanInfo(2001, 1.0, []))), 1)

    def test_custom_limits(self):
        info = PlanInfo(est_rows=50, total_cost=1.0, seq_scans=[("t", 500.0)])
        self.assertEqual(len(plan_problems(info, row_limit=2, big_table=100)), 2)

    def test_stats_unknown_is_problem(self):
        info = PlanInfo(est_rows=1, total_cost=1.0, seq_scans=[("t", -1.0)])
        self.assertEqual(len(plan_problems(info)), 1)

    def test_partitions_summed_by_root(self):
        # каждая партиция меньше лимита, вместе — больше
        conn = FakeConn(PART_PLAN, {"events_p1": (60_000.0, 10, "public.events"),
                                    "events_p2": (60_000.0, 10, "public.events")})
        info = explain(conn, stmt(table="events"), {})
        self.assertEqual(info.seq_scans, [("public.events", 120_000.0)])
        problems = plan_problems(info)
        self.assertEqual(len(problems), 1)
        self.assertIn("public.events", problems[0])
        self.assertEqual(conn.stats_params[0], {"s": "public", "t": "events_p1"})

    def test_partitions_small_sum_ok(self):
        conn = FakeConn(PART_PLAN, {"events_p1": (10.0, 1, "public.events"),
                                    "events_p2": (10.0, 1, "public.events")})
        self.assertEqual(plan_problems(explain(conn, stmt(), {})), [])

    def test_seq_scan_inside_subplan_cte(self):
        conn = FakeConn(SUBPLAN_PLAN, {"audit_log": 5_000_000.0})
        info = explain(conn, stmt(), {})
        self.assertEqual(info.seq_scans, [("audit_log", 5_000_000.0)])
        self.assertEqual(len(plan_problems(info)), 1)

    def test_never_analyzed_zero_tuples_with_pages(self):
        conn = FakeConn(SEQ_PLAN, {"payment_histories": (0.0, 5000, "payment_histories")})
        info = explain(conn, stmt(), {})
        self.assertEqual(info.seq_scans, [("payment_histories", -1.0)])
        self.assertEqual(len(plan_problems(info)), 1)

    def test_empty_table_zero_pages_ok(self):
        conn = FakeConn(SEQ_PLAN, {"payment_histories": (0.0, 0, "payment_histories")})
        self.assertEqual(plan_problems(explain(conn, stmt(), {})), [])

    def test_timeouts_after_begin_before_explain(self):
        conn = FakeConn(INDEX_PLAN)
        explain(conn, stmt(), {})
        sqls = [s for s, _ in conn.log]
        self.assertEqual(sqls[:4], ["BEGIN READ ONLY", "SET LOCAL lock_timeout = '2s'",
                                    "SET LOCAL statement_timeout = '10s'",
                                    "EXPLAIN (FORMAT JSON) " + stmt().sql])

    def test_insert_plan(self):
        info = explain(FakeConn(INSERT_PLAN), stmt("insert", "notes"), {})
        self.assertEqual(info.est_rows, 1)
        self.assertEqual(plan_problems(info), [])

    def test_plan_as_json_text(self):
        info = explain(FakeConn(INDEX_PLAN, as_text=True), stmt(), {})
        self.assertEqual(info.est_rows, 1)

    def test_read_only_transaction_without_analyze(self):
        conn = FakeConn(SEQ_PLAN, {"payment_histories": 5.0})
        explain(conn, stmt(), {"a": "x", "id": "1"})
        self.assertTrue(conn.autocommit)
        sqls = [s for s, _ in conn.log]
        self.assertEqual(sqls[0], "BEGIN READ ONLY")
        self.assertEqual(sqls[-1], "ROLLBACK")
        explains = [s for s in sqls if s.startswith("EXPLAIN")]
        self.assertEqual(explains, ["EXPLAIN (FORMAT JSON) " + stmt().sql])
        self.assertNotIn("ANALYZE", "".join(sqls))
        params = [p for s, p in conn.log if s.startswith("EXPLAIN")][0]
        self.assertEqual(params, {"a": "x", "id": "1"})

    def test_rollback_on_error(self):
        class Boom(FakeConn):
            def cursor(self):
                cur = super().cursor()
                orig = cur.execute

                def execute(sql, params=None):
                    orig(sql, params)
                    if sql.startswith("EXPLAIN"):
                        raise RuntimeError("boom")
                cur.execute = execute
                return cur
        conn = Boom(INDEX_PLAN)
        with self.assertRaises(RuntimeError):
            explain(conn, stmt(), {})
        self.assertEqual(conn.log[-1][0], "ROLLBACK")

    def test_only_used_params_passed(self):
        conn = FakeConn(INDEX_PLAN)
        explain(conn, stmt(), {"a": "x", "id": "1", "unused": "zzz"})
        params = [p for s, p in conn.log if s.startswith("EXPLAIN")][0]
        self.assertNotIn("unused", params)


if __name__ == "__main__":
    unittest.main()
