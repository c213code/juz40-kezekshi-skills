import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from run_scenario import MISSING_CONTACT, FillError, fill, run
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

    def test_fix_params(self):
        r = run(S_FIX, "a@example.com", fake(STUDENT_AND_GROUPS))
        self.assertEqual(r.fix_params, {"student_id": "u1", "expected_rows": 1})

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


if __name__ == "__main__":
    unittest.main()
