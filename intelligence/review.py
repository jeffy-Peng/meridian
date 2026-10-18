"""Local editor operations. No unauthenticated write API is exposed."""
import json

from . import validation
from .pipeline import public_facts
from .policy import POLICY_VERSION, importance_level
from .store import digest, dump, now


def adopt(store, kind, record_id, actor, reason):
    validation.text(actor, 200)
    validation.text(reason, 2000)
    table = {"classification": "event_classifications", "importance": "event_importance_assessments"}[kind]
    with store.transaction():
        record = store.one(f"SELECT * FROM {table} WHERE id=?", (record_id,))
        if not record:
            raise ValueError("assessment_not_found")
        event = store.one("SELECT * FROM events WHERE id=?", (record["event_id"],))
        if event["current_fact_version_id"] != record["fact_version_id"]:
            raise ValueError("cannot_adopt_stale_assessment")
        payload = json.loads(record["payload_json"])
        if kind == "classification" and (payload.get("primary_category") == "pending_classification" or "confidence" not in payload):
            raise ValueError("concrete_classification_required")
        if kind == "importance" and payload.get("score") is None:
            raise ValueError("complete_component_scores_required")
        payload.update(status="active", method="human", review_reason=reason)
        current = store.current(event["id"], kind)
        values = dict(event_id=event["id"], fact_version_id=record["fact_version_id"], payload_json=dump(payload),
                      method="human", actor=actor, previous_id=current["id"] if current else None)
        if kind == "importance":
            values["context_snapshot_id"] = record["context_snapshot_id"]
        adopted = store.record(table, **values)
        store.point(event["id"], kind, adopted)
        store.enqueue("assess", event["id"], "adopt:" + now())
        return adopted


def edit_assessment(store, kind, event_id, fact_version_id, payload, actor, reason):
    validation.text(actor, 200)
    validation.text(reason, 2000)
    with store.transaction():
        event = store.one("SELECT * FROM events WHERE id=?", (event_id,))
        if not event or event["current_fact_version_id"] != fact_version_id:
            raise ValueError("fact_version_changed")
        fact = store.one("SELECT facts_json FROM event_fact_versions WHERE id=?", (fact_version_id,))
        facts = public_facts(json.loads(fact["facts_json"]))
        current = store.current(event_id, kind)
        values = dict(event_id=event_id, fact_version_id=fact_version_id, method="human", actor=actor,
                      previous_id=current["id"] if current else None)
        if kind == "classification":
            validation.classification(payload, facts)
            if payload["primary_category"] == "pending_classification":
                raise ValueError("concrete_classification_required")
            table = "event_classifications"
        else:
            snapshot = store.one("SELECT * FROM importance_context_snapshots WHERE event_id=? AND fact_version_id=? ORDER BY id DESC LIMIT 1", (event_id, fact_version_id))
            if not snapshot:
                raise ValueError("context_snapshot_required")
            validation.importance(payload, facts, json.loads(snapshot["payload_json"])["facts"])
            scores = [c["score"] for c in payload["components"].values()]
            if None in scores:
                raise ValueError("complete_component_scores_required")
            payload = {**payload, "score": sum(scores), "level": importance_level(sum(scores))}
            values["context_snapshot_id"] = snapshot["id"]
            table = "event_importance_assessments"
        payload = {**payload, "status": "active", "method": "human", "review_reason": reason, "policy_version": POLICY_VERSION}
        record_id = store.record(table, payload_json=dump(payload), **values)
        store.point(event_id, kind, record_id)
        store.enqueue("assess", event_id, "manual-assessment:" + now())
        return record_id


