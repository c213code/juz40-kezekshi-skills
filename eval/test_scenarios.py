"""Фикстуры сценариев v3: покрытие исходов и прогон `run` на каждой фикстуре.

Реальные сценарии — `kezekshi/references/scenarios/`, фикстуры — `eval/scenarios/<id>/*.yaml`.
Пока сценариев и фикстур нет, проверки на реальном дереве проходят вхолостую;
сами правила проверяются на синтетических парах во временной папке.
"""
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "kezekshi" / "scripts"))

from check_playbooks import check_tree  # noqa: E402
from scenario import InputSpec, Outcome, Scenario, Step  # noqa: E402
from scenario_fixtures import (  # noqa: E402
    FixtureError, check_fixtures, load_fixture, missing_fixtures, unknown_folders,
)
from scenario import load_all  # noqa: E402

REAL_SCENARIOS = HERE.parent / "kezekshi" / "references" / "scenarios"
REAL_FIXTURES = HERE / "scenarios"


def make_scenario(sid="lessons-not-visible"):
    return Scenario(
        id=sid, title="Ученик не видит урок", area="lessons", signs=["урок"],
        inputs=[InputSpec("contact", "email_or_phone", True)],
        steps=[Step("student-by-contact", "student", {"contact": "input.contact"})],
        outcomes=[
            Outcome("rows(student) == 0", "Аккаунт табылмады.", "ничего", None, None, None),
            Outcome("rows(student) == 1", "{student.name}, сабақ ашылды.", "ок", None, None, None),
            Outcome("otherwise", None, "", None, "agent", None),
        ],
        examples=[], verified={"date": "2026-12-10"}, path=Path(f"lessons/{sid}.yaml"),
    )


def write(root: Path, sid: str, name: str, body: str) -> Path:
    path = root / sid / f"{name}.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


NO_ACCOUNT = 'text: "a@example.com сабақ ашылмай тұр"\nresults: {student-by-contact: []}\nexpect: {outcome: 0}\n'
ONE_ACCOUNT = ('text: "a@example.com сабақ ашылмай тұр"\n'
               'results: {student-by-contact: [{name: Оқушы Тест}]}\nexpect: {outcome: 1}\n')


