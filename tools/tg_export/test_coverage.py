"""Тесты покрытия обращений сценариями на синтетических метках."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import coverage

SCRIPT = Path(coverage.__file__).resolve()


def lab(scenario, chat="Чат А", qid=1):
    return {"chat": chat, "question_id": qid, "scenario": scenario}


class CoverageTest(unittest.TestCase):
    def test_brief_case(self):
        # Пример из задачи: not-a-request не входит в знаменатель, null — входит
        labels = [lab("a"), lab("a"), lab(None), lab("not-a-request")]
        self.assertEqual(coverage.coverage(labels, {"a"})["всего"], 66.7)

    def test_per_chat(self):
        labels = [
            lab("a", "Чат А"), lab("b", "Чат А"),
            lab("a", "Чат Б"), lab("a", "Чат Б"), lab(None, "Чат Б"),
            lab("not-a-request", "Чат Б"),
        ]
        res = coverage.coverage(labels, {"a"})
        self.assertEqual(res["Чат А"], 50.0)
        self.assertEqual(res["Чат Б"], 66.7)
        self.assertEqual(res["всего"], 60.0)

    def test_chat_without_requests_is_zero(self):
        # В чате только не-обращения: деления на ноль нет, доля 0
        labels = [lab("a", "Чат А"), lab("not-a-request", "Чат Б")]
        res = coverage.coverage(labels, {"a"})
        self.assertEqual(res["Чат Б"], 0.0)
        self.assertEqual(res["всего"], 100.0)

    def test_empty_labels(self):
        self.assertEqual(coverage.coverage([], {"a"}), {"всего": 0.0})

    def test_top_scenarios(self):
        labels = [lab("b"), lab("a"), lab("b"), lab("c"), lab("a"), lab("b"),
                  lab(None), lab(None), lab(None), lab(None),
                  lab("not-a-request"), lab("not-a-request"), lab("not-a-request"),
                  lab("not-a-request")]
        # null и not-a-request не сценарии; при равенстве — по алфавиту
        self.assertEqual(coverage.top_scenarios(labels, 2), ["b", "a"])
        self.assertEqual(coverage.top_scenarios(labels, 10), ["b", "a", "c"])
        self.assertEqual(coverage.top_scenarios([lab("z"), lab("y")], 1), ["y"])

    def test_scenario_ids_from_folder(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "accounts").mkdir()
            (Path(d) / "accounts" / "login-failed.yaml").write_text("id: login-failed\n")
            (Path(d) / "surveys").mkdir()
            (Path(d) / "surveys" / "survey-not-showing.yaml").write_text("id: x\n")
            (Path(d) / "README.md").write_text("не сценарий\n")
            (Path(d) / "surveys" / "notes.txt").write_text("не сценарий\n")
            self.assertEqual(coverage.scenario_ids(Path(d)),
                             {"login-failed", "survey-not-showing"})


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.labels = Path(self.tmp.name) / "labels.jsonl"
        rows = [lab("a", "Чат А", 1), lab("a", "Чат А", 2), lab("b", "Чат Б", 3),
                lab(None, "Чат Б", 4), lab("not-a-request", "Чат Б", 5)]
        self.labels.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), str(self.labels), *args],
                              capture_output=True, text=True)

    def test_top(self):
        res = self.run_cli("--top", "1")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("сценарии: a", res.stdout)
        self.assertIn("Чат А: 100.0%", res.stdout)
        self.assertIn("Чат Б: 0.0%", res.stdout)
        self.assertIn("всего: 50.0%", res.stdout)

    def test_scenarios_folder(self):
        folder = Path(self.tmp.name) / "scenarios"
        (folder / "x").mkdir(parents=True)
        (folder / "x" / "b.yaml").write_text("id: b\n")
        res = self.run_cli("--scenarios", str(folder))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Чат Б: 50.0%", res.stdout)
        self.assertIn("всего: 25.0%", res.stdout)

    def test_needs_mode(self):
        # Без --top и без --scenarios — ошибка разбора аргументов
        self.assertNotEqual(self.run_cli().returncode, 0)


if __name__ == "__main__":
    unittest.main()
