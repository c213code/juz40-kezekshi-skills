import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx  # noqa: E402

import _paths  # noqa: F401,E402
from evict import evict, evict_problems  # noqa: E402

UUID = "11111111-2222-3333-4444-555555555555"
UUID2 = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
LESSON_KEY = f"studentLessonAndProgressCache::*_{UUID}"
URL = "https://platform.example.com"


class EvictProblemsTests(unittest.TestCase):
    def test_good_keys(self):
        for key in (LESSON_KEY,
                    f"userProfileCache::{UUID}",
                    f"studentDailyGoalCacheV4::{UUID}",
                    f"studentLessonAndProgressCache::{UUID}_{UUID2}_{UUID}"):
            self.assertEqual(evict_problems(key), [], key)

    def test_empty_and_whole_cache(self):
        for key in ("", "studentLessonAndProgressCache::", "studentLessonAndProgressCache",
                    "studentLessonAndProgressCache::*", "studentLessonAndProgressCache::*_"):
            self.assertTrue(evict_problems(key), key)

    def test_too_short(self):
        self.assertTrue(evict_problems("userProfileCache::abc"))
        self.assertTrue(any("40" in p for p in evict_problems("userProfileCache::abc")))

    def test_last_segment_not_uuid(self):
        self.assertTrue(evict_problems(f"userProfileCache::{UUID}_abcdefghij"))
        self.assertTrue(evict_problems(f"userProfileCache::{UUID}_"))

    def test_star_only_as_leading_prefix(self):
        for key in (f"studentLessonAndProgressCache::{UUID}_*_{UUID2}",
                    f"studentLessonAndProgressCache::*{UUID}",
                    f"studentLessonAndProgressCache::*_*_{UUID}",
                    f"studentLessonAndProgressCache::{UUID}*",
                    f"*::{UUID}"):
            self.assertTrue(evict_problems(key), key)

    def test_forbidden_caches(self):
        for cache in ("userSessionCache", "jwtDeviceCache", "studentQuizAnswersCache"):
            self.assertTrue(evict_problems(f"{cache}::{UUID}"), cache)

    def test_non_ascii(self):
        self.assertTrue(evict_problems(f"userProfileCacheй::{UUID}"))
        self.assertTrue(evict_problems(f"userProfileCache::й_{UUID}"))

    def test_garbage_chars(self):
        for key in (f"userProfileCache::{UUID} x", f"userProfileCache::{UUID}&a=b",
                    f"userProfileCache::{UUID}\n", f"<x>::{UUID}", f"userProfileCache::<{UUID}>"):
            self.assertTrue(evict_problems(key), repr(key))


class EvictTests(unittest.TestCase):
    def client(self, status=200, calls=None):
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(status, text="1")
        return httpx.Client(transport=httpx.MockTransport(handler))

    def test_one_post_with_prefix_and_bearer(self):
        calls = []
        status = evict(self.client(200, calls), URL, "tok", LESSON_KEY)
        self.assertEqual(status, 200)
        self.assertEqual(len(calls), 1)
        req = calls[0]
        self.assertEqual(req.method, "POST")
        self.assertEqual(req.url.path, "/v1/test/evicting")
        self.assertEqual(req.url.params["prefix"], LESSON_KEY)
        self.assertEqual(req.headers["Authorization"], "Bearer tok")

    def test_trailing_slash_in_url(self):
        calls = []
        evict(self.client(200, calls), URL + "/", "tok", LESSON_KEY)
        self.assertEqual(calls[0].url.path, "/v1/test/evicting")

    def test_no_retry_on_500(self):
        calls = []
        self.assertEqual(evict(self.client(500, calls), URL, "tok", LESSON_KEY), 500)
        self.assertEqual(len(calls), 1)

    def test_timeout_10s(self):
        seen = []

        def handler(request):
            seen.append(request.extensions["timeout"])
            return httpx.Response(200)
        evict(httpx.Client(transport=httpx.MockTransport(handler)), URL, "tok", LESSON_KEY)
        self.assertEqual(seen[0]["read"], 10)
        self.assertEqual(seen[0]["connect"], 10)

    def test_bad_key_is_refused_without_http(self):
        calls = []
        with self.assertRaises(ValueError):
            evict(self.client(200, calls), URL, "tok", "studentLessonAndProgressCache::")
        self.assertEqual(calls, [])

    def test_network_error_not_retried(self):
        calls = []

        def handler(request):
            calls.append(request)
            raise httpx.ConnectError("down")
        with self.assertRaises(httpx.ConnectError):
            evict(httpx.Client(transport=httpx.MockTransport(handler)), URL, "tok", LESSON_KEY)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
