from __future__ import annotations

import json
import sqlite3
from pathlib import Path


PUBLIC_STATES = {"important_confirmed", "important_unverified", "normal"}


class DecisionSnapshotUnavailable(RuntimeError):
    pass


def _payload(raw, code):
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError) as exc:
        raise DecisionSnapshotUnavailable(code) from exc
    if not isinstance(value, dict):
        raise DecisionSnapshotUnavailable(code)
    return value


def load_decision_items(path: str | Path) -> list[dict]:
    """Read the current decision snapshot without creating or mutating a database."""
    database = Path(path).resolve()
    if not database.is_file():
        raise DecisionSnapshotUnavailable("decision_database_missing")
    uri = f"file:{database.as_posix()}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT e.id, e.company_id, f.as_of_time, f.facts_json,
                   p.id AS decision_id, p.policy_version, p.payload_json AS decision_json,
                   i.payload_json AS importance_json, v.payload_json AS evidence_json,
                   n.payload_json AS content_json, c.payload_json AS classification_json,
                   o.url, o.published_at, o.source_json,
                   (SELECT COUNT(*) FROM event_observations eo WHERE eo.event_id=e.id) AS source_count
            FROM events e
            JOIN event_fact_versions f ON f.id=e.current_fact_version_id
            JOIN publication_decisions p ON p.id=e.current_publication_decision_id
            JOIN event_importance_assessments i ON i.id=p.importance_assessment_id
            JOIN event_evidence_assessments v ON v.id=p.evidence_assessment_id
            JOIN event_content_versions n ON n.id=p.content_version_id
            LEFT JOIN event_classifications c ON c.id=e.current_classification_id
            LEFT JOIN observations o ON o.id=f.origin_observation_id
            ORDER BY e.id
            """
        ).fetchall()
    except sqlite3.Error as exc:
        raise DecisionSnapshotUnavailable("decision_database_invalid") from exc
    finally:
        if "conn" in locals():
            conn.close()

    result = []
    for row in rows:
        decision = _payload(row["decision_json"], "decision_payload_invalid")
        state = decision.get("state")
        if state not in {*PUBLIC_STATES, "pending", "hidden"}:
            raise DecisionSnapshotUnavailable("decision_state_invalid")
        facts = _payload(row["facts_json"], "fact_payload_invalid")
        importance = _payload(row["importance_json"], "importance_payload_invalid")
        evidence = _payload(row["evidence_json"], "evidence_payload_invalid")
        content = _payload(row["content_json"], "content_payload_invalid")
        classification = _payload(row["classification_json"], "classification_payload_invalid") if row["classification_json"] else {}
        source = _payload(row["source_json"], "source_payload_invalid") if row["source_json"] else {}
        result.append({
            "id": row["id"],
            "decision_id": row["decision_id"],
            "company_id": row["company_id"],
            "title": content.get("title") or facts.get("canonical_fact") or "",
            "summary": content.get("summary") or facts.get("canonical_fact") or "",
            "url": row["url"] or "",
            "published_at": row["published_at"] or row["as_of_time"],
            "published_precision": "datetime" if row["published_at"] else "unknown",
            "source_name": source.get("source_name") or source.get("publisher_id") or "公开材料",
            "source_role": source.get("role") or "unknown",
            "source_count": max(1, int(row["source_count"] or 0)),
            "decision_state": state,
            "display_mode": decision.get("display_mode"),
            "decision_reason": decision.get("reason") or "",
            "decision_reason_codes": decision.get("reason_codes") or [],
            "requires_verification": bool(decision.get("requires_verification")),
            "fact_status": decision.get("fact_status"),
            "subject_status": decision.get("subject_status"),
            "importance": importance,
            "evidence": evidence,
            "classification": classification,
            "policy_version": row["policy_version"],
        })
    return result
