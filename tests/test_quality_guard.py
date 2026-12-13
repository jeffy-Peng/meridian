import sqlite3
import unittest

from intelligence.content import generate


class DraftModel:
    """Always approves the draft semantically, to isolate the deterministic check."""

    def __init__(self, title):
        self.title = title
        self.calls = []

    def run(self, task, material, validate, **kwargs):
        self.calls.append(task)
        value = ({"title": self.title, "summary": "获贷款10亿美元，期限3年。",
                  "title_claim_ids": ["loan"], "summary_claim_ids": ["loan", "term"]}
                 if task == "content" else {"supported": True, "issues": []})
        return validate(value), len(self.calls)


class NumericGuard(unittest.TestCase):
    def draft(self, title):
        client = DraftModel(title)
        claims = [{"claim_id": "loan", "text": "获贷款10 亿美元", "role": "essential"},
                  {"claim_id": "term", "text": "期限3年", "role": "supporting"}]
        evidence = {"claims": [dict(c, status="sufficient") for c in claims]}
        result = generate(client, {"claims": claims, "stage": "signed"}, evidence)
        return result, client.calls

    def test_wrong_units_and_unreferenced_figures_stop_before_semantic_check(self):
        for title in ("贷款10万美元", "贷款10亿欧元", "贷款3亿美元", "贷款期限3年", "贷款11亿美元"):
            with self.subTest(title=title):
                result, calls = self.draft(title)
                self.assertEqual(result["status"], "needs_review")
                self.assertEqual(calls, ["content"])

    def test_allowed_amount_keeps_semantic_check(self):
        result, calls = self.draft("获得10亿美元贷款")
        self.assertEqual(result["status"], "ready")
        self.assertEqual(calls, ["content", "content_verify"])


class UpdateNotice(unittest.TestCase):
    def test_pending_fallback_does_not_hide_subsequent_denial(self):
        from unittest.mock import Mock
        from intelligence.read_model import public_items

        store = Mock()
        store.all.return_value = [{"id": 1, "current_fact_version_id": 3}]
        store.current.return_value = {"fact_version_id": 2, "payload": {"state": "pending"}}
        store.one.side_effect = [
            {"facts_json": '{"stage":"denied"}'},
            {"id": 1, "fact_version_id": 1, "content_version_id": 1,
             "importance_assessment_id": 1, "evidence_assessment_id": 1,
             "payload_json": '{"state":"normal"}'},
            *[{"payload_json": "{}"}] * 3,
        ]
        item = public_items(store)["items"][0]
        self.assertIn("否认", item["update_notice"])
        self.assertEqual(item["fact_version_id"], 1)


class ShadowAudit(unittest.TestCase):
    def test_undecided_is_not_treated_as_a_rejection(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from benchmarks.quality.audit import shadow
        from intelligence.store import Store, now

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "shadow.db"
            with self.assertRaises(sqlite3.OperationalError):
                shadow(path)
            self.assertFalse(path.exists())
            store = Store(path)
            try:
                store.conn.execute("INSERT INTO events(company_id,created_at) VALUES (?,?)", ("example", now()))
            finally:
                store.close()
            original = path.read_bytes()
            report = shadow(path)
            self.assertEqual(report["blockers_nonexclusive"], {"no_decision": 1})
            self.assertEqual(report["visible_in_snapshot"], 0)
            self.assertEqual(original, path.read_bytes())
