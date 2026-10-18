"""Append-only article enrichment for short source observations."""
from __future__ import annotations

import json
from urllib.parse import urlparse

from .legacy import NEWSROOMS, SPECIALISTS, hostname, within
from .store import digest, dump

MAX_ARTICLE_CHARS = 14_000
MIN_ARTICLE_CHARS = 300
MAX_FAILED_ATTEMPTS = 3


def article_source_profile(observation, resolved_url):
    base = json.loads(observation["source_json"])
    host = (urlparse(resolved_url).hostname or "").lower()
    role, publisher = "unknown", host or "unknown"
    for domains, kind in ((NEWSROOMS, "newsroom"), (SPECIALISTS, "specialist")):
        matched = next((domain for domain in sorted(domains) if within(host, domain)), None)
        if matched:
            role, publisher = kind, matched
            break
    if base.get("role") == "company_official" and within(host, hostname(observation["url"])):
        role, publisher = "company_official", base["publisher_id"]
    return {
        **base,
        "role": role,
        "publisher_id": publisher,
        "company_id": observation["company_id"] if role == "company_official" else None,
        "subject_names": base.get("subject_names", []) if role == "company_official" else [],
        "source_name": publisher,
        "content_origin": "article_body",
        "enriches_observation_id": observation["id"],
        "aggregator_url": observation["url"],
        "resolved_url": resolved_url,
        "fetch_status": "success",
    }


def enrich_articles(store, fetcher, *, limit=20):
    rows = store.all("""SELECT o.*,
        (SELECT COUNT(*) FROM article_fetch_attempts a WHERE a.observation_id=o.id AND a.status='failed') AS failed_attempts
        FROM observations o
        WHERE COALESCE(json_extract(o.source_json,'$.content_origin'),'') != 'article_body'
          AND NOT EXISTS (SELECT 1 FROM article_fetch_attempts a WHERE a.observation_id=o.id AND a.status='success')
        ORDER BY o.id LIMIT ?""", (max(1, limit),))
    result = {"checked": 0, "enriched": 0, "failed": 0, "skipped": 0, "items": []}
    for observation in rows:
        if int(observation["failed_attempts"] or 0) >= MAX_FAILED_ATTEMPTS:
            result["skipped"] += 1
            continue
        result["checked"] += 1
        try:
            snapshot = fetcher(observation["url"])
        except Exception:
            snapshot = {"status": "failed", "resolved_url": observation["url"], "text": "", "error_code": "fetcher_error"}
        if isinstance(snapshot, str):
            snapshot = {"status": "success" if snapshot else "failed", "resolved_url": observation["url"],
                        "text": snapshot, "error_code": None if snapshot else "empty_article"}
        text = str(snapshot.get("text") or "").strip()[:MAX_ARTICLE_CHARS]
        resolved_url = str(snapshot.get("resolved_url") or observation["url"])
        error = str(snapshot.get("error_code") or "article_fetch_failed")[:100]
        if snapshot.get("status") != "success" or len(text) < MIN_ARTICLE_CHARS or urlparse(resolved_url).hostname == "news.google.com":
            if snapshot.get("status") == "success" and len(text) < MIN_ARTICLE_CHARS:
                error = "article_text_too_short"
            elif snapshot.get("status") == "success":
                error = "aggregator_not_resolved"
            with store.transaction():
                store.record("article_fetch_attempts", observation_id=observation["id"], requested_url=observation["url"],
                             resolved_url=resolved_url, status="failed", error_code=error,
                             article_observation_id=None, body_hash=None, body_length=len(text))
            result["failed"] += 1
            result["items"].append({"observation_id": observation["id"], "status": "failed", "error_code": error})
            continue
        article_hash = digest(text)
        key = digest(["article_body", observation["id"], resolved_url, article_hash])
        with store.transaction():
            existing = store.one("SELECT id FROM observations WHERE import_key=?", (key,))
            article_id = existing["id"] if existing else store.record(
                "observations", import_key=key, company_id=observation["company_id"], text=text,
                url=resolved_url, published_at=observation["published_at"], available_at=observation["available_at"],
                source_json=dump(article_source_profile(observation, resolved_url)),
                legacy_event_id=observation["legacy_event_id"], content_hash=article_hash,
            )
            store.record("article_fetch_attempts", observation_id=observation["id"], requested_url=observation["url"],
                         resolved_url=resolved_url, status="success", error_code=None,
                         article_observation_id=article_id, body_hash=article_hash, body_length=len(text))
            store.enqueue("extract", article_id, key)
        result["enriched"] += 1
        result["items"].append({"observation_id": observation["id"], "article_observation_id": article_id,
                                "status": "success", "resolved_url": resolved_url, "body_length": len(text)})
    return result
