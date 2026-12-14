"""eDart 请求层缓存（P1-2）单测：TTL、命中、失效、key 归一化、search 复用。"""

import time
import unittest
from unittest import mock

from services import edart_cache
from services.jira_client import JiraClient


class CacheKeyTests(unittest.TestCase):
    def test_whitespace_normalized(self):
        a = edart_cache.cache_key("https://e/", "project = X  AND status != Closed", ["summary"], 100)
        b = edart_cache.cache_key("https://e", "project = X AND   status != Closed", ["summary"], 100)
        self.assertEqual(a, b)

    def test_field_order_irrelevant(self):
        a = edart_cache.cache_key("https://e", "project = X", ["status", "summary"], 100)
        b = edart_cache.cache_key("https://e", "project = X", ["summary", "status"], 100)
        self.assertEqual(a, b)

    def test_different_jql_differs(self):
        a = edart_cache.cache_key("https://e", "project = X", ["summary"], 100)
        b = edart_cache.cache_key("https://e", "project = Y", ["summary"], 100)
        self.assertNotEqual(a, b)

    def test_trailing_slash_ignored(self):
        a = edart_cache.cache_key("https://e/", "project = X", ["summary"], 100)
        b = edart_cache.cache_key("https://e", "project = X", ["summary"], 100)
        self.assertEqual(a, b)


class TTLCacheTests(unittest.TestCase):
    def setUp(self):
        edart_cache.reset()

    def test_hit_and_miss(self):
        cache = edart_cache.TTLCache(ttl=60)
        self.assertEqual(cache.lookup("k"), (False, None))
        cache.store("k", ("v",))
        self.assertEqual(cache.lookup("k"), (True, ("v",)))

    def test_ttl_expiry(self):
        cache = edart_cache.TTLCache(ttl=0.1)
        cache.store("k", 1)
        time.sleep(0.15)
        self.assertEqual(cache.lookup("k"), (False, None))

    def test_ttl_clamped_to_max(self):
        cache = edart_cache.TTLCache(ttl=9999)
        self.assertLessEqual(cache.ttl, edart_cache.MAX_TTL)

    def test_invalidate_only_matching_base(self):
        cache = edart_cache.TTLCache(ttl=60)
        cache.store(edart_cache.cache_key("https://a", "project = X", [], 100), 1)
        cache.store(edart_cache.cache_key("https://b", "project = X", [], 100), 2)
        removed = cache.invalidate_base("https://a")
        self.assertEqual(removed, 1)
        self.assertFalse(cache.lookup(edart_cache.cache_key("https://a", "project = X", [], 100))[0])
        self.assertTrue(cache.lookup(edart_cache.cache_key("https://b", "project = X", [], 100))[0])

    def test_maxsize_evicts(self):
        cache = edart_cache.TTLCache(ttl=60, maxsize=2)
        cache.store("a", 1)
        cache.store("b", 2)
        cache.store("c", 3)
        self.assertLessEqual(cache.size(), 2)

    def test_stats_shape(self):
        edart_cache.bump("http")
        edart_cache.bump("hit")
        stats = edart_cache.stats()
        for key in ("enabled", "ttl_seconds", "entries", "http_requests",
                    "cache_hits", "cache_misses", "hit_rate", "throttle_total"):
            self.assertIn(key, stats)
        self.assertEqual(stats["http_requests"], 1)


class SearchCacheTests(unittest.TestCase):
    def setUp(self):
        edart_cache.reset()
        self.client = JiraClient("https://edart.example.com")
        self.client._get = mock.Mock(return_value={
            "issues": [{"key": "EKARCEAULT-1", "fields": {"summary": "x"}}],
            "total": 1,
            "maxResults": 100,
        })

    def test_second_search_hits_cache(self):
        fields = ["summary", "status"]
        first = self.client.search("project = EKARCEAULT", fields=fields)
        second = self.client.search("project = EKARCEAULT", fields=fields)
        self.assertEqual(len(first), 1)
        self.assertEqual(first, second)
        self.assertEqual(self.client._get.call_count, 1)

    def test_different_jql_not_reused(self):
        self.client.search("project = A", fields=["summary"])
        self.client.search("project = B", fields=["summary"])
        self.assertEqual(self.client._get.call_count, 2)

    def test_cache_hit_progress_callback(self):
        self.client.search("project = A", fields=["summary"])
        seen = []
        self.client.search("project = A", fields=["summary"],
                           on_progress=lambda fetched, total, page: seen.append((fetched, total, page)))
        self.assertEqual(seen, [(1, 1, 1)])

    def test_returned_list_not_aliased(self):
        first = self.client.search("project = A", fields=["summary"])
        first.append({"key": "MUTATED"})
        second = self.client.search("project = A", fields=["summary"])
        self.assertEqual(len(second), 1)

    def test_invalidate_forces_refetch(self):
        self.client.search("project = A", fields=["summary"])
        edart_cache.invalidate(self.client.base_url)
        self.client.search("project = A", fields=["summary"])
        self.assertEqual(self.client._get.call_count, 2)


class RetryPolicyTests(unittest.TestCase):
    def test_backoff_base_is_three_seconds(self):
        resp = mock.Mock(headers={})
        self.assertEqual(JiraClient._retry_after(resp, 0), 3.0)
        self.assertEqual(JiraClient._retry_after(resp, 1), 6.0)
        self.assertLessEqual(JiraClient._retry_after(resp, 9), 30.0)

    def test_retry_after_header_wins(self):
        resp = mock.Mock(headers={"Retry-After": "7"})
        self.assertEqual(JiraClient._retry_after(resp, 0), 7.0)


if __name__ == "__main__":
    unittest.main()