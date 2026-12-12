import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from scenario import Scenario  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from triage import Triage, TriageOut, build_index, cost, triage  # noqa: E402


def sc(id_, title="Заголовок", signs=("признак один", "признак два")):
    return Scenario(id=id_, title=title, area="a", signs=list(signs), inputs=[], steps=[],
                    outcomes=[], examples=[], verified={}, path=Path(f"{id_}.yaml"))


def usage(i=0, o=0, cr=0, cw=0):
    return SimpleNamespace(input_tokens=i, output_tokens=o,
                           cache_read_input_tokens=cr, cache_creation_input_tokens=cw)


class FakeClient:
    def __init__(self, parsed, use=None):
        self.calls = []
        self._parsed = parsed
        self._use = use or usage(1000, 50)
        self.messages = self

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(parsed_output=self._parsed, usage=self._use)


class TriageTests(unittest.TestCase):
    def test_unknown_id_becomes_none(self):
        client = FakeClient(TriageOut(is_request=True, scenario_id="выдумка"))
        r = triage(client, "текст", "idx", {"a", "b"})
        self.assertTrue(r.is_request)
        self.assertIsNone(r.scenario_id)

    def test_known_id_kept(self):
        client = FakeClient(TriageOut(is_request=True, scenario_id="a"))
        self.assertEqual(triage(client, "текст", "idx", {"a"}).scenario_id, "a")

    def test_not_request_drops_scenario(self):
        client = FakeClient(TriageOut(is_request=False, scenario_id="a"))
        r = triage(client, "спасибо!", "idx", {"a"})
        self.assertFalse(r.is_request)
        self.assertIsNone(r.scenario_id)

    def test_index_is_stable(self):
        a, b = sc("b-two"), sc("a-one")
        self.assertEqual(build_index([a, b]), build_index([b, a]))
        lines = build_index([a, b]).splitlines()
        self.assertTrue(lines[0].startswith("a-one | "))
        self.assertIn("признак один; признак два", lines[0])

    def test_text_not_in_system(self):
        client = FakeClient(TriageOut(is_request=True, scenario_id=None))
        triage(client, "УНИКАЛЬНЫЙ_ТЕКСТ_КУРАТОРА", "ИНДЕКС", {"a"})
        call = client.calls[0]
        self.assertEqual(call["model"], "claude-haiku-5-5")
        self.assertIs(call["output_format"], TriageOut)
        system = call["system"]
        self.assertNotIn("УНИКАЛЬНЫЙ_ТЕКСТ_КУРАТОРА", repr(system))
        self.assertIn("УНИКАЛЬНЫЙ_ТЕКСТ_КУРАТОРА", repr(call["messages"]))
        cached = [b for b in system if b.get("cache_control") == {"type": "ephemeral"}]
        self.assertEqual(len(cached), 1)
        self.assertIn("ИНДЕКС", cached[0]["text"])

    def test_cost_haiku(self):
        self.assertAlmostEqual(cost(usage(1_000_000, 1_000_000), "claude-haiku-5-5"), 0.60)

    def test_cost_sonnet_cache(self):
        u = usage(1_000_000, 1_000_000, cr=1_000_000, cw=1_000_000)
        # 2 + 10 + 0.10 (чтение по таблице дизайна) + 2.5 (запись)
        self.assertAlmostEqual(cost(u, "claude-sonnet-5-5"), 14.6)

    def test_cost_opus_and_unknown(self):
        self.assertAlmostEqual(cost(usage(1_000_000, 1_000_000), "claude-opus-5-5"), 24.0)
        with self.assertRaises(KeyError):
            cost(usage(1, 1), "gpt-x")

    def test_triage_cost_filled(self):
        client = FakeClient(TriageOut(is_request=True, scenario_id=None), usage(1_000_000, 0))
        self.assertAlmostEqual(triage(client, "т", "i", set()).cost_usd, 0.10)

    def test_refusal_goes_to_agent(self):
        client = FakeClient(None, usage(1_000_000, 0))
        r = triage(client, "текст", "idx", {"a"})
        self.assertEqual((r.is_request, r.scenario_id), (True, None))
        self.assertAlmostEqual(r.cost_usd, 0.10)

    def test_validation_error_goes_to_agent(self):
        client = FakeClient(None)

        def boom(**kwargs):
            TriageOut.model_validate_json("{")  # обрезанный JSON
        client.parse = boom
        with self.assertRaises(ValidationError):
            TriageOut.model_validate_json("{")
        r = triage(client, "текст", "idx", {"a"})
        self.assertEqual((r.is_request, r.scenario_id, r.cost_usd), (True, None, 0.0))


if __name__ == "__main__":
    unittest.main()
