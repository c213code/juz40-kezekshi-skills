import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from polish import polish, polish_problems  # noqa: E402

FILLED = "Оқушының төлемі 16.11 күні өтті, топ 12 қосылды."
VALUES = ["16.11", "12"]


def usage(i=1000, o=100):
    return SimpleNamespace(input_tokens=i, output_tokens=o,
                           cache_read_input_tokens=0, cache_creation_input_tokens=0)


class FakeClient:
    def __init__(self, text="", stop_reason="end_turn", error=None):
        self.calls = []
        self._text, self._stop, self._error = text, stop_reason, error
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self._text)],
                               stop_reason=self._stop, usage=usage())


class PolishTests(unittest.TestCase):
    def test_polish_keeps_values(self):
        good = "Оқушының төлемі 16.11 күні өтті, 12 топқа қосылды."
        client = FakeClient(good)
        text, price, accepted = polish(client, FILLED, VALUES)
        self.assertEqual((text, accepted), (good, True))
        self.assertGreater(price, 0)
        call = client.calls[0]
        self.assertEqual(call["model"], "claude-sonnet-5-5")
        self.assertEqual(call["output_config"], {"effort": "low"})

    def test_polish_missing_value_returns_filled(self):
        text, _, accepted = polish(FakeClient("Оқушының төлемі 16.11 күні өтті."), FILLED, VALUES)
        self.assertEqual((text, accepted), (FILLED, False))

    def test_polish_new_number_rejected(self):
        bad = "Оқушының төлемі 16.11 күні өтті, 12 топқа 3 күн қосылды."
        text, _, accepted = polish(FakeClient(bad), FILLED, VALUES)
        self.assertEqual((text, accepted), (FILLED, False))
        self.assertTrue(any("3" in p for p in polish_problems(bad, FILLED, VALUES)))

    def test_polish_api_error_returns_filled(self):
        text, price, accepted = polish(FakeClient(error=RuntimeError("boom")), FILLED, VALUES)
        self.assertEqual((text, price, accepted), (FILLED, 0.0, False))

    def test_polish_refusal_and_max_tokens_return_filled(self):
        for reason in ("refusal", "max_tokens"):
            text, price, accepted = polish(FakeClient("Оқушының 16.11 12", reason), FILLED, VALUES)
            self.assertEqual((text, accepted), (FILLED, False), reason)
            self.assertGreater(price, 0)

    def test_empty_response_returns_filled(self):
        client = FakeClient("")
        client.messages = SimpleNamespace(create=lambda **k: SimpleNamespace(content=[], stop_reason="end_turn", usage=usage()))
        self.assertEqual(polish(client, FILLED, VALUES)[0], FILLED)

    def test_answer_problems_rejected(self):
        long = "Бір. Екі. Үш. Төрт. 16.11 12"
        self.assertTrue(polish_problems(long, FILLED, VALUES))

    def test_extra_copy_of_existing_number_rejected(self):
        self.assertTrue(polish_problems(FILLED + " 12", FILLED, VALUES))

    def test_added_phrase_rejected(self):
        added = FILLED + " Бұл туралы кейін қосымша хабарлаймыз."
        self.assertTrue(any("слишком" in p for p in polish_problems(added, FILLED, VALUES)))

    def test_time_preserved_passes(self):
        filled = "Төлем 16.11 21:51 өтті."
        self.assertEqual(polish_problems("Төлем 16.11 21:51 күні өтті.", filled, ["16.11 21:51"]), [])

    def test_empty_values_ok(self):
        self.assertEqual(polish_problems("Сәлем, дұрыс жауап.", "Сәлем, дұрыс жауап.", []), [])

    def test_wrapped_reply_accepted(self):
        good = "Оқушының төлемі 16.11 күні өтті, 12 топқа қосылды."
        client = FakeClient('"' + good + '"')
        self.assertEqual(polish(client, FILLED, VALUES)[0], good)
        self.assertIn("<ответ>", client.calls[0]["messages"][0]["content"])

    def test_bad_usage_returns_filled(self):
        client = FakeClient("x")
        client.messages = SimpleNamespace(create=lambda **k: SimpleNamespace(
            content=[], stop_reason="end_turn", usage=None))
        self.assertEqual(polish(client, FILLED, VALUES), (FILLED, 0.0, False))

    def test_no_problems_when_same(self):
        self.assertEqual(polish_problems(FILLED, FILLED, VALUES), [])


if __name__ == "__main__":
    unittest.main()
