"""Тесты безопасных условий исходов сценариев."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from conditions import (  # noqa: E402
    ConditionError, check_syntax, evaluate, evaluate_count, evaluate_when,
)

R = {
    "student": [{"id": "u1", "deleted": False}],
    "groups": [],
    "pays": [{"status": "SUCCESS"}, {"status": "FAILED"}],
}


class EvaluateTest(unittest.TestCase):
    def test_rows(self):
        self.assertTrue(evaluate("rows(groups) == 0", R))

    def test_first_field(self):
        self.assertTrue(evaluate("first(student).deleted == False", R))

    def test_count(self):
        self.assertEqual(evaluate('count(pays, "status", "FAILED")', R), 1)

    def test_bool_ops(self):
        self.assertTrue(evaluate('rows(student) == 1 and not any_row(pays, "status", "REFUND")', R))

    def test_in_and_tuple(self):
        self.assertTrue(evaluate('first(pays).status in ("SUCCESS", "PAID")', R))
        self.assertTrue(evaluate('first(pays).status not in ["X"]', R))

    def test_otherwise(self):
        self.assertTrue(evaluate("otherwise", R))

    def test_rejects_import(self):
        with self.assertRaises(ConditionError):
            evaluate("__import__('os').system('id')", R)

    def test_rejects_dunder(self):
        with self.assertRaises(ConditionError):
            evaluate("first(student).__class__", R)

    def test_rejects_bare_name_and_unknown_alias(self):
        with self.assertRaises(ConditionError):
            evaluate("student == 1", R)
        with self.assertRaises(ConditionError):
            evaluate("rows(payments) == 0", R)

    def test_rejects_other_nodes(self):
        for expr in ("1 + 1", "[x for x in (1,)]", "lambda: 1", "rows(student)[0]"):
            with self.assertRaises(ConditionError, msg=expr):
                evaluate(expr, R)

    def test_syntax_error(self):
        with self.assertRaises(ConditionError):
            evaluate("rows(", R)

    def test_missing_field_raises(self):
        with self.assertRaisesRegex(ConditionError, r"student\.status"):
            evaluate("first(student).status == 'X'", R)

    def test_first_of_empty_raises(self):
        with self.assertRaisesRegex(ConditionError, "groups"):
            evaluate("first(groups).id == 'g'", R)

    def test_count_any_row_missing_field_raises(self):
        for expr in ('count(pays, "state", "X")', 'any_row(pays, "state", "X")'):
            with self.assertRaisesRegex(ConditionError, r"pays\.state", msg=expr):
                evaluate(expr, R)

    def test_count_on_empty_result_is_zero(self):
        self.assertEqual(evaluate('count(groups, "state", "X")', R), 0)
        self.assertFalse(evaluate('any_row(groups, "state", "X")', R))

    def test_deep_expression_raises_condition_error(self):
        with self.assertRaises(ConditionError):
            evaluate("not " * 3000 + "True", R)


class TypeStrictTest(unittest.TestCase):
    """Значения разных типов не сравниваются молча: ошибка -> дежурный, а не тихое False."""

    def bad(self, expr, results):
        with self.assertRaisesRegex(ConditionError, "тип", msg=expr):
            evaluate(expr, results)

    def test_eq_bool_with_str(self):
        self.bad("first(a).deleted == True", {"a": [{"deleted": "true"}]})
        self.bad("first(a).deleted != False", {"a": [{"deleted": "false"}]})

    def test_eq_number_with_str(self):
        self.bad("first(a).n == 0", {"a": [{"n": "0"}]})

    def test_bool_with_number(self):
        self.bad("first(a).n == True", {"a": [{"n": 1}]})
        self.bad("first(a).n > False", {"a": [{"n": 1}]})

    def test_list_with_str(self):
        self.bad("first(a).roles == '{STUDENT}'", {"a": [{"roles": ["STUDENT"]}]})

    def test_in_tuple_of_other_type(self):
        self.bad("first(a).status in (1, 2)", {"a": [{"status": "1"}]})
        self.bad("first(a).n not in ('1', '2')", {"a": [{"n": 1}]})

    def test_in_db_list_of_other_type(self):
        self.bad("1 in first(a).ids", {"a": [{"ids": ["1"]}]})

    def test_two_fields_of_different_types(self):
        self.bad("first(a).x == first(a).y", {"a": [{"x": 5, "y": "5"}]})

    def test_count_and_any_row_type_mismatch(self):
        self.bad('count(a, "deleted", False)', {"a": [{"deleted": "false"}]})
        self.bad('any_row(a, "n", 1)', {"a": [{"n": True}]})

    def test_none_still_compares_with_anything(self):
        r = {"a": [{"d": None, "s": "x", "n": 0}]}
        self.assertTrue(evaluate("first(a).d == None", r))
        self.assertFalse(evaluate("first(a).s == None", r))
        self.assertTrue(evaluate("first(a).n != None", r))
        self.assertEqual(evaluate('count(a, "d", "x")', r), 0)

    def test_same_types_work(self):
        r = {"a": [{"n": 2, "f": 2.5, "b": False, "s": "X", "roles": ["STUDENT"]}]}
        self.assertTrue(evaluate("first(a).n < first(a).f", r))
        self.assertTrue(evaluate("first(a).b == False", r))
        self.assertTrue(evaluate("'STUDENT' in first(a).roles", r))
        self.assertTrue(evaluate("'TUD' in first(a).s or first(a).s in ('X', 'Y')", r))

    def test_truth_of_non_bool_raises(self):
        for expr, r in (("first(a).s and rows(a) == 1", {"a": [{"s": "false"}]}),
                        ("not first(a).d", {"a": [{"d": None}]})):
            with self.assertRaises(ConditionError, msg=expr):
                evaluate(expr, r)


class OtherwiseTest(unittest.TestCase):
    def test_otherwise_only_whole_condition(self):
        for expr in ("otherwise or rows(student) == 1", "not otherwise", "rows(student) == 0 and otherwise"):
            with self.assertRaises(ConditionError, msg=expr):
                evaluate(expr, R)
            self.assertTrue(check_syntax(expr, {"student"}), expr)


class EvaluateWhenCountTest(unittest.TestCase):
    def test_when_needs_true_false(self):
        self.assertTrue(evaluate_when("rows(student) == 1", R))
        self.assertTrue(evaluate_when('count(pays, "status", "FAILED")', R))
        with self.assertRaises(ConditionError):
            evaluate_when("first(pays).status", R)

    def test_count_needs_non_negative_integer(self):
        self.assertEqual(evaluate_count("rows(pays)", R), 2)
        self.assertEqual(evaluate_count("first(a).total", {"a": [{"total": 4}]}), 4)
        for expr, r in (("rows(pays) == 2", R), ("first(a).total", {"a": [{"total": "4"}]}),
                        ("first(a).total", {"a": [{"total": -1}]}), ("first(a).total", {"a": [{"total": 1.5}]})):
            with self.assertRaises(ConditionError, msg=expr):
                evaluate_count(expr, r)


class CheckSyntaxTest(unittest.TestCase):
    def test_unknown_alias(self):
        self.assertEqual(check_syntax("rows(payments) == 0", {"student"}),
                         ["неизвестный результат: payments"])

    def test_ok(self):
        self.assertEqual(check_syntax("otherwise", {"student"}), [])
        self.assertEqual(check_syntax("rows(student) == 0 or first(student).deleted", {"student"}), [])

    def test_deep_expression(self):
        self.assertTrue(check_syntax("not " * 3000 + "True", {"student"}))

    def test_forbidden_construct(self):
        self.assertTrue(check_syntax("__import__('os')", {"student"}))
        self.assertTrue(check_syntax("rows(", {"student"}))


if __name__ == "__main__":
    unittest.main()
