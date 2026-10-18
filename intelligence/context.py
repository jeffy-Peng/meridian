from __future__ import annotations

import datetime as dt
import json

from . import validation
from .identity import subject_resolved
from .policy import NUMERIC_CONTEXT_KEYS
from .store import digest, dump, now


def accept_candidates(store, observation, candidates):
    profile = json.loads(observation["source_json"])
    for item in candidates:
        if item["as_of_date"] is None:
            # Still preserve the proposal in extraction_results; it is not a dated background fact yet.
            continue
        ctx_id = store.record("context_facts", company_id=observation["company_id"], context_key=item["context_key"],
                              payload_json=dump(item), observation_id=observation["id"],
                              available_at=observation["available_at"], as_of_date=item["as_of_date"])
        valid_numeric = item["context_key"] in NUMERIC_CONTEXT_KEYS and item["value"] in item["quote"] and any(c.isdigit() for c in item["value"])
        clear = valid_numeric and item["unit"] and item["unit"] in item["quote"] and item["reporting_period"] and item["reporting_period"] in item["quote"]
        eligible = profile.get("role") == "company_official" and profile.get("company_id") == observation["company_id"] and clear
        conflicts = []
        for other in store.all("SELECT * FROM context_facts WHERE company_id=? AND context_key=? AND id<>?",
                               (observation["company_id"], item["context_key"], ctx_id)):
            old = json.loads(other["payload_json"])
            if old["reporting_period"] == item["reporting_period"] and old["value"] != item["value"]:
                conflicts.append(other["id"])
        if conflicts:
            for other_id in [*conflicts, ctx_id]:
                store.record("context_reviews", context_fact_id=other_id, status="disputed", actor="system",
                             reason="同一字段同一统计周期出现不同数值；需核对单位、口径和更正关系。")
        elif eligible:
            store.record("context_reviews", context_fact_id=ctx_id, status="confirmed", actor="system",
                         reason="自身正式披露；数值、单位、统计周期和原文引用齐全。")


def snapshot(store, event, fact_version):
    cutoff = fact_version["as_of_time"]
    entries = []
    identity_ok = subject_resolved(store, event, fact_version)
    # Both the reference period and availability time matter. No future-disclosed hindsight.
    rows = store.all("""SELECT c.*,r.status FROM context_facts c JOIN context_reviews r ON r.id=(
        SELECT MAX(r2.id) FROM context_reviews r2 WHERE r2.context_fact_id=c.id)
        WHERE c.company_id=? AND c.available_at<=? AND c.as_of_date<=? AND r.status='confirmed'
        ORDER BY c.as_of_date DESC,c.id DESC""", (event["company_id"], cutoff, cutoff[:10]))
    selected = set()
    for row in rows if identity_ok else []:
        if row["context_key"] in selected:
            continue
        selected.add(row["context_key"])
        payload = json.loads(row["payload_json"])
        age = (dt.date.fromisoformat(cutoff[:10]) - dt.date.fromisoformat(row["as_of_date"])).days
        entries.append({"id": f"CTX{row['id']}", "context_key": row["context_key"],
                        "value": payload["value"], "unit": payload["unit"], "reporting_period": payload["reporting_period"],
                        "as_of_date": row["as_of_date"], "potentially_outdated": age > 550})
    facts = json.loads(fact_version["facts_json"])
    history = store.all("""SELECT f.id,f.facts_json,f.as_of_time FROM events e
        JOIN event_fact_versions f ON f.id=e.current_fact_version_id
        JOIN event_evidence_assessments a ON a.id=e.current_evidence_assessment_id AND a.fact_version_id=f.id
        WHERE e.company_id=? AND e.id<>? AND f.as_of_time<? AND json_extract(a.payload_json,'$.status')='sufficient'
        AND json_extract(a.payload_json,'$.as_of_time')<=?
        ORDER BY f.as_of_time DESC LIMIT 100""", (event["company_id"], event["id"], cutoff, cutoff))
    for row in history if identity_ok else []:
        historical = json.loads(row["facts_json"])
        if historical["action"] == facts["action"] and len([e for e in entries if e["id"].startswith("HIST")]) < 3:
            entries.append({"id": f"HIST{row['id']}", "statement": historical["canonical_fact"], "as_of_date": row["as_of_time"][:10]})
    payload = {"facts": entries, "as_of_time": cutoff, "history_coverage": "partial_not_exhaustive", "builder_version": "context-v1"}
    hash_ = digest(payload)
    old = store.one("SELECT id FROM importance_context_snapshots WHERE event_id=? AND fact_version_id=? AND content_hash=?",
                    (event["id"], fact_version["id"], hash_))
    if old:
        return old["id"], entries
    snapshot_id = store.record("importance_context_snapshots", event_id=event["id"], fact_version_id=fact_version["id"],
                               content_hash=hash_, payload_json=dump(payload))
    return snapshot_id, entries


def review_context(store, context_id, status, actor, reason):
    validation.text(actor, 200)
    validation.text(reason)
    with store.transaction():
        row = store.one("SELECT company_id FROM context_facts WHERE id=?", (context_id,))
        if not row:
            raise ValueError("context_not_found")
        store.record("context_reviews", context_fact_id=context_id, status=status, actor=actor, reason=reason)
        # Recompute only affected company contexts. Existing human scores remain protected.
        for event in store.all("SELECT id FROM events WHERE company_id=?", (row["company_id"],)):
            store.enqueue("assess", event["id"], "context-review:" + now())
