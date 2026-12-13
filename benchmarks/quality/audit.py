"""Offline editorial audit. No ingestion, model calls or database migrations."""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from evaluation.harness import evaluate_case_set
from intelligence.read_model import public_items, status
from intelligence.store import Store


class Snapshot(Store):
    """Use existing read methods but skip Store's writable initialization."""

    def __init__(self, conn):
        self.conn = conn


def shadow(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("BEGIN")
        store = Snapshot(conn)
        report = status(store)
        visible = {item["event_id"] for item in public_items(store)["items"]}
        report["visible_in_snapshot"] = len(visible)
        report["extraction_results"] = conn.execute("SELECT COUNT(*) FROM extraction_results").fetchone()[0]
        reasons = Counter()
        pending = []
        for row in conn.execute("""
            SELECT e.id,p.payload_json,i.payload_json,v.payload_json,c.payload_json
            FROM events e
            LEFT JOIN publication_decisions p ON p.id=e.current_publication_decision_id
            LEFT JOIN event_importance_assessments i ON i.id=p.importance_assessment_id
            LEFT JOIN event_evidence_assessments v ON v.id=p.evidence_assessment_id
            LEFT JOIN event_content_versions c ON c.id=p.content_version_id
            WHERE p.id IS NULL OR json_extract(p.payload_json,'$.state')='pending'
            ORDER BY e.id"""):
            event_id = row[0]
            decision, importance, evidence, content = [json.loads(value or "{}") for value in tuple(row)[1:]]
            codes = decision.get("reason_codes") or ["no_decision" if not decision else "unspecified"]
            reasons.update(set(codes))
            pending.append({"event_id": event_id, "fallback_visible": event_id in visible,
                            "codes": codes, "importance": importance.get("status"),
                            "missing": [item["dimension"] for item in importance.get("missing_context", [])],
                            "evidence": evidence.get("status"), "content": content.get("status"),
                            "content_codes": content.get("reason_codes", [])})
        return {**report, "blockers_nonexclusive": dict(reasons.most_common()), "awaiting_review": pending}


def historical(path):
    cases = json.loads(path.read_text(encoding="utf-8"))
    events = cases["event_cases"]
    return {"official": evaluate_case_set(cases),
            "provisional_only": evaluate_case_set(cases, include_pending=True),
            "review_priority": {
                "possible_missed_important": [e["case_id"] for e in events
                                              if e["expected_decision"].startswith("important_")
                                              and e["current_display"] != "detailed"],
                "type_disagreements": [e["case_id"] for e in events
                                       if e["expected_event_type"] != e["current_event_type"]],
                "duplicate_disagreements": [e["case_id"] for e in cases["duplicate_pairs"]
                                            if e["expected_same_event"] != e["current_same_event"]]}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, default=Path("evaluation/round1/cases.json"))
    parser.add_argument("--shadow", type=Path)
    args = parser.parse_args()
    print(json.dumps({"history": historical(args.cases),
                      "shadow": shadow(args.shadow) if args.shadow else None}, ensure_ascii=False, indent=2))
