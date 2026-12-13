import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))

import logs  # noqa: E402


class FallbackMemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"LOGS_SERVICE_URL": "https://logs.example", "LOGS_SERVICE_TOKEN": "t",
               "KIBANA_URL": "http://kibana.example:5601", "KEZEKSHI_STATE_DIR": self.tmp.name}
        self.patch = mock.patch.dict(os.environ, env)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def run_once(self):
        tried = []

        def fn(mode):
            tried.append(mode)
            if mode == "service":
                raise logs.Unavailable("503")
            return "ok"

        with mock.patch("sys.stderr"):
            logs.with_fallback(fn)
        return tried

    def test_dead_source_is_skipped_on_the_next_call(self):
        self.assertEqual(self.run_once(), ["service", "kibana"])
        self.assertEqual(self.run_once(), ["kibana"])

    def test_dead_source_is_retried_after_ten_minutes(self):
        self.run_once()
        marker = Path(self.tmp.name) / "logs-service.down"
        old = marker.stat().st_mtime - 11 * 60
        os.utime(marker, (old, old))
        self.assertEqual(self.run_once(), ["service", "kibana"])

    def test_only_source_is_never_skipped(self):
        del os.environ["KIBANA_URL"]
        (Path(self.tmp.name) / "logs-service.down").write_text("")
        self.assertEqual(logs.backends(), ["service"])


class DirectElasticsearchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = {"ES_URL": "http://es.example:9200/", "ES_AUTH": "Basic abc",
               "KEZEKSHI_STATE_DIR": self.tmp.name}
        self.patch = mock.patch.dict(os.environ, env, clear=True)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_es_is_a_source_before_kibana(self):
        os.environ["KIBANA_URL"] = "http://kibana.example:5601"
        self.assertEqual(logs.backends(), ["es", "kibana"])

    def test_search_goes_straight_to_elasticsearch(self):
        calls = []

        def fake_http(method, url, headers, body=None):
            calls.append((method, url, headers, body))
            return {"hits": {"total": {"value": 1}, "hits": [{"_source": {
                "@timestamp": "2026-12-13T10:00:00Z",
                "parsed_json": {"requestId": "r1", "responseStatusCode": 500}}}]}}

        args = mock.Mock(request_id="r1", user=None, mapping=None, text=None, errors=False, size=5)
        with mock.patch.object(logs, "http", fake_http):
            total, hits = logs.kibana_search(args, logs.datetime.now(logs.timezone.utc),
                                             logs.datetime.now(logs.timezone.utc), direct=True)
        method, url, headers, body = calls[0]
        self.assertEqual(method, "POST")
        self.assertTrue(url.startswith("http://es.example:9200/" + logs.INDEX + "/_search?"))
        self.assertNotIn("console/proxy", url)
        self.assertEqual(headers["Authorization"], "Basic abc")
        self.assertNotIn("kbn-xsrf", headers)
        self.assertEqual(body["_source"], logs.SAFE_FIELDS)
        self.assertEqual((total, hits[0]["requestId"], hits[0]["status"]), (1, "r1", 500))


if __name__ == "__main__":
    unittest.main()
