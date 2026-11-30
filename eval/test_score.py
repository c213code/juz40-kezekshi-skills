import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from score import chat_reply, score  # noqa: E402

GOOD = """### E01

**Ответ в чат**
```
Оқушы қараша айының төлемін жасап қойған, сондықтан сұрақ шықпайды.
```
**Тебе:** ничего, отправь ответ.
"""

WATERY = """### E02

**Ответ в чат**
```
Қайырлы кеш! Тексердік: сауалнама тек төленбеген курстар бойынша шығады. Оқушы қараша айының төлемін жасап қойған. Сондықтан сұрақ шықпайды. Бұл қате емес.
```
**Тебе:** ничего.
"""


class ScoreTest(unittest.TestCase):
    def test_reply_is_extracted_from_fence(self):
        self.assertTrue(chat_reply(GOOD).startswith("Оқушы қараша"))

    def test_good_reply_passes(self):
        row = score("E01", GOOD)
        self.assertEqual((row["sentences"], row["ok"]), (1, True))
        self.assertEqual(row["filler"], [])

    def test_watery_reply_fails_on_length_and_filler(self):
        row = score("E02", WATERY)
        self.assertGreater(row["sentences"], 2)
        self.assertIn("тексердік", row["filler"])
        self.assertFalse(row["ok"])

    def test_kazakh_heading_is_recognised(self):
        block = GOOD.replace("**Ответ в чат**", "**Чатқа жауап**")
        self.assertTrue(chat_reply(block).startswith("Оқушы қараша"))

    def test_missing_reply_fails(self):
        self.assertFalse(score("E03", "### E03\nничего нет\n")["ok"])


if __name__ == "__main__":
    unittest.main()
