import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from scenario import (  # noqa: E402
    Fix, InputSpec, Outcome, Scenario, ScenarioError, Step, load, load_all,
)

MINIMAL = """\
id: lessons-not-visible
title: Ученик не видит урок
area: lessons
signs: ["сабақ ашылмай тұр", "урок не открывается"]
inputs:
  contact: {from: text, kind: email_or_phone, required: true}
steps:
  - query: student-by-contact
    as: student
  - query: groups-student-memberships
    as: groups
    params: {student_id: student.id}
outcomes:
  - when: "rows(student) == 0"
    answer: "Бұл пошта бойынша аккаунт табылмады."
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
  - when: otherwise
    fallback: agent
examples: ["не видит урок, user1@example.com"]
verified: {date: "2026-12-10"}
"""


def write(tmp, rel, text):
    p = Path(tmp) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


class LoadTest(unittest.TestCase):
    def test_loads_evict(self):
        text = MINIMAL.replace('    risk: money\n', '    risk: data\n    evict: "userProfileCache::{student.id}"\n', 1)
        s = load(write(self.tmp, "lessons/lessons-not-visible.yaml", text))
        self.assertEqual(s.outcomes[1].evict, "userProfileCache::{student.id}")
        self.assertIsNone(s.outcomes[0].evict)

    def test_evict_must_be_string(self):
        text = MINIMAL.replace('    risk: money\n', '    risk: data\n    evict: 5\n', 1)
        with self.assertRaises(ScenarioError):
            load(write(self.tmp, "lessons/lessons-not-visible.yaml", text))

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.tmp = self._td.name
        self.addCleanup(self._td.cleanup)

    def test_loads_minimal(self):
        s = load(write(self.tmp, "lessons/lessons-not-visible.yaml", MINIMAL))
        self.assertIsInstance(s, Scenario)
        self.assertEqual(s.id, "lessons-not-visible")
        self.assertEqual(s.area, "lessons")
        self.assertEqual(s.inputs[0], InputSpec("contact", "email_or_phone", True))
        self.assertEqual(s.steps[1], Step("groups-student-memberships", "groups", {"student_id": "student.id"}))
        self.assertEqual(s.steps[0].params, {})
        self.assertEqual(s.outcomes[-1].when, "otherwise")
        self.assertEqual(s.outcomes[-1].fallback, "agent")
        self.assertIsNone(s.outcomes[-1].answer)
        self.assertEqual(s.outcomes[1].risk, "money")
        fix = s.outcomes[1].fix
        self.assertIsInstance(fix, Fix)
        self.assertEqual(fix.tables, ["groups_students"])
        self.assertEqual(fix.expected_rows, "rows(groups)")
        self.assertIsInstance(s.outcomes[0], Outcome)
        self.assertEqual(s.examples, ["не видит урок, user1@example.com"])
        self.assertEqual(s.verified, {"date": "2026-12-10"})
        self.assertEqual(s.path.name, "lessons-not-visible.yaml")

    def test_area_must_match_folder(self):
        with self.assertRaisesRegex(ScenarioError, "area"):
            load(write(self.tmp, "payments/lessons-not-visible.yaml", MINIMAL))

    def test_id_must_match_file_stem(self):
        with self.assertRaisesRegex(ScenarioError, "id"):
            load(write(self.tmp, "lessons/other.yaml", MINIMAL))

    def test_unknown_key_rejected(self):
        bad = MINIMAL.replace("    answer: \"Бұл", "    anser: \"Бұл", 1)
        with self.assertRaisesRegex(ScenarioError, r"outcomes\[0\]\.anser"):
            load(write(self.tmp, "lessons/lessons-not-visible.yaml", bad))

    def test_unknown_top_level_key_rejected(self):
        with self.assertRaisesRegex(ScenarioError, "extra"):
            load(write(self.tmp, "lessons/lessons-not-visible.yaml", MINIMAL + "extra: 1\n"))

    def test_unknown_input_kind_rejected(self):
        bad = MINIMAL.replace("email_or_phone", "iin")
        with self.assertRaisesRegex(ScenarioError, r"inputs\.contact\.kind"):
            load(write(self.tmp, "lessons/lessons-not-visible.yaml", bad))

    def test_missing_required_field(self):
        bad = MINIMAL.replace("title: Ученик не видит урок\n", "")
        with self.assertRaisesRegex(ScenarioError, "title"):
            load(write(self.tmp, "lessons/lessons-not-visible.yaml", bad))

    def test_error_names_file(self):
        bad = MINIMAL.replace("kind: email_or_phone", "kind: iin")
        with self.assertRaisesRegex(ScenarioError, "lessons-not-visible.yaml"):
            load(write(self.tmp, "lessons/lessons-not-visible.yaml", bad))

    def test_broken_yaml(self):
        with self.assertRaisesRegex(ScenarioError, "YAML"):
            load(write(self.tmp, "lessons/lessons-not-visible.yaml", "id: [\n"))

    def test_load_all(self):
        write(self.tmp, "lessons/lessons-not-visible.yaml", MINIMAL)
        write(self.tmp, "README.md", "x")
        self.assertEqual([s.id for s in load_all(Path(self.tmp))], ["lessons-not-visible"])


if __name__ == "__main__":
    unittest.main()