def revise_facts(store, event_id, expected_version, observation_id, facts, actor, reason):
    validation.text(actor, 200)
    validation.text(reason)
    with store.transaction():
        event = store.one("SELECT * FROM events WHERE id=?", (event_id,))
        observation = store.one("SELECT * FROM observations WHERE id=?", (observation_id,))
        if not event or event["current_fact_version_id"] != expected_version:
            raise ValueError("fact_version_changed")
        linked = store.one("SELECT 1 FROM event_observations WHERE event_id=? AND observation_id=?", (event_id, observation_id))
        if not observation or (observation["company_id"] != event["company_id"] and not linked):
            raise ValueError("observation_company_mismatch")
        validation.extraction({"events": [facts], "context_candidates": []}, observation["text"])
        version_id = store.record("event_fact_versions", event_id=event_id, facts_json=dump(facts), fact_hash=digest(public_facts(facts)),
                                  as_of_time=observation["available_at"], origin_observation_id=observation_id,
                                  previous_id=expected_version, method="human", actor=actor, reason=reason)
        store.conn.execute("UPDATE events SET current_fact_version_id=? WHERE id=?", (version_id, event_id))
        store.conn.execute("INSERT OR IGNORE INTO event_observations VALUES(?,?,?)", (event_id, observation_id, now()))
        store.enqueue("assess", event_id, "fact-review:" + str(version_id))
        return version_id


def review_observation(store, event_id, observation_id, status, actor, reason):
    validation.text(actor, 200)
    validation.text(reason)
    if status not in {"included", "excluded"}:
        raise ValueError("observation_review_invalid")
    with store.transaction():
        event = store.one("SELECT company_id FROM events WHERE id=?", (event_id,))
        obs = store.one("SELECT company_id FROM observations WHERE id=?", (observation_id,))
        linked = store.one("SELECT 1 FROM event_observations WHERE event_id=? AND observation_id=?", (event_id, observation_id))
        if not event or not obs or (event["company_id"] != obs["company_id"] and not linked):
            raise ValueError("observation_company_mismatch")
        store.conn.execute("INSERT OR IGNORE INTO event_observations VALUES(?,?,?)", (event_id, observation_id, now()))
        record_id = store.record("event_observation_reviews", event_id=event_id, observation_id=observation_id,
                                 status=status, actor=actor, reason=reason)
        store.enqueue("assess", event_id, "observation-review:" + str(record_id))
        return record_id


def review_source(store, observation_id, profile, actor, reason):
    validation.text(actor, 200)
    validation.text(reason)
    validation.obj(profile, {"role", "publisher_id", "company_id", "subject_names"})
    if profile["role"] not in {"company_official", "regulator", "newsroom", "specialist", "aggregator", "unknown"}:
        raise ValueError("source_role_invalid")
    validation.text(profile["publisher_id"], 200)
    for name in validation.sequence(profile["subject_names"], 50):
        validation.text(name, 200)
    with store.transaction():
        obs = store.one("SELECT * FROM observations WHERE id=?", (observation_id,))
        if not obs:
            raise ValueError("observation_not_found")
        if profile["role"] == "company_official" and (profile["company_id"] != obs["company_id"] or not profile["subject_names"]):
            raise ValueError("official_source_subject_required")
        result = store.record("source_identity_reviews", observation_id=observation_id, profile_json=dump(profile), actor=actor, reason=reason)
        for event in store.all("SELECT event_id FROM event_observations WHERE observation_id=?", (observation_id,)):
            store.enqueue("assess", event["event_id"], "source-review:" + str(result))
        return result


def review_subject(store, event_id, fact_version_id, company_id, actor, reason):
    validation.text(actor, 200)
    validation.text(reason)
    with store.transaction():
        event = store.one("SELECT * FROM events WHERE id=?", (event_id,))
        if not event or event["current_fact_version_id"] != fact_version_id:
            raise ValueError("fact_version_changed")
        if not store.one("SELECT id FROM company_identities WHERE id=?", (company_id,)):
            raise ValueError("company_identity_not_registered")
        result = store.record("event_subject_reviews", event_id=event_id, fact_version_id=fact_version_id, company_id=company_id, actor=actor, reason=reason)
        store.conn.execute("UPDATE events SET company_id=? WHERE id=?", (company_id, event_id))
        store.enqueue("assess", event_id, "subject-review:" + str(result))
        return result
