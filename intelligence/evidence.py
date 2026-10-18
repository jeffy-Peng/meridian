from __future__ import annotations

import json

from . import validation
from .llm_client import CallBudgetExceeded, ModelError
from .policy import POLICY_VERSION
from .store import digest


def suitability(claim, observation, link):
    """Eligibility is claim-relative; an exchange hosting a filing is not its author."""
    source = json.loads(observation["source_json"])
    role = source.get("role", "unknown")
    own = link["direct_basis"] == "own_record"
    is_subject = (source.get("company_id") == observation["company_id"]
                  and claim.get("subject", "").casefold() in {name.casefold() for name in source.get("subject_names", [])})
    direct = False
    if role == "company_official" and own and is_subject and claim["kind"] in {"action", "self_disclosure"}:
        score, direct = 25, True
    elif role == "regulator" and own and claim["kind"] == "regulatory_decision":
        score, direct = 25, True
    elif role == "company_official":
        score = 12  # Self-reported effects are not proof of actual adoption or causal impact.
    elif role == "newsroom":
        score = 18
    elif role == "specialist":
        score = 14
    else:
        score = 6
    return score, direct


def provenance(claim, observations, links):
    """Only affirmative origin evidence earns independence; uncertainty earns zero."""
    by_id = {o["id"]: o for o in observations}
    supports = [l for l in links if l["relation"] == "supports" and l["modality_match"]]
    parent = {l["observation_id"]: l["observation_id"] for l in supports}

    def root(item):
        while parent[item] != item:
            item = parent[item]
        return item

    edges = []
    for index, a in enumerate(supports):
        for b in supports[index + 1:]:
            left, right = by_id[a["observation_id"]], by_id[b["observation_id"]]
            ls, rs = json.loads(left["source_json"]), json.loads(right["source_json"])
            reason = None
            if left["content_hash"] == right["content_hash"]:
                reason = "identical_content"
            elif ls.get("role") != "aggregator" and rs.get("role") != "aggregator" and ls.get("publisher_id") and ls.get("publisher_id") == rs.get("publisher_id"):
                reason = "same_publisher"
            elif a["origin_ref"] and a["origin_ref"] == b["origin_ref"]:
                reason = "same_declared_origin"
            elif (a["origin_ref"] is not None and a["origin_ref"] in {right["url"], rs.get("publisher_id")}) or (b["origin_ref"] is not None and b["origin_ref"] in {left["url"], ls.get("publisher_id")}):
                reason = "cites_other_source"
            if reason:
                parent[root(b["observation_id"])] = root(a["observation_id"])
                edges.append({"from": a["observation_id"], "to": b["observation_id"], "relation": reason})
    groups = {}
    for link in supports:
        groups.setdefault(root(link["observation_id"]), []).append(link)
    clusters = []
    eligible_origins = set()
    for members in groups.values():
        affirmative = set()
        for link in members:
            observation = by_id[link["observation_id"]]
            source = json.loads(observation["source_json"])
            _, authoritative = suitability(claim, observation, link)
            if authoritative:
                affirmative.add("record:" + source["publisher_id"])
            elif source.get("role") in {"newsroom", "specialist"} and link["direct_basis"] == "named_interview" and link["origin_ref"] and link["origin_quote"]:
                affirmative.add("interview:" + link["origin_ref"])
        # Multiple origins inside an already dependent cluster still count as at most one.
        if affirmative:
            eligible_origins.add(sorted(affirmative)[0])
        clusters.append({"observation_ids": sorted(m["observation_id"] for m in members),
                         "independence_status": "documented" if affirmative else "unclear",
                         "documented_origins": sorted(affirmative)})
    independent_count = len(eligible_origins)
    score = 25 if independent_count >= 4 else 20 if independent_count == 3 else 15 if independent_count == 2 else 0
    return {"clusters": clusters, "relations": edges, "independent_count": independent_count,
            "independence_score": score, "graph_version": POLICY_VERSION, "graph_hash": digest([clusters, edges])}


def aggregate_claim(claim, observations, links):
    by_id = {o["id"]: o for o in observations}
    supports = [l for l in links if l["relation"] == "supports" and l["modality_match"]]
    partials = [l for l in links if l["relation"] == "partially_supports"]
    conflicts = [l for l in links if l["relation"] == "contradicts" or l["conflict_fields"]]
    graph = provenance(claim, observations, links)
    source_score = max((suitability(claim, by_id[l["observation_id"]], l)[0] for l in supports + partials), default=0)
    direct = any(suitability(claim, by_id[l["observation_id"]], l)[1] for l in supports)
    content_score = 35 if supports else 15 if partials else 0
    consistency = 0 if conflicts else 15 if supports else 5 if partials else 0
    score = content_score + source_score + graph["independence_score"] + consistency
    if conflicts:
        status = "conflicted"
    elif not supports and not partials:
        status = "unsupported"
    elif supports and score >= 70 and (direct or graph["independent_count"] >= 2):
        status = "sufficient"
    else:
        status = "limited"
    return {"claim_id": claim["claim_id"], "role": claim["role"], "status": status, "score": score,
            "components": {"content_support": content_score, "source_suitability": source_score,
                           "independence": graph["independence_score"], "consistency_completeness": consistency},
            "authoritative_direct": direct, "provenance": graph, "links": links}


def assess(client, facts, observations):
    # Bound each call without losing observations: batch, then aggregate ALL results per claim.
    runs, all_links = [], []
    for start in range(0, len(observations), 6):
        batch = observations[start:start + 6]
        material = {"claims": facts["claims"], "observations": [
            {"id": o["id"], "text": o["text"], "source": json.loads(o["source_json"])} for o in batch]}
        try:
            result, run_id = client.run("evidence", material,
                                       lambda r: validation.evidence(r, facts, batch), max_tokens=6500)
        except CallBudgetExceeded:
            raise
        except ModelError as exc:
            return {"status": "pending", "score": None, "reason_codes": [str(exc)], "run_ids": runs, "policy_version": POLICY_VERSION}
        runs.append(run_id)
        all_links.extend(result["links"])
    claims = [aggregate_claim({**c, "subject": facts["subject"]}, observations, [l for l in all_links if l["claim_id"] == c["claim_id"]]) for c in facts["claims"]]
    essential = [c for c in claims if c["role"] == "essential"]
    statuses = {c["status"] for c in essential}
    status = next((s for s in ("conflicted", "unsupported", "limited") if s in statuses), "sufficient") if essential else "unsupported"
    return {"status": status, "score": min((c["score"] for c in essential), default=0), "claims": claims,
            "run_ids": runs, "policy_version": POLICY_VERSION}
