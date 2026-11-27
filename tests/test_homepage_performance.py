import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
from meridian import classification as meridian_classification
from meridian import db as meridian_db


class HomepageQueryTests(unittest.TestCase):
    def test_all_stream_evaluates_selection_only_for_the_returned_page(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(meridian_db, 'DB_PATH', Path(directory) / 'radar.db'):
            app.init_db()
            with app.connect() as conn:
                conn.execute("INSERT INTO companies(id,name,aliases_json,themes_json) VALUES ('example','Example','[]','[]')")
                conn.executemany(
                    """INSERT INTO events(company_id,company_name,title,summary,url,source_name,
                       source_type,source_tier,source_category,event_type,score,credibility,confidence,
                       push_level,why_it_matters,published_at,discovered_at,event_key)
                       VALUES ('example','Example',?,? ,?,'Example News','official_html','A','official','ai',80,
                       95,'高','进入日报','Official release.',?,?,?)""",
                    [(f'Example launches model {i}', 'An official model release.', f'https://example.com/{i}',
                      '2026-10-12T00:00:00+00:00', '2026-10-12T00:00:00+00:00', f'event-{i}') for i in range(60)],
                )
            with patch.object(meridian_classification, 'event_quality_ok_sql', wraps=meridian_classification.event_quality_ok_sql) as quality:
                result = app.api_events({'mode': ['all'], 'page_size': ['5'], 'page': ['2']})
            self.assertEqual(result['pagination']['total'], 60)
            self.assertEqual([item['event_key'] for item in result['items']], [f'event-{i}' for i in range(54, 49, -1)])
            self.assertTrue(all(item['is_selected'] == 1 for item in result['items']))
            # SQL selection and display decoration each check only the five returned rows.
            self.assertLessEqual(quality.call_count, 10)

    def test_quality_cache_does_not_hide_material_or_score_changes(self):
        values = ('Ordinary update', 'General background.', 'Example News', 'public_media_rss',
                  'B', 'public_media', 'general', 60, 'https://example.com/quality-cache')
        self.assertEqual(app.event_quality_ok_sql(*values), 0)
        updated = ('公司收购对手', '公司宣布完成收购。', *values[2:7], 90, values[8])
        self.assertEqual(app.event_quality_ok_sql(*updated), 1)
        self.assertEqual(app.event_quality_ok_sql(*values), 0)
