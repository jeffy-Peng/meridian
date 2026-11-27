from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "source_retrieval_pilot",
    ROOT / "scripts" / "source-retrieval-pilot.py",
)
pilot = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(pilot)


class SourceRetrievalPilotTests(unittest.TestCase):
    def test_evidence_order_is_independent_from_config_order(self):
        sources = [
            {"url": "https://news.google.com/rss/search?q=x", "tier": "C", "category": "top_media"},
            {"url": "https://jobs.example.com", "tier": "B", "category": "hiring"},
            {"url": "https://example.com/news", "tier": "A", "category": "official"},
            {"url": "https://social.example.com/post", "tier": "D", "category": "social"},
        ]
        self.assertEqual(
            [pilot.lane_for(source) for source in sources],
            ["aggregator_discovery", "behavior_signal", "fact_anchor", "weak_signal"],
        )
        self.assertLess(pilot.LANES["fact_anchor"][0], pilot.LANES["aggregator_discovery"][0])

    def test_bytedance_plan_adds_direct_official_sources_without_enabling_disabled_google_queries(self):
        _, plan = pilot.load_plan("bytedance")
        urls = {source["url"] for source in plan}
        self.assertIn("https://newsroom.tiktok.com/", urls)
        self.assertIn("https://seed.bytedance.com/", urls)
        self.assertFalse(
            any(
                source["name"].endswith("组织与招聘信号 RSS")
                for source in plan
            )
        )
        self.assertEqual([source["priority"] for source in plan], sorted(source["priority"] for source in plan))

    def test_non_http_adapter_sources_unpack_three_tuple_status(self):
        source = {
            "name": "Example WeChat",
            "url": "wechat-account://registry?account=Example",
            "company_id": "example",
            "type": "wechat_account_feed",
            "lane": "fact_anchor",
            "tier": "A",
            "category": "wechat_account",
        }
        company = {"id": "example", "name": "Example", "aliases": ["Example"]}
        with patch.object(pilot.meridian_pipeline, "adapter_source_items", return_value=([], "", "missing_ingestion")):
            unavailable = pilot.fetch_source(source, company, 5)
        self.assertEqual(unavailable["status"], "unavailable")
        self.assertEqual(unavailable["error"], "missing_ingestion")

        sample_items = [{"title": "Official launch", "url": "https://mp.weixin.qq.com/s/demo", "summary": ""}]
        with patch.object(pilot.meridian_pipeline, "adapter_source_items", return_value=(sample_items, "hash", "ok")):
            ok = pilot.fetch_source(source, company, 5)
        self.assertEqual(ok["status"], "ok")
        self.assertEqual(ok["relevant_items"], 1)


if __name__ == "__main__":
    unittest.main()
