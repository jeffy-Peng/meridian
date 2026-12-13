"""Behavioral guards for deferred event hydration and stable pagination."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from meridian import db, queries


class QueryPageTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(db, "DB_PATH", Path(tmp) / "test.db"))
        self.enterContext(patch.dict(os.environ, MERIDIAN_DB_READ_ONLY="0", MERIDIAN_EVENT_READ_SOURCE="legacy"))
        db.init_db()
        with db.connect() as conn:
            conn.execute("INSERT INTO companies(id,name,aliases_json,themes_json) VALUES ('a','A','[]','[]'),('b','B','[]','[]')")
            conn.executemany("""
                INSERT INTO events(company_id,company_name,title,summary,url,source_name,source_type,
                            source_tier,credibility,event_type,score,confidence,push_level,
                            why_it_matters,published_at,discovered_at,event_key)
                VALUES (?, 'A', '测试事件发布', '测试', ?, '测试', 'official_rss',
                        'A', 95, 'ai', ?, '高', '常规', '测试', '2025-01-01', '2025-01-01', ?)
            """, [('b' if i == 2 else 'a', f'https://example.org/{i}', 70 if i > 1 else 60,
                   'same' if i <= 2 else '') for i in range(1, 8)])

    def test_rank_filter_and_page_boundaries(self):
        common = {"mode": ["all"], "page_size": ["5"]}
        for sort in ("hot", "time"):
            query = dict(common, sort=[sort])
            first = queries.api_events(query)
            second = queries.api_events(dict(query, page=["2"]))
            outside = queries.api_events(dict(query, page=["3"]))
            self.assertEqual([item["id"] for item in first["items"]], [7, 6, 5, 4, 3])
            self.assertEqual(len(second["items"]), 1)
            item = second["items"][0]
            self.assertNotIn("total_matches", item)
            self.assertEqual((item["id"], item["event_key_count"], item["cluster_count"]), (2, 2, 2))
            self.assertEqual(outside["items"], [])
            for page in (first, second, outside):
                self.assertEqual(page["pagination"]["total"], 6)
                self.assertEqual(page["pagination"]["total_pages"], 2)
        filtered = queries.api_events(dict(common, company=["a"], page=["2"]))
        self.assertEqual(filtered["items"][0]["id"], 1)
        self.assertEqual(filtered["items"][0]["cluster_count"], 1)

    def test_source_count_survives_deferred_hydration(self):
        with db.connect() as conn:
            conn.execute("""
                INSERT INTO sources(company_id,name,url,type,credibility)
                VALUES ('b','B','https://example.org/rss','official_rss',95)
            """)
            conn.execute("""
                INSERT INTO raw_items(source_id,company_id,company_name,title,summary,url,canonical_url,
                    source_name,source_type,source_tier,source_category,credibility,published_at,
                    discovered_at,title_fingerprint,content_hash,event_key,event_id)
                SELECT 1,company_id,company_name,title,summary,url,url,source_name,source_type,
                       source_tier,source_category,credibility,published_at,discovered_at,'','',event_key,2
                FROM events WHERE id <= 3
            """)
            conn.execute("""INSERT INTO event_sources
                            SELECT event_id,id,source_name,url,source_tier,published_at FROM raw_items""")
        item = queries.api_events({"mode": ["all"]})["items"][-1]
        self.assertEqual((item["id"], item["event_key_count"]), (2, 2))
        self.assertEqual((item["source_count"], item["cluster_count"]), (3, 3))

    def test_evidence_lookup_uses_index(self):
        with db.connect() as conn:
            details = conn.execute("EXPLAIN QUERY PLAN SELECT title, summary FROM raw_items WHERE event_id IN (1,2)").fetchall()
            self.assertTrue(any("idx_raw_items_event_id" in row["detail"] for row in details))
