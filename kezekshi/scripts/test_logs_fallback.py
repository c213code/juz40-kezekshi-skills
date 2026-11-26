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


if __name__ == "__main__":
    unittest.main()
