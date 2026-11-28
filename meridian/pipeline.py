"""Source ingestion pipeline, event persistence, evidence linking, and duplicate consolidation."""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import threading
import time
from typing import Any

from meridian import classification, db, dedup, feeds, filings, llm, network, wechat
from meridian.domain import (
    ADAPTER_SOURCE_TYPES,
    AI_ASSESSMENT_VERSION,
    DEMO_EVENTS,
    DUPLICATE_EVENT_LOOKBACK_DAYS,
    DUPLICATE_EVENT_WINDOW_HOURS,
    FTC_PRESS_RELEASE_LIST_URL,
    FTC_PRESS_RELEASE_RSS_URL,
    MAX_FEED_BYTES,
    MAX_REFRESH_ERROR_RATIO,
    OFFICIAL_WECHAT_ROLES,
    PUBLIC_SOURCE_COMPANY_ID,
    SCORING_VERSION,
    SUPPORTED_AI_ASSESSMENT_VERSIONS,
    configured_llm_model,
)
from meridian.text import (
    build_event_key,
    canonicalize_url,
    iso_now,
    item_content_hash,
    parse_compact_source_url,
    stable_hash,
    title_fingerprint,
)


REFRESH_LOCK = threading.Lock()


def adapter_source_items(source: sqlite3.Row | dict[str, Any], max_items: int) -> tuple[list[dict[str, str]], str, str]:
    source_type = source["type"]
    collection_status = "ok"
    if source_type == "sec_filings":
        items = filings.sec_company_items(source["url"], max_items)
    elif source_type == "hkex_announcements":
        items = filings.hkex_announcement_items(source["url"], max_items)
    elif source_type in {"wechat_account_feed", "public_wechat_account_feed"}:
        source_info = parse_compact_source_url(source["url"])
        ingestion_status = wechat.wechat_ingestion_status(source_info)
        if ingestion_status != "ready":
            return [], "", ingestion_status
        try:
            items = wechat.wechat_account_items(source["url"], max_items)
        except wechat.WechatAccountNotFoundError:
            return [], "", "account_not_found"
        if not items:
            collection_status = "no_recent_articles"
    elif source_type == "wechat_search":
        items = wechat.wechat_search_items(source["url"], max_items)
    else:
        return [], "", "unsupported_adapter"
    payload = json.dumps(items, ensure_ascii=False, sort_keys=True)
    return items, stable_hash(payload), collection_status


def prepare_event_item(item: dict[str, Any]) -> tuple[dict[str, Any], int, str, str, str, str]:
    normalized = {
        **item,
        "source_tier": item.get("source_tier", "C"),
        "source_category": item.get("source_category", "top_media"),
        "published_at": item.get("published_at") or iso_now(),
        "published_precision": item.get("published_precision") or "datetime",
    }
    normalized["canonical_url"] = canonicalize_url(str(normalized.get("url", "")))
    normalized["published_at"] = item.get("published_at_resolved") or network.resolve_published_at(normalized)
    normalized["title_fingerprint"] = title_fingerprint(str(normalized.get("title", "")))
    normalized["content_hash"] = item_content_hash(
        str(normalized.get("title", "")),
        str(normalized.get("summary", "")),
    )
    score, event_type, confidence, push_level, why = classification.score_event(normalized)
    normalized["event_key"] = build_event_key(
        str(normalized.get("company_id", "")),
        event_type,
        str(normalized.get("published_at", "")),
        str(normalized.get("title", "")),
        str(normalized.get("summary", "")),
    )
    return normalized, score, event_type, confidence, push_level, why


