"""Event deduplication matching, company topic profiles, and representative event ranking."""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from meridian.domain import (
    AMBIGUOUS_ENTITY_ALIASES,
    DUPLICATE_CJK_GENERIC_BIGRAMS,
    DUPLICATE_EVENT_WINDOW_HOURS,
    DUPLICATE_TITLE_CJK_SIMILARITY,
    SAME_EVENT_ACTION_FAMILIES,
    SUPPORTED_AI_ASSESSMENT_VERSIONS,
    configured_llm_model,
)
from meridian.text import (
    canonicalize_url,
    cjk_bigrams,
    cjk_title_similarity,
    contains_term,
    normalize_for_match,
    token_similarity,
)


def same_event_action_families(value: str) -> set[str]:
    return {
        family
        for family, terms in SAME_EVENT_ACTION_FAMILIES.items()
        if any(contains_term(value, term) for term in terms)
    }


def distinctive_title_bigrams(
    value: str,
    topic_aliases: list[str],
    ignored_bigrams: set[str],
) -> set[str]:
    masked = value or ""
    for alias in topic_aliases:
        if re.search(r"[\u4e00-\u9fff]", alias):
            masked = masked.replace(alias, " ")
    for terms in SAME_EVENT_ACTION_FAMILIES.values():
        for term in terms:
            if re.search(r"[\u4e00-\u9fff]", term):
                masked = masked.replace(term, " ")
    return cjk_bigrams(masked) - ignored_bigrams


def company_match_profile(
    conn: sqlite3.Connection,
    company_id: str,
) -> tuple[list[str], set[str]]:
    row = conn.execute(
        "SELECT name, aliases_json FROM companies WHERE id = ?",
        (company_id,),
    ).fetchone()
    if row is None:
        return [], set(DUPLICATE_CJK_GENERIC_BIGRAMS)
    try:
        aliases = [str(alias).strip() for alias in json.loads(row["aliases_json"] or "[]")]
    except (TypeError, ValueError, json.JSONDecodeError):
        aliases = []

    company_aliases = {normalize_for_match(company_id), normalize_for_match(row["name"] or "")}
    if aliases:
        company_aliases.add(normalize_for_match(aliases[0]))
    if len(aliases) > 1 and not re.search(r"[\u4e00-\u9fff]", row["name"] or ""):
        second_alias = normalize_for_match(aliases[1])
        if re.search(r"[\u4e00-\u9fff]", second_alias):
            company_aliases.add(second_alias)

    topic_aliases: list[str] = []
    for alias in sorted(aliases, key=lambda value: len(normalize_for_match(value))):
        normalized = normalize_for_match(alias)
        if len(normalized) < 2 or normalized in company_aliases or normalized in AMBIGUOUS_ENTITY_ALIASES:
            continue
        if any(existing in normalized for existing in topic_aliases):
            continue
        topic_aliases.append(normalized)

    ignored_bigrams = set(DUPLICATE_CJK_GENERIC_BIGRAMS)
    for value in company_aliases:
        ignored_bigrams.update(cjk_bigrams(value))
    for terms in SAME_EVENT_ACTION_FAMILIES.values():
        for term in terms:
            ignored_bigrams.update(cjk_bigrams(term))
    for alias in topic_aliases:
        ignored_bigrams.update(cjk_bigrams(alias))
    return topic_aliases, ignored_bigrams


def company_topic_aliases(conn: sqlite3.Connection, company_id: str) -> list[str]:
    return company_match_profile(conn, company_id)[0]


def same_event_content(
    item: dict[str, Any],
    candidate: dict[str, Any],
    topic_aliases: list[str],
    ignored_bigrams: set[str] | None = None,
) -> bool:
    if item.get("canonical_url") and item.get("canonical_url") == candidate.get("canonical_url"):
        return True

    item_title = str(item.get("title", ""))
    candidate_title = str(candidate.get("title", ""))
    generic_title = any(
        marker in title
        for title in (item_title, candidate_title)
        for marker in ("相关动态", "事件待概括")
    )
    if generic_title:
        return False

    for field in ("content_hash", "title_fingerprint", "event_key"):
        if item.get(field) and item.get(field) == candidate.get(field):
            return True

    item_pending = str(item.get("content_origin") or "") == "pending_llm"
    candidate_pending = str(candidate.get("content_origin") or "") == "pending_llm"
    item_text = item_title if item_pending else f"{item_title} {item.get('summary', '')}"
    candidate_text = (
        candidate_title
        if candidate_pending
        else f"{candidate_title} {candidate.get('summary', '')}"
    )
    if token_similarity(item_text, candidate_text) >= 0.42:
        return True
    if cjk_title_similarity(item_title, candidate_title) >= DUPLICATE_TITLE_CJK_SIMILARITY:
        return True

    item_entities = {alias for alias in topic_aliases if contains_term(item_text, alias)}
    candidate_entities = {alias for alias in topic_aliases if contains_term(candidate_text, alias)}
    shared_entities = item_entities & candidate_entities
    shared_actions = same_event_action_families(item_text) & same_event_action_families(candidate_text)
    if len(shared_entities) >= 2 and shared_actions:
        return True
    ignored = ignored_bigrams or DUPLICATE_CJK_GENERIC_BIGRAMS
    distinctive_bigrams = (
        distinctive_title_bigrams(item_title, topic_aliases, ignored)
        & distinctive_title_bigrams(candidate_title, topic_aliases, ignored)
    )
    return len(shared_entities) >= 1 and bool(shared_actions) and bool(distinctive_bigrams)


def find_duplicate_event(conn: sqlite3.Connection, item: dict[str, Any], event_type: str) -> int | None:
    canonical_url = item.get("canonical_url") or canonicalize_url(str(item.get("url", "")))
    existing = conn.execute(
        "SELECT id FROM events WHERE url = ? OR canonical_url = ?",
        (item.get("url", ""), canonical_url),
    ).fetchone()
    if existing:
        return int(existing["id"])

    rows = conn.execute(
        """
        SELECT id, title, summary, canonical_url, title_fingerprint, content_hash, event_key, content_origin
        FROM events
        WHERE company_id = ?
          AND datetime(published_at) BETWEEN datetime(?, ?) AND datetime(?, ?)
        ORDER BY score DESC, published_at DESC, id DESC
        LIMIT 80
        """,
        (
            item.get("company_id", ""),
            item.get("published_at", ""),
            f"-{DUPLICATE_EVENT_WINDOW_HOURS} hours",
            item.get("published_at", ""),
            f"+{DUPLICATE_EVENT_WINDOW_HOURS} hours",
        ),
    ).fetchall()
    topic_aliases, ignored_bigrams = company_match_profile(
        conn,
        str(item.get("company_id", "")),
    )
    for row in rows:
        if same_event_content(item, dict(row), topic_aliases, ignored_bigrams):
            return int(row["id"])
    return None


def event_representative_rank(event: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
    assessed = int(
        str(event.get("assessment_model") or "") == configured_llm_model()
        and int(event.get("assessment_version") or 0) in SUPPORTED_AI_ASSESSMENT_VERSIONS
        and int(event.get("evidence_score") if event.get("evidence_score") is not None else -1) >= 0
    )
    tier_rank = {"A": 4, "B": 3, "C": 2, "D": 1}.get(str(event.get("source_tier") or ""), 0)
    ready = int(str(event.get("content_origin") or "") == "llm")
    return (
        assessed,
        ready,
        tier_rank,
        int(event.get("evidence_score") if event.get("evidence_score") is not None else -1),
        int(event.get("score") or 0),
        min(500, len(str(event.get("title") or "")) + len(str(event.get("summary") or ""))),
    )
