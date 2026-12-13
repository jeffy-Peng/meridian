"""SQLite connection management, schema migrations, config sync, and WeChat account registry."""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from meridian import classification, domain
from meridian.domain import (
    ATTRIBUTION_POLICY_VERSION,
    PUBLIC_SOURCE_COMPANY_ID,
    ROOT,
    SCORING_VERSION,
)
from meridian.text import (
    build_event_key,
    canonicalize_url,
    iso_now,
    item_content_hash,
    parse_compact_source_url,
    slug_text,
    stable_hash,
    title_fingerprint,
)


DB_PATH = Path(os.getenv("BIGTECH_RADAR_DB_PATH", str(ROOT / "radar.db")))


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool:
        try:
            return bool(super().__exit__(exc_type, exc_value, traceback))
        finally:
            self.close()


def connect() -> sqlite3.Connection:
    if os.getenv("MERIDIAN_DB_READ_ONLY") == "1":
        database = f"{DB_PATH.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(database, uri=True, factory=ClosingConnection)
    else:
        conn = sqlite3.connect(DB_PATH, factory=ClosingConnection)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.create_function("event_quality_ok", 9, lambda *args: classification.event_quality_ok_sql(*args))
    conn.create_function(
        "authoritative_action_ok", 6, lambda *args: classification.authoritative_action_ok_sql(*args)
    )
    return conn


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def add_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in existing:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    with connect() as conn:
        if os.getenv("MERIDIAN_DB_READ_ONLY") != "1":
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = NORMAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS companies (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                aliases_json TEXT NOT NULL,
                themes_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                type TEXT NOT NULL,
                credibility INTEGER NOT NULL,
                max_items INTEGER NOT NULL DEFAULT 20,
                date_strategy TEXT NOT NULL DEFAULT 'feed',
                UNIQUE(company_id, url)
            );

            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT NOT NULL,
                company_name TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT,
                url TEXT NOT NULL UNIQUE,
                source_name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                credibility INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                score INTEGER NOT NULL,
                confidence TEXT NOT NULL,
                push_level TEXT NOT NULL,
                why_it_matters TEXT NOT NULL,
                published_at TEXT NOT NULL,
                discovered_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS refresh_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL,
                checked INTEGER NOT NULL,
                inserted INTEGER NOT NULL,
                skipped INTEGER NOT NULL,
                ok INTEGER NOT NULL,
                errors_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS source_checks (
                source_id INTEGER PRIMARY KEY,
                last_checked_at TEXT,
                last_success_at TEXT,
                etag TEXT,
                last_modified TEXT,
                page_hash TEXT,
                last_seen_url TEXT,
                last_seen_published_at TEXT,
                last_status TEXT NOT NULL DEFAULT 'never',
                consecutive_errors INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(source_id) REFERENCES sources(id)
            );

            CREATE TABLE IF NOT EXISTS wechat_accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_key TEXT NOT NULL UNIQUE,
                account_name TEXT NOT NULL,
                wechat_id TEXT NOT NULL DEFAULT '',
                owner_company_id TEXT NOT NULL,
                role TEXT NOT NULL,
                verified INTEGER NOT NULL DEFAULT 0,
                tier TEXT NOT NULL DEFAULT 'C',
                category TEXT NOT NULL DEFAULT 'wechat_account',
                credibility INTEGER NOT NULL DEFAULT 70,
                enabled INTEGER NOT NULL DEFAULT 1,
                topics_json TEXT NOT NULL DEFAULT '[]',
                source_id INTEGER UNIQUE,
                source_url TEXT NOT NULL,
                collection_policy TEXT NOT NULL DEFAULT 'auto',
                updated_at TEXT NOT NULL,
                FOREIGN KEY(owner_company_id) REFERENCES companies(id),
                FOREIGN KEY(source_id) REFERENCES sources(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS system_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS raw_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER NOT NULL,
                company_id TEXT NOT NULL,
                company_name TEXT NOT NULL,
                title TEXT NOT NULL,
                summary TEXT,
                url TEXT NOT NULL,
                canonical_url TEXT NOT NULL UNIQUE,
                source_name TEXT NOT NULL,
                source_type TEXT NOT NULL,
                source_tier TEXT NOT NULL,
                source_category TEXT NOT NULL,
                credibility INTEGER NOT NULL,
                published_at TEXT NOT NULL,
                discovered_at TEXT NOT NULL,
                title_fingerprint TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                event_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'new',
                event_id INTEGER,
                FOREIGN KEY(source_id) REFERENCES sources(id),
                FOREIGN KEY(event_id) REFERENCES events(id)
            );

            CREATE TABLE IF NOT EXISTS event_sources (
                event_id INTEGER NOT NULL,
                raw_item_id INTEGER NOT NULL,
                source_name TEXT NOT NULL,
                url TEXT NOT NULL,
                source_tier TEXT NOT NULL,
                published_at TEXT NOT NULL,
                PRIMARY KEY(event_id, raw_item_id),
                FOREIGN KEY(event_id) REFERENCES events(id),
                FOREIGN KEY(raw_item_id) REFERENCES raw_items(id)
            );
            """
        )
        add_column(conn, "companies", "region", "TEXT NOT NULL DEFAULT 'global'")
        add_column(conn, "companies", "sector", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "companies", "segment", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "companies", "watch_level", "TEXT NOT NULL DEFAULT 'core'")
        add_column(conn, "sources", "tier", "TEXT NOT NULL DEFAULT 'C'")
        add_column(conn, "sources", "category", "TEXT NOT NULL DEFAULT 'top_media'")
        add_column(conn, "sources", "enabled", "INTEGER NOT NULL DEFAULT 1")
        add_column(conn, "sources", "max_items", "INTEGER NOT NULL DEFAULT 20")
        add_column(conn, "sources", "date_strategy", "TEXT NOT NULL DEFAULT 'feed'")
        add_column(conn, "events", "source_tier", "TEXT NOT NULL DEFAULT 'C'")
        add_column(conn, "events", "source_category", "TEXT NOT NULL DEFAULT 'top_media'")
        add_column(conn, "events", "canonical_url", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "title_fingerprint", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "content_hash", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "event_key", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "llm_attempts", "INTEGER NOT NULL DEFAULT 0")
        add_column(conn, "events", "llm_last_error", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "llm_enriched_at", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "llm_model", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "llm_attempt_model", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "llm_required", "INTEGER NOT NULL DEFAULT 0")
        add_column(conn, "events", "content_origin", "TEXT NOT NULL DEFAULT 'source'")
        add_column(conn, "events", "published_precision", "TEXT NOT NULL DEFAULT 'datetime'")
        add_column(conn, "events", "scoring_version", "INTEGER NOT NULL DEFAULT 1")
        add_column(conn, "events", "evidence_score", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "importance_reason", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "evidence_reason", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "assessment_model", "TEXT NOT NULL DEFAULT ''")
        add_column(conn, "events", "assessment_version", "INTEGER NOT NULL DEFAULT 0")
        add_column(conn, "events", "claim_type", "TEXT NOT NULL DEFAULT 'fact'")
        add_column(conn, "events", "impact_change", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "impact_scope", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "impact_commitment", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "impact_persistence", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "impact_novelty", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "evidence_directness", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "evidence_verifiability", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "evidence_reliability", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "events", "evidence_independence", "INTEGER NOT NULL DEFAULT -1")
        add_column(conn, "raw_items", "published_precision", "TEXT NOT NULL DEFAULT 'datetime'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_raw_items_source ON raw_items(source_id, published_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_raw_items_event_key ON raw_items(event_key)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_raw_items_event_id ON raw_items(event_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_event_key ON events(event_key)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_events_company_day_type ON events(company_id, published_at, event_type)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_wechat_accounts_owner ON wechat_accounts(owner_company_id, enabled)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_wechat_accounts_role ON wechat_accounts(role, enabled)")
        rows = conn.execute(
            """
            SELECT id, company_id, title, summary, url, event_type, published_at
            FROM events
            WHERE canonical_url = '' OR title_fingerprint = '' OR content_hash = '' OR event_key = ''
            """
        ).fetchall()
        for row in rows:
            canonical_url = canonicalize_url(row["url"])
            title_fp = title_fingerprint(row["title"] or "")
            content_fp = item_content_hash(row["title"] or "", row["summary"] or "")
            event_key = build_event_key(
                row["company_id"] or "",
                row["event_type"] or "general",
                row["published_at"] or iso_now(),
                row["title"] or "",
                row["summary"] or "",
            )
            conn.execute(
                """
                UPDATE events
                SET canonical_url = ?, title_fingerprint = ?, content_hash = ?, event_key = ?
                WHERE id = ?
                """,
                (canonical_url, title_fp, content_fp, event_key, row["id"]),
            )
        conn.execute(
            "UPDATE events SET content_origin = 'llm' WHERE COALESCE(llm_enriched_at, '') <> ''"
        )
        conn.execute(
            "UPDATE events SET published_precision = 'date' "
            "WHERE published_precision = 'datetime' AND published_at LIKE '%T00:00:00Z'"
        )
        conn.execute(
            """
            UPDATE raw_items
            SET event_id = NULL,
                status = CASE WHEN status = 'linked' THEN 'orphaned_event' ELSE status END
            WHERE event_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM events e WHERE e.id = raw_items.event_id)
            """
        )
        scoring_rows = conn.execute(
            """
            SELECT e.id, e.company_id, e.title, e.summary, e.published_at, e.credibility,
                   e.source_type, e.source_tier, e.source_category,
                   GROUP_CONCAT(COALESCE(r.title, '') || ' ' || COALESCE(r.summary, ''), ' ') AS raw_evidence
            FROM events e
            LEFT JOIN raw_items r ON r.event_id = e.id
            WHERE COALESCE(e.scoring_version, 1) < ?
            GROUP BY e.id, e.title, e.summary, e.credibility, e.source_type, e.source_tier, e.source_category
            """,
            (SCORING_VERSION,),
        ).fetchall()
        for row in scoring_rows:
            score_item = dict(row)
            if row["raw_evidence"]:
                score_item["title"] = row["raw_evidence"]
                score_item["summary"] = ""
            score, event_type, confidence, push_level, why = classification.score_event(score_item)
            event_key = build_event_key(
                row["company_id"], event_type, row["published_at"], row["title"], row["summary"] or ""
            )
            conn.execute(
                """
                UPDATE events
                SET score = ?, event_type = ?, confidence = ?, push_level = ?,
                    why_it_matters = ?, scoring_version = ?, event_key = ?
                WHERE id = ?
                """,
                (score, event_type, confidence, push_level, why, SCORING_VERSION, event_key, row["id"]),
            )


def upsert_source_check(
    conn: sqlite3.Connection,
    source_id: int,
    *,
    last_status: str,
    last_success_at: str | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
    page_hash: str | None = None,
    last_seen_url: str | None = None,
    last_seen_published_at: str | None = None,
    consecutive_errors: int = 0,
    increment_errors: bool = False,
) -> None:
    """Canonical upsert for source_checks used across all refresh code paths."""
    now = iso_now()
    if increment_errors:
        conn.execute(
            """
            INSERT INTO source_checks(
                source_id, last_checked_at, last_status, consecutive_errors, updated_at
            )
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(source_id) DO UPDATE SET
                last_checked_at=excluded.last_checked_at,
                last_status=excluded.last_status,
                consecutive_errors=source_checks.consecutive_errors + 1,
                updated_at=excluded.updated_at
            """,
            (source_id, now, last_status, now),
        )
        return
    conn.execute(
        """
        INSERT INTO source_checks(
            source_id, last_checked_at, last_success_at, etag, last_modified,
            page_hash, last_seen_url, last_seen_published_at, last_status,
            consecutive_errors, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id) DO UPDATE SET
            last_checked_at=excluded.last_checked_at,
            last_success_at=COALESCE(excluded.last_success_at, source_checks.last_success_at),
            etag=COALESCE(excluded.etag, source_checks.etag),
            last_modified=COALESCE(excluded.last_modified, source_checks.last_modified),
            page_hash=COALESCE(excluded.page_hash, source_checks.page_hash),
            last_seen_url=COALESCE(excluded.last_seen_url, source_checks.last_seen_url),
            last_seen_published_at=COALESCE(excluded.last_seen_published_at, source_checks.last_seen_published_at),
            last_status=excluded.last_status,
            consecutive_errors=excluded.consecutive_errors,
            updated_at=excluded.updated_at
        """,
        (
            source_id,
            now,
            last_success_at,
            etag,
            last_modified,
            page_hash,
            last_seen_url,
            last_seen_published_at,
            last_status,
            consecutive_errors,
            now,
        ),
    )


def _upsert_company(
    conn: sqlite3.Connection,
    company_id: str,
    name: str,
    aliases: list[str],
    themes: list[str],
    region: str,
    sector: str,
    segment: str,
    watch_level: str,
) -> None:
    conn.execute(
        """
        INSERT INTO companies(id, name, aliases_json, themes_json, region, sector, segment, watch_level)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name=excluded.name,
            aliases_json=excluded.aliases_json,
            themes_json=excluded.themes_json,
            region=excluded.region,
            sector=excluded.sector,
            segment=excluded.segment,
            watch_level=excluded.watch_level
        """,
        (
            company_id,
            name,
            json.dumps(aliases, ensure_ascii=False),
            json.dumps(themes, ensure_ascii=False),
            region,
            sector,
            segment,
            watch_level,
        ),
    )


def _upsert_source(
    conn: sqlite3.Connection,
    company_id: str,
    source: dict[str, Any],
    *,
    default_credibility: int,
    default_max_items: int,
) -> None:
    conn.execute(
        """
        INSERT INTO sources(company_id, name, url, type, credibility, tier, category, enabled, max_items, date_strategy)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(company_id, url) DO UPDATE SET
            name=excluded.name,
            type=excluded.type,
            credibility=excluded.credibility,
            tier=excluded.tier,
            category=excluded.category,
            enabled=excluded.enabled,
            max_items=excluded.max_items,
            date_strategy=excluded.date_strategy
        """,
        (
            company_id,
            source["name"],
            source["url"],
            source["type"],
            int(source.get("credibility", default_credibility)),
            source.get("tier", "C"),
            source.get("category", "top_media"),
            1 if source.get("enabled", True) else 0,
            int(source.get("max_items", default_max_items)),
            source.get("date_strategy", "feed"),
        ),
    )


def configured_wechat_accounts(config: dict[str, Any]) -> list[dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    source_groups = [
        (company["id"], company.get("themes", []), company.get("sources", []))
        for company in config.get("companies", [])
    ]
    source_groups.append((PUBLIC_SOURCE_COMPANY_ID, ["public_sources"], config.get("public_sources", [])))
    for owner_company_id, topics, sources in source_groups:
        for source in sources:
            if source.get("type") not in {"wechat_account_feed", "public_wechat_account_feed"}:
                continue
            source_url = str(source.get("url") or "")
            source_info = parse_compact_source_url(source_url)
            account_name = str(source_info.get("account") or "").strip()
            if not account_name:
                continue
            role = str(source_info.get("role") or "public_media").strip()
            account_key = f"{owner_company_id}:{slug_text(account_name)}:{slug_text(role)}"
            entry = {
                "account_key": account_key,
                "account_name": account_name,
                "wechat_id": str(source_info.get("wechat_id") or source_info.get("alias") or ""),
                "owner_company_id": owner_company_id,
                "role": role,
                "verified": 1 if str(source_info.get("verified") or "0").lower() in {"1", "true", "yes"} else 0,
                "tier": str(source.get("tier") or "C"),
                "category": str(source.get("category") or "wechat_account"),
                "credibility": int(source.get("credibility", 70)),
                "enabled": 1 if source.get("enabled", True) else 0,
                "topics_json": json.dumps(topics, ensure_ascii=False),
                "source_url": source_url,
                "collection_policy": str(source_info.get("collection_policy") or "auto"),
            }
            previous = entries.get(account_key)
            if previous:
                entry["enabled"] = max(int(previous["enabled"]), int(entry["enabled"]))
                entry["credibility"] = max(int(previous["credibility"]), int(entry["credibility"]))
            entries[account_key] = entry
    return list(entries.values())


def sync_wechat_account_registry(conn: sqlite3.Connection, config: dict[str, Any]) -> None:
    entries = configured_wechat_accounts(config)
    configured_keys: set[str] = set()
    for entry in entries:
        source = conn.execute(
            "SELECT id FROM sources WHERE company_id = ? AND url = ?",
            (entry["owner_company_id"], entry["source_url"]),
        ).fetchone()
        source_id = int(source["id"]) if source else None
        configured_keys.add(str(entry["account_key"]))
        conn.execute(
            """
            INSERT INTO wechat_accounts(
                account_key, account_name, wechat_id, owner_company_id, role,
                verified, tier, category, credibility, enabled, topics_json,
                source_id, source_url, collection_policy, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(account_key) DO UPDATE SET
                account_name=excluded.account_name,
                wechat_id=excluded.wechat_id,
                owner_company_id=excluded.owner_company_id,
                role=excluded.role,
                verified=excluded.verified,
                tier=excluded.tier,
                category=excluded.category,
                credibility=excluded.credibility,
                enabled=excluded.enabled,
                topics_json=excluded.topics_json,
                source_id=excluded.source_id,
                source_url=excluded.source_url,
                collection_policy=excluded.collection_policy,
                updated_at=excluded.updated_at
            """,
            (
                entry["account_key"], entry["account_name"], entry["wechat_id"],
                entry["owner_company_id"], entry["role"], entry["verified"],
                entry["tier"], entry["category"], entry["credibility"],
                entry["enabled"], entry["topics_json"], source_id,
                entry["source_url"], entry["collection_policy"], iso_now(),
            ),
        )
    if configured_keys:
        placeholders = ",".join("?" for _ in configured_keys)
        conn.execute(
            f"DELETE FROM wechat_accounts WHERE account_key NOT IN ({placeholders})",
            sorted(configured_keys),
        )
    else:
        conn.execute("DELETE FROM wechat_accounts")


def remove_unconfigured_companies(conn: sqlite3.Connection, configured_company_ids: set[str]) -> None:
    stale_ids = [
        row["id"]
        for row in conn.execute("SELECT id FROM companies").fetchall()
        if row["id"] not in configured_company_ids
    ]
    if not stale_ids:
        return

    stale_placeholders = ",".join("?" for _ in stale_ids)
    source_ids = [
        row["id"]
        for row in conn.execute(
            f"SELECT id FROM sources WHERE company_id IN ({stale_placeholders})",
            stale_ids,
        ).fetchall()
    ]
    event_ids = [
        row["id"]
        for row in conn.execute(
            f"SELECT id FROM events WHERE company_id IN ({stale_placeholders})",
            stale_ids,
        ).fetchall()
    ]

    raw_where = f"company_id IN ({stale_placeholders})"
    raw_params: list[Any] = list(stale_ids)
    if source_ids:
        source_placeholders = ",".join("?" for _ in source_ids)
        raw_where += f" OR source_id IN ({source_placeholders})"
        raw_params.extend(source_ids)
    raw_ids = [
        row["id"]
        for row in conn.execute(f"SELECT id FROM raw_items WHERE {raw_where}", raw_params).fetchall()
    ]

    if event_ids or raw_ids:
        clauses: list[str] = []
        params: list[Any] = []
        if event_ids:
            placeholders = ",".join("?" for _ in event_ids)
            clauses.append(f"event_id IN ({placeholders})")
            params.extend(event_ids)
        if raw_ids:
            placeholders = ",".join("?" for _ in raw_ids)
            clauses.append(f"raw_item_id IN ({placeholders})")
            params.extend(raw_ids)
        conn.execute(f"DELETE FROM event_sources WHERE {' OR '.join(clauses)}", params)
    if event_ids:
        placeholders = ",".join("?" for _ in event_ids)
        conn.execute(
            f"UPDATE raw_items SET event_id = NULL, status = 'orphaned_company' WHERE event_id IN ({placeholders})",
            event_ids,
        )
    if raw_ids:
        placeholders = ",".join("?" for _ in raw_ids)
        conn.execute(f"DELETE FROM raw_items WHERE id IN ({placeholders})", raw_ids)
    if event_ids:
        placeholders = ",".join("?" for _ in event_ids)
        conn.execute(f"DELETE FROM events WHERE id IN ({placeholders})", event_ids)
    if source_ids:
        placeholders = ",".join("?" for _ in source_ids)
        conn.execute(f"DELETE FROM source_checks WHERE source_id IN ({placeholders})", source_ids)
        conn.execute(f"DELETE FROM sources WHERE id IN ({placeholders})", source_ids)
    conn.execute(f"DELETE FROM companies WHERE id IN ({stale_placeholders})", stale_ids)


def sync_config() -> None:
    config = domain.load_config()
    configured_sources: set[tuple[str, str]] = set()
    configured_company_ids = {company["id"] for company in config["companies"]}
    if config.get("public_sources"):
        configured_company_ids.add(PUBLIC_SOURCE_COMPANY_ID)
    with connect() as conn:
        public_sources = config.get("public_sources", [])
        if public_sources:
            _upsert_company(
                conn,
                PUBLIC_SOURCE_COMPANY_ID,
                "公共平台",
                [],
                ["public_sources"],
                "public",
                "公共平台",
                "public_sources",
                "support",
            )
        for company in config["companies"]:
            _upsert_company(
                conn,
                company["id"],
                company["name"],
                company.get("aliases", []),
                company.get("themes", []),
                company.get("region", "global"),
                company.get("sector", ""),
                company.get("segment", ""),
                company.get("watch_level", "core"),
            )
            for source in company.get("sources", []):
                previous_url = str(source.get("replaces_url") or "").strip()
                if previous_url and previous_url != source["url"]:
                    conn.execute(
                        """
                        UPDATE sources
                        SET url = ?
                        WHERE company_id = ? AND url = ?
                          AND NOT EXISTS (
                              SELECT 1 FROM sources current
                              WHERE current.company_id = ? AND current.url = ?
                          )
                        """,
                        (source["url"], company["id"], previous_url, company["id"], source["url"]),
                    )
                configured_sources.add((company["id"], source["url"]))
                _upsert_source(conn, company["id"], source, default_credibility=70, default_max_items=20)
        for source in public_sources:
            configured_sources.add((PUBLIC_SOURCE_COMPANY_ID, source["url"]))
            _upsert_source(conn, PUBLIC_SOURCE_COMPANY_ID, source, default_credibility=76, default_max_items=8)
        sync_wechat_account_registry(conn, config)
        remove_unconfigured_companies(conn, configured_company_ids)
        rows = conn.execute("SELECT id, company_id, url FROM sources").fetchall()
        for row in rows:
            key = (row["company_id"], row["url"])
            if key in configured_sources:
                continue
            raw_count = conn.execute("SELECT COUNT(*) AS n FROM raw_items WHERE source_id = ?", (row["id"],)).fetchone()["n"]
            if raw_count:
                conn.execute("UPDATE sources SET enabled = 0 WHERE id = ?", (row["id"],))
                continue
            conn.execute("DELETE FROM source_checks WHERE source_id = ?", (row["id"],))
            conn.execute("DELETE FROM sources WHERE id = ?", (row["id"],))
        stale_events = conn.execute(
            """
            WITH event_source_status AS (
                SELECT es.event_id,
                       SUM(CASE WHEN s.enabled = 1 THEN 1 ELSE 0 END) AS enabled_sources,
                       COUNT(*) AS total_sources
                FROM event_sources es
                JOIN raw_items r ON r.id = es.raw_item_id
                JOIN sources s ON s.id = r.source_id
                GROUP BY es.event_id
            )
            SELECT event_id
            FROM event_source_status
            WHERE total_sources > 0 AND enabled_sources = 0
            """
        ).fetchall()
        if stale_events:
            stale_ids = [row["event_id"] for row in stale_events]
            placeholders = ",".join("?" for _ in stale_ids)
            conn.execute(
                f"UPDATE raw_items SET status = 'stale_source', event_id = NULL WHERE event_id IN ({placeholders})",
                stale_ids,
            )
            conn.execute(f"DELETE FROM event_sources WHERE event_id IN ({placeholders})", stale_ids)
            conn.execute(f"DELETE FROM events WHERE id IN ({placeholders})", stale_ids)
        alias_policy_hash = stable_hash(json.dumps(
            {
                "version": ATTRIBUTION_POLICY_VERSION,
                "companies": [
                    {"id": company["id"], "name": company["name"], "aliases": company.get("aliases", [])}
                    for company in config["companies"]
                ],
            },
            ensure_ascii=False,
            sort_keys=True,
        ))
        previous_policy = conn.execute(
            "SELECT value FROM system_meta WHERE key = 'alias_policy_hash'"
        ).fetchone()
        if previous_policy is None or previous_policy["value"] != alias_policy_hash:
            classification.repair_media_event_attribution(conn)
            classification.prune_misattributed_media_events(conn)
            conn.execute(
                """
                INSERT INTO system_meta(key, value, updated_at)
                VALUES ('alias_policy_hash', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (alias_policy_hash, iso_now()),
            )
