import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from fixture_format import Fixture, load_fixture  # noqa: E402
from journal_db import open_journal  # noqa: E402
from pipeline import Deps  # noqa: E402
from replay import Mismatch, replay_cases, replay_fixtures  # noqa: E402
from test_agent_tools import make_cfg  # noqa: E402
from test_pipeline import (NOW, SCENARIOS, FakeClient, StubAgent,  # noqa: E402
                           fixture_executor)
from triage import build_index  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
FIXTURES = REPO / "eval" / "scenarios"
LOCKED = FIXTURES / "lesson-locked"


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = make_cfg(self.root)
        self.journal = open_journal(self.root / "journal.sqlite")
        self.addCleanup(self.journal.close)
        self.agent = StubAgent()

    def deps(self, client, fixture: Fixture | None = None, execute=None) -> Deps:
        execute = execute or (fixture_executor(fixture.results) if fixture else None)
        return Deps(cfg=self.cfg, client=client, scenarios=SCENARIOS,
                    index=build_index(list(SCENARIOS.values())), execute=execute,
                    journal=self.journal, agent=self.agent, now=lambda: NOW)

    def one_fixture_root(self, *names: str) -> Path:
        root = self.root / "fx"
        (root / "lesson-locked").mkdir(parents=True)
        for n in names:
            shutil.copy(LOCKED / n, root / "lesson-locked" / n)
        return root

    def test_replay_matches_expected_outcome(self):
        root = self.one_fixture_root("3-ps-zero.yaml")
        got = replay_fixtures(root, lambda fx: self.deps(FakeClient(scenario_id="lesson-locked"), fx))
        self.assertEqual(got, [])
        self.assertEqual(self.agent.calls, [])

    def test_replay_detects_wrong_outcome(self):
        # сортировка выбрала другой сценарий, чем папка фикстуры
        root = self.one_fixture_root("3-ps-zero.yaml")
        got = replay_fixtures(root, lambda fx: self.deps(FakeClient(scenario_id="appeal-fix"), fx))
        self.assertEqual(len(got), 1)
        self.assertIsInstance(got[0], Mismatch)
        self.assertEqual(got[0].fixture, "lesson-locked/3-ps-zero.yaml")
        self.assertIn("lesson-locked", got[0].expected)
        self.assertIn("appeal-fix", got[0].got)

    def test_replay_detects_wrong_outcome_number(self):
        # тот же сценарий, но данные дают другой исход: берём фикстуру 0 с ожиданием 3
        root = self.one_fixture_root("3-ps-zero.yaml")
        other = load_fixture(LOCKED / "otherwise-no-lock.yaml")
        got = replay_fixtures(root, lambda fx: self.deps(FakeClient(scenario_id="lesson-locked"),
                                                         execute=fixture_executor(other.results)))
        self.assertEqual(len(got), 1)
        self.assertIn("исход 3", got[0].expected)

    def test_replay_all_repo_fixtures_with_correct_triage(self):
        # сортировка «идеальная»: возвращает id папки; расхождений быть не должно
        def make(fx: Fixture) -> Deps:
            return self.deps(FakeClient(scenario_id=fx.path.parent.name), fx)

        self.assertEqual(replay_fixtures(FIXTURES, make), [])
        # исходы «отдать агенту» дошли до заглушки, настоящего агента здесь нет
        self.assertTrue(self.agent.calls)

    def test_replay_cases_writes_runs_and_summary(self):
        inbox = self.root / "inbox"
        (inbox / "src-1").mkdir(parents=True)
        fx = load_fixture(LOCKED / "3-ps-zero.yaml")
        (inbox / "src-1" / "task.md").write_text(fx.text, encoding="utf-8")
        case = self.root / "E99.md"
        case.write_text('---\nid: E99\nsource: "src-1"\nplaybook: "5-02"\narea: "lessons"\n---\n## Суть\nx\n',
                        encoding="utf-8")
        missing = self.root / "E98.md"
        missing.write_text('---\nid: E98\nsource: "nope"\nplaybook: "x"\narea: "a"\n---\n', encoding="utf-8")
        deps = self.deps(FakeClient(scenario_id="lesson-locked"), fx)
        out = self.root / "runs" / "t"
        summary = replay_cases([case, missing], inbox, deps, out_dir=out)
        self.assertTrue(summary.is_file())
        text = summary.read_text(encoding="utf-8")
        self.assertIn("### E99", text)
        self.assertIn("### E98", text)
        self.assertIn("нет task.md", text)
        self.assertIn("lesson-locked", text)
        raw = (out / "E99.md").read_text(encoding="utf-8")
        self.assertIn("Ответ в чат", raw)
        # сводка читается eval/score.py
        sys.path.insert(0, str(REPO / "eval"))
        import score
        import re
        blocks = re.split(r"(?m)^### (E\d+)\s*$", text)
        self.assertEqual([blocks[i] for i in range(1, len(blocks), 2)], ["E98", "E99"])
        self.assertTrue(score.chat_reply(blocks[4]))


if __name__ == "__main__":
    unittest.main()
