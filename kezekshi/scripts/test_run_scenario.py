import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from run_scenario import MISSING_CONTACT, FillError, fill, filled_values, run
from scenario import Fix, InputSpec, Outcome, Scenario, Step

U1 = {"id": "u1", "status": "ACTIVE"}


def make(outcomes, steps=None, inputs=None):
    return Scenario(
        id="t", title="t", area="a", signs=[],
        inputs=inputs if inputs is not None else [InputSpec("contact", "email_or_phone", True)],
        steps=steps if steps is not None else [
            Step("student-by-contact", "student", {"contact": "input.contact"}),
            Step("groups-student-memberships", "groups", {"student_id": "student.id"}),
        ],
        outcomes=outcomes, examples=[], verified={}, path=Path("t.yaml"))


S = make([
    Outcome("rows(student) == 0", "нет аккаунта", "ничего", None, None, None),
    Outcome("rows(groups) == 0", "нет групп", "добавить", "money", None, None),
    Outcome("otherwise", None, "", None, "agent", None),
])
S_FILL_GROUP_NAME = make([
    Outcome("otherwise", "Топ {groups.name}", "", None, None, None),
])
S_FIX = make([
    Outcome("rows(student) == 1", "ок", "правка", "data", None,
            Fix("UPDATE x", {"student_id": "student.id"}, ["x"], "pre", "rows(groups)", "ver")),
    Outcome("otherwise", None, "", None, "agent", None),
])
S_EVICT = make([
    Outcome("rows(student) == 1", "ок", "сбрось кеш", "data", None, None, "userProfileCache::{student.id}"),
    Outcome("otherwise", None, "", None, "agent", None),
])
STUDENT_AND_GROUPS = {"student-by-contact": [U1], "groups-student-memberships": [{"name": "G1"}]}


def fake(data):
    def execute(query, params):
        return data[query]
    return execute


def recording(calls, data):
    def execute(query, params):
        calls.append((query, dict(params)))
        return data[query]
    return execute


