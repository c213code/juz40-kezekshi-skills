import json
import sys
import tempfile
import unittest
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _paths  # noqa: E402,F401
from model import Answer, FixProposal  # noqa: E402
from support import SupportClient, SupportError  # noqa: E402

TASK_JSON = {"id": "t1", "text": "не открывается урок", "chatTitle": "Чат", "messageLink": "https://t.me/c/1/2",
             "photos": ["f1", "f2"], "parentTaskId": None, "caseRef": None, "sessionId": None, "kind": "chat"}


def client(handler):
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return SupportClient("https://support.example.com/", "tok", http)


def mk_answer(fix=None):
    return Answer(task_id="t1", case_ref="7", chat="ответ", duty="разбор", reason="причина", risk="low",
                  flags=["f"], path="scenario", scenario_id="s1", outcome=2, fix=fix, cost_usd=0.02,
                  session_id=None)


class SupportTest(unittest.TestCase):
    def test_claim_204_none(self):
        c = client(lambda r: httpx.Response(204))
        self.assertIsNone(c.claim())

    def test_claim_200_task(self):
        seen = {}

        def h(r):
            seen["url"], seen["method"] = str(r.url), r.method
            return httpx.Response(200, json=TASK_JSON)
        t = client(h).claim()
        self.assertEqual(seen, {"url": "https://support.example.com/api/duty/claim", "method": "POST"})
        self.assertEqual((t.id, t.chat_title, t.photos, t.kind, t.case_ref), ("t1", "Чат", ["f1", "f2"], "chat", None))

    def test_bearer_header(self):
        seen = []
        c = client(lambda r: seen.append(r.headers["authorization"]) or httpx.Response(200, json={"ok": True}))
        c.heartbeat()
        self.assertEqual(seen, ["Bearer tok"])

    def test_error_status_raises(self):
        with self.assertRaises(SupportError):
            client(lambda r: httpx.Response(500)).claim()

    def test_error_carries_status(self):
        with self.assertRaises(SupportError) as cm:
            client(lambda r: httpx.Response(409)).heartbeat()
        self.assertEqual(cm.exception.status, 409)

    def test_answer_body_shape(self):
        fix = FixProposal(fix_id="fx1", scenario_id="s1", outcome=2, params={"login": "секрет"},
                          expected_rows=1, summary="сброс", kind="sql")
        seen = {}

        def h(r):
            seen["url"], seen["body"] = str(r.url), r.content.decode()
            return httpx.Response(200, json={"ok": True})
        client(h).answer(mk_answer(fix))
        self.assertTrue(seen["url"].endswith("/api/duty/tasks/t1/answer"))
        self.assertNotIn("params", seen["body"])
        self.assertNotIn("секрет", seen["body"])
        body = json.loads(seen["body"])
        self.assertEqual(set(body), {"taskId", "caseRef", "chat", "duty", "reason", "risk", "flags", "path",
                                     "scenarioId", "outcome", "fix", "costUsd", "sessionId"})
        self.assertEqual(set(body["fix"]), {"fixId", "scenarioId", "outcome", "expectedRows", "summary", "kind"})

    def test_answer_without_fix(self):
        seen = {}
        client(lambda r: seen.update(b=json.loads(r.content)) or httpx.Response(200, json={})).answer(mk_answer())
        self.assertIsNone(seen["b"]["fix"])

    def test_feedback(self):
        seen = {}

        def h(r):
            seen["url"] = str(r.url)
            return httpx.Response(200, json={"items": [{"taskId": "t1", "action": "self", "finalText": None}],
                                             "next": "2026-12-12T10:00:00.000Z"})
        items, nxt = client(h).feedback("2026-12-12T09:00:00.000Z")
        self.assertIn("after=2026-12-12T09%3A00%3A00.000Z", seen["url"])
        self.assertEqual((items[0]["taskId"], nxt), ("t1", "2026-12-12T10:00:00.000Z"))

    def test_feedback_without_cursor(self):
        seen = {}
        client(lambda r: seen.update(u=str(r.url)) or httpx.Response(200, json={"items": [], "next": "x"})).feedback(None)
        self.assertNotIn("after", seen["u"])

    def test_notify(self):
        seen = {}
        client(lambda r: seen.update(b=json.loads(r.content), u=str(r.url)) or httpx.Response(200, json={})).notify("duty", "привет")
        self.assertEqual(seen["b"], {"to": "duty", "text": "привет"})
        self.assertTrue(seen["u"].endswith("/api/duty/notify"))

    def test_photo_saved(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "p.jpg"
            out = client(lambda r: httpx.Response(200, content=b"IMG")).photo("f/1", dest)
            self.assertEqual(out, dest)
            self.assertEqual(dest.read_bytes(), b"IMG")

    def test_photo_path_quoted(self):
        seen = {}
        with tempfile.TemporaryDirectory() as d:
            client(lambda r: seen.update(u=r.url.raw_path.decode()) or httpx.Response(200, content=b"x")).photo("a/b?c", Path(d) / "p")
        self.assertEqual(seen["u"], "/api/duty/files/a%2Fb%3Fc")

    def test_photo_error_leaves_no_file(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / "p.jpg"
            with self.assertRaises(SupportError):
                client(lambda r: httpx.Response(404)).photo("f", dest)
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()
