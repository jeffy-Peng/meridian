from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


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


if __name__ == "__main__":
    unittest.main()