class MissingFixturesTests(unittest.TestCase):
    def test_second_outcome_without_fixture(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "no-account", NO_ACCOUNT)
            self.assertEqual(missing_fixtures([make_scenario()], Path(d)),
                             ["lessons-not-visible: нет фикстуры на исход 1"])

    def test_all_outcomes_except_otherwise_covered(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "no-account", NO_ACCOUNT)
            write(Path(d), "lessons-not-visible", "one-account", ONE_ACCOUNT)
            self.assertEqual(missing_fixtures([make_scenario()], Path(d)), [])

    def test_no_fixtures_folder_means_all_missing(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(len(missing_fixtures([make_scenario()], Path(d) / "нет"
                                                  )), 2)

    def test_fallback_or_missing_contact_fixture_does_not_cover(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "mc", 'text: "привет"\nresults: {}\nexpect: {missing_contact: true}\n')
            self.assertEqual(len(missing_fixtures([make_scenario()], Path(d))), 2)

    def test_unknown_folder(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "no-such-scenario", "x", NO_ACCOUNT)
            self.assertEqual(unknown_folders([make_scenario()], Path(d)),
                             ["no-such-scenario: нет сценария с таким id"])


class LoadFixtureTests(unittest.TestCase):
    def load(self, body):
        with tempfile.TemporaryDirectory() as d:
            return load_fixture(write(Path(d), "s", "f", body))

    def test_unknown_key(self):
        with self.assertRaisesRegex(FixtureError, "extra"):
            self.load(NO_ACCOUNT + "extra: 1\n")

    def test_missing_key(self):
        with self.assertRaisesRegex(FixtureError, "expect"):
            self.load('text: "x"\nresults: {}\n')

    def test_expect_needs_exactly_one_key(self):
        with self.assertRaises(FixtureError):
            self.load('text: "x"\nresults: {}\nexpect: {outcome: 0, fallback: agent}\n')
        with self.assertRaises(FixtureError):
            self.load('text: "x"\nresults: {}\nexpect: {}\n')

    def test_expect_bad_values(self):
        for bad in ("{fallback: human}", "{missing_contact: false}", "{outcome: x}", "{outcome: -1}", "{other: 1}"):
            with self.assertRaises(FixtureError, msg=bad):
                self.load(f'text: "x"\nresults: {{}}\nexpect: {bad}\n')

    def test_results_must_be_lists_of_dicts(self):
        with self.assertRaises(FixtureError):
            self.load('text: "x"\nresults: {a: 1}\nexpect: {outcome: 0}\n')

    def test_valid(self):
        f = self.load(ONE_ACCOUNT)
        self.assertEqual(f.expect, {"outcome": 1})
        self.assertEqual(f.results["student-by-contact"], [{"name": "Оқушы Тест"}])


class RunFixturesTests(unittest.TestCase):
    def test_passing_pair(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "no-account", NO_ACCOUNT)
            write(Path(d), "lessons-not-visible", "one-account", ONE_ACCOUNT)
            self.assertEqual(check_fixtures([make_scenario()], Path(d)), [])

    def test_failing_expectation_reported(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "wrong",
                  NO_ACCOUNT.replace("outcome: 0", "outcome: 1"))
            problems = check_fixtures([make_scenario()], Path(d))
            self.assertEqual(len(problems), 1)
            self.assertIn("lessons-not-visible/wrong.yaml", problems[0])
            self.assertIn("ожидался исход 1, получен 0", problems[0])

    def test_fallback_expectation(self):
        body = ('text: "a@example.com, b@example.com"\nresults: {}\nexpect: {fallback: agent}\n')
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "two", body)
            self.assertEqual(check_fixtures([make_scenario()], Path(d)), [])
            write(Path(d), "lessons-not-visible", "bad", body.replace("fallback: agent", "outcome: 0"))
            self.assertEqual(len(check_fixtures([make_scenario()], Path(d))), 1)

    def test_missing_contact_expectation(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "mc", 'text: "привет"\nresults: {}\nexpect: {missing_contact: true}\n')
            self.assertEqual(check_fixtures([make_scenario()], Path(d)), [])
            write(Path(d), "lessons-not-visible", "bad", NO_ACCOUNT.replace("expect: {outcome: 0}", "expect: {missing_contact: true}"))
            self.assertEqual(len(check_fixtures([make_scenario()], Path(d))), 1)

    def test_query_missing_from_results_gives_agent_not_crash(self):
        body = 'text: "a@example.com"\nresults: {}\nexpect: {outcome: 0}\n'
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "x", body)
            self.assertEqual(len(check_fixtures([make_scenario()], Path(d))), 1)

    def test_broken_fixture_reported_with_file(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "broken", "text: 1\n")
            problems = check_fixtures([make_scenario()], Path(d))
            self.assertEqual(len(problems), 1)
            self.assertIn("broken.yaml", problems[0])


class RenderedAnswerTests(unittest.TestCase):
    """Длина и число предложений ответа проверяются после подстановки, на значениях фикстуры."""

    def one(self, name):
        return ('text: "a@example.com сабақ ашылмай тұр"\n'
                f'results: {{student-by-contact: [{{name: "{name}"}}]}}\nexpect: {{outcome: 1}}\n')

    def test_long_value_makes_answer_too_long(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "long", self.one("Ә" * 240))
            problems = check_fixtures([make_scenario()], Path(d))
            self.assertEqual(len(problems), 1, problems)
            self.assertIn("lessons-not-visible/long.yaml", problems[0])
            self.assertIn("после подстановки", problems[0])
            self.assertIn("250", problems[0])

    def test_value_with_sentences_counted(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "dots", self.one("Бір. Екі. Үш"))
            problems = check_fixtures([make_scenario()], Path(d))
            self.assertEqual(len(problems), 1, problems)
            self.assertIn("предложений", problems[0])

    def test_short_answer_clean(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "ok", self.one("Оқушы Тест"))
            self.assertEqual(check_fixtures([make_scenario()], Path(d)), [])


TWO = 'text: "a@example.com, b@example.com"\nresults: {}\nexpect: {fallback: agent, reason: "неоднозначный"}\n'