class RunTests(unittest.TestCase):
    def test_first_matching_outcome(self):
        r = run(S, "логин a@example.com", fake({"student-by-contact": [], "groups-student-memberships": []}))
        self.assertEqual(r.outcome, 0)
        self.assertEqual(r.answer, S.outcomes[0].answer)
        self.assertEqual(r.duty, "ничего")
        self.assertIsNone(r.fallback)
        self.assertIsNone(r.fix_params)

    def test_risk_and_duty_passed(self):
        r = run(S, "a@example.com", fake({"student-by-contact": [U1], "groups-student-memberships": []}))
        self.assertEqual((r.outcome, r.risk, r.duty), (1, "money", "добавить"))

    def test_params_from_previous_step(self):
        calls = []
        run(S, "a@example.com", recording(calls, STUDENT_AND_GROUPS))
        self.assertEqual(calls[0], ("student-by-contact", {"contact": "a@example.com"}))
        self.assertEqual(calls[1], ("groups-student-memberships", {"student_id": "u1"}))

    def test_missing_contact(self):
        r = run(S, "сабақ ашылмай тұр", fake({}))
        self.assertEqual((r.outcome, r.answer, r.fallback), (None, MISSING_CONTACT, None))
        self.assertEqual((r.duty, r.risk), ("", None))

    def test_two_contacts_go_to_agent(self):
        r = run(S, "a@example.com b@example.com", fake({}))
        self.assertEqual(r.fallback, "agent")
        self.assertIn("неоднозначный контакт", r.reason)

    def test_empty_fill_goes_to_agent(self):
        r = run(S_FILL_GROUP_NAME, "a@example.com",
                fake({"student-by-contact": [U1], "groups-student-memberships": []}))
        self.assertEqual(r.fallback, "agent")
        self.assertIsNone(r.answer)
        self.assertIn("groups", r.reason)
        self.assertEqual(len(r.results["student"]), 1)

    def test_missing_field_goes_to_agent(self):
        s = make([Outcome("first(student).status == 'ACTIVE'", "ок", "", None, None, None),
                  Outcome("otherwise", None, "", None, "agent", None)])
        r = run(s, "a@example.com",
                fake({"student-by-contact": [{"id": "u1"}], "groups-student-memberships": []}))
        self.assertEqual(r.fallback, "agent")
        self.assertIn("student.status", r.reason)

    def test_step_after_empty_alias_is_skipped(self):
        calls = []
        r = run(S, "a@example.com", recording(calls, {"student-by-contact": []}))
        self.assertEqual(r.outcome, 0)
        self.assertEqual([c[0] for c in calls], ["student-by-contact"])

    def test_condition_on_skipped_step_goes_to_agent(self):
        s = make([Outcome("rows(groups) == 0", "x", "", None, None, None),
                  Outcome("otherwise", None, "", None, "agent", None)])
        r = run(s, "a@example.com", fake({"student-by-contact": []}))
        self.assertEqual(r.fallback, "agent")
        self.assertIn("groups", r.reason)

    def test_empty_string_param_goes_to_agent(self):
        calls = []
        r = run(S, "a@example.com", recording(calls, {"student-by-contact": [{"id": ""}]}))
        self.assertEqual(r.fallback, "agent")
        self.assertIn("student.id", r.reason)
        self.assertEqual(len(calls), 1)

    def test_zero_param_is_valid(self):
        calls = []
        run(S, "a@example.com", recording(calls, {"student-by-contact": [{"id": 0}],
                                                 "groups-student-memberships": []}))
        self.assertEqual(calls[1][1], {"student_id": "0"})

    def test_empty_fix_param_goes_to_agent(self):
        r = run(S_FIX, "a@example.com", fake({"student-by-contact": [{"id": "  "}],
                                              "groups-student-memberships": []}))
        self.assertEqual(r.fallback, "agent")

    def test_fallback_duty_is_filled(self):
        s = make([Outcome("otherwise", None, "проверь {student.id}", None, "agent", None)])
        r = run(s, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual((r.fallback, r.duty), ("agent", "проверь u1"))

    def test_fallback_duty_fill_error_keeps_raw(self):
        s = make([Outcome("otherwise", None, "группа {groups.name}", None, "agent", None)])
        r = run(s, "a@example.com", fake({"student-by-contact": [U1], "groups-student-memberships": []}))
        self.assertEqual((r.outcome, r.fallback, r.duty), (0, "agent", "группа {groups.name}"))
        self.assertIn("groups", r.reason)

    def test_duty_fill_error_goes_to_agent(self):
        s = make([Outcome("otherwise", "ок", "группа {groups.name}", None, None, None)])
        r = run(s, "a@example.com", fake({"student-by-contact": [U1], "groups-student-memberships": []}))
        self.assertEqual((r.fallback, r.answer), ("agent", None))

    def test_param_missing_field_goes_to_agent(self):
        r = run(S, "a@example.com", fake({"student-by-contact": [{"x": 1}]}))
        self.assertEqual(r.fallback, "agent")
        self.assertIn("student.id", r.reason)

    def test_executor_error_goes_to_agent(self):
        def boom(query, params):
            if query == "groups-student-memberships":
                raise RuntimeError("база недоступна")
            return [U1]
        r = run(S, "a@example.com", boom)
        self.assertEqual(r.fallback, "agent")
        self.assertIn("база недоступна", r.reason)
        self.assertIn("student", r.results)

    def test_otherwise_agent(self):
        s = make([Outcome("rows(student) == 0", "x", "", None, None, None),
                  Outcome("otherwise", None, "", None, "agent", None)])
        r = run(s, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual((r.outcome, r.fallback, r.answer), (1, "agent", None))

    def test_evict_key_filled(self):
        r = run(S_EVICT, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual(r.evict_key, "userProfileCache::u1")
        self.assertIsNone(r.fallback)
        self.assertIsNone(r.fix_params)

    def test_evict_key_empty_value_goes_to_agent(self):
        data = {"student-by-contact": [{"id": ""}], "groups-student-memberships": []}
        r = run(S_EVICT, "a@example.com", fake(data))
        self.assertEqual(r.fallback, "agent")
        self.assertIsNone(r.evict_key)

    def test_no_evict_key_by_default(self):
        r = run(S_FIX, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertIsNone(r.evict_key)

    def test_fix_params(self):
        r = run(S_FIX, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual(r.fix_params, {"student_id": "u1", "expected_rows": 1})

    def test_fix_params_executor_placeholder(self):
        s = make([Outcome("rows(student) == 1", "ок", "правка", "data", None,
                          Fix("UPDATE x", {"student_id": "student.id", "duty_user_id": "executor.user_id"},
                              ["x"], "pre", "rows(groups)", "ver")),
                  Outcome("otherwise", None, "", None, "agent", None)])
        r = run(s, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual(r.fix_params, {"student_id": "u1", "duty_user_id": "<executor.user_id>", "expected_rows": 1})

    def test_wrongly_typed_value_goes_to_agent(self):
        s = make([Outcome("first(student).deleted == True", "удалён", "", None, None, None),
                  Outcome("otherwise", "живой", "", None, None, None)])
        r = run(s, "a@example.com", fake({"student-by-contact": [{"id": "u1", "deleted": "true"}],
                                          "groups-student-memberships": []}))
        self.assertEqual((r.outcome, r.fallback), (None, "agent"))
        self.assertIn("разных типов", r.reason)

    def test_non_bool_condition_goes_to_agent(self):
        s = make([Outcome("first(student).status", "x", "", None, None, None),
                  Outcome("otherwise", "y", "", None, None, None)])
        r = run(s, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual(r.fallback, "agent")

    def test_bool_expected_rows_goes_to_agent(self):
        s = make([Outcome("rows(student) == 1", "ок", "правка", "data", None,
                          Fix("UPDATE x", {"student_id": "student.id"}, ["x"], "pre", "rows(groups) == 1", "ver")),
                  Outcome("otherwise", None, "", None, "agent", None)])
        r = run(s, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual((r.fallback, r.fix_params), ("agent", None))
        self.assertIn("целое", r.reason)

    def test_fill_in_duty_and_input(self):
        s = make([Outcome("otherwise", "Логин {input.contact}", "группа {groups.name}", None, None, None)])
        r = run(s, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual((r.answer, r.duty), ("Логин a@example.com", "группа G1"))

    def test_optional_input_missing_is_ok(self):
        s = make([Outcome("otherwise", "ок", "", None, None, None)],
                 steps=[Step("q", "q", {})],
                 inputs=[InputSpec("contact", "email_or_phone", False)])
        r = run(s, "ничего", fake({"q": []}))
        self.assertEqual(r.answer, "ок")


class FillTests(unittest.TestCase):
    def test_fill_almaty(self):
        self.assertEqual(fill("{x.at|almaty}", {"x": [{"at": "2026-11-16T16:51:00"}]}, {}), "16.11 21:51")

    def test_fill_date_variants(self):
        for v in ["2026-11-16T16:51:00", "2026-11-16 16:51:00", "2026-11-16T16:51:00.123Z",
                  "2026-11-16T16:51:00Z", "2026-11-16T16:51", datetime(2026, 11, 16, 16, 51)]:
            r = {"x": [{"at": v}]}
            self.assertEqual(fill("{x.at|date}", r, {}), "16.11", v)
            self.assertEqual(fill("{x.at|almaty}", r, {}), "16.11 21:51", v)

    def test_almaty_crosses_midnight(self):
        self.assertEqual(fill("{x.at|almaty}", {"x": [{"at": "2026-11-16T20:30:00"}]}, {}), "17.11 01:30")

    def test_filled_values_with_filters(self):
        r = {"a": [{"d": "2026-11-16T16:51:00", "n": 5}]}
        self.assertEqual(filled_values("{a.d|date} және {a.n} және {input.c}", r, {"c": "x"}),
                         ["16.11", "5", "x"])

    def test_filled_values_errors_like_fill(self):
        with self.assertRaises(FillError):
            filled_values("{a.d}", {}, {})

    def test_bad_date(self):
        with self.assertRaises(FillError):
            fill("{x.at|date}", {"x": [{"at": "не дата"}]}, {})

    def test_unknown_filter(self):
        with self.assertRaises(FillError):
            fill("{x.at|foo}", {"x": [{"at": "2026-11-16"}]}, {})

    def test_plain_and_input(self):
        self.assertEqual(fill("{x.n} {input.c}", {"x": [{"n": 5}]}, {"c": "a"}), "5 a")

    def test_none_value_fails(self):
        with self.assertRaises(FillError):
            fill("{x.n}", {"x": [{"n": None}]}, {})

    def test_missing_input_and_field(self):
        with self.assertRaises(FillError):
            fill("{input.c}", {}, {})
        with self.assertRaises(FillError) as cm:
            fill("{x.n}", {"x": [{"m": 1}]}, {})
        self.assertIn("x.n", str(cm.exception))



# ---------- CLI ----------

import io  # noqa: E402
import json  # noqa: E402
import tempfile  # noqa: E402
from contextlib import redirect_stderr, redirect_stdout  # noqa: E402

from run_scenario import main  # noqa: E402

CLI_YAML = """\
id: cli-demo
title: Демо сценарий
area: demo
signs: ["демо"]
inputs:
  contact: {from: text, kind: email_or_phone, required: true}
steps:
  - query: student-by-contact
    as: student
    params: {contact: input.contact}
  - query: groups-student-memberships
    as: groups
    params: {student_id: student.id}
outcomes:
  - when: "rows(student) == 0"
    answer: "Аккаунт табылмады."
    duty: "ничего, отправь ответ"
  - when: "rows(groups) == 0"
    answer: "Топқа қосылмағансыз."
    duty: "проверь оплату"
    risk: money
    fix:
      sql: "UPDATE groups_students SET active = true WHERE student_id = :student_id"
      params: {student_id: student.id}
      tables: [groups_students]
      precheck: groups-student-memberships
      expected_rows: "rows(groups)"
      verify: groups-student-memberships
  - when: "rows(groups) == 1"
    answer: "Бәрі дұрыс."
    duty: "ничего, отправь ответ"
  - when: otherwise
    fallback: agent
    duty: "разберись сам"
"""


class CliTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)
        sc = self.dir / "root" / "scenarios" / "demo"
        sc.mkdir(parents=True)
        (sc / "cli-demo.yaml").write_text(CLI_YAML, encoding="utf-8")
        self.root = str(self.dir / "root")
        self.text = self.dir / "text.txt"
        self.text.write_text("не видит урок, user1@example.com", encoding="utf-8")

    def call(self, results, sid="cli-demo", text=None):
        res = self.dir / "results.json"
        res.write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        argv = [sid, "--text", str(text or self.text), "--results", str(res), "--root", self.root]
        with redirect_stdout(out), redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_missing_first_query(self):
        code, out, _ = self.call({})
        self.assertEqual(code, 3)
        self.assertEqual(out.strip(), 'нужен запрос: student-by-contact {"contact": "user1@example.com"}')

    def test_missing_second_query(self):
        code, out, _ = self.call({"student-by-contact": [{"id": "u1"}]})
        self.assertEqual(code, 3)
        self.assertEqual(out.strip(), 'нужен запрос: groups-student-memberships {"student_id": "u1"}')

    def test_complete_format(self):
        code, out, _ = self.call({"student-by-contact": [{"id": "u1"}],
                                  "groups-student-memberships": [{"g": 1}]})
        self.assertEqual(code, 0)
        lines = out.splitlines()
        self.assertEqual(lines[0], "**Ответ в чат**")
        self.assertIn("Бәрі дұрыс.", out)
        self.assertIn("**Тебе:** ничего, отправь ответ", out)
        self.assertIn("**Причина:** Демо сценарий, исход 2", out)

    def test_risk_and_fix_params(self):
        code, out, _ = self.call({"student-by-contact": [{"id": "u1"}],
                                  "groups-student-memberships": []})
        self.assertEqual(code, 0)
        self.assertIn("**Тебе:** [risk: money] проверь оплату", out)
        block = out.split("```json")[1].split("```")[0]
        self.assertEqual(json.loads(block), {"student_id": "u1", "expected_rows": 0})

    def test_fallback_exit_4(self):
        code, out, _ = self.call({"student-by-contact": [{"id": "u1"}],
                                  "groups-student-memberships": [{"g": 1}, {"g": 2}]})
        self.assertEqual(code, 4)
        self.assertEqual(out.splitlines()[0], "**Сценарий не подошёл**")
        self.assertNotIn("Ответ в чат", out)
        self.assertIn("**Тебе:** разберись сам", out)

    def test_missing_contact(self):
        t = self.dir / "empty.txt"
        t.write_text("не видит урок", encoding="utf-8")
        code, out, _ = self.call({}, text=t)
        self.assertEqual(code, 0)
        self.assertIn(MISSING_CONTACT, out)

    def test_bad_inputs_exit_2(self):
        res = self.dir / "results.json"
        base = ["cli-demo", "--text", str(self.text), "--results", str(res), "--root", self.root]
        cases = ["not json", "[]", '{"q": 5}', '{"q": [1]}']
        for body in cases:
            res.write_text(body, encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main(base)
            self.assertEqual(code, 2, body)
            self.assertIn("results.json" if "json" not in body or body != "not json" else "--results", err.getvalue())
        res.write_text("{}", encoding="utf-8")
        for argv in (base[:2] + [str(self.dir / "nope.txt")] + base[3:],
                     base[:4] + [str(self.dir / "nope.json")] + base[5:]):
            err = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                self.assertEqual(main(argv), 2)
            self.assertTrue(err.getvalue())

    def test_same_query_different_params_exit_5(self):
        y = CLI_YAML.replace("""  - query: groups-student-memberships
    as: groups
    params: {student_id: student.id}
""", """  - query: groups-student-memberships
    as: groups
    params: {student_id: student.id}
  - query: groups-student-memberships
    as: groups2
    params: {student_id: input.contact}
""")
        (self.dir / "root" / "scenarios" / "demo" / "cli-demo.yaml").write_text(y, encoding="utf-8")
        code, out, err = self.call({"student-by-contact": [{"id": "u1"}],
                                    "groups-student-memberships": []})
        self.assertEqual(code, 5)
        self.assertIn("запрос groups-student-memberships вызван дважды с разными параметрами", err)

    def test_malformed_scenario_exit_2_without_traceback(self):
        (self.dir / "root" / "scenarios" / "demo" / "cli-demo.yaml").write_text("id: [", encoding="utf-8")
        code, out, err = self.call({})
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("cli-demo.yaml", err)
        self.assertNotIn("Traceback", err)

    def test_unknown_id(self):
        code, out, err = self.call({}, sid="no-such")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("no-such", err)


if __name__ == "__main__":
    unittest.main()
