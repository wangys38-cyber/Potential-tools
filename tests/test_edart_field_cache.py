"""字段映射落盘缓存 + 批量探测（P1-2）单测。"""

import json
import os
import tempfile
import unittest
from unittest import mock

from services import edart_cache
from services.jira_client import JiraClient


class FieldMapCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, "field_map.json")
        self.env = mock.patch.dict(os.environ, {"EDART_FIELD_CACHE_FILE": self.path})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def test_roundtrip(self):
        edart_cache.save_field_map("https://e/", {"severity": "customfield_10001", "closed_date": "customfield_10002"})
        loaded = edart_cache.load_field_map("https://e")
        self.assertEqual(loaded["severity"], "customfield_10001")
        self.assertEqual(loaded["closed_date"], "customfield_10002")

    def test_only_custom_field_keys_persisted(self):
        edart_cache.save_field_map("https://e", {"severity": "customfield_1", "summary": "summary"})
        self.assertNotIn("summary", edart_cache.load_field_map("https://e"))

    def test_expired_entry_ignored(self):
        edart_cache.save_field_map("https://e", {"severity": "customfield_1"})
        with open(self.path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["https://e"]["saved_at"] = 0
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assertEqual(edart_cache.load_field_map("https://e"), {})

    def test_missing_file_returns_empty(self):
        self.assertEqual(edart_cache.load_field_map("https://e"), {})

    def test_corrupt_file_returns_empty(self):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        self.assertEqual(edart_cache.load_field_map("https://e"), {})

    def test_clear(self):
        edart_cache.save_field_map("https://e", {"severity": "customfield_1"})
        self.assertEqual(edart_cache.clear_field_map("https://e"), 1)
        self.assertEqual(edart_cache.load_field_map("https://e"), {})


class DiscoverFieldsCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.path = os.path.join(self.tmpdir, "field_map.json")
        self.env = mock.patch.dict(os.environ, {"EDART_FIELD_CACHE_FILE": self.path})
        self.env.start()
        edart_cache.reset()

    def tearDown(self):
        self.env.stop()

    def test_second_client_skips_probe(self):
        client = JiraClient("https://edart.example.com")
        client._get = mock.Mock(side_effect=[
            [
                {"id": "customfield_10001", "name": "Severity"},
                {"id": "customfield_10002", "name": "Closed Date"},
            ],
            {"issues": [{"key": "X-1", "fields": {"customfield_10001": {"value": "Major"}}}], "total": 1},
            {"issues": [{"key": "X-1", "fields": {"customfield_10002": "2026-01-01"}}], "total": 1},
        ])
        fmap = client.discover_fields()
        self.assertEqual(fmap["severity"], "customfield_10001")
        self.assertEqual(fmap["closed_date"], "customfield_10002")
        first_calls = client._get.call_count

        fresh = JiraClient("https://edart.example.com")
        fresh._get = mock.Mock(return_value={})
        cached = fresh.discover_fields()
        self.assertEqual(cached["severity"], "customfield_10001")
        self.assertEqual(fresh._get.call_count, 0)
        self.assertGreaterEqual(first_calls, 3)

    def test_force_bypasses_cache(self):
        edart_cache.save_field_map("https://edart.example.com", {"severity": "customfield_999"})
        client = JiraClient("https://edart.example.com")
        client._get = mock.Mock(side_effect=[
            [{"id": "customfield_1", "name": "Severity"}],
            {"issues": [{"key": "X-1", "fields": {"customfield_1": {"value": "Major"}}}], "total": 1},
        ])
        fmap = client.discover_fields(force=True)
        self.assertEqual(fmap["severity"], "customfield_1")


class BatchProbeTests(unittest.TestCase):
    def setUp(self):
        edart_cache.reset()

    def test_single_request_for_multiple_candidates(self):
        client = JiraClient("https://e")
        client._get = mock.Mock(return_value={
            "issues": [{"key": "X-1", "fields": {"customfield_2": {"value": "Critical"}}}],
            "total": 1,
        })
        candidates = [
            {"id": "customfield_1", "name": "Severity"},
            {"id": "customfield_2", "name": "Severity"},
            {"id": "customfield_3", "name": "Severity"},
        ]
        picked = client._pick_custom_field(
            candidates, ["severity"],
            lambda v: str((v or {}).get("value") if isinstance(v, dict) else v).lower() == "critical")
        self.assertEqual(picked, "customfield_2")
        self.assertEqual(client._get.call_count, 1)

    def test_all_empty_short_circuits(self):
        client = JiraClient("https://e")
        client._get = mock.Mock(return_value={"issues": [], "total": 0})
        picked = client._pick_custom_field(
            [{"id": "customfield_1", "name": "Severity"},
             {"id": "customfield_2", "name": "Severity"}],
            ["severity"], lambda v: True)
        self.assertIsNone(picked)
        self.assertEqual(client._get.call_count, 1)


if __name__ == "__main__":
    unittest.main()