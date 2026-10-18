"""Read-only import of raw materials; legacy scores/classifications are never inputs."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from urllib.parse import urlparse

from .policy import POLICY_VERSION
from .store import digest, dump, timestamp

NEWSROOMS = {"reuters.com", "bloomberg.com", "ft.com", "wsj.com", "jiemian.com", "caixin.com", "theinformation.com",
             "thepaper.cn", "ifeng.com"}
SPECIALISTS = {"36kr.com", "techcrunch.com", "theverge.com", "huxiu.com"}


def hostname(url):
    parsed = urlparse(url)
    return (parsed.hostname or "").lower() if parsed.scheme in {"https", "http"} and not parsed.username and not parsed.password else ""


def within(host, domain):
    return bool(host and domain and (host == domain or host.endswith("." + domain)))


def source_profile(row):
    host, configured_host = hostname(row["url"]), hostname(row["configured_source_url"])
    source_type = row["configured_source_type"]
    role, publisher = "unknown", host or "unknown"
    if host == "news.google.com":
        role = "aggregator"
    # Feed metadata called 'regulatory' does not make a news aggregator a regulator.
    if source_type in {"official_rss", "sec_filings", "filing_rss"} and within(host, configured_host):
        role, publisher = "company_official", "company:" + row["company_id"]
    else:
        for domains, kind in ((NEWSROOMS, "newsroom"), (SPECIALISTS, "specialist")):
            matched = next((domain for domain in sorted(domains) if within(host, domain)), None)
            if matched:
                role, publisher = kind, matched
                break
    aliases = json.loads(row.get("company_aliases_json") or "[]")
    names = sorted({row.get("company_name", ""), *aliases} - {""})
    return {"role": role, "publisher_id": publisher, "company_id": row["company_id"] if role == "company_official" else None,
            "subject_names": names if role == "company_official" else [],
            "source_name": row["source_name"], "configured_source_id": row["source_id"], "registry_version": POLICY_VERSION}


def import_raw(store, legacy_path, *, limit=20, event_id=None, fetch_text=None):
    path = Path(legacy_path).resolve()
    if path == store.path:
        raise ValueError("source_and_shadow_database_must_differ")
    if not path.is_file():
        raise ValueError("legacy_database_missing")
    uri = path.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        with store.transaction():
            for company in conn.execute("SELECT * FROM companies"):
                item = dict(company)
                names = sorted({item.get("name", ""), *json.loads(item["aliases_json"])} - {""})
                store.conn.execute("INSERT INTO company_identities(id,names_json) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET names_json=excluded.names_json", (item["id"], dump(names)))
        sql = """SELECT r.*,s.url AS configured_source_url,s.type AS configured_source_type,c.aliases_json AS company_aliases_json
                 FROM raw_items r JOIN sources s ON s.id=r.source_id JOIN companies c ON c.id=r.company_id
                 WHERE r.url NOT LIKE 'demo://%'"""
        params = []
        if event_id is not None:
            sql += " AND r.event_id=?"
            params.append(event_id)
        # Scan through imported rows rather than repeatedly stopping at the newest LIMIT.
        rows = conn.execute(sql + " ORDER BY r.published_at DESC,r.id DESC", params)
        count = 0
        for raw in rows:
            row = dict(raw)
            key = digest([str(path), row["id"], row["title"], row["summary"], row["canonical_url"]])
            if store.one("SELECT id FROM observations WHERE import_key=?", (key,)):
                continue
            body = "\n".join(x for x in (row["title"], row["summary"]) if x)
            # Existing public-text fetcher enforces URL/redirect/IP boundaries. Optional, never required for ingestion.
            if fetch_text:
                article = fetch_text(row["url"])
                if article:
                    body += "\n" + article[:14000]
            with store.transaction():
                obs_id = store.record(
                    "observations", import_key=key, company_id=row["company_id"], text=body,
                    url=row["canonical_url"], published_at=timestamp(row["published_at"]),
                    # Public availability, not local discovery: an old disclosure may be backfilled later.
                    # created_at separately records when this pipeline actually captured the material.
                    available_at=timestamp(row["published_at"]), source_json=dump(source_profile(row)),
                    legacy_event_id=row["event_id"], content_hash=digest(body),
                )
                store.enqueue("extract", obs_id, key)
            count += 1
            if count >= limit:
                break
        return {"imported": count, "source_access": "read_only", "shadow_database": str(store.path)}
    finally:
        conn.close()
