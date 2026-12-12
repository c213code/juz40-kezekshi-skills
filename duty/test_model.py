import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from model import Answer, FixProposal, Task  # noqa: E402


class ModelTest(unittest.TestCase):
    def test_build(self):
        t = Task("1", "текст", "Чат", "https://t.me/c/1", [], None, None, None, "chat")
        fix = FixProposal("f1", "s", 1, {"a": "b"}, 1, "итог", "sql")
        a = Answer(t.id, "ref", None, "дежурному", "причина", None, [], "scenario",
                   "s", 1, fix, 0.0, None)
        self.assertEqual(a.fix.kind, "sql")


if __name__ == "__main__":
    unittest.main()