def update_event_evidence(conn: sqlite3.Connection, event_id: int, reassess_ai: bool = False) -> None:
    event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    if event is None:
        return
    sources = conn.execute(
        """
        SELECT es.source_name, es.url, es.source_tier, es.published_at,
               r.title, r.summary, r.credibility
        FROM event_sources es
        LEFT JOIN raw_items r ON r.id = es.raw_item_id
        WHERE es.event_id = ?
        ORDER BY CASE es.source_tier WHEN 'A' THEN 1 WHEN 'B' THEN 2 WHEN 'C' THEN 3 ELSE 4 END
        """,
        (event_id,),
    ).fetchall()
    has_ai_assessment = (
        str(event["assessment_model"] or "") == configured_llm_model()
        and int(event["assessment_version"] or 0) in SUPPORTED_AI_ASSESSMENT_VERSIONS
        and int(event["evidence_score"] if event["evidence_score"] is not None else -1) >= 0
    )
    if has_ai_assessment:
        if reassess_ai and int(event["llm_required"] or 0) == 1 and len(sources) > 1:
            item = dict(event)
            item["_evidence_sources"] = [dict(source) for source in sources]
            assessed = llm.llm_localize_event(item, str(event["event_type"] or "general"), "")
            if assessed:
                llm.apply_ai_assessment(conn, event_id, assessed, target_model=configured_llm_model())
                return
            error = (llm.LLM_LAST_ERROR or "ai_reassessment_failed")[:500]
            if len(sources) > 1:
                conn.execute(
                    "UPDATE events SET evidence_reason = ?, llm_last_error = ? WHERE id = ?",
                    (
                        f"已合并 {len(sources)} 条可追溯材料，核心主张可相互印证；"
                        "其中可能包含转载或同源改写，材料数量不等同于独立信源数量，"
                        "仍需以官方信息确认细节。",
                        error,
                        event_id,
                    ),
                )
            else:
                conn.execute("UPDATE events SET llm_last_error = ? WHERE id = ?", (error, event_id))
        evidence_score = int(event["evidence_score"])
        conn.execute(
            "UPDATE events SET confidence = ?, push_level = ? WHERE id = ?",
            (
                classification.confidence_for_evidence(evidence_score),
                classification.push_level_for(int(event["score"] or 0), evidence_score),
                event_id,
            ),
        )
        return
    best_tier = sources[0]["source_tier"] if sources else event["source_tier"]
    evidence_score = classification.evidence_score_for(best_tier, int(event["credibility"] or 50), max(1, len(sources)))
    conn.execute(
        "UPDATE events SET confidence = ?, push_level = ? WHERE id = ?",
        (
            classification.confidence_for_evidence(evidence_score),
            classification.push_level_for(int(event["score"] or 0), evidence_score),
            event_id,
        ),
    )


def merge_event_records(
    conn: sqlite3.Connection,
    primary_id: int,
    duplicate_ids: list[int],
    reassess_ai: bool = True,
) -> int:
    merged = 0
    for duplicate_id in duplicate_ids:
        if duplicate_id == primary_id:
            continue
        conn.execute(
            """
            INSERT OR IGNORE INTO event_sources(
                event_id, raw_item_id, source_name, url, source_tier, published_at
            )
            SELECT ?, raw_item_id, source_name, url, source_tier, published_at
            FROM event_sources
            WHERE event_id = ?
            """,
            (primary_id, duplicate_id),
        )
        conn.execute("DELETE FROM event_sources WHERE event_id = ?", (duplicate_id,))
        conn.execute(
            "UPDATE raw_items SET event_id = ?, status = 'linked' WHERE event_id = ?",
            (primary_id, duplicate_id),
        )
        deleted = conn.execute("DELETE FROM events WHERE id = ?", (duplicate_id,)).rowcount
        merged += max(0, int(deleted or 0))
    if merged:
        update_event_evidence(conn, primary_id, reassess_ai=reassess_ai)
    return merged


