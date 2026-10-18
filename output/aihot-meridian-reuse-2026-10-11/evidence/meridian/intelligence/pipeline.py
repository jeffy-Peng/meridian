from __future__ import annotations

import json

from . import classification, content, context, evidence, importance, validation
from .llm_client import CallBudgetExceeded, ModelError
from .identity import subject_resolved
from .policy import POLICY_VERSION
from .publication import decide
from .store import digest, dump, now


def public_facts(facts):
    # Strip source quotes/attribution metadata from evaluator input; preserve claim modality in text.
    return {**{k: v for k, v in facts.items() if k != "claims"},
            "claims": [{k: v for k, v in c.items() if k != "quote"} for c in facts["claims"]]}


def identity_matches(left, right, *, update=False):
    required = ("subject", "action", "object", "counterparty")
    if not left["object"] or any(left[k] != right[k] for k in required):
        return False
    if update:
        # Stage transitions need a concrete shared counterparty/object, not just 'company launched product'.
        return bool(left["counterparty"]) and left["stage"] != right["stage"]
    return bool(left["event_time"]) and all(left[k] == right[k] for k in ("amount", "event_time", "stage"))


class Pipeline:
    def __init__(self, store, client):
        self.store, self.client = store, client

    def candidate_relations(self, observation, facts):
        candidates = self.store.all("""SELECT e.id AS event_id,f.* FROM events e
            JOIN event_fact_versions f ON f.id=e.current_fact_version_id
            WHERE e.company_id=? ORDER BY e.id DESC LIMIT 30""", (observation["company_id"],))
        for candidate in candidates:
            existing = json.loads(candidate["facts_json"])
            linked = self.store.one("""SELECT o.id FROM observations o JOIN event_observations eo ON eo.observation_id=o.id
                WHERE eo.event_id=? AND o.content_hash=?""", (candidate["event_id"], observation["content_hash"]))
            if linked and public_facts(existing) == public_facts(facts):
                return [{"event_id": candidate["event_id"], "relation": "same_event", "confidence": 100,
                         "reason": "原始材料与结构化事实完全相同。", "exact": True}], None, candidates
        # Candidate retrieval is intentionally broader than the final merge rule.
        selected = [{"event_id": c["event_id"], "facts": public_facts(json.loads(c["facts_json"]))}
                    for c in candidates if json.loads(c["facts_json"])["subject"] == facts["subject"]
                    and json.loads(c["facts_json"])["action"] == facts["action"]][:5]
        if not selected:
            return [], None, candidates
        try:
            result, run = self.client.run("relation", {"candidate": public_facts(facts), "existing_events": selected},
                                          lambda r: validation.relations(r, facts, selected), max_tokens=1500)
            return result["relations"], run, candidates
        except CallBudgetExceeded:
            raise
        except ModelError:
            # Keep the event separate. A failed dedup call never deletes or suppresses it.
            return [], None, candidates

    def extract(self, job):
        s = self.store
        obs = s.one("SELECT * FROM observations WHERE id=?", (job["target_id"],))
        if not obs:
            raise ValueError("observation_not_found")
        prior = s.one("SELECT * FROM extraction_results WHERE observation_id=?", (obs["id"],))
        if prior:
            return
        source = json.loads(obs["source_json"])
        parent_id = source.get("enriches_observation_id")
        if type(parent_id) is int:
            self.extract_enrichment(job, obs, parent_id)
            return
        extracted, run = self.client.run("extraction", {"company_id": obs["company_id"], "text": obs["text"]},
                                         lambda r: validation.extraction(r, obs["text"]), max_tokens=4500)
        extraction_runs = [run]
        if not extracted["events"]:
            second, second_run = self.client.run("extraction_empty_verify", {"text": obs["text"]},
                                                 lambda r: validation.extraction(r, obs["text"]), max_tokens=4500)
            extraction_runs.append(second_run)
            extracted = {"events": second["events"], "context_candidates": extracted["context_candidates"]}
        resolutions = [(facts, *self.candidate_relations(obs, facts)) for facts in extracted["events"]]
        with s.transaction():
            if not s.owns(job):
                raise ValueError("job_lease_lost")
            if s.one("SELECT observation_id FROM extraction_results WHERE observation_id=?", (obs["id"],)):
                return
            s.record("extraction_results", observation_id=obs["id"], run_id=run,
                     payload_json=dump({**extracted, "run_ids": extraction_runs,
                                        "review_status": "formed" if extracted["events"] else "no_event_needs_review"}))
            context.accept_candidates(s, obs, extracted["context_candidates"])
            for facts, relations, relation_run, candidates in resolutions:
                selected = None
                by_id = {c["event_id"]: c for c in candidates}
                for relation in relations:
                    candidate = by_id[relation["event_id"]]
                    current = s.one("SELECT current_fact_version_id FROM events WHERE id=?", (candidate["event_id"],))
                    if current["current_fact_version_id"] != candidate["id"]:
                        continue
                    existing = json.loads(candidate["facts_json"])
                    same = relation["relation"] == "same_event" and (
                        relation.get("exact") or identity_matches(facts, existing))
                    update = relation["relation"] == "update_of" and identity_matches(facts, existing, update=True)
                    if relation["confidence"] >= 95 and (same or update):
                        if selected is not None:  # Ambiguous matches stay separate for review.
                            selected = None
                            break
                        selected = (candidate, "update_of" if update else "same_event")
                if selected:
                    candidate, relation_type = selected
                    event_id = candidate["event_id"]
                    old_facts = json.loads(candidate["facts_json"])
                    if relation_type == "same_event":
                        # Preserve the original fact version on duplicate evidence. New details remain in observations.
                        facts = old_facts
                    previous_id = candidate["id"]
                else:
                    event_id = s.conn.execute("INSERT INTO events(company_id,created_at) VALUES(?,?)",
                                              (obs["company_id"], now())).lastrowid
                    previous_id = None
                    relation_type = "new"
                hash_ = digest(public_facts(facts))
                version = s.one("SELECT id FROM event_fact_versions WHERE event_id=? AND fact_hash=?", (event_id, hash_))
                if version:
                    version_id = version["id"]
                else:
                    version_id = s.record("event_fact_versions", event_id=event_id, facts_json=dump(facts), fact_hash=hash_,
                                          as_of_time=obs["available_at"], origin_observation_id=obs["id"], previous_id=previous_id)
                s.conn.execute("UPDATE events SET current_fact_version_id=? WHERE id=?", (version_id, event_id))
                s.conn.execute("INSERT OR IGNORE INTO event_observations(event_id,observation_id,linked_at) VALUES(?,?,?)",
                               (event_id, obs["id"], now()))
                for relation in relations:
                    if relation["event_id"] != event_id and relation["relation"] != "unrelated":
                        s.record("event_relations", event_id=event_id, target_event_id=relation["event_id"], relation=relation["relation"],
                                 status="needs_review", payload_json=dump(relation), run_id=relation_run)
                s.enqueue("assess", event_id, digest([version_id, obs["id"], POLICY_VERSION]))

    def extract_enrichment(self, job, observation, parent_id):
        s = self.store
        targets = s.all("""SELECT e.id AS event_id,f.* FROM events e
            JOIN event_fact_versions f ON f.id=e.current_fact_version_id
            JOIN event_observations eo ON eo.event_id=e.id
            WHERE eo.observation_id=? AND e.company_id=? ORDER BY e.id LIMIT 6""",
            (parent_id, observation["company_id"]))
        if not targets:
            raise ValueError("enrichment_parent_event_missing")
        results, run_ids = [], []
        for target in targets:
            existing = json.loads(target["facts_json"])
            result, run_id = self.client.run(
                "extraction_enrich",
                {"existing_facts": public_facts(existing), "article_text": observation["text"]},
                lambda r, old=existing: validation.extraction_enrich(r, old, observation["text"]),
                max_tokens=4500,
            )
            run_ids.append(run_id)
            results.append((target, result))
        with s.transaction():
            if not s.owns(job):
                raise ValueError("job_lease_lost")
            if s.one("SELECT observation_id FROM extraction_results WHERE observation_id=?", (observation["id"],)):
                return
            formed = [result["event"] for _, result in results if result["event"] is not None]
            s.record("extraction_results", observation_id=observation["id"], run_id=run_ids[0] if run_ids else None,
                     payload_json=dump({"events": formed, "context_candidates": [], "run_ids": run_ids,
                                        "parent_observation_id": parent_id,
                                        "review_status": "formed" if formed else "no_event_needs_review"}))
            for target, result in results:
                facts = result["event"]
                if facts is None:
                    continue
                current = s.one("SELECT current_fact_version_id FROM events WHERE id=?", (target["event_id"],))
                if not current or current["current_fact_version_id"] != target["id"]:
                    raise ValueError("event_changed_during_enrichment")
                fact_hash = digest(public_facts(facts))
                version = s.one("SELECT id FROM event_fact_versions WHERE event_id=? AND fact_hash=?",
                                (target["event_id"], fact_hash))
                version_id = version["id"] if version else s.record(
                    "event_fact_versions", event_id=target["event_id"], facts_json=dump(facts), fact_hash=fact_hash,
                    as_of_time=observation["available_at"], origin_observation_id=observation["id"],
                    previous_id=target["id"], reason="原始正文补充同一事件事实",
                )
                s.conn.execute("UPDATE events SET current_fact_version_id=? WHERE id=?",
                               (version_id, target["event_id"]))
                s.conn.execute("INSERT OR IGNORE INTO event_observations(event_id,observation_id,linked_at) VALUES(?,?,?)",
                               (target["event_id"], observation["id"], now()))
                s.record("event_observation_reviews", event_id=target["event_id"], observation_id=parent_id,
                         status="excluded", actor="system",
                         reason=f"正文快照 observation:{observation['id']} 已替代聚合标题材料。")
                s.enqueue("assess", target["event_id"], digest([version_id, observation["id"], POLICY_VERSION]))

    def assess(self, job):
        s = self.store
        event = s.one("SELECT * FROM events WHERE id=?", (job["target_id"],))
        if not event:
            raise ValueError("event_not_found")
        version = s.one("SELECT * FROM event_fact_versions WHERE id=?", (event["current_fact_version_id"],))
        facts = json.loads(version["facts_json"])
        observations = s.event_observations(event["id"])
        revision = digest([version["id"], [(o["id"], o["source_json"]) for o in observations]])
        clean = public_facts(facts)
        old_class = s.current(event["id"], "classification")
        old_importance = s.current(event["id"], "importance")
        context_id, ctx = context.snapshot(s, event, version)
        identity_ok = subject_resolved(s, event, version)
        input_hash = digest([revision, POLICY_VERSION, identity_ok,
                             self.client.signature("evidence", "content", "content_verify")])
        keep_class = old_class and old_class["fact_version_id"] == version["id"] and (old_class["method"] == "human" or
            (old_class["payload"].get("evaluation_signature") == self.client.signature("classification", "classification_verify")
             and (old_class["payload"].get("status") == "active" or "proposals" in old_class["payload"])))
        keep_importance = old_importance and old_importance["fact_version_id"] == version["id"] and (old_importance["method"] == "human" or
            (old_importance["context_snapshot_id"] == context_id and old_importance["payload"].get("evaluation_signature") == self.client.signature("importance", "importance_verify")
             and old_importance["payload"].get("status") in {"completed", "needs_context"}))
        previous_evidence = s.current(event["id"], "evidence")
        previous_publication = s.current(event["id"], "publication")
        if (previous_evidence and previous_publication and keep_importance and keep_class
                and previous_evidence["input_hash"] == input_hash
                and previous_publication["importance_assessment_id"] == old_importance["id"]
                and old_importance["context_snapshot_id"] == context_id
                and old_importance["payload"].get("status") in {"completed", "active", "needs_context"}
                and previous_evidence["payload"].get("status") != "pending"):
            return  # Repeated evidence import/job recovery is not a new editorial decision.
        class_result = old_class["payload"] if keep_class else classification.classify(self.client, clean, changing=bool(old_class))
        importance_result = old_importance["payload"] if keep_importance else importance.assess(self.client, clean, ctx)
        evidence_result = evidence.assess(self.client, facts, observations)
        evidence_result["as_of_time"] = max((o["available_at"] for o in observations), default=version["as_of_time"])
        content_result = content.generate(self.client, clean, evidence_result)
        with s.transaction():
            if not s.owns(job):
                raise ValueError("job_lease_lost")
            current = s.one("SELECT * FROM events WHERE id=?", (event["id"],))
            if current["company_id"] != event["company_id"] or subject_resolved(s, current, version) != identity_ok:
                raise ValueError("subject_changed_during_assessment")
            current_obs = s.event_observations(event["id"])
            if revision != digest([current["current_fact_version_id"], [(o["id"], o["source_json"]) for o in current_obs]]):
                raise ValueError("event_changed_during_assessment")
            # Manual decisions written while the network calls ran win this compare-and-swap.
            for field in ("current_classification_id", "current_importance_assessment_id"):
                if current[field] != event[field]:
                    raise ValueError("review_changed_during_assessment")
            class_id = old_class["id"] if keep_class else None
            if class_id is None:
                if old_class and old_class["method"] == "human":
                    class_result = {**class_result, "status": "needs_review", "reason_codes": ["human_override_conflict"]}
                class_id = s.record("event_classifications", event_id=event["id"], fact_version_id=version["id"],
                                    payload_json=dump(class_result), method=class_result["method"], actor="system", previous_id=old_class["id"] if old_class else None)
                if not old_class or old_class["method"] != "human":
                    s.point(event["id"], "classification", class_id)
            importance_id = old_importance["id"] if keep_importance else None
            if importance_id is None:
                if old_importance and old_importance["method"] == "human":
                    importance_result = {**importance_result, "status": "needs_review", "reason_codes": ["human_override_conflict"]}
                importance_id = s.record("event_importance_assessments", event_id=event["id"], fact_version_id=version["id"], context_snapshot_id=context_id,
                                         payload_json=dump(importance_result), method="model", actor="system", previous_id=old_importance["id"] if old_importance else None)
                if not old_importance or old_importance["method"] != "human":
                    s.point(event["id"], "importance", importance_id)
            evidence_id = s.record("event_evidence_assessments", event_id=event["id"], fact_version_id=version["id"],
                                   payload_json=dump(evidence_result), input_hash=input_hash)
            s.point(event["id"], "evidence", evidence_id)
            content_id = s.record("event_content_versions", event_id=event["id"], fact_version_id=version["id"],
                                  evidence_assessment_id=evidence_id, payload_json=dump(content_result))
            previous = s.current(event["id"], "publication")
            public = s.one("SELECT id FROM publication_decisions WHERE event_id=? AND json_extract(payload_json,'$.state') IN ('important_confirmed','important_unverified','normal') LIMIT 1", (event["id"],))
            decision = decide(facts, importance_result, evidence_result, content_result, previously_public=bool(public), subject_resolved=identity_ok)
            decision["fact_status"] = "disputed" if evidence_result["status"] == "conflicted" else "confirmed" if evidence_result["status"] == "sufficient" else "candidate"
            decision["subject_status"] = "resolved" if identity_ok else "pending"
            decision_id = s.record("publication_decisions", event_id=event["id"], fact_version_id=version["id"],
                                   importance_assessment_id=importance_id, evidence_assessment_id=evidence_id,
                                   content_version_id=content_id, policy_version=POLICY_VERSION, payload_json=dump(decision),
                                   previous_id=previous["id"] if previous else None)
            s.point(event["id"], "publication", decision_id)

    def work(self, limit=20):
        completed, failed = 0, []
        for _ in range(limit):
            job = self.store.claim_job()
            if not job:
                break
            try:
                (self.extract if job["kind"] == "extract" else self.assess)(job)
                self.store.finish_job(job)
                completed += 1
            except CallBudgetExceeded:
                self.store.conn.execute("UPDATE jobs SET status='pending',attempts=attempts-1,owner=NULL,lease_until=NULL WHERE id=? AND owner=?", (job["id"], job["owner"]))
                return {"completed": completed, "failed": failed, "calls": self.client.calls, "stopped": "call_budget_exhausted"}
            except (ModelError, ValueError) as exc:
                error = str(exc)
                self.store.finish_job(job, error)
                failed.append({"job_id": job["id"], "error": error})
        return {"completed": completed, "failed": failed, "calls": self.client.calls}
