"""Тесты безопасных условий исходов сценариев."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from conditions import ConditionError, check_syntax, evaluate  # noqa: E402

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