def consolidate_duplicate_events(
    conn: sqlite3.Connection,
    lookback_days: int = DUPLICATE_EVENT_LOOKBACK_DAYS,
    reassess_ai: bool = True,
) -> dict[str, int]:
    since = (
        dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=max(1, lookback_days))
    ).isoformat().replace("+00:00", "Z")
    rows = [
        dict(row)
        for row in conn.execute(
            """
            SELECT *
            FROM events
            WHERE datetime(published_at) >= datetime(?)
            ORDER BY company_id, published_at, id
            """,
            (since,),
        ).fetchall()
    ]
    parents = list(range(len(rows)))
    profiles_by_company: dict[str, tuple[list[str], set[str]]] = {}

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parents[right_root] = left_root

    for left_index, left in enumerate(rows):
        left_time = dt.datetime.fromisoformat(str(left["published_at"]).replace("Z", "+00:00"))
        company_id = str(left["company_id"])
        topic_aliases, ignored_bigrams = profiles_by_company.setdefault(
            company_id,
            dedup.company_match_profile(conn, company_id),
        )
        for right_index in range(left_index + 1, len(rows)):
            right = rows[right_index]
            if right["company_id"] != left["company_id"]:
                break
            right_time = dt.datetime.fromisoformat(str(right["published_at"]).replace("Z", "+00:00"))
            if (right_time - left_time).total_seconds() > DUPLICATE_EVENT_WINDOW_HOURS * 3600:
                break
            if dedup.same_event_content(left, right, topic_aliases, ignored_bigrams):
                union(left_index, right_index)

    clusters: dict[int, list[dict[str, Any]]] = {}
    for index, row in enumerate(rows):
        clusters.setdefault(find(index), []).append(row)

    consolidated_clusters = 0
    removed_events = 0
    for cluster in clusters.values():
        if len(cluster) < 2:
            continue
        primary = max(cluster, key=dedup.event_representative_rank)
        duplicate_ids = [int(event["id"]) for event in cluster if event["id"] != primary["id"]]
        removed = merge_event_records(conn, int(primary["id"]), duplicate_ids, reassess_ai=reassess_ai)
        if removed:
            consolidated_clusters += 1
            removed_events += removed
    return {"clusters": consolidated_clusters, "events_removed": removed_events}


