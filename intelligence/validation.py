"""Structural checks are deterministic; semantic truth still requires evidence/review."""
from __future__ import annotations

import datetime as dt

from .policy import CONTEXT_KEYS, EVIDENCE_RELATIONS, FACT_STAGES, IMPORTANCE_LIMITS, RELATIONS, TAXONOMY


def obj(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise ValueError("object_fields_invalid")
    return value


def text(value, limit=2000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("text_invalid")
    return value


def integer(value, maximum):
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError("integer_invalid")
    return value


def sequence(value, maximum=100):
    if not isinstance(value, list) or len(value) > maximum:
        raise ValueError("list_invalid")
    return value


def references(value, allowed, required=False):
    sequence(value)
    if any(not isinstance(x, str) for x in value) or not set(value) <= set(allowed) or len(value) != len(set(value)):
        raise ValueError("invalid_reference")
    if required and not value:
        raise ValueError("reference_required")
    return value


def quote(value, source):
    text(value, 6000)
    if value not in source:
        raise ValueError("quote_not_in_source")


def extraction(result, source):
    obj(result, {"events", "context_candidates"})
    for event in sequence(result["events"], 6):
        obj(event, {"subject", "action", "object", "counterparty", "amount", "event_time", "stage", "canonical_fact", "claims"})
        for field in ("subject", "action", "canonical_fact"):
            text(event[field])
        for field in ("object", "counterparty", "amount", "event_time"):
            if event[field] is not None:
                text(event[field], 500)
        if event["stage"] not in FACT_STAGES:
            raise ValueError("stage_invalid")
        claims = sequence(event["claims"], 12)
        ids = set()
        for claim in claims:
            obj(claim, {"claim_id", "text", "role", "kind", "quote"})
            text(claim["claim_id"], 50)
            text(claim["text"])
            quote(claim["quote"], source)
            if claim["role"] not in {"essential", "supporting"} or claim["kind"] not in {"action", "self_disclosure", "regulatory_decision", "effect", "forecast"}:
                raise ValueError("claim_invalid")
            if claim["claim_id"] in ids:
                raise ValueError("duplicate_claim_id")
            ids.add(claim["claim_id"])
        if not any(x["role"] == "essential" for x in claims):
            raise ValueError("essential_claim_required")
    for candidate in sequence(result["context_candidates"], 12):
        obj(candidate, {"context_key", "value", "unit", "reporting_period", "as_of_date", "quote"})
        if candidate["context_key"] not in CONTEXT_KEYS:
            raise ValueError("context_key_invalid")
        text(candidate["value"])
        quote(candidate["quote"], source)
        for key in ("unit", "reporting_period"):
            if candidate[key] is not None:
                text(candidate[key], 300)
        if candidate["as_of_date"] is not None:
            dt.date.fromisoformat(candidate["as_of_date"])
    return result


def extraction_enrich(result, existing, source):
    obj(result, {"event", "reason"})
    text(result["reason"])
    if result["event"] is None:
        return result
    extraction({"events": [result["event"]], "context_candidates": []}, source)
    event = result["event"]
    if event["subject"] != existing["subject"] or event["action"] != existing["action"]:
        raise ValueError("enrichment_identity_changed")
    for field in ("counterparty", "amount", "event_time"):
        if existing.get(field) and event.get(field) and existing[field] != event[field]:
            raise ValueError("enrichment_fact_conflict")
    return result


def classification(result, facts):
    obj(result, {"primary_category", "secondary_tags", "confidence", "alternative_category", "alternative_confidence", "reason", "supporting_fact_ids"})
    if result["primary_category"] not in {*TAXONOMY, "pending_classification"}:
        raise ValueError("category_invalid")
    integer(result["confidence"], 100)
    for tag in sequence(result["secondary_tags"], 3):
        text(tag, 60)
    if result["alternative_category"] is None:
        if result["alternative_confidence"] is not None:
            raise ValueError("alternative_invalid")
    else:
        if result["alternative_category"] not in TAXONOMY or result["alternative_category"] == result["primary_category"]:
            raise ValueError("alternative_invalid")
        integer(result["alternative_confidence"], 100)
    text(result["reason"])
    references(result["supporting_fact_ids"], [c["claim_id"] for c in facts["claims"]], True)
    return result


def importance(result, facts, context):
    obj(result, {"components", "overall_reason", "missing_context"})
    obj(result["components"], IMPORTANCE_LIMITS)
    for dimension, maximum in IMPORTANCE_LIMITS.items():
        component = obj(result["components"][dimension], {"score", "reason", "fact_ids", "context_fact_ids"})
        if component["score"] is not None:
            integer(component["score"], maximum)
        text(component["reason"])
        references(component["fact_ids"], [c["claim_id"] for c in facts["claims"]])
        references(component["context_fact_ids"], [c["id"] for c in context])
        if component["score"] is not None and not component["fact_ids"] + component["context_fact_ids"]:
            raise ValueError("score_reference_required")
    text(result["overall_reason"])
    missing = set()
    for item in sequence(result["missing_context"], 20):
        obj(item, {"dimension", "description"})
        if item["dimension"] not in IMPORTANCE_LIMITS:
            raise ValueError("missing_dimension_invalid")
        text(item["description"])
        missing.add(item["dimension"])
    if any(c["score"] is None and d not in missing for d, c in result["components"].items()):
        raise ValueError("missing_context_reason_required")
    return result


def evidence(result, facts, observations):
    obj(result, {"links"})
    claims = {c["claim_id"] for c in facts["claims"]}
    obs = {o["id"]: o for o in observations}
    seen = set()
    for link in sequence(result["links"], 120):
        obj(link, {"claim_id", "observation_id", "relation", "quote", "modality_match", "conflict_fields", "direct_basis", "origin_ref", "origin_quote", "reason"})
        integer(link["observation_id"], 2**63 - 1)
        key = (link["claim_id"], link["observation_id"])
        if key in seen or key[0] not in claims or key[1] not in obs:
            raise ValueError("evidence_pair_invalid")
        seen.add(key)
        if link["relation"] not in EVIDENCE_RELATIONS or type(link["modality_match"]) is not bool:
            raise ValueError("evidence_relation_invalid")
        if link["direct_basis"] not in {"own_record", "named_document", "named_interview", "anonymous", "cited_report", "unspecified"}:
            raise ValueError("basis_invalid")
        if link["relation"] != "unrelated":
            quote(link["quote"], obs[key[1]]["text"])
        elif link["quote"] is not None:
            quote(link["quote"], obs[key[1]]["text"])
        if link["origin_ref"] is not None:
            text(link["origin_ref"], 500)
            quote(link["origin_quote"], obs[key[1]]["text"])
            if link["origin_ref"] not in link["origin_quote"]:
                raise ValueError("origin_not_in_quote")
        elif link["origin_quote"] is not None:
            quote(link["origin_quote"], obs[key[1]]["text"])
        for field in sequence(link["conflict_fields"], 10):
            if field not in {"subject", "action", "object", "counterparty", "amount", "event_time", "stage", "claim"}:
                raise ValueError("conflict_field_invalid")
        if link["relation"] == "supports" and (not link["modality_match"] or link["conflict_fields"]):
            raise ValueError("support_with_conflict")
        text(link["reason"])
    if seen != {(claim, obs_id) for claim in claims for obs_id in obs}:
        raise ValueError("evidence_coverage_incomplete")
    return result


def relations(result, candidate, existing):
    obj(result, {"relations"})
    by_id = {x["event_id"]: x for x in existing}
    seen = set()
    for relation in sequence(result["relations"], 5):
        obj(relation, {"event_id", "relation", "confidence", "reason", "candidate_fact_ids", "existing_fact_ids"})
        integer(relation["event_id"], 2**63 - 1)
        if relation["event_id"] not in by_id or relation["event_id"] in seen or relation["relation"] not in RELATIONS:
            raise ValueError("relation_invalid")
        seen.add(relation["event_id"])
        integer(relation["confidence"], 100)
        text(relation["reason"])
        references(relation["candidate_fact_ids"], [c["claim_id"] for c in candidate["claims"]], True)
        references(relation["existing_fact_ids"], [c["claim_id"] for c in by_id[relation["event_id"]]["facts"]["claims"]], True)
    return result


def content(result, allowed):
    obj(result, {"title", "summary", "title_claim_ids", "summary_claim_ids"})
    text(result["title"], 60)
    text(result["summary"], 100)
    ids = [x["claim_id"] for x in allowed]
    references(result["title_claim_ids"], ids, True)
    references(result["summary_claim_ids"], ids, True)
    if not {x["claim_id"] for x in allowed if x["role"] == "essential"} <= set(result["summary_claim_ids"]):
        raise ValueError("essential_content_omitted")
    return result


def content_check(result):
    obj(result, {"supported", "issues"})
    if type(result["supported"]) is not bool:
        raise ValueError("content_check_invalid")
    for issue in sequence(result["issues"], 20):
        text(issue)
    if result["supported"] and result["issues"]:
        raise ValueError("content_check_inconsistent")
    return result


def importance_check(result):
    obj(result, {"unsupported_dimensions"})
    seen = set()
    for issue in sequence(result["unsupported_dimensions"], 5):
        obj(issue, {"dimension", "reason"})
        if issue["dimension"] not in IMPORTANCE_LIMITS or issue["dimension"] in seen:
            raise ValueError("importance_check_invalid")
        seen.add(issue["dimension"])
        text(issue["reason"])
    return result