class FallbackReasonTests(unittest.TestCase):
    def test_reason_matches(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "two", TWO)
            self.assertEqual(check_fixtures([make_scenario()], Path(d)), [])

    def test_reason_mismatch_reported(self):
        with tempfile.TemporaryDirectory() as d:
            write(Path(d), "lessons-not-visible", "two", TWO.replace("неоднозначный", "ошибка исполнителя"))
            problems = check_fixtures([make_scenario()], Path(d))
            self.assertEqual(len(problems), 1)
            self.assertIn("причина fallback не содержит", problems[0])

    def test_reason_only_with_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            for bad in ("{outcome: 0, reason: x}", "{missing_contact: true, reason: x}", "{reason: x}",
                        "{fallback: agent, reason: ''}"):
                with self.assertRaises(FixtureError, msg=bad):
                    load_fixture(write(Path(d), "s", "f", f'text: "x"\nresults: {{}}\nexpect: {bad}\n'))


class FixtureTreeChecksTests(unittest.TestCase):
    def check(self, files, scenario_ids=("known",)):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "kezekshi" / "references"
            for sid in scenario_ids:
                (root / "scenarios" / "area").mkdir(parents=True, exist_ok=True)
                (root / "scenarios" / "area" / f"{sid}.yaml").write_text("x", encoding="utf-8")
            ev = Path(d) / "eval" / "scenarios"
            for rel, body in files.items():
                (ev / rel).parent.mkdir(parents=True, exist_ok=True)
                (ev / rel).write_text(body, encoding="utf-8")
            return [l for l in check_tree(root, ev) if "eval/scenarios" in l]

    def test_clean(self):
        self.assertEqual(self.check({"README.md": "#", "known/a.yaml": NO_ACCOUNT}), [])

    def test_bad_structure_names_file(self):
        out = "\n".join(self.check({"known/a.yaml": "text: 1\n"}))
        self.assertIn("eval/scenarios/known/a.yaml", out)

    def test_unknown_folder(self):
        out = "\n".join(self.check({"ghost/a.yaml": NO_ACCOUNT}))
        self.assertIn("eval/scenarios/ghost/a.yaml", out)
        self.assertIn("нет сценария", out)

    def test_stray_files(self):
        out = self.check({"known/a.yml": NO_ACCOUNT, "known/deep/b.yaml": NO_ACCOUNT,
                          "top.yaml": NO_ACCOUNT, "NOTES.md": "x"})
        self.assertEqual(len(out), 4)
        self.assertTrue(all("лишний файл" in l for l in out))


class FixturePiiTests(unittest.TestCase):
    def tree(self, d, body):
        root = Path(d) / "kezekshi" / "references"
        root.mkdir(parents=True)
        (root / "scenarios" / "area").mkdir(parents=True)
        (root / "scenarios" / "area" / "s.yaml").write_text("x", encoding="utf-8")
        eval_dir = Path(d) / "eval" / "scenarios"
        write(eval_dir, "s", "f", body)
        return root, eval_dir

    def test_masked_pii_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            root, ev = self.tree(d, 'text: "a@example.com +77000000001"\nresults: {}\nexpect: {outcome: 0}\n')
            self.assertEqual([l for l in check_tree(root, ev) if l.startswith("eval/")], [])

    def test_real_pii_names_fixture_file(self):
        with tempfile.TemporaryDirectory() as d:
            root, ev = self.tree(d, 'text: "ivan@gmail.com +77011234567"\nresults: {}\nexpect: {outcome: 0}\n')
            out = "\n".join(l for l in check_tree(root, ev) if l.startswith("eval/"))
            self.assertIn("s/f.yaml", out)
            self.assertIn("почта", out)
            self.assertIn("телефон", out)


class RealTreeTests(unittest.TestCase):
    """Вхолостую проходят, пока сценариев и фикстур нет."""

    def test_every_outcome_has_fixture(self):
        self.assertEqual(missing_fixtures(load_all(REAL_SCENARIOS), REAL_FIXTURES), [])

    def test_no_unknown_fixture_folders(self):
        self.assertEqual(unknown_folders(load_all(REAL_SCENARIOS), REAL_FIXTURES), [])

    def test_fixtures_run(self):
        self.assertEqual(check_fixtures(load_all(REAL_SCENARIOS), REAL_FIXTURES), [])


if __name__ == "__main__":
    unittest.main()
