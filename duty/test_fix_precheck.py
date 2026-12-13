import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import yaml  # noqa: E402

import _paths  # noqa: F401,E402
from scenario import load  # noqa: E402
from fix_precheck import Precheck, precheck  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SCENARIO = ROOT / "kezekshi" / "references" / "scenarios" / "streak" / "streak-restore.yaml"
FIXTURE = ROOT / "eval" / "scenarios" / "streak-restore" / "4-glued.yaml"
OUTCOME = 4  # склейка: expected_rows = first(plan).total


def _saved():
    results = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))["results"]
    return {
        "scenario_id": "streak-restore", "outcome": OUTCOME,
        "params": {"student_id": "s1", "duty_user_id": "d1", "unwaived_from": "2026-12-05",
                   "gap_to": "2026-12-05", "streak_before": "12", "restore_to": "16", "cur_streak": "4"},
        "expected_rows": 3, "results": results, "case_ref": "x",
    }


class FakeExec:
    """Отвечает на streak-restore-plan с заданным total; запоминает вызовы."""

    def __init__(self, total=None, error=None):
        self.total, self.error, self.calls = total, error, []

    def __call__(self, query_id, params):
        self.calls.append((query_id, dict(params)))
        if self.error:
            raise self.error
        row = copy.deepcopy(_saved()["results"][query_id][0])
        row["total"] = self.total
        return [row]


class PrecheckTest(unittest.TestCase):
    def setUp(self):
        self.s = load(SCENARIO)

    def test_same_rows_ok(self):
        ex = FakeExec(total=3)
        r = precheck(self.s, OUTCOME, _saved(), ex)
        self.assertEqual(r, Precheck(expected=3, ok=True, reason=""))

    def test_params_restricted_to_query_names(self):
        ex = FakeExec(total=3)
        precheck(self.s, OUTCOME, _saved(), ex)
        self.assertEqual(ex.calls, [("streak-restore-plan", {"student_id": "s1"})])

    def test_changed(self):
        r = precheck(self.s, OUTCOME, _saved(), FakeExec(total=5))
        self.assertFalse(r.ok)
        self.assertEqual(r.expected, 5)
        self.assertEqual(r.reason, "данные изменились: было 3, сейчас 5")

    def test_over_limit(self):
        saved = _saved()
        saved["expected_rows"] = 201
        r = precheck(self.s, OUTCOME, saved, FakeExec(total=201))
        self.assertFalse(r.ok)
        self.assertEqual(r.reason, "больше 200 строк — только с ноутбука")

    def test_limit_boundary_ok(self):
        saved = _saved()
        saved["expected_rows"] = 200
        self.assertTrue(precheck(self.s, OUTCOME, saved, FakeExec(total=200)).ok)

    def test_zero(self):
        saved = _saved()
        saved["expected_rows"] = 0
        r = precheck(self.s, OUTCOME, saved, FakeExec(total=0))
        self.assertFalse(r.ok)
        self.assertEqual(r.reason, "0 строк — править нечего")

    def test_executor_error(self):
        r = precheck(self.s, OUTCOME, _saved(), FakeExec(error=RuntimeError("таймаут")))
        self.assertFalse(r.ok)
        self.assertTrue(r.reason.startswith("предпроверка не выполнилась: "))
        self.assertIn("таймаут", r.reason)

    def test_missing_param(self):
        saved = _saved()
        del saved["params"]["student_id"]
        r = precheck(self.s, OUTCOME, saved, FakeExec(total=3))
        self.assertFalse(r.ok)
        self.assertTrue(r.reason.startswith("предпроверка не выполнилась: "))

    def test_malformed_saved(self):
        saved = _saved()
        del saved["expected_rows"]
        r = precheck(self.s, OUTCOME, saved, FakeExec(total=3))
        self.assertFalse(r.ok)
        self.assertTrue(r.reason.startswith("предпроверка не выполнилась: "))

    def test_saved_not_mutated(self):
        saved = _saved()
        precheck(self.s, OUTCOME, saved, FakeExec(total=9))
        self.assertEqual(saved["results"]["streak-restore-plan"][0]["total"], 3)

    def test_outcome_without_fix(self):
        r = precheck(self.s, 0, _saved(), FakeExec(total=3))
        self.assertFalse(r.ok)
        self.assertTrue(r.reason.startswith("предпроверка не выполнилась: "))


if __name__ == "__main__":
    unittest.main()