def link_event_source(
    conn: sqlite3.Connection,
    event_id: int,
    raw_item_id: int | None,
    item: dict[str, Any],
    reassess_ai: bool = False,
) -> None:
    if raw_item_id is None:
        return
    conn.execute(
        """
        INSERT OR IGNORE INTO event_sources(event_id, raw_item_id, source_name, url, source_tier, published_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            event_id,
            raw_item_id,
            item.get("source_name", ""),
            item.get("url", ""),
            item.get("source_tier", "C"),
            item.get("published_at", iso_now()),
        ),
    )
    conn.execute("UPDATE raw_items SET status = 'linked', event_id = ? WHERE id = ?", (event_id, raw_item_id))
    update_event_evidence(conn, event_id, reassess_ai=reassess_ai)


def insert_raw_item(conn: sqlite3.Connection, source_id: int, item: dict[str, Any]) -> tuple[int | None, dict[str, Any]]:
    normalized, score, event_type, confidence, push_level, why = prepare_event_item(item)
    normalized["_score"] = score
    normalized["_event_type"] = event_type
    normalized["_confidence"] = confidence
    normalized["_push_level"] = push_level
    normalized["_why_it_matters"] = why
    normalized["published_at_resolved"] = normalized["published_at"]
    existing = conn.execute(
        "SELECT id, event_id FROM raw_items WHERE canonical_url = ?",
        (normalized["canonical_url"],),
    ).fetchone()
    if existing:
        normalized["_existing_event_id"] = existing["event_id"]
        return None, normalized
    cur = conn.execute(
        """
        INSERT INTO raw_items(
            source_id, company_id, company_name, title, summary, url, canonical_url,
            source_name, source_type, source_tier, source_category, credibility,
            published_at, published_precision, discovered_at, title_fingerprint, content_hash, event_key, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new')
        """,
        (
            source_id,
            normalized["company_id"],
            normalized["company_name"],
            normalized["title"],
            normalized.get("summary", ""),
            normalized["url"],
            normalized["canonical_url"],
            normalized["source_name"],
            normalized.get("source_type", "unknown"),
            normalized["source_tier"],
            normalized["source_category"],
            int(normalized.get("credibility", 50)),
            normalized["published_at"],
            normalized.get("published_precision", "datetime"),
            iso_now(),
            normalized["title_fingerprint"],
            normalized["content_hash"],
            normalized["event_key"],
        ),
    )
    return int(cur.lastrowid), normalized


def persist_event(conn: sqlite3.Connection, item: dict[str, Any], raw_item_id: int | None = None) -> str:
    normalized, score, event_type, confidence, push_level, why = prepare_event_item(item)
    for key in ("_score", "_event_type", "_confidence", "_push_level", "_why_it_matters"):
        if key in item:
            normalized[key] = item[key]
    score = int(normalized.get("_score", score))
    event_type = str(normalized.get("_event_type", event_type))
    confidence = str(normalized.get("_confidence", confidence))
    push_level = str(normalized.get("_push_level", push_level))
    why = str(normalized.get("_why_it_matters", why))

    duplicate_id = dedup.find_duplicate_event(conn, normalized, event_type)
    if duplicate_id is not None:
        link_event_source(conn, duplicate_id, raw_item_id, normalized, reassess_ai=True)
        return "merged"

    localized = llm.localize_event_content(normalized, event_type)
    evidence_score = classification.evidence_score_for(
        normalized["source_tier"],
        int(normalized.get("credibility", 50)),
    )
    assessment_model = ""
    assessment_version = 0
    importance_reason = ""
    evidence_reason = ""
    assessment_fields: tuple[Any, ...] = ("fact", *([-1] * 9))
    if localized.get("content_origin") == "llm":
        score = int(localized["importance_score"])
        evidence_score = int(localized["evidence_score"])
        confidence = classification.confidence_for_evidence(evidence_score)
        push_level = classification.push_level_for(score, evidence_score)
        why = str(localized["importance_reason"])
        importance_reason = str(localized["importance_reason"])
        evidence_reason = str(localized["evidence_reason"])
        assessment_model = str(localized.get("llm_model") or configured_llm_model())
        assessment_version = AI_ASSESSMENT_VERSION
        assessment_fields = llm.assessment_storage_values(localized)
    try:
        conn.execute(
            """
            INSERT INTO events(
                company_id, company_name, title, summary, url, canonical_url,
                source_name, source_type, source_tier, source_category, credibility,
                event_type, score, confidence, push_level, why_it_matters,
                published_at, published_precision, discovered_at, title_fingerprint, content_hash, event_key,
                content_origin, llm_model, llm_enriched_at, llm_required, scoring_version,
                evidence_score, importance_reason, evidence_reason, assessment_model, assessment_version,
                claim_type, impact_change, impact_scope, impact_commitment, impact_persistence, impact_novelty,
                evidence_directness, evidence_verifiability, evidence_reliability, evidence_independence
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                normalized["company_id"],
                normalized["company_name"],
                localized["title"],
                localized["summary"],
                normalized["url"],
                normalized["canonical_url"],
                normalized["source_name"],
                normalized.get("source_type", "unknown"),
                normalized["source_tier"],
                normalized["source_category"],
                int(normalized.get("credibility", 50)),
                event_type,
                score,
                confidence,
                push_level,
                why,
                normalized["published_at"],
                normalized.get("published_precision", "datetime"),
                iso_now(),
                normalized["title_fingerprint"],
                normalized["content_hash"],
                normalized["event_key"],
                localized.get("content_origin", "source"),
                localized.get("llm_model", ""),
                iso_now() if localized.get("content_origin") == "llm" else "",
                1,
                SCORING_VERSION,
                evidence_score,
                importance_reason,
                evidence_reason,
                assessment_model,
                assessment_version,
                *assessment_fields,
            ),
        )
        event_id = int(conn.execute("SELECT last_insert_rowid() AS id").fetchone()["id"])
        link_event_source(conn, event_id, raw_item_id, normalized)
        return "inserted"
    except sqlite3.IntegrityError:
        duplicate_id = dedup.find_duplicate_event(conn, normalized, event_type)
        if duplicate_id is not None:
            link_event_source(conn, duplicate_id, raw_item_id, normalized, reassess_ai=True)
            return "merged"
        return "seen"


def insert_event(conn: sqlite3.Connection, item: dict[str, Any]) -> bool:
    return persist_event(conn, item) == "inserted"


def process_source_items(
    conn: sqlite3.Connection,
    source: sqlite3.Row,
    source_id: int,
    items: list[dict[str, str]],
    result: dict[str, Any],
) -> tuple[str, str]:
    newest_url = ""
    newest_published_at = ""
    for item in items:
        source_info = parse_compact_source_url(source["url"])
        source_role = source_info.get("role", "")
        matched_company = None
        if source["company_id"] == PUBLIC_SOURCE_COMPANY_ID:
            matched_company = classification.public_source_company_match(
                conn,
                f"{item['title']} {item.get('summary', '')}",
            )
            if matched_company is None:
                result["skipped"] += 1
                continue
        elif source["type"] in {"media_rss", "public_media_html", "public_media_rss"}:
            subject_company = classification.explicit_subject_company_match(conn, item["title"])
            if subject_company is not None:
                matched_company = subject_company
        if source["type"] == "wechat_search" and not classification.company_alias_hit(
            item["title"],
            source["company_name"],
            source["company_aliases_json"],
        ):
            result["skipped"] += 1
            continue
        if source["type"] == "wechat_account_feed" and source_role not in OFFICIAL_WECHAT_ROLES and not classification.company_alias_hit(
            f"{item['title']} {item.get('summary', '')}",
            source["company_name"],
            source["company_aliases_json"],
        ):
            result["skipped"] += 1
            continue
        if source["company_id"] != PUBLIC_SOURCE_COMPANY_ID and source["type"] == "media_rss" and not classification.company_alias_hit(
            f"{item['title']} {item.get('summary', '')}",
            source["company_name"],
            source["company_aliases_json"],
        ):
            result["skipped"] += 1
            continue
        candidate = {
            "company_id": matched_company["id"] if matched_company is not None else source["company_id"],
            "company_name": matched_company["name"] if matched_company is not None else source["company_name"],
            "title": item["title"],
            "summary": item["summary"],
            "url": item["url"],
            "source_name": source["name"],
            "source_type": source["type"],
            "source_tier": source["tier"],
            "source_category": source["category"],
            "credibility": source["credibility"],
            "published_at": item["published_at"],
            "published_precision": item.get("published_precision", "datetime"),
            "published_at_strategy": source["date_strategy"],
        }
        raw_item_id, prepared = insert_raw_item(conn, source_id, candidate)
        if raw_item_id is None:
            result["skipped"] += 1
            continue
        result["new_raw"] += 1
        status = persist_event(conn, prepared, raw_item_id)
        if status == "inserted":
            result["inserted"] += 1
        elif status == "merged":
            result["merged"] += 1
        else:
            result["skipped"] += 1
        if not newest_published_at or prepared["published_at"] > newest_published_at:
            newest_published_at = prepared["published_at"]
            newest_url = prepared["url"]
    return newest_url, newest_published_at


def seed_demo_events() -> int:
    inserted = 0
    with db.connect() as conn:
        for index, item in enumerate(DEMO_EVENTS, start=1):
            event = {**item, "published_at": item.get("published_at") or iso_now(index * 3)}
            if insert_event(conn, event):
                inserted += 1
    return inserted


def wechat_refresh_interval_seconds() -> int:
    try:
        return max(0, int(os.getenv("MERIDIAN_WECHAT_REFRESH_INTERVAL_SECONDS", "14400")))
    except ValueError:
        return 14400


def wechat_request_delay_seconds() -> float:
    try:
        return max(0.0, float(os.getenv("MERIDIAN_WECHAT_REQUEST_DELAY_SECONDS", "1.5")))
    except ValueError:
        return 1.5


def wechat_source_in_cooldown(check: Any, now: dt.datetime | None = None) -> bool:
    interval = wechat_refresh_interval_seconds()
    if interval <= 0 or not check:
        return False
    if check["last_status"] not in {"ok", "same_hash", "no_recent_articles"}:
        return False
    checked_at = str(check["last_checked_at"] or "").strip()
    if not checked_at:
        return False
    try:
        parsed = dt.datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return False
    reference = now or dt.datetime.now(dt.timezone.utc)
    return (reference - parsed).total_seconds() < interval


def refresh_sources() -> dict[str, Any]:
    llm.LLM_CIRCUIT_OPEN = False
    if not REFRESH_LOCK.acquire(blocking=False):
        return {"checked": 0, "inserted": 0, "skipped": 0, "errors": [{"source": "scheduler", "error": "refresh_already_running"}]}

    started_at = iso_now()
    wechat.WECHAT_ACCOUNT_FETCH_CACHE.clear()
    wechat_live_fetches = 0
    base_headers = {"User-Agent": "BigTechRadarMVP/0.6 (+incremental source monitoring; contact: local research prototype)"}
    result: dict[str, Any] = {
        "checked": 0,
        "inserted": 0,
        "merged": 0,
        "consolidated": 0,
        "new_raw": 0,
        "unchanged": 0,
        "skipped": 0,
        "errors": [],
    }

    try:
        with db.connect() as conn:
            sources = conn.execute(
                """
                SELECT s.*, c.name AS company_name, c.aliases_json AS company_aliases_json
                FROM sources s
                JOIN companies c ON c.id = s.company_id
                ORDER BY s.company_id, s.name
                """
            ).fetchall()

            for source in sources:
                if not int(source["enabled"]):
                    result["skipped"] += 1
                    continue
                result["checked"] += 1
                source_id = int(source["id"])
                check = conn.execute("SELECT * FROM source_checks WHERE source_id = ?", (source_id,)).fetchone()
                raw_count = conn.execute("SELECT COUNT(*) AS n FROM raw_items WHERE source_id = ?", (source_id,)).fetchone()["n"]
                headers = dict(base_headers)
                retry_coverage_gap = bool(check and check["last_status"] == "coverage_gap")
                if check and raw_count > 0 and check["etag"] and not retry_coverage_gap:
                    headers["If-None-Match"] = check["etag"]
                if check and raw_count > 0 and check["last_modified"] and not retry_coverage_gap:
                    headers["If-Modified-Since"] = check["last_modified"]
                try:
                    if source["type"] in ADAPTER_SOURCE_TYPES:
                        max_items = max(1, int(source["max_items"] or 20))
                        is_wechat_account = source["type"] in {"wechat_account_feed", "public_wechat_account_feed"}
                        if is_wechat_account and wechat_source_in_cooldown(check):
                            result["unchanged"] += 1
                            continue
                        if source["type"] == "wechat_search":
                            time.sleep(0.8)
                        elif is_wechat_account and wechat_live_fetches > 0 and os.getenv("WECHAT_WERSS_BASE_URL", "").strip():
                            delay = wechat_request_delay_seconds()
                            if delay > 0 and wechat.wechat_ingestion_status() == "ready":
                                time.sleep(delay)
                        items, page_hash, adapter_status = adapter_source_items(source, max_items)
                        if is_wechat_account and adapter_status in {"ok", "no_recent_articles"}:
                            wechat_live_fetches += 1
                        if is_wechat_account and adapter_status != "ok":
                            successful_empty_check = adapter_status in {"no_recent_articles", "covered_by_parent"}
                            result["unchanged" if successful_empty_check else "skipped"] += 1
                            db.upsert_source_check(
                                conn,
                                source_id,
                                last_status=adapter_status,
                                last_success_at=iso_now() if successful_empty_check else None,
                                page_hash=page_hash,
                                last_seen_url=check["last_seen_url"] if check else "",
                                last_seen_published_at=check["last_seen_published_at"] if check else "",
                                consecutive_errors=0 if successful_empty_check else (int(check["consecutive_errors"] or 0) + 1 if check else 1),
                            )
                            continue
                        if check and raw_count > 0 and check["page_hash"] == page_hash:
                            result["unchanged"] += 1
                            db.upsert_source_check(
                                conn,
                                source_id,
                                last_status="same_hash",
                                last_success_at=iso_now(),
                                page_hash=page_hash,
                                last_seen_url=check["last_seen_url"] if check else "",
                                last_seen_published_at=check["last_seen_published_at"] if check else "",
                            )
                            continue
                        newest_url, newest_published_at = process_source_items(conn, source, source_id, items, result)
                        db.upsert_source_check(
                            conn,
                            source_id,
                            last_status="ok",
                            last_success_at=iso_now(),
                            page_hash=page_hash,
                            last_seen_url=newest_url or (check["last_seen_url"] if check else ""),
                            last_seen_published_at=newest_published_at or (check["last_seen_published_at"] if check else ""),
                        )
                        continue

                    if not source["url"].startswith("http"):
                        result["skipped"] += 1
                        continue
                    if "sec.gov" in source["url"]:
                        time.sleep(0.35)
                    response_status, response_headers, page_text, final_url = network.fetch_public_resource(
                        source["url"],
                        headers=headers,
                        timeout=15,
                        max_bytes=MAX_FEED_BYTES,
                        allow_not_modified=True,
                    )
                    if response_status == 304:
                        result["unchanged"] += 1
                        db.upsert_source_check(
                            conn,
                            source_id,
                            last_status="not_modified",
                            last_success_at=iso_now(),
                            etag=check["etag"] if check else "",
                            last_modified=check["last_modified"] if check else "",
                            page_hash=check["page_hash"] if check else "",
                            last_seen_url=check["last_seen_url"] if check else "",
                            last_seen_published_at=check["last_seen_published_at"] if check else "",
                        )
                        continue
                    page_hash = stable_hash(page_text)
                    if check and raw_count > 0 and check["page_hash"] == page_hash and not retry_coverage_gap:
                        result["unchanged"] += 1
                        db.upsert_source_check(
                            conn,
                            source_id,
                            last_status="same_hash",
                            last_success_at=iso_now(),
                            etag=response_headers.get("etag") or check["etag"],
                            last_modified=response_headers.get("last-modified") or check["last_modified"],
                            page_hash=page_hash,
                            last_seen_url=check["last_seen_url"] if check else "",
                            last_seen_published_at=check["last_seen_published_at"] if check else "",
                        )
                        continue
                    max_items = max(1, int(source["max_items"] or 20))
                    parsed_items = feeds.parse_source_items(page_text, final_url or source["url"])
                    source_status = "ok"
                    cursor_url = ""
                    cursor_published_at = ""
                    is_ftc_source = source["url"] in {FTC_PRESS_RELEASE_RSS_URL, FTC_PRESS_RELEASE_LIST_URL}
                    if is_ftc_source and parsed_items:
                        cursor_url = parsed_items[0].get("url", "")
                        cursor_published_at = parsed_items[0].get("published_at", "")
                        parsed_items, source_status = feeds.ftc_items_with_gap_recovery(
                            parsed_items[:max_items],
                            check["last_seen_url"] if check else "",
                        )
                    newest_url, newest_published_at = process_source_items(
                        conn,
                        source,
                        source_id,
                        parsed_items[:max_items] if not is_ftc_source else parsed_items,
                        result,
                    )
                    db.upsert_source_check(
                        conn,
                        source_id,
                        last_status=source_status,
                        last_success_at=iso_now(),
                        etag=response_headers.get("etag") or (check["etag"] if check else ""),
                        last_modified=response_headers.get("last-modified") or (check["last_modified"] if check else ""),
                        page_hash=page_hash,
                        last_seen_url=cursor_url or newest_url or "",
                        last_seen_published_at=cursor_published_at or newest_published_at or "",
                    )
                except Exception as exc:
                    result["errors"].append({"source": source["name"], "error": str(exc)})
                    db.upsert_source_check(conn, source_id, last_status="error", increment_errors=True)

            consolidation = consolidate_duplicate_events(conn)
            result["consolidated"] = consolidation["events_removed"]
            conn.execute(
                """
                INSERT INTO refresh_runs(started_at, finished_at, checked, inserted, skipped, ok, errors_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    started_at,
                    iso_now(),
                    result["checked"],
                    result["inserted"],
                    result["skipped"],
                    0 if result["errors"] else 1,
                    json.dumps(result["errors"], ensure_ascii=False),
                ),
            )
        return result
    finally:
        REFRESH_LOCK.release()


def refresh_result_is_healthy(result: dict[str, Any]) -> bool:
    checked = max(0, int(result.get("checked") or 0))
    errors = result.get("errors") or []
    if checked == 0:
        return False
    return len(errors) / checked <= MAX_REFRESH_ERROR_RATIO
