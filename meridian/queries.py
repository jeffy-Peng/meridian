"""Read-only API queries, unified event query parsing, visibility/refresh health, and decision read-switch."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from meridian import classification, db, domain, presentation, wechat
from meridian.domain import (
    AUTHORITATIVE_ACTION_TERMS,
    COMPANY_PRIORITY_RANK,
    DATA_DIR,
    DECISION_CATEGORY_TO_EVENT_TYPE,
    DECISION_DB_PATH_ENV,
    DECISION_READ_SOURCE_ENV,
    DISPLAY_EVENT_LABELS,
    EVENT_STREAM_MODES,
    EVENT_TYPE_GROUPS,
    EVENT_TYPE_LABELS,
    EVENT_TYPE_META,
    OFFICIAL_WECHAT_ROLES,
    PRESENTATION_LLM_MODEL,
    PUBLIC_SOURCE_COMPANY_ID,
    REGION_LABELS,
    SUPPORTED_AI_ASSESSMENT_VERSIONS,
    WECHAT_SIGNAL_TYPES,
)
from meridian.text import (
    beijing_today,
    compact_text,
    contains_any,
    data_freshness,
    escape_like_term,
    iso_now,
    local_event_day,
    parse_compact_source_url,
    query_int,
)


SERVER_STATUS: dict[str, Any] = {
    "auto_refresh_enabled": False,
    "refresh_interval_minutes": 0,
    "started_at": None,
}


@dataclass(frozen=True)
class EventQuery:
    mode: str
    normalized_mode: str
    min_score: int
    companies: list[str]
    region: str
    segment: str
    event_type: str
    event_group: str
    event_tag: str
    source_tier: str
    push_level: str
    keyword: str
    sort: str
    day: str
    date_value: str
    include_demo: bool
    page: int
    page_size: int

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


def parse_event_query(query: dict[str, list[str]]) -> EventQuery:
    """Single canonical query parser shared by legacy and publication-decision read paths."""
    mode = (query.get("mode", ["selected"])[0] or "selected")[:20]
    normalized_mode = mode if mode in EVENT_STREAM_MODES else "selected"
    min_score = query_int(query, "min_score", 0 if normalized_mode == "all" else 50, 0, 100)
    companies: list[str] = []
    for raw_value in query.get("company", []):
        for candidate in str(raw_value)[:2000].split(","):
            company_id = candidate.strip()
            if (
                company_id
                and company_id not in companies
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", company_id)
            ):
                companies.append(company_id)
            if len(companies) >= 50:
                break
        if len(companies) >= 50:
            break
    date_value = query.get("date", [""])[0].strip()[:10]
    if date_value and not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", date_value):
        date_value = ""
    return EventQuery(
        mode=mode,
        normalized_mode=normalized_mode,
        min_score=min_score,
        companies=companies,
        region=query.get("region", [""])[0][:20],
        segment=query.get("segment", [""])[0][:40],
        event_type=query.get("event_type", [""])[0][:40],
        event_group=query.get("event_group", [""])[0][:40],
        event_tag=query.get("tag", [""])[0][:80],
        source_tier=query.get("source_tier", [""])[0][:8],
        push_level=query.get("push_level", [""])[0][:40],
        keyword=query.get("q", [""])[0].strip()[:120],
        sort=query.get("sort", ["time"])[0][:12],
        day=query.get("day", [""])[0][:12],
        date_value=date_value,
        include_demo=query.get("include_demo", ["0"])[0] in {"1", "true", "yes"},
        page=query_int(query, "page", 1, 1, 1_000),
        page_size=query_int(query, "page_size", 10, 5, 50),
    )


def count_events(conn: sqlite3.Connection, mode: str, min_score: int | None = None, day: str = "") -> int:
    effective_min_score = (0 if mode == "all" else 50) if min_score is None else min_score
    where_sql, params, _ = classification.event_mode_filter(mode, effective_min_score)
    where = [where_sql, "e.url NOT LIKE 'demo://%'"]
    if day:
        where.append("date(datetime(e.published_at, '+8 hours')) = ?")
        params.append(day)
    sql = f"""
        SELECT COUNT(DISTINCT COALESCE(NULLIF(e.event_key, ''), 'legacy-' || e.id)) AS n
        FROM events e
        WHERE {" AND ".join(where)}
    """
    return conn.execute(sql, params).fetchone()["n"]


def visibility_health(conn: sqlite3.Connection, window_days: int = 14) -> dict[str, Any]:
    recent_sql = f"datetime(e.published_at) >= datetime('now', '-{int(window_days)} days')"

    def recent_count(mode: str) -> int:
        where_sql, params, _ = classification.event_mode_filter(mode, 0 if mode == "all" else 50)
        return int(conn.execute(
            f"""
            SELECT COUNT(DISTINCT COALESCE(NULLIF(e.event_key, ''), 'legacy-' || e.id)) AS n
            FROM events e
            WHERE {where_sql} AND {recent_sql} AND e.url NOT LIKE 'demo://%'
            """,
            params,
        ).fetchone()["n"] or 0)

    authoritative = conn.execute(
        f"""
        SELECT title, summary, source_name, source_type, source_tier, source_category,
               event_type, score, url
        FROM events e
        WHERE {recent_sql}
          AND e.url NOT LIKE 'demo://%'
          AND e.source_tier = 'A'
          AND e.source_type IN ('official_rss', 'official_html', 'sec_filings', 'hkex_announcements')
          AND e.score >= 68
        """
    ).fetchall()
    authoritative_quality_review = 0
    guaranteed_action_violations = 0
    for row in authoritative:
        item = dict(row)
        if classification.event_quality_ok_sql(**item):
            continue
        authoritative_quality_review += 1
        evidence_text = " ".join(str(item.get(key) or "") for key in ("title", "summary", "source_name", "url"))
        if int(item.get("score") or 0) >= 72 or contains_any(evidence_text, AUTHORITATIVE_ACTION_TERMS):
            guaranteed_action_violations += 1

    all_events = recent_count("all")
    selected_events = recent_count("selected")
    company_scope = "substr(c.id, 1, 2) <> '__'"
    monitored_companies = int(conn.execute(
        f"SELECT COUNT(*) AS n FROM companies c WHERE {company_scope}"
    ).fetchone()["n"] or 0)
    companies_without_active_sources = int(conn.execute(
        f"""
        SELECT COUNT(*) AS n
        FROM companies c
        WHERE {company_scope}
          AND NOT EXISTS (
            SELECT 1 FROM sources s
            WHERE s.company_id = c.id AND s.enabled = 1
        )
        """
    ).fetchone()["n"] or 0)
    companies_with_all_sources_failing = int(conn.execute(
        f"""
        SELECT COUNT(*) AS n
        FROM companies c
        WHERE {company_scope}
          AND EXISTS (
            SELECT 1 FROM sources s
            WHERE s.company_id = c.id AND s.enabled = 1
        )
          AND NOT EXISTS (
            SELECT 1
            FROM sources s
            LEFT JOIN source_checks sc ON sc.source_id = s.id
            WHERE s.company_id = c.id
              AND s.enabled = 1
              AND COALESCE(sc.consecutive_errors, 0) < 3
        )
        """
    ).fetchone()["n"] or 0)
    health_status = (
        "ok"
        if guaranteed_action_violations == 0
        and companies_without_active_sources == 0
        and companies_with_all_sources_failing == 0
        else "critical"
    )
    return {
        "window_days": int(window_days),
        "all_events": all_events,
        "selected_events": selected_events,
        "non_selected_events": max(0, all_events - selected_events),
        "authoritative_events": len(authoritative),
        "authoritative_quality_review_events": authoritative_quality_review,
        "guaranteed_action_visibility_violations": guaranteed_action_violations,
        "monitored_companies": monitored_companies,
        "companies_without_active_sources": companies_without_active_sources,
        "companies_with_all_sources_failing": companies_with_all_sources_failing,
        "status": health_status,
    }


def deployment_refresh_status() -> tuple[dict[str, Any], str]:
    status = dict(SERVER_STATUS)
    if os.getenv("MERIDIAN_CLOUD_MODE") != "1":
        return status, "本地仅用于开发和测试；生产抓取、整理与备份由腾讯云调度器运行。"
    try:
        interval_seconds = max(60, int(os.getenv("MERIDIAN_REFRESH_INTERVAL_SECONDS", "3600")))
    except ValueError:
        interval_seconds = 3600
    interval_minutes = max(1, interval_seconds // 60)
    status["auto_refresh_enabled"] = True
    status["refresh_interval_minutes"] = interval_minutes
    dependency = f"生产站由云端调度器每 {interval_minutes} 分钟自动抓取和整理；数据、运行状态与备份均保存在服务器持久目录中。"
    return status, dependency


def refresh_status() -> dict[str, Any]:
    with db.connect() as conn:
        last = conn.execute("SELECT * FROM refresh_runs ORDER BY id DESC LIMIT 1").fetchone()
        visible_source_filter = (
            "url NOT LIKE '%3F%' "
            "AND NOT (type = 'wechat_search' OR (type = 'wechat_account_feed' AND tier <> 'A'))"
        )
        active_sources = conn.execute(
            f"SELECT COUNT(*) AS n FROM sources WHERE enabled = 1 AND {visible_source_filter}"
        ).fetchone()["n"]
        total_sources = conn.execute(f"SELECT COUNT(*) AS n FROM sources WHERE {visible_source_filter}").fetchone()["n"]
        wechat_row = conn.execute(
            """
            SELECT
                COUNT(*) AS account_sources,
                SUM(CASE WHEN wa.enabled = 1 THEN 1 ELSE 0 END) AS enabled_account_sources,
                SUM(CASE WHEN wa.role IN ('company_official', 'product_official', 'developer', 'recruiting') THEN 1 ELSE 0 END) AS official_accounts,
                SUM(CASE WHEN wa.role NOT IN ('company_official', 'product_official', 'developer', 'recruiting') THEN 1 ELSE 0 END) AS public_accounts,
                SUM(CASE WHEN sc.last_status = 'missing_ingestion' THEN 1 ELSE 0 END) AS missing_ingestion_sources,
                SUM(CASE WHEN wa.enabled = 1 AND COALESCE(sc.last_status, 'never') NOT IN ('ok', 'same_hash', 'no_recent_articles') THEN 1 ELSE 0 END) AS degraded_accounts
            FROM wechat_accounts wa
            LEFT JOIN source_checks sc ON sc.source_id = wa.source_id
            """
        ).fetchone()
        wechat_status_counts = {
            str(row["status"]): int(row["n"])
            for row in conn.execute(
                """
                SELECT COALESCE(sc.last_status, 'never') AS status, COUNT(*) AS n
                FROM wechat_accounts wa
                LEFT JOIN source_checks sc ON sc.source_id = wa.source_id
                WHERE wa.enabled = 1
                GROUP BY COALESCE(sc.last_status, 'never')
                ORDER BY status
                """
            ).fetchall()
        }
        wechat_events = conn.execute(
            """
            SELECT COUNT(DISTINCT COALESCE(NULLIF(event_key, ''), 'legacy-' || id)) AS n
            FROM events
            WHERE source_type = 'wechat_account_feed' AND source_tier = 'A'
            """
        ).fetchone()["n"]
        source_health = conn.execute(
            """
            SELECT
                SUM(CASE WHEN s.enabled = 1 AND sc.last_status = 'error' THEN 1 ELSE 0 END) AS failing_sources,
                SUM(CASE WHEN s.enabled = 1 AND sc.consecutive_errors >= 3 THEN 1 ELSE 0 END) AS repeatedly_failing_sources
            FROM sources s
            LEFT JOIN source_checks sc ON sc.source_id = s.id
            """
        ).fetchone()
        visibility = visibility_health(conn)

    last_refresh = dict(last) if last else None
    if last_refresh:
        try:
            raw_errors = json.loads(last_refresh.pop("errors_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            raw_errors = []
        sanitized_errors = []
        for item in raw_errors[:20]:
            message = str(item.get("error") or "").lower()
            if "timed out" in message or "timeout" in message:
                code = "timeout"
            elif "404" in message:
                code = "not_found"
            elif "429" in message:
                code = "rate_limited"
            elif "503" in message:
                code = "upstream_unavailable"
            else:
                code = "fetch_failed"
            sanitized_errors.append({
                "source": compact_text(str(item.get("source") or "未知信源"), 120),
                "code": code,
            })
        last_refresh["errors"] = sanitized_errors
        last_refresh["status"] = "ok" if int(last_refresh.get("ok") or 0) else "partial"
    freshness = data_freshness(last_refresh.get("finished_at") if last_refresh else None)
    runtime_status, dependency = deployment_refresh_status()
    return {
        **runtime_status,
        "active_sources": active_sources,
        "total_sources": total_sources,
        "wechat_ingestion": {
            "account_sources": int(wechat_row["account_sources"] or 0),
            "enabled_account_sources": int(wechat_row["enabled_account_sources"] or 0),
            "official_accounts": int(wechat_row["official_accounts"] or 0),
            "public_accounts": int(wechat_row["public_accounts"] or 0),
            "missing_ingestion_sources": int(wechat_row["missing_ingestion_sources"] or 0),
            "degraded_accounts": int(wechat_row["degraded_accounts"] or 0),
            "status_counts": wechat_status_counts,
            "signal_events": int(wechat_events or 0),
            "werss": wechat.werss_capability_status(),
        },
        "depends_on": dependency,
        "last_refresh": last_refresh,
        "freshness": freshness,
        "source_health": {
            "failing_sources": int(source_health["failing_sources"] or 0),
            "repeatedly_failing_sources": int(source_health["repeatedly_failing_sources"] or 0),
        },
        "visibility_health": visibility,
    }


def event_type_options(config: dict[str, Any]) -> list[dict[str, str]]:
    configured = config.get("event_types") or []
    if configured:
        return [
            {
                **item,
                "short_label": DISPLAY_EVENT_LABELS.get(item.get("id", ""), item.get("label", "")),
            }
            for item in configured
        ]
    return [
        {
            "id": event_id,
            "label": label,
            "short_label": DISPLAY_EVENT_LABELS.get(event_id, label),
            "group": EVENT_TYPE_META.get(event_id, {}).get("group", "其他"),
            "description": EVENT_TYPE_META.get(event_id, {}).get("description", ""),
        }
        for event_id, label in EVENT_TYPE_LABELS.items()
    ]


def event_group_options(config: dict[str, Any]) -> list[dict[str, Any]]:
    return config.get("event_groups") or EVENT_TYPE_GROUPS


def event_group_type_ids(config: dict[str, Any], group_id: str) -> list[str]:
    for group in event_group_options(config):
        if group.get("id") == group_id:
            return [str(item) for item in group.get("event_types", []) if item]
    return []


def decision_read_requested() -> bool:
    return os.getenv(DECISION_READ_SOURCE_ENV, "legacy").strip().lower() == "decisions"


def decision_database_path() -> Path:
    return Path(os.getenv(DECISION_DB_PATH_ENV, str(DATA_DIR / "meridian-decisions.db")))


def api_overview() -> dict[str, Any]:
    config = domain.load_config()
    today = beijing_today()
    with db.connect() as conn:
        selected_where, selected_params, _ = classification.event_mode_filter("selected", 50)
        total = count_events(conn, "selected")
        all_total = count_events(conn, "all")
        wechat_placeholders = ",".join("?" for _ in WECHAT_SIGNAL_TYPES)
        alerts = conn.execute(
            f"""
            SELECT COUNT(DISTINCT COALESCE(NULLIF(event_key, ''), 'legacy-' || id)) AS n
            FROM events
            WHERE push_level = '实时预警' AND COALESCE(source_type, '') NOT IN ({wechat_placeholders}) AND url NOT LIKE 'demo://%'
              AND event_quality_ok(
                  title, summary, source_name, COALESCE(source_type, ''),
                  COALESCE(source_tier, ''), COALESCE(source_category, ''),
                  event_type, score, url
              ) = 1
            """,
            [*WECHAT_SIGNAL_TYPES],
        ).fetchone()["n"]
        daily = count_events(conn, "selected", day=today)
        companies = conn.execute(
            f"""
            SELECT c.id, c.name, c.region, c.sector, c.segment, c.watch_level,
                   c.aliases_json, c.themes_json,
                   COUNT(DISTINCT COALESCE(NULLIF(e.event_key, ''), 'legacy-' || e.id)) AS event_count,
                   COUNT(DISTINCT CASE
                       WHEN date(datetime(e.published_at, '+8 hours')) = date('now', '+8 hours')
                       THEN COALESCE(NULLIF(e.event_key, ''), 'legacy-' || e.id)
                   END) AS today_event_count,
                   COALESCE(MAX(e.score), 0) AS top_score
            FROM companies c
            LEFT JOIN events e ON e.company_id = c.id AND {selected_where} AND e.url NOT LIKE 'demo://%'
            WHERE c.id != ?
            GROUP BY c.id, c.name, c.region, c.sector, c.segment, c.watch_level, c.aliases_json, c.themes_json
            ORDER BY c.segment, top_score DESC, event_count DESC, c.name
            """,
            [*selected_params, PUBLIC_SOURCE_COMPANY_ID],
        ).fetchall()
        source_summary = conn.execute(
            """
            SELECT tier, category, COUNT(*) AS source_count,
                   SUM(CASE WHEN enabled = 1 THEN 1 ELSE 0 END) AS enabled_count
            FROM sources
            GROUP BY tier, category
            ORDER BY tier, category
            """
        ).fetchall()

    company_items = []
    for row in companies:
        item = dict(row)
        item["aliases"] = json.loads(item.pop("aliases_json"))
        item["themes"] = json.loads(item.pop("themes_json"))
        item["display_name"] = presentation.display_company_name(item["id"], item["name"], item["aliases"])
        item["display_label"] = presentation.display_company_label(item["id"], item["name"], item["aliases"])
        item["priority_rank"] = COMPANY_PRIORITY_RANK.get(item["id"], 999)
        company_items.append(item)

    decision_source = {"requested": "legacy", "actual": "legacy", "status": "active"}
    if decision_read_requested():
        from intelligence.api_adapter import DecisionSnapshotUnavailable, PUBLIC_STATES, load_decision_items
        try:
            snapshot = load_decision_items(decision_database_path())
            public_items = [item for item in snapshot if item["decision_state"] in PUBLIC_STATES]
            selected_items = [item for item in public_items if item["decision_state"].startswith("important_")]
            total = len(selected_items)
            all_total = len(public_items)
            alerts = sum(item["decision_state"] == "important_confirmed" for item in selected_items)
            daily = sum(local_event_day(item["published_at"]) == today for item in selected_items)
            for company in company_items:
                company_events = [item for item in selected_items if item["company_id"] == company["id"]]
                company["event_count"] = len(company_events)
                company["today_event_count"] = sum(local_event_day(item["published_at"]) == today for item in company_events)
                company["top_score"] = max((item["importance"].get("score") or item["importance"].get("score_floor") or 0 for item in company_events), default=0)
            decision_source = {"requested": "publication_decisions", "actual": "publication_decisions", "status": "active"}
        except (DecisionSnapshotUnavailable, OSError, sqlite3.Error) as exc:
            decision_source = {
                "requested": "publication_decisions",
                "actual": "legacy",
                "status": "fallback",
                "reason": str(exc) if isinstance(exc, DecisionSnapshotUnavailable) else type(exc).__name__,
            }

    return {
        "generated_at": iso_now(),
        "total_events": total,
        "all_events": all_total,
        "alert_events": alerts,
        "daily_events": daily,
        "default_mode": "all",
        "modes": [{"id": key, "label": value} for key, value in EVENT_STREAM_MODES.items()],
        "companies": company_items,
        "source_summary": db.rows_to_dicts(source_summary),
        "decision_source": decision_source,
        "refresh": refresh_status(),
        "filters": {
            "regions": [{"id": key, "label": value} for key, value in REGION_LABELS.items()],
            "segments": config.get("company_segments", []),
            "event_groups": event_group_options(config),
            "event_types": event_type_options(config),
            "source_policy": config.get("source_policy", []),
            "source_catalog": config.get("source_catalog", []),
            "push_levels": ["实时预警", "进入日报", "观察池"],
        },
    }


def api_decision_events(query: dict[str, list[str]]) -> dict[str, Any]:
    from intelligence.api_adapter import PUBLIC_STATES, load_decision_items

    params = parse_event_query(query)
    keyword = params.keyword.casefold()
    with db.connect() as conn:
        company_rows = conn.execute("SELECT id,name,region,sector,segment FROM companies").fetchall()
    company_by_id = {row["id"]: dict(row) for row in company_rows}
    source_meta = {
        "company_official": ("official_html", "A", "official"),
        "regulator": ("official_html", "A", "regulatory"),
        "newsroom": ("public_media_html", "C", "top_media"),
        "specialist": ("media_rss", "C", "industry"),
        "aggregator": ("public_media_rss", "D", "general"),
        "unknown": ("media_rss", "D", "general"),
    }
    evidence_labels = {
        "sufficient": ("confirmed", "证据充分"),
        "limited": ("lead", "证据有限"),
        "conflicted": ("conflicted", "存在冲突"),
        "unsupported": ("pending", "缺少支持"),
        "pending": ("pending", "待评估"),
    }
    state_labels = {
        "important_confirmed": ("selected", "重点已确认"),
        "important_unverified": ("priority_review", "重要线索 · 待核实"),
        "normal": ("observed", "普通事件"),
    }
    config = domain.load_config()
    requested_types = set(event_group_type_ids(config, params.event_group)) if params.event_group else set()
    if params.event_tag.startswith("type:"):
        requested_types = {params.event_tag.removeprefix("type:")}
    elif params.event_tag.startswith("group:"):
        requested_types = set(event_group_type_ids(config, params.event_tag.removeprefix("group:")))

    items = []
    now_utc = dt.datetime.now(dt.timezone.utc)
    today_day = local_event_day(iso_now())
    for source in load_decision_items(decision_database_path()):
        state = source["decision_state"]
        if state not in PUBLIC_STATES or (params.normalized_mode == "selected" and not state.startswith("important_")):
            continue
        importance = source["importance"]
        importance_score = importance.get("score")
        ordering_score = importance_score if importance_score is not None else importance.get("score_floor")
        if ordering_score is None or int(ordering_score) < params.min_score:
            continue
        company = company_by_id.get(source["company_id"], {})
        category = source["classification"].get("primary_category")
        mapped_type = DECISION_CATEGORY_TO_EVENT_TYPE.get(category, "general")
        _source_type, item_tier, _source_category = source_meta.get(source["source_role"], source_meta["unknown"])
        event_day = local_event_day(source["published_at"])
        selected = state.startswith("important_")
        selection_status, selection_label = state_labels[state]
        evidence_status = source["evidence"].get("status", "pending")
        evidence_score = source["evidence"].get("score")
        if params.companies and source["company_id"] not in params.companies:
            continue
        if params.region and company.get("region") != params.region:
            continue
        if params.segment and company.get("segment") != params.segment:
            continue
        if params.event_type and mapped_type != params.event_type:
            continue
        if requested_types and mapped_type not in requested_types:
            continue
        if params.source_tier and item_tier != params.source_tier:
            continue
        item_push_level = "实时预警" if state == "important_confirmed" else "进入日报" if selected else "观察池"
        if params.push_level and item_push_level != params.push_level:
            continue
        searchable = " ".join((source["title"], source["summary"], str(company.get("name") or source["company_id"]))).casefold()
        if keyword and keyword not in searchable:
            continue
        if params.date_value and event_day != params.date_value:
            continue
        if not params.date_value and params.day == "today" and event_day != today_day:
            continue
        try:
            published = dt.datetime.fromisoformat(str(source["published_at"]).replace("Z", "+00:00"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=dt.timezone.utc)
            age_days = max(0.0, (now_utc - published.astimezone(dt.timezone.utc)).total_seconds() / 86400)
        except (TypeError, ValueError):
            age_days = 3650
        freshness = 100 if age_days <= 1 else 82 if age_days <= 3 else 64 if age_days <= 7 else 42 if age_days <= 30 else 20
        evidence_status_id, evidence_label = evidence_labels.get(evidence_status, evidence_labels["pending"])
        impact_level, impact_label = presentation.impact_band(importance_score)
        items.append({
            **source,
            "company_name": company.get("name") or source["company_id"],
            "region": company.get("region") or "",
            "sector": company.get("sector") or "",
            "segment": company.get("segment") or "",
            "event_type": mapped_type,
            "score": importance_score,
            "importance_score": importance_score,
            "importance_range": {"floor": importance.get("score_floor"), "ceiling": importance.get("score_ceiling")},
            "evidence_score": evidence_score,
            "confidence": classification.confidence_for_evidence(evidence_score) if evidence_score is not None else None,
            "is_selected": 1 if selected else 0,
            "selection_status": selection_status,
            "selection_label": selection_label,
            "selection_reason_codes": source["decision_reason_codes"],
            "selection_explanation": source["decision_reason"],
            "evidence_status": evidence_status_id,
            "evidence_label": evidence_label,
            "evidence_explanation": source["decision_reason"],
            "readiness_status": "ready",
            "readiness_label": "已完成",
            "assessment_origin": "publication_decision",
            "assessment_label": "新决策流程",
            "impact_level": impact_level,
            "impact_label": impact_label,
            "push_level": item_push_level,
            "event_day": event_day,
            "rank_score": int(int(ordering_score) * 0.72 + freshness * 0.28),
            "cluster_count": source["source_count"],
            "event_key": f"decision-{source['id']}",
            "why_it_matters": source["decision_reason"],
            "original_title": source["title"],
            "original_summary": source["summary"],
            "relevance_status": "in_scope",
            "relevance_label": "监测范围内",
            "importance_components": importance.get("components"),
            "evidence_claims": source["evidence"].get("claims"),
            "impact_components": None,
            "evidence_components": None,
        })

    items.sort(
        key=(lambda item: (item["rank_score"], item["published_at"], item["id"]))
        if params.sort == "hot"
        else (lambda item: (item["event_day"], item["published_at"], item["id"])),
        reverse=True,
    )
    total = len(items)
    items = presentation.decorate_event_items(items[params.offset:params.offset + params.page_size])
    return {
        "items": items,
        "pagination": {
            "page": params.page,
            "page_size": params.page_size,
            "total": total,
            "total_pages": max(1, (total + params.page_size - 1) // params.page_size),
        },
        "sort": {
            "mode": "hot" if params.sort == "hot" else "time",
            "description": "读取已保存的发布决定；页面不重新计算重要性或展示门槛。",
        },
        "mode": {"id": params.normalized_mode, "label": EVENT_STREAM_MODES[params.normalized_mode]},
        "tag": params.event_tag,
        "decision_source": {"requested": "publication_decisions", "actual": "publication_decisions", "status": "active"},
    }


def api_events(query: dict[str, list[str]]) -> dict[str, Any]:
    decision_fallback = ""
    if decision_read_requested():
        from intelligence.api_adapter import DecisionSnapshotUnavailable
        try:
            return api_decision_events(query)
        except (OSError, sqlite3.Error) as exc:
            decision_fallback = type(exc).__name__
        except DecisionSnapshotUnavailable as exc:
            decision_fallback = str(exc)
    req = parse_event_query(query)
    mode_sql, params, normalized_mode = classification.event_mode_filter(req.mode, req.min_score)
    where = [mode_sql]
    if not req.include_demo:
        where.append("e.url NOT LIKE 'demo://%'")
    if req.companies:
        placeholders = ",".join("?" for _ in req.companies)
        where.append(f"e.company_id IN ({placeholders})")
        params.extend(req.companies)
    if req.region:
        where.append("c.region = ?")
        params.append(req.region)
    if req.segment:
        where.append("c.segment = ?")
        params.append(req.segment)
    if req.event_type:
        where.append("e.event_type = ?")
        params.append(req.event_type)
    elif req.event_group:
        type_ids = event_group_type_ids(domain.load_config(), req.event_group)
        if type_ids:
            placeholders = ",".join("?" for _ in type_ids)
            where.append(f"e.event_type IN ({placeholders})")
            params.extend(type_ids)
    if req.event_tag.startswith("type:"):
        tagged_type = req.event_tag.removeprefix("type:")
        if tagged_type in EVENT_TYPE_LABELS:
            where.append("e.event_type = ?")
            params.append(tagged_type)
    elif req.event_tag.startswith("group:"):
        tagged_group = req.event_tag.removeprefix("group:")
        tagged_types = event_group_type_ids(domain.load_config(), tagged_group)
        if tagged_types:
            placeholders = ",".join("?" for _ in tagged_types)
            where.append(f"e.event_type IN ({placeholders})")
            params.extend(tagged_types)
    if req.source_tier:
        where.append("e.source_tier = ?")
        params.append(req.source_tier)
    if req.push_level:
        where.append("e.push_level = ?")
        params.append(req.push_level)
    if req.keyword:
        where.append(
            "(e.title LIKE ? ESCAPE '\\' OR e.summary LIKE ? ESCAPE '\\' "
            "OR e.company_name LIKE ? ESCAPE '\\')"
        )
        like = f"%{escape_like_term(req.keyword)}%"
        params.extend([like, like, like])
    if req.date_value:
        where.append("date(datetime(e.published_at, '+8 hours')) = ?")
        params.append(req.date_value)
    elif req.day == "today":
        where.append("date(datetime(e.published_at, '+8 hours')) = date('now', '+8 hours')")

    where_sql = " AND ".join(where)
    selected_sql, selected_params, _ = classification.event_mode_filter("selected", 50)
    supported_assessment_versions = ",".join(str(version) for version in SUPPORTED_AI_ASSESSMENT_VERSIONS)
    order_sql = (
        "rank_score DESC, score DESC, published_at DESC, id DESC"
        if req.sort == "hot" else "event_day DESC, published_at DESC, id DESC"
    )
    # Keep wide text and source lookups out of the ranking windows. Count only
    # representatives, before applying pagination, with the same SQL snapshot.
    sql = f"""
        WITH candidates AS (
            SELECT e.id, e.score, e.published_at, e.published_precision,
                   COALESCE(NULLIF(e.event_key, ''), 'legacy-' || e.id) AS dedupe_key
            FROM events e
            JOIN companies c ON c.id = e.company_id
            WHERE {where_sql}
        ),
        ranked AS (
            SELECT *,
                   COUNT(*) OVER (PARTITION BY dedupe_key) AS event_key_count,
                   ROW_NUMBER() OVER (
                       PARTITION BY dedupe_key
                       ORDER BY score DESC, published_at DESC, id DESC
                   ) AS rn
            FROM candidates
        ),
        representatives AS (
            SELECT *, date(datetime(published_at, '+8 hours')) AS event_day,
                   CASE
                       WHEN published_precision = 'unknown' THEN 25
                       WHEN julianday('now') - julianday(published_at) <= 1 THEN 100
                       WHEN julianday('now') - julianday(published_at) <= 3 THEN 82
                       WHEN julianday('now') - julianday(published_at) <= 7 THEN 64
                       WHEN julianday('now') - julianday(published_at) <= 30 THEN 42
                       ELSE 20
                   END AS freshness_score
            FROM ranked WHERE rn = 1
        ),
        page AS (
            SELECT *, COUNT(*) OVER () AS total_matches,
                   CAST((score * 0.72 + freshness_score * 0.28) AS INTEGER) AS rank_score
            FROM representatives
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?
        ),
        details AS (
            SELECT e.*, c.region, c.sector, c.segment,
                   CASE
                       WHEN e.assessment_model = '{PRESENTATION_LLM_MODEL}'
                            AND COALESCE(e.assessment_version, 0) IN ({supported_assessment_versions})
                            AND COALESCE(e.evidence_score, -1) >= 0
                       THEN e.score
                       ELSE -1
                   END AS display_importance,
                   p.event_day,
                   MAX(1, (SELECT COUNT(*) FROM event_sources WHERE event_id = e.id)) AS source_count,
                   p.dedupe_key, p.freshness_score, p.event_key_count, p.rn,
                   p.rank_score, p.total_matches
            FROM page p
            JOIN events e ON e.id = p.id
            JOIN companies c ON c.id = e.company_id
        )
        SELECT *, MAX(source_count, event_key_count) AS cluster_count,
               CASE WHEN {selected_sql} THEN 1 ELSE 0 END AS is_selected
        FROM details e
        ORDER BY {order_sql}
    """
    with db.connect() as conn:
        rows = db.rows_to_dicts(conn.execute(sql, [*params, req.page_size, req.offset, *selected_params]).fetchall())
        total = rows[0]["total_matches"] if rows else 0
        if not rows and req.offset:
            # An out-of-range page still reports the true total.
            total = conn.execute(f"""
                SELECT COUNT(DISTINCT COALESCE(NULLIF(e.event_key, ''), 'legacy-' || e.id)) AS n
                FROM events e
                JOIN companies c ON c.id = e.company_id
                WHERE {where_sql}
            """, params).fetchone()["n"]
    for row in rows:
        row.pop("total_matches")
    items = presentation.decorate_event_items(presentation.attach_event_evidence(rows))
    result: dict[str, Any] = {
        "items": items,
        "pagination": {
            "page": req.page,
            "page_size": req.page_size,
            "total": total,
            "total_pages": max(1, (total + req.page_size - 1) // req.page_size),
        },
        "sort": {
            "mode": "hot" if req.sort == "hot" else "time",
            "description": (
                "热点榜按重要性和新鲜度综合排序：rank_score = score * 0.72 + freshness_score * 0.28。"
                if req.sort == "hot"
                else "事件流按日期与发布时间倒序；可在每天的标题栏临时切换为重要性降序。"
            ),
        },
        "mode": {"id": normalized_mode, "label": EVENT_STREAM_MODES[normalized_mode]},
        "tag": req.event_tag,
    }
    if decision_fallback:
        result["decision_source"] = {
            "requested": "publication_decisions",
            "actual": "legacy",
            "status": "fallback",
            "reason": decision_fallback,
        }
    return result


def api_daily(date_value: str = "") -> dict[str, Any]:
    day = date_value if re.fullmatch(r"20\d{2}-\d{2}-\d{2}", date_value or "") else ""
    if not day:
        day = beijing_today()
    selected_response = api_events({
        "mode": ["selected"],
        "date": [day],
        "sort": ["hot"],
        "page": ["1"],
        "page_size": ["50"],
    })
    selected = selected_response["items"]

    def by_types(types: set[str], limit: int = 8) -> list[dict[str, Any]]:
        return [item for item in selected if item.get("event_type") in types][:limit]

    sections = [
        {"id": "lead", "label": "今日最重要", "items": selected[:5]},
        {"id": "strategy_org", "label": "战略与组织", "items": by_types({"strategy", "organization", "leadership"})},
        {"id": "ai_product", "label": "AI、产品与业务", "items": by_types({"ai", "platform", "commerce", "local_services", "globalization"})},
        {"id": "capital_regulation", "label": "资本、监管与风险", "items": by_types({"capital", "regulation", "risk_reputation", "market_competition"})},
    ]
    result: dict[str, Any] = {
        "date": day,
        "generated_at": iso_now(),
        "lead": selected[0] if selected else None,
        "sections": sections,
        "counts": {"selected": len(selected)},
    }
    if "decision_source" in selected_response:
        result["decision_source"] = selected_response["decision_source"]
    return result


def api_dailies(limit: int = 14) -> dict[str, Any]:
    limit = min(90, max(1, int(limit or 14)))
    decision_fallback = ""
    if decision_read_requested():
        from intelligence.api_adapter import DecisionSnapshotUnavailable, load_decision_items
        try:
            grouped: dict[str, dict[str, Any]] = {}
            for item in load_decision_items(decision_database_path()):
                if not item["decision_state"].startswith("important_"):
                    continue
                day = local_event_day(item["published_at"])
                score = item["importance"].get("score") or item["importance"].get("score_floor") or 0
                bucket = grouped.setdefault(day, {"date": day, "event_count": 0, "top_score": 0})
                bucket["event_count"] += 1
                bucket["top_score"] = max(bucket["top_score"], score)
            return {
                "items": sorted(grouped.values(), key=lambda item: item["date"], reverse=True)[:limit],
                "generated_at": iso_now(),
                "decision_source": {"requested": "publication_decisions", "actual": "publication_decisions", "status": "active"},
            }
        except (DecisionSnapshotUnavailable, OSError, sqlite3.Error) as exc:
            decision_fallback = str(exc) if isinstance(exc, DecisionSnapshotUnavailable) else type(exc).__name__
    where_sql, params, _ = classification.event_mode_filter("selected", 50)
    sql = f"""
        SELECT date(datetime(e.published_at, '+8 hours')) AS date,
               COUNT(DISTINCT COALESCE(NULLIF(e.event_key, ''), 'legacy-' || e.id)) AS event_count,
               MAX(e.score) AS top_score
        FROM events e
        WHERE {where_sql} AND e.url NOT LIKE 'demo://%'
        GROUP BY date
        ORDER BY date DESC
        LIMIT ?
    """
    with db.connect() as conn:
        rows = conn.execute(sql, [*params, limit]).fetchall()
    result: dict[str, Any] = {"items": db.rows_to_dicts(rows), "generated_at": iso_now()}
    if decision_fallback:
        result["decision_source"] = {
            "requested": "publication_decisions",
            "actual": "legacy",
            "status": "fallback",
            "reason": decision_fallback,
        }
    return result


def api_companies() -> dict[str, Any]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM companies WHERE id != ? ORDER BY region, name",
            (PUBLIC_SOURCE_COMPANY_ID,),
        ).fetchall()
    companies = []
    for row in rows:
        item = dict(row)
        item["aliases"] = json.loads(item.pop("aliases_json"))
        item["themes"] = json.loads(item.pop("themes_json"))
        companies.append(item)
    return {"items": companies}


def readable_source_url(url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(url)
    if parsed.netloc == "news.google.com" and parsed.path.startswith("/rss/search"):
        return (
            urllib.parse.urlunparse((parsed.scheme, parsed.netloc, "/search", "", parsed.query, "")),
            "Google News 搜索页",
        )
    return url, url


def source_link_metadata(source: dict[str, Any]) -> dict[str, str | bool]:
    url = str(source.get("url") or "")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme in {"http", "https"}:
        external_url, display_url = readable_source_url(url)
        return {"external_url": external_url, "display_url": display_url, "linkable": True}
    if parsed.scheme == "sec" and parsed.netloc:
        cik = parsed.netloc
        return {
            "external_url": f"https://www.sec.gov/edgar/browse/?CIK={urllib.parse.quote(cik)}",
            "display_url": f"SEC EDGAR · CIK {cik}",
            "linkable": True,
        }
    if parsed.scheme == "hkex" and parsed.netloc:
        code = parsed.netloc
        return {
            "external_url": "https://www1.hkexnews.hk/search/titlesearch.xhtml?lang=zh",
            "display_url": f"HKEXnews · {code}",
            "linkable": True,
        }
    if parsed.scheme == "wechat-account":
        account = urllib.parse.parse_qs(parsed.query).get("account", [""])[0]
        account_label = urllib.parse.unquote_plus(account) if account else str(source.get("name") or "公众号")
        return {
            "external_url": f"https://weixin.sogou.com/weixin?type=1&query={urllib.parse.quote(account_label)}",
            "display_url": f"微信账号 · {account_label}",
            "linkable": True,
        }
    if parsed.scheme == "wechat":
        return {"external_url": "", "display_url": "微信线索源", "linkable": False}
    return {"external_url": "", "display_url": url or "内部信源", "linkable": False}


def source_scope_metadata(source: dict[str, Any]) -> dict[str, str]:
    source_type = str(source.get("type") or "")
    tier = str(source.get("tier") or "")
    category = str(source.get("category") or "")
    enabled = int(source.get("enabled") or 0) == 1
    if enabled and source_type in {"public_media_rss", "public_media_html", "public_wechat_account_feed"}:
        return {"scope": "public_monitor", "scope_label": "公共平台"}
    if enabled and source_type in {"official_rss", "official_html", "sec_filings", "hkex_announcements"}:
        return {"scope": "core", "scope_label": "主干信源"}
    if enabled and source_type == "wechat_account_feed" and tier == "A":
        return {"scope": "core_wechat", "scope_label": "官方微信"}
    if enabled and source_type == "media_rss" and category in {"top_media", "regulatory", "filing"}:
        return {"scope": "monitor", "scope_label": "监测信源"}
    if source_type.startswith("wechat") or tier == "D" or category in {"wechat_account", "wechat_discovery", "social", "forum", "leak", "community"}:
        return {"scope": "signal", "scope_label": "线索池"}
    if not enabled:
        return {"scope": "reference", "scope_label": "参考源"}
    return {"scope": "monitor", "scope_label": "监测信源"}


def api_sources() -> dict[str, Any]:
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT s.*, c.name AS company_name, c.region,
                   sc.last_checked_at, sc.last_success_at, sc.last_status,
                   sc.consecutive_errors, sc.last_seen_published_at,
                   COALESCE(raw.raw_count, 0) AS raw_count,
                   COALESCE(ev.event_count, 0) AS event_count
            FROM sources s
            JOIN companies c ON c.id = s.company_id
            LEFT JOIN source_checks sc ON sc.source_id = s.id
            LEFT JOIN (
                SELECT source_id, COUNT(*) AS raw_count
                FROM raw_items
                GROUP BY source_id
            ) raw ON raw.source_id = s.id
            LEFT JOIN (
                SELECT source_id, COUNT(DISTINCT event_id) AS event_count
                FROM raw_items
                WHERE event_id IS NOT NULL
                GROUP BY source_id
            ) ev ON ev.source_id = s.id
            WHERE s.url NOT LIKE '%3F%'
              AND NOT (s.type = 'wechat_search' OR (s.type = 'wechat_account_feed' AND s.tier <> 'A'))
            ORDER BY c.region, c.name, s.enabled DESC, s.tier, s.name
            """
        ).fetchall()
    config = domain.load_config()
    items = db.rows_to_dicts(rows)
    for item in items:
        item.update(source_link_metadata(item))
        item.update(source_scope_metadata(item))
    scope_counts: dict[str, int] = {}
    for item in items:
        scope = str(item.get("scope") or "reference")
        scope_counts[scope] = scope_counts.get(scope, 0) + 1
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "enabled": sum(1 for item in items if int(item.get("enabled") or 0) == 1),
            "checked": sum(1 for item in items if item.get("last_checked_at")),
            "with_events": sum(1 for item in items if int(item.get("event_count") or 0) > 0),
            "scope_counts": scope_counts,
        },
        "policy": config.get("source_policy", []),
        "catalog": config.get("source_catalog", []),
        "convergence": config.get("source_convergence", {}),
    }


def api_wechat_accounts() -> dict[str, Any]:
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT wa.*, c.name AS owner_name,
                   sc.last_checked_at, sc.last_success_at, sc.last_status,
                   sc.consecutive_errors, sc.last_seen_published_at,
                   COALESCE(raw.raw_count, 0) AS raw_count
            FROM wechat_accounts wa
            JOIN companies c ON c.id = wa.owner_company_id
            LEFT JOIN source_checks sc ON sc.source_id = wa.source_id
            LEFT JOIN (
                SELECT source_id, COUNT(*) AS raw_count
                FROM raw_items
                GROUP BY source_id
            ) raw ON raw.source_id = wa.source_id
            ORDER BY wa.role, wa.owner_company_id, wa.account_name
            """
        ).fetchall()
    items = db.rows_to_dicts(rows)
    for item in items:
        try:
            item["topics"] = json.loads(item.pop("topics_json") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["topics"] = []
        source_info = parse_compact_source_url(str(item.get("source_url") or ""))
        item["collector_hint"] = source_info.get("provider") or "auto"
    return {
        "items": items,
        "summary": {
            "total": len(items),
            "enabled": sum(1 for item in items if int(item.get("enabled") or 0) == 1),
            "official": sum(1 for item in items if item.get("role") in OFFICIAL_WECHAT_ROLES),
            "public": sum(1 for item in items if item.get("role") not in OFFICIAL_WECHAT_ROLES),
            "degraded": sum(
                1
                for item in items
                if int(item.get("enabled") or 0) == 1
                and (item.get("last_status") or "never") not in {"ok", "same_hash", "no_recent_articles"}
            ),
        },
    }


def api_status() -> dict[str, Any]:
    return refresh_status()


def api_runtime_bootstrap() -> dict[str, Any]:
    return {
        "overview": api_overview(),
        "hot_topics": api_events({
            "mode": ["selected"], "sort": ["hot"], "day": ["today"],
            "page": ["1"], "page_size": ["5"],
        }),
        "events": api_events({
            "mode": ["all"], "sort": ["time"],
            "page": ["1"], "page_size": ["20"],
        }),
    }
